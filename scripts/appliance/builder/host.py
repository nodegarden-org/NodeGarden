#!/usr/bin/env python3
"""host.py — what a machine must prove before it may transform an Appliance.

    scripts/appliance/builder/host.py contract
    scripts/appliance/builder/host.py profiles
    scripts/appliance/builder/host.py check [--profile=P] [--json] [--builder=H]

WHAT THIS FILE IS
-----------------
D3.6.2A froze the container the build runs IN. D3.6.2B froze the emulator it
runs THROUGH. This is the third input nobody had written down: the MACHINE.

Until now the answer to "which hosts may build a NodeGarden Appliance" was a
prose list of prerequisites in a document, discovered one failure at a time
— a missing loop device fifteen seconds into a privileged container, a
kernel without VFAT four minutes into a mounted image, a rootless daemon that
could not attach a loop device at all. This makes the answer a checkable
contract, and makes an unsuitable host fail before anything is mutated.

CAPABILITY, NOT VERSION
-----------------------
The contract says what must WORK, not what must be INSTALLED. There is no
minimum kernel and no minimum Docker, because everything version-sensitive
that production asks of Docker is exercised here for real: the probe
container is started with the same --privileged, --pull=never, --rm and -v
that the build uses, so a CLI or daemon that cannot honour them fails a
probe rather than a version comparison.

That has a consequence worth stating plainly, because it is the maintenance
model this whole boundary is built around:

    A KERNEL OR DOCKER UPDATE DOES NOT CREATE A NEW BUILDER GENERATION.

The frozen inputs are the builder OCI, the emulator and the target package
closure. The host is not one of them. After an update or a reboot, the
operator runs setup-builder-host.sh and this preflight, and if the
capabilities still hold, the same frozen factory generation is still
acceptable. Version drift by itself blocks nothing; a capability that stopped
working blocks everything.

Kernel release, Docker engine and API versions, containerd, runc, the storage
driver and the cgroup mode are all collected and reported. Every one of them
is EVIDENCE. None of them is compared against anything.

WHAT THIS FILE DELIBERATELY CANNOT DO
-------------------------------------
Repair. It does not install packages, edit daemon configuration, load kernel
modules, register binfmt handlers, mount anything permanent, pull an image or
build one. It checks, it reports, and it refuses. Preparing a host is an
explicit operator act and lives in exactly one file:

    scripts/appliance/setup-builder-host.sh

The one thing this file DOES create is temporary and pass-owned: two
directories and one container, used to perform the operations that cannot be
proven from configuration strings, released whether the probe succeeds or
fails. See host-probe.sh.

THE ARM64 CHECK IS NOT REIMPLEMENTED HERE
-----------------------------------------
D3.6.2B owns the pinned binfmt object, the QEMU digest, the boot_id binding,
flag F, the magic and the mask. This file imports its verifier and reports
the answer as one line of the host contract. A second implementation of that
question would be a second answer waiting to disagree with the first.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import binfmt  # noqa: E402  same directory, imported for its verifier
import builder  # noqa: E402  same directory, imported for the A1 gate

CONTRACT_DEFAULT = Path(__file__).resolve().parent / "appliance-host-contract.json"
PROBE_SCRIPT = Path(__file__).resolve().parent / "host-probe.sh"
REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA = "nodegarden/appliance-builder-host/v1"
DEFAULT_PROFILE = "build"

# Every check id this file can actually answer. A contract naming anything
# else is refused rather than silently skipped: a required capability that
# nothing evaluates would be reported as satisfied, which is the one failure
# mode a contract must not have.
HOST_CHECKS = ("platform", "docker_daemon", "docker_execution_model", "docker_userns")
PROBE_CHECKS = ("privileged", "bind_mount", "loop_devices", "partition_scan",
                "ext4", "vfat", "network_namespace")
BINFMT_CHECKS = ("arm64_binfmt",)
IMPLEMENTED = HOST_CHECKS + PROBE_CHECKS + BINFMT_CHECKS

SETUP_HINT = ("Prepare the host once per boot, explicitly:\n"
              "      ./scripts/appliance/setup-builder-host.sh")

# What to tell an operator whose host fails. Deliberately a direction, never
# a command this file could have run itself.
REMEDIES = {
    "platform":
        "The official Appliance factory substrate is x86-64 Linux emulating\n"
        "  ARM64. Build on such a host; native ARM64 is not a second\n"
        "  authoritative path.",
    "docker_daemon":
        "Install Docker and start the daemon, or add your user to the docker\n"
        "  group so it answers without sudo.",
    "docker_execution_model":
        "Use a rootful Docker daemon. The builder attaches host loop devices\n"
        "  and mounts filesystems through them, which a rootless daemon\n"
        "  cannot delegate.",
    "docker_userns":
        "Disable userns-remap for this daemon, or use a daemon that does not\n"
        "  have it. The builder needs host-equivalent ownership and device\n"
        "  semantics: it hands the finished artifact to your UID through a\n"
        "  bind mount, and Docker requires --userns=host before it will grant\n"
        "  --privileged under a remapped daemon.",
    "privileged":
        "The daemon must be able to grant a privileged container full\n"
        "  capabilities. Check for a restrictive seccomp or AppArmor policy,\n"
        "  or a runtime that caps them.",
    "bind_mount":
        "Bind mounts must round-trip in both directions and preserve the\n"
        "  ownership the container sets. Check for a userns-remapped daemon,\n"
        "  a remote Docker context, or SELinux labelling on the probe path.",
    "loop_devices":
        "The kernel needs the loop driver and free loop devices. Check\n"
        "  'losetup -a' for a previous build that did not clean up, and that\n"
        "  /dev/loop-control reaches the container.",
    "partition_scan":
        "The kernel must publish partitions for a loop device attached with\n"
        "  --partscan. Without it the builder cannot address the Raspberry Pi\n"
        "  image's boot and root partitions at all.",
    "ext4": "The kernel needs ext4 support, and the daemon must allow mounting it\n"
            "  inside a privileged container.",
    "vfat": "The kernel needs VFAT support (CONFIG_VFAT_FS), which some minimal\n"
            "  kernels omit. The Raspberry Pi boot partition is VFAT.",
    "network_namespace":
        "The frozen package transaction runs under 'unshare --net'. The kernel\n"
        "  must allow creating a network namespace inside the builder.",
    "arm64_binfmt": SETUP_HINT,
}


class HostError(Exception):
    """A preflight failure with an operator-facing explanation.

    Same three-part shape as the shell's app_fail and as builder.py's and
    binfmt.py's errors — what happened, why it matters, what to do — because
    all four report to the same developer through the same tooling."""

    def __init__(self, what: str, why: str = "", fix: str = ""):
        super().__init__(what)
        self.what, self.why, self.fix = what, why, fix


# ══ The contract ═══════════════════════════════════════════════

def load_contract(path: Path | None = None) -> dict:
    """Read the contract and refuse anything this file cannot honestly answer.

    Two refusals matter here and both are fail-closed. An unknown schema is
    refused because a v2 contract may mean something different by the same
    words. An unknown check id is refused because a requirement nothing
    evaluates would be reported as met."""
    path = path or Path(os.environ.get("NG_APPLIANCE_HOST_CONTRACT") or CONTRACT_DEFAULT)
    try:
        document = json.loads(path.read_text())
    except FileNotFoundError as exc:
        raise HostError(f"The host contract is missing: {path}", "", "") from exc
    except json.JSONDecodeError as exc:
        raise HostError(f"The host contract is not readable JSON: {path}", str(exc), "") from exc

    if document.get("schema") != SCHEMA:
        raise HostError(
            f"Unknown host-contract schema: {document.get('schema')!r}",
            f"This tool implements {SCHEMA} and nothing else. A contract of "
            "another schema may hold the same words to different meanings, so "
            "it is refused rather than interpreted.",
            "",
        )

    profiles = document.get("profiles") or {}
    if not profiles:
        raise HostError(f"The host contract defines no profiles: {path}", "", "")
    for name, ids in profiles.items():
        unknown = [i for i in ids if i not in IMPLEMENTED]
        if unknown:
            raise HostError(
                f"The host contract requires checks this tool cannot perform: "
                f"{', '.join(sorted(unknown))}",
                f"Profile '{name}' names them, and a required capability that "
                "nothing evaluates would be reported as satisfied.",
                "Implement them in scripts/appliance/builder/host.py, or remove "
                "them from the contract.",
            )
        missing = [i for i in ids if i not in (document.get("checks") or {})]
        if missing:
            raise HostError(
                f"Profile '{name}' names checks the contract does not describe: "
                f"{', '.join(sorted(missing))}", "", "")
    return document


def profile_checks(contract: dict, profile: str) -> list[str]:
    profiles = contract["profiles"]
    if profile not in profiles:
        raise HostError(
            f"Unknown host-contract profile: {profile!r}",
            f"This contract defines {', '.join(sorted(profiles))}.",
            "",
        )
    return list(profiles[profile])


# ══ Evidence ═══════════════════════════════════════════════════
# Collected because it is worth having in front of a human when something
# disagrees, and compared against nothing. Every one of these can be absent —
# Docker 29 reports empty containerd and runc versions, for one — and an
# absent evidence field is never a failure.

def _docker_json(*args: str) -> dict | None:
    try:
        proc = subprocess.run(
            [builder.docker_bin(), *args, "--format", "{{json .}}"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
    except (FileNotFoundError, PermissionError):
        return None
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout.decode() or "null")
    except json.JSONDecodeError:
        return None


def _dig(document: dict | None, *path, default=None):
    current = document
    for key in path:
        if not isinstance(current, dict):
            return default
        current = current.get(key)
    return current if current not in (None, "", []) else default


def gather_evidence(info: dict | None, version: dict | None) -> dict:
    uname = os.uname()
    driver_status = _dig(info, "DriverStatus", default=[]) or []
    driver_type = None
    for row in driver_status:
        if isinstance(row, list) and len(row) == 2 and row[0] == "driver-type":
            driver_type = row[1]
    try:
        boot = binfmt.boot_id()
    except Exception:  # noqa: BLE001  evidence must never fail the preflight
        boot = None
    return {
        "kernel_release": uname.release,
        "kernel_version": uname.version,
        "host_architecture": uname.machine,
        "docker_client_version": _dig(version, "Client", "Version"),
        "docker_engine_version": _dig(version, "Server", "Version")
                                 or _dig(info, "ServerVersion"),
        "docker_api_version": _dig(version, "Server", "ApiVersion"),
        "containerd_version": _dig(info, "ContainerdCommit", "ID"),
        "runc_version": _dig(info, "RuncCommit", "ID"),
        "storage_driver": _dig(info, "Driver"),
        "storage_driver_type": driver_type,
        "cgroup_driver": _dig(info, "CgroupDriver"),
        "cgroup_version": _dig(info, "CgroupVersion"),
        "operating_system": _dig(info, "OperatingSystem"),
        "docker_root_dir": _dig(info, "DockerRootDir"),
        "security_options": _dig(info, "SecurityOptions", default=[]),
        "boot_id": boot,
    }


# ══ Host checks ════════════════════════════════════════════════
# Pure functions of what was observed, so the refusal cases can be driven
# without a machine that is actually broken in that way.

def _normalise_arch(value: str) -> str:
    return {"amd64": "x86_64"}.get((value or "").strip().lower(), (value or "").strip().lower())


def evaluate_platform(system: str, machine: str, contract: dict) -> tuple[bool, str]:
    platform = contract["platform"]
    allowed_os = [o.lower() for o in platform["os"]]
    allowed_arch = {_normalise_arch(a) for a in platform["architecture"]}
    if system.lower() not in allowed_os:
        return False, f"the host kernel is {system}, not {'/'.join(platform['os'])}"
    if _normalise_arch(machine) not in allowed_arch:
        return False, (f"the host architecture is {machine}, and the approved "
                       f"substrate is {'/'.join(sorted(allowed_arch))}")
    return True, f"{system} {machine}"


def evaluate_docker_daemon(info: dict | None, version: dict | None,
                           contract: dict, cli: str | None) -> tuple[bool, str]:
    if cli is None:
        return False, "no Docker CLI on PATH"
    if info is None:
        return False, "the Docker daemon did not answer 'docker info'"
    rules = contract["docker"]
    daemon_os = (_dig(info, "OSType") or "").lower()
    if daemon_os not in [o.lower() for o in rules["daemon_os"]]:
        return False, f"the daemon reports OSType {daemon_os or 'unknown'!r}"
    allowed = {_normalise_arch(a) for a in rules["daemon_architecture"]}
    daemon_arch = _normalise_arch(_dig(info, "Architecture") or "")
    if daemon_arch not in allowed:
        return False, f"the daemon architecture is {daemon_arch or 'unknown'}"
    engine = _dig(info, "ServerVersion") or _dig(version, "Server", "Version") or "unknown"
    api = _dig(version, "Server", "ApiVersion")
    return True, f"Engine {engine}{f', API {api}' if api else ''}, {daemon_os}/{daemon_arch}"


def _security_options(info: dict | None) -> list[str]:
    return [str(o) for o in (_dig(info, "SecurityOptions", default=[]) or [])]


def evaluate_docker_execution_model(info: dict | None, contract: dict) -> tuple[bool, str]:
    """Rootless is refused as a CONSTRAINT, and the probes are the stronger truth.

    A rootless daemon cannot hand a container the host's loop devices, so the
    loop probe below would fail on such a host anyway. This check exists so
    that it fails with an explanation rather than as 'losetup: could not find
    any free loop device' four steps later."""
    if not contract["docker"].get("refuse_rootless"):
        return True, "unconstrained by this contract"
    options = _security_options(info)
    if any(o.startswith("name=rootless") for o in options):
        return False, "the daemon is running rootless"
    return True, "rootful daemon"


