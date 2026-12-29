"""The machine an Appliance is allowed to be transformed by.

D3.6.2A froze the container the build runs IN. D3.6.2B froze the emulator it
runs THROUGH. D3.6.2C is the third input nobody had written down: the HOST.

The property under test is that "which machines may build a NodeGarden
Appliance" is a checkable contract rather than a paragraph of prerequisites,
and that it is expressed as CAPABILITY wherever a capability can be
demonstrated:

    the contract is checked in and describes requirements, not this laptop
        → an unsuitable host is refused BEFORE anything is mutated
            → the refusal names the property, and repairs nothing
                → and a version number, by itself, refuses nothing

That last link is the one with teeth. A kernel or Docker update must not
quietly invalidate a frozen builder generation, so this suite asserts that
evidence-only drift — a wildly different engine version, a kernel from
another era — changes no verdict at all, while a capability that stopped
working changes it completely.

HOW THE HOST IS SUPPLIED

Every host property production reads is injected: `docker info`, `docker
version`, the probe container's output, the binfmt table, the setup record
and the boot id. None of it is read off the machine running the tests.

That is not convenience. The D3.6.2B pass ended with three dispatch tests
that were green on a prepared developer laptop and red on every clean runner
— a fact about the machine wearing the name of a fact about the code. A
contract about hosts is the easiest possible place to make that mistake
twice, so the doubles come first here and the real substrate appears in
exactly one test, which skips when it is not there.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from appliance_binfmt_double import Host as BinfmtHost, prepared_host
from appliance_host_double import (
    CONTRACT,
    CONTRACT_DOC,
    FAKE_DOCKER_HOST_BRANCHES,
    FAKE_DOCKER_PROBE_BRANCH,
    HOST_PY,
    PROBE_CHECKS,
    SCHEMA,
    docker_info,
    docker_version,
    probe_output,
    seed,
)


REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
BUILDER_DIR = APPLIANCE / "builder"
PROBE_SH = BUILDER_DIR / "host-probe.sh"
HOST_SH = BUILDER_DIR / "host.sh"
PREFLIGHT = APPLIANCE / "preflight-builder-host.sh"

PROFILES = ("build", "qualify", "acquire")

# The profile each production entry point runs, as the audit assigned it. A
# second statement of the mapping, on purpose: changing which capabilities an
# operation demands has to be a deliberate edit in two places.
ENTRY_POINT_PROFILES = {
    "build-appliance-image.sh": "build",
    "deps/prove-offline-install.sh": "build",
    "qualify-appliance-image.sh": "qualify",
    "acquire-appliance-dependencies.sh": "acquire",
}


# ══ The backend, imported as a module ══════════════════════════
# Its pure functions are the refusal cases' cheapest and most exact route:
# "a daemon reporting this" is a better fixture than a machine broken in that
# particular way.

def _load_backend():
    spec = importlib.util.spec_from_file_location("appliance_host_backend", HOST_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


host = _load_backend()


# ══ A fake Docker CLI ══════════════════════════════════════════
# Only what the host contract is allowed to ask for. `build` and `pull` land
# in the refusal at the bottom, so every test here that merely runs
# production code is also, silently, an assertion that it reached neither.

FAKE_DOCKER = r'''#!/usr/bin/env python3
import json, os, pathlib, sys

state = pathlib.Path(os.environ["NG_FAKE_DOCKER_STATE"])
argv = sys.argv[1:]
with (state / "log").open("a") as fh:
    fh.write(" ".join(argv) + "\n")
cmd = argv[0] if argv else ""

# HOST_CONTRACT_BRANCHES

if cmd == "run":
# HOST_CONTRACT_PROBE
    sys.exit(0)

if cmd == "image" and len(argv) > 1 and argv[1] == "inspect":
    print("Error response from daemon: No such image", file=sys.stderr)
    sys.exit(1)

print("FAKE DOCKER: refusing unexpected subcommand: " + " ".join(argv), file=sys.stderr)
sys.exit(97)
'''.replace("# HOST_CONTRACT_BRANCHES", FAKE_DOCKER_HOST_BRANCHES).replace(
    "# HOST_CONTRACT_PROBE", FAKE_DOCKER_PROBE_BRANCH)

HANDLE = "sha256:" + "a" * 64


class Fake:
    """A synthetic host: a Docker CLI, its answers, and a binfmt substrate."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.state = tmp / "docker-state"
        self.state.mkdir(parents=True)
        (self.state / "log").write_text("")
        self.bin_dir = tmp / "bin"
        self.bin_dir.mkdir()
        self.docker = self.bin_dir / "docker"
        self.docker.write_text(FAKE_DOCKER)
        self.docker.chmod(0o755)
        self.binfmt: BinfmtHost = prepared_host(tmp / "binfmt-host")
        seed(self.state)

    def host(self, **kw) -> None:
        seed(self.state, **kw)

    @property
    def env(self) -> dict:
        env = dict(os.environ)
        env.update({
            "NG_APPLIANCE_DOCKER": str(self.docker),
            "NG_FAKE_DOCKER_STATE": str(self.state),
            "PATH": f"{self.bin_dir}{os.pathsep}{os.environ['PATH']}",
        })
        env.update(self.binfmt.env)
        return env

    @property
    def log(self) -> list[str]:
        return [ln for ln in (self.state / "log").read_text().splitlines() if ln]

    def verbs(self) -> list[str]:
        return [ln.split()[0] for ln in self.log if ln.split()]

    def check(self, *args: str, builder: str | None = HANDLE, **env):
        run_env = self.env
        run_env.update(env)
        argv = ["check", *args]
        if builder:
            argv.append(f"--builder={builder}")
        return subprocess.run(
            [sys.executable, str(HOST_PY), *argv],
            text=True, capture_output=True, timeout=120, env=run_env,
        )

    def result(self, *args: str, **kw) -> dict:
        proc = self.check("--json", *args, **kw)
        assert proc.stdout, f"no JSON result:\n{proc.stderr}"
        return json.loads(proc.stdout)


