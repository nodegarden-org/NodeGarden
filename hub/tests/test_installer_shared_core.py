"""The shared installation core: one installer, two ownership postures.

D1 split *application installation* from *host ownership*. The contract these
tests hold is that ``--mode=host`` is a guest on someone else's machine: it
may create things under NODEGARDEN_BASE and it may run containers, but it
must not rename the machine, replace its time stack, touch its firewall, or
quietly hand out root-equivalent Docker access.

Host safety is proved, never inspected by eye. Every dangerous command is
replaced with a recorder, and the file paths the installer would write under
/etc are redirected into tmp_path, so a test fails if a command is invoked or
a file appears — rather than if a human forgets to read the output.
"""

from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALLER = REPO_ROOT / "install.sh"
COMPOSE = REPO_ROOT / "docker-compose.yml"
REPORT = REPO_ROOT / "scripts" / "nodegarden-report"


def _bash(body: str, *, stdin: str | None = None, check: bool = True):
    script = f"source {shlex.quote(str(INSTALLER))}\n{body}"
    return subprocess.run(
        ["bash", "-c", script],
        input=stdin,
        text=True,
        capture_output=True,
        check=check,
    )


# Every command that can take ownership of the machine. Each one records the
# call instead of performing it, so a host-mode run can be asserted silent.
def _stubs(calls: Path) -> str:
    return f"""
NG_CALLS={shlex.quote(str(calls))}
record() {{ printf '%s\\n' "$*" >> "$NG_CALLS"; }}
hostnamectl() {{ record "hostnamectl $*"; return 0; }}
systemctl()   {{ record "systemctl $*"
                case "$*" in "is-enabled systemd-timesyncd") return 0 ;; esac
                return 1; }}
ufw()         {{ record "ufw $*"; return 0; }}
iptables()    {{ record "iptables $*"; return 0; }}
nft()         {{ record "nft $*"; return 0; }}
usermod()     {{ record "usermod $*"; return 0; }}
apt-get()     {{ record "apt-get $*"; return 0; }}
udevadm()     {{ record "udevadm $*"; return 0; }}
curl()        {{ record "curl $*"; return 0; }}
hostname()    {{ record "hostname $*"; printf 'myserver\\n'; }}
avahi-resolve-host-name() {{ record "avahi-resolve-host-name $*"; return 1; }}
ss()          {{ return 1; }}
"""


def _calls(path: Path) -> str:
    return path.read_text() if path.exists() else ""


DANGEROUS = [
    "hostnamectl set-hostname",
    "systemctl disable",
    "systemctl mask",
    "ufw ",
    "iptables ",
    "nft ",
    "usermod ",
    "apt-get install",
    "curl ",
]


def _assert_no_host_takeover(calls_text: str) -> None:
    for pattern in DANGEROUS:
        assert pattern not in calls_text, (
            f"host mode invoked a host-ownership command: {pattern!r}\n"
            f"recorded calls:\n{calls_text}"
        )


# ── Mode parsing ───────────────────────────────────────────────

def test_default_mode_is_host():
    """The safer posture is what you get when you do not choose."""
    result = _bash('parse_args; printf "%s\\n" "$INSTALL_MODE"')
    assert result.stdout.strip() == "host"


@pytest.mark.parametrize("mode", ["host", "appliance"])
def test_both_modes_are_accepted(mode):
    result = _bash(f'parse_args --mode={mode}; printf "%s\\n" "$INSTALL_MODE"')
    assert result.stdout.strip() == mode


@pytest.mark.parametrize("bad", ["--mode=", "--mode=server", "--mode=HOST", "--mode"])
def test_invalid_mode_is_rejected_with_a_usage_error(bad):
    result = _bash(f'parse_args {shlex.quote(bad)}', check=False)
    assert result.returncode == 2
    assert "mode" in result.stderr.lower()


def test_unknown_option_is_rejected():
    result = _bash("parse_args --take-over-my-machine", check=False)
    assert result.returncode == 2
    assert "Unknown option" in result.stderr


def test_dev_is_orthogonal_to_mode():
    """--dev must no longer mean 'mostly appliance except the hostname'."""
    result = _bash(
        'parse_args --dev; printf "%s %s\\n" "$INSTALL_MODE" "$DEV_MODE"'
    )
    assert result.stdout.strip() == "host 1"
    appliance = _bash(
        'parse_args --dev --mode=appliance; printf "%s %s\\n" "$INSTALL_MODE" "$DEV_MODE"'
    )
    assert appliance.stdout.strip() == "appliance 1"


def test_dev_alone_does_not_grant_any_host_integration():
    result = _bash(
        'parse_args --dev\n'
        'integration_enabled "$WITH_USB_FLASHING" && echo usb\n'
        'integration_enabled "$WITH_NTP_SERVER" && echo ntp\n'
        'host_owns_machine && echo owns\n'
        'echo done'
    )
    assert result.stdout.strip() == "done"


# ── Host safety ────────────────────────────────────────────────

def test_host_mode_never_renames_the_machine(tmp_path):
    calls = tmp_path / "calls"
    result = _bash(_stubs(calls) + '\nINSTALL_MODE=host\napply_hostname_identity')
    _assert_no_host_takeover(_calls(calls))
    assert "hostnamectl" not in _calls(calls)
    assert "left unchanged" in result.stdout


def test_host_mode_never_disables_systemd_timesyncd(tmp_path):
    calls = tmp_path / "calls"
    _bash(
        _stubs(calls)
        + "\nINSTALL_MODE=host\nWITH_NTP_SERVER=\napply_time_sync"
    )
    text = _calls(calls)
    _assert_no_host_takeover(text)
    assert "systemd-timesyncd" not in text.replace("systemctl is-active systemd-timesyncd", "")