def evaluate_docker_userns(info: dict | None, contract: dict) -> tuple[bool, str]:
    """userns-remap is refused, and this one is not merely a nicer error.

    Two production semantics break under a remapped daemon, both silently
    enough to matter. Docker requires --userns=host before it will grant
    --privileged, and no entry point passes it. And the builder hands its
    finished artifact to the operator by chowning it to their UID through a
    bind mount, which under remapping lands on a subordinate UID instead —
    an operator who does not own their own build output."""
    if not contract["docker"].get("refuse_userns_remap"):
        return True, "unconstrained by this contract"
    options = _security_options(info)
    if any(o.startswith("name=userns") for o in options):
        return False, "the daemon runs with userns-remap"
    return True, "host-equivalent ownership and device semantics"


# ══ The functional probe ═══════════════════════════════════════

def parse_probe_output(text: str) -> dict[str, tuple[bool, str]]:
    """Read the probe's per-check lines.

    Only lines of the documented shape are read; anything else the container
    printed is ignored here and shown to the operator as context. A check
    with no line is NOT recorded, and the caller refuses it — that is what
    makes a probe which died halfway honest about the checks it never
    reached."""
    results: dict[str, tuple[bool, str]] = {}
    for line in text.splitlines():
        parts = line.strip().split(None, 3)
        if len(parts) < 3 or parts[0] != "PROBE":
            continue
        _, name, status = parts[:3]
        detail = parts[3] if len(parts) > 3 else ""
        if status in ("ok", "fail"):
            results[name] = (status == "ok", detail)
    return results


