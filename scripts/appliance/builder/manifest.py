#!/usr/bin/env python3
"""manifest.py — what exact inputs and authorities one Appliance build admitted.

    scripts/appliance/builder/manifest.py build    --admission=F --repo=D --out=F
    scripts/appliance/builder/manifest.py digest   MANIFEST
    scripts/appliance/builder/manifest.py validate MANIFEST
    scripts/appliance/builder/manifest.py qualify  --manifest=F --recorded-sha256=S
                                                   [--repo=D]
    scripts/appliance/builder/manifest.py fingerprint --repo=D
    scripts/appliance/builder/manifest.py schema

WHAT THIS FILE IS
-----------------
D3.6.1 froze the foundation, the dependency transaction and the payload.
D3.6.2 froze the builder, the emulator and the machine, and D3.6.2D wrote
down what those three gates actually observed. Between them they answer
"which factory ran" and "which packages went in", and neither answers the
question an auditor asks first:

    WHICH EXACT INPUTS WERE ADMITTED TO THIS TRANSFORMATION,
    UNDER WHICH RULES, WITH WHICH PARAMETERS?

That answer was spread across a build log, four checked-in authorities and a
sidecar written after the image existed. This file makes it one document,
written BEFORE the image is touched.

THE RULE THIS FILE EXISTS TO ENFORCE
------------------------------------
    A MANIFEST IS AN ADMISSION DECISION, NOT A DESCRIPTION.

The production sequence is: verify the input, capture what the verification
measured, build the manifest out of those measurements, freeze its exact
bytes, and only then let the build mutate anything. A manifest assembled
afterwards by inspecting whatever happens to be lying around would be a
plausible story about a build rather than the contract it ran under.

So nothing here measures a content input for itself. Every content identity
arrives in the ADMISSION RECORD, written by the stage whose verification
gated the build:

    stage_cache_upstream      the base image's sha256, after the cached bytes
                              were re-hashed against the checked-in pin
    stage_admit_inputs        the dependency objects' total bytes, after all
                              of them were re-hashed against the lock
    the payload preflight     the whole-payload identity, computed over the
                              directory this build stakes its output on

What this file does with them is REFUSE. Each measured value is held against
the authority that is supposed to fix it, and a disagreement produces no
manifest — and therefore no build.

AUTHORITY, CONTENT, PARAMETER
-----------------------------
Three different kinds of fact, kept apart because they fail differently:

    authority     WHICH RULES APPLIED. The sha256 of the exact checked-in
                  bytes of a pin, a contract or a lock. Reduced to a
                  basename: the directory an authority sits in is the build
                  host's filesystem layout, which a public document must not
                  describe.

    content       WHICH BYTES WENT IN. A sha256 of the thing itself, measured
                  by the gate that admitted it.

    parameter     A NON-FILE VALUE THAT CHANGES THE OUTPUT. The rootfs target
                  size and the xz preset are here because they change the
                  bytes; the output directory and the cache root are not,
                  because they do not.

WHAT IS DELIBERATELY NOT IN A MANIFEST
--------------------------------------
No timestamp, no hostname, no username, no home directory, no checkout path,
no cache path, no workspace path, no machine-id, no output filename. Two
builds of the same inputs on two machines must produce the same manifest
bytes, and a field that changes when nothing changed makes every later diff
unreadable. That is deps/inputs.py's rule for the dependency lock, and it is
the same rule here for the same reason.

Nor is the FACTORY's observed state: which kernel, which Docker, which boot.
That is D3.6.2D evidence and it stays there. This document says what was
admitted; the sidecar says what was observed.

CANONICAL SERIALIZATION
-----------------------
There is ONE canonical JSON form in this repository, and it is imported from
deps/inputs.py rather than restated:

    UTF-8, LF, exactly one trailing newline
    json.dumps(..., indent=2, sort_keys=True, ensure_ascii=False)

A second definition of "canonical" would be a second canonical form, which is
the failure deps/inputs.py's own docstring names. What this file adds on top
is a refusal: floats, NaN, Infinity and non-string object keys are rejected
before serialization, because each of them serializes differently across
runtimes and would make the digest a property of the interpreter.

This is NOT RFC 8785. It is indent-2 pretty JSON with sorted keys, chosen
because it is what this repository already emits and because a document meant
to be READ by an auditor should be readable. The digest is over the exact
bytes on disk, so the whitespace is part of the contract rather than beside
it.

WHAT A HASH DOES AND DOES NOT PROVE
-----------------------------------
The digest answers "are these the same bytes". It does not answer "who wrote
them": anyone who can rewrite the manifest can recompute the digest and
rewrite the sidecar that carries it. Signatures and attestations are a later,
deliberate design. Nothing here should be read as authenticity.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

# tarfile, shutil, tempfile and gzip are NOT imported. This file runs inside
# the frozen runner container, whose Python is Debian's python3-minimal and
# has none of them. Same constraint as binfmt.py and evidence.py, for the
# same reason.

# The one canonical JSON form in this repository. Imported, never restated:
# two implementations of a canonical form are two canonical forms.
sys.path.append(str(Path(__file__).resolve().parent.parent / "deps"))
from inputs import canonical_json  # noqa: E402

SCHEMA = "nodegarden/appliance-build-inputs/v1"

# The authorities this model knows how to reference, as
# (block, repo-relative path template, the schema the document declares).
# A schema of None means the document declares none of its own: the base
# definition is KEY=VALUE read by an allow-list reader in ../lib.sh, and
# claiming a schema it does not carry would be an invention.
DEPENDENCY_SCHEMA = "nodegarden/appliance-inputs/v1"
BUILDER_SCHEMA = "nodegarden/appliance-builder/v1"
BINFMT_SCHEMA = "nodegarden/appliance-binfmt/v1"
HOST_SCHEMA = "nodegarden/appliance-builder-host/v1"

# What the build could have been asked to produce. Each is a different
# contract and a different set of stages, so it changes the output bytes.
PROFILES = ("prepared", "payload", "firstboot", "hygiene")

# How the transformation was dispatched. Recorded nowhere in this document —
# it is D3.6.2D evidence — but it decides which factory authorities governed:
# a `--native` build consults no builder pin and no host contract, because
# there is no builder object and no container to hold one to.
DISPATCHES = ("privileged-runner", "native")

# How the embedded payload composition is vouched for: by identity.pin, by the
# Closed Alpha Factory's verified exact-commit candidate identity
# ("factory-bound": no Git pin exists or is claimed), or by nothing
# (development builds, named -unqualified).
PAYLOAD_IDENTITY_STATES = ("pinned", "factory-bound", "unpinned")

# ── The admission record ───────────────────────────────────────
# Everything a production gate measured, handed over as flat KEY=VALUE by the
# stage that measured it. The list is CLOSED: an unknown key is refused, so a
# new build-affecting input cannot be smuggled in without somebody deciding
# where in the manifest it belongs.
#
# Every one of these is either a measurement or a parameter. None of them is
# a path, and none is copied from an authority — the authorities are read
# here, and are what the measurements are held AGAINST.
ADMISSION_REQUIRED = (
    "target",
    "profile",
    "dispatch",
    "target_free_mb",
    "xz_preset",
    "source_head",
    "source_short",
    "source_dirty",
    "source_version",
    # Descriptive foundation values, read by ../lib.sh's allow-list reader
    # from the same base definition whose bytes are hashed as the authority.
    "base_os_name",
    "base_os_release",
    "base_debian_version",
    "base_debian_codename",
    "base_architecture",
    "base_image_file",
    "base_url",
    # MEASURED: the cached upstream object, re-hashed against the pin.
    "base_sha256_compressed",
    # MEASURED: every frozen .deb re-hashed against the lock, totalled.
    "deps_object_bytes",
    "payload_embedded",
)

ADMISSION_PAYLOAD = (
    "payload_candidate_id",
    # MEASURED: the whole-payload identity, over the directory being admitted.
    "payload_identity_sha256",
    "payload_identity_state",
    "payload_platform",
    "payload_target",
    "payload_load_bytes",
)

INTEGER_FIELDS = ("target_free_mb", "xz_preset", "deps_object_bytes",
                  "payload_load_bytes")
BOOLEAN_FIELDS = ("source_dirty", "payload_embedded")

# ── Build-relevant source ──────────────────────────────────────
# WHICH REPOSITORY BYTES CAN CHANGE THIS IMAGE.
#
# Not the repository — this scope, and the claim is only as wide as it. The
# Appliance build reads scripts/appliance/ and nothing else: every file it
# sources, every authority it opens, every unit it installs and every helper
# it copies into the image lives under that directory, and VERSION is read
# for the sidecar. Nothing under hub/, firmware/ or scripts/release/ is
# opened by a build, so a change there cannot change an image and is honestly
# outside this fingerprint.
#
# The payload is the one thing built FROM the wider repository, and it is not
# covered here because it does not need to be: it is admitted by its own
# whole-object identity, measured over the bytes being embedded.
SOURCE_SCOPE = ("VERSION", "scripts/appliance")

# Compiled bytecode is a build product of whichever interpreter last ran, not
# source, and it is git-ignored. Hashing it would make the fingerprint depend
# on whether somebody had run the tests.
SOURCE_EXCLUDE_DIRS = ("__pycache__",)
SOURCE_EXCLUDE_SUFFIXES = (".pyc", ".pyo")

HEX64_CHARS = set("0123456789abcdef")

# The two admission values that are free text rather than a digest, a count or
# an enumerated word — and therefore the only two through which a filesystem
# path could reach a document that may become public.
#
# The closed admission list already means there is no FIELD for a path to
# arrive in. These are the belt to that braces: the foundation URL is an
# upstream distribution URL and nothing else, and a payload candidate id is a
# label rather than a location. Neither constraint costs a real build
# anything, and both make the privacy boundary a shape rather than a filter
# somebody has to remember to apply.
FOUNDATION_URL_SCHEME = "https://"
CANDIDATE_ID_CHARS = set(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_+")


class ManifestError(Exception):
    """A refusal with an operator-facing explanation.

    Same three-part shape as app_fail and as evidence.py's errors — what
    happened, why it matters, what to do."""

    def __init__(self, what: str, why: str = "", fix: str = ""):
        super().__init__(what)
        self.what, self.why, self.fix = what, why, fix


def _is_hex64(value) -> bool:
    text = str(value)
    return len(text) == 64 and set(text) <= HEX64_CHARS


# ── Canonical bytes ════════════════════════════════════════════

def _reject_uncanonical(node, path: str = "$") -> None:
    """Every value whose canonical form is not a property of the value alone.

    A float has no single decimal spelling, NaN and Infinity are not JSON at
    all, and a non-string object key is silently coerced by json.dumps — so a
    document carrying one would hash differently depending on which runtime
    wrote it, which is the one thing a canonical form must never do."""
    if isinstance(node, dict):
        for key, value in node.items():
            if not isinstance(key, str):
                raise ManifestError(
                    f"{path}: object key {key!r} is not a string",
                    "JSON object keys are strings. A non-string key is coerced "
                    "on the way out, so two runtimes can disagree about the "
                    "bytes and therefore about the digest.", "")
            _reject_uncanonical(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            _reject_uncanonical(value, f"{path}[{index}]")
    elif isinstance(node, bool) or node is None:
        return
    elif isinstance(node, float):
        raise ManifestError(
            f"{path}: {node!r} is a float",
            "Floats have no single canonical decimal spelling. Every numeric "
            "field in this model is a count, a size or a preset, and each of "
            "them is an integer.", "")
    elif not isinstance(node, (int, str)):
        raise ManifestError(
            f"{path}: {type(node).__name__} is not a JSON value", "", "")


def canonical_bytes(document: dict) -> bytes:
    """The exact bytes of one manifest, and the only way they are produced."""
    _reject_uncanonical(document)
    return canonical_json(document).encode("utf-8")


def digest_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def digest(document: dict) -> str:
    """The identity of a manifest is the sha256 of its canonical bytes.

    Deliberately NOT embedded in the document. A self-hash inside a JSON file
    forces every reader to reconstruct the exclusion rule that made it
    computable, and gains nothing: the sidecar records this digest, and the
    bytes on disk are what it is taken over."""
    return digest_bytes(canonical_bytes(document))


# ── Authority references ═══════════════════════════════════════
# WHICH RULES APPLIED. The same shape evidence.py records, so a reader moving
# between the two documents reads one idea, and reduced to a basename for the
# same reason.

def authority(path: Path, schema: str | None = None) -> dict:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ManifestError(
            f"The build authority is missing: {path.name}",
            "An input manifest states which rules governed the build. A rule "
            "that cannot be read did not govern anything.", "") from exc
    reference = {"document": path.name, "sha256": hashlib.sha256(raw).hexdigest()}
    if schema is not None:
        reference["schema"] = schema
    return reference


def _read_json_authority(path: Path, schema: str) -> dict:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ManifestError(f"The build authority is missing: {path.name}",
                            str(exc), "") from exc
    except json.JSONDecodeError as exc:
        raise ManifestError(f"The build authority is not readable JSON: {path.name}",
                            str(exc), "") from exc
    if document.get("schema") != schema:
        raise ManifestError(
            f"Unknown {path.name} schema: {document.get('schema')!r}",
            f"This tool implements {schema} and nothing else.", "")
    return document


# ── Build-relevant source fingerprint ══════════════════════════

def _source_files(repo: Path) -> list[Path]:
    """Every build-relevant source file, in one deterministic order."""
    found: list[Path] = []
    for entry in SOURCE_SCOPE:
        root = repo / entry
        if root.is_file():
            found.append(root)
            continue
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or path.is_symlink():
                continue
            if any(part in SOURCE_EXCLUDE_DIRS for part in path.parts):
                continue
            if path.suffix in SOURCE_EXCLUDE_SUFFIXES:
                continue
            found.append(path)
    return sorted(found, key=lambda p: p.relative_to(repo).as_posix())


def source_listing(repo: Path) -> str:
    """The canonical listing the fingerprint is taken over.

        <sha256>\\t<mode>\\t<repo-relative path>\\n

    Sorted by path under byte ordering, LF endings. The path is relative to
    the repository root, so the same tree on two machines produces the same
    listing; the mode is reduced to the executable bit, because that is the
    only permission this repository's build logic depends on and the rest is
    whatever a checkout's umask produced."""
    rows = []
    for path in _source_files(repo):
        relative = path.relative_to(repo).as_posix()
        content = hashlib.sha256(path.read_bytes()).hexdigest()
        mode = "755" if path.stat().st_mode & 0o111 else "644"
        rows.append(f"{content}\t{mode}\t{relative}\n")
    return "".join(rows)