@pytest.fixture
def fake(tmp_path: Path) -> Fake:
    return Fake(tmp_path)


def status(result: dict, check: str) -> str:
    for row in result["checks"]:
        if row["id"] == check:
            return row["status"]
    return "absent"


def detail(result: dict, check: str) -> str:
    for row in result["checks"]:
        if row["id"] == check:
            return row["detail"]
    return ""


# ══ The contract itself ════════════════════════════════════════

def test_the_contract_is_checked_in_and_self_consistent():
    assert CONTRACT_DOC["schema"] == SCHEMA
    described = set(CONTRACT_DOC["checks"])
    for name, ids in CONTRACT_DOC["profiles"].items():
        assert ids, f"profile {name} requires nothing"
        assert set(ids) <= described, f"profile {name} names undescribed checks"
        assert len(ids) == len(set(ids)), f"profile {name} repeats a check"
    for check_id, check in CONTRACT_DOC["checks"].items():
        assert check["kind"] in ("host", "probe", "binfmt"), check_id
        assert check["label"] and check["requirement"]
        # Provenance: every capability names the production code that spends
        # it, so a requirement nobody consumes cannot quietly survive.
        assert check["consumers"], f"{check_id} names no production consumer"


def test_the_contract_describes_requirements_not_this_laptop():
    """No version is authority, and the known-good host is marked as evidence.

    The rule the whole boundary rests on: a kernel or Docker update does not
    create a new builder generation. If a version number ever moves into the
    authority sections, an ordinary apt upgrade starts refusing builds that
    the machine can still perform perfectly well."""
    assert CONTRACT_DOC["docker"]["minimum_engine_version"] is None
    assert CONTRACT_DOC["docker"]["minimum_api_version"] is None
    authority = json.dumps({k: v for k, v in CONTRACT_DOC.items() if k != "evidence"})
    for leak in ("kernel_release", "6.8.0", "29.1.3", "containerd", "runc",
                 "Mint", "storage_driver"):
        assert leak not in authority, f"{leak!r} is evidence, not authority"
    observed = CONTRACT_DOC["evidence"]["observed_on"]
    assert "NONE of these values is a requirement" in observed["note"]


def test_the_platform_constraint_is_explicit():
    platform = CONTRACT_DOC["platform"]
    assert platform["os"] == ["linux"]
    assert set(platform["architecture"]) == {"x86_64", "amd64"}


