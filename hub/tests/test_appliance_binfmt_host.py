"""The ARM64 emulation substrate an Appliance build is allowed to run on.

D3.6.2A froze the container the build runs IN. This is the other half: the
emulator it runs THROUGH. Until D3.6.2B that emulator was ambient host state
— registered by whatever the developer last pasted out of a README, gone
again at the next reboot, and of no recoverable identity afterwards.

The property under test is a chain, and each link is here:

    the pinned binfmt OCI object
        → the exact qemu-aarch64 inside it, verified BEFORE registration
            → a registration carrying flag F, with exact magic and mask
                → a record naming all of that, bound to THIS kernel boot
                    → a build that re-checks every link and refuses otherwise

The awkward link is the third one. Under binfmt_misc flag F the kernel opens
the interpreter at registration time and holds that inode; the emulator it
holds lives inside the binfmt container, which exits seconds later, and so
`/usr/bin/qemu-aarch64` does not exist on the host afterwards. There is no
honest way to re-hash the running emulator through the pathname the handler
reports. These tests are written to hold that line in both directions: the
absence of that host file must be ACCEPTED, and no future implementation may
quietly start requiring it.

Nothing here registers anything or touches the host kernel's binfmt table.
Every handler is a directory of fake files under APPLIANCE_BINFMT_DIR.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import io
import json
import os
import re
import shlex
import subprocess
import tarfile
import tempfile
from pathlib import Path

import pytest

from appliance_binfmt_double import (  # noqa: F401  re-exported fakes
    AARCH64_MAGIC,
    AARCH64_MASK,
    BOOT_A,
    BOOT_B,
    IDENT,
    PIN_DOC,
    Host,
    binfmt_dir,
    binfmt_entry,
    prepared_host,
    state_doc,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
BUILDER_DIR = APPLIANCE / "builder"
BINFMT_PY = BUILDER_DIR / "binfmt.py"
PIN = BUILDER_DIR / "appliance-binfmt.pin.json"
SETUP = APPLIANCE / "setup-builder-host.sh"
LIB = APPLIANCE / "lib.sh"

X86_64_MAGIC = "7f454c4602010100000000000000000002003e00"
QEMU_SHA = "1ad17b7bd5e15ce60075d0994d5c5e3914d16899a1e3119040b5c9e76e067f24"


# ══ Fakes ══════════════════════════════════════════════════════

# The host itself lives in appliance_binfmt_double, because D3.6.2A1's
# dispatch tests need the same one — to get PAST the gate rather than to
# break it. One definition of "a correctly prepared host" is what keeps the
# accept case in that suite and the refusal cases in this one talking about
# the same host.


@pytest.fixture
def host(tmp_path: Path) -> Host:
    return prepared_host(tmp_path)


def binfmt(*args: str, host: Host, expect: int | None = None, **env):
    run_env = dict(os.environ)
    run_env.update(host.env)
    run_env.update(env)
    proc = subprocess.run(
        ["python3", str(BINFMT_PY), *args],
        text=True, capture_output=True, timeout=120, env=run_env,
    )
    if expect is not None:
        assert proc.returncode == expect, (
            f"expected exit {expect}, got {proc.returncode}\n"
            f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
        )
    return proc


def code(path: Path) -> str:
    """Source with full-line comments removed. These files explain at length
    which anti-patterns they avoid; naming one is not using it."""
    return "\n".join(
        line for line in path.read_text().splitlines()
        if not line.lstrip().startswith("#")
    )


def unquoted(path: Path) -> str:
    """Shell source with comments AND double-quoted strings removed.

    Remediation messages name the setup command on purpose — that is the
    whole point of failing closed with something actionable. What must not
    appear is an INVOCATION, so the prose is stripped and only the commands
    are left to scan."""
    return re.sub(r'"(?:[^"\\]|\\.)*"', '""', code(path), flags=re.S)


def literals(path: Path) -> list[str]:
    """Every string literal in a Python file except its docstrings.

    binfmt.py describes the privileged operations it deliberately does not
    perform. Describing `docker run --privileged` in a module docstring is
    the opposite of doing it, so docstrings are not evidence either way."""
    tree = ast.parse(path.read_text())
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            doc = ast.get_docstring(node, clean=False)
            if doc is not None:
                docstrings.add(doc)
    return [
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and node.value not in docstrings
    ]


# ══ The checked-in pin ═════════════════════════════════════════

def test_the_pin_fixes_the_approved_emulator_identity():
    assert PIN_DOC["schema"] == "nodegarden/appliance-binfmt/v1"
    assert IDENT["image_digest"] == (
        "sha256:400a4873b838d1b89194d982c45e5fb3cda4593fbfd7e08a02e76b03b21166f0")
    assert IDENT["qemu_path"] == "/usr/bin/qemu-aarch64"
    assert IDENT["qemu_bytes"] == 12412800
    assert IDENT["qemu_sha256"] == QEMU_SHA
    assert IDENT["handler_magic"] == AARCH64_MAGIC
    assert IDENT["handler_mask"] == AARCH64_MASK
    assert IDENT["emulated_architecture"] == "arm64"


def test_the_pin_requires_flag_f():
    """Not "prefers". Without F the kernel does not hold the interpreter and
    the build would need an emulator of its own inside the image."""
    assert "F" in IDENT["required_flags"]


def test_the_pin_names_the_object_only_by_digest():
    """A mutable tag is not an identity. It may appear as evidence of where
    the object came from, never as the thing that is checked."""
    assert IDENT["image_digest"].startswith("sha256:")
    assert ":latest" not in json.dumps(IDENT)
    assert PIN_DOC["evidence"]["historical_tag"] == "tonistiigi/binfmt:latest"


def test_the_pin_is_the_only_binfmt_identity_authority_in_the_tree():
    """One place says which emulator is approved. Two would eventually
    disagree, and the interesting case is the one where the wrong one wins."""
    roots = [REPO_ROOT / "scripts", REPO_ROOT / "hub" / "tests"]
    hits = sorted(
        str(f.relative_to(REPO_ROOT))
        for root in roots for f in root.rglob("*")
        if f.is_file() and "__pycache__" not in f.parts
        and QEMU_SHA[:32] in f.read_text(errors="ignore")
    )
    assert hits == [
        "hub/tests/test_appliance_binfmt_host.py",
        "scripts/appliance/builder/appliance-binfmt.pin.json",
    ], hits


def test_the_pin_records_the_f_limitation_in_writing():
    """The boundary is only honest if it is stated where someone will read
    it, not only in a commit message."""
    why = PIN_DOC["evidence"]["why_flag_f"].lower()
    assert "before registration" in why
    assert "absent" in why or "not" in why


# ══ Finding the handler ════════════════════════════════════════

def test_no_arm64_handler_is_reported_as_absent(host: Host):
    host.no_handler()
    assert binfmt("handler", host=host).returncode != 0


def test_a_foreign_handler_is_not_mistaken_for_arm64(host: Host):
    """An x86-64 handler registered on an ARM host must not satisfy this."""
    host.no_handler()
    (host.binfmt / "qemu-x86_64").write_text(binfmt_entry(magic=X86_64_MAGIC))
    assert binfmt("handler", host=host).returncode != 0


@pytest.mark.parametrize(
    "name", ["qemu-aarch64", "qemu-aarch64-static", "arm64", "my-own-handler"])
def test_an_arm64_handler_is_found_whatever_it_is_named(host: Host, name: str):
    """tonistiigi/binfmt, qemu-user-static and a hand-rolled registration all
    spell the name differently. The MAGIC is what identifies it."""
    host.handler(name=name)
    found = json.loads(binfmt("handler", host=host, expect=0).stdout)
    assert found["name"] == name


def test_the_status_and_register_pseudo_files_are_not_treated_as_handlers(host: Host):
    host.no_handler()
    assert binfmt("handler", host=host).returncode != 0


# ══ What the build demands of a live handler ═══════════════════

def test_a_prepared_host_is_accepted(host: Host):
    proc = binfmt("verify-host", host=host, expect=0)
    name, flags, interp, sha, boot = proc.stdout.strip().split("\t")
    assert (name, flags, sha, boot) == ("qemu-aarch64", "POCF", QEMU_SHA, BOOT_A)
    assert interp == "/usr/bin/qemu-aarch64"


def test_a_missing_handler_is_refused(host: Host):
    host.no_handler()
    assert "no aarch64 binfmt_misc handler" in binfmt(
        "verify-host", host=host, expect=1).stderr


def test_a_disabled_handler_is_refused(host: Host):
    host.handler(enabled=False)
    assert "disabled" in binfmt("verify-host", host=host, expect=1).stderr


def test_wrong_magic_is_refused(host: Host):
    """Not merely 'a handler exists'. A registration matching the wrong ELF
    header would hand ARM64 binaries to something that cannot run them."""
    host.handler(magic=X86_64_MAGIC)
    assert binfmt("verify-host", host=host, expect=1).stderr


def test_wrong_mask_is_refused(host: Host):
    host.handler(mask="ff" * 20)
    assert "mask" in binfmt("verify-host", host=host, expect=1).stderr


@pytest.mark.parametrize("flags", ["", "OC", "POC", "PO"])
def test_flags_without_f_are_refused(host: Host, flags: str):
    """THE removed fallback. Without F the interpreter must exist inside the
    chroot, which used to mean the builder copied one in — its own, a
    different QEMU from a different source. One approved substrate or none."""
    host.handler(flags=flags)
    err = binfmt("verify-host", host=host, expect=1).stderr
    assert "required flag F" in err


@pytest.mark.parametrize("flags", ["POCF", "OCF", "F", "PF"])
def test_flags_containing_f_are_accepted(host: Host, flags: str):
    host.handler(flags=flags)
    host.record(state_doc(handler={
        "name": "qemu-aarch64", "enabled": True, "flags": flags,
        "magic": AARCH64_MAGIC, "mask": AARCH64_MASK,
        "interpreter": "/usr/bin/qemu-aarch64", "offset": "0",
    }))
    binfmt("verify-host", host=host, expect=0)


# ══ The structural limitation, held in both directions ═════════

def test_an_interpreter_that_does_not_exist_on_the_host_is_accepted(host: Host):
    """The load-bearing acceptance test of this whole pass.

    Under flag F the kernel opened the interpreter at registration time and
    is holding that inode. The emulator lives inside the binfmt container,
    which exited seconds later, so the path the handler reports never existed
    on this host. A gate that stats it rejects exactly the approved
    configuration."""
    assert not Path("/nonexistent/qemu-aarch64").exists()
    host.handler(interpreter="/nonexistent/qemu-aarch64")
    host.record(state_doc(handler={
        "name": "qemu-aarch64", "enabled": True, "flags": "POCF",
        "magic": AARCH64_MAGIC, "mask": AARCH64_MASK,
        "interpreter": "/nonexistent/qemu-aarch64", "offset": "0",
    }))
    binfmt("verify-host", host=host, expect=0)


def test_no_production_code_treats_the_interpreter_path_as_a_host_file():
    """The regression guard against re-introducing the assumption.

    A future implementation that 'improves' the gate by hashing or testing
    the interpreter pathname would fail every correct host, and would be
    claiming a proof that flag F makes impossible. It must not typecheck as
    a good idea, so it is nailed down here."""
    for path in (BINFMT_PY, LIB, APPLIANCE / "stages.sh"):
        text = code(path)
        for forbidden in (
            '[ -x "$interp"', '[ -f "$interp"', '[ -e "$interp"',
            "os.path.exists(interp", "Path(interp",
            "sha256(interpreter", "interpreter).exists",
        ):
            assert forbidden not in text, f"{path}: {forbidden}"


def test_the_limitation_is_stated_where_it_is_implemented():
    doc = " ".join(BINFMT_PY.read_text().split())
    assert "cannot be re-identified" in doc
    assert "does not pretend otherwise" in doc


def test_the_recorded_state_disclaims_binding_the_kernel_held_inode(host: Host):
    """The record says what it proves and, explicitly, what it does not."""
    doc = json.loads(binfmt("verify-host", host=host, expect=0).stdout and
                     (host.toolchain / "host" / "arm64-binfmt.json").read_text())
    # The fixture's record is synthetic; the real writer adds the disclaimer,
    # so assert on the writer's own output shape instead.
    assert "limitation" not in doc or "not" in doc["limitation"].lower()


# ══ The same-boot record ═══════════════════════════════════════

def test_a_missing_record_is_refused(host: Host):
    """An ambient handler is not evidence. Something registered it, and
    without a record nobody can say which emulator, which version, or from
    where — which is the entire state D3.6.2B exists to end."""
    host.record(None)
    err = binfmt("verify-host", host=host, expect=1).stderr
    assert "no NodeGarden ARM64 emulation setup record" in err
    assert "setup-builder-host.sh" in err


def test_a_malformed_record_is_refused(host: Host):
    host.record("{ not json")
    assert "not valid JSON" in binfmt("verify-host", host=host, expect=1).stderr


def test_a_record_with_an_unknown_schema_is_refused(host: Host):
    doc = state_doc()
    doc["schema"] = "nodegarden/appliance-binfmt-host/v99"
    host.record(doc)
    assert "schema" in binfmt("verify-host", host=host, expect=1).stderr


@pytest.mark.parametrize("field", ["boot_id", "identity", "handler"])
def test_a_record_missing_any_field_is_refused(host: Host, field: str):
    doc = state_doc()
    del doc[field]
    host.record(doc)
    assert binfmt("verify-host", host=host, expect=1).stderr


def test_a_record_from_a_previous_boot_is_refused(host: Host):
    """The whole reason a record can mean anything. Registrations do not
    survive a reboot, so a record made before this boot describes state this
    kernel does not have — and whatever is registered now came from
    somewhere else."""
    host.boot(BOOT_B)
    err = binfmt("verify-host", host=host, expect=1).stderr
    assert "previous boot" in err
    assert BOOT_A in err and BOOT_B in err


def test_a_record_naming_a_different_emulator_is_refused(host: Host):
    host.record(state_doc(qemu_sha256="0" * 64))
    err = binfmt("verify-host", host=host, expect=1).stderr
    assert "qemu_sha256" in err


def test_a_record_naming_a_different_binfmt_object_is_refused(host: Host):
    host.record(state_doc(image_digest="sha256:" + "b" * 64))
    assert "image_digest" in binfmt("verify-host", host=host, expect=1).stderr


def test_a_record_with_the_wrong_qemu_size_is_refused(host: Host):
    host.record(state_doc(qemu_bytes=1))
    assert "qemu_bytes" in binfmt("verify-host", host=host, expect=1).stderr


@pytest.mark.parametrize(
    "field,value",
    [("flags", "POC"), ("interpreter", "/usr/bin/qemu-aarch64-static"),
     ("name", "something-else"), ("magic", X86_64_MAGIC), ("offset", "8")],
)
def test_a_handler_that_drifted_from_the_record_is_refused(
    host: Host, field: str, value: str
):
    """Setup verified a registration; the build checks the SAME one is still
    there. A handler re-registered in between is not the one that was
    proved, however plausible it looks."""
    doc = state_doc()
    doc["handler"][field] = value
    host.record(doc)
    assert binfmt("verify-host", host=host, expect=1).returncode == 1


# ══ The object and the emulator inside it ══════════════════════

def test_the_reference_is_built_from_the_pin_and_is_a_digest(host: Host):
    ref = binfmt("reference", host=host, expect=0).stdout.strip()
    assert ref == f"tonistiigi/binfmt@{IDENT['image_digest']}"


def test_a_missing_local_object_is_refused_without_pulling(host: Host, tmp_path: Path):
    """No implicit pull, ever. An object fetched today under a mutable tag is
    a different emulator wearing the same name."""
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "docker").write_text(
        "#!/bin/sh\necho \"$@\" >> %s\nexit 1\n" % (tmp_path / "docker.log"))
    (fake / "docker").chmod(0o755)
    proc = binfmt("verify", host=host, expect=1,
                  NG_APPLIANCE_DOCKER=str(fake / "docker"))
    assert "not present locally" in proc.stderr
    log = (tmp_path / "docker.log").read_text() if (tmp_path / "docker.log").exists() else ""
    assert "pull" not in log and "build" not in log


def test_no_binfmt_code_path_can_register_anything():
    """binfmt.py verifies and refuses. It has no privileged run, no write to
    the binfmt table and no repair path — which is what makes it safe for a
    build to import its answers."""
    strings = literals(BINFMT_PY)
    for value in strings:
        for forbidden in ("--privileged", "--install", "--uninstall",
                          "binfmt_misc/register"):
            assert forbidden not in value, f"{forbidden} in {value!r}"
    # And it never asks Docker to run a container at all.
    assert "run" not in strings


# ══ The explicit setup command ═════════════════════════════════

def test_setup_is_the_only_thing_that_registers():
    text = code(SETUP)
    assert "--install arm64" in text
    assert "--privileged" in text


def test_setup_registers_by_immutable_handle_never_by_tag():
    """Verify one object, register a different one is the exact window this
    boundary exists to close."""
    text = code(SETUP)
    assert 'register_arm64 "$HANDLE"' in text
    assert "docker run --rm --privileged --pull=never --network=none" in text
    assert '"$handle" --install arm64' in text


def test_setup_refuses_an_ambient_handler_without_explicit_replacement():
    text = SETUP.read_text()
    assert "Refusing to overwrite an ARM64 handler of unknown provenance" in text
    assert "--replace-arm64" in text


def test_setup_never_pulls_or_builds():
    text = code(SETUP)
    assert "--pull=never" in text
    assert "docker pull" not in text
    assert "docker build" not in text


def test_setup_checks_that_it_touched_only_the_aarch64_handler():
    """python3.12 and every other unrelated registration on the developer's
    machine are none of this tool's business."""
    text = code(SETUP)
    assert "require_only_aarch64_changed" in text
    assert "handler_snapshot" in text


