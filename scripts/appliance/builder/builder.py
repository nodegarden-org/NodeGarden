#!/usr/bin/env python3
"""builder.py — the NodeGarden Appliance builder-toolchain identity gate.

    scripts/appliance/builder/builder.py identity [--image=REF]
    scripts/appliance/builder/builder.py verify   [--image=REF] [--quiet]
    scripts/appliance/builder/builder.py pin
    scripts/appliance/builder/builder.py export   ARCHIVE [--image=REF]
    scripts/appliance/builder/builder.py load     ARCHIVE

WHAT THIS FILE IS
-----------------
The Appliance image builder does not run on the developer's machine. It runs
inside a container — the "runner" — because it needs root, losetup, sfdisk,
resize2fs and chroot, and asking a developer to hand those to a build script
is not a reasonable thing to do.

Until D3.6.2 that runner was rebuilt, from a Dockerfile, at the top of every
single Appliance entry point. That is a provenance hole big enough to drive
the whole image through: the Dockerfile's FROM is digest-pinned, but the
`apt-get install` beneath it resolves against whatever Debian is serving that
afternoon. Two builds a week apart ran on two different toolchains, and
nothing recorded that they had.

So the runner stops being something a build MAKES and becomes something a
build CONSUMES: a frozen input, exactly like the pinned Raspberry Pi OS base
image and the frozen .deb closure. This file is the gate that input passes
through.

WHAT IDENTITY MEANS HERE
------------------------
This is the part that is easy to get wrong, so it is worth being explicit.

AUTHORITATIVE — the EXACT BUILDER OCI OBJECT identity:

    config digest       the sha256 of the OCI image config blob, which is
                        what actually fixes the environment: architecture,
                        os, env, entrypoint and the rootfs diff_ids
    rootfs diff_ids     ordered, the uncompressed layer content hashes
    architecture, os    read back OUT of that config, not from a projection

"Exact object", not "semantic": these fields identify one particular OCI
object, byte for byte, and they are strictly narrower than "a builder that
behaves the same way". The approved config blob happens to contain the
wall-clock instant its build finished, so a rebuild that installs the same
124 packages into the same filesystem still lands on a different config
digest — and this gate refuses it, correctly.

That distinction is the whole of D3.6.2A2. A rebuilt candidate is measured
against builder/appliance-builder.reconstruct.json, which fixes package state,
canonical rootfs and canonical runtime config; satisfying it makes something a
validated RECOVERY CANDIDATE, never the approved object and never eligible for
a release. Nothing in this file relaxes to accommodate it.

NOT AUTHORITATIVE — deliberately, and each for its own reason:

    `docker image inspect .Id`
        Under Docker's containerd image store this is the OCI *index*
        digest; under the classic store it is the config digest. The same
        image reports two different values depending on how the daemon
        happens to be configured, so it cannot be a cross-host identity. It
        is a fine LOCAL HANDLE, and this file uses it as exactly that.

    the repo:tag
        `nodegarden/appliance-builder:1` is a mutable pointer. Anyone with a
        Docker socket can retag anything to it. It names a candidate; it
        never certifies one.

    the `docker save` archive sha256
        Transport evidence. A re-export of the identical image is allowed to
        produce different archive bytes — tar ordering, media types and
        daemon version all leak in — while restoring the same config digest
        and the same diff_ids. Pinning the archive hash would pin the
        packaging, not the toolchain.

    the OCI index digest
        Recorded as evidence because it is what the audit observed, but it
        does not survive a save/load round trip, so it fails the one test an
        identity has to pass: still being true tomorrow.

HOW THE CONFIG BLOB IS READ
---------------------------
There is no unprivileged Docker command that prints an image's config blob.
`docker image inspect` prints a *projection* of it; `ctr content get` needs
the containerd socket, which means root; `docker buildx imagetools inspect`
resolves against a REGISTRY, which is precisely the thing this gate exists
to prevent.

What is left is `docker save`, which streams an OCI layout. So that is what
this does — twice, streaming, extracting only the members it needs and never
writing the ~150 MB of layer blobs to disk:

    pass 1   manifest.json           -> names the config blob
    pass 2   blobs/sha256/<config>   -> the config bytes themselves

The config blob is then hashed and the hash must equal the name it was
stored under. That is what makes this a verification rather than a reading:
a tampered daemon can put anything at that path, but it cannot make the
bytes hash to a digest they do not hash to.

Everything compared afterwards — architecture, os, diff_ids — is parsed out
of those verified bytes, NOT out of `docker image inspect`. Docker is asked
exactly one question it is trusted to answer: "which local object does this
name currently refer to?"

NO NETWORK, EVER
----------------
Nothing here pulls, and nothing here builds. `docker save`, `docker image
inspect` and `docker load` are local-store operations. The runtime handle
this file emits is an image ID, and the callers run it with `--pull=never`,
so even a mistyped reference cannot become a registry round trip.

TEST OVERRIDES
--------------
NG_APPLIANCE_DOCKER        the docker binary to invoke
NG_APPLIANCE_BUILDER_IMAGE the candidate reference to verify
NG_APPLIANCE_BUILDER_PIN   the pin file to verify against

The first two are how the fault paths — no builder, wrong builder — are
proved against production code without endangering the real one.

Note what an override CANNOT do: none of them relaxes a requirement. Pointing
this gate at a different reference changes WHERE it looks, never WHAT it
demands. A wrong builder under any name still fails.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

PIN_DEFAULT = Path(__file__).resolve().parent / "appliance-builder.pin.json"
SCHEMA = "nodegarden/appliance-builder/v1"
DEFAULT_IMAGE = "nodegarden/appliance-builder:1"

# Identity fields, in the order a human wants to read them when something is
# wrong: the cheap scalars first, the long list last.
IDENTITY_FIELDS = ("architecture", "os", "config_digest", "diff_ids")


class BuilderError(Exception):
    """A builder-toolchain failure with an operator-facing explanation.

    Carries the same three-part shape as the shell's app_fail — what
    happened, why it matters, what to do — because this gate reports to the
    same developer through the same tooling."""

    def __init__(self, what: str, why: str = "", fix: str = ""):
        super().__init__(what)
        self.what, self.why, self.fix = what, why, fix


# ══ Docker, kept at arm's length ═══════════════════════════════

def docker_bin() -> str:
    return os.environ.get("NG_APPLIANCE_DOCKER") or "docker"


def _run(args: list[str], *, capture_stdout: bool = True) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            [docker_bin(), *args],
            stdout=subprocess.PIPE if capture_stdout else subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=False,
        )
    except FileNotFoundError as exc:
        raise BuilderError(
            f"Docker is not available ({docker_bin()})",
            "The Appliance builder toolchain is a container image, so reading "
            "it needs a working Docker CLI.",
            "Install Docker, or run the build as root with --native.",
        ) from exc


def resolve_local_handle(reference: str) -> str:
    """The immutable LOCAL object a mutable reference currently names.

    This is the one place Docker's own view is taken at face value, and it is
    taken for addressing only. The bytes behind this handle are verified
    afterwards; if they are wrong, the handle is refused.

    Nothing here can reach a registry: `image inspect` never pulls."""
    proc = _run(["image", "inspect", "--format", "{{.Id}}", reference])
    if proc.returncode != 0:
        raise BuilderError(
            f"The pinned Appliance builder image is not present locally: {reference}",
            "This build consumes an already-qualified builder toolchain. It "
            "deliberately does NOT build one, because a builder assembled from "
            "live Debian packages is a toolchain nobody can describe later.",
            "Restore the preserved builder:\n"
            "      ./scripts/appliance/acquire-appliance-builder.sh\n\n"
            "  It loads the exact preserved image and re-verifies it after loading.",
        )
    handle = proc.stdout.decode().strip()
    if not handle:
        raise BuilderError(
            f"Docker returned no image ID for {reference}", "", ""
        )
    return handle


def _save_member(handle: str, member: str) -> bytes:
    """One streamed `docker save`, keeping a single archive member.

    The layer blobs are ~150 MB and are of no interest here, so they are
    streamed past rather than unpacked. tar writes only the named member to
    stdout and skips the rest."""
    tar = shutil.which("tar")
    if tar is None:
        raise BuilderError("tar is not available", "", "Install tar.")
    save = subprocess.Popen(
        [docker_bin(), "save", handle],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    assert save.stdout is not None
    extract = subprocess.Popen(
        [tar, "-xO", "-f", "-", member],
        stdin=save.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    save.stdout.close()
    out, _ = extract.communicate()
    save_err = save.stderr.read() if save.stderr else b""
    save.wait()
    if extract.returncode != 0 or not out:
        detail = save_err.decode(errors="replace").strip()
        raise BuilderError(
            f"Could not read '{member}' out of the builder image {handle}",
            detail or "The image did not export a readable OCI layout.",
            "The local builder object may be damaged. Restore it with "
            "./scripts/appliance/acquire-appliance-builder.sh",
        )
    return out


def observed_identity(reference: str) -> tuple[str, dict]:
    """Return (local handle, identity measured from the image's own config).

    Every identity field is read out of the config blob AFTER that blob has
    been proved to hash to the digest it is stored under. Nothing here trusts
    `docker image inspect` for anything but addressing."""
    handle = resolve_local_handle(reference)

    manifest = json.loads(_save_member(handle, "manifest.json").decode())
    if not isinstance(manifest, list) or not manifest:
        raise BuilderError(f"Unreadable save manifest for {reference}", "", "")
    config_path = manifest[0].get("Config", "")
    if not config_path.startswith("blobs/sha256/"):
        raise BuilderError(
            f"Unexpected config layout in the builder archive: {config_path!r}",
            "This gate reads an OCI layout, which names its config blob by digest.",
            "",
        )
    config_digest = "sha256:" + config_path.split("/")[-1]

    raw = _save_member(handle, config_path)
    # The whole point of content addressing: the blob must hash to its name.
    actual = "sha256:" + hashlib.sha256(raw).hexdigest()
    if actual != config_digest:
        raise BuilderError(
            "The builder image's config blob does not hash to its own digest",
            f"Stored as {config_digest} but the bytes hash to {actual}.",
            "The local Docker image store is corrupt or has been tampered with.",
        )

    config = json.loads(raw.decode())
    return handle, {
        "architecture": config.get("architecture"),
        "os": config.get("os"),
        "config_digest": config_digest,
        "diff_ids": list(config.get("rootfs", {}).get("diff_ids", [])),
    }


# ══ The pin ════════════════════════════════════════════════════

def load_pin(path: Path | None = None) -> dict:
    pin_path = path or Path(os.environ.get("NG_APPLIANCE_BUILDER_PIN") or PIN_DEFAULT)
    try:
        doc = json.loads(pin_path.read_text())
    except FileNotFoundError as exc:
        raise BuilderError(
            f"The Appliance builder pin is missing: {pin_path}", "", ""
        ) from exc
    except json.JSONDecodeError as exc:
        raise BuilderError(
            f"The Appliance builder pin is not valid JSON: {pin_path}", str(exc), ""
        ) from exc

    if doc.get("schema") != SCHEMA:
        raise BuilderError(
            f"Unknown builder pin schema: {doc.get('schema')!r}",
            f"This tool implements {SCHEMA}.",
            "",
        )
    identity = doc.get("identity")
    if not isinstance(identity, dict):
        raise BuilderError(f"The builder pin has no identity block: {pin_path}", "", "")
    for field in IDENTITY_FIELDS:
        if not identity.get(field):
            raise BuilderError(
                f"The builder pin is missing its {field}: {pin_path}",
                "A pin that does not fix every identity field is not a pin.",
                "",
            )
    if not isinstance(identity["diff_ids"], list):
        raise BuilderError("The builder pin's diff_ids is not a list", "", "")
    return doc


def _fmt(value) -> str:
    return "\n        ".join(value) if isinstance(value, list) else str(value)


def compare(pinned: dict, observed: dict) -> list[str]:
    """Every field that disagrees, reported together.

    All of them, not the first one: an operator debugging a drifted toolchain
    should not have to re-run the gate once per wrong field."""
    problems = []
    for field in IDENTITY_FIELDS:
        want, got = pinned.get(field), observed.get(field)
        if want != got:
            problems.append(
                f"{field}:\n"
                f"      expected {_fmt(want)}\n"
                f"      actual   {_fmt(got)}"
            )
    return problems


def verify(reference: str, pin_path: Path | None = None) -> tuple[str, dict]:
    """Verify a local candidate against the pin; return its runtime handle.

    The handle is an immutable image ID, and it is the handle the caller must
    then RUN. Re-resolving the tag after this point would reopen exactly the
    window this check closed: verify one object, execute a different one."""
    pin = load_pin(pin_path)
    handle, observed = observed_identity(reference)
    problems = compare(pin["identity"], observed)
    if problems:
        raise BuilderError(
            f"The local Appliance builder is not the pinned builder ({reference})",
            "This build consumes a frozen, already-qualified builder toolchain. "
            "The image under that name is a different one:\n\n    "
            + "\n\n    ".join(problems),
            "Restore the preserved builder:\n"
            "      ./scripts/appliance/acquire-appliance-builder.sh\n\n"
            "  The builder is NEVER rebuilt to resolve this. Rebuilding it would "
            "produce\n  a third toolchain and prove nothing about either.",
        )
    return handle, observed


# ══ Preservation and restore ═══════════════════════════════════

def _archive_member(archive: Path, member: str) -> bytes:
    """One member out of a preserved archive, read WITHOUT Docker.

    A tar on disk is random-access, so this costs nothing — and, more to the
    point, it means a preserved object can be checked on a machine whose
    Docker is broken, empty, or not yet installed."""
    try:
        with tarfile.open(archive, "r:") as tar:
            handle = tar.extractfile(member)
            if handle is None:
                raise KeyError(member)
            return handle.read()
    except (KeyError, tarfile.TarError) as exc:
        raise BuilderError(
            f"The preserved builder archive is unreadable: {archive}",
            f"Could not read '{member}' from it ({exc}).",
            "The archive is truncated or is not a docker-save archive.",
        ) from exc


def identity_from_archive(archive: Path) -> dict:
    """Measure a preserved archive's identity from its own bytes.

    Same rule as the live path: the config blob is hashed and must equal the
    digest it is stored under, and every field is then read out of those
    verified bytes."""
    if not archive.is_file():
        raise BuilderError(
            f"No preserved builder archive at {archive}",
            "The builder is a frozen input. It is restored from a preserved "
            "object, never rebuilt.",
            "",
        )
    manifest = json.loads(_archive_member(archive, "manifest.json").decode())
    if not isinstance(manifest, list) or not manifest:
        raise BuilderError(f"Unreadable save manifest in {archive}", "", "")
    config_path = manifest[0].get("Config", "")
    if not config_path.startswith("blobs/sha256/"):
        raise BuilderError(
            f"Unexpected config layout in {archive}: {config_path!r}", "", ""
        )
    config_digest = "sha256:" + config_path.split("/")[-1]

    raw = _archive_member(archive, config_path)
    actual = "sha256:" + hashlib.sha256(raw).hexdigest()
    if actual != config_digest:
        raise BuilderError(
            f"The preserved archive's config blob does not hash to its own digest ({archive})",
            f"Stored as {config_digest} but the bytes hash to {actual}.",
            "The archive is corrupt. Do not load it.",
        )
    config = json.loads(raw.decode())
    return {
        "architecture": config.get("architecture"),
        "os": config.get("os"),
        "config_digest": config_digest,
        "diff_ids": list(config.get("rootfs", {}).get("diff_ids", [])),
    }


def verify_archive(archive: Path, pin_path: Path | None = None) -> dict:
    """A preserved archive is the pinned builder. Docker is not consulted."""
    pin = load_pin(pin_path)
    observed = identity_from_archive(archive)
    problems = compare(pin["identity"], observed)
    if problems:
        raise BuilderError(
            f"The preserved archive is not the pinned builder: {archive}",
            "It was not refused because it is damaged — it is a coherent image, "
            "but a different one:\n\n    " + "\n\n    ".join(problems),
            "This archive is not the qualified toolchain. It must not be loaded.",
        )
    return observed


def archive_sha256(archive: Path) -> str:
    digest = hashlib.sha256()
    with archive.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def export(reference: str, archive: Path, pin_path: Path | None = None) -> dict:
    """Write the exact verified builder to an archive, outside Docker's store.

    Verified twice, and the second time is the one that counts. The live
    image is checked first so that a wrong builder is never exported at all;
    then the archive that actually landed on disk is re-measured from its own
    bytes. Between those two checks sits a `docker save` against a mutable
    reference, and re-measuring is what makes it impossible for that window
    to preserve something other than what was approved.

    The reference — not the handle — is saved, because a save by image ID
    carries no RepoTags, and an archive that restores to a nameless dangling
    image is a poor thing to hand an operator a year from now."""
    verify(reference, pin_path)
    archive.parent.mkdir(parents=True, exist_ok=True)
    proc = _run(["save", "-o", str(archive), reference], capture_stdout=False)
    if proc.returncode != 0:
        raise BuilderError(
            f"Could not export the builder image to {archive}",
            proc.stderr.decode(errors="replace").strip(),
            "",
        )
    observed = verify_archive(archive, pin_path)
    return {
        "archive": str(archive),
        "archive_bytes": archive.stat().st_size,
        # Storage/transport evidence. NOT the builder's identity — see the
        # module docstring. A later re-export may differ here and still be
        # the same builder.
        "archive_sha256": archive_sha256(archive),
        **observed,
    }


def load(archive: Path, pin_path: Path | None = None) -> tuple[str, dict]:
    """Materialize a preserved archive into Docker, then verify what landed.

    The archive is verified BEFORE it is loaded, so a wrong object never
    enters the local image store at all — refusing after the import would
    already have polluted the thing being protected. It is verified again
    afterwards because `docker load` is trusted to move bytes, not to have
    moved the right ones."""
    verify_archive(archive, pin_path)
    proc = _run(["load", "-i", str(archive)], capture_stdout=False)
    if proc.returncode != 0:
        raise BuilderError(
            f"Could not load the preserved builder archive {archive}",
            proc.stderr.decode(errors="replace").strip(),
            "",
        )
    reference = os.environ.get("NG_APPLIANCE_BUILDER_IMAGE") or DEFAULT_IMAGE
    return verify(reference, pin_path)


def store_dir() -> Path:
    """Where preserved toolchain objects live. Outside Git, always."""
    override = os.environ.get("NG_APPLIANCE_TOOLCHAIN_DIR")
    if override:
        return Path(override)
    return Path.home() / ".cache" / "nodegarden" / "toolchain"


def store_archive(pin_path: Path | None = None) -> Path:
    """The preserved archive's path for a given pin.

    Addressed by the builder's own config digest, so two different pinned
    builders cannot collide, and re-preserving the same one cannot land on
    top of an unrelated object."""
    identity = load_pin(pin_path)["identity"]
    slug = identity["config_digest"].replace(":", "-")
    return store_dir() / "appliance-builder" / slug / "builder.oci.tar"


# ══ CLI ════════════════════════════════════════════════════════

def _image(args) -> str:
    return args.image or os.environ.get("NG_APPLIANCE_BUILDER_IMAGE") or DEFAULT_IMAGE


def _pin(args) -> Path | None:
    return Path(args.pin) if getattr(args, "pin", None) else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="builder.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("identity", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--image")
        p.add_argument("--pin")
        p.add_argument("--quiet", action="store_true")
        # D3.6.2D: write what THIS verification measured, so the build's own
        # evidence can name the object it ran rather than the object its pin
        # asked for. Same invocation, same measurement — verifying twice to
        # produce a record would be a second answer waiting to disagree with
        # the one the build actually used.
        p.add_argument("--record", help="write the verified identity here")

    sub.add_parser("pin").add_argument("--pin")

    p = sub.add_parser("store-path")
    p.add_argument("--pin")

    p = sub.add_parser("export")
    p.add_argument("archive")
    p.add_argument("--image")
    p.add_argument("--pin")

    p = sub.add_parser("verify-archive")
    p.add_argument("archive")
    p.add_argument("--pin")

    p = sub.add_parser("load")
    p.add_argument("archive")
    p.add_argument("--pin")

    args = parser.parse_args(argv)

    try:
        if args.command == "pin":
            print(json.dumps(load_pin(_pin(args))["identity"], indent=2))
        elif args.command == "identity":
            _, observed = observed_identity(_image(args))
            print(json.dumps(observed, indent=2))
        elif args.command == "verify":
            handle, observed = verify(_image(args), _pin(args))
            if args.record:
                import evidence  # noqa: PLC0415  same directory, evidence only
                evidence.write_record(
                    args.record,
                    evidence.builder_record(
                        handle, observed,
                        _pin(args) or Path(
                            os.environ.get("NG_APPLIANCE_BUILDER_PIN") or PIN_DEFAULT)))
            # stdout is the runtime handle and NOTHING else: callers capture
            # it in a command substitution.
            print(handle)
            if not args.quiet:
                print(
                    f"builder verified: {observed['config_digest']} "
                    f"({observed['architecture']}/{observed['os']})",
                    file=sys.stderr,
                )
        elif args.command == "store-path":
            print(store_archive(_pin(args)))
        elif args.command == "verify-archive":
            observed = verify_archive(Path(args.archive), _pin(args))
            print(json.dumps(observed, indent=2))
        elif args.command == "export":
            print(json.dumps(export(_image(args), Path(args.archive), _pin(args)), indent=2))
        elif args.command == "load":
            handle, observed = load(Path(args.archive), _pin(args))
            print(handle)
            print(
                f"builder restored and re-verified: {observed['config_digest']}",
                file=sys.stderr,
            )
    except BuilderError as err:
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
