#!/usr/bin/env python3
"""reconstruct.py — rebuilding the Appliance builder from frozen provenance.

    scripts/appliance/builder/reconstruct.py lock
    scripts/appliance/builder/reconstruct.py dockerfile
    scripts/appliance/builder/reconstruct.py package-state --image=REF
    scripts/appliance/builder/reconstruct.py compare       --candidate=REF

WHAT THIS IS FOR
----------------
D3.6.2A1 made the builder a frozen INPUT: a preserved OCI object that every
Appliance entry point verifies and consumes, and that nothing rebuilds. That
answered "which toolchain built this image". It left one question open:

    if the preserved object were lost, could the approved builder be
    reconstructed and independently checked?

This file answers that, and ONLY that. It is recovery and audit machinery. No
normal release path reaches it — build-appliance-image.sh,
qualify-appliance-image.sh, acquire-appliance-dependencies.sh and
deps/prove-offline-install.sh all still consume the preserved object and still
contain no `docker build` at all. Reconstruction is an explicit operator act,
run from reconstruct-appliance-builder.sh, and its output is deliberately
NEVER written to the authority tag.

THE TWO AUTHORITIES, AND WHY THEY ARE SEPARATE FILES
----------------------------------------------------
    appliance-builder.pin.json          WHAT the approved builder IS
    appliance-builder.reconstruct.json  HOW it can be built again

The pin is the identity authority and stays the only place the approved
config digest and diff_ids are written down. This lock never restates them;
it names the pin, and the comparison below reads the expectation FROM the pin.
Two files that both claim to know the builder's identity are two files that
can disagree, and the whole point of A1 was to stop having four of those.

WHAT THE LOCK FREEZES
---------------------
    base                the exact digest-pinned Debian OCI, plus the package
                        state it ships, so a substituted base is caught before
                        a single .deb is fetched
    snapshot            the historical Debian coordinate the transaction is
                        resolved against — service, timestamp, and the exact
                        archive/suite/component set
    transaction         the 14 explicitly requested packages at exact
                        versions, plus resolution pins for the full 46-package
                        closure they pull in
    expected            the final package count and canonical state hash

WHY THE SNAPSHOT COORDINATE IS TRUSTWORTHY
------------------------------------------
The base image carries `# http://snapshot.debian.org/archive/debian/...` as a
COMMENT in its sources file, which on its own is a hint, not evidence. It is
promoted to authority here because the same timestamp is independently
attested by the base image's own build command, recorded in its OCI history:

    # debian.sh --arch 'amd64' out/ 'trixie' '@1787529600'

and 1787529600 is exactly 2026-08-24T00:00:00Z. The comment and the build
invocation are two independent records of one coordinate.

THE TRANSACTION IS PURELY ADDITIVE, WHICH IS WHY THE LOCK IS SMALL
------------------------------------------------------------------
Measured against the exact base: 46 packages added, 0 removed, 0 upgraded, 0
downgraded. 78 + 46 = 124. The base is already exact, so the lock does not
restate all 124 packages as an install transaction — it freezes the 46-package
DELTA, which is the minimum exact transformation from the exact base to the
exact approved final state.

All three suites in the lock are load-bearing, and that was measured, not
assumed. python3.13-minimal and libpython3.13-minimal come only from
trixie-updates; fdisk, libfdisk1 and libexpat1 come only from trixie-security.
Dropping either suite makes the transaction unsatisfiable.

HOW EXACT VERSIONS ARE FORCED WITHOUT DISTORTING THE RESULT
-----------------------------------------------------------
The 14 requested packages go on the apt-get command line, exactly as the
source Dockerfile has them, so they land MANUALLY installed. The other 32 are
constrained by a temporary apt preferences file rather than by being added to
that command line.

That distinction is not cosmetic. Naming all 46 on the command line would mark
all 46 manual, and /var/lib/apt/extended_states — a real file in the real
image — would then differ from the approved builder. The pin file and the
preferences file are both removed inside the same RUN layer, so neither
survives into the reconstructed filesystem.

NETWORK MODEL
-------------
Reconstruction reaches exactly one host: the snapshot service named in the
lock. `docker build` runs with the daemon's normal networking because apt must
fetch; every other docker operation here — create, export, save, inspect — is
a local-store operation, and every container this file starts runs with
--network=none.

There is no live deb.debian.org resolution anywhere. The generated Dockerfile
replaces the base image's sources file with snapshot URLs before the first
`apt-get update`, and restores the original afterwards so the reconstructed
filesystem matches the approved one.

WHAT RECONSTRUCTION CAN AND CANNOT REPRODUCE
--------------------------------------------
It reproduces the package state, the filesystem and the runtime config. It
does NOT reproduce the approved config digest, and that is a fact about the
approved object rather than a defect in this tool.

The A1 config blob contains:

    "created": "2026-08-25T18:04:24.231154708+02:00"

a nanosecond wall-clock reading, with a local timezone offset, of the moment
BuildKit finished that RUN on one developer's laptop. It is hashed into the
config digest. It is not derivable from the base image, the snapshot, or the
Dockerfile, and no future build will ever produce it again. The same class of
build metadata — per-file mtimes — decides the second layer's diff_id.

TWO IDENTITIES, REPORTED SEPARATELY AND NEVER CONFLATED
-------------------------------------------------------
    exact_object_identity_match     candidate vs appliance-builder.pin.json
    semantic_reconstruction_match   candidate vs this lock

Three outcomes, named so that none of them reads as "the same builder":

    EXACT_OBJECT             it IS the approved object
    SEMANTICALLY_EQUIVALENT  a validated RECOVERY CANDIDATE — reproduces the
                             contract, is NOT the approved object, is NOT
                             eligible for a release
    DRIFT                    it does not reproduce the contract

SEMANTICALLY_EQUIVALENT exits zero, because establishing recoverability is the
entire job of this command. It is not a promotion: the caller prints that
plainly, the A1 gate still refuses the candidate, and there is no code path
here that could put one into a release.

WHY THIS WORKS WITH THE APPROVED BUILDER GONE
---------------------------------------------
Both authorities are files in the repository. `compare` measures the candidate
and checks it against the pin and this lock; it never reads
nodegarden/appliance-builder:1 and never reads the preserved archive. That is
deliberate and it is the point — a recovery mechanism that needed the object
it is recovering would be theatre. (`--cross-check` can additionally diff
against a live reference for per-path detail, but it is optional and never
affects the verdict.)

TEST OVERRIDES
--------------
NG_APPLIANCE_DOCKER              the docker binary to invoke
NG_APPLIANCE_BUILDER_RECONSTRUCT the lock file to read
NG_APPLIANCE_BUILDER_PIN         the pin file to compare against

As in builder.py, an override changes WHERE this looks, never WHAT it demands.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import builder  # noqa: E402  (same directory; the identity authority)

LOCK_DEFAULT = Path(__file__).resolve().parent / "appliance-builder.reconstruct.json"
SCHEMA = "nodegarden/appliance-builder-reconstruction/v1"

# The reference the reconstruction is NEVER allowed to write to. A candidate
# that landed here would overwrite the verified builder every entry point
# consumes, which is the one outcome a recovery tool must not be able to cause.
PROTECTED_REFERENCES = frozenset({
    builder.DEFAULT_IMAGE,
    "nodegarden/appliance-builder",
    "nodegarden/appliance-builder:latest",
})

# Paths Docker injects into an exported container filesystem. They are
# properties of the export, not of the image, and they are excluded from both
# sides identically.
EXPORT_ARTIFACTS = frozenset({
    ".dockerenv", "etc/hosts", "etc/hostname", "etc/resolv.conf",
})

# The ONLY paths whose CONTENT may differ between the approved builder and a
# reconstruction of it. Each one is an exact path, not a wildcard, and each is
# here because the real reconstruction demonstrably differed on it — nothing is
# excluded speculatively.
#
# Note what stays measured even for these: existence, object type, mode,
# ownership, symlink target and xattrs. Only the bytes are allowed to vary. A
# generated file that disappears, changes mode, or changes owner still fails.
#
# /var/log/{btmp,lastlog,wtmp} are deliberately NOT here: they come from the
# base image, they matched exactly, and they stay under the fingerprint.
GENERATED_CONTENT_PATHS = {
    "var/log/apt/history.log":
        "apt's own transaction journal. Records Start-Date/End-Date and the "
        "verbatim command line, so it differs by construction: the "
        "reconstruction asks for the same packages in version-pinned form. "
        "Its Install: line — the actual resolved closure — is byte-identical.",
    "var/log/apt/term.log":
        "the captured terminal output of the same transaction, timestamped.",
    "var/log/apt/eipp.log.xz":
        "apt's compressed EDSP/EIPP solver trace for the transaction.",
    "var/log/dpkg.log":
        "dpkg's per-action journal, one wall-clock timestamp per line.",
    "var/log/alternatives.log":
        "update-alternatives' journal, likewise timestamped per action.",
    "var/cache/ldconfig/aux-cache":
        "ldconfig's binary auxiliary cache, regenerated by the last trigger "
        "run and keyed on inode/mtime of the libraries it saw.",
}

# The canonical forms are versioned so that changing what equivalence MEANS is
# a visible, deliberate edit rather than a silent reinterpretation of a hash.
ROOTFS_SCHEMA = "nodegarden/appliance-builder/rootfs/v1"
RUNTIME_CONFIG_SCHEMA = "nodegarden/appliance-builder/runtime-config/v1"


class ReconstructError(Exception):
    """Same three-part shape as builder.BuilderError and the shell's app_fail."""

    def __init__(self, what: str, why: str = "", fix: str = ""):
        super().__init__(what)
        self.what, self.why, self.fix = what, why, fix


