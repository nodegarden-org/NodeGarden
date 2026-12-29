"""H3-A second review: one regression test per reproduced commit blocker.

B1 directory-entry durability on reuse, B2 an undecodable current manifest
at startup, B3 release seeding against a damaged store, B4 the shape of the
OTA status response. Each ``test_b*`` failed on the store before this
correction (see the report); the ``guard`` tests pin behaviour the fixes must
not break and passed before as after.

Real temporary Linux files throughout; faults are injected at the ``os``
calls the store makes. Startup runs the real application lifespan with every
external service stubbed and a bundled release under the test's control.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from nodegarden.flash import release as release_mod
from nodegarden.ota import firmware_store as fwstore
from nodegarden.ota.firmware_store import (
    FirmwareIntegrityError,
    FirmwarePublicationUncertain,
    FirmwareStore,
)

from test_firmware_release_seeding import APP, _release
from test_ota_artifact_store import (  # noqa: F401  (fixtures are used by name)
    FW_A,
    FW_B,
    FW_C,
    SHA_A,
    _RouteClient,
    _fail_fsync_of,
    _make_writable,
    _record_durability,
    _run_lifespan,
    _snapshot,
    _write_generation,
    base,
    store,
)
from test_ota_artifact_store_remediation import _generation_dir, _rewrite_manifest

SHA_APP = fwstore.hashlib.sha256(APP).hexdigest()

_FIRMWARE_FIELDS = {
    "version": (str,),
    "build_hash": (str,),
    "sha256": (str,),
    "file_size": (int, type(None)),
    "uploaded_at": (str, type(None)),
    "changelog": (str, type(None)),
}


def _start_hub(monkeypatch, base, release_root):
    """The real lifespan, seeding from a bundled release this test wrote."""
    main = pytest.importorskip("nodegarden.main")
    monkeypatch.setattr(main, "seed_firmware_store", functools.partial(
        release_mod.seed_firmware_store, root=release_root))
    calls, app = _run_lifespan(monkeypatch, base)
    return calls, app.state.firmware_store


def _current_manifest(st) -> Path:
    return _generation_dir(st._base_path, st.current().generation) / "manifest.json"


# ── B1: a directory's existence is not its durability ──────────

@pytest.mark.parametrize("depth", ["root", "ancestor"])
def test_b1_an_existing_directory_is_reconfirmed_after_a_failed_creation(
        tmp_path, monkeypatch, depth):
    """The store root was created, but the fsync naming it in its parent
    failed. A restarted store finds the directory and must not take that for
    a durable name: while the fault persists, nothing is published."""
    if depth == "root":
        base, failing = tmp_path / "firmware", tmp_path
    else:                       # a missing ancestor the store created itself
        base, failing = tmp_path / "a" / "b" / "firmware", tmp_path / "a"
    _fail_fsync_of(monkeypatch, failing)
    with pytest.raises(OSError):
        FirmwareStore(str(base)).store(FW_A, "1.0.0", "build-a")
    assert (base if depth == "root" else base.parent).is_dir()

    restarted = FirmwareStore(str(base))
    with pytest.raises(OSError) as raised:
        restarted.store(FW_A, "1.0.0", "build-a")
    assert not isinstance(raised.value, FirmwarePublicationUncertain)
    monkeypatch.undo()
    assert restarted.current() is None
    assert not (base / "current.json").exists()


def test_b1_publication_recovers_once_the_parent_can_be_synced(tmp_path, monkeypatch):
    base = tmp_path / "firmware"
    _fail_fsync_of(monkeypatch, tmp_path)
    with pytest.raises(OSError):
        FirmwareStore(str(base)).store(FW_A, "1.0.0", "build-a")
    monkeypatch.undo()

    restarted = FirmwareStore(str(base))
    events = _record_durability(monkeypatch, tmp_path)
    manifest = restarted.store(FW_A, "1.0.0", "build-a")
    monkeypatch.undo()
    assert manifest["sha256"] == SHA_A
    assert restarted.current().sha256 == SHA_A
    # The root's own name is confirmed — in its parent, not by a sync of the
    # root itself — before the pointer that makes anything current moves.
    parent_sync = events.index(("fsync", os.path.realpath(tmp_path), None))
    switch = next(i for i, e in enumerate(events)
                  if e[0] == "rename" and e[2].endswith("current.json"))
    assert parent_sync < switch


def test_b1_reuse_reconfirms_the_root_entry_on_every_publication(tmp_path, monkeypatch):
    """Reuse, not only creation: a later publication of an artifact that is
    already stored still refuses while the root's name cannot be confirmed."""
    base = tmp_path / "firmware"
    st = FirmwareStore(str(base))
    st.store(FW_A, "1.0.0", "build-a")
    st.store(FW_B, "2.0.0", "build-b")
    before = _snapshot(base)
    _fail_fsync_of(monkeypatch, tmp_path)
    with pytest.raises(OSError) as raised:
        FirmwareStore(str(base)).store(FW_A, "1.0.0", "build-a")     # reuses A
    monkeypatch.undo()
    assert not isinstance(raised.value, FirmwarePublicationUncertain)
    assert st.current().version == "2.0.0"
    assert _snapshot(base) == before