def test_host_mode_never_modifies_the_firewall(tmp_path):
    calls = tmp_path / "calls"
    _bash(_stubs(calls) + "\nINSTALL_MODE=host\nWITH_NTP_SERVER=\napply_time_sync")
    text = _calls(calls)
    assert "ufw" not in text
    assert "iptables" not in text
    assert "nft " not in text


def test_host_mode_writes_nothing_under_etc(tmp_path):
    """The strongest form of the guarantee: no file appears where NodeGarden
    would have written one on an appliance."""
    calls = tmp_path / "calls"
    confd = tmp_path / "chrony-conf.d"
    conf = tmp_path / "chrony.conf"
    rule = tmp_path / "99-nodegarden-esp32.rules"
    conf.write_text("# pretend host chrony.conf\n")
    original = conf.read_text()

    _bash(
        _stubs(calls)
        + f"""
export NODEGARDEN_CHRONY_CONFD={shlex.quote(str(confd))}
export NODEGARDEN_CHRONY_CONF={shlex.quote(str(conf))}
export NODEGARDEN_UDEV_RULE_PATH={shlex.quote(str(rule))}
INSTALL_MODE=host
WITH_NTP_SERVER=
WITH_USB_FLASHING=
apply_time_sync
apply_usb_flashing
"""
    )
    assert not confd.exists(), "host mode created a chrony drop-in directory"
    assert not rule.exists(), "host mode installed a udev rule"
    assert conf.read_text() == original, "host mode edited chrony.conf"


def test_host_mode_does_not_silently_add_the_docker_group(tmp_path):
    calls = tmp_path / "calls"
    _bash(_stubs(calls) + '\nINSTALL_MODE=host\nWITH_DOCKER_GROUP=\napply_docker_group gardener')
    assert "usermod" not in _calls(calls)


def test_docker_group_requires_an_explicit_opt_in_even_in_appliance_mode(tmp_path):
    """Root-equivalent access is never a side effect of the mode."""
    calls = tmp_path / "calls"
    _bash(_stubs(calls) + '\nINSTALL_MODE=appliance\nWITH_DOCKER_GROUP=\napply_docker_group gardener')
    assert "usermod" not in _calls(calls)

    opted_in = tmp_path / "calls-optin"
    _bash(
        _stubs(opted_in)
        + '\nid() { printf "other\\n"; }\n'
        + 'getent() { [ "$1 $2" = "group docker" ] && return 0; return 1; }\n'
        + 'INSTALL_MODE=host\nWITH_DOCKER_GROUP=1\napply_docker_group gardener'
    )
    assert "usermod -aG docker gardener" in _calls(opted_in)


def test_docker_group_is_skipped_when_the_group_does_not_exist(tmp_path):
    """Missing group must not abort an otherwise fine install."""
    calls = tmp_path / "calls"
    result = _bash(
        _stubs(calls)
        + '\ngetent() { return 1; }\n'
        + 'INSTALL_MODE=host\nWITH_DOCKER_GROUP=1\napply_docker_group gardener\necho SURVIVED'
    )
    assert "SURVIVED" in result.stdout
    assert "usermod" not in _calls(calls)


def test_host_mode_records_that_it_took_no_ownership(tmp_path):
    calls = tmp_path / "calls"
    state = tmp_path / ".uninstall-state"
    _bash(
        _stubs(calls)
        + f"""
INSTALL_MODE=host
WITH_NTP_SERVER=
WITH_USB_FLASHING=
WITH_DOCKER_GROUP=
load_state {shlex.quote(str(state))}
apply_hostname_identity
apply_time_sync
apply_usb_flashing
apply_docker_group gardener
save_state
"""
    )
    recorded = state.read_text()
    assert "hostname_changed_by_nodegarden=no" in recorded
    assert "nodegarden_ntp_integration=not-installed" in recorded
    assert "udev_rule_installed=no" in recorded
    assert "docker_group_changed=no" in recorded


# ── Appliance parity ───────────────────────────────────────────

def test_appliance_mode_retains_the_hostname_path(tmp_path):
    calls = tmp_path / "calls"
    _bash(
        _stubs(calls)
        + "\ncommand() { if [ \"$2\" = avahi-daemon ]; then return 0; fi; builtin command \"$@\"; }\n"
        + "INSTALL_MODE=appliance\napply_hostname_identity"
    )
    assert "hostnamectl set-hostname nodegarden" in _calls(calls)


def test_appliance_mode_retains_the_ntp_integration_path(tmp_path):
    calls = tmp_path / "calls"
    confd = tmp_path / "chrony-conf.d"
    conf = tmp_path / "chrony.conf"
    conf.write_text("# host chrony.conf\n")
    _bash(
        _stubs(calls)
        + f"""
export NODEGARDEN_CHRONY_CONFD={shlex.quote(str(confd))}
export NODEGARDEN_CHRONY_CONF={shlex.quote(str(conf))}
chronyd() {{ return 0; }}
INSTALL_MODE=appliance
apply_time_sync
"""
    )
    text = _calls(calls)
    assert "systemctl disable --now systemd-timesyncd" in text
    assert (confd / "nodegarden.conf").exists()
    assert "allow 192.168.0.0/16" in (confd / "nodegarden.conf").read_text()
    assert "local stratum 10" in (confd / "nodegarden.conf").read_text()


def test_appliance_mode_installs_the_scoped_udev_rule(tmp_path):
    calls = tmp_path / "calls"
    rule = tmp_path / "99-nodegarden-esp32.rules"
    _bash(
        _stubs(calls)
        + f'\nexport NODEGARDEN_UDEV_RULE_PATH={shlex.quote(str(rule))}\n'
        + "INSTALL_MODE=appliance\napply_usb_flashing"
    )
    text = rule.read_text()
    # Scoped to known ESP32 USB-Serial chips, never a blanket tty rule.
    assert 'ATTRS{idVendor}=="10c4"' in text
    assert 'MODE="0660"' in text
    assert 'SUBSYSTEM=="tty", GROUP="dialout"' not in text


