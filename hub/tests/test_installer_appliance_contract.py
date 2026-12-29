"""The Appliance contract: a machine NodeGarden owns, installed with nobody
watching.

D3.1 hardens the shared installer for the frozen plug-and-play product model:
flash media, insert, boot, and NodeGarden becomes available. No Linux login,
no hostname question, no HUB_ADDRESS question, no config file, no Docker
command. The properties that follow from that are testable, and they are
tested here rather than assumed:

* a normal appliance install never reads stdin;
* no LAN address is a *state*, not a failure — the install waits, and
  continues by itself when an address appears;
* the containers run as a deliberate non-root identity that survives reruns;
* mDNS is verified with a tool that is actually installed, so the check
  cannot pass by being absent;
* every image the stack needs is accounted for, so an incomplete offline
  payload cannot look like a success.

Host mode is a guest on somebody else's machine and none of this applies to
it. Each behaviour below is paired with the host-mode assertion that it did
not change.
"""

from __future__ import annotations

import shlex
import subprocess
import time
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALLER = REPO_ROOT / "install.sh"
BOOT_ID = "11111111-2222-3333-4444-555555555555"

# Every prompt string the installer can emit. A normal appliance install must
# produce none of them, whatever happens to be on stdin.
PROMPTS = [
    "Which address should ESP32 nodes use?",
    "Hub address reachable by ESP32 nodes",
    "WiFi SSID for ESP32 nodes",
    "Proceed with this plan?",
    "Install Docker via get.docker.com?",
]


def _bash(body: str, *, stdin: str | None = None, check: bool = True, timeout: int = 60):
    script = f"source {shlex.quote(str(INSTALLER))}\n{body}"
    return subprocess.run(
        ["bash", "-c", script],
        input=stdin,
        text=True,
        capture_output=True,
        check=check,
        timeout=timeout,
    )


# `read -p` writes its prompt to the terminal, so with stdin on a pipe the
# text never reaches stdout or stderr and "no prompt string in the output" is
# not proof of anything. This shadows the read builtin instead: any attempt to
# prompt is recorded and refused, and reads that are not prompts still work.
def _prompt_recorder(record: Path) -> str:
    return f"""
NG_PROMPTS={shlex.quote(str(record))}
read() {{
  case "$*" in
    *" -p "*) printf '%s\\n' "$*" >> "$NG_PROMPTS"; return 1 ;;
  esac
  builtin read "$@"
}}
"""


def _prompts(record: Path) -> str:
    return record.read_text() if record.exists() else ""


# ── Network fake ───────────────────────────────────────────────
# `ip` reads its answers out of two files, so a test can change what the
# machine's network looks like *while the installer is running* — which is
# the whole point of the auto-resume contract.

def _network_files(tmp_path: Path, addresses: str = "", routes: str = ""):
    addr_file = tmp_path / "ip-addr"
    route_file = tmp_path / "ip-route"
    addr_file.write_text(addresses)
    route_file.write_text(routes)
    return addr_file, route_file


def _fake_ip(addr_file: Path, route_file: Path) -> str:
    return f"""
ip() {{
  case "$*" in
    "-o -4 addr show scope global") cat {shlex.quote(str(addr_file))} ;;
    "-4 route show default") cat {shlex.quote(str(route_file))} ;;
  esac
  return 0
}}
"""


def _read_state(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text().splitlines():
        if line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key] = value
    return values


def _spawn_wait(tmp_path: Path, addr_file: Path, route_file: Path, state_file: Path):
    """Run the real, unbounded appliance wait as its own process, with no
    terminal and no stdin. Nothing is capped or shortened except the poll
    interval — the loop under test is the shipped one."""
    boot_id = tmp_path / "boot-id"
    boot_id.write_text(BOOT_ID + "\n")
    body = _fake_ip(addr_file, route_file) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