def run_probe(wanted: list[str], handle: str, *, keep: bool = False) -> tuple[dict, str]:
    """One privileged container, against the exact verified A1 builder.

    Everything it is given is created here and removed here: two directories
    and the container itself. --pull=never and an immutable handle, for the
    same reason every other entry point uses them — a preflight that could
    fetch its own toolchain would be measuring something it had just
    changed."""
    probe_dir = Path(tempfile.mkdtemp(prefix="ng-host-probe."))
    ro_dir = Path(tempfile.mkdtemp(prefix="ng-host-probe-ro."))
    try:
        (probe_dir / "from-host").write_text("nodegarden-appliance-host-contract")
        (ro_dir / "readonly-marker").write_text("nodegarden-appliance-host-contract")
        uid, gid = os.getuid(), os.getgid()
        args = [
            "run", "--rm", "--privileged", "--pull=never", "--network=none",
            "-v", f"{REPO_ROOT}:{REPO_ROOT}:ro",
            "-v", f"{probe_dir}:{probe_dir}",
            "-v", f"{ro_dir}:{ro_dir}:ro",
            "-w", str(REPO_ROOT),
            handle,
            str(PROBE_SCRIPT), str(probe_dir), str(ro_dir),
            str(uid), str(gid), ",".join(wanted),
        ]
        try:
            proc = subprocess.run(
                [builder.docker_bin(), *args],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
            )
        except (FileNotFoundError, PermissionError) as exc:
            raise HostError("Docker is not available to run the host probe",
                            str(exc), "") from exc
        out = proc.stdout.decode(errors="replace")
        err = proc.stderr.decode(errors="replace").strip()
        results = parse_probe_output(out)

        # The half of the bind contract that can only be observed from
        # outside: the file the container wrote is really here, with the
        # ownership it set. Neither half alone is the property.
        if "bind_mount" in wanted and results.get("bind_mount", (False, ""))[0]:
            results["bind_mount"] = _verify_bind_from_host(probe_dir, uid, gid)
        return results, err
    finally:
        if not keep:
            shutil.rmtree(probe_dir, ignore_errors=True)
            shutil.rmtree(ro_dir, ignore_errors=True)


