"""D3.4 Appliance first-boot and convergence contracts."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts/appliance/firstboot/nodegarden-appliance-converge"
SERVICE = REPO_ROOT / "scripts/appliance/firstboot/nodegarden-appliance-converge.service"
TIMER = REPO_ROOT / "scripts/appliance/firstboot/nodegarden-appliance-converge.timer"
PAYLOAD_LIB = REPO_ROOT / "scripts/appliance/payload/lib.sh"
APPLIANCE_LIB = REPO_ROOT / "scripts/appliance/lib.sh"
STATUS_LIB = REPO_ROOT / "scripts/appliance/status/lib.sh"
STAGES = REPO_ROOT / "scripts/appliance/stages.sh"
BUILDER = REPO_ROOT / "scripts/appliance/build-appliance-image.sh"
SOURCE_HEAD = subprocess.run(
    ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, check=True,
    text=True, capture_output=True,
).stdout.strip()

IMAGES = {
    "hub": (
        "ghcr.io/nodegarden-org/hub:0.1.0-alpha.2",
        "sha256:" + "1" * 64,
    ),
    "frontend": (
        "ghcr.io/nodegarden-org/frontend:0.1.0-alpha.2",
        "sha256:" + "2" * 64,
    ),
    "influxdb": ("influxdb:1.8.10", "sha256:" + "3" * 64),
    "mosquitto": ("eclipse-mosquitto:2.0.20", "sha256:" + "4" * 64),
}
MANIFEST_DIGESTS = {
    name: "sha256:" + digit * 64
    for name, digit in zip(IMAGES, "abcd", strict=True)
}

# D4.2.1. One read-write root, in the kernel's own mountinfo format:
#   id parent major:minor root mountpoint options [optional...] - fs source super
# The trailing `errors=remount-ro` is the real appliance mount option, and it
# names the mechanism this classification exists for: when ext4 gives up on a
# failing card it flips this very line's options to `ro`.
MOUNTINFO_RW_ROOT = (
    "1 0 179:2 / / rw,noatime - ext4 /dev/mmcblk0p2 rw,errors=remount-ro\n"
)


def _mountinfo(*entries: tuple[str, str, str]) -> str:
    """Render mountinfo lines from (mountpoint, vfs_options, super_options)."""
    return "".join(
        f"{index} 0 179:2 / {mountpoint} {vfs} - ext4 /dev/mmcblk0p2 {super_options}\n"
        for index, (mountpoint, vfs, super_options) in enumerate(entries, start=1)
    )


def _write_executable(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(0o755)


# ---------------------------------------------------------------------------
# Test-owned subprocess lifecycle.
#
# The convergence script runs `install.sh --mode=appliance` as a child, and a
# networkless installer stays alive by design. Signalling only the foreground
# process therefore leaves the installer running, reparented onto init. Every
# long-lived worker this module starts is instead launched into its own session
# -- and therefore its own process group -- so the whole tree can be released
# as a unit, through a group id this module created and tracks.
# ---------------------------------------------------------------------------


def _group_members(pgid: int) -> list[int]:
    """Live (non-zombie) pids in `pgid`.

    Used to assert on and wait for an owned tree, never to select a target by
    name: the group id is always one this module created.
    """
    members = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            stat = Path("/proc", entry, "stat").read_text()
        except OSError:
            continue  # exited while we were looking
        try:
            state, _ppid, pgrp = stat[stat.rindex(")") + 1:].split()[:3]
        except ValueError:  # pragma: no cover - malformed /proc entry
            continue
        if state != "Z" and int(pgrp) == pgid:
            members.append(int(entry))
    return members


def _pid_cmdline(pid: int) -> str:
    try:
        raw = Path("/proc", str(pid), "cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\0", b" ").decode(errors="replace")


def _signal_owned_group(pgid: int, sig: int) -> None:
    """Signal a process group this module created, and nothing else."""
    if pgid <= 1:
        raise RuntimeError(f"refusing to signal process group {pgid}")
    if pgid == os.getpgrp():
        raise RuntimeError("refusing to signal the test runner's own process group")
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass  # the group is already gone


class _OwnedTree:
    """A subprocess tree this module started, rooted at its own process group."""

    def __init__(self, proc: subprocess.Popen) -> None:
        self.proc = proc
        # start_new_session=True makes the child a session and group leader, so
        # the group id is the child pid. Record it at creation: once the root
        # has exited the group can no longer be recovered from the parent.
        self.pgid = proc.pid

    def members(self) -> list[int]:
        return _group_members(self.pgid)

    def installer_pids(self) -> list[int]:
        return [
            pid for pid in self.members()
            if "install.sh --mode=appliance" in _pid_cmdline(pid)
        ]

    def alive(self) -> bool:
        """True while the root, or any other member of its group, still runs."""
        if self.proc.poll() is None:
            return True
        return any(pid != self.proc.pid for pid in self.members())

    def _wait_gone(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while self.alive():
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)
        return True

    def stop(self, *, grace: float = 5.0) -> None:
        """Release the whole owned tree. Safe on an exited tree, and on reuse."""
        if self.alive():
            _signal_owned_group(self.pgid, signal.SIGTERM)
            if not self._wait_gone(grace):
                _signal_owned_group(self.pgid, signal.SIGKILL)
                self._wait_gone(grace)
        # Reap last: an unreaped root holds its pid, and so the group id, in
        # reserve for as long as we might still signal it.
        if self.proc.returncode is None:
            try:
                self.proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:  # pragma: no cover - kill failed
                pass
        for stream in (self.proc.stdout, self.proc.stderr):
            if stream is not None and not stream.closed:
                stream.close()


class _OwnedProcesses:
    """Every owned tree one test creates, released by the fixture teardown."""

    def __init__(self) -> None:
        self.trees: list[_OwnedTree] = []

    def spawn(self, argv: list[str], *, env: dict[str, str], **kwargs) -> _OwnedTree:
        kwargs.setdefault("stdin", subprocess.DEVNULL)
        kwargs.setdefault("stdout", subprocess.PIPE)
        kwargs.setdefault("stderr", subprocess.PIPE)
        proc = subprocess.Popen(
            argv, env=env, text=True, start_new_session=True, **kwargs
        )
        tree = _OwnedTree(proc)
        self.trees.append(tree)
        return tree

    def release_all(self) -> None:
        """Release every tracked tree, even if one of them misbehaves."""
        errors = []
        for tree in self.trees:
            try:
                tree.stop()
            except Exception as error:  # keep releasing the rest
                errors.append(error)
        self.trees.clear()
        if errors:
            raise errors[0]


def _release_reported_group(pgid: int, *, grace: float = 5.0) -> bool:
    """Release a group id reported by a nested run; True if it was still alive."""
    if not _group_members(pgid):
        return False
    _signal_owned_group(pgid, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while _group_members(pgid) and time.monotonic() < deadline:
        time.sleep(0.02)
    if _group_members(pgid):
        _signal_owned_group(pgid, signal.SIGKILL)
    return True


@pytest.fixture
def appliance(tmp_path: Path) -> Iterator[dict]:
    payload = tmp_path / "payload"
    runtime = tmp_path / "runtime"
    state = tmp_path / "state"
    install = tmp_path / "install"
    docker_state = tmp_path / "docker-state"
    volatile_state = tmp_path / "run" / "nodegarden-appliance"
    fake_bin = tmp_path / "bin"
    sys_class_block = tmp_path / "sys-class-block"
    for directory in (payload / "bundle", payload / "images", runtime, docker_state, fake_bin):
        directory.mkdir(parents=True, exist_ok=True)

    manifest = [
        "SCHEMA=nodegarden-appliance-payload/1",
        "STAGE=D3.3",
        "CANDIDATE_ID=d3.3-test",
        "CLASSIFICATION=internal-development",
        "OFFICIAL_RELEASE=false",
        "TARGET=rpi4-arm64",
        "PLATFORM=linux/arm64",
        "SOURCE_HEAD=" + SOURCE_HEAD,
        "SOURCE_SHORT=aaaaaaa",
        "SOURCE_DIRTY=false",
        "SOURCE_VERSION=0.1.0-alpha.2",
        "CREATED_UTC=2026-08-26T00:00:00Z",
        "BUNDLE_ROOT=bundle",
        "BUNDLE_VERSION=0.1.0-alpha.2",
        "BUNDLE_INSTALLER=bundle/install.sh",
        "BUNDLE_INSTALLER_SHA256=" + "b" * 64,
        "BUNDLE_RELEASE_STATE=candidate",
        "BUNDLE_FILES=1",
        "SUMS_FILE=SHA256SUMS",
        "SUMS_SHA256=" + "c" * 64,
        "FILE_COUNT=5",
        "PAYLOAD_BYTES=4",
        "LOAD_BYTES=1000",
        "LOAD_BYTES_MEASURED_ON=test",
        "IMAGES=hub frontend influxdb mosquitto",
    ]
    for name, (ref, config_digest) in IMAGES.items():
        upper = name.upper()
        archive = f"images/{name}-linux-arm64.tar"
        (payload / archive).write_text(name)
        manifest.extend(
            (
                f"IMAGE_{upper}_COMPOSE_REF={ref}",
                f"IMAGE_{upper}_ARCHIVE={archive}",
                f"IMAGE_{upper}_ARCHIVE_SHA256=" + "d" * 64,
                f"IMAGE_{upper}_ARCHIVE_BYTES={len(name)}",
                f"IMAGE_{upper}_PLATFORM=linux/arm64",
                f"IMAGE_{upper}_INDEX_DIGEST=sha256:" + "e" * 64,
                f"IMAGE_{upper}_MANIFEST_DIGEST={MANIFEST_DIGESTS[name]}",
                f"IMAGE_{upper}_CONFIG_DIGEST={config_digest}",
                f"IMAGE_{upper}_SOURCE=test",
                f"IMAGE_{upper}_PROVENANCE=test",
            )
        )
    (payload / "APPLIANCE_PAYLOAD").write_text("\n".join(manifest) + "\n")
    (payload / "SHA256SUMS").write_text("")

    shutil.copy2(PAYLOAD_LIB, runtime / "lib.sh")
    canonical_status = runtime / "status-lib-canonical.sh"
    shutil.copy2(STATUS_LIB, canonical_status)
    status_wrapper = runtime / "status-lib.sh"
    status_wrapper.write_text(
        f'''source {shlex.quote(str(canonical_status))}
eval "$(declare -f ng_status_publish | sed '1s/ng_status_publish/ng_status_publish_real/')"
ng_status_publish() {{
  local arg state="" reason="" rc
  for arg in "$@"; do
    case "$arg" in STATE=*) state="${{arg#*=}}" ;; REASON=*) reason="${{arg#*=}}" ;; esac
  done
  printf 'STATUS_ATTEMPT:%s:%s\\n' "$state" "$reason" >> "$EVENT_LOG"
  if [ "${{STATUS_VOLATILE_FAIL_ON:-}}" = "$state" ]; then return 3; fi
  if ng_status_publish_real "$@"; then
    printf 'STATUS:%s:%s\\n' "$state" "$reason" >> "$EVENT_LOG"
    return 0
  else
    rc=$?
  fi
  return "$rc"
}}
'''
    )
    (runtime / "images.pin").write_text("test pins\n")
    _write_executable(
        runtime / "verify-payload.sh",
        """#!/usr/bin/env bash
printf 'VERIFY\\n' >> "$EVENT_LOG"
[ "${VERIFY_FAIL:-0}" -eq 0 ] || exit "${VERIFY_FAIL_RC:-7}"
""",
    )
    _write_executable(
        payload / "bundle/install.sh",
        f"""#!/usr/bin/env bash
# D4.5.1b. The network half of this double is NOT a double: it sources the
# real installer, so list_hub_candidates, hub_address_wait_reason,
# detect_hub_address and write_appliance_network_state are the shipped
# implementations driven by the `ip` double on PATH. Only the health gates
# below are stubbed, because they would otherwise curl a live stack.
# install.sh returns at its own source guard, so nothing installs.
# shellcheck disable=SC1090
source {shlex.quote(str(REPO_ROOT / "install.sh"))}
""" + """
# read_env_value is deliberately NOT stubbed: the real one above strips the
# dotenv quoting this double used to leave in place, and a stub that returns
# `"192.168.4.31"` with its quotes makes every value comparison in the
# installer wrong in a way only an integration test would notice.
health_host() { printf '127.0.0.1\\n'; }
# Names each process a health hang parks in, so a test can prove the deadline
# ended it rather than merely that the worker returned.
hang_pid() { [ -z "${HANG_PID_FILE:-}" ] || printf '%s\\n' "$BASHPID" >> "$HANG_PID_FILE"; }
health_json() {
  printf 'HEALTH:API\\n' >> "$EVENT_LOG"
  if [ "${HEALTH_API_HANG:-0}" -eq 1 ]; then hang_pid; while :; do sleep 1; done; fi
  printf '{"status":"%s"}\\n' "${HEALTH_API_STATUS:-healthy}"
}
gate_health_healthy() { [ "$(health_json)" = '{"status":"healthy"}' ]; }
gate_ui_reachable() {
  printf 'HEALTH:UI\\n' >> "$EVENT_LOG"
  if [ -n "${HEALTH_NETWORK_HOOK:-}" ]; then "$HEALTH_NETWORK_HOOK"; fi
  if [ "${HEALTH_UI_HANG:-0}" -eq 1 ]; then hang_pid; while :; do sleep 1; done; fi
  [ "${HEALTH_UI_OK:-1}" -eq 1 ]
}
# D4.5.1b. Both convergence operations source this file, and each names its
# subshell, so fault injection is scoped to the one under test rather than
# firing in whichever happens to source first.
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
  case "$0" in
    nodegarden-runtime-health)
      [ "${HEALTH_HELPER_INIT_HANG:-0}" -eq 0 ] || { hang_pid; while :; do sleep 1; done; } ;;
    nodegarden-lan-truth)
      if [ -n "${LAN_HELPER_EXIT:-}" ]; then exit "$LAN_HELPER_EXIT"; fi
      if [ "${LAN_HELPER_INIT_HANG:-0}" -eq 1 ]; then
        if [ "${LAN_HELPER_IGNORE_TERM:-0}" -eq 1 ]; then trap "" TERM; fi
        printf 'LAN_PROBE:HANG\\n' >> "$EVENT_LOG"
        while :; do sleep 1; done
      fi ;;
  esac
fi
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then return 0; fi
printf 'INSTALL:%s:stdin=%s\\n' "$*" "$([ -t 0 ] && echo tty || echo detached)" >> "$EVENT_LOG"
# D4.2.1. Lets a test model the card failing DURING installation, which is
# what ext4's errors=remount-ro does when it gives up part way through.
if [ -n "${INSTALL_DEGRADE_HOOK:-}" ]; then
  "$INSTALL_DEGRADE_HOOK" "$NODEGARDEN_APPLIANCE_MOUNTINFO"
fi
# D4.5.2 L2-W1. The installer's real Hub network summary, driven by exactly the
# arguments the worker passed, so a test sees what reaches the journal.
if [ -n "${INSTALL_SUMMARY_SSID:-}" ]; then
  parse_args "$@" || exit 2
  HUB_ADDRESS_VALUE=192.0.2.10 HUB_BASE_URL_VALUE=http://192.0.2.10 HUB_WIFI_SSID_VALUE="$INSTALL_SUMMARY_SSID"
  print_hub_network_summary
fi
case "${INSTALL_BEHAVIOUR:-success}" in
  fail) exit "${INSTALL_FAIL_RC:-7}" ;;
  wait) while :; do sleep 1; done ;;
esac
mkdir -p "$NODEGARDEN_BASE"
printf 'services: {}\\n' > "$NODEGARDEN_BASE/docker-compose.yml"
""",
    )

    _write_executable(
        fake_bin / "install",
        """#!/usr/bin/env bash
mode=0755
while [ "$#" -gt 0 ]; do
  case "$1" in
    -d|--) shift ;;
    -o|-g|-m) [ "$1" = -m ] && mode="$2"; shift 2 ;;
    *) target="$1"; shift ;;
  esac
done
mkdir -p "$target"
chmod "$mode" "$target"
""",
    )
    _write_executable(
        fake_bin / "stat",
        """#!/usr/bin/env bash
if [ "$1" = -c ] && [ "$2" = '%u:%g:%a' ] && [ "$3" = "$FAKE_STATUS_RUNTIME_DIR" ]; then
  printf '0:0:755\\n'
  exit 0
fi
exec /usr/bin/stat "$@"
""",
    )
    _write_executable(
        fake_bin / "mv",
        """#!/usr/bin/env bash
for arg in "$@"; do
  if [ "$arg" = "$FAKE_COMPLETE_MARKER" ]; then
    printf 'MARKER:COMMITTED\\n' >> "$EVENT_LOG"
  fi
done
exec /usr/bin/mv "$@"
""",
    )

    refs = "\n".join(
        f'  "{ref}") name={name} ;;' for name, (ref, _digest) in IMAGES.items()
    )
    archives = "\n".join(
        f'  "{name}-linux-arm64.tar") name={name} ;;' for name in IMAGES
    )
    manifests = "\n".join(
        f'  {name}) expected={digest} ;;'
        for name, digest in MANIFEST_DIGESTS.items()
    )
    _write_executable(
        fake_bin / "docker",
        f"""#!/usr/bin/env bash
case "$1" in
  info) [ "${{DOCKER_UNAVAILABLE:-0}}" -eq 0 ] ;;
  image)
    [ "${{2:-}}" = inspect ] || exit 2
    [ "${{3:-}}" = --format ] || exit 42
    [ "${{4:-}}" = '{{{{.Descriptor.digest}}}} {{{{.Os}}}}/{{{{.Architecture}}}}' ] || exit 42
    ref="${{5:-}}"; name=""
    case "$ref" in
{refs}
    esac
    [ ! -f "$FAKE_DOCKER_STATE/$name.inspect-error" ] || exit 42
    [ -n "$name" ] && [ -f "$FAKE_DOCKER_STATE/$name" ] || exit 1
    cat "$FAKE_DOCKER_STATE/$name"
    ;;
  load)
    archive="${{!#}}"; name=""
    case "${{archive##*/}}" in
{archives}
    esac
    expected=""
    case "$name" in
{manifests}
    esac
    printf 'LOAD:%s\\n' "$name" >> "$EVENT_LOG"
    [ "${{FAKE_LOAD_FAIL_NAME:-}}" != "$name" ] || exit "${{FAKE_LOAD_FAIL_RC:-7}}"
    rm -f "$FAKE_DOCKER_STATE/$name.inspect-error"
    if [ "${{FAKE_LOAD_MISSING_NAME:-}}" = "$name" ]; then
      rm -f "$FAKE_DOCKER_STATE/$name"
    elif [ "${{FAKE_LOAD_OVERRIDE_NAME:-}}" = "$name" ]; then
      printf '%s\\n' "${{FAKE_LOAD_OVERRIDE_VALUE:-}}" > "$FAKE_DOCKER_STATE/$name"
    else
      printf '%s linux/arm64\\n' "$expected" > "$FAKE_DOCKER_STATE/$name"
    fi
    if [ "${{FAKE_LOAD_INSPECT_ERROR_NAME:-}}" = "$name" ]; then
      : > "$FAKE_DOCKER_STATE/$name.inspect-error"
    fi
    ;;
  compose)
    printf 'COMPOSE:%s:%s\\n' "$PWD" "$*" >> "$EVENT_LOG"
    [ "${{COMPOSE_FAIL_RC:-0}}" -eq 0 ] || exit "$COMPOSE_FAIL_RC"
    ;;
  *) exit 2 ;;
esac
""",
    )
    _write_executable(
        fake_bin / "findmnt",
        """#!/usr/bin/env bash
[ "${FINDMNT_FAIL:-0}" -eq 0 ] || exit 1
printf '%s\n' "$FAKE_ROOT_SOURCE"
""",
    )
    # D4.5.1b. `ip` answers out of two files so a test can change what the
    # machine's network looks like WHILE the worker is running — the same
    # device the appliance-contract suite uses for the fresh path, and the
    # only way to drive the zero-to-one transition through the real loop.
    # The real D4.5.1 primitives in install.sh consume this; nothing in the
    # test re-implements candidate selection.
    _write_executable(
        fake_bin / "ip",
        """#!/usr/bin/env bash
case "$*" in
  "-o -4 addr show scope global") cat "$FAKE_IP_ADDR" ;;
  "-4 route show default") cat "$FAKE_IP_ROUTE" ;;
esac
""",
    )
    _write_executable(
        fake_bin / "lsblk",
        """#!/usr/bin/env bash
[ "${LSBLK_FAIL:-0}" -eq 0 ] || exit 1
field=""; device=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    -o) field="$2"; shift 2 ;;
    --) device="$2"; break ;;
    *) shift ;;
  esac
done
case "${device}:${field}" in
  "${FAKE_ROOT_SOURCE}:KNAME") printf '%s\n' "$FAKE_ROOT_KNAME" ;;
  "${FAKE_ROOT_SOURCE}:TYPE") printf 'part\n' ;;
  "${FAKE_ROOT_SOURCE}:PKNAME") printf '%s\n' "$FAKE_PARENT_KNAME" ;;
  "/dev/${FAKE_PARENT_KNAME}:TYPE") printf 'disk\n' ;;
  *) exit 1 ;;
