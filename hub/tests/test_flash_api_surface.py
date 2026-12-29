"""The HTTP surface of flashing: refusals, sessions and bootstrap input.

Covers what a client can actually observe — the 409 when a cable is busy, the
honest 404 after a hub restart, the WiFi credentials a node could not store,
and the serial-device descriptions that used to claim every ttyUSB was an
ESP32.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException

from firmware_store_double import StubFirmwareStore
from nodegarden.api.deps import get_db
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.flash.api import router as flash_router
from nodegarden.flash.serial_devices import describe_port
from nodegarden.flash.session import FlashSession, FlashSessionStore
from nodegarden.flash.targets import FirmwareTargetRegistry
from nodegarden.flash.wifi import (
    PASSWORD_MAX_BYTES,
    SSID_MAX_BYTES,
    validate_wifi_credentials,
)
from nodegarden.init import migrate
from nodegarden.init.credentials import bootstrap_credentials
from nodegarden.init.seed import run_seed
from test_journal_api import ASGITestClient
from test_nvs_provisioning import requires_mosquitto_passwd

REPO_ROOT = Path(__file__).resolve().parents[2]


# A device node that exists on any Linux host, so the port-existence
# precondition can be satisfied without a board attached. Nothing in these
# tests ever flashes it: every request is refused before a worker starts.
PRESENT_PORT = "/dev/null"


@pytest.fixture
def client(tmp_path):
    db_path = str(tmp_path / "flash.db")
    migrate.run_migrations(db_path)
    run_seed(db_path)
    bootstrap_credentials(db_path)
    db = SQLiteManager(db_path)

    app = FastAPI()
    app.include_router(flash_router)
    app.dependency_overrides[get_db] = lambda: db
    app.state.firmware_store = StubFirmwareStore(tmp_path / "firmware.bin")
    app.state.settings = {}
    app.state.firmware_targets = FirmwareTargetRegistry(
        REPO_ROOT / "hub" / "firmware_targets")
    app.state.flash_sessions = FlashSessionStore()
    with ASGITestClient(app) as http:
        yield http, app


def _session(port="/dev/ttyUSB0", **kwargs):
    kwargs.setdefault("board_profile_id", "bp_devkit30")
    kwargs.setdefault("firmware_target", "esp32")
    return FlashSession(
        session_id=f"fs_{abs(hash(port)) % 10**8}", port=port, **kwargs)


# ── Port busy (§13) ────────────────────────────────────────────

@requires_mosquitto_passwd
def test_a_busy_port_is_refused_with_a_structured_409(client):
    http, app = client
    app.state.flash_sessions.create(_session(PRESENT_PORT))

    response = http.request("POST", "/api/flash/hub-direct", json={
        "port": PRESENT_PORT, "board_profile_id": "bp_devkit30",
        "wifi_ssid": "WLAN-Knecht", "wifi_password": "hunter2hunter2"})

    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["error"] == "flash_port_busy"
    assert detail["port"] == PRESENT_PORT
    assert "already running" in detail["message"]
    # User-safe: no host paths, no tracebacks.
    assert "Traceback" not in json.dumps(detail)


def test_a_missing_port_is_refused_before_anything_else(client):
    http, _app = client
    response = http.request("POST", "/api/flash/hub-direct", json={
        "port": "/dev/ttyUSB-nonexistent", "board_profile_id": "bp_devkit30",
        "wifi_ssid": "WLAN-Knecht", "wifi_password": "hunter2hunter2"})
    assert response.status_code == 422


# ── Session lookup (§44, §46) ──────────────────────────────────

def test_a_live_session_is_readable(client):
    http, app = client
    session = app.state.flash_sessions.create(_session(PRESENT_PORT))

    response = http.request("GET", f"/api/flash/hub-direct/{session.session_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["session_id"] == session.session_id
    assert body["stage"] == "preparing"
    assert body["progress_percent"] is None, (
        "preparing measures nothing and must report no number")


def test_an_unknown_session_says_the_result_is_unknown(client):
    """After a hub restart the honest answer is not 'it worked'."""
    http, _app = client
    response = http.request("GET", "/api/flash/hub-direct/fs_gone")

    assert response.status_code == 404
    detail = response.json()["detail"]
    assert detail["error"] == "flash_session_unknown"
    assert "restarted" in detail["message"]
    assert "flash again" in detail["message"]


def test_a_session_document_carries_no_credentials(client):
    http, app = client
    session = app.state.flash_sessions.create(_session(PRESENT_PORT))
    session.append_log("Serial port /dev/ttyUSB0")

    body = http.request(
        "GET", f"/api/flash/hub-direct/{session.session_id}").json()
    serialized = json.dumps(body)

    assert "wifi_password" not in serialized
    assert "hunter2" not in serialized


# ── WiFi bootstrap validation (§23) ────────────────────────────

def test_valid_credentials_pass():
    validate_wifi_credentials("WLAN-Knecht 2.4GHz", "hunter2hunter2")


def test_an_open_network_needs_no_password():
    validate_wifi_credentials("OpenNet", "")


@pytest.mark.parametrize("ssid,password,field", [
    ("", "hunter2hunter2", "wifi_ssid"),
    ("   ", "hunter2hunter2", "wifi_ssid"),
    ("x" * (SSID_MAX_BYTES + 1), "hunter2hunter2", "wifi_ssid"),
    # UTF-8 bytes, not characters: 17 umlauts are 34 bytes.
    ("ä" * 17, "hunter2hunter2", "wifi_ssid"),
    ("WLAN", "short", "wifi_password"),
    ("WLAN", "x" * (PASSWORD_MAX_BYTES + 1), "wifi_password"),
])
def test_credentials_a_node_could_not_store_are_refused(ssid, password, field):
    with pytest.raises(HTTPException) as exc:
        validate_wifi_credentials(ssid, password)

    assert exc.value.status_code == 422
    assert exc.value.detail["field"] == field
    assert exc.value.detail["error"] == "invalid_wifi_credentials"


def test_a_rejection_never_echoes_the_password():
    with pytest.raises(HTTPException) as exc:
        validate_wifi_credentials("WLAN", "sekret")
    assert "sekret" not in json.dumps(exc.value.detail)


def test_ssid_limits_match_the_radio_standard():
    assert SSID_MAX_BYTES == 32, "IEEE 802.11 SSID element is 32 bytes"
    assert PASSWORD_MAX_BYTES == 63, "WPA personal passphrase is 63 bytes"


@requires_mosquitto_passwd
def test_the_flash_endpoint_rejects_unusable_credentials(client):
    http, _app = client
    response = http.request("POST", "/api/flash/hub-direct", json={
        "port": PRESENT_PORT, "board_profile_id": "bp_devkit30",
        "wifi_ssid": "x" * 40, "wifi_password": "hunter2hunter2"})

    assert response.status_code == 422
    assert response.json()["detail"]["field"] == "wifi_ssid"


# ── Serial devices (§25) ───────────────────────────────────────

def test_an_unknown_device_is_not_called_an_esp32():
    """The defect: every ttyUSB was labelled 'ESP32 USB serial'."""
    device = describe_port("/dev/ttyUSB0", {})

    assert device["description"] == "USB serial device"
    assert "ESP32" not in device["description"]
    assert device["likely_esp32"] is False
    assert device["vid"] is None and device["pid"] is None


def test_a_known_bridge_is_named_as_the_bridge_it_is():
    device = describe_port("/dev/ttyUSB0", {
        "ID_VENDOR_ID": "10c4", "ID_MODEL_ID": "ea60",
        "ID_VENDOR_FROM_DATABASE": "Silicon Labs",
        "ID_SERIAL_SHORT": "0001",
    })

    assert device["description"] == "Silicon Labs CP210x"
    assert device["likely_esp32"] is True
    assert device["serial"] == "0001"
    # A bridge chip is not a board. It says nothing about which board.
    assert "DevKit" not in device["description"]


def test_a_non_esp_device_keeps_its_own_identity():
    device = describe_port("/dev/ttyACM0", {
        "ID_VENDOR_ID": "04b8", "ID_MODEL_ID": "0202",
        "ID_VENDOR_FROM_DATABASE": "Seiko Epson",
        "ID_MODEL_FROM_DATABASE": "Receipt Printer",
    })

    assert device["description"] == "Seiko Epson Receipt Printer"
    assert device["likely_esp32"] is False


def test_udev_underscores_are_rendered_readably():
    device = describe_port("/dev/ttyUSB0", {"ID_MODEL": "USB_Serial_Adapter"})
    assert device["description"] == "USB Serial Adapter"


def test_a_bridge_is_identified_without_udevs_database():
    """The container case, found on real hardware.

    udevadm inside the hub answers with kernel properties only — the udev
    hardware database lives in /run/udev on the host and is not mounted — so a
    CH340 the host identified perfectly came back as an anonymous serial
    device. sysfs carries idVendor/idProduct with no database at all, and
    these are the properties it yields: VID/PID and a raw product string, with
    none of udev's *_FROM_DATABASE names.
    """
    device = describe_port("/dev/ttyUSB0", {
        "ID_VENDOR_ID": "1a86",
        "ID_MODEL_ID": "7523",
        "ID_MODEL": "USB Serial",
    })

    assert device["vid"] == "1a86" and device["pid"] == "7523"
    assert device["description"] == "WCH CH340", (
        "a known bridge must be named from its VID:PID alone")
    assert device["likely_esp32"] is True


def test_sysfs_reader_walks_up_to_the_usb_device(tmp_path, monkeypatch):
    """Identity lives on the USB device node, not on the tty itself."""
    from nodegarden.flash import serial_devices

    usb = tmp_path / "usb" / "1-3"
    interface = usb / "1-3:1.0" / "ttyUSB0"
    interface.mkdir(parents=True)
    (usb / "idVendor").write_text("1a86\n")
    (usb / "idProduct").write_text("7523\n")
    (usb / "product").write_text("USB Serial\n")
    # An empty serial file is how the CH340 actually presents.
    (usb / "serial").write_text("\n")

    tty_root = tmp_path / "class" / "tty"
    (tty_root / "ttyUSB0").mkdir(parents=True)
    (tty_root / "ttyUSB0" / "device").symlink_to(
        interface.parent, target_is_directory=True)
    monkeypatch.setattr(serial_devices, "SYSFS_TTY_ROOT", tty_root)

    properties = serial_devices._sysfs_properties("/dev/ttyUSB0")

    assert properties["ID_VENDOR_ID"] == "1a86"
    assert properties["ID_MODEL_ID"] == "7523"
    assert properties["ID_MODEL"] == "USB Serial"
    assert "ID_SERIAL_SHORT" not in properties, (
        "an empty serial must be absent, not an empty string")


def test_sysfs_reader_is_silent_about_a_device_it_cannot_read(
    tmp_path, monkeypatch,
):
    """No sysfs entry is missing metadata, never an exception."""
    from nodegarden.flash import serial_devices

    monkeypatch.setattr(serial_devices, "SYSFS_TTY_ROOT", tmp_path / "absent")
    assert serial_devices._sysfs_properties("/dev/ttyUSB0") == {}


def test_every_device_reports_the_facts_a_client_needs():
    device = describe_port("/dev/ttyUSB3", {})
    assert set(device) == {
        "port", "description", "vendor", "model", "serial", "vid", "pid",
        "likely_esp32",
    }
    assert device["port"] == "/dev/ttyUSB3"
