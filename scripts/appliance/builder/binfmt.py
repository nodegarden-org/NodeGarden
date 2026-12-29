#!/usr/bin/env python3
"""binfmt.py — the NodeGarden Appliance ARM64 emulation identity gate.

    scripts/appliance/builder/binfmt.py pin
    scripts/appliance/builder/binfmt.py reference
    scripts/appliance/builder/binfmt.py identity     [--image=REF]
    scripts/appliance/builder/binfmt.py verify       [--image=REF] [--quiet]
    scripts/appliance/builder/binfmt.py extract      PATH [--image=REF]
    scripts/appliance/builder/binfmt.py store-path
    scripts/appliance/builder/binfmt.py preserve     [--image=REF]
    scripts/appliance/builder/binfmt.py verify-archive ARCHIVE
    scripts/appliance/builder/binfmt.py load-archive   ARCHIVE
    scripts/appliance/builder/binfmt.py handler      [--binfmt-dir=D]
    scripts/appliance/builder/binfmt.py boot-id
    scripts/appliance/builder/binfmt.py record       [--binfmt-dir=D] ...
    scripts/appliance/builder/binfmt.py state-path
    scripts/appliance/builder/binfmt.py verify-host  [--binfmt-dir=D] [--quiet]

WHAT THIS FILE IS
-----------------
An ARM64 Appliance image is prepared on an x86-64 machine by running the
image's own ARM64 userspace. The substrate underneath that is:

    x86-64 host → binfmt_misc → a kernel-held qemu-aarch64 → ARM64 chroot

D3.6.2A froze the container the build runs IN. This file freezes the
emulator the build runs THROUGH, because until now that emulator was ambient
host state: registered by whatever the developer last pasted from a README,
gone again at the next reboot, and of no recoverable identity afterwards.

THE PART THAT IS EASY TO GET WRONG
----------------------------------
The approved registration carries binfmt_misc flag F. Under F the kernel
OPENS the interpreter at registration time and keeps that open file
reference for the life of the registration. The consequences are not
intuitive and everything here is shaped by them:

  * The registered QEMU is the one inside the binfmt CONTAINER, which exits
    seconds later. The interpreter never existed on the host filesystem.

  * So `/proc/sys/fs/binfmt_misc/qemu-aarch64` reports

        interpreter /usr/bin/qemu-aarch64

    while /usr/bin/qemu-aarch64 DOES NOT EXIST on the host. That is correct
    and expected, not damage, and code that treats the pathname as a host
    file it can stat, hash or re-verify is wrong.

  * Therefore the bytes the kernel is holding cannot be re-identified
    cryptographically after registration. There is no honest way to hash
    them through the reported pathname, and this file does not pretend
    otherwise.

WHAT IS PROVEN INSTEAD
----------------------
The identity proof is moved to the only moment it can be made honestly —
immediately BEFORE registration — and is then bound to the boot it was made
in:

  PRE-REGISTRATION   the exact qemu-aarch64 is read out of the pinned binfmt
                     OCI object and its size and sha256 are checked against
                     the checked-in pin. Registration is refused unless they
                     match. The object registered is the object measured.

  SAME-BOOT STATE    setup records the kernel's boot_id alongside what it
                     verified and what the resulting handler looked like. A
                     record from a previous boot describes a registration
                     this kernel no longer has, and is refused.

  HANDLER CONSTRAINT the live handler must still be enabled, still carry F,
                     and still present the exact aarch64 magic and mask —
                     and must still match, field for field, what setup
                     recorded.

  FUNCTIONAL PROOF   the build then runs the image's OWN ARM64 dpkg through
                     the chroot. Nothing about the above substitutes for it.

That chain is the boundary. It is narrower than "the running interpreter
hashes to X", and saying so plainly is the point: an R3 claim that overstates
itself is worth less than a smaller one that holds.

WHAT THIS FILE DELIBERATELY CANNOT DO
-------------------------------------
Register anything. There is no `docker run --privileged` here, no write to
binfmt_misc, and no repair path. Mutating the host's kernel state is an
explicit operator act and lives in exactly one place:

    scripts/appliance/setup-builder-host.sh

A build imports this file's answers. It never gets to change them.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import pwd
import subprocess
import sys
from pathlib import Path

# tarfile, tempfile and shutil are imported INSIDE the functions that need
# them, and that is not a style choice.
#
# The build-time gate runs inside the frozen runner container, whose Python
# is Debian's python3-minimal: it has no tarfile, no shutil, no gzip and no
# lzma. The runner is an A1/A2 pinned input — changing its Dockerfile would
# change the builder's identity and invalidate the reconstruction authority —
# so this file adapts to it rather than the other way round.
#
# It costs nothing, because the split falls exactly where the work does:
# reading an OCI object is a HOST act (setup, preservation, restore), and
# every one of those runs as the operator on a full Python. Verifying the
# host's registration reads two handler files and one JSON document, and
# needs none of it.

PIN_DEFAULT = Path(__file__).resolve().parent / "appliance-binfmt.pin.json"
SCHEMA = "nodegarden/appliance-binfmt/v1"
STATE_SCHEMA = "nodegarden/appliance-binfmt-host/v1"

# Identity fields, cheap scalars first, the long list last — the order a
# human wants them in when something disagrees.
IDENTITY_FIELDS = (
    "image_digest", "architecture", "os", "config_digest", "diff_ids",
    "qemu_path", "qemu_bytes", "qemu_sha256",
)

# What the pin fixes about the resulting registration, as opposed to about
# the object it comes from.
HANDLER_FIELDS = ("handler_magic", "handler_mask", "required_flags",
                  "emulated_architecture")

# The handler fields setup records and the build re-compares. `enabled` and
# `flags` are the load-bearing ones; `interpreter` is compared as TEXT, and
# never resolved as a path — see the module docstring.
RECORDED_HANDLER_FIELDS = ("name", "enabled", "flags", "magic", "mask",
                           "interpreter", "offset")


class BinfmtError(Exception):
    """An emulation-substrate failure with an operator-facing explanation.

    Same three-part shape as the shell's app_fail — what happened, why it
    matters, what to do — because this gate reports to the same developer
    through the same tooling."""

    def __init__(self, what: str, why: str = "", fix: str = ""):
        super().__init__(what)
        self.what, self.why, self.fix = what, why, fix


SETUP_HINT = (
    "Prepare the host once per boot, explicitly:\n"
    "      ./scripts/appliance/setup-builder-host.sh\n\n"
    "  A build never registers, repairs or replaces binfmt state. It reads it."
)


# ══ Docker, kept at arm's length ═══════════════════════════════
# Only the object-identity commands come through here. Nothing in this file
# runs a container.

def docker_bin() -> str:
    return os.environ.get("NG_APPLIANCE_DOCKER") or "docker"


def _run(args: list[str], *, stdout=subprocess.PIPE) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            [docker_bin(), *args], stdout=stdout, stderr=subprocess.PIPE, check=False,
        )
    except FileNotFoundError as exc:
        raise BinfmtError(
            f"Docker is not available ({docker_bin()})",
            "The approved ARM64 emulator ships as a container image, so "
            "reading its bytes needs a working Docker CLI.",
            "Install Docker and re-run.",
        ) from exc


def _local_id(reference: str) -> str | None:
    """The local image ID a reference names, or None if Docker has none.

    ADDRESSING only, and deliberately non-raising: two different references
    are tried for the same object and "no such image" is an ordinary answer
    for the first of them. `image inspect` cannot reach a registry, so
    nothing here can pull."""
    proc = _run(["image", "inspect", "--format", "{{.Id}}", reference])
    if proc.returncode != 0:
        return None
    handle = proc.stdout.decode().strip()
    return handle or None


def content_addresses(identity: dict) -> tuple[str, ...]:
    """The immutable local addresses the approved object can answer to.

    Docker's two image stores file a loaded image under two different
    digests, and neither of them is registry metadata:

      classic (overlay2)  `.Id` is the sha256 of the image CONFIG blob
      containerd          `.Id` is the OCI INDEX digest — the same digest
                          the pin already names as the registry digest

    Both are measured from, or pinned alongside, the archive that has just
    been verified, so trying them in turn is ADDRESSING and not guessing:
    whichever one answers, the bytes behind it are re-measured before
    anything is registered or run."""
    return tuple(address for address in
                 (identity.get("config_digest"), identity.get("image_digest"))
                 if address)


def content_handle(identity: dict) -> str:
    """The local object addressed by its own content, on either image store.

    A store answering an address with some OTHER id keys content by
    something this cannot reason about, and is refused rather than
    interpreted."""
    for address in content_addresses(identity):
        handle = _local_id(address)
        if handle is None:
            continue
        if handle != address:
            raise BinfmtError(
                "The loaded binfmt object is not the one it was addressed by",
                f"asked Docker for {address} and it answered {handle}.", "",
            )
        return handle
    raise BinfmtError(
        "The loaded binfmt object is not present locally: "
        + " / ".join(content_addresses(identity)),
        "`docker load` reported success, but Docker's image store holds no "
        "image at either content address carried by the verified archive.",
        "",
    )


def resolve_local_handle(reference: str, pin_path: Path | None = None) -> str:
    """The immutable LOCAL object the approved emulator is held under.

    A registry reference is tried first, because on a host that pulled this
    image that is the address carrying its provenance. A store that never
    pulled it cannot resolve that reference at all — `docker load` restores
    neither RepoDigests nor a repository name — so the pin's CONTENT
    addresses are tried next. Those are content, not provenance: an object
    answering to them hashes to the config blob the pin names, whose
    diff_ids in turn commit to every layer's bytes. The supply-chain digest
    is not inferred from them; that field is answered by the frozen pin,
    exactly as verify_archive() already answers it.

    Either way the bytes behind the handle are measured afterwards."""
    handle = _local_id(reference)
    if handle is not None:
        return handle
    identity = load_pin(pin_path)["identity"]
    if not any(_local_id(address) for address in content_addresses(identity)):
        raise BinfmtError(
            f"The pinned binfmt image is not present locally: {reference}",
            "Host setup consumes an already-approved emulator object. It "
            "deliberately does NOT pull one: an image fetched today under a "
            "mutable tag is a different emulator wearing the same name.",
            "Restore the preserved object:\n"
            "      ./scripts/appliance/setup-builder-host.sh --restore\n\n"
            "  or make the exact pinned object available in Docker's store.",
        )
    return content_handle(identity)


def save_archive(handle: str, destination: Path) -> None:
    """`docker save` the exact local object to a file. No pull, no build."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("wb") as fh:
        proc = _run(["save", handle], stdout=fh)
    if proc.returncode != 0:
        destination.unlink(missing_ok=True)
        raise BinfmtError(
            f"Could not export the binfmt image {handle}",
            proc.stderr.decode(errors="replace").strip(), "",
        )