esac
""",
    )

    disk_bytes = 32 * 1024**3
    start_bytes = 256 * 1024**2
    partition_bytes = disk_bytes - start_bytes - 512 * 1024
    for name in ("mmcblk0p2", "mmcblk0"):
        (sys_class_block / name).mkdir(parents=True)
    (sys_class_block / "mmcblk0p2/start").write_text(f"{start_bytes // 512}\n")
    (sys_class_block / "mmcblk0p2/size").write_text(f"{partition_bytes // 512}\n")
    (sys_class_block / "mmcblk0/size").write_text(f"{disk_bytes // 512}\n")

    event_log = tmp_path / "events"
    boot_id = tmp_path / "boot-id"
    boot_id.write_text("11111111-2222-4333-8444-555555555555\n")
    # D4.2.1. Mount state is injected rather than read from the host, so a
    # test says what the kernel would say instead of inheriting whatever the
    # machine running the suite happens to have mounted. The default is one
    # read-write root, which is the condition every pre-D4.2.1 test assumed.
    mountinfo = tmp_path / "mountinfo"
    mountinfo.write_text(MOUNTINFO_RW_ROOT)
    # D4.5.1b. The default is one unambiguous LAN candidate, which is the
    # condition every pre-D4.5.1b test assumed when it reached the later-boot
    # path. A test that wants no network, a setup AP or two homes rewrites
    # these files.
    ip_addr = tmp_path / "ip-addr"
    ip_route = tmp_path / "ip-route"
    ip_addr.write_text("2: eth0    inet 192.168.4.31/24 scope global eth0\n")
    ip_route.write_text("default via 192.168.4.1 dev eth0 proto dhcp metric 100\n")
    env = dict(os.environ)
    env.update(
        {
            "PATH": f"{fake_bin}:{env['PATH']}",
            "NODEGARDEN_APPLIANCE_PAYLOAD_ROOT": str(payload),
            "NODEGARDEN_APPLIANCE_RUNTIME_ROOT": str(runtime),
            "NODEGARDEN_APPLIANCE_STATE_DIR": str(state),
            "NODEGARDEN_APPLIANCE_STATUS_LIB": str(status_wrapper),
            "NODEGARDEN_APPLIANCE_STATUS_VOLATILE_PATH": str(volatile_state / "status"),
            "NODEGARDEN_APPLIANCE_STATUS_PERSISTENT_PATH": str(state / "status"),
            "NODEGARDEN_APPLIANCE_HEALTH_TIMEOUT": "2",
            "NODEGARDEN_APPLIANCE_HEALTH_INTERVAL": "0",
            "NG_STATUS_BOOT_ID_PATH": str(boot_id),
            # install.sh's appliance_boot_id() reads its own variable. Both
            # point at the same file so the status record and the
            # .appliance-network record can never disagree about the boot.
            "NODEGARDEN_BOOT_ID_PATH": str(boot_id),
            "NODEGARDEN_APPLIANCE_LAN_WAIT_INTERVAL": "0",
            "NODEGARDEN_APPLIANCE_LAN_PROBE_TIMEOUT": "10",
            "FAKE_IP_ADDR": str(ip_addr),
            "FAKE_IP_ROUTE": str(ip_route),
            "NODEGARDEN_APPLIANCE_MOUNTINFO": str(mountinfo),
            "NODEGARDEN_BASE": str(install),
            "NODEGARDEN_APPLIANCE_SYS_CLASS_BLOCK": str(sys_class_block),
            "NODEGARDEN_APPLIANCE_ROOT_FS_BYTES": str(partition_bytes * 99 // 100),
            "NODEGARDEN_APPLIANCE_ROOT_AVAILABLE_BYTES": "3000",
            "NODEGARDEN_APPLIANCE_RESERVE_BYTES": "1000",
            "NODEGARDEN_APPLIANCE_ROOTFS_WAIT_INTERVAL": "0",
            "NODEGARDEN_APPLIANCE_ROOTFS_MAX_ATTEMPTS": "1",
            "FAKE_DOCKER_STATE": str(docker_state),
            "FAKE_ROOT_SOURCE": "/dev/mmcblk0p2",
            "FAKE_ROOT_KNAME": "mmcblk0p2",
            "FAKE_PARENT_KNAME": "mmcblk0",
            "EVENT_LOG": str(event_log),
            "FAKE_STATUS_RUNTIME_DIR": str(volatile_state),
            "FAKE_COMPLETE_MARKER": str(state / "bootstrap-complete"),
        }
    )
    owned = _OwnedProcesses()

    def spawn(argv: list[str] | None = None, **kwargs) -> _OwnedTree:
        """Start a long-lived worker in a process group this test owns."""
        return owned.spawn([str(SCRIPT)] if argv is None else argv, env=env, **kwargs)

    try:
        yield {
            "payload": payload,
            "runtime": runtime,
            "state": state,
            "install": install,
            "docker_state": docker_state,
            "volatile_state": volatile_state,
            "sys_class_block": sys_class_block,
            "event_log": event_log,
            "mountinfo": mountinfo,
            "ip_addr": ip_addr,
            "ip_route": ip_route,
            "boot_id_path": boot_id,
            "env": env,
            "spawn": spawn,
            "owned": owned,
        }
    finally:
        # The final safety net: no test can leave an owned tree behind, whether
        # it passed, failed its assertions, or raised.
        owned.release_all()


def _run(appliance: dict, *, check: bool = False, timeout: float = 10):
    return subprocess.run(
        [str(SCRIPT)],
        env=appliance["env"],
        text=True,
        capture_output=True,
        check=check,
        timeout=timeout,
    )


def _lifecycle_events(appliance: dict) -> list[str]:
    path = appliance["event_log"]
    return path.read_text().splitlines() if path.exists() else []


def _events(appliance: dict) -> list[str]:
    return [
        event for event in _lifecycle_events(appliance)
        if not event.startswith(("STATUS", "HEALTH:"))
    ]


def _set_geometry(appliance: dict, *, disk: int, start: int, partition: int, filesystem: int) -> None:
    sysfs = appliance["sys_class_block"]
    root_name = appliance["env"]["FAKE_ROOT_KNAME"]
    parent_name = appliance["env"]["FAKE_PARENT_KNAME"]
    for name in (root_name, parent_name):
        (sysfs / name).mkdir(parents=True, exist_ok=True)
    (sysfs / root_name / "start").write_text(f"{start // 512}\n")
    (sysfs / root_name / "size").write_text(f"{partition // 512}\n")
    (sysfs / parent_name / "size").write_text(f"{disk // 512}\n")
    appliance["env"]["NODEGARDEN_APPLIANCE_ROOT_FS_BYTES"] = str(filesystem)


def _status_record(appliance: dict) -> dict[str, str]:
    path = appliance["volatile_state"] / "status"
    return dict(line.split("=", 1) for line in path.read_text().splitlines())


def _committed_statuses(appliance: dict) -> list[str]:
    return [event for event in _lifecycle_events(appliance) if event.startswith("STATUS:")]


def _clear_events(appliance: dict) -> None:
    appliance["event_log"].unlink(missing_ok=True)


def _run_with_implicit_failure(appliance: dict, statement: str):
    injected = appliance["state"].parent / "converge-injected"
    body = SCRIPT.read_text().replace(
        "  if load_completion_marker; then",
        f"  {statement}\n  if load_completion_marker; then",
        1,
    )
    _write_executable(injected, body)
    return subprocess.run(
        [str(injected)], env=appliance["env"], text=True, capture_output=True,
        timeout=5,
    )


def test_d4_2_fresh_boot_publishes_lifecycle_and_proves_health_after_marker(appliance):
    result = _run(appliance)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _committed_statuses(appliance) == [
        "STATUS:preparing:", "STATUS:starting:", "STATUS:ready:",
    ]
    events = _lifecycle_events(appliance)
    assert events.index("STATUS:preparing:") < events.index("VERIFY")
    assert events.index("STATUS:starting:") < next(
        i for i, event in enumerate(events) if event.startswith("INSTALL:")
    )
    assert events.index("MARKER:COMMITTED") < events.index("HEALTH:API")
    assert events.index("HEALTH:API") < events.index("HEALTH:UI")
    assert events.index("HEALTH:UI") < events.index("STATUS:ready:")
    record = _status_record(appliance)
    assert record["STATE"] == "ready"
    assert record["SOURCE"] == "converge"
    assert record["DATA_SAFE"] == "unknown"


def test_installer_output_the_worker_sends_to_the_journal_never_carries_the_ssid(appliance):
    """D4.5.2 L2-W1 (G10). The worker runs the installer with inherited stdout
    and stderr, which the unit leaves to the journal. The real summary, run with
    the worker's own arguments, reports the SSID as present only."""
    unit = (SCRIPT.parent / "nodegarden-appliance-converge.service").read_text()
    assert not re.search(r"^Standard(Output|Error)=(?!journal)", unit, re.M)
    ssid = "NG canary;SSID"
    appliance["env"]["INSTALL_SUMMARY_SSID"] = ssid
    result = _run(appliance)
    assert result.returncode == 0, result.stdout + result.stderr
    assert any(event.startswith("INSTALL:--mode=appliance:") for event in _lifecycle_events(appliance))
    assert "    Node WiFi:    (set, not shown)" in result.stdout
    assert ssid not in result.stdout + result.stderr


def test_d4_2_pending_growth_publishes_waiting_before_terminal_failure(appliance):
    gib = 1024**3
    _set_geometry(
        appliance, disk=32 * gib, start=256 * 1024**2,
        partition=5 * gib - 256 * 1024**2, filesystem=4 * gib,
    )
    result = _run(appliance)
    assert result.returncode == 21
    assert _committed_statuses(appliance) == [
        "STATUS:preparing:", "STATUS:waiting:",
        "STATUS:failed:storage_growth_failed",
    ]


def test_d4_2_later_boot_converges_then_rechecks_health(appliance):
    assert _run(appliance).returncode == 0
    _clear_events(appliance)
    result = _run(appliance)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _committed_statuses(appliance) == ["STATUS:starting:", "STATUS:ready:"]
    events = _lifecycle_events(appliance)
    assert not any(event.startswith("INSTALL:") for event in events)
    compose = next(i for i, event in enumerate(events) if event.startswith("COMPOSE:"))
    assert events.index("STATUS:starting:") < compose < events.index("HEALTH:API")
    assert events.index("HEALTH:UI") < events.index("STATUS:ready:")


@pytest.mark.parametrize(
    ("setup", "code", "reason"),
    [
        (lambda a: a["env"].__setitem__("VERIFY_FAIL", "1"), 20, "payload_invalid"),
        (lambda a: a["env"].__setitem__("NODEGARDEN_APPLIANCE_ROOT_AVAILABLE_BYTES", "0"), 21, "service_convergence_failed"),
        (lambda a: a["env"].__setitem__("FAKE_LOAD_OVERRIDE_NAME", "hub"), 22, "service_convergence_failed"),
        (lambda a: a["env"].__setitem__("NODEGARDEN_APPLIANCE_RESERVE_BYTES", "invalid"), 23, "service_convergence_failed"),
    ],
)
def test_d4_2_terminal_exit_is_published_before_nominal_code(appliance, setup, code, reason):
    if code == 22:
        appliance["env"]["FAKE_LOAD_OVERRIDE_VALUE"] = "sha256:" + "9" * 64 + " linux/arm64"
    setup(appliance)
    result = _run(appliance)
    assert result.returncode == code
    assert _committed_statuses(appliance)[-1] == f"STATUS:failed:{reason}"
    assert _status_record(appliance)["REASON"] == reason
    assert _committed_statuses(appliance).count(f"STATUS:failed:{reason}") == 1


@pytest.mark.parametrize("child_rc", [20, 21, 22, 23])
def test_d4_2_unclassified_docker_child_codes_normalize_to_one(appliance, child_rc):
    appliance["env"].update(FAKE_LOAD_FAIL_NAME="hub", FAKE_LOAD_FAIL_RC=str(child_rc))
    result = _run(appliance)
    assert result.returncode == 1
    assert _status_record(appliance)["REASON"] == "service_convergence_failed"
    assert _status_record(appliance)["DETAIL"] == f"docker_load_failed_rc_{child_rc}"


@pytest.mark.parametrize("child_rc", [20, 21, 22, 23])
def test_d4_2_unclassified_installer_child_codes_normalize_to_one(appliance, child_rc):
    appliance["env"].update(INSTALL_BEHAVIOUR="fail", INSTALL_FAIL_RC=str(child_rc))
    result = _run(appliance)
    assert result.returncode == 1
    assert _status_record(appliance)["DETAIL"] == f"installer_failed_rc_{child_rc}"


@pytest.mark.parametrize("child_rc", [20, 21, 22, 23])
def test_d4_2_unclassified_compose_child_codes_normalize_to_one(appliance, child_rc):
    assert _run(appliance).returncode == 0
    _clear_events(appliance)
    appliance["env"]["COMPOSE_FAIL_RC"] = str(child_rc)
    result = _run(appliance)
    assert result.returncode == 1
    assert _status_record(appliance)["DETAIL"] == f"compose_failed_rc_{child_rc}"


@pytest.mark.parametrize(
    "statement",
    ["false", "false | true", "command false", "implicit_failure() { return 7; }; implicit_failure"],
    ids=["set-e", "pipefail", "command", "function-return"],
)
def test_d4_2_implicit_failures_use_single_generic_finalizer(appliance, statement):
    result = _run_with_implicit_failure(appliance, statement)
    assert result.returncode == 1
    assert _committed_statuses(appliance) == [
        "STATUS:failed:service_convergence_failed",
    ]


def test_d4_2_transient_volatile_failure_stops_associated_operation(appliance):
    appliance["env"]["STATUS_VOLATILE_FAIL_ON"] = "preparing"
    result = _run(appliance)
    assert result.returncode == 1
    assert _events(appliance) == []
    assert _committed_statuses(appliance) == []


def test_d4_2_terminal_success_volatile_failure_is_restartable(appliance):
    appliance["env"]["STATUS_VOLATILE_FAIL_ON"] = "ready"
    result = _run(appliance)
    assert result.returncode == 1
    assert (appliance["state"] / "bootstrap-complete").is_file()
    assert _status_record(appliance)["STATE"] == "starting"
    assert "STATUS:ready:" not in _committed_statuses(appliance)


def test_d4_2_terminal_failure_volatile_failure_is_restartable(appliance):
    appliance["env"].update(VERIFY_FAIL="1", STATUS_VOLATILE_FAIL_ON="failed")
    result = _run(appliance)
    assert result.returncode == 1
    assert _status_record(appliance)["STATE"] == "preparing"
    assert _committed_statuses(appliance) == ["STATUS:preparing:"]


def test_d4_2_finalizer_volatile_failure_is_still_restartable(appliance):
    appliance["env"]["STATUS_VOLATILE_FAIL_ON"] = "failed"
    result = _run_with_implicit_failure(appliance, "false")
    assert result.returncode == 1
    assert _committed_statuses(appliance) == []
    assert _lifecycle_events(appliance).count(
        "STATUS_ATTEMPT:failed:service_convergence_failed"
    ) == 1


def test_d4_2_persistent_only_failure_keeps_volatile_nominal_result(appliance):
    appliance["env"]["NODEGARDEN_APPLIANCE_STATUS_PERSISTENT_PATH"] = str(
        appliance["state"].parent / "absent-history-parent" / "status"
    )
    result = _run(appliance)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _status_record(appliance)["STATE"] == "ready"
    assert "history not persisted" in result.stderr


def _record_timeout_calls(appliance: dict) -> Path:
    """Shadow GNU timeout with a recorder that runs the real one, same argv.

    The worker sees the real tool's exit status; the log says which operation
    was bounded, with which budget, and how the bound ended.
    """
    real = shutil.which("timeout", path=os.environ.get("PATH", os.defpath))
    assert real, "GNU timeout must exist to shadow it"
    log = appliance["state"].parent / "timeout-calls"
    log.unlink(missing_ok=True)
    _write_executable(
        _fake_bin(appliance) / "timeout",
        f"""#!/usr/bin/env bash
# $1 --kill-after, $2 budget, $3 bash, $4 -c, $5 script, $6 operation name.
printf 'CALL:%s:%s:%s:%s:%s\\n' "${{6:-}}" "$1" "$2" "$3" "$4" >> {shlex.quote(str(log))}
{shlex.quote(real)} "$@"
rc=$?
printf 'RC:%s:%s\\n' "${{6:-}}" "$rc" >> {shlex.quote(str(log))}
exit "$rc"
""",
    )
    return log


def _surviving_hung_helpers(pid_file: Path) -> list[int]:
    """Recorded hung helpers that still run (a zombie or a reused PID is not one)."""
    token = f"HANG_PID_FILE={pid_file}".encode()
    alive = []
    pids = pid_file.read_text().split() if pid_file.exists() else []
    for pid in map(int, pids):
        try:
            if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                continue
            if token in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
                alive.append(pid)
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue
    return alive


def _run_bounded_health_failure(appliance: dict, *, budget: int = 1):
    """The runtime-health gate is bounded by the configured budget, and ends.

    Proven by observable events, not by wall-clock speed, which a loaded CI
    runner does not provide: the worker wraps the health helper in GNU timeout
    with exactly NODEGARDEN_APPLIANCE_HEALTH_TIMEOUT, that bound is what ends
    it (124, or 137 after --kill-after), no hung helper process survives,
    READY is never committed and the worker fails. A worker that drops or
    bypasses the bound records no such call and hangs into the hard subprocess
    limit below, which exists only so a regression cannot hang the suite.
    """
    appliance["env"]["NODEGARDEN_APPLIANCE_HEALTH_TIMEOUT"] = str(budget)
    calls = _record_timeout_calls(appliance)
    pid_file = appliance["state"].parent / "hung-helper-pids"
    pid_file.unlink(missing_ok=True)
    appliance["env"]["HANG_PID_FILE"] = str(pid_file)
    started = time.monotonic()
    try:
        result = _run(appliance, timeout=60)
    finally:
        (_fake_bin(appliance) / "timeout").unlink()
        del appliance["env"]["HANG_PID_FILE"]
    elapsed = time.monotonic() - started
    assert result.returncode == 1, result.stdout + result.stderr
    assert "STATUS:ready:" not in _committed_statuses(appliance)
    health = [line for line in calls.read_text().splitlines()
              if line.split(":")[1] == "nodegarden-runtime-health"]
    assert health[:1] == [f"CALL:nodegarden-runtime-health:--kill-after=1:{budget}:bash:-c"], health
    assert health[1:] in (["RC:nodegarden-runtime-health:124"], ["RC:nodegarden-runtime-health:137"]), health
    # A lower bound cannot flake under load: the budget was spent, not skipped.
    assert elapsed >= budget, f"a {budget}s health budget ended after {elapsed:.2f}s"
    if any(appliance["env"].get(hang) == "1"
           for hang in ("HEALTH_HELPER_INIT_HANG", "HEALTH_API_HANG", "HEALTH_UI_HANG")):
        assert pid_file.read_text().split(), "the injected hang never started"
    deadline = time.monotonic() + 10
    while _surviving_hung_helpers(pid_file):
        assert time.monotonic() < deadline, f"hung helpers survived: {_surviving_hung_helpers(pid_file)}"
        time.sleep(0.05)
    return result


def test_d4_2_status_runtime_directory_is_created(appliance):
    runtime_dir = appliance["volatile_state"]
    assert not runtime_dir.exists()
    assert _run(appliance).returncode == 0
    assert runtime_dir.is_dir() and not runtime_dir.is_symlink()
    assert stat.S_IMODE(runtime_dir.stat().st_mode) == 0o755


def test_d4_2_existing_status_runtime_directory_is_normalized(appliance):
    runtime_dir = appliance["volatile_state"]
    runtime_dir.mkdir(parents=True)
    runtime_dir.chmod(0o700)
    assert _run(appliance).returncode == 0
    assert stat.S_IMODE(runtime_dir.stat().st_mode) == 0o755


def test_d4_2_status_runtime_symlink_is_rejected_before_target_mutation(appliance):
    runtime_dir = appliance["volatile_state"]
    runtime_dir.parent.mkdir(parents=True)
    target = appliance["state"].parent / "status-symlink-target"
    target.mkdir()
    evidence = target / "evidence"
    evidence.write_text("unchanged\n")
    target.chmod(0o700)
    before = (target.stat().st_uid, target.stat().st_gid, stat.S_IMODE(target.stat().st_mode))
    runtime_dir.symlink_to(target, target_is_directory=True)
    result = _run(appliance)
    after = (target.stat().st_uid, target.stat().st_gid, stat.S_IMODE(target.stat().st_mode))
    assert result.returncode == 1
    assert before == after
    assert evidence.read_text() == "unchanged\n"
    assert runtime_dir.is_symlink()


def test_d4_2_status_runtime_regular_file_is_rejected(appliance):
    runtime_dir = appliance["volatile_state"]
    runtime_dir.parent.mkdir(parents=True)
    runtime_dir.write_text("not a directory\n")
    result = _run(appliance)
    assert result.returncode == 1
    assert runtime_dir.read_text() == "not a directory\n"
    assert _events(appliance) == []


def test_d4_2_fifo_health_helper_source_is_bounded(appliance):
    assert _run(appliance).returncode == 0
    _clear_events(appliance)
    installer = appliance["payload"] / "bundle/install.sh"
    installer.unlink()
    os.mkfifo(installer)
    # Sourcing a FIFO would block forever. On the later-boot path the LAN probe
    # qualifies the helper first and refuses it at once: status 2 inside its own
    # bound, not the bound's 124/137, and the runtime-health gate never starts.
    calls = _record_timeout_calls(appliance)
    try:
        result = _run(appliance, timeout=60)
    finally:
        (_fake_bin(appliance) / "timeout").unlink()
    lines = calls.read_text().splitlines()
    assert [line.split(":")[:2] for line in lines] == [["CALL", "nodegarden-lan-truth"], ["RC", "nodegarden-lan-truth"]]
    assert lines[1] == "RC:nodegarden-lan-truth:2"
    assert "STATUS:failed:service_convergence_failed" in _committed_statuses(appliance)
    assert "STATUS:ready:" not in _committed_statuses(appliance)
    assert result.returncode == 1


def _replace_health_helper(appliance: dict, shape: str) -> None:
    installer = appliance["payload"] / "bundle/install.sh"
    installer.unlink()
    if shape == "fifo":
        os.mkfifo(installer)
    elif shape == "directory":
        installer.mkdir()
    else:
        installer.write_text("# never sourced\n")
        installer.chmod(0o000)


@pytest.mark.parametrize("shape", ["fifo", "directory", "unreadable"])
def test_d4_2_invalid_health_helper_is_rejected_before_the_deadline(appliance, shape):
    """A non-regular or unreadable helper must fail at once, not at the deadline.

    The guard this covers was previously an AND-list under ``set -e``, which does
    not terminate: the helper was sourced anyway and the failure only surfaced
    when the global readiness budget expired. A generous budget is configured on
    purpose so that consuming it is distinguishable from rejecting immediately.
    """
    if shape == "unreadable" and os.geteuid() == 0:
        pytest.skip("root bypasses the readability check")
    assert _run(appliance).returncode == 0
    _clear_events(appliance)
    _replace_health_helper(appliance, shape)
    appliance["env"]["NODEGARDEN_APPLIANCE_HEALTH_TIMEOUT"] = "20"
    started = time.monotonic()
    result = _run(appliance, timeout=25)
    elapsed = time.monotonic() - started
    assert result.returncode == 1
    assert elapsed < 5, f"invalid helper consumed {elapsed:.2f}s of a 20s budget"
    assert _status_record(appliance)["DETAIL"] == "unexpected_worker_failure"
    assert "STATUS:ready:" not in _committed_statuses(appliance)