export NODEGARDEN_NETWORK_STATE_PATH={shlex.quote(str(state_file))}
export NODEGARDEN_BOOT_ID_PATH={shlex.quote(str(boot_id))}
export NODEGARDEN_NETWORK_WAIT_INTERVAL=1
resolve_hub_address {shlex.quote(str(tmp_path / '.env'))} 1 0 '' 1
"""
    return subprocess.Popen(
        ["bash", "-c", f"source {shlex.quote(str(INSTALLER))}\n{body}"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _await_state(state_file: Path, want: str, timeout: float = 15.0) -> dict[str, str]:
    deadline = time.monotonic() + timeout
    seen: dict[str, str] = {}
    while time.monotonic() < deadline:
        seen = _read_state(state_file)
        if seen.get("state") == want:
            return seen
        time.sleep(0.2)
    raise AssertionError(f"state never became {want!r}; last saw {seen}")


# ── A. No usable LAN address is a state, not a failure ─────────

def test_appliance_without_a_lan_address_waits_instead_of_failing(tmp_path):
    """The D3.0 blocker. `resolve_hub_address` used to die here, which made a
    networkless appliance boot an unrecoverable installation failure."""
    addr_file, route_file = _network_files(tmp_path)
    state_file = tmp_path / "appliance-network"
    proc = _spawn_wait(tmp_path, addr_file, route_file, state_file)
    try:
        state = _await_state(state_file, "waiting_for_network")
        assert state["reason"] == "no_lan_address"
        assert state["hub_address"] == ""
        assert state["waiting_since"]

        # Still waiting several polls later: this state is safe to sit in.
        time.sleep(3)
        assert proc.poll() is None, "the installer exited instead of waiting"
        assert _read_state(state_file)["state"] == "waiting_for_network"
        assert int(_read_state(state_file)["attempts"]) > 1
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_appliance_waiting_for_network_never_prompts(tmp_path):
    addr_file, route_file = _network_files(tmp_path)
    state_file = tmp_path / "appliance-network"
    proc = _spawn_wait(tmp_path, addr_file, route_file, state_file)
    try:
        _await_state(state_file, "waiting_for_network")
        time.sleep(2)
    finally:
        proc.kill()
        out, err = proc.communicate(timeout=10)
    combined = out + err
    for prompt in PROMPTS:
        assert prompt not in combined
    assert "HUB_ADDRESS" not in combined, "the appliance asked for a Hub address"
    assert "hostname" not in combined.lower() or "waiting" in combined.lower()


def test_waiting_state_is_machine_readable_and_not_a_config_file(tmp_path):
    addr_file, route_file = _network_files(tmp_path)
    state_file = tmp_path / "appliance-network"
    proc = _spawn_wait(tmp_path, addr_file, route_file, state_file)
    try:
        _await_state(state_file, "waiting_for_network")
    finally:
        proc.kill()
        proc.wait(timeout=10)
    text = state_file.read_text()
    assert "Edits are overwritten" in text
    state = _read_state(state_file)
    expected_keys = (
        "schema", "boot_id", "state", "reason", "hub_address",
        "waiting_since", "attempts", "updated",
    )
    assert tuple(state) == expected_keys
    for key in expected_keys:
        assert key in state, f"{key} missing from the machine-readable state"
    assert state["schema"] == "nodegarden-appliance-network/1"
    assert state["boot_id"] == BOOT_ID
    assert state_file.stat().st_mode & 0o777 == 0o644
    assert list(tmp_path.glob("appliance-network.tmp.*")) == []
    assert all(secret not in text.lower() for secret in ("ssid", "passphrase", "password"))


def test_a_setup_ap_alone_is_waiting_for_network_and_never_readiness(tmp_path):
    """D4.5.1. A future guided-onboarding access point is a means of
    configuration, not the address a garden runs on.

    With only the setup interface up, the appliance has no valid LAN
    candidate, so it must sit in exactly the existing unbounded wait — never
    write a setup-only HUB_ADDRESS, and never report ready. Joining a home
    network then resumes the same installation, as it always did."""
    addr_file, route_file = _network_files(
        tmp_path,
        addresses="9: ng-setup0 inet 10.42.0.1/24 brd 10.42.0.255 scope global ng-setup0\n",
        routes="default dev ng-setup0 metric 1\n",
    )
    state_file = tmp_path / "appliance-network"
    proc = _spawn_wait(tmp_path, addr_file, route_file, state_file)
    try:
        state = _await_state(state_file, "waiting_for_network")
        assert state["reason"] == "no_lan_address"
        assert state["hub_address"] == ""

        time.sleep(3)
        assert proc.poll() is None, "the installer resolved a setup-only address"
        assert _read_state(state_file)["state"] == "waiting_for_network"

        # Onboarding succeeds: the station interface joins the home network
        # while the setup AP is still up and being torn down.
        addr_file.write_text(
            "3: wlan0 inet 192.168.8.192/24 scope global wlan0\n"
            "9: ng-setup0 inet 10.42.0.1/24 brd 10.42.0.255 scope global ng-setup0\n"
        )
        route_file.write_text(
            "default dev ng-setup0 metric 1\n"
            "default via 192.168.8.1 dev wlan0 proto dhcp metric 600\n"
        )
        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 0, err
        assert out.strip() == "192.168.8.192"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)

    state = _read_state(state_file)
    assert state["state"] == "ready"
    assert state["hub_address"] == "192.168.8.192"


def test_network_state_writer_refuses_a_symlink_target(tmp_path):
    boot_id = tmp_path / "boot-id"
    boot_id.write_text(BOOT_ID + "\n")
    target = tmp_path / "target"
    target.write_text("preserve me\n")
    state_file = tmp_path / "appliance-network"
    state_file.symlink_to(target)

    result = _bash(f"""
BASE={shlex.quote(str(tmp_path))}
NODEGARDEN_NETWORK_STATE_PATH={shlex.quote(str(state_file))}
NODEGARDEN_BOOT_ID_PATH={shlex.quote(str(boot_id))}
NG_NETWORK_WAIT_SINCE=2026-09-24T08:00:00Z
NG_NETWORK_WAIT_ATTEMPTS=1
write_appliance_network_state waiting_for_network no_lan_address
""")

    assert result.returncode == 0
    assert state_file.is_symlink()
    assert target.read_text() == "preserve me\n"
    assert list(tmp_path.glob("appliance-network.tmp.*")) == []


# ── B. The install resumes by itself ───────────────────────────

def test_network_appearing_resumes_the_same_installation(tmp_path):
    """Nobody re-runs install.sh, systemctl or docker. The install that was
    already waiting continues on its own."""
    addr_file, route_file = _network_files(tmp_path)
    state_file = tmp_path / "appliance-network"
    proc = _spawn_wait(tmp_path, addr_file, route_file, state_file)
    try:
        _await_state(state_file, "waiting_for_network")

        # A cable is plugged in / D4 supplies Wi-Fi credentials.
        addr_file.write_text("2: eth0 inet 192.168.4.31/24 scope global eth0\n")
        route_file.write_text("default via 192.168.4.1 dev eth0 metric 100\n")

        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 0, err
        assert out.strip() == "192.168.4.31"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)

    state = _read_state(state_file)
    assert state["state"] == "ready"
    assert state["hub_address"] == "192.168.4.31"


def test_resume_is_reported_without_asking_for_anything(tmp_path):
    addr_file, route_file = _network_files(tmp_path)
    state_file = tmp_path / "appliance-network"
    proc = _spawn_wait(tmp_path, addr_file, route_file, state_file)
    try:
        _await_state(state_file, "waiting_for_network")
        addr_file.write_text("2: eth0 inet 10.20.30.40/24 scope global eth0\n")
        route_file.write_text("default via 10.20.30.1 dev eth0 metric 100\n")
        out, err = proc.communicate(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
    assert proc.returncode == 0
    assert "Network available" in err
    for prompt in PROMPTS:
        assert prompt not in (out + err)


def test_rerunning_the_wait_is_idempotent(tmp_path):
    """An installer restart re-enters the same state rather than tripping
    over what the previous run wrote."""
    addr_file, route_file = _network_files(tmp_path)
    state_file = tmp_path / "appliance-network"
    for _ in range(2):
        proc = _spawn_wait(tmp_path, addr_file, route_file, state_file)
        try:
            state = _await_state(state_file, "waiting_for_network")
            assert state["reason"] == "no_lan_address"
        finally:
            proc.kill()
            proc.wait(timeout=10)

    addr_file.write_text("2: eth0 inet 172.20.1.5/24 scope global eth0\n")
    route_file.write_text("default via 172.20.1.1 dev eth0 metric 100\n")
    proc = _spawn_wait(tmp_path, addr_file, route_file, state_file)
    out, _ = proc.communicate(timeout=30)
    assert proc.returncode == 0
    assert out.strip() == "172.20.1.5"
    assert _read_state(state_file)["state"] == "ready"


# ── Ambiguity is waited on, never guessed ──────────────────────

def test_ambiguous_network_waits_rather_than_picking_an_address(tmp_path):
    """Zero-interaction is not guess-at-all-costs. Two equally plausible
    addresses stay ambiguous until the network settles."""
    addr_file, route_file = _network_files(
        tmp_path,
        addresses=(
            "2: eth0 inet 192.168.1.20/24 scope global eth0\n"
            "3: wlan0 inet 192.168.8.192/24 scope global wlan0\n"
        ),
        routes=(
            "default via 192.168.1.1 dev eth0 metric 100\n"
            "default via 192.168.8.1 dev wlan0 metric 100\n"
        ),
    )
    state_file = tmp_path / "appliance-network"
    proc = _spawn_wait(tmp_path, addr_file, route_file, state_file)
    try:
        state = _await_state(state_file, "waiting_for_network")
        assert state["reason"] == "ambiguous_lan_address"
        time.sleep(2)
        assert proc.poll() is None
        assert _read_state(state_file)["hub_address"] == ""
    finally:
        proc.kill()
        out, err = proc.communicate(timeout=10)
    for prompt in PROMPTS:
        assert prompt not in (out + err)


def test_ambiguity_resolving_to_one_address_continues_the_install(tmp_path):
    addr_file, route_file = _network_files(
        tmp_path,
        addresses=(
            "2: eth0 inet 192.168.1.20/24 scope global eth0\n"
            "3: wlan0 inet 192.168.8.192/24 scope global wlan0\n"
        ),
        routes=(
            "default via 192.168.1.1 dev eth0 metric 100\n"
            "default via 192.168.8.1 dev wlan0 metric 100\n"
        ),
    )
    state_file = tmp_path / "appliance-network"
    proc = _spawn_wait(tmp_path, addr_file, route_file, state_file)
    try:
        _await_state(state_file, "waiting_for_network")
        # Wi-Fi drops; the wired address is now the only default route.
        addr_file.write_text("2: eth0 inet 192.168.1.20/24 scope global eth0\n")
        route_file.write_text("default via 192.168.1.1 dev eth0 metric 100\n")
        out, err = proc.communicate(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
    assert proc.returncode == 0, err
    assert out.strip() == "192.168.1.20"


# ── D. The power-user override still wins ──────────────────────

def test_explicit_hub_address_override_skips_the_wait_entirely(tmp_path):
    addr_file, route_file = _network_files(tmp_path)
    body = _fake_ip(addr_file, route_file) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
export NODEGARDEN_NETWORK_STATE_PATH={shlex.quote(str(tmp_path / 'appliance-network'))}
export NODEGARDEN_NETWORK_WAIT_INTERVAL=1
resolve_hub_address {shlex.quote(str(tmp_path / '.env'))} 1 1 'hub.example.lan' 1
"""
    result = _bash(body, stdin="", timeout=20)
    assert result.stdout.strip() == "hub.example.lan"