# ══ Reading an OCI object ══════════════════════════════════════
# Everything below reads a `docker save` archive and nothing else, so the
# same code measures a live local image and a preserved archive. An archive
# can therefore be verified with no Docker on the machine at all.

def _member(tar, name: str) -> bytes:
    try:
        handle = tar.extractfile(name)
    except KeyError:
        handle = None
    if handle is None:
        raise BinfmtError(
            f"The binfmt image archive has no member '{name}'",
            "It is not a readable OCI layout.", "",
        )
    return handle.read()


def _layer_lookup(tar, layers: list[str], wanted: str) -> bytes:
    """The file at `wanted`, resolved through the layer stack in order.

    Later layers win, and a whiteout in a later layer deletes the file, which
    is how an overlay filesystem would answer. Reading the first hit instead
    would happily return a build-stage binary that the finished image does
    not actually contain."""
    import tarfile

    rel = wanted.lstrip("/")
    whiteout = str(Path(rel).parent / (".wh." + Path(rel).name))
    found: bytes | None = None
    for layer in layers:
        blob = io.BytesIO(_member(tar, layer))
        with tarfile.open(fileobj=blob, mode="r") as inner:
            for entry in inner.getmembers():
                # removeprefix, not lstrip: lstrip strips CHARACTERS, so a
                # root-level whiteout ".wh.x" would come back as "wh.x" and
                # never match.
                name = entry.name.removeprefix("./")
                if name == whiteout:
                    found = None
                elif name == rel:
                    # A later layer that replaces the path with a symlink or
                    # a directory removes the file as surely as a whiteout
                    # does; keeping the earlier layer's bytes would report an
                    # emulator this object does not actually present.
                    extracted = inner.extractfile(entry) if entry.isfile() else None
                    found = extracted.read() if extracted else None
    if found is None:
        raise BinfmtError(
            f"The pinned binfmt image does not contain {wanted}",
            "The approved emulator is identified by the bytes at that exact "
            "path inside that exact object.", "",
        )
    return found