def test_an_unknown_contract_schema_is_refused(fake: Fake, tmp_path: Path):
    other = tmp_path / "v2.json"
    other.write_text(json.dumps({**CONTRACT_DOC, "schema": "nodegarden/x/v2"}))
    proc = fake.check(f"--contract={other}")
    assert proc.returncode != 0
    assert "Unknown host-contract schema" in proc.stderr


def test_a_required_check_nothing_implements_is_refused(fake: Fake, tmp_path: Path):
    """A capability nothing evaluates would be reported as satisfied."""
    doc = json.loads(json.dumps(CONTRACT_DOC))
    doc["profiles"]["build"].append("time_travel")
    doc["checks"]["time_travel"] = {
        "kind": "host", "label": "time travel", "requirement": "?", "consumers": ["?"]}
    other = tmp_path / "extra.json"
    other.write_text(json.dumps(doc))
    proc = fake.check(f"--contract={other}")
    assert proc.returncode != 0
    assert "cannot perform" in proc.stderr and "time_travel" in proc.stderr


def test_a_profile_naming_an_undescribed_check_is_refused(fake: Fake, tmp_path: Path):
    doc = json.loads(json.dumps(CONTRACT_DOC))
    del doc["checks"]["vfat"]
    other = tmp_path / "missing.json"
    other.write_text(json.dumps(doc))
    proc = fake.check(f"--contract={other}")
    assert proc.returncode != 0
    assert "does not describe" in proc.stderr


def test_an_unknown_profile_is_refused(fake: Fake):
    proc = fake.check("--profile=nonsense")
    assert proc.returncode != 0
    assert "Unknown host-contract profile" in proc.stderr


# ══ Profiles do not over-require ═══════════════════════════════

def test_the_profiles_differ_exactly_where_the_operations_differ():
    build = set(CONTRACT_DOC["profiles"]["build"])
    qualify = set(CONTRACT_DOC["profiles"]["qualify"])
    acquire = set(CONTRACT_DOC["profiles"]["acquire"])

    # Qualification starts nothing, so it needs no network namespace.
    assert build - qualify == {"network_namespace"}
    # Acquisition mounts only the ext4 root of the base image.
    assert build - acquire == {"network_namespace", "vfat"}
    # Every operation runs the image's own ARM64 userspace at some point.
    for profile in PROFILES:
        assert "arm64_binfmt" in CONTRACT_DOC["profiles"][profile]


def test_the_netns_requirement_is_what_production_actually_does():
    """Not symmetry: the build's package transaction really is unshared."""
    stages = (APPLIANCE / "stages.sh").read_text()
    assert "unshare --net --" in stages
    prove = (APPLIANCE / "deps" / "prove-offline-install.sh").read_text()
    assert "network namespace" in prove.lower()
    # And the operation that does NOT do it does not ask for it.
    acquire = (APPLIANCE / "acquire-appliance-dependencies.sh").read_text()
    assert "unshare" not in acquire


def test_the_qualifier_requirement_for_arm64_is_what_production_actually_does():
    """Qualification needs ARM64 emulation because it EXECUTES the image.

    Level 2 answers its questions by running the image's own aarch64 dpkg,
    docker and systemctl through a chroot. On a host that cannot emulate
    ARM64 those do not merely fail to be checked — they fail, and the image
    is reported as defective when the machine is. So the qualify profile
    requires D3.6.2B, and that is empirical rather than conceptual."""
    qualifier = (APPLIANCE / "qualify-appliance-image.sh").read_text()
    assert "in_chroot /usr/bin/dpkg --print-architecture" in qualifier
    assert "in_chroot /usr/bin/docker --version" in qualifier
    assert "arm64_binfmt" in CONTRACT_DOC["profiles"]["qualify"]


def test_the_acquire_profile_does_not_ask_for_vfat():
    """It never mounts the boot partition, so requiring VFAT would refuse
    hosts that could perform the operation perfectly well."""
    acquire = (APPLIANCE / "acquire-appliance-dependencies.sh").read_text()
    assert "BOOT_PART" not in acquire
    assert "vfat" not in CONTRACT_DOC["profiles"]["acquire"]