def source_fingerprint(repo: Path) -> tuple[str, int]:
    listing = source_listing(repo)
    return (hashlib.sha256(listing.encode("utf-8")).hexdigest(),
            len(listing.splitlines()))


# ── The admission record ═══════════════════════════════════════

def read_admission(path: Path) -> dict:
    """Flat KEY=VALUE, read by a closed allow-list.

    The same shape the base definition and the payload manifest use, and read
    the same way: never sourced, so an admission record cannot execute
    anything, and never open, so a build-affecting value cannot appear in the
    manifest without somebody having decided it belongs there."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError(
            "The build has no admission record to write a manifest from",
            "Every input identity in the manifest is a measurement taken by "
            "the stage that verified it. Reaching the manifest writer without "
            "them means nothing verified anything.", "") from exc

    record: dict[str, str] = {}
    allowed = set(ADMISSION_REQUIRED) | set(ADMISSION_PAYLOAD)
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ManifestError(
                f"The admission record is malformed at line {number}: {line!r}",
                "It is KEY=VALUE, one per line.", "")
        key, _, value = line.partition("=")
        key = key.strip()
        if key not in allowed:
            raise ManifestError(
                f"Unknown admission field: {key!r}",
                "The admission record is a closed list. A build-affecting "
                "input that is not in it has no place in the manifest yet, and "
                "silently carrying it would make the manifest incomplete "
                "without saying so.",
                "Add the field to ADMISSION_REQUIRED in "
                "scripts/appliance/builder/manifest.py and decide which "
                "manifest block it belongs to.")
        if key in record:
            raise ManifestError(f"The admission record repeats {key!r}", "", "")
        record[key] = value.strip()

    missing = [k for k in ADMISSION_REQUIRED if not record.get(k)]
    if missing:
        raise ManifestError(
            f"The admission record has no {', '.join(missing)}",
            "Each of those is measured or decided before the build may "
            "mutate anything. A manifest missing one would describe a build "
            "that did not check what it claims to have checked.", "")
    return record


def _integer(record: dict, key: str) -> int:
    value = record[key]
    if not value.isdigit():
        raise ManifestError(
            f"{key} is {value!r}, which is not a whole number",
            "Every numeric field of the manifest is an integer; a value that "
            "is not one would have to be spelled as a float, and floats have "
            "no canonical form.", "")
    return int(value)


def _boolean(record: dict, key: str) -> bool:
    value = record[key]
    if value in ("true", "yes", "1"):
        return True
    if value in ("false", "no", "0"):
        return False
    raise ManifestError(
        f"{key} is {value!r}, which is neither true nor false",
        "The manifest records JSON booleans. A string that looks like one is "
        "a different value and compares differently.", "")


# ── Assembly ═══════════════════════════════════════════════════

def _repo_paths(repo: Path, target: str) -> dict[str, Path]:
    appliance = repo / "scripts" / "appliance"
    return {
        "base_conf": appliance / "base-images" / f"{target}.conf",
        "lock": appliance / "deps" / f"{target}.inputs.json",
        "final_packages": appliance / "deps" / f"{target}.final-packages.txt",
        "base_packages": appliance / "deps" / f"{target}.base-packages.txt",
        "builder_pin": appliance / "builder" / "appliance-builder.pin.json",
        "binfmt_pin": appliance / "builder" / "appliance-binfmt.pin.json",
        "host_contract": appliance / "builder" / "appliance-host-contract.json",
        "payload_pin": appliance / "payload" / "identity.pin",
    }


def _foundation(record: dict, lock: dict, paths: dict) -> dict:
    """The exact Raspberry Pi OS bytes, held against the frozen transaction.

    The COMPRESSED digest is a measurement: stage_cache_upstream re-hashed the
    cached object against the checked-in pin before this ran. The DECOMPRESSED
    digest is the lock's, and it is admitted rather than measured because
    measuring it means decompressing five gigabytes — which is the first thing
    the build mutates, and therefore too late to be an admission decision.

    That is sound rather than convenient: xz decompression is deterministic,
    so the compressed digest already fixes the decompressed bytes, and the
    lock binds the pair. The build then PROVES it, in stage_dependency_lock,
    by hashing the image it actually decompressed and refusing to continue if
    it disagrees. Admission declares; the build proves."""
    base = lock.get("base") or {}
    measured = record["base_sha256_compressed"]
    if not _is_hex64(measured):
        raise ManifestError(
            f"The measured base image digest {measured!r} is not a sha256 sum",
            "", "")
    if base.get("sha256_compressed") != measured:
        raise ManifestError(
            "The base image this build cached is not the one the dependency "
            "transaction was frozen against",
            f"Cached and re-hashed: {measured}\n"
            f"  Dependency lock:     {base.get('sha256_compressed')}\n"
            "  The frozen packages were resolved against a different "
            "Raspberry Pi OS release, whose base package state is different.",
            "Re-acquire the dependencies for this base image:\n"
            "      scripts/appliance/acquire-appliance-dependencies.sh "
            "--target=<target> --refresh")
    if not _is_hex64(base.get("sha256_decompressed")):
        raise ManifestError(
            "The dependency lock declares no decompressed base identity",
            "Without it nothing binds the compressed object to the filesystem "
            "the transaction was resolved against.", "")

    url = record["base_url"]
    if not url.startswith(FOUNDATION_URL_SCHEME):
        raise ManifestError(
            f"The foundation URL is not an upstream distribution URL: {url!r}",
            "It names where the pinned bytes are published, and a manifest "
            "that may become public must not carry a local path in its place. "
            "The bytes are accepted by sha256 either way, so this costs a real "
            "build nothing.",
            "Correct URL= in the base definition for this target.")
    return {
        "name": record["base_os_name"],
        "release": record["base_os_release"],
        "debian": {"version": record["base_debian_version"],
                   "codename": record["base_debian_codename"]},
        "architecture": record["base_architecture"],
        "image_file": record["base_image_file"],
        "url": record["base_url"],
        "sha256_compressed": measured,
        "sha256_decompressed": base["sha256_decompressed"],
        "authority": authority(paths["base_conf"]),
    }


def _object_fingerprint(lock: dict) -> str:
    """One name for the whole frozen closure.

    The sha256 of every object's own sha256, sorted, one per line. Derived
    from the lock rather than maintained beside it: a second hand-kept
    inventory of thirteen digests is a second lock, and two locks disagree."""
    digests = sorted(o["sha256"] for o in lock["apt"]["transaction"]["objects"])
    return hashlib.sha256(
        "".join(d + "\n" for d in digests).encode("utf-8")).hexdigest()


def _dependencies(record: dict, lock: dict, paths: dict) -> dict:
    """D3.6.1's frozen transaction, referenced rather than copied.

    The lock already contains the complete object inventory, and it is the
    ONE authority for it. What the manifest records is the lock's identity —
    the sha256 of its exact bytes and its canonical model digest — plus the
    closure summary the build measured against it. Restating thirteen object
    digests here would create a second inventory that nobody updates."""
    transaction = lock["apt"]["transaction"]
    measured_bytes = _integer(record, "deps_object_bytes")
    if transaction.get("object_bytes") != measured_bytes:
        raise ManifestError(
            "The frozen package objects are not the size the lock says",
            f"Re-hashed on this host: {measured_bytes} bytes\n"
            f"  Dependency lock:        {transaction.get('object_bytes')} bytes",
            "Re-acquire them:\n"
            "      scripts/appliance/acquire-appliance-dependencies.sh")

    final_state = lock.get("final_state") or {}
    base_state = lock.get("base") or {}
    reference = authority(paths["lock"], DEPENDENCY_SCHEMA)
    # Two identities, and they answer different questions. `sha256` is the
    # exact bytes admitted; `digest` is the lock's canonical model identity,
    # which survives reformatting and is what the acquisition tool and the
    # build both compute. Recorded from the lock's own field, which
    # deps/inputs.py verifies against the canonical bytes before this runs.
    reference["digest"] = lock.get("digest")
    if not _is_hex64(reference["digest"]):
        raise ManifestError(
            "The dependency lock carries no canonical digest",
            "deps/inputs.py verifies a lock against its own digest; a lock "
            "without one was not written by it.", "")
    return {
        "authority": reference,
        "objects": {
            "count": transaction.get("object_count"),
            "bytes": measured_bytes,
            "fingerprint": _object_fingerprint(lock),
        },
        "base_package_state": {
            "manifest": base_state.get("manifest_file"),
            "sha256": base_state.get("package_state_sha256"),
            "packages": base_state.get("package_count"),
        },
        "expected_final_package_state": {
            "manifest": final_state.get("manifest_file"),
            "sha256": final_state.get("package_state_sha256"),
            "packages": final_state.get("package_count"),
        },
        "public_apt_network": "none",
    }


def _payload(record: dict, paths: dict) -> dict:
    """The exact admitted payload, by identity and never by location.

    ~/.cache/nodegarden/appliance/payload is where a developer's bytes
    happened to sit. It is not provenance, it is not stable across machines,
    and it names somebody's home directory. The identity is."""
    if not _boolean(record, "payload_embedded"):
        return {"embedded": False}

    missing = [k for k in ADMISSION_PAYLOAD if not record.get(k)]
    if missing:
        raise ManifestError(
            f"A payload build admitted no {', '.join(missing)}",
            "The payload preflight measures every one of these before the "
            "build starts. Reaching here without them means the payload was "
            "not verified by the gate that stakes the image on it.", "")

    measured = record["payload_identity_sha256"]
    if not _is_hex64(measured):
        raise ManifestError(
            f"The measured payload identity {measured!r} is not a sha256 sum",
            "", "")

    candidate = record["payload_candidate_id"]
    if not candidate or not set(candidate) <= CANDIDATE_ID_CHARS:
        raise ManifestError(
            f"The payload candidate id is not a label: {candidate!r}",
            "A candidate id names a composition. One carrying a separator "
            "would be a location, and locations do not belong in a document "
            "that may become public.", "")

    state = record["payload_identity_state"]
    if state not in PAYLOAD_IDENTITY_STATES:
        raise ManifestError(
            f"Unknown payload identity state: {state!r}",
            "A payload composition is either pinned in identity.pin, bound by "
            "the Closed Alpha Factory to its exact-commit candidate identity, "
            "or neither, and the manifest says which.", "")

    block = {
        "embedded": True,
        "candidate_id": record["payload_candidate_id"],
        "identity_sha256": measured,
        "identity_pin": state,
        "platform": record["payload_platform"],
        "target": record["payload_target"],
        # Build-affecting: the rootfs is sized from this measurement, so an
        # image built for a different load cost is a different image.
        "measured_load_bytes": _integer(record, "payload_load_bytes"),
    }
    if state == "pinned":
        # The pin is the AUTHORITY. The identity above is the MEASUREMENT, and
        # it is held against the pin here rather than copied from it: a
        # manifest that read identity.pin for its payload digest would be true
        # of every payload wearing that candidate id.
        block["authority"] = authority(paths["payload_pin"])
        pinned = _pinned_identity(paths["payload_pin"], record["payload_candidate_id"])
        if pinned != measured:
            raise ManifestError(
                "The payload does not match the composition this repository "
                "pinned",
                f"Pinned:    {pinned}\n  This tree: {measured}", "")
    return block


