"""Installer network environment contract without host or stack mutation."""

from __future__ import annotations

import shlex
import subprocess
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
INSTALLER = REPO_ROOT / "install.sh"


def _bash(body: str, *, stdin: str | None = None, check: bool = True):
    script = f"source {shlex.quote(str(INSTALLER))}\n{body}"
    return subprocess.run(
        ["bash", "-c", script],
        input=stdin,
        text=True,
        capture_output=True,
        check=check,
    )


def _fake_ip(address_lines: list[str], route_lines: list[str]) -> str:
    addresses = "\\n".join(address_lines)
    routes = "\\n".join(route_lines)
    return f"""
ip() {{
  case "$*" in
    "-o -4 addr show scope global") printf '%b\\n' {shlex.quote(addresses)} ;;
    "-4 route show default") printf '%b\\n' {shlex.quote(routes)} ;;
  esac
}}
"""


# The AP the future onboarding owner will bring up: NetworkManager's
# shared-mode default address, on the one interface identity install.sh is
# allowed to know about. Nothing here may become HUB_ADDRESS.
SETUP_IFACE = "ng-setup0"
SETUP_ADDRESS_LINE = (
    f"9: {SETUP_IFACE} inet 10.42.0.1/24 brd 10.42.0.255"
    f" scope global {SETUP_IFACE}"
)
SETUP_SSID = "NodeGarden-Setup-A1B2"


def _fake_iw(links: dict[str, str]) -> str:
    """A deterministic `iw` double: interface list plus per-interface link."""
    listing = "\\n".join(f"\\tInterface {iface}" for iface in links)
    cases = []
    for iface, ssid in links.items():
        if not ssid:
            continue
        link = f"Connected to 00:11:22:33:44:55\\n\\tSSID: {ssid}"
        cases.append(
            f"    {shlex.quote(f'dev {iface} link')})"
            f" printf '%b\\n' {shlex.quote(link)} ;;"
        )
    body = "\n".join(cases)
    return f"""
iw() {{
  case "$*" in
    "dev") printf '%b\\n' {shlex.quote(listing)} ;;
{body}
    *) return 1 ;;
  esac
}}
"""


def _no_wifi_tools() -> str:
    """Force detect_wifi_ssid down the interface-enumerating path only."""
    return """
command() {
  if [ "$1" = -v ]; then
    case "$2" in nmcli|iwgetid) return 1 ;; esac
  fi
  builtin command "$@"
}
"""


def test_route_aware_detection_uses_physical_default_route():
    fake = _fake_ip(
        [
            "1: lo inet 127.0.0.1/8 scope global lo",
            "2: wlan0 inet 192.168.8.192/24 scope global wlan0",
            "3: docker0 inet 172.17.0.1/16 scope global docker0",
            "4: tailscale0 inet 100.64.1.2/32 scope global tailscale0",
        ],
        [
            "default dev tailscale0 metric 10",
            "default via 192.168.8.1 dev wlan0 proto dhcp metric 600",
        ],
    )
    result = _bash(fake + "\ndetect_hub_address")
    assert result.stdout.strip() == "192.168.8.192"


def test_equal_route_candidates_are_ambiguous_and_guided_selection_works(tmp_path):
    fake = _fake_ip(
        [
            "2: wlan0 inet 192.168.8.192/24 scope global wlan0",
            "3: eth0 inet 192.168.1.20/24 scope global eth0",
        ],
        [
            "default via 192.168.8.1 dev wlan0 metric 100",
            "default via 192.168.1.1 dev eth0 metric 100",
        ],
    )
    result = _bash(
        fake
        + f"\nif detect_hub_address; then exit 9; fi\n"
        + f"resolve_hub_address {shlex.quote(str(tmp_path / '.env'))} 0 0 ''",
        stdin="2\n",
    )
    assert result.stdout.strip() == "192.168.1.20"
    assert "192.168.8.192" in result.stderr
    assert "192.168.1.20" in result.stderr