# ══ The lock ═══════════════════════════════════════════════════

def _require(doc: dict, path: str, kind: type, where: str):
    node = doc
    for key in path.split("."):
        if not isinstance(node, dict) or key not in node:
            raise ReconstructError(
                f"The builder reconstruction lock is missing {path}: {where}",
                "A lock that does not fix every reconstruction input is not a lock.",
                "",
            )
        node = node[key]
    if not isinstance(node, kind) or (kind in (str, list, dict) and not node):
        raise ReconstructError(
            f"The builder reconstruction lock has an empty or wrong-typed {path}: {where}",
            f"Expected a non-empty {kind.__name__}.",
            "",
        )
    return node


def load_lock(path: Path | None = None) -> dict:
    lock_path = path or Path(
        os.environ.get("NG_APPLIANCE_BUILDER_RECONSTRUCT") or LOCK_DEFAULT
    )
    try:
        doc = json.loads(lock_path.read_text())
    except FileNotFoundError as exc:
        raise ReconstructError(
            f"The builder reconstruction lock is missing: {lock_path}", "", ""
        ) from exc
    except json.JSONDecodeError as exc:
        raise ReconstructError(
            f"The builder reconstruction lock is not valid JSON: {lock_path}",
            str(exc), "",
        ) from exc

    if doc.get("schema") != SCHEMA:
        raise ReconstructError(
            f"Unknown builder reconstruction schema: {doc.get('schema')!r}",
            f"This tool implements {SCHEMA}.",
            "",
        )

    where = str(lock_path)
    digest = _require(doc, "base.digest", str, where)
    if not digest.startswith("sha256:") or len(digest) != 71:
        raise ReconstructError(
            f"The lock's base digest is not a sha256 OCI digest: {digest!r}",
            "Reconstruction starts from an exact base image or it starts from "
            "nothing in particular.",
            "",
        )
    _require(doc, "base.reference", str, where)
    _require(doc, "base.package_state_sha256", str, where)
    _require(doc, "base.package_count", int, where)

    _require(doc, "snapshot.service", str, where)
    _require(doc, "snapshot.timestamp", str, where)
    _require(doc, "snapshot.keyring", str, where)
    archives = _require(doc, "snapshot.archives", list, where)
    for archive in archives:
        for field in ("name", "suites", "components"):
            if not archive.get(field):
                raise ReconstructError(
                    f"A snapshot archive in the lock is missing {field}: {where}",
                    "", "",
                )

    _require(doc, "transaction.options", list, where)
    _require(doc, "transaction.requested", list, where)
    _require(doc, "transaction.resolution_pins", list, where)
    for entry in doc["transaction"]["requested"]:
        if not entry.get("package") or not entry.get("version"):
            raise ReconstructError(
                f"A requested package in the lock has no exact version: {where}",
                "An unpinned package version is a package that can drift.",
                "",
            )
    for entry in doc["transaction"]["resolution_pins"]:
        for field in ("package", "version", "architecture"):
            if not entry.get(field):
                raise ReconstructError(
                    f"A resolution pin in the lock is missing {field}: {where}", "", ""
                )

    _require(doc, "expected.package_count", int, where)
    _require(doc, "expected.package_state_sha256", str, where)
    _require(doc, "expected.rootfs_path_count", int, where)
    _require(doc, "expected.rootfs_fingerprint_sha256", str, where)
    _require(doc, "expected.runtime_config_fingerprint_sha256", str, where)
    # The canonical forms are versioned, and a lock written against a
    # different version of "what equivalence means" must not be silently
    # compared against this one.
    for field, schema in (("expected.rootfs_schema", ROOTFS_SCHEMA),
                          ("expected.runtime_config_schema", RUNTIME_CONFIG_SCHEMA)):
        if _require(doc, field, str, where) != schema:
            raise ReconstructError(
                f"The lock was written against a different canonical form: {field}",
                f"This tool implements {schema}.",
                "Re-derive the reconstruction authority.",
            )
    # Every tolerated path must carry a written rationale, so that widening
    # the allowlist is never a one-word edit.
    allowed = _require(doc, "expected.generated_content_paths", dict, where)
    if set(allowed) != set(GENERATED_CONTENT_PATHS):
        raise ReconstructError(
            "The lock's generated-content allowlist is not the implemented one",
            f"lock: {sorted(allowed)}\n    code: {sorted(GENERATED_CONTENT_PATHS)}",
            "These must agree: the allowlist decides what a fingerprint tolerates.",
        )
    for path, why in allowed.items():
        if not str(why).strip():
            raise ReconstructError(
                f"The lock tolerates {path} without saying why", "", "")
    _require(doc, "identity_authority", str, where)
    return doc


