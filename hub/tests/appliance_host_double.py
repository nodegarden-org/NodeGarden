"""A synthetic builder host, for the tests that need one.

D3.6.2C decides whether a MACHINE may transform an Appliance. Testing that
decision against the machine the tests happen to run on would answer a
question about the laptop rather than about the code — the exact failure the
D3.6.2B pass ended up fixing, where three dispatch tests were green on a
prepared developer host and red on every clean runner.

So the host is supplied. Everything the contract reads is a file this module
writes:

    docker info          docker-info.json    in the fake CLI's state dir
    docker version       docker-version.json
    the functional probe probe.txt           the lines the container "printed"
    binfmt / boot id     appliance_binfmt_double

The default of each is a host that PASSES, so a test that changes nothing is
the accept case and a test that changes one field is that field's refusal
case. Nothing here starts a container, attaches a loop device or reads the
real kernel's binfmt table.

The one thing a double cannot prove is that this machine really can do these
things. That has its own test, against the real substrate, marked to skip
where the substrate is absent.
"""

from __future__ import annotations

import json
import os
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
BUILDER_DIR = APPLIANCE / "builder"
HOST_PY = BUILDER_DIR / "host.py"
CONTRACT = BUILDER_DIR / "appliance-host-contract.json"

CONTRACT_DOC = json.loads(CONTRACT.read_text())
SCHEMA = "nodegarden/appliance-builder-host/v1"

PROBE_CHECKS = ("privileged", "bind_mount", "loop_devices", "partition_scan",
                "ext4", "vfat", "network_namespace")


# ── What a good daemon says about itself ──────────────────────
# Shaped like the real thing, values deliberately unlike this laptop's: the
# contract compares none of them, and a test that started passing because a
# version matched the developer's would be worthless.

def docker_info(**overrides) -> dict:
    doc = {
        "OSType": "linux",
        "Architecture": "x86_64",
        "ServerVersion": "27.0.1",
        "KernelVersion": "5.15.0-fictional",
        "OperatingSystem": "Some GNU/Linux",
        "Driver": "overlay2",
        "DriverStatus": [["driver-type", "io.containerd.snapshotter.v1"]],
        "CgroupDriver": "systemd",
        "CgroupVersion": "2",
        "DockerRootDir": "/var/lib/docker",
        "SecurityOptions": ["name=apparmor", "name=seccomp,profile=builtin", "name=cgroupns"],
        "ContainerdCommit": {"ID": ""},
        "RuncCommit": {"ID": ""},
    }
    doc.update(overrides)
    return doc


def docker_version(**overrides) -> dict:
    doc = {
        "Client": {"Version": "27.0.1"},
        "Server": {"Version": "27.0.1", "ApiVersion": "1.46",
                   "Os": "linux", "Arch": "amd64"},
    }
    doc.update(overrides)
    return doc


# ── What a good probe container prints ────────────────────────

def probe_output(checks=PROBE_CHECKS, *, fail: dict | None = None,
                 omit: tuple[str, ...] = ()) -> str:
    """The probe's per-check lines.

    `fail` marks checks as failed with a given detail; `omit` drops them
    entirely, which is the mid-probe-death case the contract must refuse
    rather than assume."""
    fail = fail or {}
    lines = []
    for check in checks:
        if check in omit:
            continue
        if check in fail:
            lines.append(f"PROBE {check} fail {fail[check]}")
        else:
            lines.append(f"PROBE {check} ok synthetic")
    return "".join(line + "\n" for line in lines)


# ── The half of the fake Docker CLI that answers for the host ──
# Spliced into the fake CLI the builder-toolchain suite already uses, so
# there is exactly one fake Docker in this repository and exactly one
# definition of "a Docker that satisfies the host contract".

FAKE_DOCKER_HOST_BRANCHES = r'''
if cmd == "info":
    doc = state / "docker-info.json"
    if not doc.exists():
        print("Cannot connect to the Docker daemon.", file=sys.stderr)
        sys.exit(1)
    if "--format" in argv:
        print(doc.read_text().strip())
    sys.exit(0)

if cmd == "version":
    doc = state / "docker-version.json"
    if not doc.exists():
        sys.exit(1)
    if "--format" in argv:
        print(doc.read_text().strip())
    sys.exit(0)
'''

FAKE_DOCKER_PROBE_BRANCH = r'''
    if any("host-probe.sh" in a for a in argv):
        probe = state / "probe.txt"
        if probe.exists():
            sys.stdout.write(probe.read_text())
        # Half of the bind contract is observed from OUTSIDE the container,
        # so a double that only printed a line would be claiming a property
        # nothing performed. The file the real probe writes through the bind
        # mount is written here too, unless a test suppresses it to drive the
        # refusal case.
        if not (state / "no-bind-landing").exists():
            for index, arg in enumerate(argv):
                if "host-probe.sh" in arg and index + 1 < len(argv):
                    landing = pathlib.Path(argv[index + 1]) / "from-container"
                    if landing.parent.is_dir():
                        landing.write_text("nodegarden-appliance-host-contract\n")
                    break
        err = state / "probe-stderr.txt"
        if err.exists():
            sys.stderr.write(err.read_text())
        sys.exit(int((state / "probe-exit").read_text()) if (state / "probe-exit").exists() else 0)
'''


def seed(state: Path, *, info: dict | None = None, version: dict | None = None,
         probe: str | None = None, probe_exit: int | None = None,
         probe_stderr: str | None = None, bind_landing: bool = True) -> None:
    """Write the host's answers. Passing nothing writes a host that passes."""
    state.mkdir(parents=True, exist_ok=True)
    if info is None:
        info = docker_info()
    if info is not False:
        (state / "docker-info.json").write_text(json.dumps(info))
    else:
        (state / "docker-info.json").unlink(missing_ok=True)
    if version is None:
        version = docker_version()
    if version is not False:
        (state / "docker-version.json").write_text(json.dumps(version))
    (state / "probe.txt").write_text(probe if probe is not None else probe_output())
    if probe_exit is not None:
        (state / "probe-exit").write_text(str(probe_exit))
    if probe_stderr is not None:
        (state / "probe-stderr.txt").write_text(probe_stderr)
    if bind_landing:
        (state / "no-bind-landing").unlink(missing_ok=True)
    else:
        (state / "no-bind-landing").write_text("")


def unreachable_daemon(state: Path) -> None:
    """A CLI that exists and a daemon that does not answer."""
    (state / "docker-info.json").unlink(missing_ok=True)


def env_for(docker_bin: Path, state: Path, binfmt_host) -> dict:
    """Everything production reads about the host, pointed at the doubles."""
    env = dict(os.environ)
    env.update({
        "NG_APPLIANCE_DOCKER": str(docker_bin),
        "NG_FAKE_DOCKER_STATE": str(state),
        "PATH": f"{docker_bin.parent}{os.pathsep}{os.environ['PATH']}",
    })
    env.update(binfmt_host.env)
    return env