def _pinned_identity(path: Path, candidate: str) -> str | None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) == 2 and parts[0] == candidate:
            return parts[1]
    return None


def _factory_authorities(record: dict, paths: dict) -> dict:
    """WHICH FACTORY RULES GOVERNED, never what the factory was observed to be.

    A `--native` build consults no builder pin and no host contract: there is
    no builder object to hold to one and no container for the other to be
    proved against. Those blocks are null and say so, exactly as the D3.6.2D
    evidence does, because a manifest naming an authority that governed
    nothing would be a restatement of the repository.

    What the builder, the emulator and the machine were actually MEASURED to
    be is D3.6.2D's toolchain block and is deliberately not duplicated here."""
    dispatch = record["dispatch"]
    if dispatch not in DISPATCHES:
        raise ManifestError(f"Unknown dispatch mode: {dispatch!r}",
                            f"This tool implements {', '.join(DISPATCHES)}.", "")
    runner = dispatch == "privileged-runner"
    return {
        "builder": authority(paths["builder_pin"], BUILDER_SCHEMA) if runner else None,
        "arm64_emulation": authority(paths["binfmt_pin"], BINFMT_SCHEMA),
        "host_contract": authority(paths["host_contract"], HOST_SCHEMA) if runner else None,
    }


def _source(record: dict, repo: Path) -> dict:
    """What the commit identifies, and what it does not.

    A dirty HEAD names the commit a tree was based on and says nothing about
    the tree. So the fingerprint is computed here, over the build-relevant
    scope and nothing wider, and the limitation is written down rather than
    left for a reader to work out."""
    dirty = _boolean(record, "source_dirty")
    fingerprint, files = source_fingerprint(repo)
    limitation = (
        "build_inputs.fingerprint identifies the exact build-relevant source "
        "bytes listed in build_inputs.scope, and nothing outside it. "
    )
    limitation += (
        "head names the commit this working tree was based on and does NOT "
        "identify it: the tree carried uncommitted changes."
        if dirty else
        "head identifies the committed tree, which was clean.")
    return {
        "head": record["source_head"],
        "short": record["source_short"],
        "dirty": dirty,
        "version": record["source_version"],
        "build_inputs": {
            "fingerprint": fingerprint,
            "files": files,
            "scope": list(SOURCE_SCOPE),
        },
        "limitation": limitation,
    }


