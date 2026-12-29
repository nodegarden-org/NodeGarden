"""OTA H3-A — immutable, SHA-256-addressed firmware artifacts.

H1 made *the current* artifact crash-consistent and resumable. H3-A adds the
other half of OTA contract §4: every published firmware stays downloadable by
its own SHA-256 after later uploads, with its identity bound once and never
rewritten. These tests hold that to account at three levels:

* the store (layout, identity, recovery, serialisation, migration);
* the routes (``/api/ota/artifacts/<sha256>.bin`` and the unchanged
  ``/api/ota/firmware.bin``), driven over a real loopback socket;
* the boundaries H3-A must not move (no OTA command becomes possible).

SHA-256 is integrity and identity here, never provenance (contract §5).
"""

from __future__ import annotations

import asyncio
import errno
import fcntl
import hashlib
import http.client
import json
import os
import socket
import sqlite3
import stat
import threading
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from nodegarden.ota import firmware_store as fwstore
from nodegarden.ota.firmware_store import (
    FirmwareIdentityConflict,
    FirmwareIdentityContested,
    FirmwareIntegrityError,
    FirmwareStore,
)


def _firmware(seed: int, size: int = 4096) -> bytes:
    """ESP32-shaped, non-repeating test bytes; distinct per seed."""
    body = bytes(((i * 7 + seed * 131) % 251) + 1 for i in range(size - 1))
    return bytes([fwstore.ESP32_IMAGE_MAGIC]) + body


FW_A = _firmware(seed=1)
FW_B = _firmware(seed=2, size=5000)
FW_C = _firmware(seed=3, size=3000)
SHA_A = hashlib.sha256(FW_A).hexdigest()
SHA_B = hashlib.sha256(FW_B).hexdigest()


@pytest.fixture
def base(tmp_path):
    return tmp_path / "firmware"


@pytest.fixture
def store(base):
    return FirmwareStore(str(base))


def _artifact_names(base) -> list[str]:
    path = Path(base) / "artifacts"
    return sorted(p.name for p in path.iterdir()) if path.exists() else []


def _read_artifact(store, sha) -> bytes:
    opened = store.open_artifact(sha)
    assert opened is not None, f"artifact {sha} is not stored"
    _, fd = opened
    try:
        return b"".join(fwstore.stream_fd(fd, 0, os.fstat(fd).st_size))
    finally:
        os.close(fd)


def _make_writable(path) -> None:
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)


# ── Layout and immutability ────────────────────────────────────

def test_a_stays_byte_identical_after_b_and_c(store, base):
    store.store(FW_A, "1.0.0", "build-a")
    original = (Path(base) / "artifacts" / SHA_A / "manifest.json").read_bytes()
    store.store(FW_B, "2.0.0", "build-b")
    store.store(FW_C, "3.0.0", "build-c")
    # Far enough on that no generation copy of A is left to re-adopt it from:
    # A must survive as the artifact first written, not be recreated.
    store.store(_firmware(seed=4), "4.0.0", "build-d")
    assert not [g for g in (Path(base) / "generations").iterdir()
                if (g / "firmware.bin").read_bytes() == FW_A]

    assert _read_artifact(store, SHA_A) == FW_A
    assert _read_artifact(store, SHA_B) == FW_B
    assert store.get_artifact(SHA_A).version == "1.0.0"
    assert (Path(base) / "artifacts" / SHA_A / "manifest.json").read_bytes() == original
    assert store.current().version == "4.0.0"


def test_artifact_name_is_the_hub_computed_sha256(store, base):
    manifest = store.store(FW_A, "1.0.0", "build-a")
    assert manifest["sha256"] == SHA_A
    assert _artifact_names(base) == [SHA_A]
    art_dir = Path(base) / "artifacts" / SHA_A
    assert (art_dir / "firmware.bin").read_bytes() == FW_A
    stored = json.loads((art_dir / "manifest.json").read_text())
    assert stored["sha256"] == SHA_A
    assert stored["file_size"] == len(FW_A)
    assert (stored["version"], stored["build_hash"]) == ("1.0.0", "build-a")


def test_artifact_files_are_read_only(store, base):
    store.store(FW_A, "1.0.0", "build-a")
    for name in ("firmware.bin", "manifest.json"):
        mode = os.stat(Path(base) / "artifacts" / SHA_A / name).st_mode
        assert not mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)


def test_no_artifact_is_ever_deleted_while_generations_stay_bounded(store, base):
    """Contract §4.5 until H3-B: artifacts grow, publication copies do not."""
    shas = []
    for n in range(6):
        fw = _firmware(seed=10 + n, size=2000 + n)
        store.store(fw, f"1.0.{n}", f"build-{n}")
        shas.append(hashlib.sha256(fw).hexdigest())

    assert _artifact_names(base) == sorted(shas)
    assert len(os.listdir(Path(base) / "generations")) == 2


def test_pointer_still_publishes_the_current_artifact(store, base):
    store.store(FW_A, "1.0.0", "build-a")
    store.store(FW_B, "2.0.0", "build-b")
    pointer = json.loads((Path(base) / "current.json").read_text())
    assert pointer["schema"] == "nodegarden/firmware-pointer/1"
    assert store.current().sha256 == SHA_B
    assert Path(store.binary_path).read_bytes() == FW_B


def test_restart_keeps_every_artifact_and_the_current_one(store, base):
    store.store(FW_A, "1.0.0", "build-a")
    store.store(FW_B, "2.0.0", "build-b")

    restarted = FirmwareStore(str(base))
    assert restarted.migrate() == 2          # both already addressed: no copies
    assert _artifact_names(base) == sorted([SHA_A, SHA_B])
    assert _read_artifact(restarted, SHA_A) == FW_A
    assert _read_artifact(restarted, SHA_B) == FW_B
    assert restarted.current().version == "2.0.0"


# ── Identity: repeated and contradictory uploads ───────────────

def test_reupload_of_the_current_artifact_is_refused_without_new_state(store, base):
    store.store(FW_A, "1.0.0", "build-a")
    gens = os.listdir(Path(base) / "generations")
    with pytest.raises(ValueError, match="already current"):
        store.store(FW_A, "1.0.0", "build-a")
    assert os.listdir(Path(base) / "generations") == gens
    assert _artifact_names(base) == [SHA_A]


def test_reupload_of_an_older_artifact_republishes_exactly_it(store, base):
    store.store(FW_A, "1.0.0", "build-a", changelog="first")
    first = store.get_artifact(SHA_A).manifest
    store.store(FW_B, "2.0.0", "build-b")

    manifest = store.store(FW_A, "1.0.0", "build-a", changelog="first")

    assert manifest["sha256"] == SHA_A
    assert manifest["previous_version"] == "2.0.0"
    assert store.current().sha256 == SHA_A
    assert Path(store.binary_path).read_bytes() == FW_A
    # The artifact itself is untouched: same identity, same first upload.
    assert store.get_artifact(SHA_A).manifest == first
    assert store.current().manifest["changelog"] == "first"
    assert _artifact_names(base) == sorted([SHA_A, SHA_B])


@pytest.mark.parametrize("version,build_hash,changelog", [
    ("1.0.1", "build-a", None),          # same bytes, other version
    ("1.0.0", "build-z", None),          # same bytes, other build
    ("1.0.0", "build-a", "rewritten"),   # same bytes, other changelog
], ids=["version", "build_hash", "changelog"])
def test_identical_bytes_with_contradicting_metadata_are_refused(
        store, base, version, build_hash, changelog):
    store.store(FW_A, "1.0.0", "build-a", changelog="first")
    store.store(FW_B, "2.0.0", "build-b")

    with pytest.raises(FirmwareIdentityConflict):
        store.store(FW_A, version, build_hash, changelog)

    assert store.get_artifact(SHA_A).manifest["version"] == "1.0.0"
    assert store.get_artifact(SHA_A).manifest["changelog"] == "first"
    assert store.current().sha256 == SHA_B


# S3 — the changelog is published metadata: never filled in, never replaced,
# never dropped. Only "absent" and "null" are the same thing.

@pytest.mark.parametrize("stored,uploaded", [
    ("first", None),          # omitting it is not "keep whatever is stored"
    (None, "late notes"),     # a stored null is not filled in later
], ids=["text-then-none", "none-then-text"])
def test_changelog_text_against_none_is_a_conflict(store, base, stored, uploaded):
    store.store(FW_A, "1.0.0", "build-a", changelog=stored)
    store.store(FW_B, "2.0.0", "build-b")
    before = (Path(base) / "artifacts" / SHA_A / "manifest.json").read_bytes()

    with pytest.raises(FirmwareIdentityConflict, match="changelog"):
        store.store(FW_A, "1.0.0", "build-a", changelog=uploaded)

    assert (Path(base) / "artifacts" / SHA_A / "manifest.json").read_bytes() == before
    assert store.current().sha256 == SHA_B


