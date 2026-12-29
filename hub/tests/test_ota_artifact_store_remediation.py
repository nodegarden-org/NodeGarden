"""H3-A review remediation: one regression test per reproduced defect.

F1 identity reservation, F2 safe pruning, F3/F4 durability and recovery,
F5 malformed metadata. Each ``test_f*`` below failed on the unremediated
H3-A store (see the remediation report); the ``guard`` tests pin behaviour the
fixes must not break and passed before as after.

Everything runs against real temporary Linux files. Faults are injected at the
``os`` calls the store makes, never by editing its internals.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
from pathlib import Path

import pytest

from nodegarden.ota import firmware_store as fwstore
from nodegarden.ota.firmware_store import (
    FirmwareIdentityConflict,
    FirmwareIdentityContested,
    FirmwareIntegrityError,
    FirmwarePublicationUncertain,
    FirmwareStore,
    FirmwareStoreCheckFailed,
    FirmwareStoreUnverified,
)

from test_ota_artifact_store import (  # noqa: F401  (fixtures are used by name)
    FW_A,
    FW_B,
    FW_C,
    SHA_A,
    SHA_B,
    _WEB_SERIAL_APP,
    _assert_every_firmware_path_refused,
    _assert_kept,
    _fail_fsync_of,
    _fd_path,
    _firmware,
    _first,
    _flash_plan,
    _legacy_store,
    _make_writable,
    _read_artifact,
    _record_durability,
    _run_lifespan,
    _snapshot,
    _url,
    _write_generation,
    base,
    client,
    esp32_target,
    flash_client,
    store,
)

FW_D = _firmware(seed=4)
SHA_C = hashlib.sha256(FW_C).hexdigest()


def _damage(path: Path, how: str) -> None:
    """Make one stored binary missing, corrupted (same size) or truncated."""
    path = Path(path)
    if how == "missing":
        path.unlink()
        return
    _make_writable(path)
    data = path.read_bytes()
    if how == "corrupted":
        path.write_bytes(data[:-1] + bytes([data[-1] ^ 0xFF]))
    elif how == "truncated":
        path.write_bytes(data[:-1])
    else:
        raise AssertionError(how)


def _generation_dir(base, generation) -> Path:
    return Path(base) / "generations" / generation


def _rewrite_manifest(path: Path, **changes) -> None:
    manifest = json.loads(Path(path).read_text())
    manifest.update(changes)
    _make_writable(path)
    Path(path).write_text(json.dumps(manifest))


# ── F1: identity reservation ───────────────────────────────────

@pytest.mark.parametrize("how", ["missing", "corrupted"])
def test_f1_record_with_damaged_bytes_still_reserves_its_identity(base, how):
    """A readable historical record names (identity, sha256) even when its
    bytes are gone or damaged: neither half may be bound to anything else."""
    FirmwareStore(str(base)).store(FW_B, "2.0.0", "build-b")
    gen = _write_generation(base, FW_A, "1.0.0", "build-a")
    _damage(_generation_dir(base, gen) / "firmware.bin", how)
    store = FirmwareStore(str(base))
    store.migrate()
    before = store.current().generation

    with pytest.raises(FirmwareIdentityConflict):
        store.store(FW_C, "1.0.0", "build-a")        # same identity, other bytes
    with pytest.raises(FirmwareIdentityConflict):
        store.store(FW_A, "1.0.1", "other")          # same bytes, other identity
    with pytest.raises(FirmwareIdentityConflict):
        store.store(FW_A, "1.0.0", "build-a", "a changelog")   # other metadata
    assert store.current().generation == before
    assert store.get_artifact(SHA_C) is None
    assert store.get_artifact(SHA_A) is None
    assert store.migration_report()["state"] == "ok"


@pytest.mark.parametrize("how", ["missing", "corrupted"])
def test_guard_f1_reserved_identity_accepts_its_own_bytes(base, how):
    """The reservation is the record's own claim: re-uploading exactly those
    bytes under exactly that identity restores a usable artifact."""
    FirmwareStore(str(base)).store(FW_B, "2.0.0", "build-b")
    gen = _write_generation(base, FW_A, "1.0.0", "build-a")
    _damage(_generation_dir(base, gen) / "firmware.bin", how)
    store = FirmwareStore(str(base))
    store.store(FW_A, "1.0.0", "build-a")
    assert _read_artifact(store, SHA_A) == FW_A
    assert store.current().sha256 == SHA_A


def _artifact_without_bytes(store, base):
    """Artifact A whose binary is gone and no generation still copies it."""
    store.store(FW_A, "1.0.0", "build-a")
    store.store(FW_B, "2.0.0", "build-b")
    store.store(FW_C, "3.0.0", "build-c")
    store.store(FW_D, "4.0.0", "build-d")
    for gen in (Path(base) / "generations").iterdir():
        assert (gen / "firmware.bin").read_bytes() != FW_A
    (Path(base) / "artifacts" / SHA_A / "firmware.bin").unlink()


def test_f1_artifact_record_without_bytes_still_reserves_its_identity(store, base):
    _artifact_without_bytes(store, base)
    restarted = FirmwareStore(str(base))
    restarted.migrate()
    with pytest.raises(FirmwareIdentityConflict):
        restarted.store(_firmware(seed=9), "1.0.0", "build-a")
    with pytest.raises(FirmwareIdentityConflict):
        restarted.store(FW_A, "9.0.0", "other")
    assert restarted.current().version == "4.0.0"


def test_f1_reupload_onto_an_unusable_artifact_fails_closed(store, base):
    """Observed, not usable: the matching re-upload is an integrity refusal,
    never an attempt to overwrite the immutable artifact directory."""
    _artifact_without_bytes(store, base)
    restarted = FirmwareStore(str(base))
    with pytest.raises(FirmwareIntegrityError):
        restarted.store(FW_A, "1.0.0", "build-a")
    assert restarted.current().version == "4.0.0"
    assert not (Path(base) / "artifacts" / SHA_A / "firmware.bin").exists()


def _hidden_contradiction(base):
    """H1 history: 1.0.0/build-a was published as A, later again as B, and
    A's bytes are gone. The identity names two binaries all the same."""
    gen = _write_generation(base, FW_A, "1.0.0", "build-a")
    (_generation_dir(base, gen) / "firmware.bin").unlink()
    _write_generation(base, FW_B, "1.0.0", "build-a", current=True)