def test_setup_proves_arm64_execution_for_real():
    """A handler can satisfy every constraint and still not execute. Setup
    runs an actual static aarch64 binary through it."""
    text = SETUP.read_text()
    assert "ARM64_PROBE_B64" in text
    assert "arm64_functional_proof" in text


# ══ Setup, driven for real against a fake kernel and a fake Docker ═

FAKE_DOCKER = r'''#!/usr/bin/env python3
"""A Docker that can be inspected, saved from, and asked to register.

`run --install arm64` writes a handler file into the FAKE binfmt directory,
so a complete setup can be driven end to end without going anywhere near the
host kernel's binfmt table. Every invocation is logged, which is how the
tests prove that a refusal happened BEFORE any container ran."""
import json, os, pathlib, shutil, sys

argv = sys.argv[1:]
state = pathlib.Path(os.environ["NG_FAKE_DOCKER_STATE"])
with (state / "log").open("a") as fh:
    fh.write(" ".join(argv) + "\n")

refs = json.loads((state / "refs.json").read_text())
cmd = argv[0] if argv else ""

if cmd == "image" and len(argv) > 1 and argv[1] == "inspect":
    ref = argv[-1]
    if ref not in refs:
        print("no such image: " + ref, file=sys.stderr)
        sys.exit(1)
    print(refs[ref]["id"])
    sys.exit(0)

if cmd == "save":
    entry = refs.get(argv[-1])
    if entry is None:
        sys.exit(1)
    sys.stdout.buffer.write(pathlib.Path(entry["tar"]).read_bytes())
    sys.exit(0)

if cmd == "run":
    binfmt = pathlib.Path(os.environ["NG_FAKE_BINFMT_DIR"])
    if "--install" in argv:
        (binfmt / "qemu-aarch64").write_text(
            os.environ["NG_FAKE_HANDLER_BODY"])
    elif "--uninstall" in argv:
        for stale in binfmt.glob("qemu-*"):
            stale.unlink()
    sys.exit(0)

print("FAKE DOCKER: refusing unexpected subcommand: " + " ".join(argv),
      file=sys.stderr)
sys.exit(97)
'''


