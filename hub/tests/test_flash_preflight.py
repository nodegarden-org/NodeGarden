"""Exact verified bytes and a complete preflight on every flash path (issue
#48, Codex R4b F1).

Reproductions of the R4b review, each through the production code:

* the application route verified its artifact, closed the descriptor and
  returned a FileResponse that reopened the path: a file replaced in between
  was served (HTTP 200) under the immutable, digest-bound URL;
* the offline package's flash.py checked only that files exist, so a one-byte
  otadata file and the equal-length historical UNDEFINED seed were erased
  over and written;
* the hub-direct runner erased, then handed esptool a staged file truncated
  after staging.

Every negative case must make zero destructive calls: the package flasher's
esptool invocations are recorded by a stand-in for subprocess.run, the
hub-direct runner's by stand-ins for esptool's own calls (detect_chip,
erase_flash, write_flash, ...). Nothing here opens a serial port.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import runpy
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import nodegarden.flash.esptool_runner as runner
from nodegarden.flash.api import get_firmware, get_target_artifact
from nodegarden.flash.executor import FlashWorker
from nodegarden.flash.package import build_download_package
from nodegarden.flash.plan import build_flash_plan
from nodegarden.flash.session import FlashSession, FlashSessionStore
from nodegarden.flash.targets import ROLE_OTA_DATA, FirmwareTargetRegistry
from nodegarden.ota.firmware_store import FirmwareStore
from firmware_store_double import StubFirmwareStore
from test_ota_artifact_store import FW_A, FW_B, SHA_A

TESTS_DIR = Path(__file__).resolve().parent
TARGETS = TESTS_DIR.parent / "firmware_targets"
HISTORICAL_SEED = (TESTS_DIR / "fixtures/otadata/boot_app0-seq1-undefined.bin").read_bytes()


@pytest.fixture
def target():
    return FirmwareTargetRegistry(TARGETS).get("esp32")


@pytest.fixture
def plan(target, tmp_path):
    return build_flash_plan(target=target, firmware_store=StubFirmwareStore(tmp_path / "firmware.bin"),
                            nvs_image=bytes(target.nvs_partition.size), erase_before_write=True)


# ── the application route serves the bytes it verified ─────────────────────

def _asgi_body(response) -> tuple[int, dict, bytes]:
    messages = []

    async def send(message):
        messages.append(message)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {"type": "http", "method": "GET", "headers": [], "asgi": {"spec_version": "2.4"}}
    asyncio.run(response(scope, receive, send))
    headers = {k.decode(): v.decode() for k, v in messages[0]["headers"]}
    return messages[0]["status"], headers, b"".join(m.get("body", b"") for m in messages[1:])


def _replacing_store(tmp_path):
    """A real FirmwareStore whose artifact file is replaced (same path, other
    bytes) immediately after the store verified and opened it: the R4b
    window between verification and serving."""
    store = FirmwareStore(str(tmp_path / "store"))
    store.store(FW_A, "1.0.0", "build-a")
    path = Path(store.get_artifact(SHA_A).binary_path)
    original = store.open_artifact

    def open_then_replace(sha256):
        opened = original(sha256)
        replacement = path.with_suffix(".r4c-test")
        replacement.write_bytes(FW_B)
        replacement.replace(path)  # what any later open of the path now reads
        return opened

    store.open_artifact = open_then_replace
    return store, path


def _served(route, *args):
    """The route's response, as the ASGI server sends it; a refusal is an
    assertion failure here (the verified bytes must be served)."""
    from fastapi import HTTPException
    try:
        response = route(*args)
    except HTTPException as exc:
        pytest.fail(f"refused with {exc.status_code} ({exc.detail}): the verified bytes were not served")
    return _asgi_body(response)


def _request(store, **query):
    return SimpleNamespace(query_params=query, app=SimpleNamespace(state=SimpleNamespace(
        firmware_store=store, firmware_targets=FirmwareTargetRegistry(TARGETS))))


def test_the_digest_bound_application_url_serves_exactly_the_verified_bytes(tmp_path):
    store, path = _replacing_store(tmp_path)
    status, headers, body = _served(get_target_artifact, "esp32", "application", _request(store, sha256=SHA_A))
    assert path.read_bytes() == FW_B, "the file was replaced after verification"
    assert status == 200
    assert hashlib.sha256(body).hexdigest() == SHA_A and body == FW_A
    assert headers["etag"] == f'"{SHA_A}"' and "immutable" in headers["cache-control"]


def test_the_current_application_and_the_download_alias_serve_the_verified_bytes(tmp_path):
    store, _ = _replacing_store(tmp_path)
    _, _, current = _served(get_target_artifact, "esp32", "application", _request(store))
    store2, _ = _replacing_store(tmp_path / "second")
    _, _, alias = _served(get_firmware, _request(store2))
    assert current == FW_A and alias == FW_A


def test_an_application_that_no_longer_matches_is_refused_not_served(tmp_path):
    from fastapi import HTTPException
    store = FirmwareStore(str(tmp_path / "store"))
    store.store(FW_A, "1.0.0", "build-a")
    path = Path(store.get_artifact(SHA_A).binary_path)
    damaged = path.with_suffix(".r4c-test")
    damaged.write_bytes(FW_B[:len(FW_A)])  # the stored artifact's bytes no longer match it
    damaged.replace(path)
    with pytest.raises(HTTPException) as exc:
        get_target_artifact("esp32", "application", _request(store, sha256=SHA_A))
    assert exc.value.status_code == 500


# ── the offline package's flasher ──────────────────────────────────────────

def _unpacked(plan, tmp_path) -> Path:
    root = tmp_path / "package"
    with zipfile.ZipFile(io.BytesIO(build_download_package(plan, board_profile_id="bp_devkit30"))) as zf:
        zf.extractall(root)
    return root


def _run_flasher(root: Path, monkeypatch, on_erase=None) -> tuple[list, str | None]:
    """flash.py as a person runs it, esptool recorded instead of executed."""
    calls = []

    def recorder(argv, check=False, **kwargs):
        if "erase_flash" in argv:
            calls.append(("erase",))
            if on_erase is not None:
                on_erase()
        elif "write_flash" in argv:
            pairs = argv[argv.index("--flash_size") + 2:]
            calls.append(("write", [(int(pairs[i], 16), Path(pairs[i + 1]).read_bytes(),
                                     str(Path(pairs[i + 1]).parent)) for i in range(0, len(pairs), 2)]))
        else:
            calls.append(("other", argv))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", recorder)
    monkeypatch.setattr(sys, "argv", ["flash.py", "--port", "/dev/null-test"])
    try:
        runpy.run_path(str(root / "flash.py"), run_name="__main__")
    except SystemExit as exc:
        return calls, str(exc.code)
    return calls, None


def _expected(plan) -> dict[int, bytes]:
    return {s.offset: s.read() for s in plan.steps}


def test_an_intact_package_writes_exactly_the_verified_bytes(plan, tmp_path, monkeypatch):
    root = _unpacked(plan, tmp_path)

    def replace_otadata_after_verification():
        (root / "ota_data_initial.bin").write_bytes(HISTORICAL_SEED)

    calls, refused = _run_flasher(root, monkeypatch, on_erase=replace_otadata_after_verification)
    assert refused is None
    assert [c[0] for c in calls] == ["erase", "write"]
    written = {offset: data for offset, data, _ in calls[1][1]}
    assert written == _expected(plan), "the verified bytes, not the package file replaced after the check"
    staging = {d for _, _, d in calls[1][1]}
    assert len(staging) == 1 and Path(staging.pop()) != root and not any(
        Path(d).exists() for _, _, d in calls[1][1]), "a private staging copy, removed afterwards"


@pytest.mark.parametrize("damage, expect", [
    (lambda r: (r / "ota_data_initial.bin").unlink(), "Missing: ota_data_initial.bin"),
    (lambda r: (r / "ota_data_initial.bin").write_bytes(b"\xff"), "is 1 bytes, the plan says 8192"),
    (lambda r: (r / "ota_data_initial.bin").write_bytes(HISTORICAL_SEED), "does not match the plan's checksum"),
    (lambda r: (r / "firmware.bin").write_bytes(b"\xe9" + (r / "firmware.bin").read_bytes()[1:-1] + b"\0"),
     "firmware.bin does not match"),
    (lambda r: (r / "bootloader.bin").write_bytes((r / "bootloader.bin").read_bytes()[:-1]), "bootloader.bin is"),
    (lambda r: (r / "nvs.bin").write_bytes(b"\xff" * 100), "nvs.bin is 100 bytes"),
], ids=["missing", "truncated-otadata", "historical-seed-equal-length", "tampered-application",
        "truncated-bootloader", "short-nvs"])
def test_a_damaged_package_is_refused_before_any_esptool_call(plan, tmp_path, monkeypatch, damage, expect):
    root = _unpacked(plan, tmp_path)
    damage(root)
    calls, refused = _run_flasher(root, monkeypatch)
    assert calls == [], "zero destructive calls"
    assert refused is not None and expect in refused


@pytest.mark.parametrize("edit", ["drop_otadata", "duplicate_bootloader", "unknown_role", "no_checksum"])
def test_an_incomplete_package_plan_is_refused_before_any_esptool_call(plan, tmp_path, monkeypatch, edit):
    root = _unpacked(plan, tmp_path)
    path = root / "flash-plan.json"
    doc = json.loads(path.read_text())
    if edit == "drop_otadata":
        doc["steps"] = [s for s in doc["steps"] if s["role"] != ROLE_OTA_DATA]
    elif edit == "duplicate_bootloader":
        doc["steps"].append(dict(next(s for s in doc["steps"] if s["role"] == "bootloader")))
    elif edit == "unknown_role":
        next(s for s in doc["steps"] if s["role"] == ROLE_OTA_DATA)["role"] = "extra"
    else:
        next(s for s in doc["steps"] if s["role"] == ROLE_OTA_DATA)["sha256"] = None
    path.write_text(json.dumps(doc))
    calls, refused = _run_flasher(root, monkeypatch)
    assert calls == [] and refused is not None


# ── the hub-direct runner ──────────────────────────────────────────────────

@pytest.fixture
def device(monkeypatch):
    """esptool's device calls, recorded; the logger left alone."""
    import esptool.cmds as cmds

    class Calls(list):
        on_erase = None

    calls = Calls()
    esp = SimpleNamespace(CHIP_NAME="ESP32", read_mac=lambda: b"\x24\x0a\xc4\x00\x00\x01",
                          change_baud=lambda baud: None, _port=SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(cmds, "detect_chip", lambda **kw: calls.append(("connect",)) or esp)
    monkeypatch.setattr(cmds, "run_stub", lambda e: e)
    monkeypatch.setattr(cmds, "attach_flash", lambda e: None)
    monkeypatch.setattr(cmds, "erase_flash", lambda e: calls.append(("erase",)) or (calls.on_erase and calls.on_erase()))
    monkeypatch.setattr(cmds, "write_flash", lambda e, addr_data, **kw: calls.append(("write", list(addr_data))))
    monkeypatch.setattr(cmds, "reset_chip", lambda e, mode: None)
    monkeypatch.setattr(runner, "install_logger", lambda state: False)
    return calls


def _job(plan, tmp_path) -> dict:
    worker = FlashWorker(FlashSession(session_id="fs_r4c", port="/dev/null-test", board_profile_id="bp_devkit30",
                                      firmware_target="esp32"), plan, FlashSessionStore())
    work = tmp_path / "stage"
    work.mkdir()
    return json.loads(Path(worker._stage(str(work))).read_text())


def _result(capsys) -> dict:
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    return events[-1]


def test_the_direct_job_carries_the_plan_sizes_and_digests(plan, tmp_path):
    job = _job(plan, tmp_path)
    expected = {s.offset: s.read() for s in plan.steps}
    for s in job["steps"]:
        data = expected[s["offset"]]
        assert s["size"] == len(data) and s["sha256"] == hashlib.sha256(data).hexdigest()


def test_the_direct_runner_writes_exactly_the_verified_bytes(plan, tmp_path, device, capsys):
    job = _job(plan, tmp_path)
    staged = next(s["path"] for s in job["steps"] if s["role"] == ROLE_OTA_DATA)
    device.on_erase = lambda: Path(staged).write_bytes(HISTORICAL_SEED)  # replaced after the check
    assert runner.run(job) == 0
    assert [c[0] for c in device] == ["connect", "erase", "write"]
    written = dict(device[2][1])
    assert all(isinstance(v, bytes) for v in written.values())
    assert written == {s.offset: s.read() for s in plan.steps}
    assert _result(capsys)["ok"] is True


@pytest.mark.parametrize("damage", ["truncate", "historical_seed", "missing", "nvs_altered"])
def test_a_damaged_staged_artifact_is_refused_before_the_device_is_contacted(
        plan, tmp_path, device, capsys, damage):
    job = _job(plan, tmp_path)
    by_role = {s["role"]: Path(s["path"]) for s in job["steps"]}
    if damage == "truncate":
        by_role[ROLE_OTA_DATA].write_bytes(b"\xff")
    elif damage == "historical_seed":
        by_role[ROLE_OTA_DATA].write_bytes(HISTORICAL_SEED)
    elif damage == "missing":
        os.unlink(by_role["partition_table"])
    else:
        data = bytearray(by_role["nvs"].read_bytes())
        data[0] ^= 1
        by_role["nvs"].write_bytes(bytes(data))
    assert runner.run(job) == 4
    assert device == [], "zero device calls: no connect, no erase, no write"
    result = _result(capsys)
    assert result["ok"] is False and result["code"] == "artifact_integrity_failed"
    assert result["erase_completed"] is False and "Nothing was erased" in result["error"]