# ══ Platform ═══════════════════════════════════════════════════

@pytest.mark.parametrize("system", ["Darwin", "FreeBSD", "Windows"])
def test_a_non_linux_host_is_refused(system: str):
    ok, why = host.evaluate_platform(system, "x86_64", CONTRACT_DOC)
    assert not ok and system in why


@pytest.mark.parametrize("machine", ["aarch64", "arm64", "riscv64", "i686"])
def test_a_non_x86_64_host_is_refused(machine: str):
    """Native ARM64 is not a second authoritative factory path in D3.6.2C."""
    ok, why = host.evaluate_platform("Linux", machine, CONTRACT_DOC)
    assert not ok and machine in why


def test_amd64_and_x86_64_are_the_same_machine():
    assert host.evaluate_platform("Linux", "x86_64", CONTRACT_DOC)[0]
    assert host.evaluate_platform("linux", "amd64", CONTRACT_DOC)[0]


# ══ Docker execution model ═════════════════════════════════════

def test_a_missing_docker_cli_is_refused(fake: Fake, tmp_path: Path):
    proc = fake.check(NG_APPLIANCE_DOCKER=str(tmp_path / "no-such-docker"),
                      PATH="/nonexistent")
    assert proc.returncode != 0
    assert "no Docker CLI on PATH" in proc.stdout


def test_an_unreachable_daemon_is_refused(fake: Fake):
    fake.host(info=False)
    result = fake.result()
    assert result["result"] == "fail"
    assert status(result, "docker_daemon") == "fail"
    assert "did not answer" in detail(result, "docker_daemon")


@pytest.mark.parametrize("field,value", [("OSType", "windows"), ("Architecture", "aarch64")])
def test_a_daemon_of_the_wrong_kind_is_refused(fake: Fake, field: str, value: str):
    fake.host(info=docker_info(**{field: value}))
    assert status(fake.result(), "docker_daemon") == "fail"


def test_a_rootless_daemon_is_refused(fake: Fake):
    """It cannot delegate the host's loop devices, so the probes would fail
    anyway — this makes the refusal say so."""
    fake.host(info=docker_info(SecurityOptions=["name=seccomp,profile=builtin",
                                                "name=rootless"]))
    result = fake.result()
    assert status(result, "docker_execution_model") == "fail"
    assert "rootless" in detail(result, "docker_execution_model")


def test_a_userns_remapped_daemon_is_refused(fake: Fake):
    """Two production semantics break under remapping, and both are silent.

    Docker requires --userns=host before granting --privileged, and the
    builder's artifact handoff chowns to the operator's UID through a bind
    mount, which under remapping lands on a subordinate UID instead."""
    fake.host(info=docker_info(SecurityOptions=["name=apparmor", "name=userns"]))
    result = fake.result()
    assert status(result, "docker_userns") == "fail"
    assert "userns-remap" in detail(result, "docker_userns")
    proc = fake.check()
    assert "ownership" in proc.stderr


def test_the_userns_refusal_names_the_artifact_handoff():
    """The failing semantic is real code, not a rumour about Docker."""
    build = (APPLIANCE / "build-appliance-image.sh").read_text()
    assert "chown -- \"${OUTPUT_UID}:${OUTPUT_GID}\"" in build


# ══ Version drift is not a verdict ═════════════════════════════

def test_evidence_only_drift_changes_nothing(fake: Fake):
    """A kernel and Docker from another era, with every capability intact."""
    fake.host(info=docker_info(
        ServerVersion="99.0.0-rc1", KernelVersion="9.9.9-unheard-of",
        OperatingSystem="Some Other GNU/Linux", Driver="btrfs",
        CgroupVersion="1", ContainerdCommit={"ID": "deadbeef"},
        RuncCommit={"ID": "cafebabe"}),
        version=docker_version(Server={"Version": "99.0.0-rc1",
                                       "ApiVersion": "9.99"}))
    result = fake.result()
    assert result["result"] == "pass", result["checks"]
    assert result["evidence"]["docker_engine_version"] == "99.0.0-rc1"
    assert result["evidence"]["containerd_version"] == "deadbeef"