def _verify_bind_from_host(probe_dir: Path, uid: int, gid: int) -> tuple[bool, str]:
    landed = probe_dir / "from-container"
    if not landed.exists():
        return False, "the file the container wrote is not visible on the host"
    if landed.read_text().strip() != "nodegarden-appliance-host-contract":
        return False, "the file the container wrote has different content on the host"
    stat = landed.stat()
    if (stat.st_uid, stat.st_gid) != (uid, gid):
        return False, (f"the container's chown landed as {stat.st_uid}:{stat.st_gid}, "
                       f"not {uid}:{gid} — the operator would not own the artifact")
    return True, f"both directions, ownership handed to {uid}:{gid}"


# ══ Running the contract ═══════════════════════════════════════

def evaluate(profile: str = DEFAULT_PROFILE, *, contract: dict | None = None,
             builder_handle: str | None = None, keep_probe: bool = False) -> dict:
    """The whole preflight. Returns a structured result; raises only on a
    contract or toolchain problem, never on a failed check."""
    contract = contract or load_contract()
    wanted = profile_checks(contract, profile)
    described = contract["checks"]

    # shutil.which answers for an absolute path too, so a test pointing
    # NG_APPLIANCE_DOCKER at a fake CLI is resolved the same way a real one is.
    cli = shutil.which(builder.docker_bin())
    info = _docker_json("info") if cli else None
    version = _docker_json("version") if cli else None

    uname = os.uname()
    outcomes: dict[str, tuple[bool, str]] = {}
    if "platform" in wanted:
        outcomes["platform"] = evaluate_platform(uname.sysname, uname.machine, contract)
    if "docker_daemon" in wanted:
        outcomes["docker_daemon"] = evaluate_docker_daemon(info, version, contract, cli)
    if "docker_execution_model" in wanted:
        outcomes["docker_execution_model"] = evaluate_docker_execution_model(info, contract)
    if "docker_userns" in wanted:
        outcomes["docker_userns"] = evaluate_docker_userns(info, contract)

    if "arm64_binfmt" in wanted:
        outcomes["arm64_binfmt"] = _evaluate_binfmt()

    # The probe is the only expensive thing here and the only thing that
    # creates anything, so it runs last and only on a host that has already
    # satisfied every check that can be answered by reading. Two reasons, and
    # the second is the one that matters: probing a machine with no reachable
    # daemon is pointless, and starting a privileged container on a host the
    # contract has ALREADY refused would mean a refused operation still
    # touched the machine. A refusal must cost nothing.
    probe_wanted = [c for c in wanted if c in PROBE_CHECKS]
    probe_note = ""
    if probe_wanted:
        blocked = [c for c in wanted if c in outcomes and not outcomes[c][0]]
        if blocked:
            for check in probe_wanted:
                outcomes[check] = (False, "not probed: "
                                          f"{described[blocked[0]]['label']} failed first")
        else:
            handle = builder_handle or builder.verify(
                os.environ.get("NG_APPLIANCE_BUILDER_IMAGE") or builder.DEFAULT_IMAGE)[0]
            results, probe_note = run_probe(probe_wanted, handle, keep=keep_probe)
            for check in probe_wanted:
                # A check the probe never reported is refused, not assumed.
                outcomes[check] = results.get(
                    check, (False, "the probe did not report this check"))

    checks = [{
        "id": check,
        "label": described[check]["label"],
        "kind": described[check]["kind"],
        "required": True,
        "status": "pass" if outcomes[check][0] else "fail",
        "detail": outcomes[check][1],
    } for check in wanted]

    return {
        "schema": contract["schema"],
        "profile": profile,
        "result": "pass" if all(c["status"] == "pass" for c in checks) else "fail",
        "checks": checks,
        "evidence": gather_evidence(info, version),
        "probe_diagnostics": probe_note,
    }