def measure(archive: Path, qemu_path: str) -> tuple[dict, bytes]:
    """Measure an object's identity from its own bytes; return it and QEMU.

    Every identity field is read out of the config blob AFTER that blob has
    been proved to hash to the digest it is stored under, so a tampered
    archive cannot describe itself."""
    import tarfile

    with tarfile.open(archive, mode="r") as tar:
        manifest = json.loads(_member(tar, "manifest.json").decode())
        if not manifest:
            raise BinfmtError("The binfmt image archive has an empty manifest", "", "")
        config_member = manifest[0]["Config"]
        config_bytes = _member(tar, config_member)

        digest = hashlib.sha256(config_bytes).hexdigest()
        stated = Path(config_member).name.removesuffix(".json")
        if stated != digest:
            raise BinfmtError(
                "The binfmt image's config blob does not hash to its own digest",
                f"stored under {stated}, hashes to {digest}. The object is "
                "damaged or has been tampered with.", "",
            )

        config = json.loads(config_bytes)
        qemu = _layer_lookup(tar, list(manifest[0]["Layers"]), qemu_path)

    identity = {
        "architecture": config.get("architecture"),
        "os": config.get("os"),
        "config_digest": f"sha256:{digest}",
        "diff_ids": list(config.get("rootfs", {}).get("diff_ids", [])),
        "qemu_path": qemu_path,
        "qemu_bytes": len(qemu),
        "qemu_sha256": hashlib.sha256(qemu).hexdigest(),
    }
    return identity, qemu


def measure_local(handle: str, image_digest: str,
                  pin_path: Path | None = None) -> tuple[dict, bytes]:
    """Measure the local object behind a handle, from its own bytes.

    `image_digest` is supplied rather than derived: a handle is not a
    substitute for it, because `.Id` is whatever Docker's local store happens
    to key this object under."""
    import tempfile

    pin = load_pin(pin_path)
    with tempfile.TemporaryDirectory(prefix="ng-binfmt-") as tmp:
        archive = Path(tmp) / "binfmt.oci.tar"
        save_archive(handle, archive)
        identity, qemu = measure(archive, pin["identity"]["qemu_path"])
    identity["image_digest"] = image_digest
    return identity, qemu


