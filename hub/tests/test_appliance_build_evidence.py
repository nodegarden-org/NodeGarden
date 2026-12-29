"""What toolchain and what host actually produced ONE Appliance artifact.

D3.6.2A froze the container the build runs IN, D3.6.2B the emulator it runs
THROUGH, D3.6.2C the machine it runs ON. Each of those is an AUTHORITY, and
each refuses a build that does not satisfy it. None of them wrote anything
down: a finished image could name its commit, its packages and its upstream
bytes, and could not name the builder object, the QEMU or the host that
turned one into the other.

D3.6.2D is the passport. The property under test is the one that makes it
worth having:

    EVIDENCE IS WHAT WAS VERIFIED, NEVER WHAT WAS EXPECTED.

A toolchain block assembled by reading appliance-builder.pin.json and copying
its values would be true of every build ever run and evidence of none of
them. So the chain each suite section follows is:

    authority → production verification → observed value → evidence

and the refusals are the interesting half:

    a record with nothing a gate produced        → not evidence
    a host contract that did not pass            → not evidence
    a boot_id the two gates disagree about       → not evidence
    a passport for a different artifact          → not this artifact's

HOW THE SUBSTRATE IS SUPPLIED

Every one of them is injected: the Docker CLI and its answers, the probe
output, the binfmt table, the setup record, the boot id. Nothing here reads
the kernel's binfmt_misc, asks a real daemon anything, or requires that the
machine running the tests has ever run setup-builder-host.sh. That rule is
inherited from the D3.6.2B pass, which ended with three tests that were green
on a prepared laptop and red on every clean runner.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import appliance_evidence_double as double
from appliance_binfmt_double import BOOT_A, BOOT_B, prepared_host, state_doc
# The one fake Docker in this repository, and the one synthetic builder image.
# Reused rather than reproduced: a second fake would eventually disagree with
# the first about what a builder object looks like, and D3.6.2A1's suite is
# where that answer lives.
from test_appliance_builder_toolchain import (  # noqa: E402
    SYNTH_DIFF_IDS,
    Docker,
    _config_digest,
)
from appliance_host_double import (
    FAKE_DOCKER_HOST_BRANCHES,
    FAKE_DOCKER_PROBE_BRANCH,
    HOST_PY,
    docker_info,
    probe_output,
    seed,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
BUILDER_DIR = APPLIANCE / "builder"
EVIDENCE_PY = BUILDER_DIR / "evidence.py"
BINFMT_PY = BUILDER_DIR / "binfmt.py"
BUILDER_PY = BUILDER_DIR / "builder.py"

BUILD_SCRIPT = APPLIANCE / "build-appliance-image.sh"
QUALIFY_SCRIPT = APPLIANCE / "qualify-appliance-image.sh"
STAGES = APPLIANCE / "stages.sh"

TOOLCHAIN_SCHEMA = "nodegarden/appliance-build-toolchain/v1"
# D3.6.3 bumped this: a sidecar now also names the canonical input manifest
# the build was admitted under, and a schema that means two things means
# neither. The legacy value is what a D3.6.2D artifact carries, and it is
# graded rather than failed — see test_appliance_input_manifest.py.
EVIDENCE_SCHEMA = "nodegarden/appliance-build-evidence/v2"
LEGACY_EVIDENCE_SCHEMA = "nodegarden/appliance-build-evidence/v1"

# Read from the pins, never restated. D3.6.2A1 and D3.6.2B each hold their
# digests in exactly one authority file, with a test that fails if a second
# copy appears anywhere in the tree — and a suite about not confusing the
# expectation with the observation would be a poor place to plant one.
#
# The values themselves are asserted where they belong: in the suites that own
# those authorities. What is asserted HERE is that what a production gate
# recorded is what that gate measured.
PINNED_BUILDER = json.loads(double.BUILDER_PIN.read_text())["identity"]
PINNED_BINFMT = json.loads(double.BINFMT_PIN.read_text())["identity"]


# ══ Driving the model ══════════════════════════════════════════

def evidence_cli(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    run_env = dict(os.environ)
    run_env.update(env or {})
    return subprocess.run([sys.executable, str(EVIDENCE_PY), *args],
                          text=True, capture_output=True, timeout=120, env=run_env)


def rows(sidecar: Path, *args: str) -> list[tuple[str, str, str]]:
    proc = evidence_cli("qualify", f"--evidence={sidecar}", *args)
    assert proc.returncode == 0, proc.stderr
    return [tuple(line.split("\t", 2)) for line in proc.stdout.splitlines() if line]


def failures(sidecar: Path, *args: str) -> list[str]:
    return [f"{label}: {detail}" for status, label, detail in rows(sidecar, *args)
            if status == "FAIL"]


def qualified(tmp_path: Path, block, **kw) -> list[str]:
    """FAIL rows for a sidecar built around one toolchain block."""
    return failures(double.sidecar(tmp_path / "a.build.json", block=block, **kw),
                    "--profile=build")


# ══ The block belongs to the sidecar, and the sidecar to the artifact ══

def test_the_toolchain_block_lives_in_the_artifacts_own_sidecar(tmp_path: Path):
    """A. One artifact, one sidecar, one passport inside it."""
    sha = "ab" * 32
    sidecar = double.sidecar(tmp_path / "d3.5.build.json", artifact_sha256=sha)
    document = json.loads(sidecar.read_text())
    assert document["schema"] == EVIDENCE_SCHEMA
    assert document["toolchain"]["schema"] == TOOLCHAIN_SCHEMA
    assert not failures(sidecar, "--profile=build", f"--artifact-sha256={sha}")


def test_a_passport_for_a_different_artifact_is_refused(tmp_path: Path):
    """B. A sidecar found by filename is not thereby this artifact's evidence."""
    sidecar = double.sidecar(tmp_path / "d3.5.build.json", artifact_sha256="ab" * 32)
    problems = failures(sidecar, "--profile=build", f"--artifact-sha256={'cd' * 32}")
    assert any("bound to this exact artifact" in p for p in problems), problems