def build(record: dict, repo: Path) -> dict:
    """The canonical input manifest, from measurements and authorities only."""
    target = record["target"]
    profile = record["profile"]
    if profile not in PROFILES:
        raise ManifestError(f"Unknown build profile: {profile!r}",
                            f"This tool implements {', '.join(PROFILES)}.", "")

    paths = _repo_paths(repo, target)
    lock = _read_json_authority(paths["lock"], DEPENDENCY_SCHEMA)
    if lock.get("target") != target:
        raise ManifestError(
            f"The dependency lock is for {lock.get('target')!r}, not {target!r}",
            "", "")

    payload = _payload(record, paths)
    if payload["embedded"] and payload["target"] != target:
        raise ManifestError(
            f"The payload targets {payload['target']!r}, not {target!r}", "", "")
    if (profile == "prepared") == payload["embedded"]:
        raise ManifestError(
            f"A {profile!r} build admitted "
            f"{'a payload' if payload['embedded'] else 'no payload'}",
            "The prepared contract is the one that carries no product, and "
            "every other contract is built on one that does.", "")

    document = {
        "schema": SCHEMA,
        "target": target,
        "parameters": {
            "profile": profile,
            "architecture": record["base_architecture"],
            "platform": f"linux/{record['base_architecture']}",
            # Both change the produced bytes: the first decides how far the
            # root filesystem is grown before packages are installed, the
            # second decides how the finished image is compressed. The output
            # directory, the cache root and the workspace do not, and are not
            # here.
            "target_free_mb": _integer(record, "target_free_mb"),
            "xz_preset": _integer(record, "xz_preset"),
        },
        "source": _source(record, repo),
        "foundation": _foundation(record, lock, paths),
        "dependencies": _dependencies(record, lock, paths),
        "payload": payload,
        "factory_authorities": _factory_authorities(record, paths),
    }

    problems = validate(document)
    if problems:
        raise ManifestError(
            "Refusing to write an input manifest that does not hold together",
            "\n\n    ".join(problems),
            "Nothing was written and nothing has been mutated.")
    return document