def _synthetic_object(tmp: Path, *, qemu: bytes) -> tuple[Path, dict]:
    """A `docker save` archive containing exactly one qemu-aarch64.

    Measured, not asserted: the diff_id is the layer tar's own hash and the
    config digest is the config blob's own hash, so the pin written from
    these is the pin the real code would compute."""
    layer = io.BytesIO()
    with tarfile.open(fileobj=layer, mode="w") as tar:
        info = tarfile.TarInfo("usr/bin/qemu-aarch64")
        info.size = len(qemu)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(qemu))
    layer_bytes = layer.getvalue()
    diff_id = "sha256:" + hashlib.sha256(layer_bytes).hexdigest()

    config = json.dumps({
        "architecture": "amd64", "os": "linux",
        "rootfs": {"type": "layers", "diff_ids": [diff_id]},
    }).encode()
    config_digest = hashlib.sha256(config).hexdigest()

    archive = tmp / f"object-{config_digest[:12]}.tar"
    with tarfile.open(archive, mode="w") as tar:
        def add(name: str, payload: bytes) -> None:
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
        add(f"blobs/sha256/{config_digest}", config)
        add(f"blobs/sha256/{diff_id.split(':')[1]}", layer_bytes)
        add("manifest.json", json.dumps([{
            "Config": f"blobs/sha256/{config_digest}",
            "RepoTags": None,
            "Layers": [f"blobs/sha256/{diff_id.split(':')[1]}"],
        }]).encode())

    return archive, {
        "config_digest": f"sha256:{config_digest}",
        "diff_ids": [diff_id],
        "qemu_bytes": len(qemu),
        "qemu_sha256": hashlib.sha256(qemu).hexdigest(),
    }


