"""A synthetic build passport, for the tests that need one.

D3.6.2D records, for one Appliance artifact, the builder object, the ARM64
emulator and the host contract result that actually produced it. Two suites
need a document of that shape for opposite reasons.

test_appliance_build_evidence.py builds one in order to BREAK it — one field
at a time — and watch the model and the qualifier refuse each.

test_appliance_image_builder.py builds one in order to get PAST it. The
property that suite tests is the sidecar's: that build evidence identifies
content and never the build host's filesystem layout. The evidence writer now
refuses to produce a sidecar without a toolchain block, so a test that cannot
supply one cannot observe the thing it exists to observe.

Nothing here starts a container, reads the kernel's binfmt table, or asks a
Docker daemon anything. The runtime values are invented and deliberately
unlike any real host — a boot id of all zeroes, a builder object id no
storage driver would produce — so a test that started passing because it
matched the developer's laptop would be visible as such.

The pinned IDENTITIES are read from the real pins, because the accept case
must be a document the qualifier's comparison against the checked-in
authorities actually passes. That comparison is the point of those fields;
faking them would test the double instead of the model.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from appliance_binfmt_double import BOOT_A


REPO_ROOT = Path(__file__).resolve().parents[2]
BUILDER_DIR = REPO_ROOT / "scripts" / "appliance" / "builder"
EVIDENCE_PY = BUILDER_DIR / "evidence.py"

BUILDER_PIN = BUILDER_DIR / "appliance-builder.pin.json"
BINFMT_PIN = BUILDER_DIR / "appliance-binfmt.pin.json"
HOST_CONTRACT = BUILDER_DIR / "appliance-host-contract.json"

TOOLCHAIN_SCHEMA = "nodegarden/appliance-build-toolchain/v1"
EVIDENCE_SCHEMA = "nodegarden/appliance-build-evidence/v2"
LEGACY_EVIDENCE_SCHEMA = "nodegarden/appliance-build-evidence/v1"
INPUTS_SCHEMA = "nodegarden/appliance-build-inputs/v1"

# A synthetic input-manifest binding. The DIGEST is invented, because what a
# sidecar records is the digest of whatever manifest the build froze — the
# tests that care whether it is the RIGHT one hash a real manifest and pass it
# in here, and the tests that do not care must not accidentally depend on one.
INPUTS_DOCUMENT = "d3.5-rpi4-arm64-hygiene-0123456-dirty.inputs.json"
INPUTS_SHA256 = "7" * 64

# Runtime values, invented. Not one of them appears in any pin, which is the
# whole reason the model requires them. The boot id is the ARM64 double's own,
# so the emulation gate and the host contract agree about which kernel they
# saw — and so the disagreement case is reached by changing exactly one of
# them, which is the only way that test can mean anything.
BOOT_ID = BOOT_A
LOCAL_OBJECT_ID = "sha256:" + "5" * 64

# An observed host unlike the machine the tests run on, so an assertion can
# never pass by coincidence.
HOST_EVIDENCE = {
    "kernel_release": "5.15.0-fictional",
    "kernel_version": "#1 SMP FICTIONAL",
    "host_architecture": "x86_64",
    "docker_client_version": "27.0.1",
    "docker_engine_version": "27.0.1",
    "docker_api_version": "1.46",
    "storage_driver": "overlay2",
    "storage_driver_type": "io.containerd.snapshotter.v1",
    "cgroup_driver": "systemd",
    "cgroup_version": "2",
    "operating_system": "Some GNU/Linux",
    "security_options": ["name=apparmor", "name=seccomp,profile=builtin"],
    "boot_id": BOOT_ID,
}


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def authority(path: Path, schema: str) -> dict:
    return {"schema": schema, "document": path.name, "sha256": _digest(path)}


def build_profile() -> list[str]:
    return list(json.loads(HOST_CONTRACT.read_text())["profiles"]["build"])


def _kind(check: str) -> str:
    return json.loads(HOST_CONTRACT.read_text())["checks"][check]["kind"]


def builder_block(**overrides) -> dict:
    identity = json.loads(BUILDER_PIN.read_text())["identity"]
    block = {
        "authority": authority(BUILDER_PIN, "nodegarden/appliance-builder/v1"),
        "verified": {k: identity[k] for k in
                     ("architecture", "os", "config_digest", "diff_ids")},
        "evidence": {"local_object_id": LOCAL_OBJECT_ID},
    }
    block.update(overrides)
    return block


def emulation_block(*, boot_id: str = BOOT_ID, **overrides) -> dict:
    identity = json.loads(BINFMT_PIN.read_text())["identity"]
    block = {
        "authority": authority(BINFMT_PIN, "nodegarden/appliance-binfmt/v1"),
        "setup_record_schema": "nodegarden/appliance-binfmt-host/v1",
        "boot_id": boot_id,
        "verified": {k: identity[k] for k in
                     ("image_digest", "config_digest", "qemu_path",
                      "qemu_bytes", "qemu_sha256")},
        "handler": {
            "name": "qemu-aarch64", "enabled": True, "flags": "POCF",
            "magic": identity["handler_magic"], "mask": identity["handler_mask"],
            # Under flag F the kernel holds the interpreter open and this path
            # does NOT exist on the host. It is recorded as the handler's
            # reported text and never resolved; see binfmt.py.
            "interpreter": identity["qemu_path"], "offset": "0",
        },
        "evidence": {
            "qemu_version": "10.2.3",
            "qemu_version_reported": "qemu-aarch64 version 10.2.3 (v10.2.3)",
            "setup_kernel_release": "5.15.0-fictional",
            "setup_source_commit": "0123456",
            "arm64_exec_proof": "static aarch64 exit(42) executed through qemu-aarch64",
            "setup_utc": "2026-01-01T00:00:00Z",
        },
        "limitation": "This record does NOT cryptographically re-identify the "
                      "interpreter the kernel is holding.",
    }
    block.update(overrides)
    return block


def host_block(*, profile: str = "build", result: str = "pass",
               checks: list[str] | None = None, evidence: dict | None = None,
               **overrides) -> dict:
    names = build_profile() if checks is None else checks
    block = {
        "authority": authority(HOST_CONTRACT,
                               "nodegarden/appliance-builder-host/v1"),
        "profile": profile,
        "result": result,
        "checks": [{"id": c, "kind": _kind(c), "required": True, "status": "pass"}
                   for c in names],
        "evidence": dict(HOST_EVIDENCE if evidence is None else evidence),
    }
    block.update(overrides)
    return block


def toolchain(*, dispatch: str = "privileged-runner", builder=..., emulation=...,
              host=..., **overrides) -> dict:
    """A complete, valid toolchain block. Passing nothing is the accept case."""
    block = {
        "schema": TOOLCHAIN_SCHEMA,
        "dispatch": dispatch,
        "builder": builder_block() if builder is ... else builder,
        "arm64_emulation": emulation_block() if emulation is ... else emulation,
        "host": host_block() if host is ... else host,
    }
    block.update(overrides)
    return block


def native_toolchain(**overrides) -> dict:
    """What a `--native` build can honestly record: B, and nothing else."""
    return toolchain(dispatch="native", builder=None, host=None, **overrides)


def write(path: Path, block: dict | None = None) -> Path:
    """The captured toolchain evidence, where the build hands it to the writer."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(toolchain() if block is None else block, indent=2))
    return path