def test_b1_guard_a_child_of_the_root_is_confirmed_by_the_root_sync(tmp_path, monkeypatch):
    """Guard. ``generations/`` and ``artifacts/`` are entries in the root,
    which every publication fsyncs after naming anything in it: a child left
    unconfirmed by a failed creation is never reported as durable."""
    base = tmp_path / "firmware"
    _fail_fsync_of(monkeypatch, base)
    with pytest.raises(OSError):
        FirmwareStore(str(base)).store(FW_A, "1.0.0", "build-a")
    assert (base / "artifacts").is_dir()
    with pytest.raises(OSError) as raised:
        FirmwareStore(str(base)).store(FW_A, "1.0.0", "build-a")
    monkeypatch.undo()
    # Either refused outright or reported uncertain — never a plain success.
    assert isinstance(raised.value, OSError)
    assert FirmwareStore(str(base)).store(FW_B, "2.0.0", "build-b")["sha256"]


# ── B2: undecodable current metadata at startup ────────────────

@pytest.mark.parametrize("target", ["manifest", "pointer"])
def test_b2_invalid_utf8_in_current_metadata_does_not_abort_startup(
        base, tmp_path, monkeypatch, target):
    release_root = tmp_path / "targets"
    _release(release_root)
    st = FirmwareStore(str(base))
    st.store(FW_A, "1.0.0", "build-a")
    path = _current_manifest(st) if target == "manifest" else base / "current.json"
    _make_writable(path)
    path.write_bytes(path.read_bytes().replace(b"1.0.0", b"1.0.0\xff")
                     if target == "manifest" else b'{"generation": "\xff"}')
    before = _snapshot(base)

    calls, started = _start_hub(monkeypatch, base, release_root)
    assert calls[-1] == "ready"                     # the rest of the hub runs
    # Published but unusable: nothing current, nothing reseeded over it.
    assert started.current() is None
    assert started.has_firmware()
    assert started.describe_current() == {"state": "unavailable", "firmware": None}
    assert _snapshot(base) == before
    with pytest.raises(FirmwareIntegrityError):     # fail-closed, explicitly
        started.open_current()
    with pytest.raises(FirmwareIntegrityError):
        started.verify_integrity()
    if target == "manifest":
        report = started.migration_report()
        assert report["state"] == "failed"
        assert any("cannot be interpreted" in c["reason"] for c in report["conflicts"])


def test_b2_every_metadata_reader_survives_invalid_utf8(store, base):
    store.store(FW_A, "1.0.0", "build-a")
    artifact_manifest = base / "artifacts" / SHA_A / "manifest.json"
    for path in (_current_manifest(store), artifact_manifest):
        _make_writable(path)
        path.write_bytes(b'{"version": "\xff"}')
    assert store.current() is None
    assert store.get_manifest() is None
    assert store.get_artifact(SHA_A) is None
    assert store.list_artifacts() == []
    with pytest.raises(fwstore.FirmwareManifestError):
        store.get_manifest_strict()
    store.migrate()
    assert store.migration_report()["state"] == "failed"