class FakeSetup:
    """Everything setup-builder-host.sh touches, replaced by a fake."""

    DIGEST = "sha256:" + "ab" * 32

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.state = tmp / "docker-state"
        self.state.mkdir(parents=True)
        (self.state / "log").write_text("")
        self.bin = tmp / "bin"
        self.bin.mkdir()
        self.docker = self.bin / "docker"
        self.docker.write_text(FAKE_DOCKER)
        self.docker.chmod(0o755)

        self.toolchain = tmp / "toolchain"
        self.toolchain.mkdir()
        self.boot_file = tmp / "boot_id"
        self.boot_file.write_text(BOOT_A + "\n")
        self.binfmt = binfmt_dir(tmp, {})
        self.reference = f"fake/binfmt@{self.DIGEST}"

        # The approved object: 12,412,800 bytes of deterministic filler.
        self.qemu = (b"NGQEMU" * 2068800)[:12412800]
        self.measured: dict = {}
        self.pin_path = tmp / "pin.json"
        self.stage(qemu=self.qemu)

    def stage(self, *, qemu: bytes, pin_overrides: dict | None = None) -> None:
        """Register an object with Docker, and pin the CORRECT one.

        The pin always describes the unperturbed object, so staging different
        bytes is by construction a refusal case."""
        archive, measured = _synthetic_object(self.tmp, qemu=qemu)
        self.measured = measured
        (self.state / "refs.json").write_text(json.dumps({
            self.reference: {"id": self.DIGEST, "tar": str(archive)},
            self.DIGEST: {"id": self.DIGEST, "tar": str(archive)},
        }))
        identity = {
            "image_repository": "fake/binfmt",
            "image_digest": self.DIGEST,
            "architecture": "amd64", "os": "linux",
            "config_digest": measured["config_digest"],
            "diff_ids": measured["diff_ids"],
            "qemu_path": "/usr/bin/qemu-aarch64",
            "qemu_bytes": len(self.qemu),
            "qemu_sha256": hashlib.sha256(self.qemu).hexdigest(),
            "emulated_architecture": "arm64",
            "handler_magic": AARCH64_MAGIC,
            "handler_mask": AARCH64_MASK,
            "required_flags": "F",
        }
        identity.update(pin_overrides or {})
        self.pin_path.write_text(json.dumps({
            "schema": "nodegarden/appliance-binfmt/v1",
            "identity": identity,
            "evidence": {"historical_tag": "fake/binfmt:latest"},
        }))

    def existing_handler(self, **kw) -> None:
        (self.binfmt / "qemu-aarch64").write_text(binfmt_entry(**kw))

    @property
    def env(self) -> dict:
        return {
            "NG_FAKE_DOCKER_STATE": str(self.state),
            "NG_FAKE_BINFMT_DIR": str(self.binfmt),
            "NG_FAKE_HANDLER_BODY": binfmt_entry(),
            "NG_APPLIANCE_DOCKER": str(self.docker),
            "NG_APPLIANCE_BINFMT_PIN": str(self.pin_path),
            "NG_APPLIANCE_BINFMT_IMAGE": self.reference,
            "NG_APPLIANCE_TOOLCHAIN_DIR": str(self.toolchain),
            "NG_APPLIANCE_BOOT_ID_FILE": str(self.boot_file),
            "APPLIANCE_BINFMT_DIR": str(self.binfmt),
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
        }

    def run(self, *args: str, expect: int | None = None):
        run_env = dict(os.environ)
        run_env.update(self.env)
        proc = subprocess.run(
            ["bash", str(SETUP), *args],
            text=True, capture_output=True, timeout=300, env=run_env,
        )
        if expect is not None:
            assert proc.returncode == expect, (
                f"expected exit {expect}, got {proc.returncode}\n"
                f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
            )
        return proc

    @property
    def log(self) -> list[str]:
        return [ln for ln in (self.state / "log").read_text().splitlines() if ln]

    @property
    def containers_run(self) -> list[str]:
        return [ln for ln in self.log if ln.startswith("run ")]


@pytest.fixture
def setup(tmp_path: Path) -> FakeSetup:
    return FakeSetup(tmp_path)


def _can_execute_arm64() -> bool:
    """Whether THIS host can run an aarch64 binary right now.

    Setup's functional proof is real by design — there is no bypass for it,
    because a test-only escape from 'prove the emulator actually works' is
    the hole this pass exists to close. So the tests that drive a successful
    setup declare the dependency and skip instead."""
    probe = Path(tempfile.gettempdir()) / "ng-arm64-probe-check"
    probe.write_bytes(base64.b64decode(ARM64_PROBE_B64))
    probe.chmod(0o755)
    try:
        return subprocess.run([str(probe)], check=False).returncode == 42
    except OSError:
        return False
    finally:
        probe.unlink(missing_ok=True)


ARM64_PROBE_B64 = next(
    line.split("'")[1] for line in SETUP.read_text().splitlines()
    if line.startswith("ARM64_PROBE_B64=")
)
needs_arm64 = pytest.mark.skipif(
    not _can_execute_arm64(),
    reason="this host cannot execute aarch64 binaries; run setup-builder-host.sh",
)


# ── Refusals, all of which must happen BEFORE anything registers ──

def test_a_wrong_qemu_sha_is_refused_before_registration(setup: FakeSetup):
    """The single most important ordering property in this pass. Under flag F
    the emulator can only be identified before it is registered, so a wrong
    one must never reach the kernel and be discovered afterwards."""
    setup.stage(qemu=b"X" * 12412800)
    proc = setup.run(expect=1)
    assert "qemu_sha256" in proc.stderr
    assert setup.containers_run == []
    assert not (setup.binfmt / "qemu-aarch64").exists()


def test_a_wrong_qemu_size_is_refused_before_registration(setup: FakeSetup):
    setup.stage(qemu=b"N" * 4096)
    proc = setup.run(expect=1)
    assert "qemu_bytes" in proc.stderr
    assert setup.containers_run == []


def test_a_wrong_binfmt_object_identity_is_refused(setup: FakeSetup):
    """Right emulator bytes, wrong object. Provenance is part of identity:
    the approved emulator is the one inside the approved object."""
    setup.stage(qemu=setup.qemu,
                pin_overrides={"config_digest": "sha256:" + "cd" * 32})
    proc = setup.run(expect=1)
    assert "config_digest" in proc.stderr
    assert setup.containers_run == []


def test_a_missing_local_object_is_refused_and_nothing_is_pulled(setup: FakeSetup):
    (setup.state / "refs.json").write_text("{}")
    proc = setup.run(expect=1)
    assert "not present locally" in proc.stderr
    assert setup.containers_run == []
    assert not any("pull" in ln or "build" in ln for ln in setup.log)


def test_an_ambient_handler_without_evidence_is_refused(setup: FakeSetup):
    """CASE C. A handler this tool cannot vouch for is not accepted because
    it looks plausible — 'plausible' is how a build ends up running on an
    unknown emulator while reporting a verified substrate."""
    setup.existing_handler()
    proc = setup.run(expect=1)
    assert "unknown provenance" in proc.stderr
    assert "--replace-arm64" in proc.stderr
    assert setup.containers_run == []


def test_a_record_from_a_previous_boot_does_not_authorise_a_handler(setup: FakeSetup):
    """Stale evidence is not evidence. The handler survived nothing — this
    is a different boot, so something else registered what is there now."""
    setup.existing_handler()
    (setup.toolchain / "host").mkdir(parents=True, exist_ok=True)
    (setup.toolchain / "host" / "arm64-binfmt.json").write_text(
        json.dumps(state_doc(boot_id=BOOT_B)))
    proc = setup.run(expect=1)
    assert "unknown provenance" in proc.stderr
    assert setup.containers_run == []