def test_absent_and_null_changelog_are_the_same(store, base):
    store.store(FW_A, "1.0.0", "build-a")                    # stored as null
    assert store.get_artifact(SHA_A).manifest["changelog"] is None
    store.store(FW_B, "2.0.0", "build-b")
    store.store(FW_A, "1.0.0", "build-a", changelog=None)    # republishes
    assert store.current().sha256 == SHA_A

    # A pre-H1 style record without the key at all agrees with that null…
    gen = _write_generation(base, FW_A, "1.0.0", "build-a")
    path = base / "generations" / gen / "manifest.json"
    record = json.loads(path.read_text())
    del record["changelog"]
    path.write_text(json.dumps(record))
    restarted = FirmwareStore(str(base))
    restarted.migrate()
    assert restarted.migration_report()["state"] == "ok"

    # …whereas one carrying text does not.
    _write_generation(base, FW_A, "1.0.0", "build-a", changelog="notes")
    restarted = FirmwareStore(str(base))
    restarted.migrate()
    assert restarted.migration_report()["state"] == "degraded"
    assert {c["reason"] for c in restarted.migration_report()["conflicts"]} == {
        "the same bytes with two different changelogs"}


def test_one_identity_cannot_name_two_binaries(store, base):
    store.store(FW_A, "1.0.0", "build-a")
    store.store(FW_B, "2.0.0", "build-b")

    with pytest.raises(FirmwareIdentityConflict):
        store.store(FW_C, "1.0.0", "build-a")      # historical identity
    with pytest.raises(FirmwareIdentityConflict):
        store.store(FW_C, "2.0.0", "build-b")      # current identity

    assert _artifact_names(base) == sorted([SHA_A, SHA_B])
    assert store.current().sha256 == SHA_B


def test_identity_conflict_is_still_a_value_error_for_existing_callers():
    """Release seeding catches ValueError; a conflict must not escape it."""
    assert issubclass(FirmwareIdentityConflict, ValueError)


# ── Integrity at open ──────────────────────────────────────────

def test_corrupted_artifact_is_refused_at_open(store, base):
    store.store(FW_A, "1.0.0", "build-a")
    path = Path(base) / "artifacts" / SHA_A / "firmware.bin"
    _make_writable(path)
    data = bytearray(path.read_bytes())
    data[100] ^= 0xFF
    path.write_bytes(bytes(data))

    with pytest.raises(FirmwareIntegrityError):
        store.open_artifact(SHA_A)


def test_truncated_artifact_is_refused_at_open(store, base):
    store.store(FW_A, "1.0.0", "build-a")
    path = Path(base) / "artifacts" / SHA_A / "firmware.bin"
    _make_writable(path)
    path.write_bytes(FW_A[:-1])
    with pytest.raises(FirmwareIntegrityError, match="size"):
        store.open_artifact(SHA_A)


def test_corrupted_current_copy_is_refused_at_open(store):
    store.store(FW_A, "1.0.0", "build-a")
    path = Path(store.binary_path)
    data = bytearray(path.read_bytes())
    data[10] ^= 0xFF
    path.write_bytes(bytes(data))
    with pytest.raises(FirmwareIntegrityError):
        store.open_current()


def test_reupload_over_a_corrupted_artifact_fails_closed(store, base):
    store.store(FW_A, "1.0.0", "build-a")
    store.store(FW_B, "2.0.0", "build-b")
    path = Path(base) / "artifacts" / SHA_A / "firmware.bin"
    _make_writable(path)
    path.write_bytes(FW_A[:-1] + b"\x00")
    with pytest.raises(FirmwareIntegrityError):
        store.store(FW_A, "1.0.0", "build-a")
    assert store.current().sha256 == SHA_B


# ── Interrupted writes and recovery ────────────────────────────

def test_failure_while_staging_leaves_no_artifact_and_no_staging(store, base, monkeypatch):
    store.store(FW_A, "1.0.0", "build-a")
    real = FirmwareStore._write_durable

    def fail_on_staged_manifest(path, payload, mode=None):
        if "/artifacts/.incoming-" in str(path) and str(path).endswith("manifest.json"):
            raise OSError("simulated power loss while staging")
        return real(path, payload, mode)

    monkeypatch.setattr(FirmwareStore, "_write_durable",
                        staticmethod(fail_on_staged_manifest))
    with pytest.raises(OSError):
        store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()

    assert _artifact_names(base) == [SHA_A]
    assert store.current().sha256 == SHA_A
    assert store.get_artifact(SHA_B) is None


def test_staging_left_by_a_crash_is_invisible_and_cleaned(store, base):
    """A process that died mid-staging leaves a directory with no name."""
    store.store(FW_A, "1.0.0", "build-a")
    debris = Path(base) / "artifacts" / ".incoming-deadbeefdeadbeef"
    debris.mkdir()
    (debris / "firmware.bin").write_bytes(FW_B[:100])

    restarted = FirmwareStore(str(base))
    assert [a.sha256 for a in restarted.list_artifacts()] == [SHA_A]
    assert restarted.get_artifact(SHA_B) is None

    restarted.migrate()
    assert not debris.exists()
    assert _artifact_names(base) == [SHA_A]


def test_crash_between_artifact_and_pointer_recovers_by_reupload(store, base, monkeypatch):
    """The artifact exists but was never published: next upload publishes it."""
    store.store(FW_A, "1.0.0", "build-a")
    real_rename = os.rename

    def crash_at_pointer(src, dst):
        if str(dst).endswith("current.json"):
            raise OSError("simulated crash at the atomic switch")
        return real_rename(src, dst)

    monkeypatch.setattr(fwstore.os, "rename", crash_at_pointer)
    with pytest.raises(OSError):
        store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()

    restarted = FirmwareStore(str(base))
    assert restarted.current().sha256 == SHA_A            # old-or-new, never mixed
    assert _read_artifact(restarted, SHA_B) == FW_B       # complete, unpublished

    restarted.store(FW_B, "2.0.0", "build-b")
    assert restarted.current().sha256 == SHA_B
    assert _artifact_names(base) == sorted([SHA_A, SHA_B])


# ── Durability: what survives a power cut, not only what is visible ──
#
# Atomic *visibility* comes from rename: a reader sees the old name or the new
# one. *Persistence* after power loss needs more, and in this order: a file's
# bytes (and mode) fsynced before the rename that names them, the directory
# that holds a renamed or created entry fsynced after it, and every one of
# those durable before the pointer switch can name any of it. No test can cut
# the power; these record the system calls the store makes and hold the order
# to account, and inject failures at each of them.

def _fd_path(fd):
    return os.path.realpath(os.readlink(f"/proc/self/fd/{fd}"))


def _record_durability(monkeypatch, root):
    """Record mkdir/rename/fsync/fchmod under ``root``, in call order."""
    events = []
    real = {name: getattr(os, name) for name in ("mkdir", "rename", "fsync", "fchmod")}
    root = os.path.realpath(root)

    def note(kind, path, extra=None):
        if path.startswith(root):
            events.append((kind, path, extra))

    def mkdir(path, *args, **kwargs):
        real["mkdir"](path, *args, **kwargs)
        note("mkdir", os.path.realpath(path))

    def rename(src, dst):
        src_real = os.path.realpath(src)
        dst_real = os.path.join(os.path.realpath(os.path.dirname(dst)),
                                os.path.basename(dst))
        real["rename"](src, dst)
        note("rename", src_real, dst_real)

    def fsync(fd):
        path = _fd_path(fd)
        real["fsync"](fd)
        note("fsync", path)

    def fchmod(fd, mode):
        real["fchmod"](fd, mode)
        note("fchmod", _fd_path(fd), mode)

    for name, fake in (("mkdir", mkdir), ("rename", rename),
                       ("fsync", fsync), ("fchmod", fchmod)):
        monkeypatch.setattr(fwstore.os, name, fake)
    return events


def _first(events, predicate, after=-1):
    for index, event in enumerate(events):
        if index > after and predicate(event):
            return index
    return None