def _evaluate_binfmt() -> tuple[bool, str]:
    """D3.6.2B's answer, reported as one line of this contract.

    Read-only, like everything else here. A stale or missing setup is a
    refusal with a pointer at the operator command, never a repair."""
    try:
        result = binfmt.verify_host()
    except binfmt.BinfmtError as err:
        return False, err.what
    handler = result["handler"]
    return True, (f"handler '{handler['name']}' flags {handler['flags']}, "
                  f"qemu {result['state']['identity']['qemu_sha256'][:12]}, "
                  f"boot {result['boot_id']}")


# ══ Output ═════════════════════════════════════════════════════

OK, WARN, ERR, DIM, OFF = ("\033[0;32m", "\033[0;33m", "\033[0;31m",
                           "\033[0;90m", "\033[0m")


def render(result: dict, *, verbose: bool = True) -> None:
    print()
    print("── NodeGarden Appliance Builder Host")
    print()
    print(f"  contract: {result['schema']}")
    print(f"  profile:  {result['profile']}")
    print()
    for check in result["checks"]:
        mark = f"{OK}✓{OFF}" if check["status"] == "pass" else f"{ERR}✗{OFF}"
        detail = f" {DIM}—{OFF} {check['detail']}" if check["detail"] else ""
        print(f"  {mark} {check['label']}{detail}")

    if verbose:
        print()
        print(f"  {DIM}observed — evidence only, compared against nothing{OFF}")
        for key, value in result["evidence"].items():
            if value in (None, "", []):
                continue
            shown = ", ".join(str(v) for v in value) if isinstance(value, list) else value
            print(f"  {DIM}  {key:<22} {shown}{OFF}")

    print()
    if result["result"] == "pass":
        print(f"  {OK}✓{OFF} Host satisfies {result['schema']}")
        print()
        return

    failed = [c for c in result["checks"] if c["status"] == "fail"]
    # The refusal goes to stderr, like every other failure in this tooling.
    # Flushed first so that a terminal showing both streams still reads in
    # the order it was written.
    sys.stdout.flush()
    print(f"  {ERR}✗ This host does not satisfy {result['schema']}{OFF}", file=sys.stderr)
    print(file=sys.stderr)
    for check in failed:
        print(f"  {ERR}✗{OFF} {check['label']} — {check['detail']}", file=sys.stderr)
        remedy = REMEDIES.get(check["id"])
        if remedy:
            print(f"\n  {remedy}\n", file=sys.stderr)
    if result.get("probe_diagnostics"):
        print(f"  {DIM}probe output:{OFF}", file=sys.stderr)
        for line in result["probe_diagnostics"].splitlines():
            print(f"  {DIM}  {line}{OFF}", file=sys.stderr)
        print(file=sys.stderr)
    print("  Nothing was repaired, installed or registered. This preflight only "
          "reports.", file=sys.stderr)
    print(file=sys.stderr)