def test_d4_2_marker_plus_hung_health_initialization_never_becomes_ready(appliance):
    appliance["env"]["HEALTH_HELPER_INIT_HANG"] = "1"
    _run_bounded_health_failure(appliance)
    assert (appliance["state"] / "bootstrap-complete").is_file()
    assert _status_record(appliance)["DETAIL"] == "runtime_health_timeout"


def test_d4_2_runtime_health_bound_is_the_configured_budget_not_a_constant(appliance):
    """With the 1s cases, a worker that ignores NODEGARDEN_APPLIANCE_HEALTH_TIMEOUT
    and hardcodes any one budget is caught by the recorded timeout argv."""
    appliance["env"]["HEALTH_HELPER_INIT_HANG"] = "1"
    _run_bounded_health_failure(appliance, budget=2)
    assert _status_record(appliance)["DETAIL"] == "runtime_health_timeout"


def test_d4_2_compose_plus_hung_health_initialization_never_becomes_ready(appliance):
    assert _run(appliance).returncode == 0
    _clear_events(appliance)
    appliance["env"]["HEALTH_HELPER_INIT_HANG"] = "1"
    _run_bounded_health_failure(appliance)
    assert any(event.startswith("COMPOSE:") for event in _lifecycle_events(appliance))
    assert _status_record(appliance)["DETAIL"] == "runtime_health_timeout"


@pytest.mark.parametrize("hang", ["HEALTH_API_HANG", "HEALTH_UI_HANG"])
def test_d4_2_hung_runtime_http_gate_is_globally_bounded(appliance, hang):
    appliance["env"][hang] = "1"
    _run_bounded_health_failure(appliance)
    assert (appliance["state"] / "bootstrap-complete").is_file()
    assert _status_record(appliance)["DETAIL"] == "runtime_health_timeout"


@pytest.mark.parametrize(
    ("health", "ui"), [("unhealthy", "1"), ("healthy", "0")],
    ids=["api-unhealthy", "ui-failure"],
)
def test_d4_2_health_gate_refuses_ready(appliance, health, ui):
    appliance["env"].update(HEALTH_API_STATUS=health, HEALTH_UI_OK=ui)
    result = _run_bounded_health_failure(appliance)
    assert _status_record(appliance)["DETAIL"] == "runtime_health_timeout"


def test_d4_2_marker_does_not_make_unhealthy_later_boot_ready(appliance):
    assert _run(appliance).returncode == 0
    _clear_events(appliance)
    appliance["env"]["HEALTH_API_STATUS"] = "degraded"
    result = _run(appliance, timeout=5)
    assert result.returncode == 1
    assert not any(event.startswith("INSTALL:") for event in _lifecycle_events(appliance))
    assert "STATUS:ready:" not in _committed_statuses(appliance)


def test_d4_2_completion_marker_failure_cannot_publish_ready(appliance):
    appliance["state"].write_text("not a directory\n")
    result = _run(appliance)
    assert result.returncode == 1
    assert "STATUS:ready:" not in _committed_statuses(appliance)
    assert _status_record(appliance)["REASON"] == "service_convergence_failed"


def test_d4_2_prior_boot_persistent_ready_cannot_establish_current_readiness(appliance):
    appliance["state"].mkdir()
    (appliance["state"] / "status").write_text(
        "SCHEMA=nodegarden-appliance-status/1\n"
        "STATE=ready\n"
        "BOOT_ID=aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee\n"
        "UPDATED_UTC=2026-09-16T00:00:00Z\n"
        "RETRYABLE=false\nACTION_REQUIRED=none\nDATA_SAFE=unknown\n"
        "SOURCE=converge\nSINCE_UTC=2026-09-16T00:00:00Z\n"
    )
    appliance["env"]["HEALTH_API_STATUS"] = "unhealthy"
    result = _run(appliance, timeout=6)
    assert result.returncode == 1
    assert any(event.startswith("INSTALL:") for event in _lifecycle_events(appliance))
    assert _status_record(appliance)["STATE"] == "failed"


def test_d4_2_same_boot_retry_supersedes_failed_volatile_state(appliance):
    appliance["env"]["INSTALL_BEHAVIOUR"] = "fail"
    assert _run(appliance).returncode == 1
    assert _status_record(appliance)["STATE"] == "failed"
    appliance["env"]["INSTALL_BEHAVIOUR"] = "success"
    _clear_events(appliance)
    assert _run(appliance).returncode == 0
    assert _status_record(appliance)["STATE"] == "ready"
    assert _committed_statuses(appliance)[0] == "STATUS:preparing:"


# --- D4.4.3 worker re-entry --------------------------------------------------
#
# The lifecycle authority is APPLIANCE_FIRST_BOOT_PRESENTATION.md §7: only a
# current-boot volatile `ready` completes Guided First Boot, and
# `bootstrap-complete` selects the later-boot path without being readiness.

BOOT_NEXT = "66666666-7777-4888-9999-aaaaaaaaaaaa"