# ── B3: release seeding against a damaged store ────────────────

def _orphan_release_artifact(base):
    """The release's artifact on disk with nothing pointing at it — a first
    publication interrupted between binding and the pointer switch."""
    FirmwareStore(str(base)).store(APP, "0.1.0", "abc1234")
    (base / "current.json").unlink()
    shutil.rmtree(base / "generations")


def test_b3_seeding_refuses_a_damaged_artifact_without_aborting_startup(
        base, tmp_path, monkeypatch, caplog):
    release_root = tmp_path / "targets"
    _release(release_root)
    _orphan_release_artifact(base)
    damaged = base / "artifacts" / SHA_APP / "firmware.bin"
    _make_writable(damaged)
    damaged.write_bytes(APP[:-1] + b"\x00")
    before = _snapshot(base)

    with caplog.at_level(logging.ERROR, logger=release_mod.__name__):
        calls, started = _start_hub(monkeypatch, base, release_root)
    assert calls[-1] == "ready"
    assert started.current() is None
    assert _snapshot(base) == before                # the evidence is untouched
    assert any("seed" in r.getMessage().lower() for r in caplog.records)

    # Repaired (the operator restores the bytes): the next start seeds.
    damaged.write_bytes(APP)
    monkeypatch.undo()
    calls, started = _start_hub(monkeypatch, base, release_root)
    assert calls[-1] == "ready"
    assert started.current().sha256 == SHA_APP
    assert started.describe_current()["state"] == "available"


@pytest.mark.parametrize("current_is_release", [False, True])
def test_b3_seeding_never_replaces_a_damaged_current_firmware(
        base, tmp_path, monkeypatch, current_is_release):
    """A current firmware whose bytes are gone is still the firmware this hub
    holds: the bundled release only ever seeds an *empty* store. Whether the
    release is another firmware or the damaged one itself, startup goes on
    and nothing on disk is replaced."""
    release_root = tmp_path / "targets"
    _release(release_root)
    st = FirmwareStore(str(base))
    if current_is_release:
        st.store(APP, "0.1.0", "abc1234")
        artifact = base / "artifacts" / SHA_APP / "firmware.bin"
        _make_writable(artifact)
        artifact.write_bytes(APP[:-1] + b"\x00")
    else:
        st.store(FW_A, "1.0.0", "build-a")
    gen_binary = _current_manifest(st).with_name("firmware.bin")
    pointer = (base / "current.json").read_bytes()
    kept = gen_binary.read_bytes()
    gen_binary.unlink()
    before = _snapshot(base)

    calls, started = _start_hub(monkeypatch, base, release_root)
    assert calls[-1] == "ready"
    assert (base / "current.json").read_bytes() == pointer
    assert _snapshot(base) == before
    assert started.describe_current() == {"state": "unavailable", "firmware": None}

    # Repaired: the same firmware is current again, still not reseeded.
    gen_binary.write_bytes(kept)
    monkeypatch.undo()
    calls, started = _start_hub(monkeypatch, base, release_root)
    assert (base / "current.json").read_bytes() == pointer
    assert started.current().sha256 == fwstore.hashlib.sha256(kept).hexdigest()


def test_b3_guard_seeding_reports_a_closed_store_and_keeps_it(base, tmp_path, monkeypatch):
    """Guard. A store whose scan failed refuses publication; seeding reports
    it and startup continues (this path was already caught as OSError)."""
    release_root = tmp_path / "targets"
    _release(release_root)
    gen = _write_generation(base, FW_C, "3.0.0", "build-c")
    _rewrite_manifest(_generation_dir(base, gen) / "manifest.json", version=7)
    before = _snapshot(base)
    calls, started = _start_hub(monkeypatch, base, release_root)
    assert calls[-1] == "ready"
    assert started.migration_report()["state"] == "failed"
    assert _snapshot(base) == before