def test_evidence_is_reported_separately_from_the_contract_result(fake: Fake):
    result = fake.result()
    assert set(result) >= {"schema", "profile", "result", "checks", "evidence"}
    assert all(row["required"] for row in result["checks"])
    # Evidence never appears as a check, and no check appears as evidence.
    assert not set(result["evidence"]) & {row["id"] for row in result["checks"]}


def test_absent_evidence_is_not_a_failure(fake: Fake):
    """Docker 29 reports empty containerd and runc versions. That is fine."""
    fake.host(info=docker_info(ContainerdCommit={"ID": ""}, RuncCommit={"ID": ""}),
              version=False)
    result = fake.result()
    assert result["result"] == "pass"
    assert result["evidence"]["containerd_version"] is None


# ══ The functional probe ═══════════════════════════════════════

@pytest.mark.parametrize("check", PROBE_CHECKS)
def test_each_failed_probe_check_refuses_the_host(fake: Fake, check: str):
    fake.host(probe=probe_output(fail={check: "synthetic failure"}))
    result = fake.result()
    assert result["result"] == "fail"
    assert status(result, check) == "fail"
    assert detail(result, check) == "synthetic failure"
    # And nothing else was blamed for it.
    assert [row["id"] for row in result["checks"] if row["status"] == "fail"] == [check]


@pytest.mark.parametrize("check", PROBE_CHECKS)
def test_a_check_the_probe_never_reported_is_refused(fake: Fake, check: str):
    """A probe that dies mid-way must not have its silence read as consent."""
    fake.host(probe=probe_output(omit=(check,)), probe_exit=1)
    result = fake.result()
    assert status(result, check) == "fail"
    assert "did not report" in detail(result, check)


def test_a_probe_that_produced_nothing_at_all_refuses_every_probe_check(fake: Fake):
    fake.host(probe="", probe_exit=1, probe_stderr="the container exploded")
    result = fake.result()
    for check in CONTRACT_DOC["profiles"]["build"]:
        if check in PROBE_CHECKS:
            assert status(result, check) == "fail"
    assert "exploded" in result["probe_diagnostics"]


def test_the_probe_is_not_run_on_a_host_already_refused(fake: Fake):
    """A refused operation must not have touched the machine.

    The cheap checks are all reads. The probe is the only thing here that
    creates anything, so a host that has already failed one of the reads
    never gets a privileged container started on it."""
    fake.host(info=docker_info(SecurityOptions=["name=rootless"]))
    result = fake.result()
    assert "run" not in fake.verbs(), "a probe container was started anyway"
    assert "not probed" in detail(result, "loop_devices")


def test_an_unprepared_arm64_host_costs_no_container(fake: Fake):
    fake.binfmt.no_handler()
    result = fake.result()
    assert status(result, "arm64_binfmt") == "fail"
    assert "run" not in fake.verbs()


def test_the_probe_runs_the_verified_handle_privileged_and_never_pulls(fake: Fake):
    fake.result()
    runs = [ln for ln in fake.log if ln.startswith("run ")]
    assert len(runs) == 1, runs
    run = runs[0]
    for required in ("--rm", "--privileged", "--pull=never", HANDLE, "host-probe.sh"):
        assert required in run, f"{required} missing from: {run}"


def test_only_the_profile_s_probe_checks_are_asked_for(fake: Fake):
    fake.result("--profile=acquire")
    run = next(ln for ln in fake.log if ln.startswith("run "))
    asked = run.split()[-1].split(",")
    assert "vfat" not in asked and "network_namespace" not in asked
    assert "ext4" in asked and "loop_devices" in asked


# ══ Bind semantics, the half observed from outside ═════════════

def test_the_bind_half_the_container_cannot_prove(tmp_path: Path):
    probe_dir = tmp_path / "probe"
    probe_dir.mkdir()
    uid, gid = os.getuid(), os.getgid()

    ok, why = host._verify_bind_from_host(probe_dir, uid, gid)
    assert not ok and "not visible on the host" in why

    landing = probe_dir / "from-container"
    landing.write_text("something else")
    ok, why = host._verify_bind_from_host(probe_dir, uid, gid)
    assert not ok and "different content" in why

    landing.write_text("nodegarden-appliance-host-contract\n")
    assert host._verify_bind_from_host(probe_dir, uid, gid)[0]

    # The ownership production depends on: the artifact must end up owned by
    # the operator, not by whatever a remapped daemon mapped root to.
    ok, why = host._verify_bind_from_host(probe_dir, uid + 4242, gid)
    assert not ok and "would not own" in why