def pin_for(lock: dict, lock_path: Path | None = None) -> dict:
    """The identity the reconstruction is measured against.

    Read from the PIN, never from the lock: the lock deliberately does not
    restate the approved digests, so there is exactly one place they live."""
    base = (lock_path or LOCK_DEFAULT).resolve().parent
    override = os.environ.get("NG_APPLIANCE_BUILDER_PIN")
    return builder.load_pin(Path(override) if override else base / lock["identity_authority"])


# ══ The generated reconstruction Dockerfile ════════════════════

def _sources_block(lock: dict) -> list[str]:
    service = lock["snapshot"]["service"].rstrip("/")
    stamp = lock["snapshot"]["timestamp"]
    keyring = lock["snapshot"]["keyring"]
    lines: list[str] = []
    for i, archive in enumerate(lock["snapshot"]["archives"]):
        if i:
            lines.append("")
        lines += [
            "Types: deb",
            f"URIs: {service}/{archive['name']}/{stamp}",
            f"Suites: {' '.join(archive['suites'])}",
            f"Components: {' '.join(archive['components'])}",
            f"Signed-By: {keyring}",
        ]
    return lines


def dockerfile(lock: dict) -> str:
    """The reconstruction Dockerfile, generated from the lock.

    GENERATED, and never checked in, because the checked-in
    scripts/appliance/runner/Dockerfile has a job this cannot take from it:
    its RUN text is embedded verbatim in the approved builder's own OCI
    history, so it is the last artifact in the tree that still corresponds
    byte-for-byte to what the approved builder actually executed. Editing it
    into snapshot form would destroy that correspondence to make a recovery
    path marginally shorter.

    Generating instead also keeps package authority in one file. Nothing here
    names a package or a version that is not read out of the lock."""
    requested = " ".join(
        f"{e['package']}={e['version']}" for e in lock["transaction"]["requested"]
    )
    options = " ".join(lock["transaction"]["options"])

    pins: list[str] = []
    for entry in lock["transaction"]["resolution_pins"]:
        pins += [
            f"Package: {entry['package']}",
            f"Pin: version {entry['version']}",
            "Pin-Priority: 1001",
            "",
        ]

    def write(path: str, lines: list[str]) -> str:
        """One `printf` per generated file.

        Not a heredoc: every step below is joined into a single continued
        shell command, and a heredoc's body cannot survive line-joining — it
        would come out with the continuation punctuation appended to each of
        its content lines. Every line is shell-quoted individually, so no
        package version or URL can be reinterpreted as syntax."""
        args = " \\\n         ".join(shlex.quote(line) for line in lines)
        return f"printf '%s\\n' \\\n         {args} \\\n      > {path}"

    steps: list[str] = []
    steps += ["cp /etc/apt/sources.list.d/debian.sources /var/tmp/ng.sources.orig"]
    steps += [write("/etc/apt/sources.list.d/debian.sources", _sources_block(lock))]
    steps += [write("/etc/apt/preferences.d/99-nodegarden-reconstruct", pins)]
    steps += [write("/etc/apt/apt.conf.d/99-nodegarden-reconstruct", [
        # A snapshot's Release file is historical by definition, so its
        # Valid-Until is expected to be in the past and is not evidence of
        # anything wrong. Signature verification stays ON.
        'Acquire::Check-Valid-Until "false";',
        'Acquire::Retries "5";',
    ])]
    steps += [
        "apt-get update",
        f"apt-get install {options} {requested}",
        # Put the base image's own sources back and drop the reconstruction
        # scaffolding, all inside this one layer, so none of it reaches the
        # reconstructed filesystem.
        "mv /var/tmp/ng.sources.orig /etc/apt/sources.list.d/debian.sources",
        "rm -f /etc/apt/preferences.d/99-nodegarden-reconstruct"
        " /etc/apt/apt.conf.d/99-nodegarden-reconstruct",
        "rm -rf /var/lib/apt/lists/*",
    ]

    # `set -eux` above makes `;` as strict as `&&`, and keeps the heredocs
    # readable — a heredoc cannot be followed by `&&` on the same line.
    body = "; \\\n    ".join(steps)
    return "\n".join([
        "# GENERATED by scripts/appliance/builder/reconstruct.py — do not edit, do not commit.",
        "#",
        "# Reconstructs the approved Appliance builder from frozen provenance:",
        f"#   base      {lock['base']['reference']}@{lock['base']['digest']}",
        f"#   snapshot  {lock['snapshot']['service']} @ {lock['snapshot']['timestamp']}",
        f"#   packages  {len(lock['transaction']['requested'])} requested, "
        f"{len(lock['transaction']['resolution_pins'])} pinned",
        "#",
        "# Every package name and version below is read from",
        "# appliance-builder.reconstruct.json. There is no second authority.",
        f"FROM {lock['base']['reference']}@{lock['base']['digest']}",
        "",
        f"RUN set -eux; \\\n    {body}",
        "",
        'ENTRYPOINT ["/bin/bash"]',
        "",
    ])