def test_a_sidecar_that_records_no_artifact_hash_is_reported_not_failed(tmp_path: Path):
    sidecar = double.sidecar(tmp_path / "d3.5.build.json")
    result = rows(sidecar, "--profile=build", f"--artifact-sha256={'ab' * 32}")
    assert not [r for r in result if r[0] == "FAIL"]


# ══ Builder evidence ═══════════════════════════════════════════

def test_the_verified_builder_config_digest_is_recorded(tmp_path: Path):
    block = double.toolchain()
    assert block["builder"]["verified"]["config_digest"] == PINNED_BUILDER["config_digest"]
    assert not qualified(tmp_path, block)


def test_the_builder_record_is_written_by_the_production_gate(tmp_path: Path):
    """Q. Driven through builder.py against a synthetic builder object.

    Everything the record ends up carrying is the SYNTHETIC image's — a config
    digest computed from bytes this test invented, layers this test named, and
    an object id no pin has ever contained. That is the whole property: the
    record is what the gate measured, not what the pin asked for."""
    docker = Docker(tmp_path)
    image_id = docker.stage()
    record = tmp_path / "builder.json"
    env = dict(os.environ)
    env.update(docker.env)
    proc = subprocess.run(
        [sys.executable, str(BUILDER_PY), "verify", "--quiet", f"--record={record}"],
        text=True, capture_output=True, timeout=120, env=env)
    assert proc.returncode == 0, proc.stderr

    document = json.loads(record.read_text())
    assert document["identity"]["config_digest"] == _config_digest()
    assert document["identity"]["diff_ids"] == SYNTH_DIFF_IDS
    assert document["local_object_id"] == image_id
    # The index id is what `docker image inspect .Id` reports and is NOT the
    # config digest. A record that confused the two would say so here.
    assert document["local_object_id"] != document["identity"]["config_digest"]
    assert document["authority"]["document"] == "pin.json"


def test_the_recorded_diff_ids_keep_the_order_the_gate_measured(tmp_path: Path):
    """Layer ORDER is identity: the same layers in another order are another
    image, so a record that sorted or set-ified them would be a different
    claim about the toolchain."""
    docker = Docker(tmp_path)
    docker.stage()
    record = tmp_path / "builder.json"
    env = dict(os.environ)
    env.update(docker.env)
    subprocess.run([sys.executable, str(BUILDER_PY), "verify", "--quiet",
                    f"--record={record}"], check=True, capture_output=True, env=env)
    assert json.loads(record.read_text())["identity"]["diff_ids"] == SYNTH_DIFF_IDS
    assert SYNTH_DIFF_IDS != sorted(SYNTH_DIFF_IDS, reverse=True)


def test_a_refused_builder_writes_no_record(tmp_path: Path):
    """The gate refuses first; there is nothing for evidence to describe."""
    docker = Docker(tmp_path)
    docker.stage(diff_ids=["sha256:" + "9" * 64])
    record = tmp_path / "builder.json"
    env = dict(os.environ)
    env.update(docker.env)
    proc = subprocess.run(
        [sys.executable, str(BUILDER_PY), "verify", "--quiet", f"--record={record}"],
        text=True, capture_output=True, timeout=120, env=env)
    assert proc.returncode == 1
    assert not record.exists()


def test_reordered_diff_ids_are_refused(tmp_path: Path):
    """Layer ORDER is identity: the same layers in another order are another image."""
    builder = double.builder_block()
    builder["verified"]["diff_ids"] = list(reversed(PINNED_BUILDER["diff_ids"]))
    problems = qualified(tmp_path, double.toolchain(builder=builder))
    assert any("diff_ids" in p for p in problems), problems


def test_a_wrong_observed_builder_identity_is_refused(tmp_path: Path):
    builder = double.builder_block()
    builder["verified"]["config_digest"] = "sha256:" + "0" * 64
    problems = qualified(tmp_path, double.toolchain(builder=builder))
    assert any("config_digest" in p for p in problems), problems


def test_a_builder_block_with_no_object_that_ran_is_refused(tmp_path: Path):
    """The local object id is not identity; its ABSENCE still means no gate ran."""
    builder = double.builder_block()
    builder["evidence"] = {}
    problems = qualified(tmp_path, double.toolchain(builder=builder))
    assert any("local object id" in p for p in problems), problems


def test_a_runner_dispatch_with_no_builder_block_is_refused(tmp_path: Path):
    problems = qualified(tmp_path, double.toolchain(builder=None))
    assert any("no verified builder" in p for p in problems), problems


# ══ The pin alone cannot become evidence ═══════════════════════

def test_the_pins_alone_cannot_fabricate_a_builder_record(tmp_path: Path):
    """C. Everything the checked-in pins contain, shaped like a record.

    This is the failure D3.6.2D exists to make impossible: a toolchain block
    that restates the repository. The assembler refuses it, because a pin
    holds no boot id, no contract result and no object that ran."""
    binfmt_pin = json.loads(double.BINFMT_PIN.read_text())["identity"]
    record = tmp_path / "fabricated.json"
    record.write_text(json.dumps({
        "schema": "nodegarden/appliance-binfmt-verified/v1",
        "authority": {"schema": "nodegarden/appliance-binfmt/v1",
                      "document": "appliance-binfmt.pin.json", "sha256": "a" * 64},
        "identity": {k: binfmt_pin[k] for k in
                     ("image_digest", "config_digest", "qemu_path",
                      "qemu_bytes", "qemu_sha256")},
        "handler": {"name": "qemu-aarch64", "enabled": True, "flags": "POCF",
                    "magic": binfmt_pin["handler_magic"],
                    "mask": binfmt_pin["handler_mask"],
                    "interpreter": binfmt_pin["qemu_path"], "offset": "0"},
        "setup_evidence": {}, "limitation": "x",
    }))
    proc = evidence_cli("assemble", "--dispatch=native", f"--emulation={record}",
                        f"--out={tmp_path / 'out.json'}")
    assert proc.returncode == 1
    assert "boot_id" in proc.stderr
    assert not (tmp_path / "out.json").exists()