def observed_identity(reference: str, pin_path: Path | None = None) -> tuple[str, dict, bytes]:
    """Measure the local object a reference names. Returns (handle, identity, qemu)."""
    handle = resolve_local_handle(reference, pin_path)
    # The digest the object was ADDRESSED by is part of what is pinned.
    identity, qemu = measure_local(handle, _repo_digest(reference, handle), pin_path)
    return handle, identity, qemu


def _repo_digest(reference: str, handle: str) -> str:
    """The registry digest the local object carries, if it carries one.

    A digest reference resolves to it directly. Falling back to the handle
    would let an object with no provenance at all pass as if it had some, so
    the fallback is an empty string, which never equals a pinned digest."""
    if "@sha256:" in reference:
        return reference.split("@", 1)[1]
    proc = _run(["image", "inspect", "--format", "{{json .RepoDigests}}", handle])
    if proc.returncode != 0:
        return ""
    try:
        digests = json.loads(proc.stdout.decode() or "[]")
    except json.JSONDecodeError:
        return ""
    for entry in digests or []:
        if "@" in entry:
            return entry.split("@", 1)[1]
    return ""


# ══ The pin ════════════════════════════════════════════════════

def load_pin(path: Path | None = None) -> dict:
    pin_path = path or Path(os.environ.get("NG_APPLIANCE_BINFMT_PIN") or PIN_DEFAULT)
    try:
        doc = json.loads(pin_path.read_text())
    except FileNotFoundError as exc:
        raise BinfmtError(f"The binfmt pin is missing: {pin_path}", "", "") from exc
    except json.JSONDecodeError as exc:
        raise BinfmtError(
            f"The binfmt pin is not valid JSON: {pin_path}", str(exc), ""
        ) from exc

    if doc.get("schema") != SCHEMA:
        raise BinfmtError(
            f"Unknown binfmt pin schema: {doc.get('schema')!r}",
            f"This tool implements {SCHEMA}.", "",
        )
    identity = doc.get("identity")
    if not isinstance(identity, dict):
        raise BinfmtError(f"The binfmt pin has no identity block: {pin_path}", "", "")
    for field in ("image_repository", *IDENTITY_FIELDS, *HANDLER_FIELDS):
        if not identity.get(field):
            raise BinfmtError(
                f"The binfmt pin is missing its {field}: {pin_path}",
                "A pin that does not fix every field is not a pin.", "",
            )
    if not isinstance(identity["diff_ids"], list):
        raise BinfmtError("The binfmt pin's diff_ids is not a list", "", "")
    if "F" not in identity["required_flags"]:
        raise BinfmtError(
            "The binfmt pin does not require flag F",
            "Without F the kernel does not hold the interpreter open, and the "
            "build would need a QEMU binary of its own inside the image. That "
            "path is not approved and has no identity.", "",
        )
    return doc


def default_reference(pin_path: Path | None = None) -> str:
    """The reference the approved object is looked for under.

    Built from the pin, so the pin is the only place an approved object is
    named, and always a DIGEST reference — Docker resolves that against local
    content and the mutable `:latest` tag gets no vote.

    Overridable via NG_APPLIANCE_BINFMT_IMAGE ONLY so the fault-path tests
    can aim production code at a throwaway object. An override changes where
    this looks, never what it demands: a wrong object under any name still
    fails the pin."""
    identity = load_pin(pin_path)["identity"]
    return f"{identity['image_repository']}@{identity['image_digest']}"


def _fmt(value) -> str:
    return "\n        ".join(value) if isinstance(value, list) else str(value)


def compare(pinned: dict, observed: dict, fields=IDENTITY_FIELDS) -> list[str]:
    """Every field that disagrees, reported together — not just the first.

    An operator debugging a drifted toolchain should not have to re-run the
    gate once per wrong field."""
    problems = []
    for field in fields:
        want, got = pinned.get(field), observed.get(field)
        if want != got:
            problems.append(
                f"{field}:\n      expected {_fmt(want)}\n      actual   {_fmt(got)}"
            )
    return problems


def verify(reference: str, pin_path: Path | None = None) -> tuple[str, dict, bytes]:
    """Verify a local candidate object against the pin.

    Returns the handle, the measured identity and the verified QEMU bytes.
    The caller registers THAT object — re-resolving the reference afterwards
    would reopen exactly the window this closes."""
    pin = load_pin(pin_path)
    handle, observed, qemu = observed_identity(reference, pin_path)
    problems = compare(pin["identity"], observed)
    if problems:
        raise BinfmtError(
            f"The local binfmt object is not the approved one ({reference})",
            "The ARM64 emulator this host would register is a different "
            "build:\n\n    " + "\n\n    ".join(problems),
            "Restore the preserved object:\n"
            "      ./scripts/appliance/setup-builder-host.sh --restore\n\n"
            "  Nothing is pulled to resolve this. Pulling would produce a "
            "third emulator\n  and prove nothing about either.",
        )
    return handle, observed, qemu