# ── B4: GET /api/ota is well formed whatever the metadata ──────

class _StatusDB:
    def __init__(self):
        self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript("""
            CREATE TABLE nodes (node_id TEXT PRIMARY KEY, name TEXT,
                provisioning_state TEXT, removed_at TEXT, registration_generation TEXT);
            CREATE TABLE node_runtime_state (node_id TEXT PRIMARY KEY,
                fw_version TEXT, fw_build_hash TEXT, connectivity_status TEXT,
                power_policy TEXT, battery_percent INTEGER, generation_id TEXT);
            CREATE TABLE node_commands (command_id TEXT, node_id TEXT,
                cmd_type TEXT, delivery_status TEXT, created_at TEXT);
            -- Migration 018: the status projects pending_ota from here.
            CREATE TABLE ota_operations (operation_id TEXT PRIMARY KEY,
                node_id TEXT, command_id TEXT, state TEXT, created_at TEXT);
            CREATE TABLE ota_operation_events (event_id INTEGER PRIMARY KEY,
                operation_id TEXT, seq INTEGER);
            -- Migration 019: the status projects session, fence, recovery.
            CREATE TABLE ota_node_authority (node_id TEXT PRIMARY KEY,
                live_session_id INTEGER, fence TEXT);
            CREATE TABLE node_sessions (session_id INTEGER PRIMARY KEY,
                state TEXT, snapshot_json TEXT);
            INSERT INTO nodes VALUES ('n1', 'Node 1', 'provisioned', NULL, 'g1');
            INSERT INTO node_runtime_state
                VALUES ('n1', '1.0.0', 'build-a', 'online', 'always_on', 80, 'g1');
        """)

    def get_connection(self):
        return self._conn


@pytest.fixture
def status_client(store):
    fastapi = pytest.importorskip("fastapi", reason="route tests need FastAPI")
    pytest.importorskip("uvicorn", reason="route tests need Uvicorn")
    from nodegarden.api.deps import get_db
    from nodegarden.ota.api import router

    app = fastapi.FastAPI()
    app.include_router(router)
    app.state.firmware_store = store
    db = _StatusDB()
    app.dependency_overrides[get_db] = lambda: db
    http = _RouteClient(app)
    try:
        yield http, store
    finally:
        http.close()


def _status(http) -> dict:
    r = http.get("/api/ota")
    assert r.status_code == 200, r.content[:300]
    body = r.json()
    assert body["current_firmware_state"] in ("available", "absent", "unavailable")
    firmware = body["current_firmware"]
    assert (body["current_firmware_state"] == "available") == (firmware is not None)
    if firmware is not None:
        assert set(firmware) == set(_FIRMWARE_FIELDS)
        for field, types in _FIRMWARE_FIELDS.items():
            assert type(firmware[field]) in types, (field, firmware[field])
    # Node status is reported whatever the firmware metadata.
    node = body["nodes"][0]
    assert (node["node_id"], node["fw_version"], node["fw_build_hash"]) == (
        "n1", "1.0.0", "build-a")
    assert node["connectivity_status"] == "online"
    return body


def _corrupt(path: Path, defect: str) -> None:
    if defect == "invalid_utf8":
        _make_writable(path)
        path.write_bytes(path.read_bytes().replace(b"1.0.0", b"1.0.0\xff"))
        return
    manifest = json.loads(path.read_text())
    if defect.startswith("missing_"):
        del manifest[defect[len("missing_"):]]
    elif defect == "list_version":
        manifest["version"] = ["1.0.0"]
    elif defect == "int_build_hash":
        manifest["build_hash"] = 7
    else:
        raise AssertionError(defect)
    _make_writable(path)
    path.write_text(json.dumps(manifest))