def test_first_publication_is_durable_in_order(tmp_path, monkeypatch):
    """Into a store whose directories do not exist yet — the worst case."""
    base = tmp_path / "data" / "firmware"
    events = _record_durability(monkeypatch, tmp_path)
    store = FirmwareStore(str(base))
    store.store(FW_A, "1.0.0", "build-a")
    monkeypatch.undo()

    switch = _first(events, lambda e: e[0] == "rename" and e[2].endswith("/current.json"))
    assert switch is not None
    fsynced = lambda path, after: _first(  # noqa: E731
        events, lambda e: e[0] == "fsync" and e[1] == path, after)

    # Every new directory is durably named in its parent before the switch.
    for index, (kind, path, _) in enumerate(events):
        if kind == "mkdir":
            synced = fsynced(os.path.dirname(path), index)
            assert synced is not None and synced < switch, \
                f"{path} could vanish after a power cut that kept the pointer"

    # Every rename: source durable before, target directory durable after.
    for index, (kind, src, dst) in enumerate(events):
        if kind != "rename":
            continue
        before = _first(events, lambda e: e[0] == "fsync" and e[1] == src)
        assert before is not None and before < index, f"{src} renamed before fsync"
        assert fsynced(os.path.dirname(dst), index) is not None, \
            f"rename to {dst} never made durable"

    # Artifact files: read-only mode on the medium with the bytes.
    staged = [(i, e) for i, e in enumerate(events)
              if e[0] == "fsync" and "/.incoming-" in e[1] and not os.path.isdir(e[1])
              and e[1].rsplit("/", 1)[-1] in ("firmware.bin", "manifest.json")]
    assert len(staged) == 2
    for index, (_, path, _) in staged:
        chmod = _first(events, lambda e: e[0] == "fchmod" and e[1] == path)
        assert chmod is not None and chmod < index and events[chmod][2] == 0o444

    # The artifact is durable before any generation that copies it exists.
    artifacts = os.path.realpath(base / "artifacts")
    named = _first(events, lambda e: e[0] == "rename" and e[2].startswith(artifacts + "/"))
    artifact_durable = fsynced(artifacts, named)
    first_generation = _first(
        events, lambda e: e[0] == "mkdir" and "/generations/" in e[1])
    assert artifact_durable is not None and artifact_durable < first_generation


_EIO = OSError(errno.EIO, "simulated I/O error")


@pytest.mark.parametrize("call,where,artifact_kept", [
    ("fsync", "staged binary", False),
    ("fsync", "staging directory", False),
    ("rename", "staging directory", False),
    ("fsync", "artifacts directory", True),
    ("fsync", "generation directory", True),
    ("fsync", "generations directory", True),
    ("fsync", "pointer file", True),
    ("rename", "pointer file", True),
], ids=lambda v: str(v).replace(" ", "-"))
def test_failure_at_each_durability_step_leaves_old_or_new(
        store, base, monkeypatch, call, where, artifact_kept):
    store.store(FW_A, "1.0.0", "build-a")
    before = store.current().generation
    root = os.path.realpath(base)
    matches = {
        "staged binary": lambda p: "/.incoming-" in p and p.endswith("/firmware.bin"),
        "staging directory": lambda p: os.path.basename(p).startswith(".incoming-"),
        "artifacts directory": lambda p: p == os.path.join(root, "artifacts"),
        "generation directory": lambda p: os.path.dirname(p) == os.path.join(root, "generations"),
        "generations directory": lambda p: p == os.path.join(root, "generations"),
        "pointer file": lambda p: os.path.basename(p).startswith(".current.json."),
    }[where]
    real_fsync, real_rename = os.fsync, os.rename

    def fsync(fd):
        if call == "fsync" and matches(_fd_path(fd)):
            raise _EIO
        return real_fsync(fd)

    def rename(src, dst):
        if call == "rename" and matches(os.path.realpath(src)):
            raise _EIO
        return real_rename(src, dst)

    monkeypatch.setattr(fwstore.os, "fsync", fsync)
    monkeypatch.setattr(fwstore.os, "rename", rename)
    with pytest.raises(OSError):
        store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()

    current = store.current()
    assert (current.generation, current.sha256) == (before, SHA_A)   # old, whole
    assert os.listdir(base / "generations") == [before]
    assert not [n for n in os.listdir(base) if n.endswith(".tmp")]
    assert not [n for n in os.listdir(base / "artifacts") if n.startswith(".incoming-")]
    if artifact_kept:
        assert _read_artifact(store, SHA_B) == FW_B        # complete, unpublished
    else:
        assert store.get_artifact(SHA_B) is None
    store.store(FW_B, "2.0.0", "build-b")                  # and recoverable
    assert store.current().sha256 == SHA_B