def test_host_mode_installs_udev_only_on_explicit_opt_in(tmp_path):
    calls = tmp_path / "calls"
    rule = tmp_path / "99-nodegarden-esp32.rules"
    _bash(
        _stubs(calls)
        + f'\nexport NODEGARDEN_UDEV_RULE_PATH={shlex.quote(str(rule))}\n'
        + "INSTALL_MODE=host\nWITH_USB_FLASHING=1\napply_usb_flashing"
    )
    assert rule.exists()


# ── Preflight ──────────────────────────────────────────────────

def _preflight(
    tmp_path: Path,
    *,
    mode: str = "host",
    http_port: str = "80",
    mqtt_port: str = "1883",
    http_busy: bool = False,
    mqtt_busy: bool = False,
    docker_state: str = "ready",
    os_family: str = "debian",
    assume_yes: str = "1",
    with_ntp: str = "",
    check: bool = False,
):
    base = tmp_path / "opt" / "nodegarden"
    calls = tmp_path / "calls"
    busy_http = "1" if http_busy else "0"
    busy_mqtt = "1" if mqtt_busy else "0"
    body = _stubs(calls) + f"""
ss() {{
  case "$*" in
    *"sport = :{http_port}"*)
      [ "{busy_http}" = 1 ] && echo 'LISTEN 0 511 0.0.0.0:{http_port} users:(("nginx",pid=1,fd=6))' ;;
    *"sport = :{mqtt_port}"*)
      [ "{busy_mqtt}" = 1 ] && echo 'LISTEN 0 100 0.0.0.0:{mqtt_port} users:(("mosquitto",pid=2,fd=4))' ;;
  esac
  return 0
}}
docker() {{ record "docker $*"; return 0; }}
detect_docker_state() {{ printf '{docker_state}\\n'; }}
detect_os_family() {{ printf '{os_family}\\n'; }}
id() {{ printf '0\\n'; }}
unset SUDO_USER
INSTALL_MODE={mode}
DEV_MODE=0
ASSUME_YES={assume_yes}
INSTALL_DOCKER_OK=0
WITH_NTP_SERVER={with_ntp}
BASE={shlex.quote(str(base))}
SCRIPT_DIR={shlex.quote(str(REPO_ROOT))}
HTTP_BIND_ADDR_VALUE=0.0.0.0
HTTP_PORT_VALUE={http_port}
MQTT_BIND_ADDR_VALUE=0.0.0.0
MQTT_PORT_VALUE={mqtt_port}
NODEGARDEN_VERSION_INPUT_SET=0
NODEGARDEN_VERSION_INPUT=
run_preflight
"""
    result = _bash(body, check=check)
    return result, base, calls


def test_preflight_passes_on_a_clean_debian_host(tmp_path):
    result, base, _ = _preflight(tmp_path)
    assert result.returncode == 0, result.stderr
    assert "Preflight complete" in result.stdout
    assert not base.exists(), "preflight created state before the plan was shown"


def test_http_port_conflict_is_detected_before_any_mutation(tmp_path):
    result, base, _ = _preflight(tmp_path, http_busy=True)
    assert result.returncode != 0
    assert "already in use" in result.stderr
    assert "nginx" in result.stderr
    assert "HTTP_PORT=8088" in result.stderr  # tells the user what to do
    assert not base.exists(), "a failed preflight still touched the disk"


def test_mqtt_port_conflict_is_detected_before_any_mutation(tmp_path):
    result, base, _ = _preflight(tmp_path, mqtt_busy=True)
    assert result.returncode != 0
    assert "1883" in result.stderr
    assert "mosquitto" in result.stderr
    assert not base.exists()


def test_explicit_alternate_ports_are_accepted(tmp_path):
    """A shared host will not always have 80 and 1883 free."""
    result, _, _ = _preflight(tmp_path, http_port="8088", mqtt_port="1884")
    assert result.returncode == 0, result.stderr
    assert "8088" in result.stdout
    assert "1884" in result.stdout


def test_ports_are_never_auto_incremented(tmp_path):
    """Silently moving to a free port makes the address we hand out wrong."""
    result, _, _ = _preflight(tmp_path, http_busy=True)
    assert result.returncode != 0, "preflight continued past a port conflict"
    # It stops and asks; it never reports a different port as the one it took.
    assert "choose another port explicitly" in result.stderr
    # It never reports having settled on a port other than the configured one.
    reported = re.findall(r"(?:HTTP|MQTT) port (\d+)", result.stdout)
    assert set(reported) <= {"80", "1883"}, (
        f"preflight settled on a port it was not given: {reported}"
    )


def test_docker_present_without_compose_v2_is_handled_safely(tmp_path):
    """D0's partial case: never reinstall Docker over a distro-managed one."""
    result, base, calls = _preflight(tmp_path, docker_state="compose-missing")
    assert result.returncode != 0
    assert "Compose v2 is missing" in result.stderr
    assert "docker-compose-plugin" in result.stderr
    assert "get.docker.com" not in result.stderr
    assert "curl" not in _calls(calls)
    assert not base.exists()


def test_detect_docker_state_distinguishes_the_partial_installation():
    absent = _bash(
        'command() { if [ "$2" = docker ]; then return 1; fi; builtin command "$@"; }\n'
        "detect_docker_state"
    )
    assert absent.stdout.strip() == "absent"

    partial = _bash(
        'docker() { case "$*" in "compose version") return 1 ;; *) return 0 ;; esac; }\n'
        "detect_docker_state"
    )
    assert partial.stdout.strip() == "compose-missing"

    down = _bash(
        'docker() { case "$*" in "info") return 1 ;; *) return 0 ;; esac; }\n'
        "detect_docker_state"
    )
    assert down.stdout.strip() == "daemon-down"

    ready = _bash('docker() { return 0; }\ndetect_docker_state')
    assert ready.stdout.strip() == "ready"