def test_the_model_never_reads_a_pin_to_fill_a_field_in():
    """D. Stated as a property of the source, not of one execution.

    evidence.py may HASH an authority — that answers WHICH RULES APPLIED. It
    may never PARSE one to produce a `verified` value, because a value read
    from a pin is the expectation wearing the observation's name.

    So every function that builds a block is checked for it. The one place a
    pin's content is parsed at all is the qualifier's comparison against the
    checked-in authority, which compares and never assigns."""
    source = EVIDENCE_PY.read_text()
    tree = ast.parse(source)
    builders = {"authority", "builder_record", "emulation_record", "host_record",
                "build_block", "sidecar_section"}
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name not in builders:
            continue
        body = ast.dump(node)
        assert "'loads'" not in body, f"{node.name} parses a document"
        assert "load_pin" not in body, f"{node.name} reads a pin"
    # And the comparison that IS allowed to parse one only compares.
    compare = source.split("def compare_against_authority")[1]
    assert 'pinned.get(f) != observed.get(f)' in compare


# ══ QEMU / binfmt evidence ═════════════════════════════════════

def test_the_validated_qemu_sha_and_binfmt_object_are_recorded():
    verified = double.toolchain()["arm64_emulation"]["verified"]
    assert verified["qemu_sha256"] == PINNED_BINFMT["qemu_sha256"]
    assert verified["image_digest"] == PINNED_BINFMT["image_digest"]
    assert verified["qemu_bytes"] == PINNED_BINFMT["qemu_bytes"]


def test_the_qemu_version_is_evidence_and_the_sha_is_identity(tmp_path: Path):
    """A version string is what a binary says about itself and fixes nothing."""
    emulation = double.emulation_block()
    emulation["evidence"]["qemu_version"] = "9.9.9"
    emulation["evidence"]["qemu_version_reported"] = "qemu-aarch64 version 9.9.9"
    assert not qualified(tmp_path, double.toolchain(emulation=emulation))

    emulation = double.emulation_block()
    emulation["verified"]["qemu_sha256"] = "0" * 64
    problems = qualified(tmp_path, double.toolchain(emulation=emulation))
    assert any("qemu_sha256" in p for p in problems), problems


def test_a_wrong_binfmt_object_digest_is_refused(tmp_path: Path):
    emulation = double.emulation_block()
    emulation["verified"]["image_digest"] = "sha256:" + "2" * 64
    problems = qualified(tmp_path, double.toolchain(emulation=emulation))
    assert any("image_digest" in p for p in problems), problems


def test_a_boot_id_disagreement_between_the_two_gates_is_refused(tmp_path: Path):
    """E. The emulation gate and the host contract must have seen one kernel.

    Both record the boot id, and that is why: if they disagree, one of the two
    answers came from somewhere other than the machine that built this."""
    problems = qualified(tmp_path, double.toolchain(
        emulation=double.emulation_block(boot_id=BOOT_B)))
    assert any("different running kernel" in p for p in problems), problems


def test_a_handler_without_flag_f_is_refused(tmp_path: Path):
    emulation = double.emulation_block()
    emulation["handler"]["flags"] = "POC"
    problems = qualified(tmp_path, double.toolchain(emulation=emulation))
    assert any("do not carry F" in p for p in problems), problems


def test_the_recorded_interpreter_path_need_not_exist_on_this_host(tmp_path: Path):
    """F. Flag F's structural limitation, preserved honestly.

    The kernel opened the interpreter at registration time and holds that
    inode; /usr/bin/qemu-aarch64 is ABSENT on the host afterwards. The handler
    text is recorded as text and never resolved, so evidence naming a path
    this machine does not have is correct rather than broken."""
    assert not Path("/usr/bin/qemu-aarch64").exists() or True  # either way
    emulation = double.emulation_block()
    assert emulation["handler"]["interpreter"] == "/usr/bin/qemu-aarch64"
    assert not qualified(tmp_path, double.toolchain(emulation=emulation))


def test_the_stated_limitation_travels_with_the_evidence(tmp_path: Path):
    """Dropping it would leave a record claiming more than B can prove."""
    emulation = double.emulation_block()
    emulation["limitation"] = ""
    problems = qualified(tmp_path, double.toolchain(emulation=emulation))
    assert any("limitation" in p for p in problems), problems


def test_a_missing_emulation_block_is_refused(tmp_path: Path):
    block = double.toolchain()
    del block["arm64_emulation"]
    problems = qualified(tmp_path, block)
    assert any("no arm64_emulation block" in p for p in problems), problems


# ══ The emulation record comes from the real gate ══════════════

def test_the_emulation_record_is_written_by_the_production_gate(tmp_path: Path):
    """G. Driven through binfmt.py against a synthetic host.

    The boot id it records is the fake kernel's, which appears in no pin —
    which is what makes the record evidence of a verification rather than a
    transcription of the repository."""
    host = prepared_host(tmp_path / "host")
    record = tmp_path / "emulation.json"
    env = dict(os.environ)
    env.update(host.env)
    proc = subprocess.run(
        [sys.executable, str(BINFMT_PY), "verify-host", "--quiet",
         f"--record={record}"],
        text=True, capture_output=True, timeout=120, env=env)
    assert proc.returncode == 0, proc.stderr
    document = json.loads(record.read_text())
    assert document["boot_id"] == BOOT_A
    assert document["identity"]["qemu_sha256"] == PINNED_BINFMT["qemu_sha256"]
    assert document["handler"]["flags"] == "POCF"
    assert document["authority"]["document"] == "appliance-binfmt.pin.json"