def test_an_existing_env_address_skips_the_wait_on_rerun(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("HUB_ADDRESS='192.168.9.9'\n")
    addr_file, route_file = _network_files(tmp_path)
    body = _fake_ip(addr_file, route_file) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
export NODEGARDEN_NETWORK_STATE_PATH={shlex.quote(str(tmp_path / 'appliance-network'))}
export NODEGARDEN_NETWORK_WAIT_INTERVAL=1
resolve_hub_address {shlex.quote(str(env_path))} 1 0 '' 1
"""
    result = _bash(body, stdin="", timeout=20)
    assert result.stdout.strip() == "192.168.9.9"


# ── E / K. Host mode is untouched ──────────────────────────────

def test_host_mode_still_fails_an_unattended_ambiguous_install(tmp_path):
    """The guest posture is unchanged: it does not wait forever on somebody
    else's machine, it says what it needs and stops."""
    addr_file, route_file = _network_files(
        tmp_path,
        addresses=(
            "2: eth0 inet 192.168.1.20/24 scope global eth0\n"
            "3: wlan0 inet 192.168.8.192/24 scope global wlan0\n"
        ),
    )
    body = _fake_ip(addr_file, route_file) + f"""
INSTALL_MODE=host
resolve_hub_address {shlex.quote(str(tmp_path / '.env'))} 1 0 ''
"""
    result = _bash(body, check=False, timeout=20)
    assert result.returncode != 0
    assert "Set HUB_ADDRESS" in result.stderr


def test_host_mode_still_asks_interactively(tmp_path):
    addr_file, route_file = _network_files(
        tmp_path,
        addresses=(
            "2: eth0 inet 192.168.1.20/24 scope global eth0\n"
            "3: wlan0 inet 192.168.8.192/24 scope global wlan0\n"
        ),
    )
    body = _fake_ip(addr_file, route_file) + f"""
INSTALL_MODE=host
resolve_hub_address {shlex.quote(str(tmp_path / '.env'))} 0 0 ''
"""
    result = _bash(body, stdin="1\n", timeout=20)
    assert result.stdout.strip() == "192.168.1.20"
    # It offered the choice and consumed the answer — the guided host path.
    assert "NodeGarden found these possible local Hub addresses" in result.stderr
    assert "192.168.8.192" in result.stderr


def test_appliance_mode_is_non_interactive_without_yes():
    """--yes is what makes a *host* install unattended. An appliance is
    unattended because of what it is."""
    assert _bash("INSTALL_MODE=appliance\nASSUME_YES=0\nnoninteractive_install",
                 check=False).returncode == 0
    assert _bash("INSTALL_MODE=host\nASSUME_YES=0\nnoninteractive_install",
                 check=False).returncode != 0
    assert _bash("INSTALL_MODE=host\nASSUME_YES=1\nnoninteractive_install",
                 check=False).returncode == 0


def test_the_installer_passes_the_wait_flag_only_in_appliance_mode():
    """Structural: host mode must never reach the waiting branch."""
    text = INSTALLER.read_text()
    assert "WAIT_FOR_NETWORK=0\nhost_owns_machine && WAIT_FOR_NETWORK=1" in text
    assert '"$WAIT_FOR_NETWORK")' in text


# ── C / Phase 15. No console, no stdin ─────────────────────────

def _appliance_decision_points(tmp_path: Path, record: Path, *, extra: str = "") -> str:
    addr_file, route_file = _network_files(
        tmp_path,
        addresses="2: eth0 inet 192.168.4.31/24 scope global eth0\n",
        routes="default via 192.168.4.1 dev eth0 metric 100\n",
    )
    return _prompt_recorder(record) + _fake_ip(addr_file, route_file) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
ASSUME_YES=0
DEV_MODE=0
DOCKER_STATE=ready
PLAN_VERSION=0.1.0-alpha.2
RUN_USER=nodegarden
NG_SERVICE_USER=nodegarden
HTTP_BIND_ADDR_VALUE=0.0.0.0
HTTP_PORT_VALUE=80
MQTT_BIND_ADDR_VALUE=0.0.0.0
MQTT_PORT_VALUE=1883
export NODEGARDEN_NETWORK_STATE_PATH={shlex.quote(str(tmp_path / 'appliance-network'))}
export NODEGARDEN_NETWORK_WAIT_INTERVAL=1
{extra}
NON_INTERACTIVE=0
noninteractive_install && NON_INTERACTIVE=1
render_install_plan
confirm_plan
echo "HUB=$(resolve_hub_address {shlex.quote(str(tmp_path / '.env'))} "$NON_INTERACTIVE" 0 '' 1)"
echo "SSID=$(resolve_wifi_ssid {shlex.quote(str(tmp_path / '.env'))} "$NON_INTERACTIVE" 0 '')"
"""


def test_the_normal_ethernet_appliance_path_needs_no_input(tmp_path):
    """Boot, DHCP, done. Every decision the installer makes on the normal
    appliance path is made without asking anybody anything."""
    record = tmp_path / "prompts"
    result = subprocess.run(
        ["bash", "-c",
         f"source {shlex.quote(str(INSTALLER))}\n"
         + _appliance_decision_points(tmp_path, record)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "HUB=192.168.4.31" in result.stdout
    assert _prompts(record) == "", f"appliance prompted: {_prompts(record)}"


def test_the_same_path_still_needs_no_input_without_a_terminal(tmp_path):
    """stdin closed entirely — a systemd-driven first boot."""
    record = tmp_path / "prompts"
    script = (f"source {shlex.quote(str(INSTALLER))}\n"
              + _appliance_decision_points(tmp_path, record))
    result = subprocess.run(
        ["bash", "-c", f"exec 0<&- ; {script}"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert _prompts(record) == ""
    assert "HUB=192.168.4.31" in result.stdout


def test_host_mode_without_a_terminal_still_demands_consent(tmp_path):
    """Unchanged guest behaviour: it refuses to proceed silently on somebody
    else's machine, and says how to approve the plan."""
    body = f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=host
ASSUME_YES=0
confirm_plan
"""
    result = subprocess.run(
        ["bash", "-c", f"source {shlex.quote(str(INSTALLER))}\n{body}"],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode != 0
    assert "--yes" in result.stderr


def test_docker_consent_is_never_asked_for_on_an_appliance():
    """A machine NodeGarden owns has nobody at a console to consent, and
    Docker is part of what the appliance owns. Host mode still asks, and an
    unattended host install still requires the explicit flag."""
    text = INSTALLER.read_text()
    guard = 'if [ "$INSTALL_DOCKER_OK" -ne 1 ] && ! host_owns_machine; then'
    assert guard in text
    prompt_index = text.index("Install Docker via get.docker.com?")
    guard_index = text.index(guard)
    assert guard_index < prompt_index
    # The host-mode requirement is untouched.
    assert "Required\n#                      for an unattended install" in text


# ── F / G. A deliberate, non-root, stable runtime identity ─────

def _identity_env(tmp_path: Path, *, passwd: str = "", group: str = "",
                  reset: bool = True) -> str:
    """reset=False keeps whatever a previous run wrote into the fake account
    database — which is the only way to actually exercise a rerun."""
    passwd_file = tmp_path / "passwd"
    group_file = tmp_path / "group"
    calls = tmp_path / "calls"
    if reset or not passwd_file.exists():
        passwd_file.write_text(passwd)
    if reset or not group_file.exists():
        group_file.write_text(group)
    return f"""
NG_PASSWD={shlex.quote(str(passwd_file))}
NG_GROUP={shlex.quote(str(group_file))}
NG_CALLS={shlex.quote(str(calls))}
record() {{ printf '%s\\n' "$*" >> "$NG_CALLS"; }}
getent() {{
  case "$1" in
    passwd) grep -q "^$2:" "$NG_PASSWD" ;;
    group)  grep -q "^$2:" "$NG_GROUP" ;;
    *) return 1 ;;
  esac
}}
id() {{
  case "$1" in
    -u) awk -F: -v n="$2" '$1 == n {{print $3}}' "$NG_PASSWD" ;;
    -g) awk -F: -v n="$2" '$1 == n {{print $4}}' "$NG_PASSWD" ;;
  esac
}}
# A stand-in for the real useradd: allocates from the system range the same
# way, and records exactly how it was called.
useradd() {{
  record "useradd $*"
  local name="${{!#}}"
  echo "${{name}}:x:986:986::/opt/nodegarden:/usr/sbin/nologin" >> "$NG_PASSWD"
  grep -q "^${{name}}:" "$NG_GROUP" || echo "${{name}}:x:986:" >> "$NG_GROUP"
  return 0
}}
"""


def _identity_calls(tmp_path: Path) -> str:
    path = tmp_path / "calls"
    return path.read_text() if path.exists() else ""


def test_appliance_runtime_identity_is_not_root(tmp_path):
    """The D3.0 blocker: with no SUDO_USER the appliance silently ran every
    container as PUID=0/PGID=0."""
    body = _identity_env(tmp_path) + f"""