# ══ Preservation ═══════════════════════════════════════════════
# The OCI object and the extracted emulator, kept where Docker cannot lose
# them. Which of the two is IDENTITY matters: the archive's own sha256 is
# transport evidence, because a later re-export of the identical image may
# hash differently and still be the same emulator. The QEMU binary's sha256
# and the pinned OCI digest are identity.

def store_dir() -> Path:
    """Where preserved toolchain objects live. Outside Git, always."""
    override = os.environ.get("NG_APPLIANCE_TOOLCHAIN_DIR")
    if override:
        return Path(override)
    return _operator_home() / ".cache" / "nodegarden" / "toolchain"


def _operator_home() -> Path:
    """The home of the human who set this host up, not of the process.

    Setup is run by an operator as themselves. The build that later reads
    what setup wrote may be running as root — `--native` under sudo, or
    inside the runner container — and root's home holds none of it. Resolving
    SUDO_USER keeps one location for one machine's state instead of two that
    disagree about whether the host is prepared."""
    if os.geteuid() == 0:
        sudo_user = os.environ.get("SUDO_USER")
        if sudo_user:
            try:
                return Path(pwd.getpwnam(sudo_user).pw_dir)
            except KeyError:
                pass
    return Path.home()


def store_path(pin_path: Path | None = None) -> Path:
    """The preserved object's directory for a given pin.

    Addressed by the object's own CONFIG digest — the same rule the preserved
    builder follows — so preserving one emulator can never land on top of a
    different one."""
    identity = load_pin(pin_path)["identity"]
    slug = identity["config_digest"].replace(":", "-")
    return store_dir() / "appliance-binfmt" / slug


def verify_archive(archive: Path, pin_path: Path | None = None) -> dict:
    """Verify a preserved archive from its own bytes. Docker is not consulted."""
    pin = load_pin(pin_path)
    if not archive.is_file():
        raise BinfmtError(f"No preserved binfmt archive at {archive}", "", "")
    identity, _ = measure(archive, pin["identity"]["qemu_path"])
    # An archive cannot carry the registry digest it was pulled under, so
    # that one field is answered by the pin it just satisfied on every other.
    identity["image_digest"] = pin["identity"]["image_digest"]
    problems = compare(pin["identity"], identity)
    if problems:
        raise BinfmtError(
            f"The preserved binfmt archive is not the approved object ({archive})",
            "\n\n    ".join(problems), "",
        )
    identity["archive"] = str(archive)
    identity["archive_bytes"] = archive.stat().st_size
    identity["archive_sha256"] = _file_sha256(archive)
    return identity


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def preserve(reference: str, pin_path: Path | None = None) -> dict:
    """Export the approved object and its emulator to the store.

    At most ONE `docker save`, straight to the destination: an object already
    preserved here is re-verified from its own bytes on disk, which needs no
    daemon at all. Re-running setup on a prepared host therefore costs
    nothing and still proves the same thing."""
    pin = load_pin(pin_path)
    directory = store_path(pin_path)
    archive = directory / "binfmt.oci.tar"
    qemu_file = directory / "qemu-aarch64"
    directory.mkdir(parents=True, exist_ok=True)

    if not archive.exists():
        # Never clobber: this path is content-addressed, so an archive
        # already here is either this same object — nothing to export — or
        # something that does not belong at this address and wants a human,
        # not an overwrite.
        handle = resolve_local_handle(reference, pin_path)
        try:
            save_archive(handle, archive)
        except BinfmtError:
            archive.unlink(missing_ok=True)
            raise

    # Verified from the bytes that are actually on disk, so a truncated or
    # swapped archive is caught here rather than at the next restore.
    try:
        identity = verify_archive(archive, pin_path)
    except BinfmtError:
        raise
    _, qemu = measure(archive, pin["identity"]["qemu_path"])

    if qemu_file.exists():
        if _file_sha256(qemu_file) != identity["qemu_sha256"]:
            raise BinfmtError(
                f"A different qemu-aarch64 is already preserved at {qemu_file}",
                "This directory is addressed by the approved object's config "
                "digest, so nothing else should ever be here.",
                "Inspect it and move it aside yourself.",
            )
    else:
        qemu_file.write_bytes(qemu)
        qemu_file.chmod(0o755)

    identity["qemu_object"] = str(qemu_file)
    return identity