def test_unattended_ambiguous_install_fails_instead_of_guessing(tmp_path):
    fake = _fake_ip(
        [
            "2: wlan0 inet 192.168.8.192/24 scope global wlan0",
            "3: eth0 inet 192.168.1.20/24 scope global eth0",
        ],
        [],
    )
    result = _bash(
        fake
        + f"\nresolve_hub_address {shlex.quote(str(tmp_path / '.env'))} 1 0 ''",
        check=False,
    )
    assert result.returncode != 0
    assert "Set HUB_ADDRESS" in result.stderr


def test_explicit_hub_address_override_is_authoritative(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "HUB_ADDRESS='192.168.8.192'\n"
        "HUB_BASE_URL='http://192.168.8.192:80'\n"
    )
    fake = _fake_ip(
        ["2: wlan0 inet 192.168.8.192/24 scope global wlan0"],
        ["default via 192.168.8.1 dev wlan0 metric 100"],
    )
    result = _bash(
        fake
        + f"\naddress=\"$(resolve_hub_address {shlex.quote(str(env_path))} "
        + "1 1 10.20.30.40)\"\n"
        + f"url=\"$(resolve_hub_base_url {shlex.quote(str(env_path))} "
        + "0 '' 1 \"$address\" 8080)\"\n"
        + "printf '%s\\n%s\\n' \"$address\" \"$url\""
    )
    assert result.stdout.splitlines() == [
        "10.20.30.40",
        "http://10.20.30.40:8080",
    ]


def test_invalid_and_container_only_candidates_are_rejected():
    fake = _fake_ip(
        [
            "1: lo inet 127.0.0.1/8 scope global lo",
            "2: eth0 inet 169.254.10.2/16 scope global eth0",
            "3: docker0 inet 172.17.0.1/16 scope global docker0",
            "4: veth99 inet 10.1.2.3/24 scope global veth99",
        ],
        ["default via 169.254.10.1 dev eth0 metric 100"],
    )
    result = _bash(fake + "\nlist_hub_candidates; if detect_hub_address; then exit 9; fi")
    assert result.stdout == ""


def test_active_networkmanager_ssid_is_detected_without_a_new_dependency():
    result = _bash(
        """
nmcli() {
  printf '%s\\n' 'yes:wlan0:My Garden WiFi' 'no:wlan0:Neighbour Network'
}
detect_wifi_ssid
"""
    )
    assert result.stdout.strip() == "My Garden WiFi"


# ── D4.5.1 — the setup-interface contract ──────────────────────
# A future guided-onboarding access point must never be able to supply the
# permanent HUB_ADDRESS or HUB_WIFI_SSID. The authority is the interface's
# identity; neither 10.42.0.1 nor the setup SSID text may be load-bearing.


def test_setup_interface_identity_is_deterministic_and_namespace_bound():
    result = _bash(
        """
nodegarden_setup_interface
NODEGARDEN_SETUP_INTERFACE=ng-onboard0 nodegarden_setup_interface
NODEGARDEN_SETUP_INTERFACE=wlan0 nodegarden_setup_interface 2>/dev/null
NODEGARDEN_SETUP_INTERFACE=eth0 nodegarden_setup_interface 2>/dev/null
NODEGARDEN_SETUP_INTERFACE='' nodegarden_setup_interface
"""
    )
    # No override can name a real LAN interface: an out-of-namespace value is
    # refused and the deterministic default is used instead.
    assert result.stdout.splitlines() == [
        "ng-setup0",
        "ng-onboard0",
        "ng-setup0",
        "ng-setup0",
        "ng-setup0",
    ]


def test_normal_interfaces_are_not_caught_by_the_setup_exclusion():
    result = _bash(
        """
for iface in wlan0 wlan1 eth0 end0 enp5s0 nge0 ng0; do
  if is_excluded_hub_interface "$iface"; then printf 'excluded %s\\n' "$iface"; fi
done
for iface in ng-setup0 lo docker0 veth99 tailscale0 br-abc; do
  is_excluded_hub_interface "$iface" || printf 'kept %s\\n' "$iface"
done
printf 'done\\n'
"""
    )
    assert result.stdout.splitlines() == ["done"]


# A. Ethernet only.
def test_ethernet_only_still_resolves_normally():
    fake = _fake_ip(
        ["2: eth0 inet 192.168.1.20/24 scope global eth0"],
        ["default via 192.168.1.1 dev eth0 metric 100"],
    )
    result = _bash(fake + "\ndetect_hub_address")
    assert result.stdout.strip() == "192.168.1.20"