def test_a_bind_write_that_never_lands_on_the_host_is_refused(fake: Fake):
    fake.host(bind_landing=False)
    result = fake.result()
    assert status(result, "bind_mount") == "fail"
    assert "not visible on the host" in detail(result, "bind_mount")


# ══ ARM64 is D3.6.2B's answer, reported here ═══════════════════

@pytest.mark.parametrize("profile", PROFILES)
def test_a_missing_arm64_handler_refuses_every_profile(fake: Fake, profile: str):
    fake.binfmt.no_handler()
    result = fake.result(f"--profile={profile}")
    assert result["result"] == "fail"
    assert status(result, "arm64_binfmt") == "fail"


def test_a_setup_record_from_a_previous_boot_is_refused(fake: Fake):
    fake.binfmt.boot("11111111-2222-3333-4444-555555555555")
    result = fake.result()
    assert status(result, "arm64_binfmt") == "fail"
    assert "previous boot" in detail(result, "arm64_binfmt")


def test_the_arm64_answer_is_not_reimplemented_here():
    """One question, one implementation. B owns the magic, the mask and F."""
    source = HOST_PY.read_text()
    assert "import binfmt" in source
    assert "binfmt.verify_host()" in source
    for owned in ("7f454c46", "POCF", "handler_magic", "handler_mask", "qemu_bytes"):
        assert owned not in source, f"{owned} belongs to binfmt.py"


def test_the_remedy_is_the_operator_command_not_an_action(fake: Fake):
    fake.binfmt.no_handler()
    proc = fake.check()
    assert "setup-builder-host.sh" in proc.stderr
    assert "--install" not in proc.stderr


# ══ The preflight never becomes setup ══════════════════════════

def test_the_preflight_never_builds_pulls_or_registers(fake: Fake):
    """The fake refuses `build` and `pull` outright, so reaching neither is
    asserted by the run succeeding at all. The registration verbs are named
    explicitly because they are the ones a helpful future edit would add."""
    assert fake.result()["result"] == "pass"
    assert "build" not in fake.verbs()
    assert "pull" not in fake.verbs()
    joined = " ".join(fake.log)
    assert "--install" not in joined and "--uninstall" not in joined


# Patterns that would be an ACTION rather than a mention. Every one of these
# files talks at length about what setup does and what the preflight refuses
# to do, so a bare substring search would flag the explanations; these match
# only a form that would actually perform the thing.
REPAIR_PATTERNS = {
    "registers a binfmt handler": re.compile(r"--(?:un)?install\s+arm64|binfmt_misc"),
    "records a setup state":      re.compile(r"binfmt(?:\.py)?[\s\"']+record"),
    "runs the setup command":     re.compile(
        r"(?:bash|sh|exec|source|subprocess\.\w+\(\[?)[^\n]{0,40}setup-builder-host\.sh"),
    "installs packages":          re.compile(r"apt(?:-get)?\s+install|pip\s+install"),
    "fetches its own toolchain":  re.compile(r"tonistiigi|docker\s+(?:build|pull)"),
}


@pytest.mark.parametrize("path", [HOST_PY, PROBE_SH, HOST_SH, PREFLIGHT])
@pytest.mark.parametrize("what,pattern", sorted(REPAIR_PATTERNS.items()))
def test_no_preflight_file_can_repair_the_host(path: Path, what: str, pattern):
    """Setup mutates, the preflight measures, and neither becomes the other.

    The dynamic proof that it never builds or pulls is above, against a fake
    Docker that refuses both. This is the standing one: no future edit can
    add a repair path to these four files without a test going red."""
    assert not pattern.search(path.read_text()), f"{path.name} {what}"


def test_the_probe_directories_are_removed_on_success(fake: Fake, tmp_path: Path):
    before = set(_probe_dirs())
    assert fake.result()["result"] == "pass"
    assert set(_probe_dirs()) == before


