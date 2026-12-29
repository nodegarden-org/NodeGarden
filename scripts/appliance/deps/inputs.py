#!/usr/bin/env python3
"""inputs.py — the canonical NodeGarden Appliance dependency-input model.

    scripts/appliance/deps/inputs.py canonicalize   LOCK
    scripts/appliance/deps/inputs.py digest         LOCK
    scripts/appliance/deps/inputs.py verify         LOCK
    scripts/appliance/deps/inputs.py packages-index LOCK --pool-dir=DIR
    scripts/appliance/deps/inputs.py manifest-hash  MANIFEST
    scripts/appliance/deps/inputs.py compare        EXPECTED ACTUAL

WHAT THIS FILE IS
-----------------
One implementation of ``nodegarden/appliance-inputs/v1``, shared by the
acquisition tool that WRITES a lock and the image builder that CONSUMES one.
Two implementations of a canonical form are two canonical forms, and the
whole point of a lock is that both sides compute the same bytes.

THE MODEL: BASE STATE vs TRANSACTION CLOSURE
--------------------------------------------
A Raspberry Pi OS image is not an empty machine. The SHA256-pinned base
already fixes 632 installed packages, so the frozen object set is NOT the
final installed manifest — it is only what it takes to move that exact base
to the intended Appliance rootfs:

    base package state   fixed by the base image SHA256; recorded as a hash,
                         never re-downloaded, because the pin already froze it

    transaction closure  the .deb objects that must exist locally: newly
                         installed packages, upgrades of base packages, the
                         dependencies those pull, and nothing else

    final package state  R3 OUTPUT EVIDENCE — what the rootfs must contain
                         when the transaction is done

The first is an input binding, the second is the R2 input, the third is the
contract the build is checked against. Conflating them is how a dependency
lock ends up either enormous or meaningless.

WHAT IS DELIBERATELY NOT IN A LOCK
----------------------------------
No acquisition timestamp, no runner hostname, no local absolute path, no
cache-hit status. A lock records what the bytes ARE, never the circumstances
under which somebody happened to fetch them: a field that changes when
nothing changed makes every later diff unreadable and every later signature
worthless.

CANONICAL SERIALIZATION
-----------------------
Explicit, because "deterministic" is a property somebody has to define:

  * UTF-8, LF line endings, exactly one trailing newline
  * ``json.dumps(..., indent=2, sort_keys=True, ensure_ascii=False)`` — every
    object's keys in lexicographic order, at every depth
  * every array sorted by an explicit key, documented in SORT_KEYS below, so
    that acquisition order, filesystem order and apt's resolution order can
    never leak into the file
  * the lock's own ``digest`` field is excluded from its digest computation

The digest is over the canonical bytes of the lock WITHOUT its ``digest``
field, so it can be embedded in the file it describes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

SCHEMA = "nodegarden/appliance-inputs/v1"

# Every pattern below describes a WHOLE token, and every use of one goes
# through ``fullmatch``. Deliberately not ``^...$`` with ``match``: Python's
# ``$`` also matches immediately before a trailing newline, so that spelling
# accepts ``"<valid>\n"`` — a value the lock would then carry, and hash, and
# hand to a builder, one byte different from the one a reviewer read.
SHA256_RE = re.compile(r"[0-9a-f]{64}")
# v4 fingerprints are 40 hex characters, v6 are 64 (RFC 9580).
FPR_RE = re.compile(r"[0-9A-F]{40}|[0-9A-F]{64}")
# Debian policy: package names are lowercase; versions may carry an epoch and
# the ``~`` and ``+`` Docker uses. Deliberately strict — a version that cannot
# be a version must not become a pin that silently matches nothing.
NAME_RE = re.compile(r"[a-z0-9][a-z0-9+.-]+")
VERSION_RE = re.compile(r"[0-9][A-Za-z0-9.+:~-]*")
ARCH_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
# A package filename is a BASENAME and nothing else. It is joined onto the
# local pool directory when the offline repository is materialized, so a value
# carrying a separator — or one that is itself ``..`` — would write outside the
# pool. The charset is what Debian pool filenames actually use: the ``~`` and
# ``+`` of Debian versions, and the ``%`` of a percent-encoded epoch
# (``docker-ce_5%3a29.7.2…``). It may not begin with a dot, so no traversal
# component and no hidden file can be spelled at all, and it must end ``.deb``.
FILENAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+~%-]*\.deb")

# ── Explicit array ordering ────────────────────────────────────
# Every array OF OBJECTS in the schema, and the tuple it sorts by. An array
# of objects not named here is a schema addition somebody forgot to give an
# ordering, and is rejected rather than left to chance.
#
# Arrays of scalars — fingerprints, package names, licence identifiers — sort
# naturally and need no entry: there is only one sensible order for them, and
# none of them carries meaning in its sequence.
SORT_KEYS = {
    ("apt", "keys"): lambda k: (k["id"],),
    ("apt", "repositories"): lambda r: (r["id"],),
    ("apt", "repositories", "indices"): lambda i: (i["path"],),
    ("apt", "transaction", "requests"): lambda r: (r["order"],),
    ("apt", "transaction", "objects"): lambda o: (o["name"], o["architecture"], o["version"]),
    ("apt", "transaction", "expected", "install"): lambda p: (p["name"], p["architecture"]),
    ("apt", "transaction", "expected", "upgrade"): lambda p: (p["name"], p["architecture"]),
    ("apt", "transaction", "expected", "remove"): lambda p: (p["name"], p["architecture"]),
}


def canonical_json(obj) -> str:
    """The one serialization. Both sides of the lock must produce these bytes."""
    return json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _sort_arrays(node, path=()):
    """Apply SORT_KEYS depth-first so array order is a property of the model."""
    if isinstance(node, dict):
        return {k: _sort_arrays(v, path + (k,)) for k, v in node.items()}
    if isinstance(node, list):
        items = [_sort_arrays(v, path) for v in node]
        key = SORT_KEYS.get(path)
        if key is not None:
            items = sorted(items, key=key)
        elif items and isinstance(items[0], dict):
            raise ValueError(
                f"array at {'.'.join(path) or '<root>'} has no declared ordering; "
                "add one to SORT_KEYS in scripts/appliance/deps/inputs.py"
            )
        else:
            items = sorted(items)
        return items
    return node


def normalize(lock: dict) -> dict:
    """Canonical form of a lock: arrays ordered, ``digest`` removed."""
    body = {k: v for k, v in lock.items() if k != "digest"}
    return _sort_arrays(body)


def digest(lock: dict) -> str:
    """SHA256 over the canonical bytes of the lock minus its own digest field."""
    return hashlib.sha256(canonical_json(normalize(lock)).encode("utf-8")).hexdigest()


def dump(lock: dict) -> str:
    """Canonical bytes WITH the digest field, ready to write to disk."""
    body = normalize(lock)
    body["digest"] = digest(lock)
    return canonical_json(body)


def load(path: Path) -> dict:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SystemExit(f"dependency lock is not readable: {path}: {exc}")
    try:
        lock = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"dependency lock is not valid JSON ({path}): {exc}")
    if not isinstance(lock, dict):
        raise SystemExit(f"dependency lock is not a JSON object: {path}")
    return lock


# ── Canonical package manifests ────────────────────────────────
# A package manifest is the answer to "what is installed", in a form two
# different machines can compare byte for byte:
#
#     <name>\t<architecture>\t<version>\n
#
# sorted by (name, architecture) under C collation, LF endings, one trailing
# newline. Its SHA256 is the package-state hash used to bind a base image and
# to gate the finished rootfs.


def manifest_text(entries) -> str:
    rows = sorted(
        ((e["name"], e["architecture"], e["version"]) for e in entries),
        key=lambda r: (r[0], r[1]),
    )
    return "".join(f"{n}\t{a}\t{v}\n" for n, a, v in rows)


def manifest_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_manifest(text: str):
    out = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) != 3:
            raise SystemExit(f"malformed package manifest at line {lineno}: {line!r}")
        out.append({"name": parts[0], "architecture": parts[1], "version": parts[2]})
    return out


# ── Validation ─────────────────────────────────────────────────
# Fails closed on anything that would make the lock verify less than it
# appears to. A lock that is merely well-formed JSON proves nothing.

REQUIRED_OBJECT_FIELDS = (
    "name", "architecture", "version", "filename", "size", "sha256",
    "repository", "source_package",
)


def validate(lock: dict) -> list[str]:
    errors: list[str] = []

    def bad(msg):
        errors.append(msg)

    if lock.get("schema") != SCHEMA:
        bad(f"schema is {lock.get('schema')!r}, expected {SCHEMA!r}")
    if not lock.get("target"):
        bad("target is missing")

    base = lock.get("base") or {}
    for field in ("image_file", "sha256_compressed", "sha256_decompressed",
                  "package_state_sha256", "package_count"):
        if field not in base:
            bad(f"base.{field} is missing")
    for field in ("sha256_compressed", "sha256_decompressed", "package_state_sha256"):
        value = base.get(field)
        if value is not None and not SHA256_RE.fullmatch(str(value)):
            bad(f"base.{field} is not a lowercase 64-hex SHA256: {value!r}")
    if not isinstance(base.get("package_count"), int) or base.get("package_count", 0) <= 0:
        bad("base.package_count must be a positive integer")

    apt = lock.get("apt") or {}
    if not ARCH_RE.fullmatch(str(apt.get("architecture", ""))):
        bad(f"apt.architecture is not an architecture: {apt.get('architecture')!r}")

    key_ids = set()
    for key in apt.get("keys") or []:
        kid = key.get("id")
        if not kid:
            bad("a key has no id")
            continue
        if kid in key_ids:
            bad(f"duplicate key id {kid!r}")
        key_ids.add(kid)
        if not FPR_RE.fullmatch(str(key.get("fingerprint", ""))):
            bad(f"key {kid}: fingerprint is not an uppercase hex OpenPGP fingerprint")
        fprs = key.get("fingerprints")
        if fprs is not None:
            if not isinstance(fprs, list) or not fprs:
                bad(f"key {kid}: fingerprints must be a non-empty list")
            else:
                for fpr in fprs:
                    if not FPR_RE.fullmatch(str(fpr)):
                        bad(f"key {kid}: {fpr!r} is not an OpenPGP fingerprint")
                if key.get("fingerprint") not in fprs:
                    bad(f"key {kid}: fingerprint is not among fingerprints")
        if not SHA256_RE.fullmatch(str(key.get("sha256", ""))):
            bad(f"key {kid}: sha256 is not a lowercase 64-hex SHA256")

    repo_ids = set()
    for repo in apt.get("repositories") or []:
        rid = repo.get("id")
        if not rid:
            bad("a repository has no id")
            continue
        if rid in repo_ids:
            bad(f"duplicate repository id {rid!r}")
        repo_ids.add(rid)
        for field in ("uri", "suite", "signed_by", "release_file", "release_sha256"):
            if not repo.get(field):
                bad(f"repository {rid}: {field} is missing")
        if not SHA256_RE.fullmatch(str(repo.get("release_sha256", ""))):
            bad(f"repository {rid}: release_sha256 is not a lowercase 64-hex SHA256")
        if repo.get("signed_by") not in key_ids:
            bad(f"repository {rid}: signed_by {repo.get('signed_by')!r} is not a declared key")
        for index in repo.get("indices") or []:
            if not SHA256_RE.fullmatch(str(index.get("sha256", ""))):
                bad(f"repository {rid}: index {index.get('path')!r} has no valid sha256")

    txn = apt.get("transaction") or {}
    objects = txn.get("objects") or []
    if not objects:
        bad("apt.transaction.objects is empty — a lock that freezes nothing is not a lock")

    seen = set()
    by_name = {}
    for obj in objects:
        label = f"{obj.get('name')}={obj.get('version')}"
        for field in REQUIRED_OBJECT_FIELDS:
            if field not in obj:
                bad(f"object {label}: {field} is missing")
        if not NAME_RE.fullmatch(str(obj.get("name", ""))):
            bad(f"object {label}: name is not a Debian package name")
        if not VERSION_RE.fullmatch(str(obj.get("version", ""))):
            bad(f"object {label}: version is not a Debian version")
        if not ARCH_RE.fullmatch(str(obj.get("architecture", ""))):
            bad(f"object {label}: architecture is not an architecture")
        if not SHA256_RE.fullmatch(str(obj.get("sha256", ""))):
            bad(f"object {label}: sha256 is not a lowercase 64-hex SHA256")
        # Checked HERE, in the validator the build runs before it touches the
        # object store, so the value can never reach os.path.join unvalidated.
        if not FILENAME_RE.fullmatch(str(obj.get("filename", ""))):
            bad(f"object {label}: filename {obj.get('filename')!r} is not a bare "
                ".deb basename — a separator or '..' would escape the local pool")
        if not isinstance(obj.get("size"), int) or obj.get("size", 0) <= 0:
            bad(f"object {label}: size must be a positive integer")
        if obj.get("architecture") not in (apt.get("architecture"), "all"):
            bad(f"object {label}: architecture {obj.get('architecture')!r} is neither "
                f"{apt.get('architecture')!r} nor 'all'")
        if obj.get("repository") not in repo_ids:
            bad(f"object {label}: repository {obj.get('repository')!r} is not declared")
        ident = (obj.get("name"), obj.get("architecture"))
        if ident in seen:
            bad(f"object {obj.get('name')}:{obj.get('architecture')} appears twice — "
                "a transaction installs one version of a package, not two")
        seen.add(ident)
        by_name[ident] = obj

    # Every package the transaction claims it will install, upgrade or remove
    # has to be accounted for: an install with no frozen object is a build
    # that would reach for the network, and an object nothing installs is
    # dead weight nobody reviewed.
    expected = txn.get("expected") or {}
    planned = set()
    for kind in ("install", "upgrade"):
        for pkg in expected.get(kind) or []:
            ident = (pkg.get("name"), pkg.get("architecture"))
            planned.add(ident)
            obj = by_name.get(ident)
            if obj is None:
                bad(f"expected {kind} {pkg.get('name')}:{pkg.get('architecture')} has no frozen object")
            elif obj["version"] != pkg.get("version"):
                bad(f"expected {kind} {pkg.get('name')} wants {pkg.get('version')} "
                    f"but the frozen object is {obj['version']}")
    for ident in seen - planned:
        bad(f"frozen object {ident[0]}:{ident[1]} is not installed or upgraded by this transaction")

    for pkg in expected.get("remove") or []:
        if (pkg.get("name"), pkg.get("architecture")) in seen:
            bad(f"{pkg.get('name')} is both removed and frozen for installation")

    requests = txn.get("requests") or []
    if not requests:
        bad("apt.transaction.requests is empty — the lock records no explicit request")
    orders = [r.get("order") for r in requests]
    if len(set(orders)) != len(orders):
        bad("apt.transaction.requests contains duplicate order values")
    requested_names = {n for r in requests for n in (r.get("packages") or [])}

    final = lock.get("final_state") or {}
    for field in ("package_state_sha256", "package_count", "manifest_file"):
        if field not in final:
            bad(f"final_state.{field} is missing")
    if final.get("package_state_sha256") and not SHA256_RE.fullmatch(str(final["package_state_sha256"])):
        bad("final_state.package_state_sha256 is not a lowercase 64-hex SHA256")

    # An explicitly requested package must either be frozen or already be in
    # the base at a satisfying version; the acquisition tool records which,
    # so a request that quietly resolves to nothing cannot hide here.
    satisfied = set(txn.get("satisfied_by_base") or [])
    for name in sorted(requested_names):
        if name in satisfied:
            continue
        if not any(o["name"] == name for o in objects):
            bad(f"requested package {name!r} is neither frozen nor recorded as "
                "already satisfied by the base image")

    if "digest" in lock:
        actual = digest(lock)
        if lock["digest"] != actual:
            bad(f"digest does not match the lock's own canonical bytes: "
                f"recorded {lock['digest']}, computed {actual}")

    return errors


# ── Local repository metadata ──────────────────────────────────
# The offline transaction installs from a flat file:// repository built out
# of the frozen objects. Its ``Packages`` index is assembled from the stanza
# bytes APT itself downloaded under a signed ``Release``, with only the
# ``Filename`` field rewritten to the local pool. Everything a dependency
# decision is made from — Depends, Conflicts, Provides, Size, SHA256 — is
# therefore upstream-signed content, not something this repository invented.
#
# There are no timestamps anywhere in the generated metadata, and no
# ``Release`` file is produced at all, so there is no clock in the build and
# nothing to classify as "mutable but harmless".


def packages_index(lock: dict, pool_dir: str) -> str:
    stanzas = []
    for obj in sorted(lock["apt"]["transaction"]["objects"],
                      key=lambda o: (o["name"], o["architecture"], o["version"])):
        stanza = obj.get("stanza")
        if not stanza:
            raise SystemExit(
                f"object {obj['name']}={obj['version']} carries no upstream stanza; "
                "the lock cannot generate local repository metadata"
            )
        lines = []
        for line in stanza.split("\n"):
            if line.startswith("Filename:"):
                lines.append(f"Filename: {pool_dir.rstrip('/')}/{obj['filename']}")
            else:
                lines.append(line)
        stanzas.append("\n".join(lines).rstrip("\n"))
    return "\n\n".join(stanzas) + "\n"


# ── Manifest comparison ────────────────────────────────────────


def compare_manifests(expected_text: str, actual_text: str) -> list[str]:
    """Package-by-package explanation of a final-state mismatch."""
    exp = {(e["name"], e["architecture"]): e["version"] for e in parse_manifest(expected_text)}
    act = {(e["name"], e["architecture"]): e["version"] for e in parse_manifest(actual_text)}
    lines = []
    for ident in sorted(act.keys() - exp.keys()):
        lines.append(f"UNEXPECTED INSTALLED  {ident[0]}:{ident[1]} {act[ident]}")
    for ident in sorted(exp.keys() - act.keys()):
        lines.append(f"UNEXPECTED MISSING    {ident[0]}:{ident[1]} {exp[ident]}")
    for ident in sorted(exp.keys() & act.keys()):
        if exp[ident] != act[ident]:
            lines.append(f"UNEXPECTED VERSION    {ident[0]}:{ident[1]} "
                         f"expected {exp[ident]}, found {act[ident]}")
    return lines


# ── Licence / source provenance ────────────────────────────────
# NOT a legal conclusion, and deliberately not shaped like one. This turns
# the lock into the inventory a redistribution review needs: for every frozen
# binary, which source package it came from, which repository, and where its
# own licence statement is — plus the cases where that statement is missing,
# which are the ones a reviewer most needs to see.
#
# The classes below group packages by the KIND of obligation their declared
# licences imply, so a reviewer can work through four groups instead of
# thirteen packages. Assigning a package to a group is a reading of what the
# package says about itself; it is not advice, and every group still requires
# review.

COPYLEFT_MARKERS = ("GPL", "LGPL", "AGPL", "MPL", "EPL", "CDDL")
PERMISSIVE_MARKERS = ("BSD", "MIT", "ISC", "Apache", "Artistic", "Zlib", "FSFUL", "custom")


def licence_class(obj) -> str:
    """Which review group a frozen object falls into."""
    cr = obj.get("copyright")
    if cr is None:
        return "no-copyright-file"
    declared = cr.get("declared_licenses") or []
    if not declared:
        return "copyright-file-not-machine-readable"
    text = " ".join(declared)
    if any(m in text for m in COPYLEFT_MARKERS):
        return "copyleft-declared"
    if any(m in text for m in PERMISSIVE_MARKERS):
        return "permissive-declared"
    return "unclassified"


CLASS_NOTES = {
    "copyleft-declared": (
        "Declares a reciprocal licence. Binary redistribution of these normally "
        "carries a source-availability obligation. REVIEW REQUIRED before any "
        "image containing them is published."
    ),
    "permissive-declared": (
        "Declares only permissive terms. Redistribution normally requires "
        "preserving notices. REVIEW REQUIRED to confirm notice handling."
    ),
    "copyright-file-not-machine-readable": (
        "Ships a copyright file that is not DEP-5, so no licence short name "
        "could be read from it mechanically. The file itself is present and "
        "hashed below. REVIEW REQUIRED by reading it."
    ),
    "no-copyright-file": (
        "Ships NO /usr/share/doc/<package>/copyright at all. Debian Policy "
        "expects one; these packages come from a third-party repository that "
        "does not provide it. The licence must be established from upstream "
        "rather than from the package. REVIEW REQUIRED, and this is the group "
        "to resolve first."
    ),
}


def licence_inventory(lock: dict) -> str:
    objects = sorted(lock["apt"]["transaction"]["objects"],
                     key=lambda o: (licence_class(o), o["name"]))
    repos = {r["id"]: r for r in lock["apt"]["repositories"]}

    groups: dict[str, list] = {}
    for obj in objects:
        groups.setdefault(licence_class(obj), []).append(obj)

    out = []
    w = out.append
    w("<!-- GENERATED — do not edit by hand.")
    w("     Regenerate with:")
    w("       scripts/appliance/deps/inputs.py licence-inventory \\")
    w("           scripts/appliance/deps/rpi4-arm64.inputs.json \\")
    w("           > docs/distribution/APPLIANCE_DEPENDENCY_LICENSING.md")
    w("-->")
    w("")
    w("# Appliance dependency licensing — LEGAL REVIEW REQUIRED")
    w("")
    w("**This is an inventory, not a legal conclusion, and not a clearance.**")
    w("")
    w("It exists so that a later redistribution review has exact facts to work")
    w("from: which third-party binaries a NodeGarden Appliance image would")
    w("carry, which source package each came from, which signed repository")
    w("authorized it, and where the package's own licence statement is. Nothing")
    w("here asserts that any of it may be redistributed.")
    w("")
    w("Nothing in this pass publishes a `.deb`, a source package, or an image.")
    w("The D2 public gate remains frozen.")
    w("")
    w("## What is inventoried")
    w("")
    w(f"The **{len(objects)} binary packages** the frozen dependency transaction")
    w("installs on top of the pinned Raspberry Pi OS base image.")
    w("")
    w("**The base image's own packages are NOT inventoried here.** The pinned")
    w(f"base already carries {lock['base']['package_count']} packages, and")
    w("redistributing Raspberry Pi OS itself is a separate question with its own")
    w("answer. This file covers only what NodeGarden's build adds.")
    w("")
    w(f"- Lock: `{lock['base']['manifest_file'].replace('.base-packages.txt', '.inputs.json')}`")
    w(f"- Lock digest: `{lock.get('digest', digest(lock))}`")
    w(f"- Base image: `{lock['base']['image_file']}`")
    w("")
    w("## Review groups")
    w("")
    for cls in ("no-copyright-file", "copyleft-declared",
                "copyright-file-not-machine-readable", "permissive-declared",
                "unclassified"):
        members = groups.get(cls)
        if not members:
            continue
        w(f"### {cls} ({len(members)})")
        w("")
        w(CLASS_NOTES.get(cls, "REVIEW REQUIRED."))
        w("")
        w("| Binary package | Version | Source package | Repository | Declared licences | Copyright file |")
        w("| --- | --- | --- | --- | --- | --- |")
        for obj in members:
            cr = obj.get("copyright")
            declared = ", ".join((cr or {}).get("declared_licenses") or []) or "—"
            if len(declared) > 60:
                declared = declared[:57] + "…"
            where = f"`{cr['path']}`" if cr else "**absent**"
            repo = repos.get(obj["repository"], {})
            origin = repo.get("origin") or obj["repository"]
            w(f"| `{obj['name']}` | `{obj['version']}` | `{obj['source_package']}` "
              f"| {origin} ({obj['repository']}) | {declared} | {where} |")
        w("")

    w("## Source package roll-up")
    w("")
    w("What a source-availability obligation would actually be measured in:")
    w("distinct SOURCE packages, not binaries. Several binaries here come from")
    w("one source.")
    w("")
    w("| Source package | Binary packages | Repository |")
    w("| --- | --- | --- |")
    by_source: dict[tuple, list] = {}
    for obj in objects:
        by_source.setdefault((obj["source_package"], obj["repository"]), []).append(obj["name"])
    for (src, repo_id), names in sorted(by_source.items()):
        repo = repos.get(repo_id, {})
        origin = repo.get("origin") or repo_id
        w(f"| `{src}` | {', '.join('`' + n + '`' for n in sorted(names))} | {origin} ({repo_id}) |")
    w("")

    w("## Where the bytes and the statements are")
    w("")
    w("Every frozen object is content-addressed in the local object store, and")
    w("every copyright file that exists is hashed in the lock. A reviewer can")
    w("read the exact statement that shipped, rather than a licence name")
    w("somebody transcribed.")
    w("")
    w("| Binary package | .deb SHA256 | Copyright SHA256 |")
    w("| --- | --- | --- |")
    for obj in sorted(objects, key=lambda o: o["name"]):
        cr = obj.get("copyright")
        w(f"| `{obj['name']}` | `{obj['sha256']}` "
          f"| {'`' + cr['sha256'] + '`' if cr else '— (no copyright file)'} |")
    w("")
    w("## What still has to happen")
    w("")
    w("Before any Appliance image is published:")
    w("")
    w("1. Resolve the `no-copyright-file` group from upstream sources.")
    w("2. Decide how source availability is offered for the copyleft group.")
    w("3. Decide how notices are preserved for the permissive group.")
    w("4. Answer the separate question of redistributing Raspberry Pi OS itself.")
    w("")
    w("None of the above is answered by this pass, and none of it is a blocker")
    w("for internal qualification builds, which are not published.")
    return "\n".join(out) + "\n"


# ── CLI ────────────────────────────────────────────────────────


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("canonicalize", help="rewrite a lock in canonical form")
    p.add_argument("lock", type=Path)
    p.add_argument("--check", action="store_true",
                   help="exit non-zero if the file is not already canonical")

    p = sub.add_parser("digest", help="print a lock's canonical digest")
    p.add_argument("lock", type=Path)

    p = sub.add_parser("verify", help="validate a lock and its digest")
    p.add_argument("lock", type=Path)
    p.add_argument("--quiet", action="store_true")

    p = sub.add_parser("packages-index", help="render local repository metadata")
    p.add_argument("lock", type=Path)
    p.add_argument("--pool-dir", required=True)

    p = sub.add_parser("manifest-hash", help="hash a canonical package manifest")
    p.add_argument("manifest", type=Path)

    p = sub.add_parser("licence-inventory",
                       help="render the LEGAL REVIEW REQUIRED dependency inventory")
    p.add_argument("lock", type=Path)

    p = sub.add_parser("compare", help="explain a final package-state mismatch")
    p.add_argument("expected", type=Path)
    p.add_argument("actual", type=Path)

    args = ap.parse_args(argv)

    if args.cmd == "canonicalize":
        lock = load(args.lock)
        text = dump(lock)
        if args.check:
            if args.lock.read_text(encoding="utf-8") != text:
                print(f"{args.lock} is not in canonical form", file=sys.stderr)
                return 1
            return 0
        args.lock.write_text(text, encoding="utf-8")
        return 0

    if args.cmd == "digest":
        print(digest(load(args.lock)))
        return 0

    if args.cmd == "verify":
        lock = load(args.lock)
        errors = validate(lock)
        if errors:
            print(f"dependency lock is invalid: {args.lock}", file=sys.stderr)
            for err in errors:
                print(f"  - {err}", file=sys.stderr)
            return 1
        if not args.quiet:
            print(f"{lock['schema']} {lock['target']} "
                  f"digest={lock.get('digest', digest(lock))} "
                  f"objects={len(lock['apt']['transaction']['objects'])}")
        return 0

    if args.cmd == "packages-index":
        sys.stdout.write(packages_index(load(args.lock), args.pool_dir))
        return 0

    if args.cmd == "manifest-hash":
        text = args.manifest.read_text(encoding="utf-8")
        entries = parse_manifest(text)
        canonical = manifest_text(entries)
        if canonical != text:
            print(f"{args.manifest} is not in canonical manifest form", file=sys.stderr)
            return 1
        print(manifest_hash(text))
        return 0

    if args.cmd == "licence-inventory":
        sys.stdout.write(licence_inventory(load(args.lock)))
        return 0

    if args.cmd == "compare":
        diff = compare_manifests(
            args.expected.read_text(encoding="utf-8"),
            args.actual.read_text(encoding="utf-8"),
        )
        for line in diff:
            print(line)
        return 1 if diff else 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