# B. Normal Wi-Fi station mode only.
def test_normal_wlan_station_only_still_resolves_normally():
    fake = _fake_ip(
        ["3: wlan0 inet 192.168.8.192/24 scope global wlan0"],
        ["default via 192.168.8.1 dev wlan0 proto dhcp metric 600"],
    )
    result = _bash(fake + "\ndetect_hub_address")
    assert result.stdout.strip() == "192.168.8.192"


# C. Ethernet plus a future setup AP. The AP must not make the machine
# ambiguous, and must not win.
def test_setup_ap_alongside_ethernet_is_neither_a_candidate_nor_ambiguity():
    fake = _fake_ip(
        [
            "2: eth0 inet 192.168.1.20/24 scope global eth0",
            SETUP_ADDRESS_LINE,
        ],
        ["default via 192.168.1.1 dev eth0 metric 100"],
    )
    result = _bash(fake + "\nlist_hub_candidates\ndetect_hub_address")
    assert "10.42.0.1" not in result.stdout
    assert result.stdout.splitlines() == [
        "192.168.1.20\teth0",
        "192.168.1.20",
    ]


# D. Normal wlan station mode plus a future setup AP on its own interface.
def test_setup_ap_alongside_normal_wlan_station_does_not_displace_it():
    fake = _fake_ip(
        [
            "3: wlan0 inet 192.168.8.192/24 scope global wlan0",
            SETUP_ADDRESS_LINE,
        ],
        ["default via 192.168.8.1 dev wlan0 proto dhcp metric 600"],
    )
    result = _bash(fake + "\ndetect_hub_address")
    assert result.stdout.strip() == "192.168.8.192"


# Adversarial: the setup AP owns the lowest-metric default route. Route
# preference must not be a way back in.
def test_setup_ap_with_the_lowest_metric_default_route_never_wins():
    fake = _fake_ip(
        [
            "2: eth0 inet 192.168.1.20/24 scope global eth0",
            SETUP_ADDRESS_LINE,
        ],
        [
            f"default dev {SETUP_IFACE} metric 1",
            "default via 192.168.1.1 dev eth0 metric 600",
        ],
    )
    result = _bash(fake + "\nlist_default_route_interfaces\ndetect_hub_address")
    assert SETUP_IFACE not in result.stdout
    assert result.stdout.splitlines() == ["eth0\t600", "192.168.1.20"]


# E. Setup AP only: no valid LAN candidate at all, so the existing wait
# behaviour applies. This is explicitly NOT readiness.
def test_setup_ap_alone_produces_no_lan_candidate_and_waits():
    fake = _fake_ip(
        [SETUP_ADDRESS_LINE],
        [f"default dev {SETUP_IFACE} metric 1"],
    )
    result = _bash(
        fake
        + "\nlist_hub_candidates\n"
        + "if detect_hub_address; then echo UNEXPECTED_ADDRESS; fi\n"
        + "hub_address_wait_reason"
    )
    assert result.stdout.splitlines() == ["no_lan_address"]


def test_setup_ap_alone_fails_an_unattended_host_install_rather_than_guessing(tmp_path):
    fake = _fake_ip(
        [SETUP_ADDRESS_LINE],
        [f"default dev {SETUP_IFACE} metric 1"],
    )
    result = _bash(
        fake + f"\nresolve_hub_address {shlex.quote(str(tmp_path / '.env'))} 1 0 ''",
        check=False,
    )
    assert result.returncode != 0
    assert "10.42.0.1" not in result.stdout


# F. The pre-existing virtual/overlay exclusions are unchanged by all of the
# above, including when the setup AP is present too.
def test_container_and_overlay_exclusions_survive_the_setup_exclusion():
    fake = _fake_ip(
        [
            "1: lo inet 127.0.0.1/8 scope global lo",
            "2: eth0 inet 192.168.1.20/24 scope global eth0",
            "3: docker0 inet 172.17.0.1/16 scope global docker0",
            "4: veth99 inet 10.1.2.3/24 scope global veth99",
            "5: tailscale0 inet 100.64.1.2/32 scope global tailscale0",
            SETUP_ADDRESS_LINE,
        ],
        [
            "default dev tailscale0 metric 10",
            "default via 192.168.1.1 dev eth0 metric 100",
        ],
    )
    result = _bash(fake + "\nlist_hub_candidates\ndetect_hub_address")
    assert result.stdout.splitlines() == ["192.168.1.20\teth0", "192.168.1.20"]