unset SUDO_USER
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
apply_runtime_identity >/dev/null
echo "RUN_USER=$RUN_USER PUID=$PUID PGID=$PGID"
"""
    result = _bash(body)
    assert "RUN_USER=nodegarden" in result.stdout
    assert "PUID=986 PGID=986" in result.stdout
    assert "PUID=0" not in result.stdout
    assert "PGID=0" not in result.stdout


def test_the_appliance_account_is_a_system_account_with_no_login(tmp_path):
    body = _identity_env(tmp_path) + f"""
unset SUDO_USER
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
apply_runtime_identity >/dev/null
"""
    _bash(body)
    calls = _identity_calls(tmp_path)
    assert "--system" in calls
    assert "--no-create-home" in calls
    assert "nologin" in calls or "/bin/false" in calls
    # No password is ever set, and no shell is ever handed out.
    assert "passwd" not in calls
    assert "chpasswd" not in calls


def test_the_appliance_account_is_never_added_to_the_docker_group(tmp_path):
    """Containers need the identity; the identity does not need to administer
    Docker. Root/systemd drives Docker during the install."""
    body = _identity_env(tmp_path) + f"""
unset SUDO_USER
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
usermod() {{ record "usermod $*"; return 0; }}
apply_runtime_identity >/dev/null
"""
    _bash(body)
    assert "usermod" not in _identity_calls(tmp_path)
    # And the opt-in flag keeps meaning "the invoking user", not the service
    # account, in both modes.
    assert 'apply_docker_group "${INVOKING_USER:-$RUN_USER}"' in INSTALLER.read_text()


def test_runtime_identity_is_stable_across_a_rerun(tmp_path):
    """Ownership of everything under $BASE/data depends on PUID/PGID not
    moving between installs."""
    first = _bash(_identity_env(tmp_path) + f"""