def test_the_probe_directories_are_removed_when_the_probe_fails(fake: Fake):
    before = set(_probe_dirs())
    fake.host(probe="", probe_exit=1)
    assert fake.result()["result"] == "fail"
    assert set(_probe_dirs()) == before


def _probe_dirs() -> list[Path]:
    import tempfile
    root = Path(tempfile.gettempdir())
    return sorted(root.glob("ng-host-probe*"))


# ══ Production integration ═════════════════════════════════════

@pytest.mark.parametrize("name,profile", sorted(ENTRY_POINT_PROFILES.items()))
def test_every_entry_point_checks_the_host_before_it_dispatches(name: str, profile: str):
    source = (APPLIANCE / name).read_text()
    assert "builder/host.sh" in source, f"{name} does not source the contract"
    call = f"appliance_host_preflight {profile}"
    assert call in source, f"{name} does not run the {profile} profile"

    # Before the dispatch, which is the whole point: an unsuitable host must
    # be refused before any Appliance image is mutated.
    assert source.index(call) < source.index("exec docker run"), \
        f"{name} checks the host after dispatching"


@pytest.mark.parametrize("name", sorted(ENTRY_POINT_PROFILES))
def test_no_entry_point_verifies_the_builder_twice(name: str):
    """The probe runs the object the dispatch is about to run, handed in
    rather than resolved again — five seconds of `docker save` per
    invocation, to reach the same answer."""
    source = (APPLIANCE / name).read_text()
    assert "appliance_host_preflight" in source
    for call in ("appliance_host_preflight build", "appliance_host_preflight qualify",
                 "appliance_host_preflight acquire"):
        if call in source:
            assert f'{call} "$RUNNER_HANDLE"' in source or \
                   f'{call} "$runner_handle"' in source, \
                   f"{name} does not pass the verified handle to the preflight"


def test_the_preflight_command_exposes_the_profiles():
    proc = subprocess.run([str(PREFLIGHT), "--profiles"],
                          text=True, capture_output=True, timeout=60)
    assert proc.returncode == 0
    listed = {line.split("\t")[0] for line in proc.stdout.splitlines() if line}
    assert listed == set(PROFILES)


def test_the_preflight_command_prints_the_contract():
    proc = subprocess.run([str(PREFLIGHT), "--contract"],
                          text=True, capture_output=True, timeout=60)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["schema"] == SCHEMA


# ══ The real substrate, where there is one ═════════════════════

def _real_substrate_available() -> bool:
    if shutil.which("docker") is None:
        return False
    env = {k: v for k, v in os.environ.items()
           if k not in ("APPLIANCE_BINFMT_DIR", "NG_APPLIANCE_TOOLCHAIN_DIR",
                        "NG_APPLIANCE_BOOT_ID_FILE", "NG_APPLIANCE_DOCKER")}
    for argv in ([sys.executable, str(BUILDER_DIR / "builder.py"), "verify", "--quiet"],
                 [sys.executable, str(BUILDER_DIR / "binfmt.py"), "verify-host", "--quiet"]):
        if subprocess.run(argv, capture_output=True, timeout=300, env=env).returncode != 0:
            return False
    return True


@pytest.mark.skipif(not _real_substrate_available(),
                    reason="no prepared Appliance builder host on this machine")
def test_the_real_host_satisfies_the_contract_and_leaks_nothing():
    """The one test that touches the machine, and it skips where it cannot.

    A clean CI runner has no pinned builder and no NodeGarden binfmt setup,
    and must not be asked to acquire either. Everything above proves the
    contract's logic without it; this proves the probe really performs what
    it claims, on a host that really can."""
    before = set(_probe_dirs())
    proc = subprocess.run([str(PREFLIGHT), "--json"],
                          text=True, capture_output=True, timeout=600)
    assert proc.returncode == 0, proc.stderr
    result = json.loads(proc.stdout)
    assert result["result"] == "pass"
    assert {row["status"] for row in result["checks"]} == {"pass"}
    assert set(_probe_dirs()) == before

    mounts = subprocess.run(["findmnt", "-rn"], text=True, capture_output=True)
    assert "ng-host-probe" not in mounts.stdout