# ══ Measuring an image ═════════════════════════════════════════

def _docker(args: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(
        [builder.docker_bin(), *args],
        stdout=kw.pop("stdout", subprocess.PIPE),
        stderr=subprocess.PIPE, check=False, **kw,
    )


def package_state(reference: str) -> tuple[int, str, list[tuple[str, str, str]]]:
    """Canonical dpkg state of an image, measured offline.

    Sorted on the whole (package, version, architecture) tuple and rendered as
    tab-separated lines with a trailing newline; the sha256 is over those
    bytes. Deterministic across hosts, which a `dpkg-query` ordering that
    inherited the caller's locale would not be."""
    proc = _docker([
        "run", "--rm", "--pull=never", "--network=none", "--entrypoint", "/bin/sh",
        reference, "-c",
        r"dpkg-query -W -f='${Package}\t${Version}\t${Architecture}\n'",
    ])
    if proc.returncode != 0:
        raise ReconstructError(
            f"Could not read the package state of {reference}",
            proc.stderr.decode(errors="replace").strip(), "",
        )
    rows = sorted(
        tuple(line.split("\t"))
        for line in proc.stdout.decode().splitlines() if line.strip()
    )
    blob = "".join(f"{p}\t{v}\t{a}\n" for p, v, a in rows).encode()
    return len(rows), hashlib.sha256(blob).hexdigest(), rows


def rootfs_inventory(reference: str) -> dict[str, dict]:
    """Every path in an image's merged filesystem, with its full contract.

    Taken from `docker export` of a CREATED — never started — container, so
    nothing a running container would write is in the picture. The container
    is never started and has no network.

    WHAT IS RECORDED, and what is deliberately not:

        type, mode, uid, gid          the access contract
        size, sha256 (regular files)  the content
        link target                   for symlinks and hard links
        device major/minor            for character and block devices
        xattrs                        SCHILY.xattr.*, which is how file
                                      CAPABILITIES travel

    Not recorded: mtime, ctime, inode numbers, allocation layout. Those
    describe when and how a filesystem was written, not what it is. mtime in
    particular is the field that decides diff_ids and says nothing whatever
    about whether two builders behave identically, so it is measured
    separately and never enters the fingerprint.

    ON XATTRS, ACLs AND CAPABILITIES — measured, not assumed:

    File capabilities DO survive into this record. Verified with a positive
    control: a binary given cap_net_raw+ep appears here as
    SCHILY.xattr.security.capability, through both `docker export` and the
    layer blobs. So the approved builder carrying zero xattrs is a fact about
    the builder, not a blind spot in this reader.

    POSIX ACLs do NOT survive image construction at all in this toolchain —
    an ACL set during a build is already gone from the running container, not
    merely absent from the tar. There is therefore nothing for this to
    capture, and that is a property of Docker/BuildKit layers rather than of
    this function."""
    created = _docker(["create", "--network=none", "--pull=never", reference])
    if created.returncode != 0:
        raise ReconstructError(
            f"Could not create a container from {reference}",
            created.stderr.decode(errors="replace").strip(), "",
        )
    container = created.stdout.decode().strip()
    try:
        proc = subprocess.Popen(
            [builder.docker_bin(), "export", container],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        assert proc.stdout is not None
        inventory: dict[str, dict] = {}
        with tarfile.open(fileobj=proc.stdout, mode="r|*") as tar:
            for member in tar:
                name = member.name.lstrip("./")
                if not name or name in EXPORT_ARTIFACTS:
                    continue
                entry = {
                    "type": (
                        "file" if member.isreg() else
                        "dir" if member.isdir() else
                        "symlink" if member.issym() else
                        "hardlink" if member.islnk() else
                        "chr" if member.ischr() else
                        "blk" if member.isblk() else
                        "fifo" if member.isfifo() else "other"
                    ),
                    "mode": member.mode & 0o7777,
                    "uid": member.uid,
                    "gid": member.gid,
                    "link": member.linkname,
                    "xattrs": {
                        k[len("SCHILY.xattr."):]: v.encode(
                            "utf-8", "surrogateescape"
                        ).hex()
                        for k, v in sorted(member.pax_headers.items())
                        if k.startswith("SCHILY.xattr.")
                    },
                    "device": (
                        f"{member.devmajor},{member.devminor}"
                        if member.ischr() or member.isblk() else ""
                    ),
                    "mtime": int(member.mtime),
                }
                if member.isreg():
                    digest = hashlib.sha256()
                    handle = tar.extractfile(member)
                    if handle is not None:
                        for chunk in iter(lambda: handle.read(1 << 20), b""):
                            digest.update(chunk)
                    entry["size"] = member.size
                    entry["sha256"] = digest.hexdigest()
                inventory[name] = entry
        proc.wait()
        if proc.returncode != 0:
            raise ReconstructError(
                f"Could not export the filesystem of {reference}",
                (proc.stderr.read() if proc.stderr else b"").decode(errors="replace").strip(),
                "",
            )
        return inventory
    finally:
        _docker(["rm", "-f", container], stdout=subprocess.DEVNULL)


def canonical_rootfs(inventory: dict[str, dict]) -> tuple[str, str]:
    """One deterministic text rendering of a builder rootfs, and its sha256.

    Sorted by path in byte order, one tab-separated record per path, trailing
    newline. Deterministic across hosts and locales, which anything that
    inherited the caller's collation would not be.

    For the six allowlisted generated paths, size and content hash are
    replaced by a literal marker. Everything else about them — that they
    exist, their type, mode, ownership, xattrs — is still in the hash."""
    lines = [ROOTFS_SCHEMA]
    for path in sorted(inventory):
        e = inventory[path]
        if path in GENERATED_CONTENT_PATHS:
            size = sha = "<generated>"
        else:
            size = str(e["size"]) if "size" in e else "-"
            sha = e.get("sha256", "-")
        xattrs = ",".join(f"{k}={v}" for k, v in sorted(e["xattrs"].items())) or "-"
        lines.append("\t".join([
            path, e["type"], format(e["mode"], "04o"), str(e["uid"]), str(e["gid"]),
            size, sha, e["link"] or "-", e["device"] or "-", xattrs,
        ]))
    text = "\n".join(lines) + "\n"
    return text, hashlib.sha256(text.encode()).hexdigest()


def image_config(reference: str) -> dict:
    """The image's own config blob, verified against the digest it is filed
    under — the same rule builder.py applies, for the same reason."""
    handle, identity = builder.observed_identity(reference)
    # Same directory, same identity model: the streamed single-member read is
    # builder.py's, so that the config blob this file reasons about is the
    # exact one the gate verified rather than a second opinion about it.
    raw = builder._save_member(
        handle, "blobs/sha256/" + identity["config_digest"].split(":")[1]
    )
    return json.loads(raw.decode())


def canonical_runtime_config(cfg: dict) -> tuple[str, str]:
    """The builder's RUNTIME contract, canonicalized, and its sha256.

    The complete OCI `config` dictionary is taken, not a hand-picked subset,
    so a field nobody thought about — StopSignal, Healthcheck, Shell, User,
    Volumes — cannot change unnoticed.

    Empty TOP-LEVEL values are dropped, because an absent key and a key set
    to null, "", [] or {} are the same runtime contract, and treating them as
    different would make this fingerprint a report on JSON encoding rather
    than on behaviour.

    The pruning is deliberately shallow. OCI declares a volume as a path
    mapped to an EMPTY object — {"Volumes": {"/data": {}}} — so recursing
    would delete the inner {}, then find Volumes itself empty, and erase a
    real declaration on the way past.

    Deliberately EXCLUDED, because they describe construction rather than the
    runtime builder: `created`, the whole `history` array, and
    `rootfs.diff_ids`. Those belong to exact-object identity, which the pin
    already owns."""
    config = cfg.get("config") or {}
    config = {k: v for k, v in sorted(config.items())
              if v not in (None, "", [], {})}

    body = {
        "architecture": cfg.get("architecture"),
        "os": cfg.get("os"),
        "variant": cfg.get("variant"),
        "os.version": cfg.get("os.version"),
        "config": config,
    }
    body = {k: v for k, v in body.items() if v not in (None, "", [], {})}
    text = (
        RUNTIME_CONFIG_SCHEMA + "\n"
        + json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    )
    return text, hashlib.sha256(text.encode()).hexdigest()


def semantic_fingerprint(reference: str) -> dict:
    """Everything a reconstruction is held to, measured from one image."""
    count, pkg_sha, _ = package_state(reference)
    inventory = rootfs_inventory(reference)
    _, rootfs_sha = canonical_rootfs(inventory)
    _, config_sha = canonical_runtime_config(image_config(reference))
    return {
        "package_count": count,
        "package_state_sha256": pkg_sha,
        "rootfs_path_count": len(inventory),
        "rootfs_schema": ROOTFS_SCHEMA,
        "rootfs_fingerprint_sha256": rootfs_sha,
        "runtime_config_schema": RUNTIME_CONFIG_SCHEMA,
        "runtime_config_fingerprint_sha256": config_sha,
    }


# ══ Comparison ═════════════════════════════════════════════════

# Outcomes, named so that none of them can be read as "it is the same
# builder". Exactly one is the approved object; one is a recovery candidate;
# one is a failure.
EXACT_OBJECT = "EXACT_OBJECT"
SEMANTICALLY_EQUIVALENT = "SEMANTICALLY_EQUIVALENT"
DRIFT = "DRIFT"

SEMANTIC_FIELDS = ("type", "mode", "uid", "gid", "link", "device", "xattrs",
                   "size", "sha256")


def _field_diffs(a: dict, b: dict, path: str) -> list[str]:
    """Which fields of one path disagree, honouring the content allowlist."""
    fields = [f for f in SEMANTIC_FIELDS if a.get(f) != b.get(f)]
    if path in GENERATED_CONTENT_PATHS:
        fields = [f for f in fields if f not in ("size", "sha256")]
    return fields


def compare(candidate: str, lock: dict, pin: dict, *,
            cross_check: str | None = None) -> dict:
    """Measure a reconstructed candidate against the CHECKED-IN authorities.

    This is the part that makes A2 a real recovery mechanism: neither half of
    the answer needs the approved builder to be present.

        exact object identity   candidate  vs  appliance-builder.pin.json
        semantic equivalence    candidate  vs  appliance-builder.reconstruct.json

    Both authorities are files in the repository. If Docker's image store is
    empty and the preserved archive is gone — the exact disaster this command
    exists for — a candidate can still be validated in full.

    `cross_check` optionally ALSO measures a live reference, which is useful
    while the approved builder still exists, but it is never required and
    never changes the verdict."""
    got = semantic_fingerprint(candidate)
    expected = lock["expected"]

    axes = {
        "package_count": (expected["package_count"], got["package_count"]),
        "package_state": (expected["package_state_sha256"],
                          got["package_state_sha256"]),
        "rootfs": (expected["rootfs_fingerprint_sha256"],
                   got["rootfs_fingerprint_sha256"]),
        "runtime_config": (expected["runtime_config_fingerprint_sha256"],
                           got["runtime_config_fingerprint_sha256"]),
    }
    semantic_match = all(want == have for want, have in axes.values())

    _, observed = builder.observed_identity(candidate)
    pinned = pin["identity"]
    exact = {
        "authority_source": "appliance-builder.pin.json",
        "expected": {"config_digest": pinned["config_digest"],
                     "diff_ids": pinned["diff_ids"],
                     "architecture": pinned["architecture"], "os": pinned["os"]},
        "actual": observed,
        "config_digest_matches": pinned["config_digest"] == observed["config_digest"],
        "diff_ids_match": pinned["diff_ids"] == observed["diff_ids"],
        "shared_diff_id_indexes": [
            i for i, (x, y) in enumerate(zip(pinned["diff_ids"], observed["diff_ids"]))
            if x == y
        ],
    }
    exact["match"] = (exact["config_digest_matches"] and exact["diff_ids_match"]
                      and pinned["architecture"] == observed["architecture"]
                      and pinned["os"] == observed["os"])

    report = {
        "candidate": candidate,
        "exact_object_identity": exact,
        "semantic_reconstruction": {
            "authority_source": "appliance-builder.reconstruct.json",
            "expected": {
                "package_count": expected["package_count"],
                "package_state_sha256": expected["package_state_sha256"],
                "rootfs_path_count": expected["rootfs_path_count"],
                "rootfs_fingerprint_sha256": expected["rootfs_fingerprint_sha256"],
                "runtime_config_fingerprint_sha256":
                    expected["runtime_config_fingerprint_sha256"],
            },
            "actual": got,
            "axes": {k: {"expected": w, "actual": h, "matches": w == h}
                     for k, (w, h) in axes.items()},
            "match": semantic_match,
        },
        "exact_object_identity_match": exact["match"],
        "semantic_reconstruction_match": semantic_match,
    }

    # Optional, never load-bearing: a live diff against the approved object,
    # for an operator who still has it and wants the per-path detail.
    if cross_check:
        a_inv = rootfs_inventory(cross_check)
        b_inv = rootfs_inventory(candidate)
        semantic_diffs, generated_diffs, mtime_only = [], [], 0
        for path in sorted(set(a_inv) & set(b_inv)):
            fields = _field_diffs(a_inv[path], b_inv[path], path)
            if fields:
                record = {"path": path, "fields": fields,
                          "reference": {f: a_inv[path].get(f) for f in fields},
                          "candidate": {f: b_inv[path].get(f) for f in fields}}
                semantic_diffs.append(record)
            elif path in GENERATED_CONTENT_PATHS and (
                    a_inv[path].get("sha256") != b_inv[path].get("sha256")):
                generated_diffs.append(path)
            elif a_inv[path]["mtime"] != b_inv[path]["mtime"]:
                mtime_only += 1
        report["cross_check"] = {
            "reference": cross_check,
            "only_in_reference": sorted(set(a_inv) - set(b_inv)),
            "only_in_candidate": sorted(set(b_inv) - set(a_inv)),
            "semantic_differences": semantic_diffs,
            "generated_content_differences": generated_diffs,
            "mtime_only_differences": mtime_only,
        }
    return report


def verdict(report: dict) -> tuple[str, str]:
    """Exactly one of three outcomes, with no wording that blurs them."""
    if not report["semantic_reconstruction_match"]:
        axes = report["semantic_reconstruction"].get("axes", {})
        failed = [k for k, v in axes.items() if not v["matches"]] or ["semantics"]
        return DRIFT, (
            "the candidate does not satisfy the checked-in reconstruction "
            f"contract ({', '.join(failed)})"
        )
    if report["exact_object_identity_match"]:
        return EXACT_OBJECT, (
            "the candidate IS the approved builder object: config digest and "
            "ordered diff_ids reproduce exactly"
        )
    return SEMANTICALLY_EQUIVALENT, (
        "the candidate satisfies the reconstruction contract but is NOT the "
        "approved OCI object"
    )


# ══ CLI ════════════════════════════════════════════════════════

def assert_not_protected(reference: str) -> None:
    if reference in PROTECTED_REFERENCES or reference.split("@")[0] in PROTECTED_REFERENCES:
        raise ReconstructError(
            f"Refusing to write a reconstructed builder to {reference}",
            "That reference is the authority every Appliance entry point "
            "verifies and consumes. A reconstruction is a CANDIDATE — it is "
            "evidence about the approved builder, never a replacement for it.",
            "Use a pass-owned tag, e.g. nodegarden/appliance-builder-candidate:<stamp>.",
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="reconstruct.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("lock", "dockerfile"):
        sub.add_parser(name).add_argument("--lock")

    p = sub.add_parser("package-state")
    p.add_argument("--image", required=True)
    p.add_argument("--lock")

    p = sub.add_parser("assert-writable")
    p.add_argument("--tag", required=True)

    p = sub.add_parser("semantic-fingerprint")
    p.add_argument("--image", required=True)
    p.add_argument("--lock")

    p = sub.add_parser("canonical-rootfs")
    p.add_argument("--image", required=True)
    p.add_argument("--lock")

    p = sub.add_parser("compare")
    p.add_argument("--candidate", required=True)
    p.add_argument("--cross-check")
    p.add_argument("--lock")
    p.add_argument("--report")

    args = parser.parse_args(argv)
    lock_path = Path(args.lock) if getattr(args, "lock", None) else None

    try:
        if args.command == "lock":
            print(json.dumps(load_lock(lock_path), indent=2, ensure_ascii=False))
        elif args.command == "dockerfile":
            sys.stdout.write(dockerfile(load_lock(lock_path)))
        elif args.command == "assert-writable":
            assert_not_protected(args.tag)
            print(args.tag)
        elif args.command == "package-state":
            count, sha, rows = package_state(args.image)
            print(json.dumps({
                "image": args.image, "package_count": count,
                "package_state_sha256": sha,
                "packages": [
                    {"package": p, "version": v, "architecture": a} for p, v, a in rows
                ],
            }, indent=2))
        elif args.command == "semantic-fingerprint":
            print(json.dumps(semantic_fingerprint(args.image), indent=2))
        elif args.command == "canonical-rootfs":
            text, sha = canonical_rootfs(rootfs_inventory(args.image))
            sys.stdout.write(text)
            print(f"# sha256={sha}", file=sys.stderr)
        elif args.command == "compare":
            lock = load_lock(lock_path)
            report = compare(
                args.candidate, lock, pin_for(lock, lock_path),
                cross_check=args.cross_check,
            )
            outcome, why = verdict(report)
            report["outcome"], report["outcome_reason"] = outcome, why
            text = json.dumps(report, indent=2)
            if args.report:
                Path(args.report).write_text(text + "\n")
            print(text)
            # A candidate that satisfies the reconstruction contract is a
            # successful RECOVERY, so it exits zero — that is what this
            # command exists to establish. It is emphatically not a promotion:
            # the caller prints the warning, and the A1 gate still refuses it.
            return 0 if outcome in (EXACT_OBJECT, SEMANTICALLY_EQUIVALENT) else 2
    except (ReconstructError, builder.BuilderError) as err:
        print(f"\n✗ {err.what}", file=sys.stderr)
        if err.why:
            print(f"\n  {err.why}", file=sys.stderr)
        if err.fix:
            print(f"\n  {err.fix}", file=sys.stderr)
        print(file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