# ── Validation ═════════════════════════════════════════════════
# Structural and internal-consistency only, and deliberately not a
# re-measurement: qualifying an artifact must not require the machine that
# built it, its caches or its network to still exist.

def _problem(where: str, detail: str) -> str:
    return f"{where}: {detail}"


def _check_authority(reference, where: str, schema: str | None) -> list[str]:
    if not isinstance(reference, dict):
        return [_problem(where, "no authority reference")]
    problems = []
    if schema is not None and reference.get("schema") != schema:
        problems.append(_problem(
            where, f"authority schema is {reference.get('schema')!r}, not {schema!r}"))
    document = str(reference.get("document") or "")
    if not document:
        problems.append(_problem(where, "the authority names no document"))
    elif "/" in document:
        problems.append(_problem(where, "the authority document is a path, not a name"))
    if not _is_hex64(reference.get("sha256")):
        problems.append(_problem(where, "the authority has no sha256 digest"))
    return problems


def validate(document) -> list[str]:
    """Every way this manifest fails to be a complete admission, together."""
    if not isinstance(document, dict):
        return ["inputs: the manifest is not an object"]
    if document.get("schema") != SCHEMA:
        return [f"inputs: unknown manifest schema {document.get('schema')!r}; "
                f"this tool implements {SCHEMA}"]

    problems: list[str] = []
    if not document.get("target"):
        problems.append(_problem("inputs", "no target"))

    for section in ("parameters", "source", "foundation", "dependencies",
                    "payload", "factory_authorities"):
        if not isinstance(document.get(section), dict):
            problems.append(_problem("inputs", f"no {section} section"))
    if problems:
        return problems

    problems += _validate_parameters(document["parameters"])
    problems += _validate_source(document["source"])
    problems += _validate_foundation(document["foundation"])
    problems += _validate_dependencies(document["dependencies"])
    problems += _validate_payload(document["payload"], document["parameters"])
    problems += _validate_factory(document["factory_authorities"])
    return problems