def load_archive(archive: Path, pin_path: Path | None = None) -> str:
    """Verify a preserved archive, load it, and re-identify what came back.

    The archive is the supply-chain authority: verify_archive() proves it is
    the frozen object and answers the one field an archive cannot carry — the
    registry digest it was pulled under — from the pin it satisfied on every
    other. What Docker hands back is then identified by CONTENT — see
    content_addresses() for the two digests the two image stores file a
    loaded image under — and re-measured against the pin, so no RepoDigests,
    no tag and no prior pull is needed anywhere on this path.

    Re-resolving the pinned registry reference here is what made restore
    impossible on a genuinely fresh worker: `docker load` restores neither
    RepoDigests nor a repository name, so that reference resolved to nothing
    on precisely the hosts this path exists to serve.

    `docker load` stdout is never the anchor. It is a human-readable line
    that names whatever tag the archive happened to carry; the object is
    found by the digest measured before the load and re-measured after it."""
    identity = verify_archive(archive, pin_path)
    with archive.open("rb") as fh:
        proc = subprocess.run(
            [docker_bin(), "load"], stdin=fh,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
    if proc.returncode != 0:
        raise BinfmtError(
            f"Could not load the preserved binfmt object from {archive}",
            proc.stderr.decode(errors="replace").strip(), "",
        )
    handle = content_handle(identity)
    observed, _ = measure_local(handle, identity["image_digest"], pin_path)
    problems = compare(load_pin(pin_path)["identity"], observed)
    if problems:
        raise BinfmtError(
            "The object Docker loaded is not the one the archive was verified as",
            "The archive satisfied the pin, but what came back out of the "
            "image store does not:\n\n    " + "\n\n    ".join(problems),
            "",
        )
    return handle


# ══ The handler ════════════════════════════════════════════════
# Overridable so the fault-path tests can exercise "no handler", "disabled",
# "wrong magic" and "flags without F" without touching the host kernel's
# binfmt table. The default is the only path a real build reads.

def binfmt_dir() -> Path:
    return Path(os.environ.get("APPLIANCE_BINFMT_DIR") or "/proc/sys/fs/binfmt_misc")


def read_handler(directory: Path | None = None, pin_path: Path | None = None) -> dict | None:
    """The aarch64 registration, found by its MAGIC rather than by name.

    tonistiigi/binfmt, qemu-user-static and a hand-rolled registration spell
    the handler name three different ways; what makes an entry the aarch64
    one is what it matches on."""
    directory = directory or binfmt_dir()
    magic_pin = load_pin(pin_path)["identity"]["handler_magic"]
    if not directory.is_dir():
        return None
    for entry in sorted(directory.iterdir()):
        if entry.name in ("register", "status") or not entry.is_file():
            continue
        try:
            text = entry.read_text()
        except OSError:
            continue
        parsed = _parse_handler(entry.name, text)
        if parsed.get("magic") == magic_pin:
            return parsed
    return None


def _parse_handler(name: str, text: str) -> dict:
    parsed = {"name": name, "enabled": False, "flags": "", "magic": "",
              "mask": "", "interpreter": "", "offset": ""}
    for line in text.splitlines():
        line = line.strip()
        if line == "enabled":
            parsed["enabled"] = True
        elif line == "disabled":
            parsed["enabled"] = False
        elif line.startswith("flags:"):
            parsed["flags"] = line.split(":", 1)[1].strip()
        elif line.startswith("interpreter "):
            parsed["interpreter"] = line.split(" ", 1)[1].strip()
        elif line.startswith("magic "):
            parsed["magic"] = line.split(" ", 1)[1].strip()
        elif line.startswith("mask "):
            parsed["mask"] = line.split(" ", 1)[1].strip()
        elif line.startswith("offset "):
            parsed["offset"] = line.split(" ", 1)[1].strip()
    return parsed


def check_handler(handler: dict | None, pin: dict) -> list[str]:
    """What is wrong with a live registration, measured against the pin.

    Note what is NOT checked: whether `interpreter` names a file that exists.
    Under flag F it does not, and requiring it would reject exactly the
    approved configuration. See the module docstring."""
    identity = pin["identity"]
    if handler is None:
        return ["no aarch64 binfmt_misc handler is registered on this kernel"]
    problems = []
    if not handler["enabled"]:
        problems.append(f"handler '{handler['name']}' is registered but disabled")
    if handler["magic"] != identity["handler_magic"]:
        problems.append(
            "handler magic:\n"
            f"      expected {identity['handler_magic']}\n"
            f"      actual   {handler['magic'] or '(none)'}"
        )
    if handler["mask"] != identity["handler_mask"]:
        problems.append(
            "handler mask:\n"
            f"      expected {identity['handler_mask']}\n"
            f"      actual   {handler['mask'] or '(none)'}"
        )
    for flag in identity["required_flags"]:
        if flag not in handler["flags"]:
            problems.append(
                f"handler flags '{handler['flags'] or '(none)'}' do not contain "
                f"the required flag {flag}"
            )
    return problems


# ══ Same-boot host-setup state ═════════════════════════════════

def boot_id() -> str:
    """This kernel boot's identity.

    The one fact that makes a setup record mean anything: a registration does
    not survive a reboot, so a record from an earlier boot describes state
    this kernel does not have."""
    override = os.environ.get("NG_APPLIANCE_BOOT_ID_FILE")
    path = Path(override) if override else Path("/proc/sys/kernel/random/boot_id")
    try:
        return path.read_text().strip()
    except OSError as exc:
        raise BinfmtError(
            f"Could not read the kernel boot id from {path}", str(exc), ""
        ) from exc


def state_path() -> Path:
    return store_dir() / "host" / "arm64-binfmt.json"


def write_state(identity: dict, handler: dict, evidence: dict) -> Path:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema": STATE_SCHEMA,
        "boot_id": boot_id(),
        "identity": {
            "image_digest": identity["image_digest"],
            "config_digest": identity["config_digest"],
            "qemu_path": identity["qemu_path"],
            "qemu_bytes": identity["qemu_bytes"],
            "qemu_sha256": identity["qemu_sha256"],
        },
        "handler": {field: handler[field] for field in RECORDED_HANDLER_FIELDS},
        "evidence": evidence,
        "limitation": (
            "This record does NOT cryptographically re-identify the interpreter "
            "the kernel is holding. Under binfmt_misc flag F the kernel opened "
            "that inode at registration time and it has no host pathname to "
            "re-hash. What this record asserts is narrower and checkable: "
            "during THIS kernel boot, NodeGarden verified these exact QEMU bytes "
            "out of this exact OCI object and then registered them, and the "
            "resulting handler had these properties."
        ),
    }
    path.write_text(json.dumps(document, indent=2) + "\n")
    return path


