"""Hub-direct reinstall, with an in-process runner and no device I/O."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import esptool.cmds as cmds
import pytest
from fastapi import HTTPException

from firmware_store_double import StubFirmwareStore
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.flash import api, esptool_runner as runner
from nodegarden.flash.errors import CHIP_MISMATCH, TARGET_IDENTITY_FAILED
from nodegarden.flash.executor import FlashWorker
from nodegarden.flash.plan import build_flash_plan
from nodegarden.flash.session import FlashSession, FlashSessionStore
from nodegarden.flash.targets import FirmwareTargetRegistry
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from test_firmware_reinstall_recovery import NODE, _provisioned_node

MAC = (0x5C, 0xCF, 0x7F, 0x90, 0x72, 0x3C)
OTHER = (*MAC[:5], 0x3D)


@pytest.fixture
def device(monkeypatch):
    """Every board interaction is replaced, including discovery and reset."""
    esp = Mock(CHIP_NAME="ESP32")
    esp.read_mac.return_value = MAC
    for name in ("detect_chip", "run_stub", "attach_flash", "erase_flash",
                 "write_flash", "reset_chip"):
        monkeypatch.setattr(cmds, name, Mock(return_value=esp))
    monkeypatch.setattr(runner, "install_logger", Mock())
    return esp


@pytest.fixture
def store(tmp_path):
    return StubFirmwareStore(tmp_path / "fake.bin")


@pytest.fixture
def plan(store):
    target = FirmwareTargetRegistry(Path(__file__).resolve().parents[1] / "firmware_targets").get("esp32")
    return build_flash_plan(target=target, firmware_store=store,
                            nvs_image=bytes(target.nvs_partition.size), erase_before_write=True)


def run_inline(worker, job_path):
    """Keep the real job file, events and worker state, bypass the subprocess."""
    results = []

    def emit(**event):
        if event["event"] == "result":
            results.append(event)
        else:
            worker._apply(event)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(runner, "emit", emit)
        rc = runner.run(json.loads(Path(job_path).read_text()))
    assert len(results) == 1
    worker._conclude(results[0], rc, "", False)


@pytest.fixture
def hub(tmp_path, store, plan, monkeypatch, device):
    path = str(tmp_path / "hub.db")
    run_migrations(path)
    run_seed(path)
    db = SQLiteManager(path)
    _provisioned_node(db)
    state = SimpleNamespace(firmware_store=store, flash_sessions=FlashSessionStore())
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    port = tmp_path / "mock-port"
    port.touch()
    monkeypatch.setattr(api, "_build_plan", lambda *args: plan)
    monkeypatch.setattr(FlashWorker, "start", FlashWorker.run)
    monkeypatch.setattr(FlashWorker, "_execute", run_inline)

    def start(**target):
        body = api.HubDirectRequest(port=str(port), board_profile_id="bp_devkit30",
                                    wifi_ssid="test", wifi_password="", **target)
        return api.start_hub_direct_flash(body, request, db)

    try:
        yield start, db.get_connection(), state.flash_sessions
    finally:
        db.close()


def assert_untouched():
    cmds.erase_flash.assert_not_called()
    cmds.write_flash.assert_not_called()
    cmds.reset_chip.assert_not_called()


def repair_intent(conn):
    assert conn.execute("SELECT COUNT(*) FROM node_recovery_state").fetchone()[0] == 0
    return conn.execute("SELECT reinstall_expected_at FROM nodes WHERE node_id=?", (NODE,)).fetchone()[0]


@pytest.mark.parametrize("target", [dict(node_id=NODE), dict(intent="reinstall", node_id=NODE)])
def test_request_session_worker_and_runner_bind_the_same_target(hub, device, target):
    start, conn, sessions = hub
    status = start(**target)
    assert status["status"] == "completed"
    assert status["intent"] == "reinstall"
    assert status["node_id"] == status["detected_node_id"] == NODE
    assert sessions.active_ports() == []
    assert repair_intent(conn) is not None
    device.read_mac.assert_called_once()
    cmds.erase_flash.assert_called_once_with(device)
    cmds.write_flash.assert_called_once()


@pytest.mark.parametrize("mac,chip,code", [
    pytest.param(OTHER, "ESP32", TARGET_IDENTITY_FAILED, id="wrong-node-same-chip"),
    pytest.param(None, "ESP32", TARGET_IDENTITY_FAILED, id="missing-mac"),
    pytest.param(MAC[1:], "ESP32", TARGET_IDENTITY_FAILED, id="short-mac"),
    pytest.param((256, *MAC[1:]), "ESP32", TARGET_IDENTITY_FAILED, id="invalid-octet"),
    pytest.param((255, *MAC[1:]), "ESP32", TARGET_IDENTITY_FAILED, id="multicast"),
    pytest.param(OSError("simulated read failure"), "ESP32", TARGET_IDENTITY_FAILED, id="unreadable"),
    pytest.param(MAC, "ESP8266", CHIP_MISMATCH, id="wrong-chip"),
    pytest.param(MAC, "ESP32-S3", CHIP_MISMATCH, id="wrong-chip-same-prefix"),
])
def test_unproven_repair_fails_before_erase_or_write(hub, device, mac, chip, code):
    start, conn, sessions = hub
    device.CHIP_NAME = chip
    if isinstance(mac, Exception):
        device.read_mac.side_effect = mac
    else:
        device.read_mac.return_value = mac
    status = start(intent="reinstall", node_id=NODE)
    assert_untouched()
    cmds.run_stub.assert_not_called()
    assert status["status"] == "failed" and status["reached_stage"] == "connecting"
    assert status["error"]["code"] == code
    assert not status["error"]["node_needs_reflash"]
    assert sessions.active_ports() == []
    assert repair_intent(conn) is None
    device._port.close.assert_called_once()


@pytest.mark.parametrize("target", [
    dict(intent="reinstall"), dict(intent="reinstall", node_id=None),
    dict(intent="install", node_id=NODE), dict(intent="unexpected"),
    dict(node_id=""), dict(node_id="xxxxx!"), dict(node_id="aaaaaa"),
])
def test_missing_invalid_or_unregistered_target_never_starts_a_session(hub, target):
    start, conn, sessions = hub
    with pytest.raises(HTTPException) as exc:
        start(**target)
    assert exc.value.status_code == 422
    assert exc.value.detail["error"] == TARGET_IDENTITY_FAILED
    assert not sessions.all_sessions()
    cmds.detect_chip.assert_not_called()
    assert_untouched()
    assert repair_intent(conn) is None


@pytest.mark.parametrize("phase", ["queued", "unknown"])
def test_a_stale_reinstall_form_cannot_ignore_unresolved_ota(hub, monkeypatch, phase):
    start, conn, sessions = hub
    pending = Mock(return_value={"state": phase})
    monkeypatch.setattr(api, "unresolved_operation", pending)
    with pytest.raises(HTTPException) as exc:
        start(node_id=NODE)
    pending.assert_called_once_with(conn, NODE)
    assert exc.value.detail["error"] == "ota_in_progress"
    assert not sessions.all_sessions()
    assert_untouched()


@pytest.mark.parametrize("field", ["intent", "expect_node_id"])
def test_incomplete_job_cannot_fall_back_to_first_install(device, plan, tmp_path, field):
    session = FlashSession("test", "mock", board_profile_id="bp_devkit30",
                           firmware_target="esp32", intent="reinstall", node_id=NODE)
    worker = FlashWorker(session, plan, FlashSessionStore())
    job = json.loads(Path(worker._stage(str(tmp_path))).read_text())
    assert job["intent"] == "reinstall" and job["expect_node_id"] == NODE
    del job[field]
    assert runner.run(job) != 0
    cmds.detect_chip.assert_not_called()
    assert_untouched()


@pytest.mark.parametrize("target", [{}, {"intent": "install"}])
def test_ordinary_install_does_not_require_a_target_or_mac(hub, device, target):
    start, conn, _ = hub
    device.read_mac.side_effect = OSError("unavailable")
    result = start(**target)
    assert result["intent"] == "install" and result["status"] == "completed"
    assert result["node_id"] is None and result["detected_node_id"] is None
    assert repair_intent(conn) is None
    cmds.erase_flash.assert_called_once_with(device)
    cmds.write_flash.assert_called_once()


@pytest.mark.parametrize("mac", [None, "5c:cf:7f:90:72:3d"])
def test_worker_cannot_report_success_on_an_unverified_reinstall(device, plan, mac):
    session = FlashSession("test", "mock", board_profile_id="bp_devkit30",
                           firmware_target="esp32", intent="reinstall", node_id=NODE)
    worker = FlashWorker(session, plan, FlashSessionStore())
    worker._apply({"event": "chip", "mac": mac, "chip": "ESP32"})
    worker._conclude({"ok": True}, 0, "", False)
    assert session.status == "failed" and session.failure.code == TARGET_IDENTITY_FAILED
    assert_untouched()