def test_torn_pointer_write_never_damages_the_current_pointer(store, base, monkeypatch):
    """A write cut off half-way must hit a temporary file, never current.json."""
    store.store(FW_A, "1.0.0", "build-a")
    real = FirmwareStore._write_durable

    def torn(path, payload, mode=None):
        if "current.json" in os.path.basename(path):
            with open(path, "wb") as handle:
                handle.write(payload[: len(payload) // 2])
            raise OSError(errno.EIO, "simulated power cut mid-write")
        return real(path, payload, mode)

    monkeypatch.setattr(FirmwareStore, "_write_durable", staticmethod(torn))
    with pytest.raises(OSError):
        store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()

    restarted = FirmwareStore(str(base))
    assert restarted.current().sha256 == SHA_A
    assert restarted.get_manifest_strict()["version"] == "1.0.0"


def _fail_fsync_of(monkeypatch, path):
    root = os.path.realpath(path)
    real_fsync = os.fsync

    def fsync(fd):
        if _fd_path(fd) == root:
            raise OSError(errno.EIO, "simulated I/O error")
        return real_fsync(fd)

    monkeypatch.setattr(fwstore.os, "fsync", fsync)


def test_fsync_failure_after_the_switch_is_reported_uncertain(store, base, monkeypatch, caplog):
    """S4. Past the pointer switch nothing may be unwound blindly — but the
    outcome must not be reported as a confirmed, durable publication either."""
    store.store(FW_A, "1.0.0", "build-a")
    store.store(FW_C, "3.0.0", "build-c")
    generations_before = set(os.listdir(base / "generations"))
    _fail_fsync_of(monkeypatch, base)
    with caplog.at_level("ERROR", logger=fwstore.__name__):
        with pytest.raises(fwstore.FirmwarePublicationUncertain) as raised:
            store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()

    assert isinstance(raised.value, OSError)       # every storage-failure path sees it
    assert raised.value.manifest["sha256"] == SHA_B
    assert store.current().sha256 == SHA_B           # visible, not rolled back
    # The previous pointer may be what survives a power cut, so nothing it
    # could still need was reclaimed: A's generation would have been pruned.
    assert generations_before < set(os.listdir(base / "generations"))
    assert any("not confirmed durable" in r.getMessage() for r in caplog.records)


def test_release_seeding_treats_an_uncertain_publication_as_not_seeded(base, monkeypatch, tmp_path):
    """The seeding caller catches OSError: an uncertain publication is never
    logged there as a successful seed."""
    from nodegarden.flash import release

    store = FirmwareStore(str(base))
    store.store(FW_C, "3.0.0", "build-c")
    monkeypatch.setattr(store, "has_firmware", lambda: False)
    bundled = SimpleNamespace(read=lambda: FW_B, version="2.0.0",
                              build_hash="build-b", file_size=len(FW_B),
                              secret_source="test")
    monkeypatch.setattr(release, "load_bundled_release", lambda *a, **k: bundled)
    _fail_fsync_of(monkeypatch, base)
    assert release.seed_firmware_store(store) is None
    monkeypatch.undo()
    assert store.current().sha256 == SHA_B


# ── Serialised writers ─────────────────────────────────────────

def test_concurrent_uploads_all_land_and_the_store_stays_coherent(store, base):
    firmwares = [_firmware(seed=40 + n, size=2500 + n) for n in range(8)]
    errors = []

    def upload(n):
        try:
            store.store(firmwares[n], f"4.0.{n}", f"build-{n}")
        except Exception as exc:   # pragma: no cover — reported below
            errors.append(exc)

    threads = [threading.Thread(target=upload, args=(n,)) for n in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert errors == []
    shas = sorted(hashlib.sha256(fw).hexdigest() for fw in firmwares)
    assert _artifact_names(base) == shas
    for sha in shas:
        _read_artifact(store, sha)                 # every one verifies
    by_sha = {hashlib.sha256(fw).hexdigest(): fw for fw in firmwares}
    current = store.current()
    assert Path(current.binary_path).read_bytes() == by_sha[current.sha256]
    assert len(os.listdir(Path(base) / "generations")) == 2


def test_concurrent_identical_uploads_publish_once(store, base):
    results = []

    def upload():
        try:
            store.store(FW_A, "1.0.0", "build-a")
            results.append("stored")
        except ValueError as exc:
            results.append(str(exc))

    threads = [threading.Thread(target=upload) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)

    assert results.count("stored") == 1
    assert all("already current" in r for r in results if r != "stored")
    assert _artifact_names(base) == [SHA_A]
    assert len(os.listdir(Path(base) / "generations")) == 1


def test_publication_holds_an_flock_other_processes_respect(store, base, monkeypatch):
    """The writer lock is a kernel lock on a file, not only a thread lock."""
    store.store(FW_A, "1.0.0", "build-a")
    entered, release = threading.Event(), threading.Event()
    real = FirmwareStore._write_artifact

    def paused(self, data, manifest):
        entered.set()
        release.wait(20)
        return real(self, data, manifest)

    monkeypatch.setattr(FirmwareStore, "_write_artifact", paused)
    writer = threading.Thread(target=store.store, args=(FW_B, "2.0.0", "build-b"))
    writer.start()
    try:
        assert entered.wait(20)
        fd = os.open(Path(base) / ".publish.lock", os.O_RDWR)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
    finally:
        release.set()
        writer.join(20)
    assert store.current().sha256 == SHA_B


def test_a_second_writer_waits_for_the_first(store, base, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    order = []
    real = FirmwareStore._write_artifact

    def paused(self, data, manifest):
        order.append(manifest["version"])
        if manifest["version"] == "1.0.0":
            entered.set()
            release.wait(20)
        return real(self, data, manifest)

    monkeypatch.setattr(FirmwareStore, "_write_artifact", paused)
    first = threading.Thread(target=store.store, args=(FW_A, "1.0.0", "build-a"))
    first.start()
    assert entered.wait(20)
    second = threading.Thread(target=store.store, args=(FW_B, "2.0.0", "build-b"))
    second.start()
    time.sleep(0.3)
    assert order == ["1.0.0"], "the second writer ran inside the first's publication"
    release.set()
    first.join(20)
    second.join(20)
    assert order == ["1.0.0", "2.0.0"]
    assert store.current().sha256 == SHA_B


# ── Migration from earlier layouts ─────────────────────────────

def _legacy_store(base, data=FW_A, sha=None):
    base.mkdir(parents=True, exist_ok=True)
    (base / "firmware.bin").write_bytes(data)
    (base / "manifest.json").write_text(json.dumps({
        "version": "0.9.0", "build_hash": "legacy",
        "sha256": sha or hashlib.sha256(data).hexdigest(),
        "file_size": len(data), "uploaded_at": "2026-01-01T00:00:00Z",
        "changelog": None,
    }))


def _h1_store(base, firmwares):
    """The exact H1 layout: generation directories and a schema-1 pointer."""
    gens = base / "generations"
    gens.mkdir(parents=True)
    generation = None
    for n, data in enumerate(firmwares):
        generation = uuid.uuid4().hex
        (gens / generation).mkdir()
        (gens / generation / "firmware.bin").write_bytes(data)
        (gens / generation / "manifest.json").write_text(json.dumps({
            "version": f"0.{n}.0", "build_hash": f"h1-{n}",
            "sha256": hashlib.sha256(data).hexdigest(), "file_size": len(data),
            "uploaded_at": f"2026-09-1{n}T00:00:00Z", "changelog": None,
        }))
    (base / "current.json").write_text(json.dumps({
        "schema": "nodegarden/firmware-pointer/1", "generation": generation}))


def test_legacy_store_is_adopted_and_survives_the_next_upload(base):
    _legacy_store(base)
    store = FirmwareStore(str(base))
    assert store.migrate() == 1
    assert store.get_artifact(SHA_A).manifest["origin"] == "legacy"
    assert store.current().version == "0.9.0"          # serving unchanged

    store.store(FW_B, "1.0.0", "build-b")
    assert not (base / "firmware.bin").exists()        # retired, as in H1
    assert _read_artifact(store, SHA_A) == FW_A        # …but not lost


def test_legacy_store_is_adopted_by_an_upload_without_startup_migration(base):
    _legacy_store(base)
    store = FirmwareStore(str(base))
    store.store(FW_B, "1.0.0", "build-b")
    assert _read_artifact(store, SHA_A) == FW_A


def test_unverifiable_legacy_pair_is_neither_adopted_nor_deleted(base):
    _legacy_store(base, sha="0" * 64)
    store = FirmwareStore(str(base))
    assert store.migrate() == 0
    store.store(FW_B, "1.0.0", "build-b")
    assert (base / "firmware.bin").read_bytes() == FW_A
    assert _artifact_names(base) == [SHA_B]


def test_h1_store_is_adopted_and_keeps_serving(base):
    _h1_store(base, [FW_A, FW_B])
    store = FirmwareStore(str(base))
    assert store.current().sha256 == SHA_B
    assert store.migrate() == 2
    assert {a.manifest["origin"] for a in store.list_artifacts()} == {"generation"}
    assert _read_artifact(store, SHA_A) == FW_A
    assert store.current().sha256 == SHA_B
    assert store.migrate() == 2                       # idempotent
    assert _artifact_names(base) == sorted([SHA_A, SHA_B])


def test_h1_generation_is_never_pruned_unless_adopted(base, monkeypatch):
    _h1_store(base, [FW_A, FW_B])
    store = FirmwareStore(str(base))
    monkeypatch.setattr(FirmwareStore, "_adopt", lambda self, *a: False)
    store.store(FW_C, "3.0.0", "build-c")
    store.store(_firmware(seed=4), "4.0.0", "build-d")
    contents = {p.read_bytes() for p in (base / "generations").glob("*/firmware.bin")}
    assert FW_A in contents and FW_B in contents, "unadopted firmware was pruned"


def test_migration_on_a_missing_store_creates_nothing(tmp_path):
    base = tmp_path / "never-created"
    assert FirmwareStore(str(base)).migrate() == 0
    assert not base.exists()


# ── Migration conflicts: contradicting records already on disk ──
#
# H1 allowed what H3-A refuses: the same bytes re-uploaded under another
# version, or (with an upload in between) one version/build_hash re-uploaded
# with other bytes. A hub downgraded to H1 and upgraded again can also write
# a generation that contradicts an existing artifact. None of that may be
# adopted silently, overwritten, or deleted; the firmware involved must fail
# closed while everything else keeps working.

def _write_generation(base, data, version, build_hash, changelog=None, *, current=False):
    gens = base / "generations"
    gens.mkdir(parents=True, exist_ok=True)
    generation = uuid.uuid4().hex
    (gens / generation).mkdir()
    (gens / generation / "firmware.bin").write_bytes(data)
    (gens / generation / "manifest.json").write_text(json.dumps({
        "version": version, "build_hash": build_hash,
        "sha256": hashlib.sha256(data).hexdigest(), "file_size": len(data),
        "uploaded_at": "2026-09-20T00:00:00Z", "changelog": changelog,
    }))
    if current:
        (base / "current.json").write_text(json.dumps({
            "schema": "nodegarden/firmware-pointer/1", "generation": generation}))
    return generation


def _snapshot(base):
    """Every byte of every file in the store, the writer lock aside."""
    return {str(p.relative_to(base)): p.read_bytes()
            for p in Path(base).rglob("*")
            if p.is_file() and p.name != ".publish.lock"}


def _assert_kept(base, before, pointer_moved=False):
    """Nothing that existed was rewritten or deleted (the pointer may move
    when a later upload publishes; moving it is its whole job)."""
    after = _snapshot(base)
    for path, content in before.items():
        if pointer_moved and path == "current.json":
            continue
        assert after.get(path) == content, f"{path} was rewritten or deleted"


def test_consistent_store_migrates_ok(base):
    assert FirmwareStore(str(base)).migration_report()["state"] == "not_run"
    _h1_store(base, [FW_A, FW_B])
    store = FirmwareStore(str(base))
    store.migrate()
    assert store.migration_report() == {"state": "ok", "conflicts": []}


def test_same_bytes_under_two_identities_are_quarantined(base):
    """H1 accepted re-uploading identical bytes under a new version."""
    old = _write_generation(base, FW_A, "1.0.0", "build-a")
    cur = _write_generation(base, FW_A, "1.0.1", "build-a2", current=True)
    before = _snapshot(base)
    store = FirmwareStore(str(base))

    assert store.migrate() == 0                              # neither adopted
    report = store.migration_report()
    assert report["state"] == "degraded"
    assert [c["reason"] for c in report["conflicts"]] == [
        "the same bytes under two version/build_hash identities"]
    assert {r["source"] for r in report["conflicts"][0]["records"]} == {
        f"generation {old}", f"generation {cur}"}
    assert _artifact_names(base) == []
    _assert_kept(base, before)

    with pytest.raises(FirmwareIdentityContested):           # current: closed
        store.open_current()
    for version, build in (("1.0.0", "build-a"), ("1.0.1", "build-a2"), ("7.0.0", "x")):
        with pytest.raises(FirmwareIdentityConflict, match="contested"):
            store.store(FW_A, version, build)                # these bytes: closed

    # Unrelated firmware still publishes and serves, and later uploads prune
    # nothing the conflict involves.
    store.store(FW_B, "2.0.0", "build-b")
    store.store(FW_C, "3.0.0", "build-c")
    store.store(_firmware(seed=4), "4.0.0", "build-d")
    assert store.current().version == "4.0.0"
    assert _read_artifact(store, SHA_B) == FW_B
    _assert_kept(base, before, pointer_moved=True)
    assert store.migration_report()["state"] == "degraded"

    restarted = FirmwareStore(str(base))                     # survives restart
    restarted.migrate()
    assert restarted.migration_report()["state"] == "degraded"


def test_one_identity_naming_two_binaries_is_quarantined(base):
    """H1 accepted a rebuilt binary under an unchanged version/build_hash."""
    _write_generation(base, FW_A, "1.0.0", "build-a")
    _write_generation(base, FW_B, "1.0.0", "build-a", current=True)
    before = _snapshot(base)
    store = FirmwareStore(str(base))
    store.migrate()

    report = store.migration_report()
    assert report["state"] == "degraded"
    assert [c["reason"] for c in report["conflicts"]] == [
        "one version/build_hash naming two different binaries"]
    assert _artifact_names(base) == []
    with pytest.raises(FirmwareIdentityContested):
        store.open_current()
    with pytest.raises(FirmwareIdentityConflict, match="contested"):
        store.store(FW_C, "1.0.0", "build-a")               # the identity: closed
    store.store(FW_C, "3.0.0", "build-c")
    _assert_kept(base, before, pointer_moved=True)


@pytest.mark.parametrize("version,build_hash,changelog,reason", [
    ("9.9.9", "other", None, "the same bytes under two version/build_hash identities"),
    ("1.0.0", "build-a", "rewritten notes", "the same bytes with two different changelogs"),
], ids=["identity", "changelog"])
def test_generation_contradicting_an_artifact_never_touches_it(
        store, base, version, build_hash, changelog, reason):
    """After a downgrade to H1 and back: a generation disputes an artifact."""
    store.store(FW_A, "1.0.0", "build-a", "original notes")
    store.store(FW_B, "2.0.0", "build-b")
    _write_generation(base, FW_A, version, build_hash, changelog, current=True)
    before = _snapshot(base)

    restarted = FirmwareStore(str(base))
    restarted.migrate()
    report = restarted.migration_report()
    assert report["state"] == "degraded"
    # Against the artifact and against the generation that copies it.
    assert {c["reason"] for c in report["conflicts"]} == {reason}
    _assert_kept(base, before)                               # artifact untouched
    assert restarted.get_artifact(SHA_A).manifest["changelog"] == "original notes"

    with pytest.raises(FirmwareIdentityContested):
        restarted.open_artifact(SHA_A)
    with pytest.raises(FirmwareIdentityContested):
        restarted.open_current()
    assert _read_artifact(restarted, SHA_B) == FW_B          # unrelated: served

    # Two more publications: ordinary pruning would have reclaimed every
    # generation of A by now (B's uncontested copy is reclaimed, as it should).
    a_generations = {p.split("/")[1] for p, c in before.items()
                     if p.startswith("generations/") and c == FW_A}
    contested = {p: c for p, c in before.items()
                 if p.startswith(f"artifacts/{SHA_A}/")
                 or (p.startswith("generations/") and p.split("/")[1] in a_generations)}
    assert len(a_generations) == 2 and len(contested) == 6
    restarted.store(FW_C, "3.0.0", "build-c")
    restarted.store(_firmware(seed=4), "4.0.0", "build-d")
    _assert_kept(base, contested)


def test_contradiction_is_quarantined_without_startup_migration(base):
    """An upload scans the store too; it must not adopt either side."""
    _write_generation(base, FW_A, "1.0.0", "build-a")
    _write_generation(base, FW_A, "1.0.1", "build-a2", current=True)
    store = FirmwareStore(str(base))
    store.store(FW_B, "2.0.0", "build-b")
    assert store.migration_report()["state"] == "degraded"
    assert _artifact_names(base) == [SHA_B]


# ── S2: degraded (fully known, only those closed) vs failed (all closed) ──

def _break_listing(monkeypatch, suffix="/generations"):
    """Make the scan unable to read one directory — EIO, not 'empty'."""
    real = os.listdir

    def listdir(path="."):
        if str(path).endswith(suffix):
            raise OSError(errno.EIO, "simulated I/O error")
        return real(path)

    monkeypatch.setattr(fwstore.os, "listdir", listdir)


def _assert_every_firmware_path_refused(store):
    for attempt in (store.open_current,
                    lambda: store.open_artifact(SHA_A),
                    store.read_for_flash,
                    store.verify_integrity,
                    store.servable_artifact):
        with pytest.raises(fwstore.FirmwareStoreUnverified):
            attempt()


def test_incomplete_scan_is_failed_and_closes_every_firmware_path(base, monkeypatch):
    seeded = FirmwareStore(str(base))
    seeded.store(FW_A, "1.0.0", "build-a")
    seeded.store(FW_B, "2.0.0", "build-b")
    store = FirmwareStore(str(base))                       # a restart

    _break_listing(monkeypatch)
    assert store.migrate() == 0                            # never raises
    assert store.migration_report()["state"] == "failed"
    _assert_every_firmware_path_refused(store)             # serve + flash

    with pytest.raises(fwstore.FirmwareStoreCheckFailed):  # publish
        store.store(FW_C, "3.0.0", "build-c")
    assert isinstance(fwstore.FirmwareStoreCheckFailed("x"), OSError)
    monkeypatch.undo()
    assert store.current().sha256 == SHA_B                 # nothing published
    assert store.get_artifact(hashlib.sha256(FW_C).hexdigest()) is None
    # Within the rescan interval the refusal stands even once storage is back:
    _assert_every_firmware_path_refused(store)

    # A successful re-check — here the next upload, which scans first — opens
    # it again.
    store.store(FW_C, "3.0.0", "build-c")
    assert store.migration_report()["state"] == "ok"
    assert _read_artifact(store, SHA_A) == FW_A


def test_failed_scan_is_rechecked_by_a_later_hand_out(base, monkeypatch):
    FirmwareStore(str(base)).store(FW_A, "1.0.0", "build-a")
    store = FirmwareStore(str(base))
    _break_listing(monkeypatch)
    store.migrate()
    monkeypatch.undo()
    monkeypatch.setattr(fwstore, "_RESCAN_INTERVAL", 0.0)
    artifact, fd = store.open_current()                    # rescans, then serves
    os.close(fd)
    assert artifact.sha256 == SHA_A
    assert store.migration_report()["state"] == "ok"


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_unreadable_manifest_fails_the_scan_instead_of_being_skipped(base):
    _write_generation(base, FW_A, "1.0.0", "build-a", current=True)
    gen = _write_generation(base, FW_B, "2.0.0", "build-b")
    manifest = base / "generations" / gen / "manifest.json"
    os.chmod(manifest, 0)
    try:
        store = FirmwareStore(str(base))
        store.migrate()
        assert store.migration_report()["state"] == "failed"
        _assert_every_firmware_path_refused(store)
    finally:
        os.chmod(manifest, 0o644)


def test_failed_adoption_write_is_a_failed_scan(base, monkeypatch):
    """Records read but not all adopted is still an incomplete check."""
    _h1_store(base, [FW_A])

    def no_space(self, data, manifest):
        raise OSError(errno.ENOSPC, "simulated full disk")

    monkeypatch.setattr(FirmwareStore, "_write_artifact", no_space)
    store = FirmwareStore(str(base))
    store.migrate()
    assert store.migration_report()["state"] == "failed"
    _assert_every_firmware_path_refused(store)


def test_a_store_never_scanned_is_checked_before_handing_anything_out(base):
    """No migrate() call (a tool, a test, a missed startup step): the first
    hand-out scans, so contested firmware cannot slip out unchecked."""
    _write_generation(base, FW_A, "1.0.0", "build-a")
    _write_generation(base, FW_A, "1.0.1", "build-a2", current=True)
    store = FirmwareStore(str(base))
    assert store.migration_report()["state"] == "not_run"
    with pytest.raises(FirmwareIdentityContested):
        store.open_current()
    assert store.migration_report()["state"] == "degraded"


def test_degraded_closes_only_what_is_contested(base):
    """The counterpart: with every conflict known, the rest stays usable."""
    FirmwareStore(str(base)).store(FW_B, "2.0.0", "build-b")
    _write_generation(base, FW_A, "1.0.0", "build-a")
    _write_generation(base, FW_A, "1.0.1", "build-a2")
    store = FirmwareStore(str(base))
    store.migrate()
    assert store.migration_report()["state"] == "degraded"
    manifest, data = store.read_for_flash()                # current B: usable
    assert (manifest["sha256"], data) == (SHA_B, FW_B)
    assert _read_artifact(store, SHA_B) == FW_B


# ── S1: USB flash, Web Serial and the flash download alias ──────

@pytest.fixture
def esp32_target():
    from nodegarden.flash.targets import FirmwareTargetRegistry

    return FirmwareTargetRegistry().get("esp32")


def _flash_plan(target, store):
    from nodegarden.flash.plan import build_flash_plan

    return build_flash_plan(target=target, firmware_store=store,
                            nvs_image=bytes(target.nvs_partition.size),
                            erase_before_write=True)


def _application(plan):
    return next(s for s in plan.steps if s.role == "application")


def test_flash_plan_refuses_contested_firmware(esp32_target, base):
    from nodegarden.flash.plan import FlashPlanError

    _write_generation(base, FW_A, "1.0.0", "build-a")
    _write_generation(base, FW_A, "1.0.1", "build-a2", current=True)
    store = FirmwareStore(str(base))
    store.migrate()
    with pytest.raises(FlashPlanError, match="contradict"):
        _flash_plan(esp32_target, store)


def test_flash_plan_refuses_everything_while_the_store_is_unverified(
        esp32_target, store, monkeypatch):
    from nodegarden.flash.plan import FlashPlanError

    store.store(FW_A, "1.0.0", "build-a")
    _break_listing(monkeypatch)
    store.migrate()
    monkeypatch.undo()
    with pytest.raises(FlashPlanError, match="could not finish checking"):
        _flash_plan(esp32_target, store)


def test_flash_plan_keeps_working_for_uncontested_firmware(esp32_target, base):
    """Same USB semantics as before: one static application step at the
    target's offset, the stored bytes, their checksum, no host path."""
    FirmwareStore(str(base)).store(FW_B, "2.0.0", "build-b")
    _write_generation(base, FW_A, "1.0.0", "build-a")
    _write_generation(base, FW_A, "1.0.1", "build-a2")      # contested, not current
    store = FirmwareStore(str(base))
    store.migrate()
    plan = _flash_plan(esp32_target, store)
    step = _application(plan)
    assert step.read() == FW_B and step.sha256 == SHA_B
    assert (step.offset, step.size, step.origin, step.filename) == (
        esp32_target.artifact("application").offset, len(FW_B), "static",
        "firmware.bin")
    public = step.public()
    assert public["sha256"] == SHA_B and "path" not in json.dumps(public)


def test_flash_plan_writes_exactly_the_bytes_it_verified(esp32_target, store):
    """Later publications — enough to prune the plan's generation — change
    nothing about what an executor or a download package writes."""
    from nodegarden.flash.package import build_download_package

    store.store(FW_A, "1.0.0", "build-a")
    plan = _flash_plan(esp32_target, store)
    store.store(FW_B, "2.0.0", "build-b")
    store.store(FW_C, "3.0.0", "build-c")
    store.store(_firmware(seed=4), "4.0.0", "build-d")

    step = _application(plan)
    assert step.read() == FW_A and step.sha256 == SHA_A
    import io
    import zipfile
    package = build_download_package(plan, board_profile_id="bp_devkit38")
    with zipfile.ZipFile(io.BytesIO(package)) as zf:
        assert zf.read("firmware.bin") == FW_A


def test_flash_plan_resolves_bytes_and_checksum_once(esp32_target, store, monkeypatch):
    """The TOCTOU this gate closes: a publication landing *while* the plan is
    built must not pair one firmware's checksum with another's bytes."""
    store.store(FW_A, "1.0.0", "build-a")
    other_writer = FirmwareStore(str(store._base_path))
    real_current = FirmwareStore.current
    calls = []

    def racing(self):
        resolved = real_current(self)
        calls.append(1)
        if len(calls) == 2 and self is store:     # after has_firmware()
            other_writer.store(FW_B, "2.0.0", "build-b")
        return resolved

    monkeypatch.setattr(FirmwareStore, "current", racing)
    plan = _flash_plan(esp32_target, store)
    monkeypatch.undo()
    step = _application(plan)
    assert hashlib.sha256(step.read()).hexdigest() == step.sha256
    assert store.current().sha256 == SHA_B        # the race really happened


def test_flash_labels_are_held_against_the_planned_firmware(esp32_target, store):
    """Hub-direct sessions and download packages are labelled with a manifest
    read after the plan; a publication in between is refused, not mislabelled."""
    from fastapi import HTTPException
    from nodegarden.flash.api import _planned_firmware_manifest

    store.store(FW_A, "1.0.0", "build-a")
    plan = _flash_plan(esp32_target, store)
    assert _planned_firmware_manifest(store, plan)["version"] == "1.0.0"
    store.store(FW_B, "2.0.0", "build-b")
    with pytest.raises(HTTPException) as refused:
        _planned_firmware_manifest(store, plan)
    assert refused.value.status_code == 409


def test_web_serial_plan_url_pins_the_verified_application(esp32_target, store):
    from nodegarden.flash.api import _plan_urls

    store.store(FW_A, "1.0.0", "build-a")
    urls = _plan_urls(_flash_plan(esp32_target, store))
    assert urls["application"] == (
        f"/api/flash/targets/esp32/artifacts/application?sha256={SHA_A}")
    # Issue #48, R4 F1: every static role is bound to its digest, not only
    # the application (a browser-cached older bundle file must not resolve).
    bootloader = esp32_target.artifact("bootloader").sha256
    assert urls["bootloader"] == (
        f"/api/flash/targets/esp32/artifacts/bootloader?sha256={bootloader}")


@pytest.fixture
def flash_client(store):
    fastapi = pytest.importorskip("fastapi", reason="route tests need FastAPI")
    pytest.importorskip("uvicorn", reason="route tests need Uvicorn")
    from nodegarden.flash.api import router as flash_router
    from nodegarden.ota.api import router as ota_router
    from nodegarden.api.deps import get_db

    app = fastapi.FastAPI()
    app.include_router(flash_router)
    app.include_router(ota_router)
    app.state.firmware_store = store
    db = _FakeDB()
    app.dependency_overrides[get_db] = lambda: db
    http_client = _RouteClient(app)
    try:
        yield http_client, store
    finally:
        http_client.close()


_WEB_SERIAL_APP = "/api/flash/targets/esp32/artifacts/application"


def test_route_web_serial_serves_the_pinned_artifact_after_a_new_upload(flash_client):
    http, st = flash_client
    st.store(FW_A, "1.0.0", "build-a")
    st.store(FW_B, "2.0.0", "build-b")
    pinned = http.get(f"{_WEB_SERIAL_APP}?sha256={SHA_A}")
    assert pinned.status_code == 200 and pinned.content == FW_A
    assert pinned.headers["etag"] == f'"{SHA_A}"'
    current = http.get(_WEB_SERIAL_APP)                    # unpinned: current
    assert current.content == FW_B and current.headers["etag"] == f'"{SHA_B}"'
    assert http.get("/api/flash/firmware").content == FW_B
    for bad in ("0" * 64, "nothex"):
        assert http.get(f"{_WEB_SERIAL_APP}?sha256={bad}").status_code == 404


def test_route_flash_downloads_refuse_contested_firmware(flash_client, base):
    http, st = flash_client
    st.store(FW_A, "1.0.0", "build-a")
    st.store(FW_B, "2.0.0", "build-b")
    _write_generation(base, FW_A, "9.9.9", "other", current=True)
    st.migrate()
    for path in (_WEB_SERIAL_APP, f"{_WEB_SERIAL_APP}?sha256={SHA_A}",
                 "/api/flash/firmware"):
        r = http.get(path)
        assert r.status_code == 409, path
        assert r.json()["detail"]["error"] == "firmware_identity_conflict"
    ok = http.get(f"{_WEB_SERIAL_APP}?sha256={SHA_B}")     # unrelated: usable
    assert ok.status_code == 200 and ok.content == FW_B


def test_route_flash_downloads_refuse_corrupted_firmware(flash_client, base):
    http, st = flash_client
    st.store(FW_A, "1.0.0", "build-a")
    path = Path(base) / "artifacts" / SHA_A / "firmware.bin"
    _make_writable(path)
    path.write_bytes(FW_A[:-1] + b"\x00")
    for url in (_WEB_SERIAL_APP, "/api/flash/firmware"):
        r = http.get(url)
        assert r.status_code == 500, url
        assert r.json()["detail"]["error"] == "firmware_integrity_failed"


def test_route_unverified_store_closes_every_firmware_route_but_not_the_hub(
        flash_client, monkeypatch):
    http, st = flash_client
    st.store(FW_A, "1.0.0", "build-a")
    _break_listing(monkeypatch)
    st.migrate()
    try:
        status = http.get("/api/ota")
        assert status.status_code == 200
        assert status.json()["artifact_store"]["state"] == "failed"
        for path in ("/api/ota/firmware.bin", _url(SHA_A), _WEB_SERIAL_APP,
                     "/api/flash/firmware"):
            r = http.get(path)
            assert r.status_code == 503, path
            assert r.json()["detail"]["error"] == "firmware_store_unverified"
        r = http.upload(FW_B, "2.0.0", "build-b")
        assert r.status_code == 503
        assert r.json()["detail"]["error"] == "firmware_store_unverified"
    finally:
        monkeypatch.undo()
    assert st.current().sha256 == SHA_A


def test_route_upload_with_unconfirmed_durability_is_not_reported_as_success(
        client, base, monkeypatch):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    _fail_fsync_of(monkeypatch, base)
    r = http.upload(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()
    assert r.status_code == 500
    detail = r.json()["detail"]
    assert detail["error"] == "firmware_publication_uncertain"
    assert detail["sha256"] == SHA_B
    current = http.get("/api/ota/firmware.bin")            # visible, as stated
    assert current.status_code == 200 and current.content == FW_B


# ── Startup order, without any productive service ──────────────

_LIFESPAN_STUBS = (
    "_init_sqlite", "_init_influxdb", "run_startup_reconciliation",
    "ConnectionManager", "CalibrationSessionManager", "AnalogScalingManager",
    "CalibrationTimeoutService", "LivenessService", "NotificationDispatcher",
    "AlertEvaluator", "IngestionProcessor", "AckHandler", "DiscoveryHandler",
    "TimelapseRenderer", "RetentionPruner", "ImageFetcher",
    "CameraNotificationHandler", "RuntimeStatusHandler",
    "FirmwareTargetRegistry", "_init_mqtt",
)


def _run_lifespan(monkeypatch, base):
    """Drive the real hub lifespan with every external service stubbed.

    Only the firmware store is real. Returns the recorded calls and the app.
    """
    main = pytest.importorskip("nodegarden.main")
    for name in _LIFESPAN_STUBS:
        monkeypatch.setattr(main, name, mock.MagicMock(name=name))
    delivery = mock.MagicMock(start=mock.AsyncMock(), stop=mock.AsyncMock())
    monkeypatch.setattr(main, "DeliveryEngine", mock.MagicMock(return_value=delivery))
    settings = mock.MagicMock(firmware_storage_path=str(base))
    monkeypatch.setattr(main, "load_settings", lambda: settings)

    calls = []
    real_seed = main.seed_firmware_store

    class RecordingStore(FirmwareStore):
        def migrate(self):
            calls.append("migrate")
            return super().migrate()

    def recording_seed(store, *args, **kwargs):
        calls.append(("seed", [a.sha256 for a in store.list_artifacts()],
                      store.migration_report()["state"]))
        return real_seed(store, *args, **kwargs)

    monkeypatch.setattr(main, "FirmwareStore", RecordingStore)
    monkeypatch.setattr(main, "seed_firmware_store", recording_seed)
    app = SimpleNamespace(state=SimpleNamespace())

    async def run():
        async with main.lifespan(app):
            calls.append("ready")

    asyncio.run(run())
    return calls, app


def test_startup_migrates_before_release_seeding(base, monkeypatch):
    _legacy_store(base)
    calls, app = _run_lifespan(monkeypatch, base)
    # Seeding sees the store already migrated: the legacy firmware is an
    # artifact by then, and because a firmware is current, nothing is seeded.
    assert calls == ["migrate", ("seed", [SHA_A], "ok"), "ready"]
    assert app.state.firmware_store.current().version == "0.9.0"


def test_startup_with_a_degraded_store_still_starts(base, monkeypatch):
    _write_generation(base, FW_A, "1.0.0", "build-a")
    _write_generation(base, FW_A, "1.0.1", "build-a2", current=True)
    calls, app = _run_lifespan(monkeypatch, base)
    assert calls == ["migrate", ("seed", [], "degraded"), "ready"]
    assert app.state.firmware_store.migration_report()["state"] == "degraded"


# ── Existing consumers ─────────────────────────────────────────

def test_flash_consumers_still_resolve_the_current_artifact(store):
    store.store(FW_A, "1.0.0", "build-a")
    store.store(FW_B, "2.0.0", "build-b")
    assert store.has_firmware()
    assert store.get_manifest()["sha256"] == SHA_B
    assert store.get_manifest_strict()["version"] == "2.0.0"
    assert store.verify_integrity()["sha256"] == SHA_B
    assert Path(store.binary_path).read_bytes() == FW_B


# ── Routes ─────────────────────────────────────────────────────

class _Response:
    def __init__(self, status_code, headers, content):
        self.status_code = status_code
        self.headers = headers
        self.content = content

    def json(self):
        return json.loads(self.content)


class _FakeDB:
    """Just enough of SQLiteManager for the OTA routes' own queries."""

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
        """)

    def get_connection(self):
        return self._conn


class _RouteClient:
    def __init__(self, app):
        import uvicorn

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._server = uvicorn.Server(uvicorn.Config(
            app, host="127.0.0.1", port=self.port, log_level="critical"))
        self._thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [self._sock]},
            daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            if time.monotonic() >= deadline or not self._thread.is_alive():
                raise RuntimeError("Uvicorn test server did not start")
            time.sleep(0.01)

    def request(self, method, path, body=None, headers=None, timeout=20):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            content = response.read()
            received = {k.lower(): v for k, v in response.getheaders()}
            return _Response(response.status, received, content)
        finally:
            conn.close()

    def get(self, path, headers=None):
        return self.request("GET", path, headers=headers)

    def upload(self, data, version, build_hash, changelog=None):
        boundary = "ngboundary" + uuid.uuid4().hex
        parts = []
        fields = {"version": version, "build_hash": build_hash}
        if changelog is not None:
            fields["changelog"] = changelog
        for name, value in fields.items():
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; "
                f"name=\"{name}\"\r\n\r\n{value}\r\n".encode())
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"firmware\"; "
            "filename=\"firmware.bin\"\r\nContent-Type: application/octet-stream"
            "\r\n\r\n".encode() + data + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        return self.request(
            "POST", "/api/ota/upload", body=b"".join(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})

    def close(self):
        self._server.should_exit = True
        self._thread.join(timeout=10)
        self._sock.close()


@pytest.fixture
def client(store, tmp_path):
    fastapi = pytest.importorskip("fastapi", reason="route tests need FastAPI")
    pytest.importorskip("uvicorn", reason="route tests need Uvicorn")
    from nodegarden.api.deps import get_db
    from nodegarden.ota.api import router

    app = fastapi.FastAPI()
    app.include_router(router)
    app.state.firmware_store = store
    from ota_operation_fixtures import add_node, database
    db = database(tmp_path)
    add_node(db)
    app.dependency_overrides[get_db] = lambda: db
    http_client = _RouteClient(app)
    try:
        yield http_client, store
    finally:
        http_client.close()


def _url(sha):
    return f"/api/ota/artifacts/{sha}.bin"


def test_route_a_stays_downloadable_after_b(client):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    st.store(FW_B, "2.0.0", "build-b")

    r = http.get(_url(SHA_A))
    assert r.status_code == 200
    assert r.content == FW_A
    assert r.headers["etag"] == f'"{SHA_A}"'
    assert r.headers["x-firmware-version"] == "1.0.0"
    assert r.headers["x-build-hash"] == "build-a"
    assert int(r.headers["content-length"]) == len(FW_A)
    assert http.get("/api/ota/firmware.bin").content == FW_B


def test_route_download_of_a_is_unaffected_by_concurrent_publications(client):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    bodies, stop = [], threading.Event()

    def download():
        while not stop.is_set():
            bodies.append(http.get(_url(SHA_A), headers={"Range": "bytes=10-"}))

    readers = [threading.Thread(target=download) for _ in range(3)]
    for reader in readers:
        reader.start()
    for n in range(5):
        st.store(_firmware(seed=60 + n, size=3000 + n), f"6.0.{n}", f"b{n}")
    stop.set()
    for reader in readers:
        reader.join(20)

    assert bodies, "no download ran during the publications"
    for r in bodies:
        assert r.status_code == 206
        assert r.content == FW_A[10:]
        assert r.headers["etag"] == f'"{SHA_A}"'


@pytest.mark.parametrize("header,start,end", [
    ("bytes=0-99", 0, 99), ("bytes=100-", 100, 4095), ("bytes=-100", 3996, 4095),
])
def test_route_artifact_range_returns_206(client, header, start, end):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    st.store(FW_B, "2.0.0", "build-b")
    r = http.get(_url(SHA_A), headers={"Range": header})
    assert r.status_code == 206
    assert r.content == FW_A[start:end + 1]
    assert r.headers["content-range"] == f"bytes {start}-{end}/{len(FW_A)}"


@pytest.mark.parametrize("header", ["bytes=4096-", "bytes=-0"])
def test_route_artifact_unsatisfiable_range_is_416(client, header):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    r = http.get(_url(SHA_A), headers={"Range": header})
    assert r.status_code == 416
    assert r.headers["content-range"] == f"bytes */{len(FW_A)}"


def test_route_artifact_if_range(client):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    match = http.get(_url(SHA_A), headers={"Range": "bytes=5-", "If-Range": f'"{SHA_A}"'})
    assert match.status_code == 206 and match.content == FW_A[5:]
    stale = http.get(_url(SHA_A), headers={"Range": "bytes=5-", "If-Range": f'"{SHA_B}"'})
    assert stale.status_code == 200 and stale.content == FW_A


@pytest.mark.parametrize("name", [
    SHA_A.upper(),                     # only the hub's lowercase form exists
    SHA_A[:-1],                        # 63
    SHA_A + "0",                       # 65
    "current",
    ".incoming-deadbeefdeadbeef",
    "..%2fcurrent.json%00",
    "%2e%2e%2f%2e%2e%2fetc%2fpasswd",
    "..",
], ids=["upper", "short", "long", "word", "staging", "enc-traversal",
        "enc-dotdot", "dotdot"])
def test_route_invalid_artifact_names_are_404(client, name):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    r = http.get(f"/api/ota/artifacts/{name}.bin")
    assert r.status_code == 404
    assert FW_A not in r.content


@pytest.mark.parametrize("path", [
    "/api/ota/artifacts/../current.json",
    "/api/ota/artifacts/../../firmware.bin",
    "/api/ota/artifacts/%2e%2e/manifest.json",
])
def test_route_path_traversal_never_reaches_the_store(client, path):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    conn = http.request("GET", path)
    assert conn.status_code == 404
    assert b"generation" not in conn.content


def test_route_unknown_artifact_is_404(client):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    assert http.get(_url(SHA_B)).status_code == 404


def test_route_corrupted_artifact_fails_closed(client, base):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    st.store(FW_B, "2.0.0", "build-b")
    path = Path(base) / "artifacts" / SHA_A / "firmware.bin"
    _make_writable(path)
    path.write_bytes(b"\xe9" + FW_A[1:-1] + b"\x00")
    r = http.get(_url(SHA_A))
    assert r.status_code == 500
    assert r.json()["detail"]["error"] == "firmware_integrity_failed"
    assert FW_A[1:100] not in r.content


def test_route_corrupted_current_copy_fails_closed(client):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    path = Path(st.binary_path)
    path.write_bytes(FW_A[:-1] + b"\x00")
    r = http.get("/api/ota/firmware.bin", headers={"Range": "bytes=0-9"})
    assert r.status_code == 500
    assert r.json()["detail"]["error"] == "firmware_integrity_failed"


def test_route_releases_descriptors_of_abandoned_artifact_downloads(client):
    http, st = client
    st.store(FW_B, "1.0.0", "build-b")
    http.get(_url(SHA_B))

    def open_descriptors():
        return len(os.listdir("/proc/self/fd"))

    before = open_descriptors()
    for _ in range(30):
        sock = socket.create_connection(("127.0.0.1", http.port), timeout=10)
        sock.sendall(f"GET {_url(SHA_B)} HTTP/1.1\r\nHost: ng\r\n\r\n".encode())
        sock.recv(256)
        sock.close()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and open_descriptors() - before > 2:
        time.sleep(0.2)
    assert open_descriptors() - before <= 2


def test_route_upload_reports_the_artifact_url(client):
    http, st = client
    r = http.upload(FW_A, "1.0.0", "build-a")
    assert r.status_code == 200, r.content
    body = r.json()
    assert body["sha256"] == SHA_A
    assert body["artifact_url"] == _url(SHA_A)
    assert http.get(body["artifact_url"]).content == FW_A


def test_route_upload_identity_conflict_is_409(client):
    http, st = client
    assert http.upload(FW_A, "1.0.0", "build-a").status_code == 200
    assert http.upload(FW_B, "2.0.0", "build-b").status_code == 200

    same_bytes = http.upload(FW_A, "9.9.9", "build-a")
    assert same_bytes.status_code == 409
    assert same_bytes.json()["detail"]["error"] == "firmware_identity_conflict"

    same_identity = http.upload(FW_C, "1.0.0", "build-a")
    assert same_identity.status_code == 409

    assert st.current().sha256 == SHA_B


def test_route_reupload_of_current_is_still_422(client):
    http, st = client
    assert http.upload(FW_A, "1.0.0", "build-a").status_code == 200
    r = http.upload(FW_A, "1.0.0", "build-a")
    assert r.status_code == 422
    assert r.json()["detail"]["error"] == "invalid_firmware"


def test_route_ota_refuses_a_node_without_a_session(client):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")

    status = http.get("/api/ota").json()
    assert all(n["ota_eligible"] is False for n in status["nodes"])
    assert {n["ota_blocked_reason"] for n in status["nodes"]} == {"node_ota_unsupported"}

    r = http.request("POST", "/api/ota/update", body=json.dumps({"node_ids": ["n1"]}),
                     headers={"Content-Type": "application/json"})
    assert r.status_code == 202
    assert r.json()["results"][0]["reason_code"] == "node_ota_unsupported"


def test_route_degraded_store_is_reported_and_only_the_contested_firmware_closes(client, base):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    st.store(FW_B, "2.0.0", "build-b")
    # A downgraded hub re-published A's bytes under another identity.
    _write_generation(base, FW_A, "9.9.9", "other", current=True)
    st.migrate()

    status = http.get("/api/ota")
    assert status.status_code == 200                         # the hub still answers
    body = status.json()
    assert body["artifact_store"]["state"] == "degraded"
    assert body["artifact_store"]["conflicts"][0]["records"][0]["sha256"] == SHA_A
    assert {n["ota_blocked_reason"] for n in body["nodes"]} == {"node_ota_unsupported"}

    for path in ("/api/ota/firmware.bin", _url(SHA_A)):
        r = http.get(path)
        assert r.status_code == 409, path
        assert r.json()["detail"]["error"] == "firmware_identity_conflict"
    assert http.upload(FW_A, "5.0.0", "build-e").status_code == 409

    r = http.get(_url(SHA_B))                                # unrelated: served
    assert r.status_code == 200 and r.content == FW_B
    assert http.upload(FW_C, "3.0.0", "build-c").status_code == 200
    r = http.get("/api/ota/firmware.bin")                    # new current: served
    assert r.status_code == 200 and r.content == FW_C


def test_route_upload_waiting_for_the_store_lock_does_not_block_other_requests(
        client, base, monkeypatch):
    """Another writer (any process) holds the store; the upload must wait for
    it on a worker thread, not on the event loop every other request needs."""
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    holder = os.open(base / ".publish.lock", os.O_RDWR)
    fcntl.flock(holder, fcntl.LOCK_EX)
    waiting = threading.Event()
    real_flock = fcntl.flock

    def announcing(fd, operation):
        if operation == fcntl.LOCK_EX:
            waiting.set()
        return real_flock(fd, operation)

    monkeypatch.setattr(fwstore.fcntl, "flock", announcing)
    result = {}
    uploader = threading.Thread(
        target=lambda: result.update(r=http.upload(FW_B, "2.0.0", "build-b")))
    uploader.start()
    try:
        assert waiting.wait(10), "the upload never reached the store lock"
        time.sleep(0.2)                                       # and is blocked in it
        started = time.monotonic()
        status = http.request("GET", "/api/ota", timeout=5)
        download = http.request("GET", _url(SHA_A), timeout=5)
        elapsed = time.monotonic() - started
        assert status.status_code == 200 and download.content == FW_A
        assert elapsed < 5
        assert uploader.is_alive(), "the upload did not actually wait for the lock"
    finally:
        os.close(holder)                                      # release the writer
        uploader.join(20)
    assert result["r"].status_code == 200
    assert st.current().sha256 == SHA_B