def read_state() -> dict:
    path = state_path()
    try:
        document = json.loads(path.read_text())
    except FileNotFoundError as exc:
        raise BinfmtError(
            "This host has no NodeGarden ARM64 emulation setup record",
            "An Appliance build runs ARM64 code through the host kernel's "
            "binfmt handler. It will not do that through a registration whose "
            "provenance nobody recorded — an ambient handler could be any "
            "emulator, of any version, from any source.\n\n"
            f"  Expected: {path}",
            SETUP_HINT,
        ) from exc
    except json.JSONDecodeError as exc:
        raise BinfmtError(
            f"The ARM64 emulation setup record is not valid JSON: {path}",
            str(exc), SETUP_HINT,
        ) from exc
    if document.get("schema") != STATE_SCHEMA:
        raise BinfmtError(
            f"Unknown setup record schema: {document.get('schema')!r}",
            f"This tool implements {STATE_SCHEMA}.", SETUP_HINT,
        )
    for field in ("boot_id", "identity", "handler"):
        if not document.get(field):
            raise BinfmtError(
                f"The ARM64 emulation setup record has no {field}: {path}",
                "A record missing any of its fields is not evidence of "
                "anything.", SETUP_HINT,
            )
    return document


# ══ The build-time gate ════════════════════════════════════════

def verify_host(pin_path: Path | None = None) -> dict:
    """Everything a build checks before it is allowed to emulate ARM64.

    Read-only from end to end. If this refuses, the answer is never for the
    build to fix the host — it is for the operator to run setup and for the
    build to be re-run."""
    pin = load_pin(pin_path)
    handler = read_handler(pin_path=pin_path)

    problems = check_handler(handler, pin)
    if problems:
        raise BinfmtError(
            "The host's ARM64 binfmt handler is not the approved registration",
            "An ARM64 image is prepared by running its own userspace under "
            "QEMU. This host cannot do that in the approved way:\n\n    "
            + "\n\n    ".join(problems),
            SETUP_HINT,
        )
    assert handler is not None

    state = read_state()

    current = boot_id()
    if state["boot_id"] != current:
        raise BinfmtError(
            "The ARM64 emulation setup record is from a previous boot",
            "binfmt registrations do not survive a reboot, so a record made "
            "before this one describes a registration this kernel no longer "
            "has. Whatever is registered now was put there by something "
            f"else.\n\n      recorded {state['boot_id']}\n      current  {current}",
            SETUP_HINT,
        )

    identity_problems = compare(
        pin["identity"], state["identity"],
        ("image_digest", "config_digest", "qemu_path", "qemu_bytes", "qemu_sha256"),
    )
    if identity_problems:
        raise BinfmtError(
            "The ARM64 emulator this host registered is not the approved one",
            "Setup recorded verifying a different emulator than the one this "
            "source tree pins:\n\n    " + "\n\n    ".join(identity_problems),
            SETUP_HINT,
        )

    drift = [
        f"{field}:\n      recorded {state['handler'].get(field)!r}"
        f"\n      current  {handler[field]!r}"
        for field in RECORDED_HANDLER_FIELDS
        if state["handler"].get(field) != handler[field]
    ]
    if drift:
        raise BinfmtError(
            "The live ARM64 handler is not the one this host's setup recorded",
            "The registration has been changed since it was verified, so the "
            "record no longer describes what would execute:\n\n    "
            + "\n\n    ".join(drift),
            SETUP_HINT,
        )

    return {"handler": handler, "state": state, "boot_id": current}


# ══ CLI ════════════════════════════════════════════════════════

def _reference(explicit: str | None, pin_path: Path | None) -> str:
    return (explicit or os.environ.get("NG_APPLIANCE_BINFMT_IMAGE")
            or default_reference(pin_path))


def _image(args) -> str:
    return _reference(getattr(args, "image", None), _pin(args))