@pytest.mark.parametrize("defect", [
    "missing_version", "list_version", "int_build_hash", "invalid_utf8",
])
def test_b4_status_withholds_current_metadata_nobody_can_interpret(status_client, defect):
    http, st = status_client
    st.store(FW_A, "1.0.0", "build-a")
    manifest = _current_manifest(st)
    original = manifest.read_bytes()
    _corrupt(manifest, defect)

    for rescanned in (False, True):          # before and after the scan sees it
        body = _status(http)
        assert body["current_firmware"] is None
        assert body["current_firmware_state"] == "unavailable"
        assert body["nodes"][0]["is_current"] is False
        if rescanned:
            assert body["artifact_store"]["state"] == "failed"
        st.migrate()

    # Repaired and rescanned: reported again, and the node is current again.
    manifest.write_bytes(original)
    st.migrate()
    body = _status(http)
    assert body["current_firmware_state"] == "available"
    assert body["current_firmware"]["version"] == "1.0.0"
    assert body["nodes"][0]["is_current"] is True


@pytest.mark.parametrize("field", ["file_size", "uploaded_at", "changelog"])
def test_b4_status_accepts_a_record_without_an_optional_field(status_client, field):
    """The record contract makes these optional (historical manifests may
    lack them): reported as null, not a crash and not a withheld firmware."""
    http, st = status_client
    st.store(FW_A, "1.0.0", "build-a")
    _corrupt(_current_manifest(st), f"missing_{field}")
    st.migrate()
    body = _status(http)
    assert body["artifact_store"]["state"] == "ok"
    assert body["current_firmware_state"] == "available"
    assert body["current_firmware"][field] is None
    assert body["current_firmware"]["sha256"] == SHA_A
    assert body["nodes"][0]["is_current"] is True


def test_b4_status_withholds_a_valid_current_after_a_failed_scan(status_client, base):
    """The current record is fine, but an unrelated one is not: the store has
    not established which firmware is uncontested, so none is reported."""
    http, st = status_client
    st.store(FW_A, "1.0.0", "build-a")
    gen = _write_generation(base, FW_C, "3.0.0", "build-c")
    bad = _generation_dir(base, gen) / "manifest.json"
    _rewrite_manifest(bad, changelog=["x"])
    st.migrate()
    body = _status(http)
    assert body["artifact_store"]["state"] == "failed"
    assert body["current_firmware"] is None
    assert body["current_firmware_state"] == "unavailable"

    _rewrite_manifest(bad, changelog=None)
    st.migrate()
    body = _status(http)
    assert body["current_firmware_state"] == "available"
    assert body["current_firmware"]["sha256"] == SHA_A


def test_b4_status_withholds_contested_current_firmware(status_client, base):
    http, st = status_client
    st.store(FW_A, "1.0.0", "build-a")
    _write_generation(base, FW_A, "9.9.9", "other")      # same bytes, other name
    st.migrate()
    body = _status(http)
    assert body["artifact_store"]["state"] == "degraded"
    assert body["current_firmware"] is None
    assert body["current_firmware_state"] == "unavailable"


def test_b4_status_of_an_empty_and_a_healthy_store(status_client):
    http, st = status_client
    body = _status(http)
    assert (body["current_firmware"], body["current_firmware_state"]) == (None, "absent")
    st.store(FW_A, "1.0.0", "build-a", changelog="first")
    body = _status(http)
    assert body["current_firmware_state"] == "available"
    assert body["current_firmware"]["changelog"] == "first"
    assert body["current_firmware"]["file_size"] == len(FW_A)
    assert body["nodes"][0]["is_current"] is True


def test_b4_unusable_current_reads_as_no_firmware_to_ota_consumers(store, base):
    """The permissive metadata read hands consumers (update trigger, MQTT
    delivery, flash context) only a record of the documented shape."""
    store.store(FW_A, "1.0.0", "build-a")
    _corrupt(_current_manifest(store), "list_version")
    assert store.get_manifest() is None
    assert store.current() is None
    assert store.has_firmware() is True