unset SUDO_USER
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
apply_runtime_identity >/dev/null
echo "$PUID:$PGID"
""")
    # Same fake passwd DB: the account created by the first run is still there.
    second = _bash(f"""
NG_PASSWD={shlex.quote(str(tmp_path / 'passwd'))}
NG_GROUP={shlex.quote(str(tmp_path / 'group'))}
NG_CALLS={shlex.quote(str(tmp_path / 'calls2'))}
record() {{ printf '%s\\n' "$*" >> "$NG_CALLS"; }}
getent() {{
  case "$1" in
    passwd) grep -q "^$2:" "$NG_PASSWD" ;;
    group)  grep -q "^$2:" "$NG_GROUP" ;;
    *) return 1 ;;
  esac
}}
id() {{
  case "$1" in
    -u) awk -F: -v n="$2" '$1 == n {{print $3}}' "$NG_PASSWD" ;;
    -g) awk -F: -v n="$2" '$1 == n {{print $4}}' "$NG_PASSWD" ;;
  esac
}}
useradd() {{ record "useradd $*"; return 0; }}
unset SUDO_USER
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
apply_runtime_identity >/dev/null
echo "$PUID:$PGID"
""")
    assert first.stdout.strip() == "986:986"
    assert second.stdout.strip() == first.stdout.strip()
    # The second run created nothing.
    calls2 = tmp_path / "calls2"
    assert not calls2.exists() or "useradd" not in calls2.read_text()


def test_an_existing_nodegarden_group_does_not_break_account_creation(tmp_path):
    """Idempotency against a partially-created identity: --user-group would
    fail if the group is already there."""
    body = _identity_env(tmp_path, group="nodegarden:x:986:\n") + f"""
unset SUDO_USER
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
apply_runtime_identity >/dev/null
echo "$PUID:$PGID"
"""
    result = _bash(body)
    assert result.stdout.strip() == "986:986"
    assert "--gid nodegarden" in _identity_calls(tmp_path)
    assert "--user-group" not in _identity_calls(tmp_path)


def test_a_root_appliance_account_is_rejected_rather_than_used(tmp_path):
    """If the name somehow resolves to uid 0, that is the defect this
    replaces — it is not silently accepted."""
    body = _identity_env(tmp_path, passwd="nodegarden:x:0:0::/root:/bin/bash\n") + f"""
unset SUDO_USER
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
apply_runtime_identity
"""
    result = _bash(body, check=False)
    assert result.returncode != 0
    assert "resolved to root" in result.stderr


def test_host_mode_runtime_identity_is_unchanged(tmp_path):
    """Host mode still runs as whoever invoked it. NodeGarden does not create
    accounts on somebody else's machine."""
    body = _identity_env(tmp_path) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=host
SUDO_USER=alice
echo "alice:x:1000:1000::/home/alice:/bin/bash" >> "$NG_PASSWD"
resolve_runtime_identity
apply_runtime_identity >/dev/null
echo "RUN_USER=$RUN_USER PUID=$PUID PGID=$PGID"
"""
    result = _bash(body)
    assert "RUN_USER=alice PUID=1000 PGID=1000" in result.stdout
    assert "useradd" not in _identity_calls(tmp_path)


def test_host_mode_without_sudo_user_keeps_its_existing_behaviour(tmp_path):
    body = _identity_env(tmp_path) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=host
unset SUDO_USER
resolve_runtime_identity
echo "RUN_USER=$RUN_USER PUID=$PUID PGID=$PGID"
"""
    result = _bash(body)
    assert "RUN_USER=root PUID=0 PGID=0" in result.stdout
    assert "useradd" not in _identity_calls(tmp_path)


def test_preflight_resolves_the_identity_without_creating_it(tmp_path):
    """Preflight runs before the plan is shown and consented to, so it must
    not create a system account."""
    body = _identity_env(tmp_path) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
unset SUDO_USER
resolve_runtime_identity
echo "PENDING=$RUNTIME_IDENTITY_PENDING RUN_USER=$RUN_USER PUID=[$PUID]"
"""
    result = _bash(body)
    assert "PENDING=1" in result.stdout
    assert "PUID=[]" in result.stdout
    assert "useradd" not in _identity_calls(tmp_path)


# ── H. mDNS verification cannot pass by being absent ───────────
# The false green: the appliance installed avahi-daemon, but
# avahi-resolve-host-name ships in avahi-utils. Every mDNS check was guarded
# by `command -v` on a tool that was never installed, so a required success
# gate silently skipped itself on every appliance install ever made.

def _avahi_env(tmp_path: Path, *, verifier: str | None = None,
               own_ips: str = "192.168.4.31") -> str:
    """`timeout` execs a real program, so the fake resolver has to be one.
    It goes on the front of PATH; whether the *appliance* has avahi-utils is
    answered by the `command -v` stub rather than by whatever happens to be
    installed on the developer's machine."""
    calls = tmp_path / "calls"
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    if verifier is not None:
        resolver = bindir / "avahi-resolve-host-name"
        resolver.write_text("#!/bin/sh\n" + verifier + "\n")
        resolver.chmod(0o755)
    return f"""
PATH={shlex.quote(str(bindir))}:$PATH
NG_CALLS={shlex.quote(str(calls))}
record() {{ printf '%s\\n' "$*" >> "$NG_CALLS"; }}
apt-get()     {{ record "apt-get $*"; return 0; }}
hostnamectl() {{ record "hostnamectl $*"; return 0; }}
systemctl()   {{ record "systemctl $*"; return 0; }}
hostname()    {{ case "$*" in -I) printf '{own_ips}\\n' ;; *) printf 'raspberrypi\\n' ;; esac; }}
avahi-daemon() {{ return 0; }}
command() {{
  if [ "$1" = -v ] && [ "$2" = avahi-resolve-host-name ]; then
    return {"0" if verifier is not None else "1"}
  fi
  builtin command "$@"
}}
"""