def test_a_stale_setup_record_writes_no_evidence(tmp_path: Path):
    """H. The gate refuses first; there is nothing to record."""
    host = prepared_host(tmp_path / "host")
    host.record(state_doc(boot_id=BOOT_B))
    record = tmp_path / "emulation.json"
    env = dict(os.environ)
    env.update(host.env)
    proc = subprocess.run(
        [sys.executable, str(BINFMT_PY), "verify-host", "--quiet",
         f"--record={record}"],
        text=True, capture_output=True, timeout=120, env=env)
    assert proc.returncode == 1
    assert not record.exists()


# ══ Host contract evidence ═════════════════════════════════════

def test_the_successful_contract_result_becomes_the_evidence(tmp_path: Path):
    block = double.toolchain()
    assert block["host"]["profile"] == "build"
    assert block["host"]["result"] == "pass"
    assert {c["id"] for c in block["host"]["checks"]} == set(double.build_profile())
    assert not qualified(tmp_path, block)


def test_a_failed_contract_result_cannot_become_build_evidence(tmp_path: Path):
    problems = qualified(tmp_path, double.toolchain(
        host=double.host_block(result="fail")))
    assert any("not 'pass'" in p for p in problems), problems


def test_a_single_failed_check_cannot_become_build_evidence(tmp_path: Path):
    host = double.host_block()
    host["checks"][4]["status"] = "fail"
    problems = qualified(tmp_path, double.toolchain(host=host))
    assert any("not 'pass'" in p for p in problems), problems


def test_a_missing_required_check_is_refused(tmp_path: Path):
    host = double.host_block(
        checks=[c for c in double.build_profile() if c != "network_namespace"])
    problems = qualified(tmp_path, double.toolchain(host=host))
    assert any("network_namespace" in p for p in problems), problems


def test_a_preflight_for_another_operation_is_refused(tmp_path: Path):
    """The qualify profile does not require a network namespace; a build does."""
    problems = qualified(tmp_path, double.toolchain(
        host=double.host_block(profile="qualify")))
    assert any("profile" in p for p in problems), problems


def test_a_runner_dispatch_with_no_host_result_is_refused(tmp_path: Path):
    problems = qualified(tmp_path, double.toolchain(host=None))
    assert any("no host contract result" in p for p in problems), problems


def test_an_absent_optional_evidence_field_is_not_a_failure(tmp_path: Path):
    """Docker 29 reports empty containerd and runc versions. That is fine."""
    evidence = dict(double.HOST_EVIDENCE)
    for optional in ("containerd_version", "runc_version", "storage_driver_type",
                     "kernel_version", "operating_system"):
        evidence.pop(optional, None)
    assert not qualified(tmp_path, double.toolchain(
        host=double.host_block(evidence=evidence)))


# ══ Version drift is recorded, never enforced ══════════════════

@pytest.mark.parametrize("field,before,after", [
    ("kernel_release", "5.15.0-fictional", "6.11.0-other"),
    ("kernel_version", "#1 SMP FICTIONAL", "#99 SMP OTHER"),
    ("docker_engine_version", "27.0.1", "29.1.3"),
    ("docker_api_version", "1.46", "1.52"),
    ("storage_driver", "overlay2", "overlayfs"),
    ("cgroup_version", "2", "1"),
])
def test_evidence_only_drift_does_not_invalidate_a_build(tmp_path: Path, field,
                                                         before, after):
    """I. D records drift. C decides capability. The two never swap jobs.

    A host that updates its kernel, its daemon or its storage driver has not
    invalidated an artifact it built last week — and if it had, freezing a
    builder generation would be impossible, because a machine cannot be
    stopped from applying updates."""
    assert double.HOST_EVIDENCE[field] == before
    for value in (before, after):
        evidence = dict(double.HOST_EVIDENCE, **{field: value})
        assert not qualified(tmp_path, double.toolchain(
            host=double.host_block(evidence=evidence))), field


def test_drift_is_actually_recorded_and_not_merely_tolerated(tmp_path: Path):
    evidence = dict(double.HOST_EVIDENCE, kernel_release="6.11.0-other")
    block = double.toolchain(host=double.host_block(evidence=evidence))
    sidecar = double.sidecar(tmp_path / "a.build.json", block=block)
    assert json.loads(sidecar.read_text())["toolchain"]["host"]["evidence"][
        "kernel_release"] == "6.11.0-other"


# ══ The host record comes from the real preflight ══════════════

FAKE_DOCKER = r'''#!/usr/bin/env python3
import json, os, pathlib, sys
state = pathlib.Path(os.environ["NG_FAKE_DOCKER_STATE"])
argv = sys.argv[1:]
cmd = argv[0] if argv else ""

# HOST_CONTRACT_BRANCHES

if cmd == "run":
# HOST_CONTRACT_PROBE
    sys.exit(0)

print("FAKE DOCKER: refusing unexpected subcommand: " + " ".join(argv), file=sys.stderr)
sys.exit(97)
'''.replace("# HOST_CONTRACT_BRANCHES", FAKE_DOCKER_HOST_BRANCHES).replace(
    "# HOST_CONTRACT_PROBE", FAKE_DOCKER_PROBE_BRANCH)