# ══ CLI ════════════════════════════════════════════════════════

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="host.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("contract").add_argument("--contract")
    sub.add_parser("profiles").add_argument("--contract")

    p = sub.add_parser("check")
    p.add_argument("--profile", default=DEFAULT_PROFILE)
    p.add_argument("--contract")
    p.add_argument("--builder", help="an already-verified A1 builder handle")
    p.add_argument("--json", action="store_true")
    p.add_argument("--quiet", action="store_true", help="omit the evidence block")
    p.add_argument("--keep-probe", action="store_true",
                   help="leave the probe directories in place for inspection")
    # D3.6.2D: write THIS run's structured result, so the build's evidence
    # carries the preflight whose exit status gated it rather than a second
    # one run afterwards to manufacture a record. One preflight, one answer,
    # one thing written down.
    p.add_argument("--record", help="write the structured result here")

    args = parser.parse_args(argv)
    contract_path = Path(args.contract) if getattr(args, "contract", None) else None

    try:
        contract = load_contract(contract_path)

        if args.command == "contract":
            print(json.dumps(contract, indent=2))
            return 0

        if args.command == "profiles":
            for name in sorted(contract["profiles"]):
                print(f"{name}\t{','.join(contract['profiles'][name])}")
            return 0

        result = evaluate(args.profile, contract=contract,
                          builder_handle=args.builder, keep_probe=args.keep_probe)
        if args.record:
            import evidence  # noqa: PLC0415  same directory, evidence only
            evidence.write_record(
                args.record,
                evidence.host_record(
                    result,
                    contract_path or Path(
                        os.environ.get("NG_APPLIANCE_HOST_CONTRACT") or CONTRACT_DEFAULT)))
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            render(result, verbose=not args.quiet)
        return 0 if result["result"] == "pass" else 1

    except (HostError, builder.BuilderError, binfmt.BinfmtError) as err:
        print(f"\n✗ {err.what}", file=sys.stderr)
        if err.why:
            print(f"\n  {err.why}", file=sys.stderr)
        if err.fix:
            print(f"\n  {err.fix}", file=sys.stderr)
        print(file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