def test_f1_contradiction_with_a_bytes_less_record_is_quarantined(base):
    _hidden_contradiction(base)
    before = _snapshot(base)
    store = FirmwareStore(str(base))
    store.migrate()
    report = store.migration_report()
    assert report["state"] == "degraded"
    assert {r["sha256"] for r in report["conflicts"][0]["records"]} == {SHA_A, SHA_B}
    for attempt in (store.open_current, store.read_for_flash,
                    store.verify_integrity, store.servable_artifact):
        with pytest.raises(FirmwareIdentityContested):
            attempt()
    assert store.open_artifact(SHA_B) is None          # never adopted
    with pytest.raises(FirmwareIdentityConflict):
        store.store(FW_C, "1.0.0", "build-a")
    _assert_kept(base, before)


def test_f1_hidden_contradiction_closes_every_consumer(flash_client, base, esp32_target):
    """OTA HTTP, the USB flash plan (which the hub-direct session and the
    download package are both built from) and Web Serial."""
    from nodegarden.flash.plan import FlashPlanError

    http, st = flash_client
    _hidden_contradiction(base)
    st.migrate()
    for path in ("/api/ota/firmware.bin", _WEB_SERIAL_APP, "/api/flash/firmware"):
        r = http.get(path)
        assert r.status_code == 409, path
        assert r.json()["detail"]["error"] == "firmware_identity_conflict"
    for path in (_url(SHA_B), f"{_WEB_SERIAL_APP}?sha256={SHA_B}"):
        r = http.get(path)
        assert r.status_code == 404 and r.content != FW_B, path
    with pytest.raises(FlashPlanError, match="contradict"):
        _flash_plan(esp32_target, st)
    r = http.upload(FW_C, "1.0.0", "build-a")
    assert r.status_code == 409
    assert http.get("/api/ota").json()["artifact_store"]["state"] == "degraded"