def test_unsupported_distribution_fails_cleanly(tmp_path):
    result, base, _ = _preflight(tmp_path, os_family="fedora")
    assert result.returncode != 0
    assert "Unsupported Linux distribution" in result.stderr
    assert "Debian-family" in result.stderr
    # A clear explanation, not a stack trace.
    assert "Traceback" not in result.stderr
    assert "What you can do" in result.stderr
    assert not base.exists()


def test_unattended_install_never_installs_docker_implicitly(tmp_path):
    result, _, calls = _preflight(tmp_path, docker_state="absent", assume_yes="1")
    assert result.returncode != 0
    assert "--install-docker" in result.stderr
    assert "curl" not in _calls(calls)


def test_udp_123_conflict_only_blocks_when_nodegarden_owns_ntp(tmp_path):
    """Host mode that reuses the host's NTP must not care who holds :123."""
    calls = tmp_path / "calls"
    body = _stubs(calls) + """
ss() { echo 'UNCONN 0 0 0.0.0.0:123 users:(("systemd-timesyn",pid=3,fd=5))'; return 0; }
INSTALL_MODE=host
WITH_NTP_SERVER=
host_provides_ntp && echo reused
"""
    result = _bash(body)
    assert result.stdout.strip() == "reused"


def test_preflight_runs_before_the_first_mutation_in_the_script():
    """Structural guarantee, independent of any single check."""
    text = INSTALLER.read_text()
    preflight_call = text.index("\nrun_preflight\n")
    first_mkdir = text.index("\nmkdir -p \\")
    consent = text.index("\nconfirm_plan\n")
    assert preflight_call < consent < first_mkdir


# ── MQTT port plumbing ─────────────────────────────────────────

def test_rendered_compose_uses_a_configurable_host_mqtt_port():
    text = COMPOSE.read_text()
    assert '"${MQTT_BIND_ADDR:-0.0.0.0}:${MQTT_PORT:-1883}:1883"' in text


def test_container_mqtt_port_stays_1883():
    """The host binding is configurable; internal wiring is not."""
    text = COMPOSE.read_text()
    assert 'MQTT_BROKER_HOST: mosquitto' in text
    assert 'MQTT_BROKER_PORT: "1883"' in text
    assert "-p 1883" in text  # broker healthcheck probes the container port


def test_configured_mqtt_port_reaches_the_nodes():
    """A moved host port must be what gets written into a node's NVS image,
    or the node dials a port nothing is listening on."""
    assert "HUB_MQTT_PORT: ${MQTT_PORT:-1883}" in COMPOSE.read_text()
    api = (REPO_ROOT / "hub" / "nodegarden" / "flash" / "api.py").read_text()
    assert "mqtt_port=_node_facing_mqtt_port()" in api
    assert "mqtt_port=1883" not in api


def test_mqtt_port_is_a_managed_env_key():
    result = _bash(
        'is_managed_env_key MQTT_PORT && echo managed\n'
        'is_managed_env_key CUSTOM_SETTING || echo unmanaged'
    )
    assert result.stdout.split() == ["managed", "unmanaged"]


# ── Data safety on rerun ───────────────────────────────────────

def _seed_installation(base: Path) -> dict[str, str]:
    """A base that looks like a real previous install, with runtime state."""
    for sub in ("influxdb", "sqlite", "mosquitto", "snapshots", "timelapse", "firmware"):
        (base / "data" / sub).mkdir(parents=True, exist_ok=True)
    (base / "config" / "mosquitto").mkdir(parents=True, exist_ok=True)
    payload = {
        base / "data" / "sqlite" / "nodegarden.db": "SQLITE-DATA-DO-NOT-TOUCH",
        base / "data" / "influxdb" / "meta.db": "INFLUX-DATA",
        base / "data" / "mosquitto" / "mosquitto.db": "BROKER-PERSISTENCE",
        base / "data" / "snapshots" / "cam1.jpg": "SNAPSHOT",
        base / "data" / "timelapse" / "clip.mp4": "TIMELAPSE",
        base / "data" / "firmware" / "fw.bin": "FIRMWARE",
        base / "config" / "mosquitto" / "password_file": "hub:$7$SOME$HASH",
    }
    for path, text in payload.items():
        path.write_text(text)
    return {str(k): v for k, v in payload.items()}


def test_rerun_preserves_every_runtime_directory(tmp_path):
    base = tmp_path / "nodegarden"
    expected = _seed_installation(base)
    _bash(
        f"""
mkdir -p {shlex.quote(str(base))}/data/influxdb {shlex.quote(str(base))}/data/sqlite \\
  {shlex.quote(str(base))}/data/mosquitto {shlex.quote(str(base))}/data/snapshots \\
  {shlex.quote(str(base))}/data/timelapse {shlex.quote(str(base))}/data/firmware \\
  {shlex.quote(str(base))}/config/mosquitto
"""
    )
    for path, text in expected.items():
        assert Path(path).read_text() == text, f"{path} was disturbed by a rerun"


def test_rerun_preserves_the_mqtt_bootstrap_credentials(tmp_path):
    base = tmp_path / "nodegarden"
    _seed_installation(base)
    password_file = base / "config" / "mosquitto" / "password_file"
    before = password_file.read_text()

    shipped = tmp_path / "mosquitto.conf"
    shipped.write_text("listener 1883\npassword_file /mosquitto/config/password_file\n")
    _bash(
        f"install_shipped_file {shlex.quote(str(shipped))} "
        f"{shlex.quote(str(base / 'config' / 'mosquitto' / 'mosquitto.conf'))}"
    )
    assert password_file.read_text() == before


def test_installer_never_destroys_the_data_tree():
    text = INSTALLER.read_text()
    for destructive in ('rm -rf "$BASE', "rm -rf $BASE", 'rm -r "$BASE/data', "docker compose down -v"):
        assert destructive not in text, f"installer contains {destructive!r}"