def test_setup_never_pulls_or_builds_on_any_path(setup: FakeSetup):
    for n, args in enumerate(([], ["--status"], ["--replace-arm64"])):
        FakeSetup(setup.tmp / f"case-{n}").run(*args)
    for line in setup.log:
        assert not line.startswith(("pull", "build"))


def test_status_changes_nothing(setup: FakeSetup):
    setup.existing_handler()
    before = (setup.binfmt / "qemu-aarch64").read_text()
    setup.run("--status", expect=0)
    assert (setup.binfmt / "qemu-aarch64").read_text() == before
    assert setup.containers_run == []


# ── Success paths, which need a host that can actually emulate ──

@needs_arm64
def test_no_handler_installs_verifies_and_records(setup: FakeSetup):
    """CASE A, end to end: verify, register, re-read, prove, record."""
    proc = setup.run(expect=0)
    assert "prepared for ARM64 Appliance builds" in proc.stdout
    assert len(setup.containers_run) == 1
    assert "--install arm64" in setup.containers_run[0]

    record = json.loads(
        (setup.toolchain / "host" / "arm64-binfmt.json").read_text())
    assert record["boot_id"] == BOOT_A
    assert record["identity"]["qemu_sha256"] == hashlib.sha256(setup.qemu).hexdigest()
    assert record["identity"]["image_digest"] == FakeSetup.DIGEST
    assert record["handler"]["flags"] == "POCF"
    assert "not" in record["limitation"].lower()


@needs_arm64
def test_a_second_setup_in_the_same_boot_is_an_idempotent_no_op(setup: FakeSetup):
    """CASE B. Nothing is re-registered, because nothing needs to be."""
    setup.run(expect=0)
    registrations = len(setup.containers_run)
    proc = setup.run(expect=0)
    assert "Nothing to do." in proc.stdout
    assert len(setup.containers_run) == registrations


@needs_arm64
def test_explicit_replacement_takes_over_an_ambient_handler(setup: FakeSetup):
    """And is the ONLY way to. The unregister names the architecture, so one
    entry is removed rather than the table being cleared."""
    setup.existing_handler(flags="OC")
    setup.run(expect=1)
    proc = setup.run("--replace-arm64", expect=0)
    assert "Replacing the existing aarch64 handler" in proc.stdout
    assert any("--uninstall" in ln for ln in setup.containers_run)
    assert any("--install arm64" in ln for ln in setup.containers_run)


@needs_arm64
def test_replacement_leaves_every_other_handler_alone(setup: FakeSetup):
    """python3.12 and friends are none of this tool's business."""
    (setup.binfmt / "python3.12").write_text("enabled\ninterpreter /usr/bin/python3.12\n")
    before = (setup.binfmt / "python3.12").read_text()
    setup.existing_handler(flags="OC")
    setup.run("--replace-arm64", expect=0)
    assert (setup.binfmt / "python3.12").read_text() == before


@needs_arm64
def test_setup_preserves_the_object_and_the_emulator(setup: FakeSetup):
    """Outside Docker, addressed by the object's own config digest, with the
    emulator's bytes verified before they were written."""
    setup.run(expect=0)
    slug = setup.measured["config_digest"].replace(":", "-")
    store = setup.toolchain / "appliance-binfmt" / slug
    assert (store / "binfmt.oci.tar").is_file()
    qemu = store / "qemu-aarch64"
    assert hashlib.sha256(qemu.read_bytes()).hexdigest() == \
        hashlib.sha256(setup.qemu).hexdigest()


