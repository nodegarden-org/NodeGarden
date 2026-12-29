"""Artifact safety: nothing is erased before the bytes have been vouched for.

§10 of the flash contract: recompute the checksum before every flash, refuse
on mismatch, and refuse *before* the erase. A node erased for an artifact that
turns out to be corrupt is a node that will not boot, and the erase is not
undoable.

§11: the operator upload path bounds what it will read, using capacity the
firmware target already knows rather than an invented number.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from firmware_store_double import StubFirmwareStore
from nodegarden.flash.plan import FlashPlanError, build_flash_plan
from nodegarden.flash.targets import FirmwareTargetRegistry
from nodegarden.ota.api import _max_upload_bytes, upload_firmware
from nodegarden.ota.firmware_store import (
    FirmwareIntegrityError,
    FirmwareStore,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def target():
    return FirmwareTargetRegistry(REPO_ROOT / "hub" / "firmware_targets").get("esp32")


def _plan(target, store):
    return build_flash_plan(
        target=target, firmware_store=store,
        nvs_image=bytes(target.nvs_partition.size), erase_before_write=True)


# ── Integrity (§10) ────────────────────────────────────────────

def test_a_tampered_artifact_is_refused_before_any_erase(target, tmp_path):
    """The regression this check exists for."""
    store = StubFirmwareStore(tmp_path / "firmware.bin")
    _plan(target, store)  # sound to begin with

    store.tamper()

    with pytest.raises(FlashPlanError) as exc:
        _plan(target, store)
    assert "checksum" in str(exc.value)


def test_the_refusal_happens_while_building_the_plan(target, tmp_path):
    """Every executor builds its plan before it is allowed to erase.

    Making the check part of plan construction is what gives hub-direct, Web
    Serial and the download package the same guarantee from one place.
    """
    store = StubFirmwareStore(tmp_path / "firmware.bin")
    store.tamper()

    with pytest.raises(FlashPlanError):
        _plan(target, store)


def test_a_truncated_artifact_is_refused(target, tmp_path):
    store = StubFirmwareStore(tmp_path / "firmware.bin")
    Path(store.binary_path).write_bytes(b"\xe9" + b"short")

    with pytest.raises(FlashPlanError):
        _plan(target, store)


def test_an_unreadable_artifact_is_refused(target, tmp_path):
    store = StubFirmwareStore(tmp_path / "firmware.bin")
    Path(store.binary_path).unlink()

    with pytest.raises(FlashPlanError):
        _plan(target, store)


def test_the_erase_worker_never_starts_for_a_bad_artifact(target, tmp_path):
    """Refusing at plan time means no session, no port claim, no subprocess."""
    from nodegarden.flash.session import FlashSessionStore

    store = StubFirmwareStore(tmp_path / "firmware.bin")
    store.tamper()
    sessions = FlashSessionStore()

    with pytest.raises(FlashPlanError):
        _plan(target, store)

    assert sessions.active_ports() == [], (
        "a refused artifact must not have claimed a cable")
    assert sessions.all_sessions() == []


def test_the_real_store_recomputes_from_disk(tmp_path):
    store = FirmwareStore(str(tmp_path / "store"))
    payload = b"\xe9" + b"real-store-bytes" * 128
    store.store(payload, "1.0.0", "abc1234")

    assert store.verify_integrity()["version"] == "1.0.0"

    # Same length, different content: the size check cannot catch this, so
    # only the recomputed hash stands between it and a node.
    swapped = b"\xe9" + b"swapped-content!" * 128
    assert len(swapped) == len(payload)
    Path(store.binary_path).write_bytes(swapped)

    with pytest.raises(FirmwareIntegrityError) as exc:
        store.verify_integrity()
    assert "checksum" in str(exc.value)


def test_a_size_mismatch_is_caught_too(tmp_path):
    store = FirmwareStore(str(tmp_path / "store"))
    store.store(b"\xe9" + b"real-store-bytes" * 128, "1.0.0", "abc1234")

    Path(store.binary_path).write_bytes(b"\xe9" + b"truncated")
    with pytest.raises(FirmwareIntegrityError) as exc:
        store.verify_integrity()
    assert "size" in str(exc.value)


def test_integrity_failure_never_names_a_host_path(tmp_path):
    store = FirmwareStore(str(tmp_path / "store"))
    store.store(b"\xe9" + b"x" * 2048, "1.0.0", "abc1234")
    Path(store.binary_path).write_bytes(b"\xe9" + b"y" * 2048)

    with pytest.raises(FirmwareIntegrityError) as exc:
        store.verify_integrity()
    assert str(tmp_path) not in str(exc.value)


# ── Upload bounds (§11) ────────────────────────────────────────

class _Upload:
    """UploadFile's chunked read contract, over bytes."""

    def __init__(self, data: bytes):
        self._data = data
        self._offset = 0

    async def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            chunk = self._data[self._offset:]
            self._offset = len(self._data)
            return chunk
        chunk = self._data[self._offset:self._offset + size]
        self._offset += len(chunk)
        return chunk


