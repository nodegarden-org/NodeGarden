"""Firmware artifact realtime boundary."""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.ota.api import upload_firmware
from nodegarden.ota.firmware_store import FirmwareStore


class RecordingWebSockets:
    def __init__(self):
        self.calls = []

    def broadcast_sync(self, channel, event, payload):
        self.calls.append((channel, event, payload))


class FailingFirmwareStore:
    def store(self, *_args, **_kwargs):
        raise OSError("artifact write failed")


def _db(tmp_path) -> SQLiteManager:
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    return SQLiteManager(path)


def _request(ws):
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(ws_manager=ws))
    )


class MemoryUpload:
    """Stands in for UploadFile, including its chunked read contract.

    The upload path reads in bounded chunks rather than swallowing the whole
    body, so the double has to honour a size argument and signal the end of
    the stream — a read() that always returned everything would loop forever.
    """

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


def _upload(data: bytes) -> MemoryUpload:
    return MemoryUpload(data)


def _valid_image(fill: int = 0) -> bytes:
    return bytes([0xE9]) + bytes([fill]) * 2048


def test_successful_firmware_replacement_emits_one_canonical_change_event(
    tmp_path,
):
    db = _db(tmp_path)
    store = FirmwareStore(str(tmp_path / "firmware"))
    store.store(_valid_image(), "1.0.0", "build-old")
    ws = RecordingWebSockets()

    result = asyncio.run(upload_firmware(
        request=_request(ws),
        firmware=_upload(_valid_image(1)),
        version="2.0.0",
        build_hash="build-new",
        changelog="Replacement",
        db=db,
        store=store,
    ))

    assert result["previous_version"] == "1.0.0"
    assert ws.calls == [
        (
            "nodes",
            "firmware_artifact_changed",
            {"version": "2.0.0", "build_hash": "build-new"},
        )
    ]


def test_invalid_firmware_emits_no_artifact_change_event(tmp_path):
    ws = RecordingWebSockets()

    with pytest.raises(HTTPException) as error:
        asyncio.run(upload_firmware(
            request=_request(ws),
            firmware=_upload(b"not firmware"),
            version="2.0.0",
            build_hash="build-new",
            changelog=None,
            db=_db(tmp_path),
            store=FirmwareStore(str(tmp_path / "firmware")),
        ))

    assert error.value.status_code == 422
    assert ws.calls == []


def test_failed_firmware_write_emits_no_artifact_change_event(tmp_path):
    ws = RecordingWebSockets()

    with pytest.raises(OSError, match="artifact write failed"):
        asyncio.run(upload_firmware(
            request=_request(ws),
            firmware=_upload(_valid_image()),
            version="2.0.0",
            build_hash="build-new",
            changelog=None,
            db=_db(tmp_path),
            store=FailingFirmwareStore(),
        ))

    assert ws.calls == []