def _validate_parameters(parameters) -> list[str]:
    problems = []
    if parameters.get("profile") not in PROFILES:
        problems.append(_problem(
            "parameters", f"unknown profile {parameters.get('profile')!r}"))
    for field in ("target_free_mb", "xz_preset"):
        value = parameters.get(field)
        if not isinstance(value, int) or isinstance(value, bool):
            problems.append(_problem("parameters", f"{field} is not an integer"))
    if not parameters.get("architecture"):
        problems.append(_problem("parameters", "no architecture"))
    return problems


def _validate_source(source) -> list[str]:
    problems = []
    if not source.get("head"):
        problems.append(_problem("source", "no head"))
    if not isinstance(source.get("dirty"), bool):
        problems.append(_problem(
            "source", "dirty is not a JSON boolean, so it says nothing"))
    if not source.get("version"):
        problems.append(_problem("source", "no version"))
    fingerprint = source.get("build_inputs")
    if not isinstance(fingerprint, dict):
        return problems + [_problem("source", "no build-relevant fingerprint")]
    if not _is_hex64(fingerprint.get("fingerprint")):
        problems.append(_problem("source", "the build-input fingerprint is not a sha256"))
    if not isinstance(fingerprint.get("files"), int) or fingerprint["files"] <= 0:
        problems.append(_problem("source", "the fingerprint covers no files"))
    if not isinstance(fingerprint.get("scope"), list) or not fingerprint["scope"]:
        problems.append(_problem("source", "the fingerprint declares no scope"))
    if not source.get("limitation"):
        problems.append(_problem(
            "source", "no stated limitation, which is part of what a source "
                      "identity means"))
    return problems


def _validate_foundation(foundation) -> list[str]:
    problems = _check_authority(foundation.get("authority"), "foundation", None)
    for field in ("sha256_compressed", "sha256_decompressed"):
        if not _is_hex64(foundation.get(field)):
            problems.append(_problem(
                "foundation", f"{field} is not a sha256 sum"))
    for field in ("name", "release", "architecture", "image_file"):
        if not foundation.get(field):
            problems.append(_problem("foundation", f"no {field}"))
    return problems