def _avahi_calls(tmp_path: Path) -> str:
    path = tmp_path / "calls"
    return path.read_text() if path.exists() else ""


def test_the_appliance_installs_the_package_that_provides_the_verifier(tmp_path):
    body = _avahi_env(tmp_path) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
apply_hostname_identity
"""
    _bash(body, check=False)
    calls = _avahi_calls(tmp_path)
    assert "avahi-utils" in calls, (
        "avahi-resolve-host-name comes from avahi-utils; installing only "
        f"avahi-daemon is what made the check silently skip.\n{calls}"
    )


def test_a_missing_verifier_fails_the_appliance_install(tmp_path):
    """`command -v` must never be a silent skip for a required gate."""
    body = _avahi_env(tmp_path) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
apply_hostname_identity
"""
    result = _bash(body, check=False)
    assert result.returncode != 0
    assert "cannot verify its own mDNS identity" in result.stderr
    assert "avahi-utils" in result.stderr


def test_the_verifier_being_present_lets_the_rename_proceed(tmp_path):
    body = _avahi_env(tmp_path, verifier="exit 1") + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
apply_hostname_identity
"""
    result = _bash(body)
    assert result.returncode == 0
    assert "hostnamectl set-hostname nodegarden" in _avahi_calls(tmp_path)


def test_self_resolution_is_a_real_gate(tmp_path):
    """Publishing the name is proved, not assumed."""
    body = _avahi_env(
        tmp_path,
        verifier="printf 'nodegarden.local\\t192.168.4.31\\n'",
    ) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
verify_appliance_mdns
"""
    result = _bash(body)
    assert "resolves to this appliance (192.168.4.31)" in result.stdout


def test_a_name_owned_by_another_machine_is_a_failed_install(tmp_path):
    """Avahi renames the loser to nodegarden-2.local. The appliance is then
    not reachable under the name the product promises."""
    body = _avahi_env(
        tmp_path,
        verifier="printf 'nodegarden.local\\t192.168.4.99\\n'",
        own_ips="192.168.4.31",
    ) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
verify_appliance_mdns
"""
    result = _bash(body, check=False)
    assert result.returncode != 0
    assert "already belongs to another machine (192.168.4.99)" in result.stderr


def test_a_name_that_never_resolves_is_a_failed_install(tmp_path):
    body = _avahi_env(tmp_path, verifier="exit 1") + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
export NODEGARDEN_MDNS_VERIFY_ATTEMPTS=2
export NODEGARDEN_MDNS_RETRY_INTERVAL=0
verify_appliance_mdns
"""
    result = _bash(body, check=False)
    assert result.returncode != 0
    assert "could not resolve its own nodegarden.local name" in result.stderr


def test_a_missing_verifier_fails_the_self_resolution_gate_too(tmp_path):
    body = _avahi_env(tmp_path) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
verify_appliance_mdns
"""
    result = _bash(body, check=False)
    assert result.returncode != 0
    assert "cannot verify its own mDNS identity" in result.stderr


def test_the_mdns_gate_replaced_the_warning_in_the_appliance_gates():
    """It can only be a real check once there is a network to resolve on, so
    it lives with the other appliance success gates — where a `command -v`
    guard used to downgrade it to a warning on every install."""
    text = INSTALLER.read_text()
    address_index = text.index('HUB_ADDRESS_VALUE="$(resolve_hub_address')
    gates_index = text.index("# ── Appliance-only gates")
    gate_index = text.index("  verify_appliance_mdns\n")
    assert address_index < gates_index < gate_index
    assert "nodegarden.local did not resolve yet" not in text, \
        "the mDNS success gate must not be a warning"


def test_the_mdns_lookup_cannot_hang(tmp_path):
    """avahi-resolve-host-name never returns for a name that does not exist,
    and on a first install nodegarden.local does not exist yet — which is
    exactly when the collision check asks for it."""
    text = INSTALLER.read_text()
    for line in text.splitlines():
        if "avahi-resolve-host-name -4" in line:
            assert "timeout" in line, f"unbounded mDNS lookup: {line}"
    assert text.count("avahi-resolve-host-name -4") == 1, \
        "every mDNS lookup must go through the one bounded resolver"

    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    resolver = bindir / "avahi-resolve-host-name"
    resolver.write_text("#!/bin/sh\nsleep 30\n")
    resolver.chmod(0o755)
    body = f"""
set -euo pipefail
PATH={shlex.quote(str(bindir))}:$PATH
export NODEGARDEN_MDNS_QUERY_TIMEOUT=1
resolved="$(resolve_mdns_ipv4 nodegarden.local)"
echo "returned=[$resolved]"
"""
    result = _bash(body, timeout=15)
    assert "returned=[]" in result.stdout, (
        "a lookup that never answers must return empty, not hang and not "
        "abort the install under set -e"
    )


# ── Phase 4. The hostname ownership boundary ───────────────────

def test_host_mode_never_touches_avahi_or_the_hostname(tmp_path):
    body = _avahi_env(tmp_path) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=host
apply_hostname_identity
"""
    result = _bash(body)
    calls = _avahi_calls(tmp_path)
    assert "apt-get" not in calls
    assert "hostnamectl" not in calls
    assert "avahi" not in calls
    assert "Hostname left unchanged" in result.stdout


def test_host_mode_never_runs_the_mdns_gate(tmp_path):
    """nodegarden.local is not host mode's name to claim or to verify."""
    body = _avahi_env(tmp_path) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=host