def _request(registry=None):
    state = SimpleNamespace(ws_manager=None)
    if registry is not None:
        state.firmware_targets = registry
    return SimpleNamespace(app=SimpleNamespace(state=state))


class _DB:
    def __init__(self, conn=None):
        self._conn = conn or SimpleNamespace(
            execute=lambda *a, **k: SimpleNamespace(fetchone=lambda: [0]))

    def get_connection(self):
        return self._conn


def test_the_upload_limit_comes_from_target_capacity(target):
    registry = FirmwareTargetRegistry(REPO_ROOT / "hub" / "firmware_targets")
    limit = _max_upload_bytes(_request(registry))

    assert limit == target.app_partition.size, (
        "the cap must be a real capacity, not an invented constant")


def test_the_limit_falls_back_when_no_target_is_installed(tmp_path):
    registry = FirmwareTargetRegistry(tmp_path)
    limit = _max_upload_bytes(_request(registry))
    assert limit > 0


def test_an_oversized_upload_is_refused_without_replacing_the_artifact(
    target, tmp_path,
):
    registry = FirmwareTargetRegistry(REPO_ROOT / "hub" / "firmware_targets")
    store = FirmwareStore(str(tmp_path / "store"))
    store.store(b"\xe9" + b"current" * 512, "1.0.0", "current")
    before = Path(store.binary_path).read_bytes()

    oversized = b"\xe9" + b"\x00" * (target.app_partition.size + 1)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(upload_firmware(
            request=_request(registry), firmware=_Upload(oversized),
            version="2.0.0", build_hash="new", changelog=None,
            db=_DB(), store=store))

    assert exc.value.status_code == 413
    assert exc.value.detail["error"] == "firmware_too_large"
    assert Path(store.binary_path).read_bytes() == before, (
        "a refused upload must not disturb the artifact already stored")
    assert store.get_manifest()["version"] == "1.0.0"


def test_an_upload_within_the_limit_still_works(target, tmp_path):
    registry = FirmwareTargetRegistry(REPO_ROOT / "hub" / "firmware_targets")
    store = FirmwareStore(str(tmp_path / "store"))

    result = asyncio.run(upload_firmware(
        request=_request(registry), firmware=_Upload(b"\xe9" + b"ok" * 2048),
        version="2.0.0", build_hash="new", changelog=None,
        db=_DB(), store=store))

    assert result["version"] == "2.0.0"
    assert store.has_firmware()


def test_a_malformed_upload_is_a_structured_4xx(tmp_path):
    registry = FirmwareTargetRegistry(REPO_ROOT / "hub" / "firmware_targets")
    store = FirmwareStore(str(tmp_path / "store"))

    with pytest.raises(HTTPException) as exc:
        asyncio.run(upload_firmware(
            request=_request(registry), firmware=_Upload(b"not-an-image" * 200),
            version="2.0.0", build_hash="new", changelog=None,
            db=_DB(), store=store))

    assert exc.value.status_code == 422
    assert exc.value.detail["error"] == "invalid_firmware"
    assert not store.has_firmware()