def _validate_dependencies(dependencies) -> list[str]:
    problems = _check_authority(dependencies.get("authority"), "dependencies",
                                DEPENDENCY_SCHEMA)
    if not _is_hex64((dependencies.get("authority") or {}).get("digest")):
        problems.append(_problem(
            "dependencies", "the lock authority carries no canonical digest"))
    objects = dependencies.get("objects")
    if not isinstance(objects, dict):
        return problems + [_problem("dependencies", "no object closure")]
    for field in ("count", "bytes"):
        value = objects.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            problems.append(_problem("dependencies", f"objects.{field} is not a count"))
    if not _is_hex64(objects.get("fingerprint")):
        problems.append(_problem(
            "dependencies", "the object closure has no fingerprint"))
    for key in ("base_package_state", "expected_final_package_state"):
        state = dependencies.get(key)
        if not isinstance(state, dict):
            problems.append(_problem("dependencies", f"no {key}"))
            continue
        if not _is_hex64(state.get("sha256")):
            problems.append(_problem("dependencies", f"{key}.sha256 is not a sha256"))
        if not isinstance(state.get("packages"), int):
            problems.append(_problem("dependencies", f"{key}.packages is not a count"))
    return problems


def _validate_payload(payload, parameters) -> list[str]:
    embedded = payload.get("embedded")
    if not isinstance(embedded, bool):
        return [_problem("payload", "embedded is not a JSON boolean")]
    profile = parameters.get("profile")
    if embedded != (profile != "prepared"):
        return [_problem(
            "payload", f"a {profile!r} build "
                       f"{'embeds' if embedded else 'embeds no'} payload")]
    if not embedded:
        return []
    problems = []
    if not payload.get("candidate_id"):
        problems.append(_problem("payload", "no candidate id"))
    if not _is_hex64(payload.get("identity_sha256")):
        problems.append(_problem("payload", "identity_sha256 is not a sha256"))
    if payload.get("identity_pin") not in PAYLOAD_IDENTITY_STATES:
        problems.append(_problem(
            "payload", f"unknown identity pin state {payload.get('identity_pin')!r}"))
    if payload.get("identity_pin") == "pinned":
        problems += _check_authority(payload.get("authority"), "payload", None)
    if not isinstance(payload.get("measured_load_bytes"), int):
        problems.append(_problem("payload", "measured_load_bytes is not a count"))
    return problems


def _validate_factory(factory) -> list[str]:
    problems = []
    for key, schema in (("builder", BUILDER_SCHEMA),
                        ("arm64_emulation", BINFMT_SCHEMA),
                        ("host_contract", HOST_SCHEMA)):
        if key not in factory:
            problems.append(_problem("factory_authorities", f"no {key} reference"))
            continue
        if factory[key] is None:
            # A --native build. Legal for the two that need a container, and
            # never for the emulator: a build that did not emulate ARM64 did
            # not build an ARM64 image.
            if key == "arm64_emulation":
                problems.append(_problem(
                    "factory_authorities",
                    "no ARM64 emulation authority, and every build emulates"))
            continue
        problems += _check_authority(factory[key], f"factory_authorities.{key}",
                                     schema)
    return problems


# ── Qualification ══════════════════════════════════════════════

def _canonical_on_disk(raw: bytes, document: dict) -> tuple[str, str]:
    """Is the file on disk the canonical form of what it contains?

    A manifest whose bytes are not canonical has a digest that nobody else
    can reproduce from its content, which defeats the only thing the digest
    is for."""
    try:
        rendered = canonical_bytes(document)
    except ManifestError as err:
        return "FAIL", err.what
    if rendered != raw:
        return "FAIL", ("the file is not the canonical serialization of its "
                        "own content")
    return "PASS", f"{len(raw)} bytes"