verify_appliance_mdns
echo "returned=$?"
"""
    result = _bash(body)
    assert "returned=0" in result.stdout
    assert "avahi-resolve-host-name" not in _avahi_calls(tmp_path)


def test_no_code_path_asks_the_user_for_a_hostname():
    """Appliance identity is automatic. There is no 'what should this server
    be called?' anywhere in the installer, in either mode."""
    text = INSTALLER.read_text().lower()
    for phrase in ("hostname for", "what hostname", "choose a hostname",
                   "enter a hostname", "hostname? "):
        assert phrase not in text
    # And the only name the appliance ever sets is the product's own.
    assert text.count("set-hostname") == 1
    assert "set-hostname nodegarden" in text


# ── I / J / K. The offline runtime payload ─────────────────────
# The appliance ships its images. "All of them are already here" is the
# normal path, and it must be calm. The old check looked at Hub and Frontend
# only, so an appliance payload missing InfluxDB or Mosquitto reported
# success and then failed later as a mysteriously broken stack.

STACK = [
    "ghcr.io/nodegarden-org/hub:0.1.0-alpha.2",
    "ghcr.io/nodegarden-org/frontend:0.1.0-alpha.2",
    "influxdb:1.8.10",
    "eclipse-mosquitto:2.0.20",
]


def _docker_env(tmp_path: Path, *, compose_images: list[str],
                local_images: list[str], pull_ok: bool,
                supports_images_flag: bool = True) -> str:
    (tmp_path / "compose-images").write_text("\n".join(compose_images) + "\n")
    (tmp_path / "local-images").write_text("\n".join(local_images) + "\n")
    calls = tmp_path / "calls"
    return f"""
NG_CALLS={shlex.quote(str(calls))}
record() {{ printf '%s\\n' "$*" >> "$NG_CALLS"; }}
docker() {{
  record "docker $*"
  case "$*" in
    "compose config --images")
      [ "{int(supports_images_flag)}" = 1 ] || return 1
      cat {shlex.quote(str(tmp_path / 'compose-images'))} ;;
    "compose config")
      sed 's/^/    image: /' {shlex.quote(str(tmp_path / 'compose-images'))} ;;
    "compose pull")
      return {0 if pull_ok else 1} ;;
    "image inspect "*)
      grep -qxF "$3" {shlex.quote(str(tmp_path / 'local-images'))} ;;
    *) return 0 ;;
  esac
}}
BASE={shlex.quote(str(tmp_path))}
VERSION=0.1.0-alpha.2
"""


def test_the_required_image_set_is_the_whole_compose_stack(tmp_path):
    """Derived from the Compose file, never a hand-kept list that can drift."""
    body = _docker_env(tmp_path, compose_images=STACK, local_images=[],
                       pull_ok=True) + """
compose_required_images "$BASE"
"""
    result = _bash(body)
    assert result.stdout.split() == STACK
    # InfluxDB and Mosquitto are required images, not incidental ones.
    assert "influxdb:1.8.10" in result.stdout
    assert "eclipse-mosquitto:2.0.20" in result.stdout


def test_the_image_set_survives_a_compose_without_the_images_flag(tmp_path):
    body = _docker_env(tmp_path, compose_images=STACK, local_images=[],
                       pull_ok=True, supports_images_flag=False) + """
compose_required_images "$BASE"
"""
    assert _bash(body).stdout.split() == STACK


def test_an_appliance_with_every_image_local_does_not_download_anything(tmp_path):
    """CASE A. No Internet, no warning, no alarm."""
    body = _docker_env(tmp_path, compose_images=STACK, local_images=STACK,
                       pull_ok=False) + """
INSTALL_MODE=appliance
acquire_release_images
"""
    result = _bash(body)
    assert result.returncode == 0
    assert "All 4 required images are already present" in result.stdout
    assert "could not be downloaded" not in result.stdout + result.stderr
    assert "Could not download" not in result.stdout + result.stderr
    assert "compose pull" not in _identity_calls(tmp_path), \
        "the appliance reached for the registry with nothing to fetch"


def test_an_appliance_missing_one_image_still_tries_to_fetch_it(tmp_path):
    """CASE B. A partial payload with a reachable registry is recoverable."""
    body = _docker_env(tmp_path, compose_images=STACK, local_images=STACK[:3],
                       pull_ok=True) + """
INSTALL_MODE=appliance
acquire_release_images
"""
    result = _bash(body)
    assert result.returncode == 0
    assert "Images downloaded" in result.stdout
    assert "compose pull" in _identity_calls(tmp_path)


def test_an_incomplete_appliance_payload_is_not_a_success(tmp_path):
    """CASE C. The exact false green: Hub and Frontend are present, so the
    old check said yes — with no broker and no database."""
    body = _docker_env(
        tmp_path,
        compose_images=STACK,
        local_images=[STACK[0], STACK[1]],
        pull_ok=False,
    ) + """
INSTALL_MODE=appliance
acquire_release_images
"""
    result = _bash(body, check=False)
    assert result.returncode != 0
    assert "influxdb:1.8.10" in result.stderr
    assert "eclipse-mosquitto:2.0.20" in result.stderr


def test_a_pull_that_completes_the_payload_late_still_succeeds(tmp_path):
    """A pull can fail overall having already fetched what was missing. The
    answer is re-derived from what is actually on disk."""
    (tmp_path / "compose-images").write_text("\n".join(STACK) + "\n")
    calls = tmp_path / "calls"
    body = f"""
NG_CALLS={shlex.quote(str(calls))}
record() {{ printf '%s\\n' "$*" >> "$NG_CALLS"; }}
NG_LOCAL={shlex.quote(str(tmp_path / 'local-images'))}
printf '%s\\n' {shlex.quote(STACK[0])} {shlex.quote(STACK[1])} {shlex.quote(STACK[2])} > "$NG_LOCAL"
docker() {{
  record "docker $*"
  case "$*" in
    "compose config --images") cat {shlex.quote(str(tmp_path / 'compose-images'))} ;;
    "compose pull") printf '%s\\n' {shlex.quote(STACK[3])} >> "$NG_LOCAL"; return 1 ;;
    "image inspect "*) grep -qxF "$3" "$NG_LOCAL" ;;
    *) return 0 ;;
  esac
}}
BASE={shlex.quote(str(tmp_path))}
VERSION=0.1.0-alpha.2
INSTALL_MODE=appliance
acquire_release_images
"""
    result = _bash(body)
    assert result.returncode == 0
    assert "already present" in result.stdout