def _load_status_reader():
    spec = importlib.util.spec_from_file_location(
        "appliance_firstboot_status_reader", REPO_ROOT / "scripts/appliance/status/status.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # Registered before exec_module: @dataclass needs sys.modules[__module__].
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


STATUS_READER = _load_status_reader()


def _boot_id(appliance: dict) -> str:
    return Path(appliance["env"]["NG_STATUS_BOOT_ID_PATH"]).read_text().strip()


def _reboot(appliance: dict, boot_id: str = BOOT_NEXT) -> None:
    """A reboot as the device has one: a new kernel boot id and an empty tmpfs
    /run. /var/lib/nodegarden-appliance (marker and persistent history), the
    install root and Docker's image store survive."""
    Path(appliance["env"]["NG_STATUS_BOOT_ID_PATH"]).write_text(boot_id + "\n")
    shutil.rmtree(appliance["volatile_state"].parent)


def _effective(appliance: dict):
    """What the production D4.0 reader selects for the live boot right now."""
    return STATUS_READER.resolve(
        appliance["volatile_state"] / "status",
        appliance["state"] / "status",
        _boot_id(appliance),
    )


@pytest.mark.parametrize("next_attempt", ["same_boot_restart", "next_boot"])
def test_d4_4_3_health_timeout_after_marker_reenters_by_the_later_boot_path(appliance, next_attempt):
    marker = appliance["state"] / "bootstrap-complete"
    appliance["env"]["HEALTH_UI_OK"] = "0"
    _run_bounded_health_failure(appliance)
    assert [e for e in _events(appliance) if e.startswith("INSTALL:")] == [
        "INSTALL:--mode=appliance:stdin=detached"
    ]
    assert marker.is_file()
    failed = _status_record(appliance)
    assert (failed["STATE"], failed["RETRYABLE"], failed["DETAIL"]) == (
        "failed", "true", "runtime_health_timeout",
    )
    marker_bytes = marker.read_bytes()

    if next_attempt == "next_boot":
        _reboot(appliance)
    _clear_events(appliance)
    appliance["env"].update(HEALTH_UI_OK="1", NODEGARDEN_APPLIANCE_HEALTH_TIMEOUT="2")
    result = _run(appliance)
    assert result.returncode == 0, result.stdout + result.stderr

    # Later-boot path: no `preparing`, no payload verification, image load or
    # installer; the normal compose-up; then the same health/UI gate.
    assert _committed_statuses(appliance) == ["STATUS:starting:", "STATUS:ready:"]
    assert _events(appliance) == [
        f"COMPOSE:{appliance['install']}:compose up -d --pull never"
    ]
    events = _lifecycle_events(appliance)
    compose = next(i for i, event in enumerate(events) if event.startswith("COMPOSE:"))
    assert events.index("STATUS:starting:") < compose < events.index("HEALTH:API")
    assert events.index("HEALTH:UI") < events.index("STATUS:ready:")
    record = _status_record(appliance)
    assert (record["STATE"], record["DETAIL"], record["BOOT_ID"]) == (
        "ready", "ready_after_runtime_health", _boot_id(appliance),
    )
    # The marker is the convergence lifecycle's installation fact, not rewritten
    # by re-entry and not what made this attempt ready.
    assert marker.read_bytes() == marker_bytes


@pytest.mark.parametrize("prior", ["ready", "failed"])
def test_d4_4_3_reboot_derives_current_state_only_from_the_new_boot(appliance, prior):
    first_boot = _boot_id(appliance)
    if prior == "failed":
        # A failure that leaves persistent history. One before the completion
        # marker leaves none: /var/lib/nodegarden-appliance does not exist yet.
        appliance["env"]["HEALTH_UI_OK"] = "0"
        _run_bounded_health_failure(appliance)
        appliance["env"].update(HEALTH_UI_OK="1", NODEGARDEN_APPLIANCE_HEALTH_TIMEOUT="2")
    else:
        assert _run(appliance).returncode == 0
    earlier = _status_record(appliance)
    assert (earlier["STATE"], earlier["BOOT_ID"]) == (prior, first_boot)

    _reboot(appliance)
    assert not appliance["volatile_state"].exists()
    early = _effective(appliance)
    # The earlier boot's verdict is history only: never READY, and -- unlike a
    # same-boot failure -- never a latched FAILED either.
    assert (early.state, early.origin) == ("unknown", "synthetic")
    assert early.history is not None
    assert (early.history.boot_id, early.history.state) == (first_boot, prior)

    _clear_events(appliance)
    if prior == "ready":
        # An earlier READY must not hide this boot's failure.
        appliance["env"]["HEALTH_API_STATUS"] = "unhealthy"
        _run_bounded_health_failure(appliance)
        expected = "failed"
    else:
        # An earlier failure must not block this boot's READY.
        assert _run(appliance).returncode == 0
        assert _committed_statuses(appliance) == ["STATUS:starting:", "STATUS:ready:"]
        expected = "ready"
    # Both earlier boots committed the marker, so this is the later-boot path.
    assert not any(e.startswith("INSTALL:") for e in _events(appliance))

    now = _effective(appliance)
    assert (now.state, now.origin) == (expected, "volatile")
    for path in (appliance["volatile_state"] / "status", appliance["state"] / "status"):
        record = dict(line.split("=", 1) for line in path.read_text().splitlines())
        assert (record["STATE"], record["BOOT_ID"]) == (expected, BOOT_NEXT)


def test_baked_partition_on_larger_disk_waits_before_docker_or_installer(appliance):
    gib = 1024**3
    _set_geometry(
        appliance,
        disk=32 * gib,
        start=256 * 1024**2,
        partition=5 * gib - 256 * 1024**2,
        filesystem=5 * gib - 300 * 1024**2,
    )
    result = _run(appliance)
    assert result.returncode == 21
    assert _events(appliance) == []


def test_grown_partition_with_baked_filesystem_waits_before_docker(appliance):
    gib = 1024**3
    start = 256 * 1024**2
    partition = 32 * gib - start - 512 * 1024
    _set_geometry(
        appliance, disk=32 * gib, start=start, partition=partition, filesystem=5 * gib
    )
    result = _run(appliance)
    assert result.returncode == 21
    assert _events(appliance) == []


def test_grown_partition_and_filesystem_pass_geometry(appliance):
    result = _run(appliance)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _events(appliance)[0] == "VERIFY"


def test_temporarily_unacceptable_filesystem_can_grow_during_wait(appliance):
    fs_bytes = appliance["state"].parent / "root-fs-bytes"
    partition = int(appliance["env"]["NODEGARDEN_APPLIANCE_ROOT_FS_BYTES"]) * 100 // 99
    fs_bytes.write_text(str(partition * 40 // 100))
    grown = fs_bytes.with_suffix(".grown")
    grown.write_text(str(partition * 99 // 100))
    _write_executable(
        Path(appliance["env"]["PATH"].split(os.pathsep)[0]) / "df",
        """#!/usr/bin/env bash
printf '1B-blocks\\n'
cat "$FAKE_ROOT_FS_BYTES_FILE"
""",
    )
    appliance["env"].pop("NODEGARDEN_APPLIANCE_ROOT_FS_BYTES")
    appliance["env"]["FAKE_ROOT_FS_BYTES_FILE"] = str(fs_bytes)
    appliance["env"]["NODEGARDEN_APPLIANCE_ROOTFS_WAIT_INTERVAL"] = "1"
    appliance["env"]["NODEGARDEN_APPLIANCE_ROOTFS_MAX_ATTEMPTS"] = "3"

    tree = appliance["spawn"]()
    # The first size probe must see 40%, even on a slow runner.
    waiting = _await_status(appliance, "waiting", timeout=5)
    assert waiting["DETAIL"] == "rootfs_growth_pending"
    grown.replace(fs_bytes)
    stdout, stderr = tree.proc.communicate(timeout=5)
    assert tree.proc.returncode == 0, stdout + stderr
    assert _events(appliance)[0] == "VERIFY"
    assert _committed_statuses(appliance) == [
        "STATUS:preparing:", "STATUS:waiting:", "STATUS:preparing:",
        "STATUS:starting:", "STATUS:ready:",
    ]


def _failure_state(appliance: dict) -> dict[str, str]:
    path = appliance["state"] / "rootfs-growth-failure"
    return dict(line.split("=", 1) for line in path.read_text().splitlines())


def test_permanently_unacceptable_geometry_terminates_with_persistent_measurements(appliance):
    partition = 30_500_978_688
    filesystem = 12_884_901_888
    start = 256 * 1024**2
    _set_geometry(
        appliance,
        disk=start + partition + 512 * 1024,
        start=start,
        partition=partition,
        filesystem=filesystem,
    )
    result = _run(appliance, timeout=2)
    assert result.returncode == 21
    state = _failure_state(appliance)
    assert state["SCHEMA"] == "nodegarden-appliance-rootfs-failure/1"
    assert state["ACTIVE"] == "true"
    assert state["FAILURE"] == "ROOT_FILESYSTEM_GROWTH_INCOMPLETE"
    assert state["PARTITION_BYTES"] == str(partition)
    assert state["FILESYSTEM_BYTES"] == str(filesystem)
    assert state["ROOT_PARTITION"] == "/dev/mmcblk0p2"
    assert state["PARENT_DISK"] == "/dev/mmcblk0"
    assert _events(appliance) == []


def test_zero_max_attempts_is_rejected_instead_of_restoring_an_infinite_wait(appliance):
    appliance["env"]["NODEGARDEN_APPLIANCE_ROOTFS_MAX_ATTEMPTS"] = "0"
    result = _run(appliance, timeout=2)
    assert result.returncode == 23
    assert "must be a positive integer" in result.stderr
    assert _events(appliance) == []


def test_corrected_geometry_retries_successfully_and_clears_failure(appliance):
    gib = 1024**3
    start = 256 * 1024**2
    partition = 32 * gib - start - 512 * 1024
    _set_geometry(
        appliance, disk=32 * gib, start=start, partition=partition, filesystem=12 * gib
    )
    assert _run(appliance).returncode == 21
    failure = appliance["state"] / "rootfs-growth-failure"
    assert failure.is_file()

    _set_geometry(
        appliance,
        disk=32 * gib,
        start=start,
        partition=partition,
        filesystem=partition * 99 // 100,
    )
    result = _run(appliance)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not failure.exists()
    assert (appliance["state"] / "bootstrap-complete").is_file()


# ---------------------------------------------------------------------------
# Persisting the root-growth diagnostic must never decide the exit status.
#
# The record describes a root filesystem that did not finish growing, and such a
# filesystem may itself be unwritable -- ext4 mounts root with errors=remount-ro.
# The boot that most needs the record is therefore the boot least able to store
# it, so every way the write can fail must still leave the worker refusing
# through its own fail-closed status. That status is 21, which the unit declines
# to restart; any other status is one systemd retries every RestartSec forever,
# which is exactly the unbounded behaviour the bounded wait was meant to end.
# ---------------------------------------------------------------------------

FAILING_GEOMETRY = {
    "disk": 32 * 1024**3,
    "start": 256 * 1024**2,
    "partition": 32 * 1024**3 - 256 * 1024**2 - 512 * 1024,
    "filesystem": 12 * 1024**3,
}

ROOTFS_FAILURE_RECORD_KEYS = {
    "SCHEMA", "ACTIVE", "FAILURE", "OBSERVED_UTC", "ATTEMPTS",
    "ROOT_PARTITION", "PARENT_DISK", "DISK_BYTES", "PARTITION_START_BYTES",
    "PARTITION_BYTES", "PARTITION_END_GAP_BYTES", "FILESYSTEM_BYTES",
    "REQUIRED_FILESYSTEM_PERCENT", "PARTITION_END_TOLERANCE_BYTES",
}


def _restart_prevented_statuses() -> set[int]:
    """Exit statuses the shipped unit refuses to restart."""
    for line in SERVICE.read_text().splitlines():
        if line.startswith("RestartPreventExitStatus="):
            return {int(value) for value in line.split("=", 1)[1].split()}
    raise AssertionError("the unit declares no RestartPreventExitStatus")


def _fake_bin(appliance: dict) -> Path:
    return Path(appliance["env"]["PATH"].split(os.pathsep)[0])


def _break_for_the_diagnostic_only(appliance: dict, command: str) -> None:
    """Fail `command` when it acts on the diagnostic, and only then.

    The rest of the worker keeps the real tool, so a test that breaks
    publication is not also silently breaking image load or the marker.
    """
    real = shutil.which(command, path=os.environ.get("PATH", os.defpath))
    assert real, f"{command} must exist to shadow it"
    _write_executable(
        _fake_bin(appliance) / command,
        f"""#!/usr/bin/env bash
case "$*" in
  *rootfs-growth-failure*)
    printf '{command}: injected failure\\n' >&2
    exit 1
    ;;
esac
exec {real} "$@"
""",
    )


def _leftover_temporaries(state: Path) -> list[Path]:
    return sorted(state.glob(".rootfs-growth-failure.*")) if state.is_dir() else []


def _read_only_state_dir(appliance: dict) -> Path:
    """Point STATE_DIR at a directory that cannot be created, as on a ro root."""
    read_only = appliance["state"].parent / "read-only"
    read_only.mkdir()
    os.chmod(read_only, 0o555)
    appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"] = str(
        read_only / "nodegarden-appliance"
    )
    return read_only


def test_exhausted_wait_persists_a_whole_record_and_still_exits_21(appliance):
    _set_geometry(appliance, **FAILING_GEOMETRY)

    result = _run(appliance, timeout=5)

    assert result.returncode == 21
    record = appliance["state"] / "rootfs-growth-failure"
    assert record.is_file()
    state = _failure_state(appliance)
    # A published record is a whole record: every field, none truncated.
    assert set(state) == ROOTFS_FAILURE_RECORD_KEYS
    assert state["SCHEMA"] == "nodegarden-appliance-rootfs-failure/1"
    assert state["PARTITION_BYTES"] == str(FAILING_GEOMETRY["partition"])
    assert state["FILESYSTEM_BYTES"] == str(FAILING_GEOMETRY["filesystem"])
    assert record.read_text().endswith("\n")
    assert stat.S_IMODE(record.stat().st_mode) == 0o644
    # Publication went through a rename, so nothing half-written was left under
    # a name a reader could pick up.
    assert _leftover_temporaries(appliance["state"]) == []
    assert f"Persistent diagnostic: {record}" in result.stderr
    assert _events(appliance) == []


def test_unwritable_state_directory_still_exits_21_rather_than_restartably(appliance):
    _set_geometry(appliance, **FAILING_GEOMETRY)
    read_only = _read_only_state_dir(appliance)
    state = Path(appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"])
    try:
        result = _run(appliance, timeout=5)
    finally:
        os.chmod(read_only, 0o755)

    assert result.returncode == 21
    assert result.returncode in _restart_prevented_statuses()
    # The persistence failure is surfaced rather than swallowed...
    assert "root-growth diagnostic not persisted" in result.stderr
    # ...and the refusal does not claim a record that was never written.
    assert "No persistent diagnostic was recorded" in result.stderr
    assert "Persistent diagnostic:" not in result.stderr
    assert not state.exists()
    assert _events(appliance) == []


def test_unwritable_state_directory_reaches_neither_docker_nor_installer(appliance):
    """The refusal stays fail-closed: nothing is loaded and nothing installed."""
    _set_geometry(appliance, **FAILING_GEOMETRY)
    read_only = _read_only_state_dir(appliance)
    try:
        tree = appliance["spawn"]()
        stdout, stderr = tree.proc.communicate(timeout=5)
    finally:
        os.chmod(read_only, 0o755)

    assert tree.proc.returncode == 21, stdout + stderr
    assert _events(appliance) == []
    assert tree.installer_pids() == []


def test_temporary_file_creation_failure_still_exits_21(appliance):
    _set_geometry(appliance, **FAILING_GEOMETRY)
    _break_for_the_diagnostic_only(appliance, "mktemp")

    result = _run(appliance, timeout=5)

    assert result.returncode == 21
    assert result.returncode in _restart_prevented_statuses()
    assert "root-growth diagnostic not persisted" in result.stderr
    assert not (appliance["state"] / "rootfs-growth-failure").exists()
    assert _leftover_temporaries(appliance["state"]) == []
    assert _events(appliance) == []


def test_publication_failure_exits_21_and_leaves_nothing_partial(appliance):
    _set_geometry(appliance, **FAILING_GEOMETRY)
    _break_for_the_diagnostic_only(appliance, "mv")

    result = _run(appliance, timeout=5)

    assert result.returncode == 21
    assert result.returncode in _restart_prevented_statuses()
    assert "root-growth diagnostic not persisted" in result.stderr
    # Nothing under the real name, and no abandoned temporary that a later
    # reader or a support bundle could mistake for one.
    assert not (appliance["state"] / "rootfs-growth-failure").exists()
    assert _leftover_temporaries(appliance["state"]) == []
    assert _events(appliance) == []


def test_geometry_corrected_after_a_boot_that_could_not_persist_converges(appliance):
    """A failed diagnostic write leaves nothing behind that blocks the retry."""
    _set_geometry(appliance, **FAILING_GEOMETRY)
    read_only = _read_only_state_dir(appliance)
    try:
        assert _run(appliance, timeout=5).returncode == 21
    finally:
        os.chmod(read_only, 0o755)

    appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"] = str(appliance["state"])
    _set_geometry(
        appliance,
        disk=FAILING_GEOMETRY["disk"],
        start=FAILING_GEOMETRY["start"],
        partition=FAILING_GEOMETRY["partition"],
        filesystem=FAILING_GEOMETRY["partition"] * 99 // 100,
    )
    result = _run(appliance)

    assert result.returncode == 0, result.stdout + result.stderr
    assert _events(appliance)[0] == "VERIFY"
    assert (appliance["state"] / "bootstrap-complete").is_file()
    assert not (appliance["state"] / "rootfs-growth-failure").exists()


def test_every_root_growth_refusal_is_a_status_the_unit_will_not_restart(appliance):
    """Whatever breaks, the worker never exits on a status systemd would retry."""
    _set_geometry(appliance, **FAILING_GEOMETRY)

    observed = {_run(appliance, timeout=5).returncode}

    _break_for_the_diagnostic_only(appliance, "mktemp")
    observed.add(_run(appliance, timeout=5).returncode)

    _break_for_the_diagnostic_only(appliance, "mv")
    observed.add(_run(appliance, timeout=5).returncode)

    read_only = _read_only_state_dir(appliance)
    try:
        observed.add(_run(appliance, timeout=5).returncode)
    finally:
        os.chmod(read_only, 0o755)

    appliance["env"]["NODEGARDEN_APPLIANCE_ROOTFS_MAX_ATTEMPTS"] = "0"
    observed.add(_run(appliance, timeout=5).returncode)

    assert observed == {21, 23}
    assert observed <= _restart_prevented_statuses()


# ---------------------------------------------------------------------------
# D4.2.1 — storage classification hardening.
#
# A read-only filesystem is not a transient convergence failure. Before this
# pass it published `service_convergence_failed` with `RETRYABLE=true` and
# exited 1, which systemd retried every RestartSec forever against a
# filesystem that refused every write the retry made.
#
# The tests below hold two lines at once: a demonstrably read-only mount is
# classified and terminal, and *nothing else* is. EACCES, a missing path, a
# full disk and an ordinary non-zero installer status are different faults
# with different answers, and none of them may be dressed up as this one.
# ---------------------------------------------------------------------------


def _set_readonly_mount(appliance: dict) -> None:
    """Report the root filesystem as read-only, exactly as the kernel would.

    This is the real shape of the fault: on an appliance both the state
    directory and the install root live on `/`, and what ext4 does when it
    gives up on a failing card is flip that one mount to `ro`.
    """
    appliance["mountinfo"].write_text(
        _mountinfo(("/", "ro,noatime", "ro,errors=remount-ro"))
    )


def test_d4_2_1_read_only_storage_is_classified_and_is_not_retryable(appliance):
    """A. The defect the D4.3 source audit found, stated as a contract."""
    _set_readonly_mount(appliance)

    result = _run(appliance, timeout=10)
    record = _status_record(appliance)

    assert record["STATE"] == "failed"
    assert record["REASON"] == "storage_readonly"
    assert record["RETRYABLE"] == "false"
    assert record["SOURCE"] == "converge"
    # The old behaviour, named so a regression is unmistakable.
    assert record["REASON"] != "service_convergence_failed"
    assert not record["DETAIL"].startswith("installer_failed_rc_")
    assert result.returncode == 21


def test_d4_2_1_read_only_root_is_terminal_even_when_destinations_are_writable(appliance):
    """A read-only `/` is the fault, wherever the destinations happen to live.

    The state directory and install root are placed on deeper read-write
    mounts, so their own checks pass. The root filesystem is still broken, and
    convergence must not report anything but storage_readonly for it.
    """
    state = Path(appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"])
    install = Path(appliance["env"]["NODEGARDEN_BASE"])
    state.mkdir(parents=True, exist_ok=True)
    install.mkdir(parents=True, exist_ok=True)
    appliance["mountinfo"].write_text(
        _mountinfo(
            ("/", "ro,noatime", "ro,errors=remount-ro"),
            (str(state.resolve()), "rw,noatime", "rw"),
            (str(install.resolve()), "rw,noatime", "rw"),
        )
    )

    result = _run(appliance, timeout=10)
    record = _status_record(appliance)

    assert record["STATE"] == "failed"
    assert record["REASON"] == "storage_readonly"
    assert record["RETRYABLE"] == "false"
    assert record["ACTION_REQUIRED"] == "required"
    assert record["DATA_SAFE"] == "unknown"
    assert "read-only at /;" in result.stderr + result.stdout
    assert result.returncode == 21


def test_d4_2_1_read_only_storage_exit_is_one_systemd_will_not_restart(appliance):
    """B. Terminal in systemd's terms, not only in the record's."""
    _set_readonly_mount(appliance)

    result = _run(appliance, timeout=10)

    assert result.returncode in _restart_prevented_statuses()
    # No new exit-code family: 21 is the worker's existing storage terminal.
    assert result.returncode == 21


def test_d4_2_1_terminal_record_is_published_before_the_worker_exits(appliance):
    """C. The record exists by the time the process is gone."""
    _set_readonly_mount(appliance)

    result = _run(appliance, timeout=10)

    # _run has already reaped the worker, so a record readable now was
    # committed before exit rather than after it.
    assert (appliance["volatile_state"] / "status").is_file()
    assert _committed_statuses(appliance) == ["STATUS:failed:storage_readonly"]
    assert result.returncode == 21


def test_d4_2_1_data_safe_is_not_upgraded_by_the_classification(appliance):
    """D. Production cannot prove the card's contents survived, so it says so."""
    _set_readonly_mount(appliance)

    _run(appliance, timeout=10)

    assert _status_record(appliance)["DATA_SAFE"] == "unknown"
    assert _status_record(appliance)["ACTION_REQUIRED"] == "required"


def test_d4_2_1_read_only_storage_attempts_no_write_heavy_recovery(appliance):
    """No installer, no image load, no compose: the card is already failing."""
    _set_readonly_mount(appliance)

    _run(appliance, timeout=10)

    assert _events(appliance) == []


def test_d4_2_1_degraded_mount_during_convergence_is_still_terminal(appliance):
    """The card can fail after the preflight passed; the guard still catches it.

    The installer flips the reported mount state mid-run, which is what
    `errors=remount-ro` does when ext4 gives up part way through a write.
    """
    degraded = appliance["state"].parent / "degraded.mountinfo"
    degraded.write_text(_mountinfo(("/", "ro,noatime", "ro,errors=remount-ro")))
    hook = appliance["state"].parent / "degrade-mount"
    _write_executable(
        hook, f'#!/usr/bin/env bash\ncp {shlex.quote(str(degraded))} "$1"\n'
    )
    appliance["env"]["INSTALL_BEHAVIOUR"] = "fail"
    appliance["env"]["INSTALL_DEGRADE_HOOK"] = str(hook)

    result = _run(appliance, timeout=10)
    record = _status_record(appliance)

    # The installer really did run and really did fail...
    assert any(event.startswith("INSTALL:") for event in _events(appliance))
    # ...and the failure was reclassified rather than reported as transient.
    assert record["REASON"] == "storage_readonly"
    assert record["RETRYABLE"] == "false"
    assert result.returncode == 21


def test_d4_2_1_unpublishable_read_only_verdict_stays_fail_closed(appliance):
    """The D4.2 invariant survives the new path.

    A terminal record that could not be published must not become a terminal
    *exit*: systemd would stop a unit whose status nobody can read. It falls
    back to the restartable 1, exactly as every other terminal verdict does.
    """
    _set_readonly_mount(appliance)
    appliance["env"]["STATUS_VOLATILE_FAIL_ON"] = "failed"

    result = _run(appliance, timeout=10)

    assert result.returncode == 1
    assert result.returncode not in _restart_prevented_statuses()
    assert _committed_statuses(appliance) == []
    assert "STATUS_ATTEMPT:failed:storage_readonly" in _lifecycle_events(appliance)


def test_d4_2_1_read_only_verdict_survives_unwritable_history(appliance):
    """Persistent history is allowed to fail; the verdict is not downgraded."""
    _set_readonly_mount(appliance)
    # The persistent tier lives on the filesystem that just went read-only, so
    # this is not a contrived failure -- it is the normal shape of the fault.
    appliance["env"]["NODEGARDEN_APPLIANCE_STATUS_PERSISTENT_PATH"] = str(
        appliance["state"].parent / "no-such-directory" / "status"
    )

    result = _run(appliance, timeout=10)
    record = _status_record(appliance)

    assert record["REASON"] == "storage_readonly"
    assert record["RETRYABLE"] == "false"
    assert result.returncode == 21
    assert "history not persisted" in result.stderr


def test_d4_2_1_generic_installer_failure_is_still_service_convergence_failed(appliance):
    """E. The ordinary case keeps its ordinary answer."""
    appliance["env"]["INSTALL_BEHAVIOUR"] = "fail"
    appliance["env"]["INSTALL_FAIL_RC"] = "7"

    result = _run(appliance, timeout=10)
    record = _status_record(appliance)

    assert record["REASON"] == "service_convergence_failed"
    assert record["DETAIL"] == "installer_failed_rc_7"
    assert record["RETRYABLE"] == "true"
    assert result.returncode == 1


@pytest.mark.parametrize(
    "setup, detail",
    [
        ({"INSTALL_BEHAVIOUR": "fail", "INSTALL_FAIL_RC": "7"}, "installer_failed_rc_7"),
        ({"DOCKER_UNAVAILABLE": "1"}, "docker_unavailable"),
    ],
)
def test_d4_2_1_retryable_failures_remain_retryable(appliance, setup, detail):
    """F. Nothing that was retryable quietly became terminal."""
    appliance["env"].update(setup)

    result = _run(appliance, timeout=10)
    record = _status_record(appliance)

    assert record["RETRYABLE"] == "true"
    assert record["DETAIL"] == detail
    assert record["ACTION_REQUIRED"] == "none"
    assert result.returncode == 1
    assert result.returncode not in _restart_prevented_statuses()


def test_d4_2_1_payload_invalid_behaviour_is_unchanged(appliance):
    """G. Payload verification keeps its own fail-closed verdict and exit."""
    appliance["env"]["VERIFY_FAIL"] = "1"

    result = _run(appliance, timeout=10)
    record = _status_record(appliance)

    assert record["REASON"] == "payload_invalid"
    assert record["DETAIL"] == "payload_invalid"
    assert record["RETRYABLE"] == "false"
    assert record["ACTION_REQUIRED"] == "required"
    assert result.returncode == 20


def test_d4_2_1_readonly_preflight_precedes_payload_verification(appliance):
    """Ordering: the read-only preflight runs before payload verification.

    With both faults present, read-only storage is caught first, payload
    verification is never executed, and the record names storage_readonly.
    """
    _set_readonly_mount(appliance)
    appliance["env"]["VERIFY_FAIL"] = "1"

    result = _run(appliance, timeout=10)

    assert _status_record(appliance)["REASON"] == "storage_readonly"
    assert "VERIFY" not in _events(appliance)
    assert result.returncode == 21


def test_d4_2_1_permission_only_failure_is_not_called_read_only_storage(appliance):
    """H. EACCES is not EROFS, and the record must not confuse them."""
    read_only = _read_only_state_dir(appliance)
    try:
        result = _run(appliance, timeout=10)
        record = _status_record(appliance)
    finally:
        os.chmod(read_only, 0o755)

    # A state directory the worker cannot create because of its mode is a
    # permission fault. It keeps exactly the answer D4.2 already gave it --
    # a retryable convergence failure -- because chmod can be undone and a
    # retry can genuinely succeed. Only MS_RDONLY is storage_readonly.
    assert record["REASON"] == "service_convergence_failed"
    assert record["REASON"] != "storage_readonly"
    assert record["DETAIL"] != "storage_readonly"
    assert record["RETRYABLE"] == "true"
    assert result.returncode == 1
    assert result.returncode not in _restart_prevented_statuses()


def test_d4_2_1_unrelated_installer_statuses_are_not_read_only_storage(appliance):
    """I. An arbitrary non-zero child status stays what it is."""
    for child_rc in ("2", "7", "20", "23", "255"):
        _clear_events(appliance)
        appliance["env"]["INSTALL_BEHAVIOUR"] = "fail"
        appliance["env"]["INSTALL_FAIL_RC"] = child_rc

        result = _run(appliance, timeout=10)
        record = _status_record(appliance)

        assert record["REASON"] == "service_convergence_failed", child_rc
        assert record["DETAIL"] == f"installer_failed_rc_{child_rc}", child_rc
        assert record["RETRYABLE"] == "true", child_rc
        assert result.returncode == 1, child_rc


@pytest.mark.parametrize(
    "message",
    ["No space left on device", "Input/output error", "Read-only file system"],
)
def test_d4_2_1_installer_error_text_is_not_read_only_storage(appliance, message):
    """ENOSPC and EIO are other faults, and stderr is never parsed.

    Even the literal EROFS message is not evidence while mountinfo says the
    storage is writable: only the kernel's mount state classifies.
    """
    hook = appliance["state"].parent / "say-error"
    _write_executable(
        hook, f"#!/usr/bin/env bash\nprintf '%s\\n' {shlex.quote(message)} >&2\n"
    )
    appliance["env"]["INSTALL_DEGRADE_HOOK"] = str(hook)
    appliance["env"]["INSTALL_BEHAVIOUR"] = "fail"
    appliance["env"]["INSTALL_FAIL_RC"] = "7"

    result = _run(appliance, timeout=10)
    record = _status_record(appliance)

    assert message in result.stderr + result.stdout
    assert record["REASON"] == "service_convergence_failed"
    assert record["DETAIL"] == "installer_failed_rc_7"
    assert record["RETRYABLE"] == "true"
    assert result.returncode == 1


@pytest.mark.parametrize("variable", ["NODEGARDEN_APPLIANCE_STATE_DIR", "NODEGARDEN_BASE"])
def test_d4_2_1_read_only_destination_is_terminal_when_root_is_writable(appliance, variable):
    """C. A destination on its own read-only mount is caught end to end."""
    destination = Path(appliance["env"][variable])
    destination.mkdir(parents=True, exist_ok=True)
    destination = destination.resolve()
    appliance["mountinfo"].write_text(
        _mountinfo(("/", "rw,noatime", "rw"), (str(destination), "ro,noatime", "ro"))
    )

    result = _run(appliance, timeout=10)
    record = _status_record(appliance)

    assert record["STATE"] == "failed"
    assert record["REASON"] == "storage_readonly"
    assert record["RETRYABLE"] == "false"
    assert record["ACTION_REQUIRED"] == "required"
    assert record["DATA_SAFE"] == "unknown"
    assert f"read-only at {destination};" in result.stderr + result.stdout
    assert _events(appliance) == []
    assert result.returncode == 21


# ── The classifier itself ──────────────────────────────────────


def _classify(appliance: dict, mountinfo_text: str, path: str) -> tuple[int, str]:
    """Run the worker's own classifier against one mountinfo, in isolation."""
    appliance["mountinfo"].write_text(mountinfo_text)
    probe = appliance["state"].parent / "classify-probe.sh"
    _write_executable(
        probe,
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        # Source the worker without running it: `main` is the last line, so
        # everything above it is definitions.
        f'eval "$(sed \'$d\' {shlex.quote(str(SCRIPT))})"\n'
        f'if mount_is_readonly {shlex.quote(path)}; then\n'
        '  printf "READONLY %s\\n" "$NG_READONLY_MOUNT"\n'
        "else\n"
        '  printf "NOT_READONLY\\n"\n'
        "fi\n",
    )
    result = subprocess.run(
        [str(probe)], env=appliance["env"], text=True, capture_output=True, timeout=10,
    )
    return result.returncode, result.stdout.strip()


def test_d4_2_1_classifier_picks_the_longest_matching_mount(appliance):
    """A read-only mount deeper than a writable one still decides the answer."""
    target = appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"]
    Path(target).mkdir(parents=True, exist_ok=True)
    rc, out = _classify(
        appliance,
        _mountinfo(
            ("/", "rw,noatime", "rw"),
            (target, "ro,noatime", "rw"),
        ),
        target,
    )
    assert rc == 0
    assert out == f"READONLY {target}"


def test_d4_2_1_classifier_ignores_a_read_only_mount_that_is_not_an_ancestor(appliance):
    """A read-only mount elsewhere on the machine is not this path's problem."""
    target = appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"]
    rc, out = _classify(
        appliance,
        _mountinfo(("/", "rw,noatime", "rw"), ("/mnt/backup", "ro,noatime", "ro")),
        target,
    )
    assert rc == 0
    assert out == "NOT_READONLY"


def test_d4_2_1_classifier_reads_a_read_only_superblock(appliance):
    """A writable bind over a read-only filesystem still refuses writes."""
    target = appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"]
    rc, out = _classify(
        appliance, _mountinfo(("/", "rw,noatime", "ro,errors=remount-ro")), target
    )
    assert rc == 0
    assert out == "READONLY /"


def test_d4_2_1_classifier_takes_the_later_entry_for_a_repeated_mount_point(appliance):
    """For a repeated mount point the later mountinfo entry is the one used."""
    target = appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"]
    rc, out = _classify(
        appliance,
        _mountinfo(("/", "ro,noatime", "ro"), ("/", "rw,noatime", "rw")),
        target,
    )
    assert rc == 0
    assert out == "NOT_READONLY"


def test_d4_2_1_classifier_is_not_fooled_by_a_read_only_substring(appliance):
    """An option that merely starts with `ro` is not `ro`."""
    target = appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"]
    rc, out = _classify(
        appliance, _mountinfo(("/", "rw,rootcontext=x,nosuid", "rw,grpid")), target
    )
    assert rc == 0
    assert out == "NOT_READONLY"


def test_d4_2_1_classifier_matches_whole_path_components(appliance):
    """`/x/stat` is a string prefix of `/x/state`, not an ancestor of it."""
    target = appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"]
    Path(target).mkdir(parents=True, exist_ok=True)
    target = str(Path(target).resolve())
    rc, out = _classify(
        appliance,
        _mountinfo(("/", "rw,noatime", "rw"), (target[:-1], "ro,noatime", "ro")),
        target,
    )
    assert rc == 0
    assert out == "NOT_READONLY"


def test_d4_2_1_classifier_decodes_octal_escaped_mount_points(appliance):
    """mountinfo writes a space in a mount point as `\\040`."""
    target = appliance["state"].parent / "with space"
    target.mkdir()
    target = target.resolve()
    escaped = str(target).replace(" ", "\\040")
    rc, out = _classify(
        appliance,
        _mountinfo(("/", "rw,noatime", "rw"), (escaped, "ro,noatime", "ro")),
        str(target),
    )
    assert rc == 0
    assert out == f"READONLY {target}"


def test_d4_2_1_classifier_resolves_a_path_that_does_not_exist_yet(appliance):
    """The mount that would hold a directory decides, before it is created."""
    state = appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"]
    Path(state).mkdir(parents=True, exist_ok=True)
    target = state + "/not/created/yet"
    rc, out = _classify(
        appliance,
        _mountinfo(
            ("/", "rw,noatime", "rw"),
            (appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"], "ro,noatime", "ro"),
        ),
        target,
    )
    assert rc == 0
    assert out.startswith("READONLY ")


def test_d4_2_1_unreadable_mountinfo_does_not_invent_readonly(appliance):
    """Unreadable mount state means only that read-only was not proven.

    It says nothing about whether the storage is writable. This classifier's
    job is to prove a specific fault, and an unproven one must fall through to
    the ordinary convergence answer rather than manufacture a terminal verdict.
    """
    appliance["env"]["NODEGARDEN_APPLIANCE_MOUNTINFO"] = str(
        appliance["state"].parent / "absent-mountinfo"
    )
    target = appliance["env"]["NODEGARDEN_APPLIANCE_STATE_DIR"]
    rc, out = _classify(appliance, MOUNTINFO_RW_ROOT, target)
    assert rc == 0
    assert out == "NOT_READONLY"


# ── Against a genuine read-only mount ──────────────────────────


def _userns_mounts_available() -> bool:
    """Whether this machine lets an unprivileged process make a real ro mount."""
    if not shutil.which("unshare"):
        return False
    probe = subprocess.run(
        ["unshare", "-U", "-r", "-m", "true"], capture_output=True, timeout=30,
    )
    return probe.returncode == 0


@pytest.mark.skipif(
    not _userns_mounts_available(),
    reason="unprivileged user + mount namespaces are unavailable here",
)
def test_d4_2_1_classifier_agrees_with_a_real_read_only_mount(appliance, tmp_path):
    """The classifier against real kernel mount state, not a written fixture.

    chmod produces EACCES; this produces EROFS. The two are different faults,
    and the whole point of D4.2.1 is that only the second one is classified
    here -- so at least one test has to face the real thing.
    """
    real = tmp_path / "real-ro"
    real.mkdir()
    probe = tmp_path / "probe.sh"
    _write_executable(
        probe,
        "#!/usr/bin/env bash\n"
        "set -uo pipefail\n"
        f'mount --bind {shlex.quote(str(real))} {shlex.quote(str(real))}\n'
        f'mount -o remount,bind,ro {shlex.quote(str(real))}\n'
        # Prove the mount really refuses writes before asking the classifier.
        f'if : > {shlex.quote(str(real / "w"))} 2>/dev/null; then\n'
        '  printf "MOUNT_NOT_READONLY\\n"; exit 1\n'
        "fi\n"
        "export NODEGARDEN_APPLIANCE_MOUNTINFO=/proc/self/mountinfo\n"
        f'eval "$(sed \'$d\' {shlex.quote(str(SCRIPT))})"\n'
        f'if mount_is_readonly {shlex.quote(str(real))}; then\n'
        '  printf "READONLY %s\\n" "$NG_READONLY_MOUNT"\n'
        "else\n"
        '  printf "WRITABLE\\n"\n'
        "fi\n"
        # And the sibling directory, on the same real mount namespace, is not.
        f'if mount_is_readonly {shlex.quote(str(tmp_path))}; then\n'
        '  printf "SIBLING_READONLY\\n"\n'
        "else\n"
        '  printf "SIBLING_WRITABLE\\n"\n'
        "fi\n",
    )
    result = subprocess.run(
        ["unshare", "-U", "-r", "-m", str(probe)],
        env=appliance["env"], text=True, capture_output=True, timeout=60,
    )
    lines = result.stdout.split()
    assert result.returncode == 0, result.stdout + result.stderr
    assert lines[0] == "READONLY", result.stdout
    assert lines[1] == str(real), result.stdout
    assert "SIBLING_WRITABLE" in result.stdout, result.stdout

@pytest.mark.parametrize(
    ("source", "root_name", "parent_name"),
    [
        ("/dev/mmcblk0p2", "mmcblk0p2", "mmcblk0"),
        ("/dev/sda2", "sda2", "sda"),
    ],
)
def test_device_discovery_uses_block_relationships_not_name_slicing(
    appliance, source, root_name, parent_name
):
    appliance["env"].update(
        {
            "FAKE_ROOT_SOURCE": source,
            "FAKE_ROOT_KNAME": root_name,
            "FAKE_PARENT_KNAME": parent_name,
        }
    )
    gib = 1024**3
    start = 256 * 1024**2
    partition = 32 * gib - start - 512 * 1024
    _set_geometry(
        appliance,
        disk=32 * gib,
        start=start,
        partition=partition,
        filesystem=partition * 99 // 100,
    )
    result = _run(appliance)
    assert result.returncode == 0, result.stdout + result.stderr
    assert len([event for event in _events(appliance) if event.startswith("LOAD:")]) == 4


@pytest.mark.parametrize("failure", ["FINDMNT_FAIL", "LSBLK_FAIL"])
def test_geometry_command_failure_fails_closed_before_docker(appliance, failure):
    appliance["env"][failure] = "1"
    result = _run(appliance)
    assert result.returncode == 21
    assert _events(appliance) == []


def test_inconsistent_geometry_fails_closed_before_docker(appliance):
    gib = 1024**3
    _set_geometry(
        appliance,
        disk=32 * gib,
        start=31 * gib,
        partition=2 * gib,
        filesystem=2 * gib,
    )
    result = _run(appliance)
    assert result.returncode == 21
    assert _events(appliance) == []


def test_insufficient_space_fails_before_any_image_load(appliance):
    appliance["env"]["NODEGARDEN_APPLIANCE_ROOT_AVAILABLE_BYTES"] = "1999"
    result = _run(appliance)
    assert result.returncode == 21
    assert _events(appliance) == ["VERIFY"]


def test_corrupt_payload_fails_before_docker_mutation(appliance):
    appliance["env"]["VERIFY_FAIL"] = "1"
    result = _run(appliance)
    assert result.returncode == 20
    assert _events(appliance) == ["VERIFY"]


def test_clean_first_boot_loads_four_then_installs_and_marks_complete(appliance):
    result = _run(appliance)
    assert result.returncode == 0, result.stdout + result.stderr
    events = _events(appliance)
    assert events[:5] == ["VERIFY", "LOAD:hub", "LOAD:frontend", "LOAD:influxdb", "LOAD:mosquitto"]
    assert events[5] == "INSTALL:--mode=appliance:stdin=detached"
    marker = appliance["state"] / "bootstrap-complete"
    assert marker.exists()
    assert "PAYLOAD_CANDIDATE=d3.3-test" in marker.read_text()
    assert f"SOURCE_HEAD={SOURCE_HEAD}" in marker.read_text()


def _await_installer(appliance: dict, *, timeout: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not any(
        event.startswith("INSTALL:") for event in _events(appliance)
    ):
        time.sleep(0.05)


def test_networkless_installer_can_remain_active_without_console(appliance):
    appliance["env"]["INSTALL_BEHAVIOUR"] = "wait"
    tree = appliance["spawn"]()
    _await_installer(appliance)
    assert tree.proc.poll() is None, "the network-waiting worker should remain active"
    assert tree.installer_pids(), "the networkless installer should still be running"
    assert _events(appliance)[-1].endswith("stdin=detached")
    assert not (appliance["state"] / "bootstrap-complete").exists()
    # Release the whole tree, not just the foreground convergence process: the
    # installer is a child, and terminating only the parent orphans it.
    tree.stop()
    assert not tree.alive()


# --- lifecycle regression coverage ----------------------------------------

_NESTED_CONFTEST = """\
import sys

sys.path.insert(0, {tests_dir!r})
from test_appliance_firstboot import appliance  # noqa: F401  fixture re-export
"""

_NESTED_TEST = """\
import os
from pathlib import Path

import test_appliance_firstboot as firstboot


def test_worker_is_left_running_for_the_fixture_to_release(appliance):
    appliance["env"]["INSTALL_BEHAVIOUR"] = "wait"
    tree = appliance["spawn"]()
    firstboot._await_installer(appliance)
    assert tree.installer_pids(), "nested worker never reached the installer"
    Path(os.environ["NESTED_PGID_FILE"]).write_text(str(tree.pgid))
    {ending}
"""


def _run_nested_firstboot_test(appliance, tmp_path: Path, *, ending: str):
    """Run one throwaway test against the real `appliance` fixture, out of process.

    Returns the nested run's exit status, its output, and the process group id
    the nested test deliberately left running.
    """
    nested = tmp_path / "nested"
    nested.mkdir()
    tests_dir = str(Path(__file__).resolve().parent)
    (nested / "conftest.py").write_text(_NESTED_CONFTEST.format(tests_dir=tests_dir))
    (nested / "test_nested_lifecycle.py").write_text(_NESTED_TEST.format(ending=ending))
    pgid_file = nested / "pgid"
    env = dict(os.environ)
    env["NESTED_PGID_FILE"] = str(pgid_file)
    env["PYTHONPATH"] = os.pathsep.join(
        [tests_dir, env["PYTHONPATH"]] if env.get("PYTHONPATH") else [tests_dir]
    )
    runner = appliance["owned"].spawn(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         str(nested / "test_nested_lifecycle.py")],
        env=env,
        cwd=str(nested),
    )
    stdout, stderr = runner.proc.communicate(timeout=180)
    assert pgid_file.exists(), "nested run never reported an owned group\n" + stdout + stderr
    return runner.proc.returncode, stdout + stderr, int(pgid_file.read_text())


def test_releasing_an_owned_tree_also_removes_the_installer_child(appliance):
    """A. Normal success: cleanup takes the installer child with it."""
    appliance["env"]["INSTALL_BEHAVIOUR"] = "wait"
    tree = appliance["spawn"]()
    _await_installer(appliance)
    installers = tree.installer_pids()
    assert installers, "expected a live install.sh --mode=appliance child"
    assert tree.pgid not in (0, os.getpgrp()), "the tree must own a dedicated group"
    tree.stop()
    assert tree.proc.returncode is not None, "the foreground worker must be reaped"
    assert not tree.alive(), "no member of the owned group may survive"
    for pid in installers:
        assert "install.sh --mode=appliance" not in _pid_cmdline(pid)


def test_fixture_teardown_releases_a_worker_the_test_body_left_running(appliance, tmp_path):
    """B. The fixture is the safety net when a test body stops short."""
    status, output, inner_pgid = _run_nested_firstboot_test(
        appliance, tmp_path, ending="pass  # deliberately no cleanup here"
    )
    assert status == 0, output
    assert not _release_reported_group(inner_pgid), (
        "fixture teardown must release the tree the test body left running"
    )


def test_releasing_an_already_exited_tree_is_harmless_and_repeatable(appliance):
    """C. Cleanup of a tree that is already gone must not raise."""
    tree = appliance["spawn"](["true"])
    assert tree.proc.wait(timeout=5) == 0
    assert not tree.alive()
    tree.stop()
    tree.stop()  # idempotent
    assert tree.proc.returncode == 0


def test_fixture_teardown_still_runs_when_the_test_body_fails(appliance, tmp_path):
    """D. A failing or raising test still gives up its owned tree."""
    status, output, inner_pgid = _run_nested_firstboot_test(
        appliance, tmp_path,
        ending='raise AssertionError("deliberate lifecycle failure")',
    )
    assert status != 0, output
    assert "deliberate lifecycle failure" in output
    assert not _release_reported_group(inner_pgid), (
        "fixture teardown must release the tree even when the test raises"
    )


def test_releasing_an_owned_tree_leaves_an_unrelated_group_alone(appliance):
    """E. Ownership safety: only the tracked group is ever signalled."""
    appliance["env"]["INSTALL_BEHAVIOUR"] = "wait"
    sentinel = subprocess.Popen(
        ["sleep", "60"], start_new_session=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        tree = appliance["spawn"]()
        _await_installer(appliance)
        assert tree.installer_pids()
        assert tree.pgid != sentinel.pid, "sentinel must be in its own group"
        tree.stop()
        assert not tree.alive()
        assert sentinel.poll() is None, "cleanup must not reach an unrelated group"
        assert _group_members(sentinel.pid) == [sentinel.pid]
    finally:
        sentinel.kill()
        sentinel.wait(timeout=5)


def test_the_harness_never_uses_broad_process_cleanup():
    """F. No process-name sweep, and no unscoped signal, may select a target."""
    source = Path(__file__).read_text()
    # Spelled in halves so this guard cannot match its own source text.
    group_signal = "os.kill" + "pg("
    scan = "_group" + "_members"
    for pattern in (
        "pk" + "ill",
        "kill" + "all",
        "os.kill" + "(",        # never signal a pid found by discovery
        group_signal + "0",     # never the caller's own group
        group_signal + "-1",    # never every process on the host
    ):
        assert pattern not in source, f"broad process cleanup: {pattern}"
    assert source.count(group_signal) == 1, "group signalling needs one guarded call site"
    arguments = set(re.findall(r"(?<!def )" + scan + r"\(([^)]*)\)", source))
    assert arguments <= {"pgid", "self.pgid", "sentinel.pid"}, (
        f"the process scan must stay keyed on a tracked group: {arguments}"
    )


def test_partial_load_skips_exact_images_and_loads_only_missing(appliance):
    (appliance["docker_state"] / "hub").write_text(
        MANIFEST_DIGESTS["hub"] + " linux/arm64\n"
    )
    result = _run(appliance)
    assert result.returncode == 0
    loads = [e for e in _events(appliance) if e.startswith("LOAD:")]
    assert loads == ["LOAD:frontend", "LOAD:influxdb", "LOAD:mosquitto"]


def test_wrong_content_under_expected_tag_is_replaced_and_verified(appliance):
    (appliance["docker_state"] / "hub").write_text(
        "sha256:" + "9" * 64 + " linux/arm64\n"
    )
    result = _run(appliance)
    assert result.returncode == 0
    assert "LOAD:hub" in _events(appliance)
    assert (appliance["docker_state"] / "hub").read_text().strip() == (
        MANIFEST_DIGESTS["hub"] + " linux/arm64"
    )


def test_config_digest_is_not_accepted_as_loaded_image_identity(appliance):
    (appliance["docker_state"] / "hub").write_text(
        IMAGES["hub"][1] + " linux/arm64\n"
    )
    result = _run(appliance)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "LOAD:hub" in _events(appliance)
    assert (appliance["docker_state"] / "hub").read_text().strip() == (
        MANIFEST_DIGESTS["hub"] + " linux/arm64"
    )


def test_inspect_error_before_load_attempts_the_qualified_archive(appliance):
    (appliance["docker_state"] / "hub.inspect-error").touch()
    result = _run(appliance)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "LOAD:hub" in _events(appliance)


def _assert_identity_failure_stops_progression(appliance: dict) -> None:
    result = _run(appliance)
    assert result.returncode == 22, result.stdout + result.stderr
    assert [event for event in _events(appliance) if event.startswith("LOAD:")] == [
        "LOAD:hub"
    ]
    assert not any(event.startswith("INSTALL:") for event in _events(appliance))
    assert not (appliance["state"] / "bootstrap-complete").exists()


def test_inspect_error_after_load_fails_closed_with_exit_22(appliance):
    appliance["env"]["FAKE_LOAD_INSPECT_ERROR_NAME"] = "hub"
    _assert_identity_failure_stops_progression(appliance)


def test_missing_image_after_load_fails_closed_with_exit_22(appliance):
    appliance["env"]["FAKE_LOAD_MISSING_NAME"] = "hub"
    _assert_identity_failure_stops_progression(appliance)


@pytest.mark.parametrize(
    "observed",
    [
        "",
        "<no value> linux/arm64",
        MANIFEST_DIGESTS["hub"],
        MANIFEST_DIGESTS["hub"] + " linux/arm64 extra",
        MANIFEST_DIGESTS["hub"] + " linux/arm64 ",
        "SHA256:" + "a" * 64 + " linux/arm64",
    ],
)
def test_malformed_inspect_output_after_load_fails_closed(appliance, observed):
    appliance["env"].update(
        {"FAKE_LOAD_OVERRIDE_NAME": "hub", "FAKE_LOAD_OVERRIDE_VALUE": observed}
    )
    _assert_identity_failure_stops_progression(appliance)


def test_wrong_manifest_after_load_fails_closed_with_exit_22(appliance):
    appliance["env"].update(
        {
            "FAKE_LOAD_OVERRIDE_NAME": "hub",
            "FAKE_LOAD_OVERRIDE_VALUE": "sha256:" + "9" * 64 + " linux/arm64",
        }
    )
    _assert_identity_failure_stops_progression(appliance)


@pytest.mark.parametrize("platform", ["linux/amd64", "freebsd/arm64"])
def test_wrong_platform_after_load_fails_closed_with_exit_22(appliance, platform):
    appliance["env"].update(
        {
            "FAKE_LOAD_OVERRIDE_NAME": "hub",
            "FAKE_LOAD_OVERRIDE_VALUE": MANIFEST_DIGESTS["hub"] + " " + platform,
        }
    )
    _assert_identity_failure_stops_progression(appliance)


def test_docker_load_failure_stays_retryable_and_stops_progression(appliance):
    appliance["env"]["FAKE_LOAD_FAIL_NAME"] = "hub"
    result = _run(appliance)
    assert result.returncode == 1
    assert result.returncode != 22
    assert [event for event in _events(appliance) if event.startswith("LOAD:")] == [
        "LOAD:hub"
    ]
    assert not any(event.startswith("INSTALL:") for event in _events(appliance))


def test_worker_uses_one_manifest_descriptor_verifier_without_platform_resolution():
    source = SCRIPT.read_text()
    ensure_images = source.split("ensure_images() {", 1)[1].split(
        "write_completion_marker() {", 1
    )[0]
    assert "{{.Descriptor.digest}} {{.Os}}/{{.Architecture}}" in source
    assert "CONFIG_DIGEST" not in ensure_images
    assert 'payload_mf "$name" MANIFEST_DIGEST' in ensure_images
    assert "--platform" not in ensure_images
    assert ensure_images.count('actual="$(inspect_image "$ref" || true)"') == 2
    assert ensure_images.count('[ "$actual" = "${expected} linux/arm64" ]') == 2


def test_installer_failure_leaves_no_marker_and_rerun_resumes(appliance):
    appliance["env"]["INSTALL_BEHAVIOUR"] = "fail"
    assert _run(appliance).returncode == 1
    assert not (appliance["state"] / "bootstrap-complete").exists()
    appliance["env"]["INSTALL_BEHAVIOUR"] = "success"
    assert _run(appliance).returncode == 0
    assert [e for e in _events(appliance) if e.startswith("LOAD:")] == [
        "LOAD:hub", "LOAD:frontend", "LOAD:influxdb", "LOAD:mosquitto"
    ]
    assert len([e for e in _events(appliance) if e.startswith("INSTALL:")]) == 2


def test_completion_marker_written_by_writer_is_accepted_by_reader(appliance):
    assert _run(appliance).returncode == 0
    appliance["event_log"].write_text("")
    assert _run(appliance).returncode == 0
    assert _events(appliance) == [
        f"COMPOSE:{appliance['install']}:compose up -d --pull never"
    ]


@pytest.mark.parametrize(
    "source_head",
    ["a" * 39, "a" * 41, "a" * 64, "A" * 40, "g" * 40, "d095f9a"],
)
def test_malformed_completion_marker_source_identity_is_rejected(appliance, source_head):
    state = appliance["state"]
    state.mkdir()
    (state / "bootstrap-complete").write_text(
        "SCHEMA=nodegarden-appliance-state/1\n"
        "PAYLOAD_CANDIDATE=d3.3-test\n"
        f"SOURCE_HEAD={source_head}\n"
        f"INSTALLER_SHA256={'b' * 64}\n"
        "COMPLETED_UTC=2026-09-10T00:00:00Z\n"
    )
    result = _run(appliance)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _events(appliance)[0] == "VERIFY"


def test_writer_refuses_malformed_payload_source_identity(appliance):
    manifest = appliance["payload"] / "APPLIANCE_PAYLOAD"
    manifest.write_text(
        manifest.read_text().replace(f"SOURCE_HEAD={SOURCE_HEAD}", "SOURCE_HEAD=not-a-git-id")
    )
    result = _run(appliance)
    assert result.returncode == 20
    assert "not a 40-character lowercase Git object ID" in result.stderr
    assert _events(appliance) == ["VERIFY"]
    assert not (appliance["state"] / "bootstrap-complete").exists()


def test_successful_completed_convergence_removes_stale_rootfs_failure(appliance):
    assert _run(appliance).returncode == 0
    failure = appliance["state"] / "rootfs-growth-failure"
    failure.write_text("stale\n")
    appliance["event_log"].write_text("")
    assert _run(appliance).returncode == 0
    assert not failure.exists()
    assert _events(appliance) == [
        f"COMPOSE:{appliance['install']}:compose up -d --pull never"
    ]


def test_docker_unavailable_is_a_retryable_failure(appliance):
    appliance["env"]["DOCKER_UNAVAILABLE"] = "1"
    result = _run(appliance)
    assert result.returncode == 1
    assert _events(appliance) == ["VERIFY"]
    assert not (appliance["state"] / "bootstrap-complete").exists()


def test_timer_graph_cannot_hold_multi_user_target():
    service = SERVICE.read_text()
    timer = TIMER.read_text()
    assert "WantedBy=timers.target" in timer
    assert "OnBootSec=" in timer
    assert "WantedBy=multi-user.target" not in service + timer
    assert "Before=multi-user.target" not in service + timer
    assert "network-online.target" not in service + timer
    assert "TimeoutStartSec=infinity" in service
    assert "StandardInput=null" in service
    assert "Restart=on-failure" in service
    assert "RestartPreventExitStatus=20 21 22 23" in service
    assert (
        'ROOTFS_MAX_ATTEMPTS="${NODEGARDEN_APPLIANCE_ROOTFS_MAX_ATTEMPTS:-120}"'
        in SCRIPT.read_text()
    )


def test_units_parse_with_systemd_analyze(tmp_path: Path):
    service = tmp_path / SERVICE.name
    service.write_text(
        SERVICE.read_text().replace(
            "/usr/lib/nodegarden-appliance/runtime/nodegarden-appliance-converge",
            str(SCRIPT),
        )
    )
    timer = tmp_path / TIMER.name
    timer.write_text(TIMER.read_text())
    result = subprocess.run(
        ["systemd-analyze", "verify", str(service), str(timer)],
        text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stderr


def test_shared_installer_and_compose_have_no_cloud_init_dependency():
    checked = [REPO_ROOT / "install.sh", REPO_ROOT / "docker-compose.yml"]
    assert all("cloud-init" not in path.read_text().lower() for path in checked)


BOOTSTRAP_SOURCES = {
    "usr/lib/nodegarden-appliance/bootstrap/service.py":
        REPO_ROOT / "scripts/appliance/bootstrap/service.py",
    "usr/lib/nodegarden-appliance/bootstrap/evidence.py":
        REPO_ROOT / "scripts/appliance/bootstrap/evidence.py",
    "usr/lib/nodegarden-appliance/bootstrap/network.py":
        REPO_ROOT / "scripts/appliance/bootstrap/network.py",
    "usr/lib/nodegarden-appliance/bootstrap/retry_action.py":
        REPO_ROOT / "scripts/appliance/bootstrap/retry_action.py",
    "usr/lib/nodegarden-appliance/bootstrap/growth.css":
        REPO_ROOT / "scripts/appliance/bootstrap/growth.css",
    "usr/lib/nodegarden-appliance/status/status.py":
        REPO_ROOT / "scripts/appliance/status/status.py",
    "usr/lib/nodegarden-appliance/status/lib.sh":
        REPO_ROOT / "scripts/appliance/status/lib.sh",
    "usr/lib/systemd/system/nodegarden-appliance-identity.service":
        REPO_ROOT / "scripts/appliance/bootstrap/nodegarden-appliance-identity.service",
    "usr/lib/systemd/system/nodegarden-appliance-bootstrap.service":
        REPO_ROOT / "scripts/appliance/bootstrap/nodegarden-appliance-bootstrap.service",
    "usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf":
        REPO_ROOT / "scripts/appliance/bootstrap/nodegarden-appliance-bootstrap.sysusers",
}
BOOTSTRAP_DIRS = (
    "usr/lib/nodegarden-appliance/bootstrap",
    "usr/lib/nodegarden-appliance/status",
)
D431_DIR = "usr/lib/nodegarden-appliance/recovery"
D431_UNIT = "nodegarden-appliance-retry-convergence.service"
D431_SOURCES = {
    f"{D431_DIR}/retry_convergence.py":
        REPO_ROOT / "scripts/appliance/recovery/retry_convergence.py",
    f"usr/lib/systemd/system/{D431_UNIT}":
        REPO_ROOT / f"scripts/appliance/recovery/{D431_UNIT}",
}
D442_DIR = "usr/lib/nodegarden-appliance/bridge"
D442_UNIT = "nodegarden-appliance-retry-bridge.service"
D442_RULE = "usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules"
D442_SOURCES = {
    f"{D442_DIR}/retry_bridge.py":
        REPO_ROOT / "scripts/appliance/recovery/retry_bridge.py",
    f"usr/lib/systemd/system/{D442_UNIT}":
        REPO_ROOT / f"scripts/appliance/recovery/{D442_UNIT}",
    "usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf":
        REPO_ROOT / "scripts/appliance/recovery/nodegarden-appliance-retry-bridge.sysusers",
    D442_RULE:
        REPO_ROOT / "scripts/appliance/recovery/60-nodegarden-appliance-retry-bridge.rules",
}
D442_WANTS = {
    f"etc/systemd/system/multi-user.target.wants/{D442_UNIT}": f"/usr/lib/systemd/system/{D442_UNIT}",
}
D452_GATE = "usr/lib/systemd/system/NetworkManager.service.d/nodegarden-wifi-gate.conf"
D452_RFKILL_DROPIN = "usr/lib/systemd/system/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf"
D452_MARKER = "boot/firmware/nodegarden-boot.id"
D452_SOURCES = {
    "usr/lib/nodegarden-appliance/wifi/wifi_owner.py":
        REPO_ROOT / "scripts/appliance/wifi/wifi_owner.py",
    "usr/lib/nodegarden-appliance/provisioning/wifi_provision.py":
        REPO_ROOT / "scripts/appliance/provisioning/wifi_provision.py",
    "usr/lib/systemd/system/nodegarden-wifi-import.service":
        REPO_ROOT / "scripts/appliance/wifi/nodegarden-wifi-import.service",
    "usr/lib/systemd/system/nodegarden-wifi-radio.service":
        REPO_ROOT / "scripts/appliance/wifi/nodegarden-wifi-radio.service",
    D452_GATE:
        REPO_ROOT / "scripts/appliance/wifi/nodegarden-wifi-gate.conf",
    D452_RFKILL_DROPIN:
        REPO_ROOT / "scripts/appliance/wifi/nodegarden-wifi-rfkill-saved.conf",
}
D452_DIRS = ("usr/lib/nodegarden-appliance/wifi", "usr/lib/nodegarden-appliance/provisioning")
D452_WANTS = {
    "etc/systemd/system/NetworkManager.service.wants/nodegarden-wifi-import.service":
        "/usr/lib/systemd/system/nodegarden-wifi-import.service",
    "etc/systemd/system/NetworkManager.service.wants/nodegarden-wifi-radio.service":
        "/usr/lib/systemd/system/nodegarden-wifi-radio.service",
    "etc/systemd/system/multi-user.target.wants/nodegarden-wifi-import.service":
        "/usr/lib/systemd/system/nodegarden-wifi-import.service",
}
BOOTSTRAP_WANTS = {
    "etc/systemd/system/multi-user.target.wants/nodegarden-appliance-identity.service":
        "/usr/lib/systemd/system/nodegarden-appliance-identity.service",
    "etc/systemd/system/multi-user.target.wants/nodegarden-appliance-bootstrap.service":
        "/usr/lib/systemd/system/nodegarden-appliance-bootstrap.service",
}


def _install_shim(bin_dir: Path, log: Path) -> None:
    """GNU install, minus the chown an unprivileged test cannot perform.

    Every invocation is logged with the ownership it asked for, and the real
    install still applies the requested mode, so the modes a test reads back
    are the stage's and not the 0600 a refused chown leaves behind.
    """
    real = shutil.which("install")
    assert real, "GNU install is required"
    bin_dir.mkdir(parents=True, exist_ok=True)
    _write_executable(
        bin_dir / "install",
        "#!/usr/bin/env bash\n"
        f"printf '%s\\n' \"$*\" >> '{log}'\n"
        "args=()\n"
        "while [ $# -gt 0 ]; do\n"
        "  case \"$1\" in\n"
        "    -o|-g) shift 2 ;;\n"
        "    *) args+=(\"$1\"); shift ;;\n"
        "  esac\n"
        "done\n"
        f"exec '{real}' \"${{args[@]}}\"\n",
    )


def _stage_firstboot(
    root: Path, enabled: bool, *, appliance_dir: Path | None = None,
    preexisting_identity: str | None = None, sysusers_exit: int | None = None,
    preexisting_bridge: str | None = None, nm_connections: bool = True,
) -> subprocess.CompletedProcess:
    (root / "etc/systemd/system/multi-user.target.wants").mkdir(parents=True, exist_ok=True)
    (root / "etc/systemd/system/multi-user.target.wants/userconfig.service").symlink_to(
        "/usr/lib/systemd/system/userconfig.service"
    )
    (root / "usr/lib/systemd/system").mkdir(parents=True, exist_ok=True)
    (root / "etc/cloud").mkdir(parents=True, exist_ok=True)
    # Upstream NetworkManager's keyfile directory, as the base image ships it.
    if nm_connections:
        (root / "etc/NetworkManager/system-connections").mkdir(parents=True, exist_ok=True)
        (root / "etc/NetworkManager/system-connections").chmod(0o755)
    (root / "boot/firmware").mkdir(parents=True, exist_ok=True)
    for seed in ("user-data", "meta-data", "network-config"):
        (root / "boot/firmware" / seed).write_text("upstream NoCloud seed\n")
    (root / "etc/machine-id").parent.mkdir(parents=True, exist_ok=True)
    passwd = "root:x:0:0:root:/root:/bin/bash\n"
    group = "root:x:0:\n"
    if preexisting_identity == "passwd":
        passwd += "nodegarden-bootstrap:x:998:998::/:/usr/sbin/nologin\n"
    if preexisting_identity == "group":
        group += "nodegarden-bootstrap:x:998:\n"
    if preexisting_bridge == "passwd":
        passwd += "nodegarden-retry-bridge:x:997:997::/:/usr/sbin/nologin\n"
    if preexisting_bridge == "group":
        group += "nodegarden-retry-bridge:x:997:\n"
    (root / "etc/passwd").write_text(passwd)
    (root / "etc/group").write_text(group)
    (root / "etc/machine-id").write_text("uninitialized\n")
    (root / "etc/hostname").write_text("raspberrypi\n")
    shim = root.parent / "install-shim"
    _install_shim(shim, root.parent / "install.log")
    override = f"APPLIANCE_DIR={appliance_dir}\n" if appliance_dir else ""
    chroot_log = root.parent / "appliance-chroot.log"
    if sysusers_exit is None:
        # A skeletal fake root cannot execute a real chroot. Model that one
        # boundary exactly, record the image-visible argv, and use the host
        # copy only as the semantic stand-in for the target copy. Separate
        # builder tests prove production has no host-tool dependency.
        host_sysusers = shutil.which("systemd-sysusers")
        assert host_sysusers, "systemd-sysusers is required for the semantic sysusers test"
        chroot_double = f"""
appliance_chroot() {{
  printf '%s|%s\\n' "$1" "${{2-}}" >> {shlex.quote(str(chroot_log))}
  [ "$#" -eq 2 ] && [ "$1" = /usr/bin/systemd-sysusers ] || return 97
  {shlex.quote(host_sysusers)} --root="$ROOT_MNT" "${{ROOT_MNT}}$2"
}}
"""
    else:
        chroot_double = f"""
appliance_chroot() {{
  printf '%s|%s\\n' "$1" "${{2-}}" >> {shlex.quote(str(chroot_log))}
  return {sysusers_exit}
}}
"""
    script = f"""
source {APPLIANCE_LIB}
source {STAGES}
{chroot_double}
{override}ROOT_MNT={root}
BOOT_MNT={root / 'boot/firmware'}
FIRSTBOOT={1 if enabled else 0}
PAYLOAD_STAGED=yes
stage_install_firstboot
"""
    env = {**os.environ, "PATH": f"{shim}{os.pathsep}{os.environ.get('PATH', '')}"}
    return subprocess.run(["bash", "-c", script], text=True, capture_output=True, env=env)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_d3_2_and_d3_3_profiles_do_not_gain_firstboot_machinery(tmp_path: Path):
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (root / "usr/lib/systemd/system/nodegarden-appliance-converge.service").exists()
    assert not (root / "etc/systemd/system/userconfig.service").exists()
    assert not (root / "etc/cloud/cloud-init.disabled").exists()
    # Nor the D4.1b bootstrap surface.
    assert not (root / "usr/lib/nodegarden-appliance").exists()
    for rel in (
        *BOOTSTRAP_SOURCES, *BOOTSTRAP_DIRS, *BOOTSTRAP_WANTS, *D431_SOURCES, D431_DIR,
        *D442_SOURCES, *D442_WANTS, D442_DIR, *D452_SOURCES, *D452_WANTS, *D452_DIRS,
    ):
        assert not os.path.lexists(root / rel), rel
    for account in ("nodegarden-bootstrap:", "nodegarden-retry-bridge:"):
        assert account not in (root / "etc/passwd").read_text()
        assert account not in (root / "etc/group").read_text()
    assert (root / "etc/hostname").read_text() == "raspberrypi\n"
    assert not (tmp_path / "install.log").exists()


def test_d3_4_stage_installs_static_policy_without_runtime_state(tmp_path: Path):
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (root / "usr/lib/systemd/system/nodegarden-appliance-converge.service").is_file()
    assert (root / "usr/lib/systemd/system/nodegarden-appliance-converge.timer").is_file()
    # This sandbox strips access from files an unprivileged test asks GNU
    # install to chown to root. The privileged image build and qualifier make
    # the ownership assertion for real; here pin the requested install mode.
    assert "install -o 0 -g 0 -m 0755" in STAGES.read_text()
    assert os.readlink(root / "etc/systemd/system/userconfig.service") == "/dev/null"
    # The upstream wants-link remains, but the higher-precedence unit mask is
    # what systemd resolves for this unit name.
    assert os.readlink(root / "etc/systemd/system/multi-user.target.wants/userconfig.service") == "/usr/lib/systemd/system/userconfig.service"
    for unit in (
        "cloud-init.target", "cloud-config.target", "cloud-init-main.service",
        "cloud-init-local.service", "cloud-init-network.service",
        "cloud-config.service", "cloud-final.service",
        "cloud-init-hotplugd.service", "cloud-init-hotplugd.socket",
    ):
        assert os.readlink(root / "etc/systemd/system" / unit) == "/dev/null"
    assert (root / "etc/cloud/cloud-init.disabled").is_file()
    assert (root / "etc/machine-id").read_text() == "uninitialized\n"
    assert not (root / "var/lib/nodegarden-appliance").exists()
    assert not (root / "opt/nodegarden").exists()
    assert not (root / "boot/firmware/userconf").exists()
    assert not (root / "boot/firmware/userconf.txt").exists()
    assert not (root / "boot/firmware/user-data").exists()
    assert not (root / "boot/firmware/meta-data").exists()
    assert not (root / "boot/firmware/network-config").exists()


def test_d4_1b_stage_installs_the_bootstrap_surface_from_canonical_source(tmp_path: Path):
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode == 0, result.stdout + result.stderr

    for rel in BOOTSTRAP_DIRS:
        path = root / rel
        assert path.is_dir() and not path.is_symlink(), rel
        assert stat.S_IMODE(path.lstat().st_mode) == 0o755, rel
    for rel, source in BOOTSTRAP_SOURCES.items():
        path = root / rel
        assert path.is_file() and not path.is_symlink(), rel
        assert stat.S_IMODE(path.lstat().st_mode) == 0o644, rel
        assert _sha256(path) == _sha256(source), rel
    passwd = next(
        line.split(":") for line in (root / "etc/passwd").read_text().splitlines()
        if line.startswith("nodegarden-bootstrap:")
    )
    group = next(
        line.split(":") for line in (root / "etc/group").read_text().splitlines()
        if line.startswith("nodegarden-bootstrap:")
    )
    assert int(passwd[2]) != 0 and int(passwd[3]) != 0
    assert group[0] == "nodegarden-bootstrap" and int(group[2]) == int(passwd[3])
    assert passwd[5:] == ["/", "/usr/sbin/nologin"]
    assert not (root / "home/nodegarden-bootstrap").exists()
    assert group[3] == ""
    assert not any(
        "nodegarden-bootstrap" in fields[3].split(",")
        for fields in (
            line.split(":") for line in (root / "etc/group").read_text().splitlines()
            if not line.startswith("nodegarden-bootstrap:")
        )
    )
    # One named config per account, never the whole sysusers.d.
    assert (tmp_path / "appliance-chroot.log").read_text().splitlines() == [
        "/usr/bin/systemd-sysusers|/usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf",
        "/usr/bin/systemd-sysusers|/usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf",
    ]
    # Exactly the D4.0 reader plus D4.2's convergence-owned writer library.
    library = root / "usr/lib/nodegarden-appliance"
    assert sorted(p.name for p in (library / "bootstrap").iterdir()) == [
        "evidence.py", "growth.css", "network.py", "retry_action.py", "service.py",
    ]
    assert sorted(p.name for p in (library / "status").iterdir()) == ["lib.sh", "status.py"]

    for rel, target in BOOTSTRAP_WANTS.items():
        link = root / rel
        assert link.is_symlink(), rel
        assert os.readlink(link) == target, rel
        assert (root / target.lstrip("/")).is_file(), rel

    # Root ownership is requested for every D4.1b path. The shim applies the
    # mode; only the privileged build can apply the owner, and the qualifier
    # checks that on the image.
    requested = [
        line for line in (tmp_path / "install.log").read_text().splitlines()
        if "/bootstrap" in line or "/status" in line
    ]
    assert len(requested) == 11, requested
    for line in requested:
        assert re.match(r"^(-d )?-o 0 -g 0 -m 0(644|755) ", line), line


def test_d4_1b_named_sysusers_config_does_not_process_an_unrelated_config(tmp_path: Path):
    root = tmp_path / "root"
    unrelated = root / "usr/lib/sysusers.d/zz-unrelated.conf"
    unrelated.parent.mkdir(parents=True)
    unrelated.write_text('u nodegarden-unrelated - "Unrelated test identity" / -\n')

    result = _stage_firstboot(root, enabled=True)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "nodegarden-bootstrap:" in (root / "etc/passwd").read_text()
    assert "nodegarden-unrelated:" not in (root / "etc/passwd").read_text()
    assert "nodegarden-unrelated:" not in (root / "etc/group").read_text()
    assert unrelated.is_file()


def test_d4_1b_target_sysusers_failure_stops_account_materialization(tmp_path: Path):
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True, sysusers_exit=73)

    assert result.returncode != 0
    assert "Could not materialize the nodegarden-bootstrap system account" in (
        result.stdout + result.stderr
    )
    assert "nodegarden-bootstrap:" not in (root / "etc/passwd").read_text()
    assert "nodegarden-bootstrap:" not in (root / "etc/group").read_text()
    assert not (root / "usr/lib/systemd/system/nodegarden-appliance-bootstrap.service").exists()


def test_d4_1b_stage_leaves_identity_and_runtime_state_to_the_device(tmp_path: Path):
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode == 0, result.stdout + result.stderr
    # The sealed image keeps upstream's name; the identity unit renames the
    # device at runtime.
    assert (root / "etc/hostname").read_text() == "raspberrypi\n"
    assert (root / "etc/machine-id").read_text() == "uninitialized\n"
    assert not os.path.lexists(root / "var/lib/dbus/machine-id")
    # No status record and no runtime evidence for the reader to find.
    for rel in ("run/nodegarden-appliance", "var/lib/nodegarden-appliance"):
        assert not os.path.lexists(root / rel), rel
    baked = [
        p for p in root.rglob("*")
        if p.name in {"status", "rootfs-growth-failure", "bootstrap-complete"} and not p.is_dir()
    ]
    assert baked == []
    assert not list((root / "usr/lib/nodegarden-appliance").rglob("__pycache__"))


D41B_INPUTS = (
    "bootstrap/service.py",
    "bootstrap/evidence.py",
    "bootstrap/network.py",
    "bootstrap/growth.css",
    "bootstrap/nodegarden-appliance-identity.service",
    "bootstrap/nodegarden-appliance-bootstrap.service",
    "bootstrap/nodegarden-appliance-bootstrap.sysusers",
    "status/status.py",
)


@pytest.mark.parametrize("missing", D41B_INPUTS)
def test_d4_1b_stage_refuses_a_missing_input_before_touching_the_image(tmp_path: Path, missing: str):
    appliance_dir = tmp_path / "appliance"
    for part in ("firstboot", "payload", "bootstrap", "status", "recovery"):
        shutil.copytree(
            REPO_ROOT / "scripts/appliance" / part, appliance_dir / part,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    (appliance_dir / missing).unlink()
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True, appliance_dir=appliance_dir)
    assert result.returncode != 0
    assert missing in result.stdout + result.stderr
    assert not (root / "usr/lib/nodegarden-appliance").exists()
    assert not (root / "usr/lib/systemd/system/nodegarden-appliance-converge.service").exists()
    assert not os.path.lexists(root / "etc/systemd/system/userconfig.service")
    assert not (tmp_path / "install.log").exists()


def test_d4_3_1_stage_installs_the_retry_helper_and_static_unit(tmp_path: Path):
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode == 0, result.stdout + result.stderr

    directory = root / D431_DIR
    assert directory.is_dir() and not directory.is_symlink()
    assert stat.S_IMODE(directory.lstat().st_mode) == 0o755
    assert sorted(p.name for p in directory.iterdir()) == ["retry_convergence.py"]
    for rel, source in D431_SOURCES.items():
        path = root / rel
        assert path.is_file() and not path.is_symlink(), rel
        assert stat.S_IMODE(path.lstat().st_mode) == 0o644, rel
        assert _sha256(path) == _sha256(source), rel

    # The D4.3.1 installs only; the bridge's sources also live in recovery/.
    requested = [
        line for line in (tmp_path / "install.log").read_text().splitlines()
        if line.endswith("/nodegarden-appliance/recovery")
        or "retry_convergence.py" in line or D431_UNIT in line
    ]
    assert len(requested) == 3, requested
    for line in requested:
        assert re.match(r"^(-d )?-o 0 -g 0 -m 0(644|755) ", line), line


def test_d4_3_1_stage_never_enables_or_links_the_retry_unit(tmp_path: Path):
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode == 0, result.stdout + result.stderr
    links = [
        p for p in root.rglob(D431_UNIT) if p.is_symlink()
    ]
    assert links == []
    assert [p for p in root.rglob(D431_UNIT)] == [root / "usr/lib/systemd/system" / D431_UNIT]
    assert "[Install]" not in (
        line.strip() for line in (root / "usr/lib/systemd/system" / D431_UNIT).read_text().splitlines()
    )
    assert "systemctl" not in (tmp_path / "install.log").read_text()


@pytest.mark.parametrize("missing", ["recovery/retry_convergence.py", f"recovery/{D431_UNIT}"])
def test_d4_3_1_stage_refuses_a_missing_input_before_touching_the_image(tmp_path: Path, missing: str):
    appliance_dir = tmp_path / "appliance"
    for part in ("firstboot", "payload", "bootstrap", "status", "recovery"):
        shutil.copytree(
            REPO_ROOT / "scripts/appliance" / part, appliance_dir / part,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    (appliance_dir / missing).unlink()
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True, appliance_dir=appliance_dir)
    assert result.returncode != 0
    assert missing in result.stdout + result.stderr
    assert not (root / "usr/lib/nodegarden-appliance").exists()
    assert not (root / "usr/lib/systemd/system/nodegarden-appliance-converge.service").exists()
    assert not (tmp_path / "install.log").exists()


def test_d4_1b_stage_refuses_a_preexisting_enablement(tmp_path: Path):
    root = tmp_path / "root"
    wants = root / "etc/systemd/system/multi-user.target.wants"
    wants.mkdir(parents=True)
    (wants / "nodegarden-appliance-bootstrap.service").symlink_to("/elsewhere.service")
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode != 0
    assert "enablement already exists" in result.stdout + result.stderr
    assert not (root / "usr/lib/nodegarden-appliance").exists()
    assert os.readlink(wants / "nodegarden-appliance-bootstrap.service") == "/elsewhere.service"


@pytest.mark.parametrize("database", ["passwd", "group"])
def test_d4_1b_stage_refuses_a_preexisting_static_identity(tmp_path: Path, database: str):
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True, preexisting_identity=database)
    assert result.returncode != 0
    expected = (
        "nodegarden-bootstrap account"
        if database == "passwd"
        else "nodegarden-bootstrap group"
    )
    assert expected in result.stdout + result.stderr
    assert not (root / "usr/lib/nodegarden-appliance").exists()


def test_builder_requires_payload_for_the_explicit_d3_4_profile(tmp_path: Path):
    result = subprocess.run(
        [str(BUILDER), "--firstboot", "--dry-run"],
        env={**os.environ, "NODEGARDEN_APPLIANCE_DIR": str(tmp_path / "cache")},
        text=True, capture_output=True,
    )
    assert result.returncode != 0
    # D3.6.4 renamed the flag pair: a payload can now be named by identity
    # (--payload-id) as well as by directory, and the message says so.
    assert "--firstboot requires a payload" in result.stderr
    assert "--payload-id" in result.stderr


def test_builder_names_and_qualifier_exposes_all_four_contracts():
    builder = BUILDER.read_text()
    qualifier = (REPO_ROOT / "scripts/appliance/qualify-appliance-image.sh").read_text()
    assert 'd3.2-${TARGET}-prepared-' in builder
    assert 'd3.3-${TARGET}-payload-' in builder
    assert 'd3.4-${TARGET}-firstboot-' in builder
    assert 'd3.5-${TARGET}-hygiene-' in builder
    assert "auto|prepared|payload|firstboot|hygiene" in qualifier


# ── D4.4.2.1: the retry bridge in the first-boot image ─────────


def _account(root: Path, database: str, name: str) -> list[str]:
    return next(
        line.split(":") for line in (root / "etc" / database).read_text().splitlines()
        if line.startswith(f"{name}:")
    )


def test_d4_4_2_1_stage_installs_bridge_unit_account_and_rule_from_canonical_source(tmp_path: Path):
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode == 0, result.stdout + result.stderr

    directory = root / D442_DIR
    assert directory.is_dir() and not directory.is_symlink()
    assert stat.S_IMODE(directory.lstat().st_mode) == 0o755
    assert sorted(p.name for p in directory.iterdir()) == ["retry_bridge.py"]
    for rel, source in D442_SOURCES.items():
        path = root / rel
        assert path.is_file() and not path.is_symlink(), rel
        assert stat.S_IMODE(path.lstat().st_mode) == 0o644, rel
        assert _sha256(path) == _sha256(source), rel
    for rel, target in D442_WANTS.items():
        assert (root / rel).is_symlink() and os.readlink(root / rel) == target, rel

    passwd = _account(root, "passwd", "nodegarden-retry-bridge")
    group = _account(root, "group", "nodegarden-retry-bridge")
    bootstrap = _account(root, "passwd", "nodegarden-bootstrap")
    assert int(passwd[2]) != 0 and int(passwd[3]) != 0
    assert passwd[2] != bootstrap[2] and passwd[3] != bootstrap[3]
    assert group[0] == "nodegarden-retry-bridge" and int(group[2]) == int(passwd[3])
    assert passwd[4:] == ["NodeGarden appliance retry bridge", "/", "/usr/sbin/nologin"]
    assert group[3] == ""
    assert not (root / "home/nodegarden-retry-bridge").exists()
    assert not any(
        "nodegarden-retry-bridge" in line.split(":")[3].split(",")
        for line in (root / "etc/group").read_text().splitlines()
    )

    requested = [
        line for line in (tmp_path / "install.log").read_text().splitlines()
        if "retry-bridge" in line or "retry_bridge" in line or line.endswith("/nodegarden-appliance/bridge")
        or line.endswith("/polkit-1/rules.d")
    ]
    # bridge dir, bridge, sysusers, rules dir (absent here), rule, unit
    assert len(requested) == 6, requested
    for line in requested:
        assert re.match(r"^(-d )?-o 0 -g 0 -m 0(644|755) ", line), line
    assert "systemctl" not in (tmp_path / "install.log").read_text()


def test_d4_4_2_1_stage_leaves_the_d4_3_1_helper_exactly_as_qualified(tmp_path: Path):
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode == 0, result.stdout + result.stderr
    recovery = root / D431_DIR
    assert sorted(p.name for p in recovery.iterdir()) == ["retry_convergence.py"]
    for rel, source in D431_SOURCES.items():
        assert _sha256(root / rel) == _sha256(source), rel
    assert [p for p in root.rglob(D431_UNIT) if p.is_symlink()] == []


def test_d4_4_2_1_stage_keeps_an_existing_polkit_rules_directory_as_polkitd_left_it(tmp_path: Path):
    root = tmp_path / "root"
    rules = root / "usr/share/polkit-1/rules.d"
    rules.mkdir(parents=True)
    rules.chmod(0o700)
    vendor = rules / "50-vendor.rules"
    vendor.write_text("// vendor\n")
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert stat.S_IMODE(rules.lstat().st_mode) == 0o700
    assert vendor.read_text() == "// vendor\n"
    assert sorted(p.name for p in rules.iterdir()) == [
        "50-vendor.rules", "60-nodegarden-appliance-retry-bridge.rules",
    ]
    assert not any(
        line.endswith("/polkit-1/rules.d")
        for line in (tmp_path / "install.log").read_text().splitlines()
    ), "an existing polkitd directory must not be re-created or re-moded"


@pytest.mark.parametrize("plant", ["symlink", "file"])
def test_d4_4_2_1_stage_refuses_a_rules_directory_that_is_not_one(tmp_path: Path, plant: str):
    root = tmp_path / "root"
    rules = root / "usr/share/polkit-1/rules.d"
    rules.parent.mkdir(parents=True)
    if plant == "symlink":
        (tmp_path / "elsewhere").mkdir()
        rules.symlink_to(tmp_path / "elsewhere")
    else:
        rules.write_text("not a directory\n")
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode != 0
    assert "polkit rules directory is not a directory" in result.stdout + result.stderr
    assert not (root / "usr/lib/nodegarden-appliance").exists()
    assert not (tmp_path / "install.log").exists()


D442_INPUTS = (
    "bootstrap/retry_action.py",
    "recovery/retry_bridge.py",
    f"recovery/{D442_UNIT}",
    "recovery/nodegarden-appliance-retry-bridge.sysusers",
    "recovery/60-nodegarden-appliance-retry-bridge.rules",
)


@pytest.mark.parametrize("missing", D442_INPUTS)
def test_d4_4_2_1_stage_refuses_a_missing_input_before_touching_the_image(tmp_path: Path, missing: str):
    appliance_dir = tmp_path / "appliance"
    for part in ("firstboot", "payload", "bootstrap", "status", "recovery"):
        shutil.copytree(
            REPO_ROOT / "scripts/appliance" / part, appliance_dir / part,
            ignore=shutil.ignore_patterns("__pycache__"),
        )
    (appliance_dir / missing).unlink()
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True, appliance_dir=appliance_dir)
    assert result.returncode != 0
    assert missing in result.stdout + result.stderr
    assert not (root / "usr/lib/nodegarden-appliance").exists()
    assert not (tmp_path / "install.log").exists()


@pytest.mark.parametrize("plant", ["passwd", "group", "sysusers", "rule", "wants"])
def test_d4_4_2_1_stage_refuses_preexisting_bridge_state(tmp_path: Path, plant: str):
    root = tmp_path / "root"
    target = {
        "sysusers": root / "usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf",
        "rule": root / D442_RULE,
        "wants": root / f"etc/systemd/system/multi-user.target.wants/{D442_UNIT}",
    }.get(plant)
    if target is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        if plant == "wants":
            target.symlink_to("/elsewhere.service")
        else:
            target.write_text("planted\n")
    result = _stage_firstboot(
        root, enabled=True,
        preexisting_bridge=plant if plant in ("passwd", "group") else None,
    )
    assert result.returncode != 0
    output = result.stdout + result.stderr
    assert "already exists" in output, output
    assert not (root / "usr/lib/nodegarden-appliance").exists()
    assert not (tmp_path / "install.log").exists()
    if target is not None and plant != "wants":
        assert target.read_text() == "planted\n"


def test_d4_4_2_1_target_sysusers_failure_stops_before_the_bridge_is_enabled(tmp_path: Path):
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True, sysusers_exit=73)
    assert result.returncode != 0
    assert not os.path.lexists(root / f"etc/systemd/system/multi-user.target.wants/{D442_UNIT}")
    assert not (root / f"usr/lib/systemd/system/{D442_UNIT}").exists()


# ── D4.5.1b — later-boot LAN truth and honest READY ────────────
# Before D4.5.1b the later-boot path proved only that the LOOPBACK stack
# answered: health_host() is 127.0.0.1 whenever HTTP_BIND_ADDR is 0.0.0.0, so
# an appliance with no network at all published `ready` on every boot. The
# persisted .appliance-network still carried the FIRST boot's id, so the
# bootstrap reader refused it as stale and the page could never say "waiting
# for network" on any later boot. One gate closes both.
#
# These drive the real worker against the real D4.5.1 primitives: the payload
# installer double sources the shipped install.sh, and `ip` is the only thing
# faked. Nothing here re-implements candidate selection.

NETWORK_RECORD = ".appliance-network"

NO_LAN = ""
SETUP_AP_ONLY = "9: ng-setup0    inet 10.42.0.1/24 brd 10.42.0.255 scope global ng-setup0\n"
ONE_LAN = "2: eth0    inet 192.168.4.31/24 scope global eth0\n"
ONE_LAN_ROUTE = "default via 192.168.4.1 dev eth0 proto dhcp metric 100\n"
TWO_LAN = ONE_LAN + "3: wlan0    inet 192.168.8.192/24 scope global wlan0\n"


def _load_network_reader():
    spec = importlib.util.spec_from_file_location(
        "appliance_firstboot_network_reader",
        REPO_ROOT / "scripts/appliance/bootstrap/network.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


NETWORK_READER = _load_network_reader()


def _set_lan(appliance: dict, addresses: str, routes: str = "") -> None:
    appliance["ip_addr"].write_text(addresses)
    appliance["ip_route"].write_text(routes)


def _network_record_path(appliance: dict) -> Path:
    return appliance["install"] / NETWORK_RECORD


def _network_record(appliance: dict) -> dict[str, str]:
    path = _network_record_path(appliance)
    if not path.exists():
        return {}
    return dict(
        line.split("=", 1)
        for line in path.read_text().splitlines()
        if line and not line.startswith("#")
    )


def _network_observation(appliance: dict):
    """Read the record with the SHIPPED bootstrap reader, never a test parser."""
    sources = NETWORK_READER.Sources(
        observation=str(_network_record_path(appliance)),
        boot_id=str(appliance["boot_id_path"]),
    )
    return NETWORK_READER.Reader(sources).collect()


def _await_status(appliance: dict, state: str, timeout: float = 20.0) -> dict[str, str]:
    path = appliance["volatile_state"] / "status"
    deadline = time.monotonic() + timeout
    seen: dict[str, str] = {}
    while time.monotonic() < deadline:
        if path.exists():
            seen = _status_record(appliance)
            if seen.get("STATE") == state:
                return seen
        time.sleep(0.05)
    raise AssertionError(f"status never became {state!r}; last saw {seen}")


def _await_network_record(appliance: dict, timeout: float = 15.0) -> dict[str, str]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _network_record_path(appliance).exists():
            return _network_record(appliance)
        time.sleep(0.05)
    raise AssertionError("no .appliance-network record was written")


def _converged_later_boot(appliance: dict) -> None:
    """One successful fresh run, then a reboot onto the later-boot path."""
    assert _run(appliance).returncode == 0
    assert (appliance["state"] / "bootstrap-complete").is_file()
    _reboot(appliance)
    _clear_events(appliance)


def test_d451b_later_boot_without_lan_waits_and_never_becomes_ready(appliance):
    _converged_later_boot(appliance)
    _set_lan(appliance, NO_LAN)
    worker = appliance["spawn"]()
    try:
        record = _await_status(appliance, "waiting")
        assert record["REASON"] == "network_unavailable"
        assert record["DETAIL"] == "later_boot_no_lan_candidate"
        assert record["BOOT_ID"] == _boot_id(appliance)
        assert record["RETRYABLE"] == "true"
        # Still waiting a moment later: this state is safe to sit in.
        time.sleep(0.5)
        assert worker.proc.poll() is None, "the worker exited instead of waiting"
        assert "STATUS:ready:" not in _committed_statuses(appliance)
    finally:
        appliance["owned"].release_all()


def test_d451b_zero_candidate_record_names_the_current_boot(appliance):
    """Defect D3: the record used to name the FIRST boot forever."""
    _converged_later_boot(appliance)
    _set_lan(appliance, NO_LAN)
    appliance["spawn"]()
    try:
        _await_status(appliance, "waiting")
        record = _await_network_record(appliance)
        assert record["schema"] == "nodegarden-appliance-network/1"
        assert record["boot_id"] == _boot_id(appliance)
        assert record["state"] == "waiting_for_network"
        assert record["reason"] == "no_lan_address"
        assert record["hub_address"] == ""
        assert record["waiting_since"]
        assert int(record["attempts"]) >= 1
        # The shipped reader accepts it for THIS boot — not stale_boot_id.
        observation = _network_observation(appliance)
        assert observation.valid, observation.error
        assert observation.is_waiting
        assert observation.reason == "no_lan_address"
    finally:
        appliance["owned"].release_all()


def test_d451b_setup_ap_alone_is_identical_to_having_no_lan(appliance):
    """The D4.5.1 exclusion reaches the READY path with no setup-specific branch."""
    _converged_later_boot(appliance)
    _set_lan(appliance, SETUP_AP_ONLY, "default dev ng-setup0 metric 1\n")
    appliance["spawn"]()
    try:
        status_record = _await_status(appliance, "waiting")
        assert status_record["REASON"] == "network_unavailable"
        record = _await_network_record(appliance)
        assert (record["state"], record["reason"]) == ("waiting_for_network", "no_lan_address")
        assert record["hub_address"] == ""
        assert "10.42.0.1" not in _network_record_path(appliance).read_text()
        assert "STATUS:ready:" not in _committed_statuses(appliance)
    finally:
        appliance["owned"].release_all()


def test_d451b_attempts_increment_across_polls_in_one_invocation(appliance):
    _converged_later_boot(appliance)
    _set_lan(appliance, NO_LAN)
    appliance["spawn"]()
    try:
        _await_status(appliance, "waiting")
        _await_network_record(appliance)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            first = _network_record(appliance)
            if int(first.get("attempts", 0)) > 1:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("attempts never advanced past the first poll")
        # waiting_since is the start of THIS wait and does not move with it.
        time.sleep(0.2)
        later = _network_record(appliance)
        assert later["waiting_since"] == first["waiting_since"]
        assert int(later["attempts"]) >= int(first["attempts"])
    finally:
        appliance["owned"].release_all()


def test_d451b_network_appearing_resumes_the_same_convergence_run(appliance):
    _converged_later_boot(appliance)
    _set_lan(appliance, NO_LAN)
    worker = appliance["spawn"]()
    try:
        _await_status(appliance, "waiting")
        # A cable is plugged in while the worker is already waiting.
        _set_lan(appliance, ONE_LAN, ONE_LAN_ROUTE)
        stdout, stderr = worker.proc.communicate(timeout=60)
        assert worker.proc.returncode == 0, stdout + stderr
    finally:
        appliance["owned"].release_all()
    assert _status_record(appliance)["STATE"] == "ready"
    record = _network_record(appliance)
    assert (record["state"], record["reason"]) == ("ready", "resolved")
    assert record["hub_address"] == "192.168.4.31"
    observation = _network_observation(appliance)
    assert observation.valid and not observation.is_waiting


def test_d451b_one_candidate_from_the_start_records_ready_and_publishes_ready(appliance):
    _converged_later_boot(appliance)
    _set_lan(appliance, ONE_LAN, ONE_LAN_ROUTE)
    assert _run(appliance).returncode == 0
    assert _status_record(appliance)["STATE"] == "ready"
    record = _network_record(appliance)
    assert (record["state"], record["reason"], record["hub_address"]) == (
        "ready", "resolved", "192.168.4.31",
    )
    assert record["boot_id"] == _boot_id(appliance)
    assert _network_observation(appliance).valid
    # The waiting state was never entered, so no one was told to wait.
    assert not any(e.startswith("STATUS:waiting:") for e in _committed_statuses(appliance))


@pytest.mark.parametrize("routes", [
    "", ONE_LAN_ROUTE,
    ONE_LAN_ROUTE + "default via 192.168.8.1 dev wlan0 metric 100\n",
    ONE_LAN_ROUTE + "default via 192.168.8.1 dev wlan0 metric 200\n",
], ids=["no-default", "ethernet-default", "equal-metrics", "different-metrics"])
def test_d451b_two_candidates_are_ready_and_write_no_current_boot_record(appliance, routes):
    """Ambiguity is a seed-selection problem, not a readiness failure.

    Schema v1 cannot say "the LAN is usable but no single address was
    selected", so nothing is written rather than something untrue. The
    previous boot's record stays behind and the reader refuses it as stale,
    which is the honest answer and is asserted here rather than assumed.
    """
    # Fresh boot, then one later boot with a single candidate: that is what
    # leaves a valid record behind for the dual-homed boot to NOT overwrite.
    # (The fresh path runs the installer as a child and writes its own record;
    # the later-boot path is the one this pass added.)
    _set_lan(appliance, ONE_LAN, ONE_LAN_ROUTE)
    assert _run(appliance).returncode == 0
    _reboot(appliance, "22222222-3333-4444-8555-666666666666")
    _clear_events(appliance)
    assert _run(appliance).returncode == 0
    prior_record = _network_record_path(appliance).read_text()
    assert "state=ready" in prior_record

    _reboot(appliance)
    _clear_events(appliance)
    _set_lan(appliance, TWO_LAN, routes)
    assert _run(appliance).returncode == 0
    assert _status_record(appliance)["STATE"] == "ready"
    # Untouched: byte-identical to what the previous boot left.
    assert _network_record_path(appliance).read_text() == prior_record
    observation = _network_observation(appliance)
    assert not observation.valid
    assert observation.error == "stale_boot_id"
    # And nothing ever told the user to unplug a cable.
    assert not any(e.startswith("STATUS:waiting:") for e in _committed_statuses(appliance))
    assert "ambiguous_lan_address" not in _network_record_path(appliance).read_text()


def test_d451b_ethernet_only_later_boot_is_unchanged(appliance):
    """The regression guard: the ordinary appliance behaves exactly as before."""
    _converged_later_boot(appliance)
    assert _run(appliance).returncode == 0
    record = _status_record(appliance)
    assert (record["STATE"], record["DETAIL"]) == ("ready", "ready_after_runtime_health")
    assert record["BOOT_ID"] == _boot_id(appliance)
    assert any(event.startswith("COMPOSE:") for event in _lifecycle_events(appliance))


@pytest.mark.parametrize("ignore_term", ["0", "1"], ids=["timeout", "forced-kill"])
def test_d451b_unevaluable_lan_probe_is_retryable_not_ready(appliance, ignore_term):
    """A probe that cannot run is a retryable fault, never a silent pass."""
    _converged_later_boot(appliance)
    appliance["env"]["LAN_HELPER_INIT_HANG"] = "1"
    appliance["env"]["LAN_HELPER_IGNORE_TERM"] = ignore_term
    appliance["env"]["NODEGARDEN_APPLIANCE_LAN_PROBE_TIMEOUT"] = "1"
    started = time.monotonic()
    result = _run(appliance, timeout=10)
    assert time.monotonic() - started < 6
    assert result.returncode == 1
    record = _status_record(appliance)
    assert record["STATE"] == "failed"
    assert record["REASON"] == "service_convergence_failed"
    assert record["RETRYABLE"] == "true"
    assert "STATUS:ready:" not in _committed_statuses(appliance)


def test_d451b_convergence_never_enumerates_addresses_itself():
    """One selection algorithm in the product, and it lives in install.sh."""
    code = SCRIPT.read_text()
    for forbidden in ("ip -o -4 addr", "ip -4 route", "scope global", "hostname -I"):
        assert forbidden not in code, forbidden
    # The primitives are reached by name through the verified source, and the
    # setup-interface exclusion is never re-stated here.
    assert "list_hub_candidates" in code
    assert "write_appliance_network_state" in code
    assert "ng-setup" not in code
    assert "10.42.0" not in code


def test_d451b_adds_no_status_vocabulary_and_no_radio_mutation():
    """D4.5.1b observes the network; it changes nothing about the radio.

    `network_unavailable` was already a defined reason with no producer. This
    pass gave it one and added no state, reason or source. The worker is also
    the place a radio mutation would most plausibly be smuggled in, so the
    absence is asserted rather than assumed.
    """
    code = SCRIPT.read_text()
    lib = (REPO_ROOT / "scripts/appliance/status/lib.sh").read_text()

    # The reason existed before this pass and is unchanged; no reason added.
    assert "network_unavailable" in lib
    assert "network_unavailable" in code
    reasons = re.search(r"NG_STATUS_REASONS=\((.*?)\)", lib, re.S)
    assert reasons and sorted(reasons.group(1).split()) == sorted([
        "storage_growth_failed", "storage_io_failed", "storage_readonly",
        "network_unavailable", "payload_invalid", "docker_unavailable",
        "service_convergence_failed", "interrupted_initialization",
    ])
    sources = re.search(r"NG_STATUS_SOURCES=\((.*?)\)", lib, re.S)
    assert sources and sources.group(1).split() == [
        "converge", "installer", "bootstrap", "recovery",
    ]
    # Convergence publishes as exactly one source, and only `waiting` is new.
    assert code.count('"SOURCE=${state}"') == 0
    assert '"SOURCE=converge"' in code

    # No radio, regulatory, profile, AP or firewall mutation anywhere.
    for forbidden in (
        "rfkill", "WirelessEnabled", "nmcli", "hostapd", "dnsmasq", "iwd",
        "wpa_supplicant", "nft ", "iptables", "iw dev", "NetworkManager.state",
        "system-connections", "regdomain", "/etc/netplan",
    ):
        assert forbidden not in code, forbidden


@pytest.mark.parametrize("child_rc", [0, 2, 3, 4, 23, 124, 137])
def test_d451b_premature_probe_exit_is_a_fault_not_a_candidate_result(appliance, child_rc):
    _converged_later_boot(appliance)
    appliance["env"]["LAN_HELPER_EXIT"] = str(child_rc)
    worker = appliance["spawn"]()
    try:
        stdout, stderr = worker.proc.communicate(timeout=5)
        assert worker.proc.returncode == 1, stdout + stderr
        record = _status_record(appliance)
        assert (record["STATE"], record["RETRYABLE"]) == ("failed", "true")
        assert _committed_statuses(appliance) == [
            "STATUS:starting:", "STATUS:failed:service_convergence_failed",
        ]
    finally:
        appliance["owned"].release_all()


def test_d451b_zero_to_multiple_candidates_removes_obsolete_current_wait(appliance):
    _converged_later_boot(appliance)
    _set_lan(appliance, NO_LAN)
    worker = appliance["spawn"]()
    try:
        _await_status(appliance, "waiting")
        assert _network_observation(appliance).is_waiting
        _set_lan(appliance, TWO_LAN)
        stdout, stderr = worker.proc.communicate(timeout=15)
        assert worker.proc.returncode == 0, stdout + stderr
        assert _status_record(appliance)["STATE"] == "ready"
        assert not _network_record_path(appliance).exists()
        assert _network_observation(appliance).error == "absent"
    finally:
        appliance["owned"].release_all()


def test_d451b_same_boot_retry_with_multiple_candidates_removes_single_address_record(appliance):
    _converged_later_boot(appliance)
    assert _run(appliance).returncode == 0
    assert _network_observation(appliance).valid
    _clear_events(appliance)
    _set_lan(appliance, TWO_LAN)
    assert _run(appliance).returncode == 0
    assert _status_record(appliance)["STATE"] == "ready"
    assert not _network_record_path(appliance).exists()


def test_d451b_lan_lost_during_health_waits_then_rechecks_health_on_recovery(appliance):
    _converged_later_boot(appliance)
    hook = appliance["state"].parent / "lose-lan"
    once = appliance["state"].parent / "lost-lan"
    _write_executable(hook, f'''#!/bin/bash
if [ ! -e {shlex.quote(str(once))} ]; then
  : > "$FAKE_IP_ADDR"
  touch {shlex.quote(str(once))}
fi
''')
    appliance["env"]["HEALTH_NETWORK_HOOK"] = str(hook)
    worker = appliance["spawn"]()
    try:
        _await_status(appliance, "waiting")
        assert "STATUS:ready:" not in _committed_statuses(appliance)
        assert _network_observation(appliance).is_waiting
        _set_lan(appliance, ONE_LAN, ONE_LAN_ROUTE)
        stdout, stderr = worker.proc.communicate(timeout=15)
        assert worker.proc.returncode == 0, stdout + stderr
        events = _lifecycle_events(appliance)
        wait = events.index("STATUS:waiting:network_unavailable")
        resume = events.index("STATUS:starting:", wait)
        ready = events.index("STATUS:ready:")
        assert "HEALTH:API" in events[resume:ready]
        assert "HEALTH:UI" in events[resume:ready]
        assert _network_observation(appliance).valid
    finally:
        appliance["owned"].release_all()


@pytest.mark.parametrize("setup_name", ["ng-setup0", "ng-onboard0"])
@pytest.mark.parametrize("lan", [NO_LAN, ONE_LAN, "3: wlan0 inet 192.168.8.192/24 scope global wlan0\n"])
def test_d451b_setup_identity_is_excluded_with_or_without_a_real_lan(appliance, setup_name, lan):
    _converged_later_boot(appliance)
    appliance["env"]["NODEGARDEN_SETUP_INTERFACE"] = setup_name
    _set_lan(appliance, lan + f"9: {setup_name} inet 10.42.0.1/24 scope global {setup_name}\n",
             f"default dev {setup_name} metric 1\n")
    worker = appliance["spawn"]()
    try:
        if not lan:
            _await_status(appliance, "waiting")
            assert _network_observation(appliance).is_waiting
            assert worker.proc.poll() is None
            assert not any(e.startswith("COMPOSE:") for e in _lifecycle_events(appliance))
        else:
            stdout, stderr = worker.proc.communicate(timeout=15)
            assert worker.proc.returncode == 0, stdout + stderr
            assert _status_record(appliance)["STATE"] == "ready"
            assert _network_observation(appliance).valid
            assert _network_record(appliance)["hub_address"] == lan.split()[3].split("/")[0]
        assert "10.42.0.1" not in _network_record_path(appliance).read_text()
    finally:
        appliance["owned"].release_all()


@pytest.mark.parametrize("child_rc", [1, 3, 4])
def test_d451b_failed_candidate_enumeration_cannot_accept_partial_output(appliance, child_rc):
    _converged_later_boot(appliance)
    installer = appliance["payload"] / "bundle/install.sh"
    original = installer.read_text()
    # Override AFTER the real installer is sourced, so this definition wins.
    anchor = "health_host() {"
    assert anchor in original, "installer double lost its override anchor"
    body = original.replace(
        anchor,
        f'''list_hub_candidates() {{
  printf '192.168.4.31\\teth0\\n'
  return {child_rc}
}}
{anchor}''', 1,
    )
    installer.write_text(body)
    result = _run(appliance)
    assert result.returncode == 1
    assert _committed_statuses(appliance) == [
        "STATUS:starting:", "STATUS:failed:service_convergence_failed",
    ]


@pytest.mark.parametrize("variable,value", [
    ("NODEGARDEN_APPLIANCE_LAN_WAIT_INTERVAL", "-1"),
    ("NODEGARDEN_APPLIANCE_LAN_PROBE_TIMEOUT", "0"),
    ("NODEGARDEN_APPLIANCE_LAN_PROBE_TIMEOUT", "bad"),
])
def test_d451b_invalid_probe_configuration_is_terminal(appliance, variable, value):
    _converged_later_boot(appliance)
    appliance["env"][variable] = value
    result = _run(appliance)
    assert result.returncode == 23
    record = _status_record(appliance)
    assert (record["STATE"], record["DETAIL"], record["RETRYABLE"]) == (
        "failed", "configuration_invalid", "false",
    )
    assert "STATUS:ready:" not in _committed_statuses(appliance)


def test_d451b_failed_wait_publication_stops_before_convergence(appliance):
    _converged_later_boot(appliance)
    _set_lan(appliance, NO_LAN)
    appliance["env"]["STATUS_VOLATILE_FAIL_ON"] = "waiting"
    assert _run(appliance).returncode == 1
    assert _committed_statuses(appliance) == ["STATUS:starting:"]
    assert not any(e.startswith("COMPOSE:") for e in _lifecycle_events(appliance))


@pytest.mark.parametrize("phase", ["waiting", "probe"])
def test_d451b_signal_finalizes_once_and_never_publishes_ready(appliance, phase):
    _converged_later_boot(appliance)
    _set_lan(appliance, NO_LAN)
    appliance["env"]["NODEGARDEN_APPLIANCE_LAN_WAIT_INTERVAL"] = "1"
    if phase == "probe":
        appliance["env"]["LAN_HELPER_INIT_HANG"] = "1"
        appliance["env"]["NODEGARDEN_APPLIANCE_LAN_PROBE_TIMEOUT"] = "1"
    else:
        sleep = shlex.quote(shutil.which("sleep"))
        _write_executable(appliance["state"].parent / "bin/sleep", f'''#!/bin/bash
printf 'LAN_WAIT:SLEEP\\n' >> "$EVENT_LOG"
exec {sleep} "$@"
''')
    worker = appliance["spawn"]()
    try:
        _await_status(appliance, "waiting" if phase == "waiting" else "starting")
        # A status file can become visible before its publisher returns.
        # Signal the requested phase, not that publication window.
        event = "LAN_PROBE:HANG" if phase == "probe" else "LAN_WAIT:SLEEP"
        deadline = time.monotonic() + 5
        while event not in _lifecycle_events(appliance):
            assert time.monotonic() < deadline, f"{phase} never started"
            time.sleep(0.01)
        worker.proc.terminate()
        worker.proc.communicate(timeout=5)
        assert worker.proc.returncode != 0
        assert _status_record(appliance)["STATE"] == "failed"
        statuses = _committed_statuses(appliance)
        assert statuses.count("STATUS:failed:service_convergence_failed") == 1
        assert "STATUS:ready:" not in statuses
    finally:
        appliance["owned"].release_all()


def test_d451b_wait_overwrites_stale_ready_and_retry_restarts_observation_count(appliance):
    _converged_later_boot(appliance)
    assert _run(appliance).returncode == 0
    _reboot(appliance, "77777777-8888-4999-aaaa-bbbbbbbbbbbb")
    _set_lan(appliance, NO_LAN)
    appliance["env"]["NODEGARDEN_APPLIANCE_LAN_WAIT_INTERVAL"] = "1"
    for _ in range(2):
        _clear_events(appliance)
        # Remove only fixture status so an earlier waiting record cannot
        # satisfy the synchronization for this new worker invocation.
        (appliance["volatile_state"] / "status").unlink(missing_ok=True)
        appliance["spawn"]()
        try:
            _await_status(appliance, "waiting")
            record = _network_record(appliance)
            assert record["boot_id"] == _boot_id(appliance)
            assert record["attempts"] == "1"
            assert record["waiting_since"]
            assert _network_observation(appliance).is_waiting
        finally:
            appliance["owned"].release_all()


# ── D4.5.1c — guarded provisioning-seed correction ─────────────
# The seed (HUB_ADDRESS) is the address baked into new nodes at flash time.
# It is a DIFFERENT question from the LAN gate above, which owns READY.
# These prove the worker picks the right moment and owns none of the
# decision; the decision itself is tested against install.sh directly in
# test_installer_hub_seed_provenance.py.

SEED_PROVENANCE = ".hub-seed-provenance"
OLD_SEED = "192.168.4.31"
NEW_SEED = "192.168.9.77"
NEW_SEED_LAN = f"2: eth0    inet {NEW_SEED}/24 scope global eth0\n"


def _seed_env(appliance: dict, address: str, base_url: str | None = None) -> None:
    url = base_url if base_url is not None else f"http://{address}:80"
    (appliance["install"] / ".env").write_text(
        f'HUB_ADDRESS="{address}"\nHUB_BASE_URL="{url}"\nCUSTOM_SETTING=keep-me\n'
    )


def _seed_provenance(appliance: dict, **over: str) -> None:
    values = {
        "schema": "nodegarden-hub-seed-provenance/1",
        "mode": "auto",
        "mode_source": "installer_derived",
        "managed_address": OLD_SEED,
        "managed_base_url": f"http://{OLD_SEED}:80",
        "managed_base_url_derived": "true",
        "managed_http_port": "80",
        "managed_utc": "2026-10-01T10:00:00Z",
        "pending_address": "",
        "pending_base_url": "",
        "pending_utc": "",
    }
    values.update(over)
    (appliance["install"] / SEED_PROVENANCE).write_text(
        "".join(f"{k}={v}\n" for k, v in values.items())
    )


def _env_value(appliance: dict, key: str) -> str:
    for line in (appliance["install"] / ".env").read_text().splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1].strip('"')
    return ""


def _converge_function(name: str) -> list[str]:
    """One function body out of the shipped worker, for structural claims."""
    found = re.search(rf"^{name}\(\) \{{\n(.*?)^\}}", SCRIPT.read_text(), re.M | re.S)
    assert found, name
    return [line.strip() for line in found.group(1).splitlines() if line.strip()]


def test_d451c_stale_seed_moves_to_the_sole_candidate_on_a_later_boot(appliance):
    _converged_later_boot(appliance)
    _set_lan(appliance, NEW_SEED_LAN)
    _seed_env(appliance, OLD_SEED)
    _seed_provenance(appliance)
    assert _run(appliance).returncode == 0
    assert _status_record(appliance)["STATE"] == "ready"
    assert _env_value(appliance, "HUB_ADDRESS") == NEW_SEED
    assert _env_value(appliance, "HUB_BASE_URL") == f"http://{NEW_SEED}:80"
    assert _env_value(appliance, "CUSTOM_SETTING") == "keep-me"
    assert any(e.startswith("COMPOSE:") for e in _lifecycle_events(appliance))


def test_d451c_declining_to_correct_never_blocks_readiness(appliance):
    """A seed that stays put is not a fault. No provenance means legacy,
    operator-owned, never auto-correctable."""
    _converged_later_boot(appliance)
    _set_lan(appliance, NEW_SEED_LAN)
    _seed_env(appliance, OLD_SEED)
    assert _run(appliance).returncode == 0
    assert _status_record(appliance)["STATE"] == "ready"
    assert _env_value(appliance, "HUB_ADDRESS") == OLD_SEED


def test_d451c_operator_edited_seed_survives_a_later_boot(appliance):
    """The invariant, end to end through the real worker."""
    _converged_later_boot(appliance)
    _set_lan(appliance, NEW_SEED_LAN)
    _seed_env(appliance, "10.0.0.9")     # operator edited .env by hand
    _seed_provenance(appliance)          # provenance still names 192.168.4.31
    assert _run(appliance).returncode == 0
    assert _status_record(appliance)["STATE"] == "ready"
    assert _env_value(appliance, "HUB_ADDRESS") == "10.0.0.9"


def test_d451c_pinned_seed_survives_a_later_boot(appliance):
    _converged_later_boot(appliance)
    _set_lan(appliance, NEW_SEED_LAN)
    _seed_env(appliance, OLD_SEED)
    _seed_provenance(appliance, mode="pinned", mode_source="explicit_override")
    assert _run(appliance).returncode == 0
    assert _env_value(appliance, "HUB_ADDRESS") == OLD_SEED


def test_d451c_two_candidates_leave_the_seed_alone(appliance):
    """Choosing between two is a decision; this code does not decide."""
    _converged_later_boot(appliance)
    _set_lan(appliance, NEW_SEED_LAN + "3: wlan0 inet 192.168.8.9/24 scope global wlan0\n")
    _seed_env(appliance, OLD_SEED)
    _seed_provenance(appliance)
    assert _run(appliance).returncode == 0
    assert _status_record(appliance)["STATE"] == "ready"
    assert _env_value(appliance, "HUB_ADDRESS") == OLD_SEED


def test_d451c_seed_review_runs_after_the_lan_gate_and_before_compose():
    """Ordering is the contract: a candidate set must already exist, and the
    corrected .env must be in place before compose reads it."""
    main = _converge_function("main")
    later = main.index("if load_completion_marker; then")
    fresh = main.index('publish_transient_or_restart preparing "" true none fresh_preparation')
    tail = main[later:fresh]
    order = ["wait_for_lan_candidate", "correct_hub_seed_once",
             "converge_installed_stack"]
    positions = [tail.index(step) for step in order]
    assert positions == sorted(positions), list(zip(order, positions))


def test_d451c_seed_review_owns_no_decision_and_publishes_no_status():
    """Every refusal belongs to install.sh. The worker only picks the moment."""
    body = "\n".join(_converge_function("correct_hub_seed_once"))
    assert "maybe_correct_hub_seed" in body
    for forbidden in ("publish_", "finalize_", "retryable_failure",
                      "terminal_failure", "list_hub_candidates",
                      "ip -o -4 addr", "HUB_ADDRESS=", "ng-setup"):
        assert forbidden not in body, forbidden


def test_d451c_seed_and_current_lan_truth_stay_separate(appliance):
    """Two records, two meanings. Correcting the seed must not disturb the
    boot-scoped network record D4.5.1b owns."""
    _converged_later_boot(appliance)
    _set_lan(appliance, NEW_SEED_LAN)
    _seed_env(appliance, OLD_SEED)
    _seed_provenance(appliance)
    assert _run(appliance).returncode == 0
    assert _env_value(appliance, "HUB_ADDRESS") == NEW_SEED
    record = _network_record(appliance)
    assert record["state"] == "ready"
    assert record["hub_address"] == NEW_SEED
    assert record["boot_id"] == _boot_id(appliance)


def test_d4_5_2a_3_stage_installs_the_wifi_owner_from_canonical_source(tmp_path: Path):
    root = tmp_path / "root"
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode == 0, result.stdout + result.stderr
    for rel in D452_DIRS:
        path = root / rel
        assert path.is_dir() and not path.is_symlink(), rel
        assert stat.S_IMODE(path.lstat().st_mode) == 0o755, rel
    for rel, source in D452_SOURCES.items():
        path = root / rel
        assert path.is_file() and not path.is_symlink(), rel
        assert stat.S_IMODE(path.lstat().st_mode) == 0o644, rel
        assert _sha256(path) == _sha256(source), rel
    assert sorted(p.name for p in (root / D452_DIRS[0]).iterdir()) == ["wifi_owner.py"]
    assert sorted(p.name for p in (root / D452_DIRS[1]).iterdir()) == ["wifi_provision.py"]
    for rel, target in D452_WANTS.items():
        assert os.readlink(root / rel) == target, rel
    nm_wants = root / "etc/systemd/system/NetworkManager.service.wants"
    assert sorted(p.name for p in nm_wants.iterdir()) == [
        "nodegarden-wifi-import.service", "nodegarden-wifi-radio.service",
    ]
    # NetworkManager's start gate (§16.2 S7): one vendor drop-in, nothing else.
    gate_dir = (root / D452_GATE).parent
    assert stat.S_IMODE(gate_dir.lstat().st_mode) == 0o755 and not gate_dir.is_symlink()
    assert sorted(p.name for p in gate_dir.iterdir()) == ["nodegarden-wifi-gate.conf"]
    assert f"-d -o 0 -g 0 -m 0755 {gate_dir}\n" in (tmp_path / "install.log").read_text()
    # §16.2.4: systemd-rfkill gets one vendor drop-in, its ExecStartPre=;
    # there is no NodeGarden rfkill unit and no link to one anywhere.
    rfkill_dir = (root / D452_RFKILL_DROPIN).parent
    assert stat.S_IMODE(rfkill_dir.lstat().st_mode) == 0o755 and not rfkill_dir.is_symlink()
    assert sorted(p.name for p in rfkill_dir.iterdir()) == ["nodegarden-wifi-rfkill-saved.conf"]
    assert f"-d -o 0 -g 0 -m 0755 {rfkill_dir}\n" in (tmp_path / "install.log").read_text()
    assert not [p for p in (root / "etc/systemd").rglob("nodegarden-wifi-rfkill-saved*")]
    assert not [p for p in (root / "usr/lib/systemd").rglob("nodegarden-wifi-rfkill-saved*")
                if p != root / D452_RFKILL_DROPIN]
    # Installed, never run: no Wi-Fi state, profile or artifact.
    for rel in (
        "var/lib/nodegarden-appliance", "run/nodegarden-appliance", "var/lib/NetworkManager",
        "boot/firmware/nodegarden-wifi-provision", "boot/firmware/nodegarden-wifi-provision.partial",
        "boot/firmware/._nodegarden-wifi-provision", "boot/firmware/._nodegarden-wifi-provision.partial",
    ):
        assert not os.path.lexists(root / rel), rel
    # D4.5.2a-4: the boot-FAT capability marker, byte for byte (§19.3).
    marker = root / D452_MARKER
    assert marker.is_file() and not marker.is_symlink()
    assert marker.read_bytes() == (REPO_ROOT / "scripts/appliance/provisioning/nodegarden-boot.id").read_bytes()
    install_log = (tmp_path / "install.log").read_text()
    for rel in D452_SOURCES:
        assert f"-o 0 -g 0 -m 0644" in install_log and rel.rsplit("/", 1)[1] in install_log
    # NetworkManager's keyfile directory: the same directory, made root-only
    # (§15), still empty, and nothing else under /etc/NetworkManager.
    connections = root / "etc/NetworkManager/system-connections"
    assert connections.is_dir() and not connections.is_symlink()
    assert stat.S_IMODE(connections.lstat().st_mode) == 0o700
    assert list(connections.iterdir()) == []
    assert sorted(p.name for p in (root / "etc/NetworkManager").iterdir()) == ["system-connections"]
    assert f"-d -o 0 -g 0 -m 0700 {connections}\n" in install_log


def test_d3_2_and_d3_3_profiles_leave_networkmanagers_directory_alone(tmp_path: Path):
    root = tmp_path / "root"
    assert _stage_firstboot(root, enabled=False).returncode == 0
    connections = root / "etc/NetworkManager/system-connections"
    assert stat.S_IMODE(connections.lstat().st_mode) == 0o755
    # Nor gate NetworkManager: without the Wi-Fi owner there is no permit.
    assert not os.path.lexists((root / D452_GATE).parent)
    # Nor claim the capability: nothing on this FAT would import an artifact.
    assert not os.path.lexists(root / D452_MARKER)


@pytest.mark.parametrize("shape", ["missing", "symlink", "file"])
def test_d4_5_2a_3_refuses_a_base_without_a_real_connections_directory(tmp_path: Path, shape):
    root = tmp_path / "root"
    nm = root / "etc/NetworkManager"
    nm.mkdir(parents=True)
    if shape == "symlink":
        (tmp_path / "elsewhere").mkdir(mode=0o755)
        (nm / "system-connections").symlink_to(tmp_path / "elsewhere")
    elif shape == "file":
        (nm / "system-connections").write_text("")
    result = _stage_firstboot(root, enabled=True, nm_connections=False)
    assert result.returncode != 0
    assert "system-connections directory is missing or not a real directory" in result.stdout + result.stderr
    assert not (root / "usr/lib/nodegarden-appliance/wifi").exists(), "refused before any mutation"
    if shape == "symlink":
        assert stat.S_IMODE((tmp_path / "elsewhere").stat().st_mode) == 0o755


@pytest.mark.parametrize("shape", ["file", "symlink"])
def test_d4_5_2a_4_refuses_a_preexisting_boot_fat_marker(tmp_path: Path, shape):
    root = tmp_path / "root"
    marker = root / D452_MARKER
    marker.parent.mkdir(parents=True)
    if shape == "symlink":
        marker.symlink_to("elsewhere")
    else:
        marker.write_bytes(b"left over\n")
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode != 0
    assert "A boot-FAT capability marker already exists" in result.stdout + result.stderr
    assert not (root / "usr/lib/nodegarden-appliance/wifi").exists(), "refused before any mutation"
    if shape == "file":
        assert marker.read_bytes() == b"left over\n"


def test_d4_5_2a_4_marker_is_the_same_in_every_image(tmp_path: Path):
    """Clone-safe: two independent builds write identical bytes, and nothing
    in them names a device, card, build or identity."""
    markers = []
    for name in ("one", "two"):
        root = tmp_path / name
        assert _stage_firstboot(root, enabled=True).returncode == 0
        markers.append((root / D452_MARKER).read_bytes())
    assert markers[0] == markers[1]
    text = markers[0].decode("ascii")
    assert text == (
        "schema=nodegarden-boot-fat-capability/1\n"
        "product=nodegarden-appliance\n"
        "provisioning=nodegarden-wifi-provision/1\n"
    )


def test_d4_5_2a_3_refuses_a_preexisting_networkmanager_gate_drop_in(tmp_path: Path):
    root = tmp_path / "root"
    (root / D452_GATE).parent.mkdir(parents=True)
    (root / D452_GATE).write_text("[Unit]\n")
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode != 0
    assert "nodegarden-wifi-gate.conf drop-in already exists" in result.stdout + result.stderr
    assert not (root / "usr/lib/nodegarden-appliance/wifi").exists(), "refused before any mutation"
    assert (root / D452_GATE).read_text() == "[Unit]\n"


@pytest.mark.parametrize("existing,message", [
    (D452_RFKILL_DROPIN, "systemd-rfkill nodegarden-wifi-rfkill-saved.conf drop-in already exists"),
])
def test_d4_5_2_refuses_a_preexisting_systemd_rfkill_drop_in(tmp_path: Path, existing, message):
    root = tmp_path / "root"
    (root / existing).parent.mkdir(parents=True)
    (root / existing).write_text("[Unit]\n")
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode != 0
    assert message in result.stdout + result.stderr
    assert not (root / "usr/lib/nodegarden-appliance/wifi").exists(), "refused before any mutation"
    assert (root / existing).read_text() == "[Unit]\n"


@pytest.mark.parametrize("existing", [
    "etc/systemd/system/NetworkManager.service.wants/nodegarden-wifi-import.service",
    "etc/systemd/system/NetworkManager.service.wants/nodegarden-wifi-radio.service",
    "etc/systemd/system/multi-user.target.wants/nodegarden-wifi-import.service",
])
def test_d4_5_2a_3_refuses_a_preexisting_wifi_enablement(tmp_path: Path, existing):
    root = tmp_path / "root"
    (root / existing).parent.mkdir(parents=True, exist_ok=True)
    (root / existing).symlink_to("/dev/null")
    result = _stage_firstboot(root, enabled=True)
    assert result.returncode != 0
    assert "enablement already exists" in result.stdout + result.stderr
    assert not (root / "usr/lib/nodegarden-appliance/wifi").exists()