def qualify(manifest_path, recorded_sha256: str | None,
            repo: Path | None = None) -> list[tuple[str, str, str]]:
    """(status, label, detail) rows for the qualifier to print.

    Answers "is this manifest canonical, complete, and the exact document the
    build evidence names", never "does the build host still exist"."""
    path = Path(manifest_path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return [("FAIL", "input manifest is readable", str(exc))]
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return [("FAIL", "input manifest is readable JSON", str(exc))]

    rows: list[tuple[str, str, str]] = []

    # The binding first: everything below describes a document, and which
    # document it is is the question the sidecar answers.
    observed = digest_bytes(raw)
    label = "build evidence names these exact input bytes"
    if recorded_sha256 is None:
        rows.append(("INFO", label, "no recorded digest to compare against"))
    elif observed != recorded_sha256:
        rows.append(("FAIL", label,
                     f"the sidecar records {recorded_sha256[:16]}… and this "
                     f"manifest is {observed[:16]}…"))
    else:
        rows.append(("PASS", label, observed))

    status, detail = _canonical_on_disk(raw, document)
    rows.append((status, "input manifest is canonical", detail))

    if document.get("schema") != SCHEMA:
        return rows + [("FAIL", "input manifest schema",
                        f"{document.get('schema')!r} is not {SCHEMA}")]
    rows.append(("PASS", "input manifest schema", SCHEMA))

    problems = validate(document)
    if problems:
        return rows + [("FAIL", "input manifest is complete", p) for p in problems]
    rows.append(("PASS", "input manifest is complete",
                 f"{document['parameters']['profile']} profile, "
                 f"target {document['target']}"))

    rows.append(("PASS", "foundation admitted by exact bytes",
                 document["foundation"]["sha256_compressed"]))
    rows.append(("PASS", "frozen dependency closure admitted",
                 f"{document['dependencies']['objects']['count']} objects, "
                 f"lock {document['dependencies']['authority']['digest'][:16]}…"))
    payload = document["payload"]
    rows.append(("PASS", "payload admitted by identity",
                 f"{payload['candidate_id']} {payload['identity_sha256']}"
                 if payload["embedded"] else "none (prepared contract)"))
    rows.append(("PASS", "source state stated honestly",
                 f"{document['source']['short']}"
                 f"{' (dirty)' if document['source']['dirty'] else ''}, "
                 f"build inputs {document['source']['build_inputs']['fingerprint'][:16]}…"))

    if repo is not None:
        rows += compare_against_authority(document, repo)
    return rows


def compare_against_authority(document: dict, repo: Path) -> list[tuple[str, str, str]]:
    """Held against today's checked-in authorities, where they have not moved.

    Same rule as evidence.py's: a later generation of an authority changes its
    digest, and an artifact admitted under the previous one is not thereby
    corrupt. So the comparison runs only when the digests say the rules are
    still the ones that applied."""
    paths = _repo_paths(repo, document.get("target") or "")
    rows: list[tuple[str, str, str]] = []

    for label, reference, path, expected in (
        ("foundation authority is the checked-in base definition",
         document["foundation"].get("authority"), paths["base_conf"], None),
        ("dependency authority is the checked-in lock",
         document["dependencies"].get("authority"), paths["lock"],
         document["dependencies"].get("authority", {}).get("digest")),
        ("builder authority is the checked-in pin",
         document["factory_authorities"].get("builder"), paths["builder_pin"], None),
        ("ARM64 emulation authority is the checked-in pin",
         document["factory_authorities"].get("arm64_emulation"), paths["binfmt_pin"], None),
        ("host contract authority is the checked-in contract",
         document["factory_authorities"].get("host_contract"), paths["host_contract"], None),
    ):
        if reference is None:
            continue
        try:
            current = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            rows.append(("INFO", label, f"{path.name} is not present here"))
            continue
        if current != reference.get("sha256"):
            rows.append(("INFO", label,
                         f"{path.name} has changed since this artifact was "
                         "built; recorded authority kept as-is"))
            continue
        rows.append(("PASS", label, f"{path.name} {current[:16]}…"))
        if expected is not None:
            # The lock's canonical digest, recomputed from the same bytes the
            # manifest names. Catches a manifest carrying a digest that is not
            # the one those bytes produce.
            try:
                lock = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            rows.append(("PASS" if lock.get("digest") == expected else "FAIL",
                         "dependency lock digest matches the admitted lock",
                         expected if lock.get("digest") == expected
                         else f"lock says {lock.get('digest')}"))

    # The foundation's CONTENT identity, held to the authority that binds it.
    #
    # The authority comparisons above ask "is this still the document the build
    # read". This asks the different question the artifact set actually turns
    # on: does the manifest's recorded base image agree with what the frozen
    # transaction was resolved against. Both live in the lock, so no second
    # reader of the base definition is needed — and a manifest whose foundation
    # digest was rewritten does not survive it, even if whoever rewrote it also
    # recomputed the digest the sidecar records.
    lock_reference = document["dependencies"].get("authority") or {}
    foundation = document.get("foundation") or {}
    try:
        current_lock = hashlib.sha256(paths["lock"].read_bytes()).hexdigest()
    except OSError:
        current_lock = None
    if current_lock and current_lock == lock_reference.get("sha256"):
        try:
            lock = json.loads(paths["lock"].read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            lock = {}
        base = lock.get("base") or {}
        for field, label in (
            ("sha256_compressed", "compressed base image"),
            ("sha256_decompressed", "decompressed base image"),
        ):
            expected, recorded = base.get(field), foundation.get(field)
            if not expected:
                continue
            rows.append(("PASS" if expected == recorded else "FAIL",
                         f"admitted {label} is the one the lock was resolved against",
                         recorded if expected == recorded
                         else f"the lock says {expected}"))

    payload = document.get("payload") or {}
    if payload.get("identity_pin") == "pinned":
        pinned = _pinned_identity(paths["payload_pin"], payload.get("candidate_id"))
        if pinned is None:
            rows.append(("INFO", "payload identity is still pinned here",
                         "identity.pin does not list this candidate"))
        else:
            rows.append(("PASS" if pinned == payload.get("identity_sha256") else "FAIL",
                         "payload identity is still pinned here",
                         pinned if pinned == payload.get("identity_sha256")
                         else f"identity.pin says {pinned}"))
    return rows


# ── CLI ════════════════════════════════════════════════════════

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="manifest.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("build")
    p.add_argument("--admission", required=True)
    p.add_argument("--repo", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("digest")
    p.add_argument("manifest")

    p = sub.add_parser("validate")
    p.add_argument("manifest")

    p = sub.add_parser("qualify")
    p.add_argument("--manifest", required=True)
    p.add_argument("--recorded-sha256")
    p.add_argument("--repo")

    p = sub.add_parser("fingerprint")
    p.add_argument("--repo", required=True)
    p.add_argument("--listing", action="store_true",
                   help="print the canonical listing instead of its digest")

    sub.add_parser("schema")

    args = parser.parse_args(argv)

    try:
        if args.command == "schema":
            print(SCHEMA)
            return 0

        if args.command == "build":
            record = read_admission(Path(args.admission))
            document = build(record, Path(args.repo).resolve())
            raw = canonical_bytes(document)
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            # Written once, in full, and never appended to: the bytes hashed
            # on the next line are the bytes on disk.
            out.write_bytes(raw)
            print(digest_bytes(raw))
            return 0

        if args.command == "digest":
            print(digest_bytes(Path(args.manifest).read_bytes()))
            return 0

        if args.command == "validate":
            document = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
            problems = validate(document)
            for problem in problems:
                print(problem, file=sys.stderr)
            return 1 if problems else 0

        if args.command == "fingerprint":
            repo = Path(args.repo).resolve()
            if args.listing:
                sys.stdout.write(source_listing(repo))
                return 0
            value, files = source_fingerprint(repo)
            print(f"{value}\t{files}")
            return 0

        if args.command == "qualify":
            for status, label, detail in qualify(
                    args.manifest, args.recorded_sha256,
                    Path(args.repo).resolve() if args.repo else None):
                print(f"{status}\t{label}\t{detail}")
            return 0

    except ManifestError as err:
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