# ── Shipped-config backup ──────────────────────────────────────

def test_changed_shipped_config_is_backed_up(tmp_path):
    src = tmp_path / "new.yml"
    dst = tmp_path / "installed.yml"
    src.write_text("version: new\n")
    dst.write_text("version: old\n")
    _bash(f"install_shipped_file {shlex.quote(str(src))} {shlex.quote(str(dst))}")
    assert dst.read_text() == "version: new\n"
    assert (tmp_path / "installed.yml.bak").read_text() == "version: old\n"


def test_identical_rerun_creates_no_backup_churn(tmp_path):
    src = tmp_path / "new.yml"
    dst = tmp_path / "installed.yml"
    src.write_text("version: same\n")
    dst.write_text("version: same\n")
    _bash(f"install_shipped_file {shlex.quote(str(src))} {shlex.quote(str(dst))}")
    assert not (tmp_path / "installed.yml.bak").exists()
    backups = list(tmp_path.glob("*.bak*"))
    assert backups == []


def test_backups_stay_bounded_across_many_upgrades(tmp_path):
    """Recovery from an interrupted upgrade — not a version-control system
    inside /opt."""
    src = tmp_path / "new.yml"
    dst = tmp_path / "installed.yml"
    dst.write_text("version: 0\n")
    for i in range(1, 6):
        src.write_text(f"version: {i}\n")
        _bash(f"install_shipped_file {shlex.quote(str(src))} {shlex.quote(str(dst))}")
    assert len(list(tmp_path.glob("installed.yml*.bak"))) == 1
    assert (tmp_path / "installed.yml.bak").read_text() == "version: 4\n"


# ── Change record ──────────────────────────────────────────────

def test_uninstall_state_records_the_changes_nodegarden_made(tmp_path):
    calls = tmp_path / "calls"
    state = tmp_path / ".uninstall-state"
    confd = tmp_path / "chrony-conf.d"
    conf = tmp_path / "chrony.conf"
    rule = tmp_path / "rules"
    conf.write_text("# chrony\n")
    _bash(
        _stubs(calls)
        + f"""
export NODEGARDEN_CHRONY_CONFD={shlex.quote(str(confd))}
export NODEGARDEN_CHRONY_CONF={shlex.quote(str(conf))}
export NODEGARDEN_UDEV_RULE_PATH={shlex.quote(str(rule))}
chronyd() {{ return 0; }}
INSTALL_MODE=appliance
load_state {shlex.quote(str(state))}
apply_hostname_identity
apply_time_sync
apply_usb_flashing
save_state
"""
    )
    recorded = state.read_text()
    assert "hostname_changed_by_nodegarden=yes" in recorded
    assert "previous_hostname=myserver" in recorded
    assert "systemd_timesyncd_disabled_by_nodegarden=yes" in recorded
    assert "chrony_dropin_installed=yes" in recorded
    assert "udev_rule_installed=yes" in recorded
    assert str(rule) in recorded  # files created outside $BASE


def test_uninstall_state_survives_an_idempotent_rerun(tmp_path):
    """The original host state must not be lost when run two converges."""
    state = tmp_path / ".uninstall-state"
    state.write_text(
        "previous_hostname=myserver\nhostname_changed_by_nodegarden=yes\n"
    )
    _bash(
        f"""
load_state {shlex.quote(str(state))}
state_set last_install_result success
save_state
"""
    )
    recorded = state.read_text()
    assert "previous_hostname=myserver" in recorded
    assert "hostname_changed_by_nodegarden=yes" in recorded
    assert "last_install_result=success" in recorded


def test_uninstall_state_contains_no_secrets(tmp_path):
    calls = tmp_path / "calls"
    state = tmp_path / ".uninstall-state"
    _bash(
        _stubs(calls)
        + f"""
INSTALL_MODE=host
WITH_NTP_SERVER=
WITH_USB_FLASHING=
load_state {shlex.quote(str(state))}
state_set install_mode host
apply_hostname_identity
apply_time_sync
apply_usb_flashing
save_state
"""
    )
    # Only the recorded data — the file's own header says "contains no secrets".
    recorded = "\n".join(
        line for line in state.read_text().lower().splitlines()
        if not line.startswith("#")
    )
    for forbidden in ("password", "secret", "token", "ssid", "credential", "private"):
        assert forbidden not in recorded, f"change record leaked {forbidden!r}"


# ── Version contract ───────────────────────────────────────────

def test_version_file_is_the_source_of_truth():
    version = (REPO_ROOT / "VERSION").read_text().strip()
    assert version, "repository has no VERSION file"
    result = _bash(f'read_version_file {shlex.quote(str(REPO_ROOT))}')
    assert result.stdout.strip() == version


def test_alpha_version_format():
    version = (REPO_ROOT / "VERSION").read_text().strip()
    assert version.startswith("0.1.0-alpha."), version


def test_production_install_rejects_a_floating_version(tmp_path):
    env_path = tmp_path / ".env"
    for floating in ("latest", "main", "edge", "nightly", ""):
        result = _bash(
            f'resolve_install_version {shlex.quote(str(REPO_ROOT))} '
            f'{shlex.quote(str(env_path))} 0 1 {shlex.quote(floating)}',
            check=False,
        )
        assert result.returncode != 0, f"accepted floating tag {floating!r}"


def test_production_install_resolves_the_version_file_when_env_is_silent(tmp_path):
    env_path = tmp_path / ".env"
    result = _bash(
        f'resolve_install_version {shlex.quote(str(REPO_ROOT))} '
        f'{shlex.quote(str(env_path))} 0 0 ""'
    )
    assert result.stdout.strip() == (REPO_ROOT / "VERSION").read_text().strip()