def test_f1_rejected_collision_leaves_every_consumer_on_the_previous_firmware(
        flash_client, base, esp32_target):
    from nodegarden.flash.package import build_download_package

    http, st = flash_client
    st.store(FW_B, "2.0.0", "build-b")
    gen = _write_generation(base, FW_A, "1.0.0", "build-a")
    (_generation_dir(base, gen) / "firmware.bin").unlink()
    st.migrate()

    r = http.upload(FW_C, "1.0.0", "build-a")
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "firmware_identity_conflict"
    assert http.get(_url(SHA_C)).status_code == 404
    for path in ("/api/ota/firmware.bin", _WEB_SERIAL_APP, "/api/flash/firmware",
                 _url(SHA_B), f"{_WEB_SERIAL_APP}?sha256={SHA_B}"):
        r = http.get(path)
        assert r.status_code == 200 and r.content == FW_B, path
    plan = _flash_plan(esp32_target, st)
    step = next(s for s in plan.steps if s.role == "application")
    assert (step.read(), step.sha256) == (FW_B, SHA_B)
    import io
    import zipfile
    with zipfile.ZipFile(io.BytesIO(
            build_download_package(plan, board_profile_id="bp_devkit38"))) as zf:
        assert zf.read("firmware.bin") == FW_B


def _artifact_dir_by_hand(base, name, files):
    path = Path(base) / "artifacts" / name
    path.mkdir(parents=True)
    for file_name, content in files.items():
        (path / file_name).write_bytes(content)


@pytest.mark.parametrize("damage", [
    "torn generation manifest", "generation manifest not an object",
    "generation manifest without checksum", "legacy manifest torn",
    "artifact manifest names other bytes", "artifact without manifest",
])
def test_f1_record_that_cannot_be_interpreted_never_reports_ok(base, damage):
    FirmwareStore(str(base)).store(FW_A, "1.0.0", "build-a")
    if damage.startswith("generation") or damage.startswith("torn"):
        gen = _write_generation(base, FW_B, "2.0.0", "build-b")
        manifest = _generation_dir(base, gen) / "manifest.json"
        if damage == "torn generation manifest":
            manifest.write_text('{"version": "2.0.0", "build_')
        elif damage == "generation manifest not an object":
            manifest.write_text("[]")
        else:
            _rewrite_manifest(manifest, sha256=None)
    elif damage == "legacy manifest torn":
        _legacy_store(base, data=FW_B)
        (Path(base) / "manifest.json").write_text('{"version": "0.9')
    elif damage == "artifact manifest names other bytes":
        _artifact_dir_by_hand(base, SHA_B, {
            "firmware.bin": FW_B,
            "manifest.json": json.dumps({"sha256": SHA_A, "version": "2.0.0",
                                         "build_hash": "b"}).encode()})
    else:
        _artifact_dir_by_hand(base, SHA_B, {"firmware.bin": FW_B})
    before = _snapshot(base)

    store = FirmwareStore(str(base))
    store.migrate()                                 # never raises
    report = store.migration_report()
    assert report["state"] == "failed"
    assert any("cannot be interpreted" in c["reason"] for c in report["conflicts"])
    _assert_every_firmware_path_refused(store)
    with pytest.raises(FirmwareStoreCheckFailed):
        store.store(FW_C, "3.0.0", "build-c")
    _assert_kept(base, before)


class _PowerCut(BaseException):
    """Ends a publication the way a power cut does: no cleanup runs."""