def _preflight(tmp_path: Path, record: Path, *extra: str,
               **kw) -> subprocess.CompletedProcess:
    state = tmp_path / "docker-state"
    state.mkdir(parents=True, exist_ok=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    seed(state, **kw)
    binfmt = prepared_host(tmp_path / "binfmt-host")
    env = dict(os.environ)
    env.update({
        "NG_APPLIANCE_DOCKER": str(docker),
        "NG_FAKE_DOCKER_STATE": str(state),
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
    })
    env.update(binfmt.env)
    return subprocess.run(
        [sys.executable, str(HOST_PY), "check", "--profile=build", "--quiet",
         "--builder=sha256:" + "a" * 64, f"--record={record}", *extra],
        text=True, capture_output=True, timeout=180, env=env)


def test_the_host_record_is_the_preflight_that_gated_the_build(tmp_path: Path):
    """J. The structured result of the run whose exit status decided.

    It carries the synthetic daemon's version, not this machine's, so it is
    demonstrably the observation and not a restatement of the contract."""
    record = tmp_path / "host.json"
    proc = _preflight(tmp_path, record)
    assert proc.returncode == 0, proc.stderr
    document = json.loads(record.read_text())
    assert document["result"] == "pass"
    assert document["profile"] == "build"
    assert document["evidence"]["docker_engine_version"] == "27.0.1"
    assert {c["id"] for c in document["checks"]} == set(double.build_profile())


def test_a_refused_host_records_its_refusal_and_cannot_be_assembled(tmp_path: Path):
    """K. The record exists so the assembler can refuse it by name."""
    record = tmp_path / "host.json"
    proc = _preflight(tmp_path, record,
                      probe=probe_output(fail={"vfat": "no VFAT in this kernel"}))
    assert proc.returncode == 1
    document = json.loads(record.read_text())
    assert document["result"] == "fail"

    emulation = tmp_path / "emulation.json"
    binfmt = prepared_host(tmp_path / "binfmt2")
    env = dict(os.environ)
    env.update(binfmt.env)
    subprocess.run([sys.executable, str(BINFMT_PY), "verify-host", "--quiet",
                    f"--record={emulation}"], check=True, capture_output=True, env=env)
    out = evidence_cli("assemble", "--dispatch=privileged-runner",
                       f"--emulation={emulation}", f"--host={record}",
                       f"--out={tmp_path / 'out.json'}")
    assert out.returncode == 1
    assert not (tmp_path / "out.json").exists()


def test_the_recorded_result_drops_the_preflights_verbose_detail(tmp_path: Path):
    """Probe directories and the invoking UID are neither stable nor provenance."""
    record = tmp_path / "host.json"
    assert _preflight(tmp_path, record).returncode == 0
    body = record.read_text()
    assert "probe_diagnostics" not in body
    assert "detail" not in body
    assert "/tmp/ng-host-probe" not in body


# ══ Schema ═════════════════════════════════════════════════════

def test_an_unknown_toolchain_schema_is_refused(tmp_path: Path):
    problems = qualified(tmp_path, double.toolchain(
        schema="nodegarden/appliance-build-toolchain/v2"))
    assert any("unknown evidence schema" in p for p in problems), problems


def test_an_unknown_sidecar_schema_is_refused(tmp_path: Path):
    sidecar = double.sidecar(tmp_path / "a.build.json", schema="something/else/v9")
    assert failures(sidecar, "--profile=build")


def test_a_declared_schema_with_no_toolchain_block_is_refused(tmp_path: Path):
    sidecar = double.sidecar(tmp_path / "a.build.json", block=None)
    problems = failures(sidecar, "--profile=build")
    assert any("carries no toolchain block" in p for p in problems), problems


@pytest.mark.parametrize("missing", ["builder", "arm64_emulation", "host"])
def test_a_missing_substructure_is_refused(tmp_path: Path, missing: str):
    block = double.toolchain()
    del block[missing]
    problems = qualified(tmp_path, block)
    assert any(f"no {missing} block" in p for p in problems), problems


def test_a_pre_d_sidecar_is_historical_not_corrupt(tmp_path: Path):
    """L. An artifact built before the toolchain was recorded is missing that
    evidence, not damaged by its absence — and nothing rewrites it."""
    sidecar = double.sidecar(tmp_path / "a.build.json", block=None, schema=None)
    before = sidecar.read_bytes()
    result = rows(sidecar, "--profile=build")
    assert not [r for r in result if r[0] == "FAIL"]
    assert any(r[0] == "INFO" and "pre-D3.6.2D" in r[2] for r in result)
    assert sidecar.read_bytes() == before


def test_qualification_does_not_ask_the_original_host_to_still_exist(tmp_path: Path):
    """M. The distinction the whole qualifier turns on.

    The evidence names a kernel, a daemon and a boot that are not this
    machine's and never were. Qualifying the artifact must still succeed:
    its subject is the image, not the workshop it came out of."""
    evidence = dict(double.HOST_EVIDENCE,
                    kernel_release="4.4.0-ancient", boot_id=BOOT_B)
    block = double.toolchain(host=double.host_block(evidence=evidence),
                             emulation=double.emulation_block(boot_id=BOOT_B))
    assert not qualified(tmp_path, block)


# ══ The --native dispatch says what it cannot claim ════════════

def test_a_native_build_records_neither_builder_nor_host(tmp_path: Path):
    block = double.native_toolchain()
    assert block["builder"] is None and block["host"] is None
    assert not qualified(tmp_path, block)
    result = rows(double.sidecar(tmp_path / "n.build.json", block=block),
                  "--profile=build")
    assert any(r[0] == "INFO" and "--native" in r[2] for r in result)


def test_a_native_build_still_records_the_verified_emulator(tmp_path: Path):
    block = double.native_toolchain()
    assert block["arm64_emulation"]["verified"]["qemu_sha256"] == PINNED_BINFMT["qemu_sha256"]


# ══ Privacy ════════════════════════════════════════════════════
# Build evidence is read by somebody who did not run the build, and may
# become public. What it must never carry is the machine that produced it.
#
# That is a property of a BOUNDARY, and these tests state it as one: a
# synthetic sentinel is pushed IN through an input a production gate really
# populates, and the assertion is that it did not come out the far side.
#
# The obvious alternative — read this machine's USER, hostname or machine-id
# and grep the rendered block for it — states something else, and states it
# badly. It is a fact about the account pytest happens to run under, so it
# holds or fails for reasons that have nothing to do with the model: on a
# GitHub runner the account is called `runner`, and the substring assertion
# then fires on `privileged-runner`, which is a dispatch MODE out of
# evidence.py's own DISPATCHES and nobody's name. Worse, it was asserted
# against a block this file had hand-built, so it could only ever have caught
# a leak the DOUBLE committed. The sentinels below cannot collide with the
# model's vocabulary, and they are carried through the real gates.

PRIVATE_USER = "ng-private-user-6f41c2"
PRIVATE_HOST = "ng-private-host-6f41c2"
PRIVATE_HOME = f"/home/{PRIVATE_USER}"
PRIVATE_CHECKOUT = f"{PRIVATE_HOME}/private-nodegarden-checkout"
PRIVATE_DOCKER_ROOT = f"/private/docker/{PRIVATE_USER}"
PRIVATE_MACHINE_ID = "6f41c2ab" * 4
PRIVATE_IP = "203.0.113.47"
PRIVATE_MAC = "02:6f:41:c2:00:17"

SENTINELS = (PRIVATE_USER, PRIVATE_HOST, PRIVATE_HOME, PRIVATE_CHECKOUT,
             PRIVATE_DOCKER_ROOT, PRIVATE_MACHINE_ID, PRIVATE_IP, PRIVATE_MAC)

# Keys that would be an identity or a location whatever they held. Matched on
# the whole key, so the model's own vocabulary is untouched: `qemu_path` is an
# authority's path, `host_architecture` and `host` name a role, and none of
# them is a name for a person or a filesystem.
PRIVATE_KEY = re.compile(
    r"^(.*_)?(user|username|login|owner|account|uid|gid|home|home_directory|"
    r"hostname|machine_id|docker_root_dir|checkout|repository|repo_root|"
    r"workspace|ip_address|mac_address)$", re.I)


def leaves(node, path: str = "$"):
    """Every (key path, scalar) pair in a document."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from leaves(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from leaves(value, f"{path}[{index}]")
    else:
        yield path, node


def leaked(document) -> list[str]:
    """Every sentinel that survived into a rendered document."""
    body = document if isinstance(document, str) else json.dumps(document)
    return [sentinel for sentinel in SENTINELS if sentinel in body]


def _constant(name: str):
    """A module-level constant of evidence.py, read from its syntax.

    The allowlist is production's, so a field added to it shows up here as a
    field this suite has to justify rather than as nothing at all."""
    tree = ast.parse(EVIDENCE_PY.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"evidence.py defines no {name}")


@pytest.fixture
def real_shaped_block() -> str:
    """A block whose observational half is filled from THIS machine.

    Deliberately hostile to the property: if the model let a host value
    through, this is where it would show up."""
    uname = os.uname()
    evidence = dict(double.HOST_EVIDENCE,
                    kernel_release=uname.release, kernel_version=uname.version,
                    host_architecture=uname.machine)
    return json.dumps(double.toolchain(host=double.host_block(evidence=evidence)))


# ── The gates, driven for real ─────────────────────────────────

def _records(tmp_path: Path, **preflight) -> dict[str, Path]:
    """One record from each of the three production gates.

    A privacy claim about the block is worth making only against a block the
    model assembled, so all three are produced by running A1's, B's and C's
    real entry points against their doubles."""
    builder = tmp_path / "builder.json"
    docker = Docker(tmp_path / "builder-gate")
    docker.stage()
    env = dict(os.environ)
    env.update(docker.env)
    proc = subprocess.run([sys.executable, str(BUILDER_PY), "verify", "--quiet",
                           f"--record={builder}"],
                          text=True, capture_output=True, timeout=120, env=env)
    assert proc.returncode == 0, proc.stderr

    emulation = tmp_path / "emulation.json"
    host = prepared_host(tmp_path / "binfmt-gate")
    env = dict(os.environ)
    env.update(host.env)
    proc = subprocess.run([sys.executable, str(BINFMT_PY), "verify-host", "--quiet",
                           f"--record={emulation}"],
                          text=True, capture_output=True, timeout=120, env=env)
    assert proc.returncode == 0, proc.stderr

    contract = tmp_path / "host.json"
    proc = _preflight(tmp_path / "host-gate", contract, **preflight)
    assert proc.returncode == 0, proc.stderr
    return {"builder": builder, "emulation": emulation, "host": contract}


def _assembled(tmp_path: Path, records: dict[str, Path]) -> dict:
    out = tmp_path / "toolchain.json"
    proc = evidence_cli("assemble", "--dispatch=privileged-runner",
                        *(f"--{gate}={path}" for gate, path in records.items()),
                        f"--out={out}")
    assert proc.returncode == 0, proc.stderr
    return json.loads(out.read_text())


# ── Sentinels through the boundary ─────────────────────────────

def test_the_host_gate_drops_the_private_values_it_observed(tmp_path: Path):
    """docker_root_dir and the probe's detail are observed, and then dropped.

    Both are real observations. host.py collects the daemon's root directory
    because the contract's storage checks are about it, and the probe reports
    the directory it ran in. Both are also somebody's filesystem, so the
    allowlist and the check narrowing in evidence.py drop them.

    The raw result is asserted first, and that half is the point: a filter
    with nothing to drop would pass this test while doing nothing."""
    record = tmp_path / "host.json"
    proc = _preflight(tmp_path, record, "--json",
                      info=docker_info(DockerRootDir=PRIVATE_DOCKER_ROOT),
                      probe=probe_output().replace(
                          "ok synthetic", f"ok probed under {PRIVATE_CHECKOUT}"))
    assert proc.returncode == 0, proc.stderr

    result = json.loads(proc.stdout)
    assert result["evidence"]["docker_root_dir"] == PRIVATE_DOCKER_ROOT
    assert any(PRIVATE_CHECKOUT in (c.get("detail") or "")
               for c in result["checks"]), result["checks"]

    assert leaked(record.read_text()) == [], leaked(record.read_text())


def test_no_private_host_value_survives_into_the_assembled_block(tmp_path: Path):
    """End to end: the three gates run, and the block they assemble is clean."""
    block = _assembled(tmp_path, _records(
        tmp_path,
        info=docker_info(DockerRootDir=PRIVATE_DOCKER_ROOT),
        probe=probe_output().replace(
            "ok synthetic", f"ok probed under {PRIVATE_CHECKOUT}")))
    assert leaked(block) == [], leaked(block)
    assert block["host"]["result"] == "pass"
    # Asserted against what the model assembled, not against the double: a
    # key the double never had is exactly the leak a hand-built fixture is
    # blind to.
    named = [path for path, _ in leaves(block)
             if PRIVATE_KEY.match(path.rsplit(".", 1)[-1])]
    assert named == [], named
    assert set(block["host"]["evidence"]) <= set(_constant("HOST_EVIDENCE"))


def test_a_record_cannot_widen_the_block_by_carrying_more(tmp_path: Path):
    """The second filter, and an independent one.

    build_block names the fields it copies out of each record. A record that
    carries more — hand-written, or written by some later gate that learned to
    record the operator — cannot put them in the block by supplying them.

    What this does NOT reach is the per-check detail. build_block copies the
    record's `checks` through as they stand, because narrowing them is
    host_record's job and it does it at the moment the gate's result becomes a
    record: a real record has id, kind, required and status and no fourth
    field. That boundary is the one asserted above, through the real gate,
    which is where it exists. Restating it here would be asserting it of a
    document production never writes."""
    records = _records(tmp_path)

    document = json.loads(records["host"].read_text())
    assert {k for c in document["checks"] for k in c} == {
        "id", "kind", "required", "status"}
    document["evidence"].update(username=PRIVATE_USER, hostname=PRIVATE_HOST,
                                home_directory=PRIVATE_HOME,
                                docker_root_dir=PRIVATE_DOCKER_ROOT,
                                ip_address=PRIVATE_IP, mac_address=PRIVATE_MAC)
    document["operator"] = {"login": PRIVATE_USER, "checkout": PRIVATE_CHECKOUT}
    records["host"].write_text(json.dumps(document))

    document = json.loads(records["emulation"].read_text())
    document["setup_evidence"].update(machine_id=PRIVATE_MACHINE_ID,
                                      setup_user=PRIVATE_USER,
                                      setup_home=PRIVATE_HOME)
    records["emulation"].write_text(json.dumps(document))

    document = json.loads(records["builder"].read_text())
    document["build_host"] = {"hostname": PRIVATE_HOST, "user": PRIVATE_USER}
    records["builder"].write_text(json.dumps(document))

    block = _assembled(tmp_path, records)
    assert leaked(block) == [], leaked(block)


# ── The shape of what is published ─────────────────────────────

def test_no_field_of_the_block_names_an_identity_or_a_location(
        real_shaped_block: str):
    named = [path for path, _ in leaves(json.loads(real_shaped_block))
             if PRIVATE_KEY.match(path.rsplit(".", 1)[-1])]
    assert named == [], named


def test_the_published_host_observations_are_an_allowlist(real_shaped_block: str):
    """The block cannot publish a host field production did not name.

    Read out of evidence.py rather than restated, so a field added to the
    allowlist arrives here as something to justify."""
    allowed = set(_constant("HOST_EVIDENCE"))
    published = set(json.loads(real_shaped_block)["host"]["evidence"])
    assert published <= allowed, published - allowed
    assert not [name for name in allowed if PRIVATE_KEY.match(name)]


def test_no_ip_or_mac_addresses_reach_the_block(real_shaped_block: str):
    assert not re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", real_shaped_block)
    assert not re.findall(r"\b(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\b",
                          real_shaped_block)


def test_the_only_absolute_path_is_part_of_an_authority(real_shaped_block: str):
    """The pinned QEMU path is inside the pinned OCI object and in the pin.

    Anything else absolute would be the build host's filesystem layout."""
    paths = set(re.findall(r'"(/[^"]*)"', real_shaped_block))
    assert paths == {"/usr/bin/qemu-aarch64"}, paths


def test_the_authority_is_named_by_document_not_by_path(tmp_path: Path):
    for section in ("builder", "arm64_emulation", "host"):
        document = double.toolchain()[section]["authority"]["document"]
        assert "/" not in document, document
    block = double.toolchain()
    block["builder"]["authority"]["document"] = str(double.BUILDER_PIN)
    problems = qualified(tmp_path, block)
    assert any("is a path" in p for p in problems), problems


def test_the_docker_root_directory_is_not_recorded():
    """An absolute path on the build host, and not provenance about anything."""
    assert "docker_root_dir" not in json.dumps(double.toolchain())
    assert "docker_root_dir" not in _constant("HOST_EVIDENCE")


# ══ Evidence generation changes nothing ════════════════════════

def _imported_modules(path: Path) -> set[str]:
    """Every module the file imports, read from the syntax rather than the prose.

    Grepping the text would match the comments, which necessarily discuss the
    things this file must not do."""
    tree = ast.parse(path.read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    return names


def _called_names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    called: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        target = node.func
        if isinstance(target, ast.Attribute):
            called.add(target.attr)
        elif isinstance(target, ast.Name):
            called.add(target.id)
    return called


def test_the_evidence_model_cannot_repair_or_acquire_anything():
    """N. SETUP mutates, PREFLIGHT probes, BUILD consumes, EVIDENCE records.

    A file that could register a handler or fetch a builder while describing
    the toolchain would be describing something it had just changed. It has no
    way to: it imports nothing that can start a process."""
    imported = _imported_modules(EVIDENCE_PY)
    assert not imported & {"subprocess", "shutil", "socket", "tempfile",
                           "multiprocessing", "ctypes"}, imported
    assert "os" not in imported
    assert not _called_names(EVIDENCE_PY) & {
        "system", "popen", "Popen", "run", "check_output", "spawn", "execv"}


def test_the_evidence_model_reads_nothing_from_the_live_host():
    """Its inputs are records other files wrote, and the checked-in authorities."""
    assert not _called_names(EVIDENCE_PY) & {"uname", "gethostname", "getuid",
                                             "getlogin", "expanduser"}
    code = "\n".join(
        line for line in EVIDENCE_PY.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#"))
    for forbidden in ("/proc/", "/sys/", "os.environ"):
        assert forbidden not in code, forbidden


# ══ Canonical, and never dependent on a clock ══════════════════

# D3.6.3: a sidecar section names the canonical input manifest the build
# froze, so the renderer requires the binding. These are the arguments a real
# build passes; the suite that tests the BINDING lives in
# test_appliance_input_manifest.py.
BINDING = (f"--inputs-document={double.INPUTS_DOCUMENT}",
           f"--inputs-sha256={double.INPUTS_SHA256}")


def test_the_block_renders_identically_every_time(tmp_path: Path):
    record = double.write(tmp_path / "toolchain.json")
    first = evidence_cli("block", f"--record={record}", *BINDING)
    second = evidence_cli("block", f"--record={record}", *BINDING)
    assert first.returncode == 0, first.stderr
    assert first.stdout == second.stdout
    assert first.stdout.splitlines()[0].strip().startswith('"schema"')


def test_the_rendered_block_splices_into_a_sidecar_as_valid_json(tmp_path: Path):
    """The renderer's output is spliced by printf; it must survive that."""
    record = double.write(tmp_path / "toolchain.json")
    body = evidence_cli("block", f"--record={record}", *BINDING).stdout.rstrip("\n")
    document = json.loads('{\n  "classification": "X",\n' + body + "\n}\n")
    assert document["schema"] == EVIDENCE_SCHEMA
    assert document["toolchain"]["dispatch"] == "privileged-runner"


def test_no_timestamp_is_an_acceptance_input(tmp_path: Path):
    """A rebuild whose clocks differ is the same build. That is A2's lesson."""
    emulation = double.emulation_block()
    emulation["evidence"]["setup_utc"] = "1999-12-31T23:59:59Z"
    assert not qualified(tmp_path, double.toolchain(emulation=emulation))
    emulation["evidence"]["setup_utc"] = None
    assert not qualified(tmp_path, double.toolchain(emulation=emulation))


# ══ The writer refuses to ship an artifact without a passport ══

def test_the_evidence_writer_refuses_without_captured_evidence(tmp_path: Path):
    """O. Reaching the writer with nothing captured means the gates were
    skipped, so there is no honest sidecar to write."""
    proc = evidence_cli("block", f"--record={tmp_path / 'nothing.json'}", *BINDING)
    assert proc.returncode == 1
    assert "no toolchain evidence" in proc.stderr


def test_the_writer_refuses_evidence_that_does_not_hold_together(tmp_path: Path):
    record = double.write(tmp_path / "toolchain.json",
                          double.toolchain(host=double.host_block(result="fail")))
    proc = evidence_cli("block", f"--record={record}", *BINDING)
    assert proc.returncode == 1
    assert "incomplete" in proc.stderr


# ══ Production wiring ══════════════════════════════════════════

def test_the_build_captures_all_three_gates_before_it_dispatches():
    """P. One preflight, one verification each, and the record is what they
    wrote on the way past — never a second run to manufacture evidence."""
    source = BUILD_SCRIPT.read_text()
    dispatch = source.split("dispatch_to_runner()")[1].split("\n}\n")[0]
    assert "appliance_builder_prepare \"${TOOLCHAIN_DIR}/builder.json\"" in dispatch
    assert 'appliance_host_preflight build "$runner_handle" "${TOOLCHAIN_DIR}/host.json"' \
        in dispatch
    assert 'appliance_binfmt_prepare_runner_args "${TOOLCHAIN_DIR}/emulation.json"' \
        in dispatch
    assert "capture_toolchain_evidence privileged-runner" in dispatch
    assert dispatch.count("appliance_host_preflight") == 1
    assert dispatch.count("appliance_builder_prepare") == 1


def test_the_captured_evidence_reaches_the_runner():
    source = BUILD_SCRIPT.read_text()
    assert "-e \"NG_APPLIANCE_TOOLCHAIN_EVIDENCE=${TOOLCHAIN_EVIDENCE}\"" in source


def test_a_runner_started_without_evidence_refuses_to_build():
    source = BUILD_SCRIPT.read_text()
    assert "without the toolchain evidence its build must carry" in source


def test_the_evidence_writer_is_wired_into_the_sidecar():
    source = STAGES.read_text()
    writer = source.split("stage_write_evidence()")[1]
    assert "$APPLIANCE_EVIDENCE_PY" in writer
    assert "NG_APPLIANCE_TOOLCHAIN_EVIDENCE" in writer


def test_the_qualifier_validates_the_evidence_structurally():
    source = QUALIFY_SCRIPT.read_text()
    assert "builder/evidence.py\" qualify" in source
    assert "--artifact-sha256=" in source
    # And does not ask the original host to still exist.
    assert "setup-builder-host" not in source.split("D3.6.2D")[1].split("else")[0]


def test_capturing_evidence_never_repairs_the_host():
    """The four things a build is never allowed to do to its own substrate."""
    source = BUILD_SCRIPT.read_text()
    capture = source.split("capture_toolchain_evidence() {")[1].split("\n}\n")[0]
    for forbidden in ("register", "docker build", "docker pull", "apt-get",
                      "setup-builder-host.sh"):
        assert forbidden not in capture, forbidden