# ── HUB_WIFI_SSID must obey the same exclusion ─────────────────

def test_networkmanager_ssid_ignores_the_setup_interface_by_device():
    result = _bash(
        f"""
nmcli() {{
  printf '%s\\n' 'yes:{SETUP_IFACE}:{SETUP_SSID}' 'yes:wlan0:My Garden WiFi'
}}
detect_wifi_ssid
"""
    )
    assert result.stdout.strip() == "My Garden WiFi"


def test_setup_only_networkmanager_state_yields_no_hub_wifi_ssid():
    result = _bash(
        f"""
nmcli() {{ printf '%s\\n' 'yes:{SETUP_IFACE}:{SETUP_SSID}'; }}
command() {{
  if [ "$1" = -v ]; then
    case "$2" in iwgetid|iw) return 1 ;; esac
  fi
  builtin command "$@"
}}
if detect_wifi_ssid; then echo UNEXPECTED_SSID; fi
printf 'none\\n'
""",
        check=False,
    )
    assert result.stdout.splitlines() == ["none"]


def test_iw_ssid_detection_is_per_interface_and_skips_the_setup_interface():
    body = (
        _no_wifi_tools()
        + _fake_iw({"wlan0": "My Garden WiFi", SETUP_IFACE: SETUP_SSID})
        + "\ndetect_wifi_ssid"
    )
    result = _bash(body)
    assert result.stdout.strip() == "My Garden WiFi"


def test_iw_setup_interface_alone_yields_no_hub_wifi_ssid():
    body = (
        _no_wifi_tools()
        + _fake_iw({SETUP_IFACE: SETUP_SSID})
        + "\nlist_wifi_client_interfaces\n"
        + "if detect_wifi_ssid; then echo UNEXPECTED_SSID; fi\n"
        + "printf 'none\\n'"
    )
    result = _bash(body, check=False)
    assert result.stdout.splitlines() == ["none"]


def test_ssid_exclusion_is_by_interface_and_never_by_ssid_text():
    """The setup SSID name must carry no authority.

    A home network that happens to be called NodeGarden-Setup-A1B2 is still
    this appliance's Wi-Fi when it is reached over the station interface, and
    prefix matching would silently discard it. Conversely the setup interface
    is excluded even when it advertises an ordinary-looking SSID.
    """
    station = _bash(
        _no_wifi_tools() + _fake_iw({"wlan0": SETUP_SSID}) + "\ndetect_wifi_ssid"
    )
    assert station.stdout.strip() == SETUP_SSID

    setup = _bash(
        _no_wifi_tools()
        + _fake_iw({SETUP_IFACE: "Innocent Home Network"})
        + "\nif detect_wifi_ssid; then echo UNEXPECTED_SSID; fi\nprintf 'none\\n'",
        check=False,
    )
    assert setup.stdout.splitlines() == ["none"]

    # Neither the SSID convention nor the shared-mode address is executable
    # authority anywhere in the installer; they appear only as commentary.
    code = "\n".join(
        line
        for line in INSTALLER.read_text().splitlines()
        if not line.lstrip().startswith("#")
    )
    assert "NodeGarden-Setup" not in code
    assert "10.42.0.1" not in code


def test_ethernet_only_host_reports_no_wifi_ssid_as_before():
    body = _no_wifi_tools() + _fake_iw({}) + """
if detect_wifi_ssid; then echo UNEXPECTED_SSID; fi
printf 'none\\n'
"""
    result = _bash(body, check=False)
    assert result.stdout.splitlines() == ["none"]