def inputs_binding(*, document: str = INPUTS_DOCUMENT,
                   sha256: str = INPUTS_SHA256, **overrides) -> dict:
    """What a D3.6.3 sidecar records about the manifest it is bound to."""
    reference = {"schema": INPUTS_SCHEMA, "document": document, "sha256": sha256}
    reference.update(overrides)
    return reference


def sidecar(path: Path, *, block: dict | None = ..., artifact_sha256: str | None = None,
            schema: str | None = EVIDENCE_SCHEMA, inputs: dict | None = ...,
            **extra) -> Path:
    """A build sidecar shaped like the real one, around a toolchain block.

    `block=None` writes a sidecar that declares the schema and carries no
    toolchain; `inputs=None` one that declares it and names no input manifest;
    `schema=None` a pre-D3.6.2D sidecar, which is a different thing again and
    must be treated as one."""
    document: dict = {"classification": "INTERNAL-DEVELOPMENT-QUALIFICATION",
                      "stage": "D3.5", "target": "rpi4-arm64"}
    if schema is not None:
        document["schema"] = schema
    # A legacy sidecar names no input manifest, because when it was written
    # there was none to name. Defaulting one in would make the historical
    # grade untestable.
    if schema == EVIDENCE_SCHEMA:
        if inputs is ...:
            document["inputs"] = inputs_binding()
        elif inputs is not None:
            document["inputs"] = inputs
    elif inputs is not ... and inputs is not None:
        document["inputs"] = inputs
    if block is not ...:
        if block is not None:
            document["toolchain"] = block
    else:
        document["toolchain"] = toolchain()
    if artifact_sha256 is not None:
        document["image"] = {"sha256_compressed": artifact_sha256}
    document.update(extra)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2))
    return path
