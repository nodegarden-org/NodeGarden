"""A synthetic ARM64 emulation substrate, for the tests that need one.

Two suites need a host that satisfies D3.6.2B's build-time gate, for opposite
reasons.

test_appliance_binfmt_host.py builds one in order to BREAK it — a dozen ways,
one field at a time — and watch production refuse each.

test_appliance_builder_toolchain.py builds one in order to get PAST it. The
property that suite tests is D3.6.2A1's: that every entry point dispatches the
verified immutable builder handle with --pull=never. That dispatch lives on
the far side of the emulation gate, so a test that cannot satisfy the gate
cannot observe the thing it exists to observe.

Nothing here registers anything, and nothing here reads the real kernel's
binfmt table. That is the whole point. A dispatch test that passed because
the developer happened to have run setup-builder-host.sh since the last
reboot is a test that asserts nothing about the code — and it says so loudly
on a clean CI runner, which is where three of them first said it.

Every handler is a directory of ordinary files pointed at by
APPLIANCE_BINFMT_DIR, every boot id is a file pointed at by
NG_APPLIANCE_BOOT_ID_FILE, and the setup record lives in a temporary
NG_APPLIANCE_TOOLCHAIN_DIR. Those three overrides exist in production for
exactly this: see the "Overridable so the fault-path tests can exercise..."
note in builder/binfmt.py.
"""

from __future__ import annotations

import json
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
PIN = REPO_ROOT / "scripts" / "appliance" / "builder" / "appliance-binfmt.pin.json"

PIN_DOC = json.loads(PIN.read_text())
IDENT = PIN_DOC["identity"]

AARCH64_MAGIC = "7f454c460201010000000000000000000200b700"
AARCH64_MASK = "ffffffffffffff00fffffffffffffffffeffffff"

BOOT_A = "debe0a63-cac3-472e-ba68-c1b99a279bd6"
BOOT_B = "00000000-1111-2222-3333-444444444444"


def binfmt_entry(
    *, name: str = "qemu-aarch64", magic: str = AARCH64_MAGIC,
    mask: str = AARCH64_MASK, enabled: bool = True, flags: str = "POCF",
    interpreter: str = "/usr/bin/qemu-aarch64", offset: str = "0",
) -> str:
    return (
        f"{'enabled' if enabled else 'disabled'}\n"
        f"interpreter {interpreter}\n"
        f"flags: {flags}\n"
        f"offset {offset}\n"
        f"magic {magic}\n"
        f"mask {mask}\n"
    )


def binfmt_dir(root: Path, entries: dict[str, str]) -> Path:
    d = root / "binfmt_misc"
    d.mkdir(parents=True, exist_ok=True)
    (d / "status").write_text("enabled\n")
    (d / "register").write_text("")
    for name, body in entries.items():
        (d / name).write_text(body)
    return d


def state_doc(
    *, boot_id: str = BOOT_A, handler: dict | None = None, **identity,
) -> dict:
    return {
        "schema": "nodegarden/appliance-binfmt-host/v1",
        "boot_id": boot_id,
        "identity": {
            "image_digest": IDENT["image_digest"],
            "config_digest": IDENT["config_digest"],
            "qemu_path": IDENT["qemu_path"],
            "qemu_bytes": IDENT["qemu_bytes"],
            "qemu_sha256": IDENT["qemu_sha256"],
            **identity,
        },
        "handler": handler or {
            "name": "qemu-aarch64", "enabled": True, "flags": "POCF",
            "magic": AARCH64_MAGIC, "mask": AARCH64_MASK,
            "interpreter": "/usr/bin/qemu-aarch64", "offset": "0",
        },
        "evidence": {
            "arm64_exec_proof": "static aarch64 exit(42) executed through qemu-aarch64",
            "setup_source_commit": "0123456",
            "qemu_version": "qemu-aarch64 version 10.2.3 (v10.2.3)",
            "kernel": "5.15.0-fictional",
            "setup_timestamp": "2026-01-01T00:00:00Z",
        },
        # write_state() records B's caveat with every registration, and
        # D3.6.2D carries it into the build evidence rather than restating it.
        # A double that dropped it would be a record production never writes.
        "limitation": (
            "This record does NOT cryptographically re-identify the interpreter "
            "the kernel is holding."
        ),
    }


class Host:
    """A fake host: a binfmt directory, a boot id and a toolchain cache."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.toolchain = tmp / "toolchain"
        (self.toolchain / "host").mkdir(parents=True, exist_ok=True)
        self.boot_file = tmp / "boot_id"
        self.boot_file.write_text(BOOT_A + "\n")
        self.binfmt = binfmt_dir(tmp, {"qemu-aarch64": binfmt_entry()})

    # ── The two things a host can be wrong about ──
    def handler(self, **kw) -> None:
        """Replace the aarch64 registration."""
        for stale in self.binfmt.glob("qemu-*"):
            stale.unlink()
        name = kw.pop("name", "qemu-aarch64")
        (self.binfmt / name).write_text(binfmt_entry(name=name, **kw))

    def no_handler(self) -> None:
        for stale in self.binfmt.glob("qemu-*"):
            stale.unlink()

    def record(self, doc: dict | str | None) -> None:
        path = self.toolchain / "host" / "arm64-binfmt.json"
        if doc is None:
            path.unlink(missing_ok=True)
        elif isinstance(doc, str):
            path.write_text(doc)
        else:
            path.write_text(json.dumps(doc, indent=2))

    def boot(self, value: str) -> None:
        self.boot_file.write_text(value + "\n")

    @property
    def env(self) -> dict:
        return {
            "APPLIANCE_BINFMT_DIR": str(self.binfmt),
            "NG_APPLIANCE_TOOLCHAIN_DIR": str(self.toolchain),
            "NG_APPLIANCE_BOOT_ID_FILE": str(self.boot_file),
        }


def prepared_host(tmp: Path) -> Host:
    """A host that satisfies every check the build-time gate makes.

    The handler the record describes and the handler on the fake kernel are
    the same handler, because verify_host re-compares all seven recorded
    fields against what is live. Keeping the two defaults in step is what
    makes this the ACCEPT case, so that any test which perturbs one field is
    that field's refusal case and nothing else."""
    host = Host(tmp)
    host.record(state_doc())
    return host