def test_host_mode_pull_semantics_are_unchanged(tmp_path):
    """A guest install still pulls, and still says so in the words it always
    used when it had to fall back to local images."""
    body = _docker_env(tmp_path, compose_images=STACK, local_images=STACK,
                       pull_ok=True) + """
INSTALL_MODE=host
acquire_release_images
"""
    result = _bash(body)
    assert "Images downloaded" in result.stdout
    assert "compose pull" in _identity_calls(tmp_path)

    calls2 = tmp_path / "calls"
    calls2.unlink()
    body_offline = _docker_env(tmp_path, compose_images=STACK,
                               local_images=STACK, pull_ok=False) + """
INSTALL_MODE=host
acquire_release_images
"""
    offline = _bash(body_offline)
    assert "Could not download 0.1.0-alpha.2" in offline.stdout + offline.stderr
    assert "compose pull" in _identity_calls(tmp_path), \
        "host mode must still attempt the registry"


def test_host_mode_also_refuses_an_incomplete_local_stack(tmp_path):
    """Not a behaviour change so much as the same rule finally applied to the
    whole stack: two of four images is not an installation."""
    body = _docker_env(tmp_path, compose_images=STACK,
                       local_images=[STACK[0], STACK[1]], pull_ok=False) + """
INSTALL_MODE=host
acquire_release_images
"""
    result = _bash(body, check=False)
    assert result.returncode != 0
    assert "could not be downloaded" in result.stderr


def test_an_undeterminable_image_set_is_a_failure_not_an_empty_success(tmp_path):
    body = _docker_env(tmp_path, compose_images=[], local_images=[],
                       pull_ok=True, supports_images_flag=False) + """
INSTALL_MODE=appliance
acquire_release_images
"""
    result = _bash(body, check=False)
    assert result.returncode != 0
    assert "Could not determine which images" in result.stderr


def test_a_bridge_address_answer_is_reported_not_silently_accepted(tmp_path):
    """Avahi publishes on every interface it can see, Docker's bridges
    included, and a lookup returns whichever record answers first. Owning the
    name is what the gate decides — but an answer that is not the LAN address
    is useless to a phone on the LAN and must not pass in silence."""
    body = _avahi_env(
        tmp_path,
        verifier="printf 'nodegarden.local\\t172.18.0.1\\n'",
        own_ips="10.0.2.15 172.18.0.1",
    ) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
HUB_ADDRESS_VALUE=10.0.2.15
verify_appliance_mdns
"""
    result = _bash(body)
    assert result.returncode == 0, "owning the name is still a pass"
    assert "resolves to this appliance (172.18.0.1)" in result.stdout
    assert "not this appliance's LAN address (10.0.2.15)" in result.stdout


def test_the_lan_address_answering_is_reported_without_a_caveat(tmp_path):
    body = _avahi_env(
        tmp_path,
        verifier="printf 'nodegarden.local\\t10.0.2.15\\n'",
        own_ips="10.0.2.15 172.18.0.1",
    ) + f"""
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
HUB_ADDRESS_VALUE=10.0.2.15
verify_appliance_mdns
"""
    result = _bash(body)
    assert "resolves to this appliance (10.0.2.15)" in result.stdout
    assert "LAN address" not in result.stdout


def test_a_rerun_does_not_erase_the_account_creation_record(tmp_path):
    """The change record exists so an uninstall can reverse what NodeGarden
    actually did. A rerun writing "no" over the first run's "yes" would leave
    the account behind forever."""
    state = tmp_path / ".uninstall-state"
    first = _identity_env(tmp_path) + f"""
unset SUDO_USER
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
load_state {shlex.quote(str(state))}
apply_runtime_identity >/dev/null
save_state
"""
    _bash(first)
    assert "service_user_created_by_nodegarden=yes:nodegarden" in state.read_text()

    # Second run against the SAME account database: the account is already
    # there, so nothing is created.
    assert "nodegarden:" in (tmp_path / "passwd").read_text()
    second = _identity_env(tmp_path, reset=False) + f"""
unset SUDO_USER
BASE={shlex.quote(str(tmp_path))}
INSTALL_MODE=appliance
load_state {shlex.quote(str(state))}
apply_runtime_identity >/dev/null
save_state
"""
    _bash(second)
    assert "service_user_created_by_nodegarden=yes:nodegarden" in state.read_text(), (
        "the rerun erased the first run's record; uninstall would now leave "
        "the account behind\n" + state.read_text()
    )


def test_every_prompt_in_the_installer_is_unreachable_on_an_appliance():
    """An inventory, not a spot check. The frozen product contract says a
    normal appliance install asks nothing; a prompt added later without a
    guard should fail here rather than on somebody's Raspberry Pi.

    Each known prompt is listed with the guard that keeps it away from
    appliance mode. A new one shows up as an unknown line."""
    text = INSTALLER.read_text()
    lines = text.splitlines()
    prompts = [(i + 1, l.strip()) for i, l in enumerate(lines) if "read -r -p" in l]

    # prompt fragment -> what makes it unreachable in appliance mode
    guarded = {
        "Which address should ESP32 nodes use?":
            "resolve_hub_address: appliance passes wait_for_network=1 and "
            "non_interactive=1, both of which return before this loop",
        "Hub address reachable by ESP32 nodes":
            "same loop as above",
        "WiFi SSID for ESP32 nodes":
            'resolve_wifi_ssid: guarded by [ "$non_interactive" -eq 1 ]',
        "Proceed with this plan?":
            "confirm_plan: host_owns_machine returns 0 before reaching it",
        "Install Docker via get.docker.com?":
            'guarded by ! host_owns_machine',
    }

    unknown = [p for p in prompts if not any(k in p[1] for k in guarded)]
    assert not unknown, (
        "a prompt with no recorded appliance guard was added:\n"
        + "\n".join(f"  install.sh:{n}  {l}" for n, l in unknown)
        + "\n\nAppliance mode must ask nothing. Guard it, then list it here."
    )
    assert len(prompts) == len(guarded), (
        f"expected {len(guarded)} prompt sites, found {len(prompts)}"
    )

    # The two guards the whole contract rests on must still be there.
    assert 'noninteractive_install() {' in text
    assert '[ "${ASSUME_YES:-0}" -eq 1 ] && return 0\n  host_owns_machine' in text