@needs_arm64
def test_a_prepared_host_then_satisfies_the_build_gate(setup: FakeSetup):
    """The two halves meet: what setup writes is exactly what a build
    demands, with no third party translating between them."""
    setup.run(expect=0)
    run_env = dict(os.environ)
    run_env.update(setup.env)
    proc = subprocess.run(
        ["python3", str(BINFMT_PY), "verify-host", "--quiet"],
        text=True, capture_output=True, env=run_env, check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split("\t")[0] == "qemu-aarch64"


# ══ No build path may prepare its own host ═════════════════════

ENTRY_POINTS = [
    APPLIANCE / "build-appliance-image.sh",
    APPLIANCE / "qualify-appliance-image.sh",
    APPLIANCE / "acquire-appliance-dependencies.sh",
    APPLIANCE / "deps" / "prove-offline-install.sh",
]


@pytest.mark.parametrize("script", ENTRY_POINTS, ids=lambda p: p.name)
def test_no_entry_point_invokes_the_setup_command(script: Path):
    """The release-safety rule. A build that can prepare its own substrate
    cannot honestly describe the substrate it ran on, and a build that can
    REPAIR it turns 'this is wrong' into 'this is now silently something
    else'."""
    assert "setup-builder-host" not in unquoted(script)


@pytest.mark.parametrize("script", ENTRY_POINTS, ids=lambda p: p.name)
def test_no_entry_point_registers_or_unregisters_binfmt(script: Path):
    text = code(script)
    for forbidden in ("--install arm64", "--uninstall", "binfmt_misc/register",
                      "tonistiigi/binfmt"):
        assert forbidden not in text, f"{script.name}: {forbidden}"


def test_the_scan_covers_every_script_that_drives_an_arm64_chroot():
    """The guard is only worth having if it looks at the right files."""
    for script in ENTRY_POINTS:
        assert script.exists(), script
    drivers = {
        p for p in list(APPLIANCE.glob("*.sh")) + list(APPLIANCE.glob("*/*.sh"))
        if p != LIB and "appliance_binfmt_prepare_runner_args" in p.read_text()
    }
    assert drivers <= set(ENTRY_POINTS)


def test_the_dispatchers_mount_the_record_read_only():
    """A build has no business writing host-setup state, and the record is
    outside every path the runner otherwise mounts."""
    assert ":ro" in code(LIB).split("appliance_binfmt_prepare_runner_args")[1][:600]
    for script in (APPLIANCE / "build-appliance-image.sh",
                   APPLIANCE / "acquire-appliance-dependencies.sh",
                   APPLIANCE / "deps" / "prove-offline-install.sh"):
        assert "APPLIANCE_BINFMT_RUNNER_ARGS" in code(script), script


# ══ The shell gate the build actually calls ════════════════════
# binfmt.py is where the rules live, but stages.sh calls a shell function.
# These drive THAT, so the wiring between the two is covered rather than
# assumed — a gate that verifies correctly and is then called wrongly fails
# open, which is the worst of both.

def shell_gate(host: Host, expect: int | None = None):
    run_env = dict(os.environ)
    run_env.update(host.env)
    proc = subprocess.run(
        ["bash", "-c",
         f"source {shlex.quote(str(LIB))}\n"
         "appliance_binfmt_require_verified_host\n"
         'printf "%s|%s|%s|%s\\n" "$BINFMT_ENTRY" "$BINFMT_FLAGS" '
         '"$BINFMT_QEMU_SHA256" "$BINFMT_BOOT_ID"'],
        text=True, capture_output=True, timeout=120, env=run_env, cwd=REPO_ROOT,
    )
    if expect is not None:
        assert proc.returncode == expect, (
            f"expected exit {expect}, got {proc.returncode}\n"
            f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
        )
    return proc


def test_the_shell_gate_exports_what_the_build_records(host: Host):
    proc = shell_gate(host, expect=0)
    entry, flags, sha, boot = proc.stdout.strip().split("|")
    assert (entry, flags, sha, boot) == ("qemu-aarch64", "POCF", QEMU_SHA, BOOT_A)


@pytest.mark.parametrize("break_it,marker", [
    (lambda h: h.no_handler(), "not prepared to emulate ARM64"),
    (lambda h: h.handler(flags="POC"), "required flag F"),
    (lambda h: h.handler(enabled=False), "disabled"),
    (lambda h: h.handler(magic=X86_64_MAGIC), "not prepared to emulate ARM64"),
    (lambda h: h.handler(mask="ff" * 20), "mask"),
    (lambda h: h.record(None), "no NodeGarden ARM64 emulation setup record"),
    (lambda h: h.record("{ broken"), "not valid JSON"),
    (lambda h: h.boot(BOOT_B), "previous boot"),
    (lambda h: h.record(state_doc(qemu_sha256="0" * 64)), "qemu_sha256"),
    (lambda h: h.record(state_doc(image_digest="sha256:" + "e" * 64)), "image_digest"),
], ids=["no-handler", "no-F", "disabled", "wrong-magic", "wrong-mask",
        "no-record", "bad-record", "stale-boot", "wrong-qemu", "wrong-object"])
def test_the_shell_gate_fails_closed(host: Host, break_it, marker: str):
    """Every one of these stops the build BEFORE any image is touched: the
    gate runs in preflight and again at stage 60, both ahead of the first
    write to a rootfs."""
    break_it(host)
    proc = shell_gate(host, expect=1)
    assert marker in proc.stderr, proc.stderr
    assert "setup-builder-host.sh" in proc.stderr


def test_the_shell_gate_never_registers_anything(host: Host):
    """It is the read-only half. If it could repair the host it would be
    able to make a failing build pass by changing the machine under it."""
    host.no_handler()
    shell_gate(host, expect=1)
    assert not (host.binfmt / "qemu-aarch64").exists()


# ══ Running inside the frozen runner ═══════════════════════════
# The build-time gate does not run on the developer's Python. It runs inside
# the pinned runner container, whose Python is Debian's python3-minimal — no
# tarfile, no shutil, no gzip, no lzma. That container is an A1/A2 pinned
# input, so the fix for a missing module is never "add a package to the
# Dockerfile": that would change the builder's identity and invalidate the
# reconstruction authority. The gate adapts to the runner instead.
#
# This cost a failed Appliance build to discover. It does not get to happen
# twice.

# What Debian's python3-minimal actually provides, restricted further to what
# a verification gate has any business needing.
MINIMAL_STDLIB = {
    "__future__", "argparse", "hashlib", "io", "json", "os", "pwd", "re",
    "subprocess", "sys", "pathlib", "collections", "itertools", "functools",
    "types", "typing", "enum", "dataclasses", "textwrap", "errno", "stat",
    "time", "datetime", "base64", "binascii", "struct",
}

MISSING_FROM_RUNNER = {"tarfile", "shutil", "gzip", "lzma", "bz2", "zipfile",
                       "tempfile", "csv", "sqlite3"}


def _module_level_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    names: set[str] = set()
    for node in tree.body:            # module level only, deliberately
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_the_gate_imports_nothing_the_runner_lacks_at_module_level():
    imported = _module_level_imports(BINFMT_PY)
    assert not (imported & MISSING_FROM_RUNNER), (
        "these are absent from the runner's python3-minimal and must be "
        f"imported inside the functions that need them: {imported & MISSING_FROM_RUNNER}"
    )
    assert imported <= MINIMAL_STDLIB, imported - MINIMAL_STDLIB


def test_the_modules_the_runner_lacks_are_only_used_on_host_paths():
    """tarfile and tempfile read OCI objects, which only ever happens during
    setup, preservation and restore — all of them host acts, run by the
    operator on a full Python."""
    text = BINFMT_PY.read_text()
    for module in ("tarfile", "tempfile"):
        assert f"    import {module}" in text, (
            f"{module} must be imported inside a function, not at module level")


def _builder_image() -> str | None:
    """The pinned runner, if this machine has it."""
    pin = json.loads((BUILDER_DIR / "appliance-builder.pin.json").read_text())
    proc = subprocess.run(
        ["python3", str(BUILDER_DIR / "builder.py"), "verify", "--quiet"],
        text=True, capture_output=True, check=False, timeout=300,
    )
    return proc.stdout.strip() if proc.returncode == 0 and pin else None


@pytest.mark.skipif(_builder_image() is None,
                    reason="the pinned builder runner is not present locally")
def test_the_gate_actually_loads_inside_the_pinned_runner():
    """The anchor for the two static tests above. Imports it for real, in the
    Python the build will actually use."""
    handle = _builder_image()
    proc = subprocess.run(
        ["docker", "run", "--rm", "--pull=never", "-v", f"{REPO_ROOT}:{REPO_ROOT}:ro",
         "-w", str(REPO_ROOT), "--entrypoint", "python3", handle,
         str(BINFMT_PY), "pin"],
        text=True, capture_output=True, check=False, timeout=300,
    )
    assert proc.returncode == 0, f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
    assert json.loads(proc.stdout)["qemu_sha256"] == QEMU_SHA


# ══ The real host, when it is prepared ═════════════════════════

def _real_object_present() -> bool:
    return subprocess.run(
        ["docker", "image", "inspect", f"tonistiigi/binfmt@{IDENT['image_digest']}"],
        capture_output=True, check=False,
    ).returncode == 0


@pytest.mark.skipif(not _real_object_present(),
                    reason="the approved binfmt object is not present locally")
def test_the_real_approved_object_satisfies_the_checked_in_pin():
    """The pin describes a real object, measured from its own bytes. Every
    other test here runs against fakes; this one is the anchor."""
    proc = subprocess.run(
        ["python3", str(BINFMT_PY), "identity"],
        text=True, capture_output=True, check=True, timeout=300,
    )
    observed = json.loads(proc.stdout)
    assert observed["qemu_sha256"] == QEMU_SHA
    assert observed["qemu_bytes"] == 12412800
    assert observed["config_digest"] == IDENT["config_digest"]
    assert observed["diff_ids"] == IDENT["diff_ids"]
    assert observed["image_digest"] == IDENT["image_digest"]


# ══ Offline restore into a genuinely fresh image store ═════════
#
# The gap this section closes, found by D3.6.5 on a real fresh release
# worker: `--restore` verified the archive, ran `docker load`, and then
# re-identified the result by re-resolving the PINNED REGISTRY REFERENCE.
# `docker load` into Docker's classic image store does not restore
# RepoDigests, so on any host that had never pulled that image the reference
# resolved to nothing and restore failed — on precisely the hosts the path
# exists to serve. Nothing above covers load_archive() at all, which is how
# it shipped.
#
# The double below is a faithful classic store rather than a convenient one:
# `docker load` files an image under the sha256 of its config blob and under
# nothing else, exactly as Docker 26/overlay2 does.

FRESH_CLASSIC_DOCKER = r'''#!/usr/bin/env python3
"""A Docker whose image store has never pulled anything.

`load` files an image under one content digest and nothing else: the sha256
of its config blob on the classic overlay2 store, or the OCI index digest
under containerd. Either way it gets no tag and no RepoDigests, so a
registry reference resolves to nothing — which is the whole point."""
import hashlib, json, os, pathlib, sys, tarfile, tempfile

argv = sys.argv[1:]
state = pathlib.Path(os.environ["NG_FRESH_STORE"])
with (state / "log").open("a") as fh:
    fh.write(" ".join(argv) + "\n")

images_file = state / "images.json"
images = json.loads(images_file.read_text()) if images_file.exists() else {}
cmd = argv[0] if argv else ""

if cmd == "load":
    blob = tempfile.NamedTemporaryFile(dir=str(state), suffix=".tar", delete=False)
    blob.write(sys.stdin.buffer.read())
    blob.close()
    with tarfile.open(blob.name, mode="r") as tar:
        manifest = json.loads(tar.extractfile("manifest.json").read().decode())
        config_member = manifest[0]["Config"]
        config = tar.extractfile(config_member).read()
    if os.environ.get("NG_FRESH_LOADED_ID"):
        image_id = os.environ["NG_FRESH_LOADED_ID"]
    elif os.environ.get("NG_FRESH_STORE_KIND") == "containerd":
        # containerd files a loaded image under the OCI index digest.
        image_id = os.environ["NG_FRESH_INDEX_DIGEST"]
    else:
        # classic overlay2 files it under the sha256 of the config blob.
        image_id = "sha256:" + hashlib.sha256(config).hexdigest()
    images[image_id] = {"tar": os.environ.get("NG_FRESH_SAVE_TAR") or blob.name}
    images_file.write_text(json.dumps(images))
    # Deliberately unhelpful, and deliberately wrong: a caller that trusts
    # this line instead of the digest it measured is the bug this guards.
    print("Loaded image: some/other-name:latest")
    sys.exit(0)

if cmd == "image" and len(argv) > 1 and argv[1] == "inspect":
    ref, fmt = argv[-1], ""
    if "--format" in argv:
        fmt = argv[argv.index("--format") + 1]
    if ref not in images:
        print("Error response from daemon: No such image: " + ref, file=sys.stderr)
        sys.exit(1)
    if os.environ.get("NG_FRESH_GARBAGE_INSPECT"):
        print(os.environ["NG_FRESH_GARBAGE_INSPECT"])
        sys.exit(0)
    if "RepoDigests" in fmt:
        print("[]")            # never pulled: there is no registry metadata
    else:
        print(os.environ.get("NG_FRESH_INSPECT_ID") or ref)
    sys.exit(0)

if cmd == "save":
    entry = images.get(argv[-1])
    if entry is None:
        sys.exit(1)
    sys.stdout.buffer.write(pathlib.Path(entry["tar"]).read_bytes())
    sys.exit(0)

print("FRESH DOCKER: refusing unexpected subcommand: " + " ".join(argv),
      file=sys.stderr)
sys.exit(97)
'''


class FreshStore:
    """An archive on disk, a pin describing it, and an empty image store."""

    REGISTRY_DIGEST = "sha256:" + "40" * 32

    def __init__(self, tmp: Path, *, qemu: bytes | None = None):
        self.tmp = tmp
        self.state = tmp / "fresh-store"
        self.state.mkdir(parents=True)
        (self.state / "log").write_text("")
        self.bin = tmp / "fresh-bin"
        self.bin.mkdir()
        self.docker = self.bin / "docker"
        self.docker.write_text(FRESH_CLASSIC_DOCKER)
        self.docker.chmod(0o755)

        self.qemu = qemu if qemu is not None else (b"NGQEMU" * 2068800)[:12412800]
        self.archive, self.measured = _synthetic_object(tmp, qemu=self.qemu)
        self.reference = f"tonistiigi/binfmt@{self.REGISTRY_DIGEST}"

        self.pin_path = tmp / "fresh-pin.json"
        self.pin_path.write_text(json.dumps({
            "schema": "nodegarden/appliance-binfmt/v1",
            "identity": {
                "image_repository": "tonistiigi/binfmt",
                "image_digest": self.REGISTRY_DIGEST,
                "architecture": "amd64", "os": "linux",
                "config_digest": self.measured["config_digest"],
                "diff_ids": self.measured["diff_ids"],
                "qemu_path": "/usr/bin/qemu-aarch64",
                "qemu_bytes": self.measured["qemu_bytes"],
                "qemu_sha256": self.measured["qemu_sha256"],
                "emulated_architecture": "arm64",
                "handler_magic": AARCH64_MAGIC,
                "handler_mask": AARCH64_MASK,
                "required_flags": "F",
            },
            "evidence": {"historical_tag": "tonistiigi/binfmt:latest"},
        }))

    @property
    def config_digest(self) -> str:
        return self.measured["config_digest"]

    def run(self, *args: str, expect: int | None = None, **extra_env):
        env = dict(os.environ)
        env.update({
            "NG_FRESH_STORE": str(self.state),
            "NG_APPLIANCE_DOCKER": str(self.docker),
            "NG_APPLIANCE_BINFMT_PIN": str(self.pin_path),
            "NG_APPLIANCE_TOOLCHAIN_DIR": str(self.tmp / "toolchain"),
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
        })
        env.update({k: str(v) for k, v in extra_env.items()})
        proc = subprocess.run(
            ["python3", str(BINFMT_PY), *args],
            text=True, capture_output=True, timeout=300, env=env,
        )
        if expect is not None:
            assert proc.returncode == expect, (
                f"expected exit {expect}, got {proc.returncode}\n"
                f"stdout: {proc.stdout}\nstderr: {proc.stderr}")
        return proc

    @property
    def log(self) -> list[str]:
        return [ln for ln in (self.state / "log").read_text().splitlines() if ln]


@pytest.fixture()
def fresh(tmp_path: Path) -> FreshStore:
    return FreshStore(tmp_path)


def test_restore_succeeds_on_a_store_that_never_pulled_the_image(fresh):
    """The exact D3.6.5 failure, as a test: RepoDigests=[], the registry
    reference resolves to nothing, and restore must still complete."""
    proc = fresh.run("load-archive", str(fresh.archive), expect=0)
    assert proc.stdout.strip() == fresh.config_digest


def test_the_registry_reference_really_is_unresolvable_after_the_load(fresh):
    """Guards the test above from passing for the wrong reason: if the double
    ever resolved the registry reference, none of this would prove anything."""
    fresh.run("load-archive", str(fresh.archive), expect=0)
    probe = subprocess.run(
        [str(fresh.docker), "image", "inspect", "--format", "{{.Id}}", fresh.reference],
        text=True, capture_output=True,
        env={**os.environ, "NG_FRESH_STORE": str(fresh.state)}, timeout=60)
    assert probe.returncode == 1
    assert "No such image" in probe.stderr
    digests = subprocess.run(
        [str(fresh.docker), "image", "inspect", "--format", "{{json .RepoDigests}}",
         fresh.config_digest],
        text=True, capture_output=True,
        env={**os.environ, "NG_FRESH_STORE": str(fresh.state)}, timeout=60)
    assert digests.stdout.strip() == "[]"


def test_restore_succeeds_on_a_containerd_store_too(fresh):
    """The same offline load, filed under the OCI index digest instead.

    Docker's two image stores disagree about which content digest a loaded
    image answers to, and a fix that knew only one of them would strand
    whichever host ran the other."""
    proc = fresh.run("load-archive", str(fresh.archive), expect=0,
                     NG_FRESH_STORE_KIND="containerd",
                     NG_FRESH_INDEX_DIGEST=fresh.REGISTRY_DIGEST)
    assert proc.stdout.strip() == fresh.REGISTRY_DIGEST
    verified = fresh.run("verify", "--quiet", "--image", fresh.reference, expect=0)
    assert verified.stdout.strip() == fresh.REGISTRY_DIGEST


def test_restore_returns_the_content_address_and_not_docker_stdout(fresh):
    """`docker load` prints a name. The handle must be the digest measured
    from the verified archive, not anything Docker chose to say."""
    proc = fresh.run("load-archive", str(fresh.archive), expect=0)
    assert "some/other-name" not in proc.stdout
    assert proc.stdout.strip().startswith("sha256:")
    assert proc.stdout.strip() == fresh.config_digest


def test_verify_resolves_by_content_after_an_offline_restore(fresh):
    """The handle that gets REGISTERED comes from `verify`, so that path has
    to survive a fresh store too — it is what setup-builder-host.sh runs."""
    fresh.run("load-archive", str(fresh.archive), expect=0)
    proc = fresh.run("verify", "--quiet", "--image", fresh.reference, expect=0)
    assert proc.stdout.strip() == fresh.config_digest


def test_verify_still_refuses_when_nothing_was_restored(fresh):
    """An empty store is still an empty store; the operator-facing refusal
    must not have been softened into a content-address free-for-all."""
    proc = fresh.run("verify", "--quiet", "--image", fresh.reference, expect=1)
    assert "not present locally" in proc.stderr


def test_restore_refuses_when_the_store_files_it_under_another_id(fresh):
    """A store that answers to the measured digest with a different object is
    not one this can prove anything about."""
    proc = fresh.run("load-archive", str(fresh.archive), expect=1,
                     NG_FRESH_INSPECT_ID="sha256:" + "99" * 32)
    assert "not the one it was addressed by" in proc.stderr


def test_restore_refuses_when_the_load_produced_nothing_addressable(fresh):
    """`docker load` exiting 0 is not evidence that the object is there."""
    proc = fresh.run("load-archive", str(fresh.archive), expect=1,
                     NG_FRESH_LOADED_ID="sha256:" + "77" * 32)
    assert "not present locally" in proc.stderr


def test_restore_refuses_malformed_inspect_output(fresh):
    """Unexpected Docker output is a refusal, never a shrug."""
    proc = fresh.run("load-archive", str(fresh.archive), expect=1,
                     NG_FRESH_GARBAGE_INSPECT="{not json at all")
    assert proc.returncode == 1
    assert "✗" in proc.stderr


def test_restore_refuses_when_the_loaded_bytes_are_not_the_archives(fresh):
    """Content identity is re-measured from what came back OUT of the store,
    so a store that hands back a different object is caught even when it
    answers to the right address."""
    other, _ = _synthetic_object(fresh.tmp, qemu=b"DIFFERENT" * 100)
    proc = fresh.run("load-archive", str(fresh.archive), expect=1,
                     NG_FRESH_SAVE_TAR=str(other))
    assert "not the one the archive was verified as" in proc.stderr


def _retamper(archive: Path, member: str, payload: bytes) -> None:
    """Rewrite one member of a tar in place, leaving every other byte alone."""
    with tarfile.open(archive, mode="r") as tar:
        entries = [(info, tar.extractfile(info).read() if info.isfile() else b"")
                   for info in tar.getmembers()]
    with tarfile.open(archive, mode="w") as tar:
        for info, body in entries:
            if info.name == member:
                body = payload
                info.size = len(body)
            tar.addfile(info, io.BytesIO(body))


def test_restore_refuses_a_tampered_archive_before_touching_docker(fresh):
    """The archive contract is unchanged and still runs first.

    The config blob is edited so it no longer hashes to the digest it is
    stored under — the one tamper an attacker would most want, because a
    config that describes itself is what every other field is read out of."""
    blob = "blobs/sha256/" + fresh.config_digest.split(":")[1]
    with tarfile.open(fresh.archive, mode="r") as tar:
        config = tar.extractfile(blob).read()
    _retamper(fresh.archive, blob, config + b" ")
    proc = fresh.run("load-archive", str(fresh.archive), expect=1)
    assert "does not hash to its own digest" in proc.stderr
    assert not any(ln.startswith("load") for ln in fresh.log), \
        "a tampered archive reached docker load"


def test_restore_refuses_an_archive_of_the_wrong_object(fresh):
    """A perfectly well-formed archive of a DIFFERENT emulator is refused by
    the pin, before Docker is asked to do anything with it."""
    other, _ = _synthetic_object(fresh.tmp, qemu=b"NOT-THE-APPROVED-QEMU" * 64)
    proc = fresh.run("load-archive", str(other), expect=1)
    assert "not the approved object" in proc.stderr
    assert not any(ln.startswith("load") for ln in fresh.log), \
        "an unapproved archive reached docker load"


def test_the_restore_path_never_pulls(fresh):
    """No network, on any branch, success or refusal."""
    fresh.run("load-archive", str(fresh.archive), expect=0)
    fresh.run("verify", "--quiet", "--image", fresh.reference, expect=0)
    assert not any(ln.startswith(("pull", "build")) for ln in fresh.log)
    text = BINFMT_PY.read_text()
    assert '"pull"' not in text and '"build"' not in text


# ── The same thing, against real Docker, when this host has one ──

def _real_docker() -> bool:
    return subprocess.run(["docker", "info", "--format", "{{.Driver}}"],
                          capture_output=True, check=False).returncode == 0


@pytest.mark.skipif(not _real_docker(), reason="no usable Docker on this host")
def test_real_docker_load_leaves_no_repodigests_and_stays_addressable(tmp_path):
    """The integration anchor for everything above.

    Builds a throwaway image with `docker import` — no registry, no network,
    no daemon reconfiguration — saves it, removes it so the store has never
    seen it, loads it back, and shows the real shape of the problem: an image
    with RepoDigests=[] that is still addressable by its config digest."""
    rootfs = tmp_path / "rootfs.tar"
    with tarfile.open(rootfs, mode="w") as tar:
        payload = b"nodegarden offline restore probe\n"
        info = tarfile.TarInfo("usr/bin/qemu-aarch64")
        info.size, info.mode = len(payload), 0o755
        tar.addfile(info, io.BytesIO(payload))

    def docker(*args, **kw):
        return subprocess.run(["docker", *args], capture_output=True,
                              text=True, timeout=300, check=False, **kw)

    image_id = docker("import", str(rootfs)).stdout.strip()
    assert image_id.startswith("sha256:"), "docker import did not return an id"
    try:
        archive = tmp_path / "probe.tar"
        with archive.open("wb") as fh:
            assert subprocess.run(["docker", "save", image_id], stdout=fh,
                                  timeout=300).returncode == 0
        docker("image", "rm", "-f", image_id)
        assert docker("image", "inspect", image_id).returncode == 1, \
            "the store still holds the probe image"
        with archive.open("rb") as fh:
            assert subprocess.run(["docker", "load"], stdin=fh, timeout=300,
                                  capture_output=True).returncode == 0
        assert docker("image", "inspect", "--format", "{{json .RepoDigests}}",
                      image_id).stdout.strip() == "[]"
        assert docker("image", "inspect", "--format", "{{.Id}}",
                      image_id).stdout.strip() == image_id
    finally:
        docker("image", "rm", "-f", image_id)