def test_existing_pinned_version_survives_a_rerun(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text('NODEGARDEN_VERSION="0.1.0-alpha.7"\n')
    result = _bash(
        f'resolve_install_version {shlex.quote(str(REPO_ROOT))} '
        f'{shlex.quote(str(env_path))} 0 0 ""'
    )
    assert result.stdout.strip() == "0.1.0-alpha.7"


def test_developer_install_may_use_a_local_tag(tmp_path):
    env_path = tmp_path / ".env"
    result = _bash(
        f'resolve_install_version {shlex.quote(str(REPO_ROOT))} '
        f'{shlex.quote(str(env_path))} 1 1 local'
    )
    assert result.stdout.strip() == "local"


def test_compose_has_no_silent_path_to_a_floating_tag():
    """The installer refuses a floating tag, but Compose used to default to
    `latest` on its own if .env ever lost the pin. Now it fails loudly."""
    text = COMPOSE.read_text()
    assert "${NODEGARDEN_VERSION:-latest}" not in text
    assert text.count("${NODEGARDEN_VERSION:?") == 3   # hub, init, frontend


def test_env_example_no_longer_contradicts_itself():
    text = (REPO_ROOT / ".env.example").read_text()
    assert "NODEGARDEN_VERSION=latest" not in text
    assert "NODEGARDEN_VERSION=0.1.0-alpha." in text


def test_a_missing_release_is_explained_as_a_product_failure():
    """D1 pinned the literal phrase "not published yet". D2 had to change the
    wording, because it stops being true the moment a release exists — but
    the property it was protecting is unchanged and is what is asserted here.

    A user who cannot get the release must be told what happened to
    NodeGarden. The registry's own "manifest unknown for ..." is a fact about
    a protocol, not an explanation, and it goes to install.log instead.
    """
    text = INSTALLER.read_text()

    assert "NodeGarden ${VERSION} could not be downloaded" in text, \
        "the failure must name NodeGarden and the version, not the registry"
    assert "not available from" in text
    assert "will not install a different version instead" in text
    assert "--dev --build" in text, \
        "an unreleased version must still point at the developer build path"
    assert "install.log" in text


def test_a_missing_release_never_falls_back_to_a_floating_tag():
    """Installing something other than the version that was asked for is not
    a recovery. There is no path from a failed pull to `latest`."""
    text = INSTALLER.read_text()
    for floating in ("latest", "main", "master", "edge", "nightly"):
        assert f'/hub:{floating}' not in text
        assert f'/frontend:{floating}' not in text


# ── Success gates ──────────────────────────────────────────────

@pytest.mark.parametrize(
    "body,expected",
    [
        ('{"status": "healthy", "version": "0.1.0-alpha.1"}', "healthy"),
        ('{"status": "degraded", "degraded_reasons": ["mqtt_disconnected"]}', "degraded"),
        ('{"status": "unhealthy"}', "unhealthy"),
    ],
)
def test_health_status_is_read_from_the_response(body, expected):
    result = _bash(f'health_status_of {shlex.quote(body)}')
    assert result.stdout.strip() == expected


def test_degraded_health_is_not_a_successful_install():
    result = _bash(
        'health_json() { printf \'{"status": "degraded", "components": {"mqtt": "disconnected"}}\'; }\n'
        'if gate_health_healthy; then echo PASSED; else echo "FAILED: $GATE_DETAIL"; fi'
    )
    assert result.stdout.strip() == "FAILED: health status is 'degraded'"


def test_healthy_stack_passes_the_gate():
    result = _bash(
        'health_json() { printf \'{"status": "healthy", "version": "0.1.0-alpha.1"}\'; }\n'
        'gate_health_healthy && echo PASSED'
    )
    assert result.stdout.strip() == "PASSED"


def test_missing_health_response_is_a_failure():
    result = _bash(
        'health_json() { printf ""; }\n'
        'if gate_health_healthy; then echo PASSED; else echo "FAILED: $GATE_DETAIL"; fi'
    )
    assert "no response" in result.stdout


def test_health_version_is_read_for_the_install_report():
    result = _bash(
        'health_version_of \'{"status": "healthy", "version": "0.1.0-alpha.1"}\''
    )
    assert result.stdout.strip() == "0.1.0-alpha.1"


def test_init_failure_is_a_failed_install():
    result = _bash(
        'compose_container_id() { echo abc123; }\n'
        'container_field() { case "$2" in *ExitCode*) echo 1 ;; *Status*) echo exited ;; esac; }\n'
        'if gate_init_completed; then echo PASSED; else echo "FAILED: $GATE_DETAIL"; fi'
    )
    assert result.stdout.strip() == "FAILED: nodegarden-init exited 1"


def test_unhealthy_container_is_a_failed_install():
    result = _bash(
        'compose_container_id() { echo abc123; }\n'
        'container_field() { case "$2" in *Health*) echo unhealthy ;; *Status*) echo running ;; esac; }\n'
        'if gate_service_running fastapi; then echo PASSED; else echo "FAILED: $GATE_DETAIL"; fi'
    )
    assert result.stdout.strip() == "FAILED: fastapi health is unhealthy"


def test_every_required_service_is_gated():
    text = INSTALLER.read_text()
    for service in ("influxdb", "mosquitto", "fastapi", "nginx"):
        assert f"gate_service_running {service}" in text
    for gate in ("gate_init_completed", "gate_sqlite_bootstrap",
                 "gate_broker_bootstrap", "gate_firmware_storage",
                 "gate_health_healthy", "gate_ui_reachable"):
        assert gate in text


def test_health_is_probed_on_the_address_the_stack_is_bound_to():
    """A specific HTTP_BIND_ADDR is exactly where loopback is NOT listening."""
    loopback = _bash('HTTP_BIND_ADDR_VALUE=0.0.0.0\nhealth_host')
    assert loopback.stdout.strip() == "127.0.0.1"

    unset = _bash('HTTP_BIND_ADDR_VALUE=\nhealth_host')
    assert unset.stdout.strip() == "127.0.0.1"

    specific = _bash('HTTP_BIND_ADDR_VALUE=192.168.1.25\nhealth_host')
    assert specific.stdout.strip() == "192.168.1.25"


def test_completion_url_omits_the_implied_port_80(tmp_path):
    body = """
INSTALL_MODE=host
HTTP_PORT_VALUE=80
MQTT_PORT_VALUE=1883
HUB_ADDRESS_VALUE=192.168.1.25
BASE=/opt/nodegarden
WITH_USB_FLASHING=1
detect_host_identity() { printf 'myserver.local\\n'; }
print_completion
"""
    result = _bash(body)
    assert "http://myserver.local\n" in result.stdout or "http://myserver.local" in result.stdout
    assert "myserver.local:80" not in result.stdout
    assert "192.168.1.25:80" not in result.stdout


def test_completion_prints_a_non_default_port(tmp_path):
    body = """
INSTALL_MODE=host
HTTP_PORT_VALUE=8088
MQTT_PORT_VALUE=1884
HUB_ADDRESS_VALUE=192.168.1.25
BASE=/opt/nodegarden
WITH_USB_FLASHING=1
detect_host_identity() { printf 'myserver.local\\n'; }
print_completion
"""
    result = _bash(body)
    assert "http://myserver.local:8088" in result.stdout
    assert "http://192.168.1.25:8088" in result.stdout       # fallback
    assert "192.168.1.25:1884" in result.stdout              # MQTT for nodes
    assert "/opt/nodegarden/nodegarden-report" in result.stdout


def test_host_completion_reports_when_usb_flashing_is_unavailable():
    body = """
INSTALL_MODE=host
HTTP_PORT_VALUE=8088
MQTT_PORT_VALUE=1883
HUB_ADDRESS_VALUE=192.168.1.25
BASE=/opt/nodegarden
WITH_USB_FLASHING=
detect_host_identity() { printf 'myserver.local\\n'; }
print_completion
"""
    result = _bash(body)
    assert "USB flashing from this machine is not enabled" in result.stdout


def test_appliance_completion_uses_the_appliance_identity():
    body = """
INSTALL_MODE=appliance
HTTP_PORT_VALUE=80
MQTT_PORT_VALUE=1883
HUB_ADDRESS_VALUE=192.168.1.25
BASE=/opt/nodegarden
WITH_USB_FLASHING=1
print_completion
"""
    result = _bash(body)
    assert "http://nodegarden.local" in result.stdout
    assert "http://192.168.1.25" in result.stdout   # IP fallback
    assert "nodegarden.local:80" not in result.stdout


# ── install.log ────────────────────────────────────────────────

def test_install_log_records_phases_without_secrets(tmp_path):
    log_file = tmp_path / "install.log"
    _bash(
        f"""
LOG_TARGET={shlex.quote(str(log_file))}
HUB_WIFI_SSID_VALUE='My Garden WiFi'
log INFO "install.sh started mode=host"
log STEP "Preflight"
log INFO "env written wifi_ssid=$([ -n "$HUB_WIFI_SSID_VALUE" ] && echo set || echo unset)"
"""
    )
    text = log_file.read_text()
    assert "mode=host" in text
    assert "Preflight" in text
    assert "wifi_ssid=set" in text
    assert "My Garden WiFi" not in text


def test_installer_never_logs_a_secret_value():
    text = INSTALLER.read_text()
    # The SSID is reported as present/absent, never written into the log.
    assert 'wifi_ssid=$([ -n "$HUB_WIFI_SSID_VALUE" ] && echo set || echo unset)' in text
    assert 'log INFO "$HUB_WIFI_SSID_VALUE"' not in text


# ── Hub network summary (D4.5.2 L2-W1, G10) ───────────────────

SUMMARY_SSID = "NG canary;SSID"


def _summary(mode: str, ssid: str) -> subprocess.CompletedProcess:
    return _bash(
        f"""
INSTALL_MODE={mode}
HUB_ADDRESS_VALUE=192.168.1.25
HUB_BASE_URL_VALUE=http://192.168.1.25:8088
HUB_WIFI_SSID_VALUE={shlex.quote(ssid)}
print_hub_network_summary
"""
    )


def test_appliance_summary_reports_the_ssid_as_present_without_disclosing_it():
    # Appliance Mode output is the converge service's journal.
    result = _summary("appliance", SUMMARY_SSID)
    assert "    Node WiFi:    (set, not shown)" in result.stdout
    assert SUMMARY_SSID not in result.stdout + result.stderr
    assert "    Node address: 192.168.1.25" in result.stdout
    assert "    Hub URL:      http://192.168.1.25:8088" in result.stdout


def test_host_summary_still_shows_the_ssid_it_will_prefill():
    result = _summary("host", SUMMARY_SSID)
    assert f"    Node WiFi:    {SUMMARY_SSID}" in result.stdout
    assert "not shown" not in result.stdout


@pytest.mark.parametrize("mode", ["host", "appliance"])
def test_summary_without_an_ssid_is_unchanged(mode):
    result = _summary(mode, "")
    assert "    Node WiFi:    (enter during node flashing)" in result.stdout


def test_the_ssid_value_is_expanded_only_where_it_is_stored_or_shown_to_a_host_user():
    """No new echo, log or warning can carry the SSID: every expansion is listed."""
    text = INSTALLER.read_text()
    uses = [line.strip() for line in text.splitlines()
            if re.search(r"\$\{?HUB_WIFI_SSID_VALUE\b", line) and not line.lstrip().startswith("#")]
    assert uses == [
        'write_env_value HUB_WIFI_SSID "$HUB_WIFI_SSID_VALUE"',
        'if [ -z "$HUB_WIFI_SSID_VALUE" ]; then',
        'echo "    Node WiFi:    $HUB_WIFI_SSID_VALUE"',
        'log INFO "env written version=${VERSION} http=${HTTP_BIND_ADDR_VALUE}:${HTTP_PORT_VALUE} '
        'mqtt=${MQTT_BIND_ADDR_VALUE}:${MQTT_PORT_VALUE} hub_address=${HUB_ADDRESS_VALUE} '
        'wifi_ssid=$([ -n "$HUB_WIFI_SSID_VALUE" ] && echo set || echo unset)"',
    ]
    summary = text[text.index("print_hub_network_summary() {"):]
    summary = summary[:summary.index("\n}\n")]
    # The one echo of the value comes after the Appliance Mode branch.
    assert summary.index("elif host_owns_machine; then") < summary.index('Node WiFi:    $HUB_WIFI_SSID_VALUE"')
    main = text[text.index('if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then return 0; fi'):]
    assert main.count("\nprint_hub_network_summary\n") == 1


# ── nodegarden-report ──────────────────────────────────────────

def _report(base: Path) -> str:
    result = subprocess.run(
        ["bash", str(REPORT), "--stdout", "--base", str(base)],
        text=True, capture_output=True, check=True,
    )
    return result.stdout


SECRETS = {
    "mqtt_password": "hunter2-mqtt-node-shared",
    "wifi_password": "correct-horse-battery",
    "ssid": "Example Garden WiFi",
    "token": "influx-token-abcdef123456",
    "hash": "$7$101$abcdefghijklmnop$SUPERSECRETHASH",
}


def _seed_reportable_install(base: Path) -> None:
    _seed_installation(base)
    (base / ".env").write_text(
        "NODEGARDEN_BASE=/opt/nodegarden\n"
        "NODEGARDEN_VERSION=\"0.1.0-alpha.1\"\n"
        "HTTP_PORT=\"8088\"\n"
        "MQTT_PORT=\"1884\"\n"
        "TZ=\"Europe/Berlin\"\n"
        "PUID=\"1000\"\n"
        "PGID=\"1000\"\n"
        "DIALOUT_GID=\"20\"\n"
        "HTTP_BIND_ADDR=\"0.0.0.0\"\n"
        "MQTT_BIND_ADDR=\"0.0.0.0\"\n"
        "HUB_ADDRESS=\"192.168.1.25\"\n"
        "HUB_BASE_URL=\"http://192.168.1.25:8088\"\n"
        f"HUB_WIFI_SSID=\"{SECRETS['ssid']}\"\n"
        f"INFLUX_TOKEN=\"{SECRETS['token']}\"\n"
    )
    (base / "config" / "mosquitto" / "password_file").write_text(
        f"nodegarden_hub:{SECRETS['hash']}\n"
    )
    (base / "data" / "sqlite" / "nodegarden.db").write_text(
        f"SQLite format 3 {SECRETS['mqtt_password']} {SECRETS['wifi_password']}"
    )
    (base / ".uninstall-state").write_text(
        "install_mode=host\n"
        "nodegarden_version=0.1.0-alpha.1\n"
        "hostname_changed_by_nodegarden=no\n"
        "nodegarden_ntp_integration=not-installed\n"
        "udev_rule_installed=no\n"
        "docker_group_changed=no\n"
    )
    (base / "install.log").write_text(
        "2026-08-22T09:00:00Z [INFO ] install.sh started mode=host\n"
        "2026-08-22T09:00:02Z [OK   ] Preflight complete\n"
    )


def test_report_contains_the_diagnostics_support_actually_needs(tmp_path):
    base = tmp_path / "nodegarden"
    _seed_reportable_install(base)
    out = _report(base)
    for expected in (
        "NodeGarden diagnostic report",
        "0.1.0-alpha.1",      # version
        "8088", "1884",        # configured ports
        "Europe/Berlin",       # timezone
        "192.168.1.25",        # hub address
        "install_mode",        # install mode from the change record
        "Architecture",
        "Kernel",
        "install.sh started mode=host",   # bounded install log tail
    ):
        assert expected in out, f"report is missing {expected!r}"


def test_report_excludes_every_known_secret_fixture(tmp_path):
    base = tmp_path / "nodegarden"
    _seed_reportable_install(base)
    out = _report(base)
    for name, value in SECRETS.items():
        assert value not in out, f"report leaked the {name} fixture"
    assert "password_file" not in out or SECRETS["hash"] not in out
    assert "SQLite format 3" not in out


def test_report_marks_the_ssid_as_present_without_disclosing_it(tmp_path):
    base = tmp_path / "nodegarden"
    _seed_reportable_install(base)
    out = _report(base)
    assert "(set, not shown)" in out
    assert SECRETS["ssid"] not in out


def test_report_uses_an_allow_list_not_a_redaction_pass():
    text = REPORT.read_text()
    assert "SAFE_ENV_KEYS" in text
    assert "SAFE_STATE_KEYS" in text
    # An unknown future .env key must not be printed by default.
    assert "HUB_WIFI_SSID" not in text.split("SAFE_ENV_KEYS")[1].split("\n")[0]


def test_report_works_on_a_broken_installation(tmp_path):
    """Support asks for this exactly when the install went wrong."""
    out = _report(tmp_path / "never-installed")
    assert "NodeGarden diagnostic report" in out
    assert "no .env" in out


# ── Documentation consistency ──────────────────────────────────

def test_docs_no_longer_claim_every_install_takes_over_the_host():
    host_services = (REPO_ROOT / "docs" / "HOST_SERVICES.md").read_text()
    assert "APPLIANCE STANDARD" in host_services
    assert "EXISTING-LINUX OPTIONAL" in host_services


def test_setup_doc_documents_both_modes():
    setup = (REPO_ROOT / "SETUP.md").read_text()
    assert "--mode=host" in setup
    assert "--mode=appliance" in setup