def _pin(args) -> Path | None:
    return Path(args.pin) if getattr(args, "pin", None) else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="binfmt.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("identity", "verify", "preserve"):
        p = sub.add_parser(name)
        p.add_argument("--image")
        p.add_argument("--pin")
        p.add_argument("--quiet", action="store_true")

    sub.add_parser("pin").add_argument("--pin")
    sub.add_parser("store-path").add_argument("--pin")
    sub.add_parser("state-path").add_argument("--pin")
    sub.add_parser("boot-id")
    sub.add_parser("reference").add_argument("--pin")

    p = sub.add_parser("extract")
    p.add_argument("destination")
    p.add_argument("--image")
    p.add_argument("--pin")

    for name in ("verify-archive", "load-archive"):
        p = sub.add_parser(name)
        p.add_argument("archive")
        p.add_argument("--pin")

    p = sub.add_parser("handler")
    p.add_argument("--pin")

    p = sub.add_parser("record")
    p.add_argument("--image")
    p.add_argument("--pin")
    p.add_argument("--proof", default="")
    p.add_argument("--source-commit", default="")
    p.add_argument("--qemu-version", default="")

    p = sub.add_parser("verify-host")
    p.add_argument("--pin")
    p.add_argument("--quiet", action="store_true")
    # D3.6.2D: write what THIS gate verified, so the build's evidence carries
    # the emulator identity the build actually ran through rather than the one
    # its pin names. Written from the same verify_host() result the caller's
    # exit status came from; nothing is re-read to produce it.
    p.add_argument("--record", help="write the verified emulation here")

    args = parser.parse_args(argv)

    try:
        if args.command == "pin":
            print(json.dumps(load_pin(_pin(args))["identity"], indent=2))

        elif args.command == "identity":
            _, observed, _ = observed_identity(_image(args), _pin(args))
            print(json.dumps(observed, indent=2))

        elif args.command == "verify":
            handle, observed, _ = verify(_image(args), _pin(args))
            # stdout is the runtime handle and NOTHING else: the caller
            # captures it in a command substitution and registers THAT.
            print(handle)
            if not args.quiet:
                print(
                    f"binfmt object verified: {observed['image_digest']}\n"
                    f"qemu-aarch64 verified:  {observed['qemu_sha256']} "
                    f"({observed['qemu_bytes']} bytes)",
                    file=sys.stderr,
                )

        elif args.command == "extract":
            _, observed, qemu = verify(_image(args), _pin(args))
            destination = Path(args.destination)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(qemu)
            destination.chmod(0o755)
            print(json.dumps(observed, indent=2))

        elif args.command == "store-path":
            print(store_path(_pin(args)))

        elif args.command == "state-path":
            print(state_path())

        elif args.command == "boot-id":
            print(boot_id())

        elif args.command == "reference":
            print(default_reference(_pin(args)))

        elif args.command == "preserve":
            print(json.dumps(preserve(_image(args), _pin(args)), indent=2))

        elif args.command == "verify-archive":
            print(json.dumps(verify_archive(Path(args.archive), _pin(args)), indent=2))

        elif args.command == "load-archive":
            print(load_archive(Path(args.archive), _pin(args)))

        elif args.command == "handler":
            handler = read_handler(pin_path=_pin(args))
            if handler is None:
                raise BinfmtError(
                    "No aarch64 binfmt_misc handler is registered on this kernel",
                    "", SETUP_HINT,
                )
            print(json.dumps(handler, indent=2))

        elif args.command == "record":
            _, observed, _ = verify(_image(args), _pin(args))
            handler = read_handler(pin_path=_pin(args))
            problems = check_handler(handler, load_pin(_pin(args)))
            if problems:
                raise BinfmtError(
                    "Refusing to record a handler that does not satisfy the pin",
                    "\n\n    ".join(problems), "",
                )
            assert handler is not None
            evidence = {
                "arm64_exec_proof": args.proof,
                "setup_source_commit": args.source_commit,
                "qemu_version": args.qemu_version,
                "kernel": os.uname().release,
                "setup_timestamp": subprocess.run(
                    ["date", "-u", "+%Y-%m-%dT%H:%M:%SZ"],
                    capture_output=True, text=True, check=False,
                ).stdout.strip(),
            }
            print(write_state(observed, handler, evidence))

        elif args.command == "verify-host":
            result = verify_host(_pin(args))
            handler, state = result["handler"], result["state"]
            if args.record:
                import evidence  # noqa: PLC0415  same directory, evidence only
                evidence.write_record(
                    args.record,
                    evidence.emulation_record(
                        result,
                        _pin(args) or Path(
                            os.environ.get("NG_APPLIANCE_BINFMT_PIN") or PIN_DEFAULT)))
            # Tab-separated so a shell can read the fields it needs without
            # a JSON parser, and so an interpreter path containing spaces
            # survives the trip.
            print("\t".join((
                handler["name"], handler["flags"], handler["interpreter"],
                state["identity"]["qemu_sha256"], result["boot_id"],
            )))
            if not args.quiet:
                print(
                    f"ARM64 emulation verified: handler '{handler['name']}' "
                    f"flags {handler['flags']}, qemu "
                    f"{state['identity']['qemu_sha256'][:12]}, boot "
                    f"{result['boot_id']}",
                    file=sys.stderr,
                )

    except BinfmtError as err:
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