def test_guard_f1_power_cut_while_writing_a_generation_manifest_stays_ok(store, base, monkeypatch):
    """A torn generation manifest from a crashed upload must never be a
    published record, or one power cut would close the whole store."""
    store.store(FW_A, "1.0.0", "build-a")
    real = FirmwareStore._write_durable

    def torn(path, payload, mode=None):
        if "/generations/" in path and "manifest.json" in os.path.basename(path):
            with open(path, "wb") as handle:
                handle.write(payload[: len(payload) // 2])
            raise _PowerCut()
        return real(path, payload, mode)

    monkeypatch.setattr(FirmwareStore, "_write_durable", staticmethod(torn))
    with pytest.raises(_PowerCut):
        store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()

    restarted = FirmwareStore(str(base))
    restarted.migrate()
    assert restarted.migration_report()["state"] == "ok"
    assert restarted.current().sha256 == SHA_A
    restarted.store(FW_B, "2.0.0", "build-b")
    assert restarted.current().sha256 == SHA_B


def test_guard_f1_generation_binary_without_manifest_is_not_a_record(store, base):
    store.store(FW_A, "1.0.0", "build-a")
    debris = Path(base) / "generations" / ("f" * 32)
    debris.mkdir()
    (debris / "firmware.bin").write_bytes(FW_B[:100])
    restarted = FirmwareStore(str(base))
    restarted.migrate()
    assert restarted.migration_report()["state"] == "ok"


# ── F2: safe pruning ───────────────────────────────────────────

def _publish_a_then_supersede(store):
    store.store(FW_A, "1.0.0", "build-a")
    gen_a = store.current().generation
    store.store(FW_B, "2.0.0", "build-b")           # A is the grace generation
    return gen_a


@pytest.mark.parametrize("how", ["corrupted", "truncated"])
def test_f2_generation_is_kept_when_the_artifact_copy_is_damaged(store, base, how):
    gen_a = _publish_a_then_supersede(store)
    _damage(Path(base) / "artifacts" / SHA_A / "firmware.bin", how)
    store.store(FW_C, "3.0.0", "build-c")           # would reclaim A
    assert (_generation_dir(base, gen_a) / "firmware.bin").read_bytes() == FW_A


def test_f2_damaged_generation_is_kept_as_evidence(store, base):
    """Not byte-identical to the artifact, so not provably redundant."""
    gen_a = _publish_a_then_supersede(store)
    _damage(_generation_dir(base, gen_a) / "firmware.bin", "corrupted")
    store.store(FW_C, "3.0.0", "build-c")
    assert (_generation_dir(base, gen_a) / "firmware.bin").exists()


def test_f2_generation_is_kept_when_the_artifact_cannot_be_read(store, base, monkeypatch):
    gen_a = _publish_a_then_supersede(store)
    target = os.path.realpath(Path(base) / "artifacts" / SHA_A / "firmware.bin")
    real_pread = os.pread

    def pread(fd, n, offset):
        if _fd_path(fd) == target:
            raise OSError(errno.EIO, "simulated I/O error")
        return real_pread(fd, n, offset)

    monkeypatch.setattr(fwstore.os, "pread", pread)
    store.store(FW_C, "3.0.0", "build-c")           # pruning is best effort
    monkeypatch.undo()
    assert (_generation_dir(base, gen_a) / "firmware.bin").read_bytes() == FW_A
    assert store.current().sha256 == SHA_C


def test_f2_legacy_pair_is_kept_when_the_artifact_copy_is_damaged(base):
    _legacy_store(base)
    store = FirmwareStore(str(base))
    store.migrate()
    _damage(Path(base) / "artifacts" / SHA_A / "firmware.bin", "corrupted")
    store.store(FW_B, "1.0.0", "build-b")
    assert (Path(base) / "firmware.bin").read_bytes() == FW_A
    assert (Path(base) / "manifest.json").exists()


def test_f2_legacy_record_without_bytes_is_never_retired(base):
    """Its identity is only reserved while the record exists."""
    _legacy_store(base)
    (Path(base) / "firmware.bin").unlink()
    store = FirmwareStore(str(base))
    store.store(FW_B, "1.0.0", "build-b")
    assert (Path(base) / "manifest.json").exists()
    with pytest.raises(FirmwareIdentityConflict):
        store.store(FW_C, "0.9.0", "legacy")


def test_guard_f2_intact_copies_are_still_reclaimed(store, base):
    gen_a = _publish_a_then_supersede(store)
    store.store(FW_C, "3.0.0", "build-c")
    assert not _generation_dir(base, gen_a).exists()
    assert len(os.listdir(Path(base) / "generations")) == 2
    assert _read_artifact(store, SHA_A) == FW_A


# ── F3/F4: durability and recovery ─────────────────────────────

def _fsynced(events, path, before=None):
    index = _first(events, lambda e: e[0] == "fsync" and e[1] == path)
    return index is not None and (before is None or index < before)


def _pointer_renames(events):
    return [i for i, e in enumerate(events)
            if e[0] == "rename" and e[2].endswith("/current.json")]


def test_f3_reused_artifact_is_made_durable_before_publication(store, base, monkeypatch):
    """The first attempt named artifact B but could not make the name durable.
    The retry reuses it, and must confirm the whole chain before the switch."""
    store.store(FW_A, "1.0.0", "build-a")
    _fail_fsync_of(monkeypatch, Path(base) / "artifacts")
    with pytest.raises(OSError):
        store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()
    assert store.get_artifact(SHA_B) is not None    # named, durability unknown

    events = _record_durability(monkeypatch, base)
    store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()

    root = os.path.realpath(base)
    artifact = os.path.join(root, "artifacts", SHA_B)
    (switch,) = _pointer_renames(events)
    for path in (os.path.join(artifact, "firmware.bin"),
                 os.path.join(artifact, "manifest.json"),
                 artifact, os.path.join(root, "artifacts"), root):
        assert _fsynced(events, path, before=switch), f"{path} not confirmed"
    assert store.current().sha256 == SHA_B


def test_f3_reused_artifact_that_cannot_be_confirmed_is_not_published(store, base, monkeypatch):
    store.store(FW_A, "1.0.0", "build-a")
    _fail_fsync_of(monkeypatch, Path(base) / "artifacts")
    with pytest.raises(OSError):
        store.store(FW_B, "2.0.0", "build-b")
    with pytest.raises(OSError):                    # still failing: refused
        store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()
    assert store.current().sha256 == SHA_A


def _uncertain_publication_of_b(store, base, monkeypatch):
    store.store(FW_A, "1.0.0", "build-a")
    _fail_fsync_of(monkeypatch, base)
    with pytest.raises(FirmwarePublicationUncertain):
        store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()


@pytest.mark.parametrize("restarted", [False, True], ids=["same-process", "after-restart"])
def test_f4_already_current_confirms_an_uncertain_publication(
        store, base, monkeypatch, restarted):
    _uncertain_publication_of_b(store, base, monkeypatch)
    target = FirmwareStore(str(base)) if restarted else store
    generation = target.current().generation

    events = _record_durability(monkeypatch, base)
    with pytest.raises(ValueError, match="already current"):
        target.store(FW_B, "2.0.0", "build-b")      # API semantics unchanged
    monkeypatch.undo()

    root = os.path.realpath(base)
    gen_dir = os.path.join(root, "generations", generation)
    renames = _pointer_renames(events)
    assert renames, "the pointer was never re-confirmed"
    switch = renames[-1]
    for path in (os.path.join(gen_dir, "firmware.bin"),
                 os.path.join(gen_dir, "manifest.json"),
                 gen_dir, os.path.join(root, "generations")):
        assert _fsynced(events, path, before=switch), f"{path} not confirmed"
    assert _first(events, lambda e: e[0] == "fsync" and e[1] == root, switch) is not None
    assert target.current().generation == generation


@pytest.mark.parametrize("restarted", [False, True], ids=["same-process", "after-restart"])
def test_f4_already_current_stays_uncertain_while_storage_still_fails(
        store, base, monkeypatch, restarted):
    _uncertain_publication_of_b(store, base, monkeypatch)
    target = FirmwareStore(str(base)) if restarted else store
    _fail_fsync_of(monkeypatch, base)
    with pytest.raises(FirmwarePublicationUncertain):
        target.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()
    assert target.current().sha256 == SHA_B


def test_f4_route_retry_after_uncertain_publication(client, base, monkeypatch):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    _fail_fsync_of(monkeypatch, base)
    assert http.upload(FW_B, "2.0.0", "build-b").status_code == 500
    r = http.upload(FW_B, "2.0.0", "build-b")       # storage still failing
    monkeypatch.undo()
    assert r.status_code == 500
    assert r.json()["detail"]["error"] == "firmware_publication_uncertain"
    r = http.upload(FW_B, "2.0.0", "build-b")       # storage back: confirmed
    assert r.status_code == 422 and "already current" in r.json()["detail"]["message"]


def test_f4_reupload_repairs_a_damaged_current_copy(store, base):
    """The integrity refusal tells the operator to upload again; that upload
    must not be turned away as 'already current'."""
    store.store(FW_A, "1.0.0", "build-a")
    damaged = store.current().generation
    _damage(_generation_dir(base, damaged) / "firmware.bin", "corrupted")
    with pytest.raises(FirmwareIntegrityError, match="Upload the firmware again"):
        store.verify_integrity()

    store.store(FW_A, "1.0.0", "build-a")
    assert store.current().generation != damaged
    manifest, data = store.read_for_flash()
    assert (manifest["sha256"], data) == (SHA_A, FW_A)
    assert (_generation_dir(base, damaged) / "firmware.bin").exists()   # evidence


def test_guard_f4_intact_current_is_still_refused_without_new_state(store, base):
    store.store(FW_A, "1.0.0", "build-a")
    generation = store.current().generation
    with pytest.raises(ValueError, match="already current"):
        store.store(FW_A, "1.0.0", "build-a")
    assert store.current().generation == generation
    assert os.listdir(Path(base) / "generations") == [generation]


def _fail_fsync_with(monkeypatch, path, code):
    root = os.path.realpath(path)
    real_fsync = os.fsync

    def fsync(fd):
        if _fd_path(fd) == root:
            raise OSError(code, os.strerror(code))
        return real_fsync(fd)

    monkeypatch.setattr(fwstore.os, "fsync", fsync)


@pytest.mark.parametrize("code", [errno.EINVAL, errno.ENOTSUP],
                         ids=["EINVAL", "ENOTSUP"])
def test_f3_unsupported_directory_fsync_is_not_a_durability_confirmation(
        store, base, monkeypatch, code):
    store.store(FW_A, "1.0.0", "build-a")
    _fail_fsync_with(monkeypatch, base, code)
    with pytest.raises(FirmwarePublicationUncertain):
        store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()


@pytest.mark.parametrize("code", [errno.EINVAL, errno.ENOTSUP],
                         ids=["EINVAL", "ENOTSUP"])
def test_f3_unsupported_fsync_before_the_switch_fails_the_upload(
        store, base, monkeypatch, code):
    store.store(FW_A, "1.0.0", "build-a")
    _fail_fsync_with(monkeypatch, Path(base) / "generations", code)
    with pytest.raises(OSError) as raised:
        store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()
    assert not isinstance(raised.value, FirmwarePublicationUncertain)
    assert store.current().sha256 == SHA_A


# ── F5: malformed metadata ─────────────────────────────────────

_MALFORMED = {
    "version-list": {"version": ["1.0.0"]},
    "version-empty": {"version": ""},
    "build_hash-object": {"build_hash": {"h": 1}},
    "sha256-list": {"sha256": [SHA_A]},
    "changelog-number": {"changelog": 7},
    "file_size-text": {"file_size": "4096"},
    "file_size-bool": {"file_size": True},
    "uploaded_at-number": {"uploaded_at": 5},
}


@pytest.mark.parametrize("field", sorted(_MALFORMED))
def test_f5_malformed_generation_record_fails_the_store_closed(base, field):
    FirmwareStore(str(base)).store(FW_B, "2.0.0", "build-b")
    gen = _write_generation(base, FW_A, "1.0.0", "build-a")
    _rewrite_manifest(_generation_dir(base, gen) / "manifest.json", **_MALFORMED[field])
    before = _snapshot(base)

    store = FirmwareStore(str(base))
    store.migrate()                                 # never raises
    assert store.migration_report()["state"] == "failed"
    json.dumps(store.migration_report())            # still reportable
    _assert_every_firmware_path_refused(store)
    with pytest.raises(FirmwareStoreCheckFailed):
        store.store(FW_C, "3.0.0", "build-c")
    _assert_kept(base, before)


@pytest.mark.parametrize("field", sorted(_MALFORMED))
def test_f5_malformed_artifact_record_fails_the_store_closed(store, base, field):
    store.store(FW_A, "1.0.0", "build-a")
    store.store(FW_B, "2.0.0", "build-b")
    changes = dict(_MALFORMED[field])
    if "sha256" in changes:
        changes["sha256"] = [SHA_A]
    _rewrite_manifest(Path(base) / "artifacts" / SHA_A / "manifest.json", **changes)

    restarted = FirmwareStore(str(base))
    restarted.migrate()
    assert restarted.migration_report()["state"] == "failed"
    _assert_every_firmware_path_refused(restarted)
    with pytest.raises(FirmwareStoreCheckFailed):
        restarted.store(FW_C, "3.0.0", "build-c")


def test_f5_malformed_record_in_a_conflict_does_not_crash_the_scan(base):
    """The shape that crashed: an unhashable identity inside a contradiction."""
    _write_generation(base, FW_A, "1.0.0", "build-a")
    gen = _write_generation(base, FW_A, "1.0.0", "build-a", current=True)
    _rewrite_manifest(_generation_dir(base, gen) / "manifest.json", version=["1.0.0"])
    store = FirmwareStore(str(base))
    assert store.migrate() == 0
    assert store.migration_report()["state"] == "failed"
    _assert_every_firmware_path_refused(store)


def test_f5_malformed_record_does_not_abort_hub_startup(base, monkeypatch):
    """The real application lifespan, every external service a test double."""
    _write_generation(base, FW_A, "1.0.0", "build-a")
    gen = _write_generation(base, FW_A, "1.0.0", "build-a", current=True)
    _rewrite_manifest(_generation_dir(base, gen) / "manifest.json", version=["1.0.0"])

    calls, app = _run_lifespan(monkeypatch, base)
    assert calls[0] == "migrate" and calls[-1] == "ready"
    firmware = app.state.firmware_store
    assert firmware.migration_report()["state"] == "failed"
    _assert_every_firmware_path_refused(firmware)


def test_f5_unexpected_scan_error_does_not_abort_hub_startup(base, monkeypatch):
    """Defence in depth: whatever the scan trips over, startup continues and
    the firmware store alone is closed."""
    FirmwareStore(str(base)).store(FW_A, "1.0.0", "build-a")

    def broken(self):
        raise TypeError("unexpected")

    monkeypatch.setattr(FirmwareStore, "_scan_artifacts", broken)
    calls, app = _run_lifespan(monkeypatch, base)
    assert calls[-1] == "ready"
    assert app.state.firmware_store.migration_report()["state"] == "failed"


def test_f5_malformed_record_closes_every_consumer_but_not_the_hub(
        flash_client, base, esp32_target):
    from nodegarden.flash.plan import FlashPlanError

    http, st = flash_client
    st.store(FW_A, "1.0.0", "build-a")
    st.store(FW_B, "2.0.0", "build-b")
    gen = _write_generation(base, FW_C, "3.0.0", "build-c")
    _rewrite_manifest(_generation_dir(base, gen) / "manifest.json", changelog=7)
    st.migrate()

    for path in ("/api/ota/firmware.bin", _url(SHA_A), _url(SHA_B), _WEB_SERIAL_APP,
                 f"{_WEB_SERIAL_APP}?sha256={SHA_A}", "/api/flash/firmware"):
        r = http.get(path)
        assert r.status_code == 503, path
        assert r.json()["detail"]["error"] == "firmware_store_unverified"
    with pytest.raises(FlashPlanError, match="could not finish checking"):
        _flash_plan(esp32_target, st)
    r = http.upload(FW_D, "4.0.0", "build-d")
    assert r.status_code == 503
    status = http.get("/api/ota")
    assert status.status_code == 200
    report = status.json()["artifact_store"]
    assert report["state"] == "failed"
    assert any("changelog" in c["reason"] for c in report["conflicts"])
    assert st.current().sha256 == SHA_B


def test_f5_malformed_current_manifest_is_refused_by_the_routes(client, base):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    manifest = _generation_dir(base, st.current().generation) / "manifest.json"
    _rewrite_manifest(manifest, version=["1.0.0"])
    # Damaged after the last scan: refused as an integrity failure, not a crash.
    r = http.get("/api/ota/firmware.bin")
    assert r.status_code == 500
    assert r.json()["detail"]["error"] == "firmware_integrity_failed"
    # Once rescanned, the whole store is closed; the rest of the API answers.
    st.migrate()
    r = http.get("/api/ota/firmware.bin")
    assert r.status_code == 503
    assert r.json()["detail"]["error"] == "firmware_store_unverified"
    status = http.get("/api/ota")
    assert status.status_code == 200
    assert status.json()["artifact_store"]["state"] == "failed"