def test_generated_env_has_one_canonical_value_and_quoted_ssid(tmp_path):
    env_path = tmp_path / ".env"
    body = f"""
BASE={shlex.quote(str(tmp_path))}
VERSION=0.2.0
PUID=1000
PGID=1000
TZ_VALUE=Europe/Berlin
DIALOUT_GID=20
HTTP_BIND_ADDR_VALUE=0.0.0.0
HTTP_PORT_VALUE=8080
MQTT_BIND_ADDR_VALUE=0.0.0.0
MQTT_PORT_VALUE=1883
HUB_ADDRESS_VALUE=192.168.8.192
HUB_BASE_URL_VALUE=http://192.168.8.192:8080
HUB_WIFI_SSID_VALUE={shlex.quote("My Garden's $WiFi\\Backhaul")}
write_install_env {shlex.quote(str(env_path))}
for key in HUB_ADDRESS HUB_BASE_URL HUB_WIFI_SSID; do
  [ "$(grep -c "^${{key}}=" {shlex.quote(str(env_path))})" -eq 1 ]
  printf '%s=%s\\n' "$key" "$(read_env_value {shlex.quote(str(env_path))} "$key")"
done
"""
    result = _bash(body)
    assert result.stdout.splitlines() == [
        "HUB_ADDRESS=192.168.8.192",
        "HUB_BASE_URL=http://192.168.8.192:8080",
        "HUB_WIFI_SSID=My Garden's $WiFi\\Backhaul",
    ]


def test_existing_network_values_and_unknown_settings_survive_rerun(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "HUB_ADDRESS='garden-hub.lan'\n"
        "HUB_BASE_URL='https://garden.example'\n"
        "HUB_WIFI_SSID='Garden WiFi'\n"
        "CUSTOM_SETTING=keep-me\n"
    )
    body = f"""
address="$(resolve_hub_address {shlex.quote(str(env_path))} 1 0 '')"
ssid="$(resolve_wifi_ssid {shlex.quote(str(env_path))} 1 0 '')"
[ "$address" = garden-hub.lan ]
[ "$ssid" = 'Garden WiFi' ]
BASE={shlex.quote(str(tmp_path))}; VERSION=0.2.0; PUID=1000; PGID=1000
TZ_VALUE=UTC; DIALOUT_GID=20; HTTP_BIND_ADDR_VALUE=0.0.0.0; HTTP_PORT_VALUE=80
MQTT_BIND_ADDR_VALUE=0.0.0.0; MQTT_PORT_VALUE=1883; HUB_ADDRESS_VALUE="$address"
HUB_BASE_URL_VALUE="$(read_env_value {shlex.quote(str(env_path))} HUB_BASE_URL)"
HUB_WIFI_SSID_VALUE="$ssid"
write_install_env {shlex.quote(str(env_path))}
"""
    _bash(body)
    assert 'HUB_ADDRESS="garden-hub.lan"' in env_path.read_text()
    assert 'HUB_BASE_URL="https://garden.example"' in env_path.read_text()
    assert 'HUB_WIFI_SSID="Garden WiFi"' in env_path.read_text()
    assert "CUSTOM_SETTING=keep-me" in env_path.read_text()


def test_dev_mode_uses_detected_address_and_derives_external_hub_url(tmp_path):
    fake = _fake_ip(
        ["2: enp5s0 inet 10.0.0.25/24 scope global enp5s0"],
        ["default via 10.0.0.1 dev enp5s0 metric 100"],
    )
    body = fake + f"""
DEV_MODE=1
HUB_ADDRESS_VALUE="$(resolve_hub_address {shlex.quote(str(tmp_path / '.env'))} 1 0 '')"
HTTP_PORT_VALUE=80
HUB_BASE_URL_VALUE="http://${{HUB_ADDRESS_VALUE}}:${{HTTP_PORT_VALUE}}"
printf '%s\\n%s\\n' "$HUB_ADDRESS_VALUE" "$HUB_BASE_URL_VALUE"
"""
    result = _bash(body)
    assert result.stdout.splitlines() == ["10.0.0.25", "http://10.0.0.25:80"]


def test_installer_values_are_wired_to_fastapi_factory_flash_environment():
    installer = INSTALLER.read_text()
    compose = (REPO_ROOT / "docker-compose.yml").read_text()
    for key in ("HUB_ADDRESS", "HUB_BASE_URL", "HUB_WIFI_SSID"):
        assert f"write_env_value {key} " in installer
        assert f"{key}: ${{{key}:-" in compose
