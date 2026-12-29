"""
Firmware storage.

Two layers, each answering a different question:

* **Artifacts** — "which bytes are these?" Every firmware ever published is
  kept under its own SHA-256, immutable, and stays downloadable by that name
  after later uploads (OTA contract §4).
* **Publication** — "which artifact is current?" Unchanged from H1: a
  generation directory holding the current bytes and manifest, switched by
  the atomic rename of ``current.json``. Flash and every ``binary_path``
  consumer read through this layer, exactly as before.

Filesystem layout:
  /data/firmware/artifacts/<sha256>/firmware.bin     — immutable bytes
  /data/firmware/artifacts/<sha256>/manifest.json    — identity bound at first
                                                       publication
  /data/firmware/generations/<id>/{firmware.bin,manifest.json}
                                                     — current + one grace
                                                       (manifest staged as
                                                       .manifest.json.tmp)
  /data/firmware/current.json                        — the publication pointer
  /data/firmware/.publish.lock                       — serialises writers
  /data/firmware/{firmware.bin,manifest.json}        — pre-H1 layout, read and
                                                       migrated, never written

Storage growth (temporary, until H3-B): artifacts are never deleted, because
nothing yet records which OTA jobs still reference which artifact. Each
distinct upload therefore costs its size (at most one application partition,
1.25 MiB on the classic ESP32) for good, plus at most two generation copies
of the current and previous artifact. Reclaiming artifacts is H3-B's job, once
references exist to decide it.

Records that contradict each other (H1 accepted the same bytes under a second
version, and one version/build_hash with other bytes) are quarantined, not
merged: neither is adopted, deleted, served, flashed or bound to an upload,
and ``migration_report()`` says ``degraded``. Unrelated firmware keeps
working. A scan that cannot complete — or that finds a record it cannot
interpret, whose claims are therefore unknown — says ``failed`` instead, and
then *no* firmware is served, flashed or published until a later scan
completes: an incomplete check proves nothing about what it did not reach.
Either way the rest of the hub keeps running.

What a record *says* and whether its bytes are usable are separate: a record
whose binary is missing or damaged still reserves its identity against every
upload, and still takes part in the contradiction check. A copy (generation,
legacy pair) is only ever removed once an artifact provably holds the same
record and byte-identical, intact, durable bytes.

SHA-256 here is integrity and identity, not provenance: it proves which bytes
these are, not who built them (contract §5).
"""

import fcntl
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import stat
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)

# ESP32 image magic byte
ESP32_IMAGE_MAGIC = 0xE9

# ── Generation layout ──────────────────────────────────────────
# The current artifact is named by a pointer file, and the bytes and the
# metadata that describe them live together inside one immutable generation
# directory. Publication is the atomic rename of the pointer, so the switch
# from one artifact to the next is a single filesystem operation.
#
# Two independent renames — one for the binary, one for the manifest — could
# not do this. A crash between them left new bytes paired with the previous
# checksum, and the checksum is the OTA integrity authority: a node would have
# downloaded firmware that could not match what the hub told it to expect.
_POINTER_NAME = "current.json"
_GENERATIONS_DIR = "generations"
_POINTER_SCHEMA = "nodegarden/firmware-pointer/1"

# Legacy flat layout, still read so an upgraded hub does not lose the artifact
# it already had. Never written any more.
_LEGACY_BINARY = "firmware.bin"
_LEGACY_MANIFEST = "manifest.json"
# A generation manifest while it is written; renamed once complete.
_MANIFEST_STAGING = ".manifest.json.tmp"

# Generation ids are minted here and never derived from anything a client
# sends, so no request can steer a path.
_GENERATION_ID_RE = re.compile(r"^[0-9a-f]{32}$")

# version and build_hash as the firmware itself defines them (FW_VERSION, the
# git short hash with an optional "-dirty"): visible ASCII, no whitespace.
_METADATA_TOKEN_MAX = 128
_METADATA_TOKEN_RE = re.compile(r"[\x21-\x7e]{1,%d}" % _METADATA_TOKEN_MAX)

# ── Artifact layout ────────────────────────────────────────────
# Content-addressed: the directory name is the SHA-256 the hub computed over
# the bytes it received, never a value a client supplied. An artifact
# directory is complete before it gets that name (one rename from an
# ``.incoming-*`` staging directory), so a crash leaves either nothing or a
# whole artifact under it.
_ARTIFACTS_DIR = "artifacts"
_ARTIFACT_SCHEMA = "nodegarden/firmware-artifact/1"
_INCOMING_PREFIX = ".incoming-"
_PUBLISH_LOCK_NAME = ".publish.lock"
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class FirmwareIdentityConflict(ValueError):
    """An upload contradicts the identity an existing artifact already has.

    Either the same bytes arrive under another version/build_hash, or the same
    version/build_hash arrives with other bytes. Both would make "the node now
    reports X" ambiguous, so neither is merged or silently accepted.
    """


class FirmwareManifestError(RuntimeError):
    """The stored firmware artifact exists but is not safely describable."""


class FirmwareIntegrityError(RuntimeError):
    """The stored firmware cannot be vouched for, so it is not handed out.

    Most often: the stored binary no longer matches the manifest that
    describes it. The subclasses below are the other reasons. Every consumer
    that hands bytes to a node (OTA routes, USB flash plan, Web Serial
    artifact) refuses on this one class. Raised before a flash, never during
    one. Messages are user-safe.
    """


class FirmwareIdentityContested(FirmwareIntegrityError):
    """Records already on this hub contradict each other about this firmware.

    Found when the store is scanned (startup migration, every upload): two
    records disagree on which identity some bytes have, or on which bytes an
    identity names. Neither record is adopted, deleted, served or flashed
    until an operator resolves it; unrelated firmware keeps working.
    """


class FirmwareStoreUnverified(FirmwareIntegrityError):
    """The store could not be completely checked for contradicting records.

    Until a scan completes, no firmware is known to be uncontested, so none
    is served, flashed or published. The rest of the hub is unaffected.
    """


class FirmwareArtifactUnreadable(OSError):
    """Storage could not say whether an artifact exists or what it holds.

    Raised only by ``open_artifact_strict``: an I/O or permission error, or
    a store whose artifacts directory is not there (an unmounted volume) —
    as opposed to an artifact proven absent. Nothing follows from it but
    "not now". An ``OSError``, because storage is what failed.
    """


_UNREADABLE = "The stored firmware could not be read from storage right now."


class FirmwareStoreCheckFailed(OSError):
    """A publication was refused because the store check could not complete.

    The writer-side counterpart of ``FirmwareStoreUnverified``. An
    ``OSError``, because storage is what failed, and so every caller that
    handles storage failure (release seeding, the upload route) handles it.
    """


class FirmwarePublicationUncertain(OSError):
    """The pointer switch happened, but its durability could not be confirmed.

    The new firmware is current and visible; whether it would survive a power
    cut is unknown, because the directory fsync after the switch failed. Not
    rolled back — the switch may already be on the medium, and undoing it
    blindly could be just as wrong. An ``OSError`` so that every caller that
    handles storage failure (release seeding, the upload route) treats it as
    one rather than as a confirmed publication.
    """

    def __init__(self, manifest: dict):
        super().__init__(
            "Firmware %s/%s is published, but the storage did not confirm "
            "that the publication is durable" % (
                manifest.get("version"), manifest.get("build_hash")))
        self.manifest = manifest


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fsync_dir(path: str, strict: bool = False) -> bool:
    """Make a directory's entries durable.

    A renamed file is only as durable as the directory that names it. Without
    this the pointer switch could be lost by a power cut that the binary
    survived, which is the same divergence in the other direction.

    ``strict`` is for every fsync that comes before the step that makes
    something visible: failing there still aborts cleanly, so a medium that
    cannot confirm durability yields a failed upload rather than one reported
    as stored. After the pointer switch nothing can be undone, so that fsync
    stays lenient and a failure is logged: the publication is visible, but its
    survival of a power cut is unconfirmed — which the caller learns from the
    False return and must report.

    Every failure counts, EINVAL and ENOTSUP included. A filesystem that
    cannot fsync a directory cannot confirm that a rename survives a power
    cut, and reporting that as success would be exactly the unconfirmed
    publication this function exists to rule out.
    """
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        if strict:
            raise
        log.error("Could not open %s to make it durable", path)
        return False
    try:
        os.fsync(fd)
    except OSError as exc:
        if strict:
            raise
        log.error("Could not make %s durable: %s", path, exc)
        return False
    finally:
        os.close(fd)
    return True


def _fsync_file(path: str) -> None:
    """Confirm an existing file's contents are on the medium. Strict."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _mkdir_durable(path: str, reconfirm: bool = False) -> None:
    """Create a directory and any missing parents, each one durably named.

    A new directory is an entry in its parent, and an fsync *inside* it does
    not make that entry durable. Without the parent's fsync, a power cut could
    keep a pointer or an artifact name while losing the directory under it.

    ``reconfirm`` is for the store root. That a directory exists proves its
    name is visible, not that it reached the medium: a creation whose parent
    fsync failed leaves exactly such a name, and a restart forgets that it
    did. So every name from ``path`` up to its filesystem's mount point is
    confirmed on each call, created now or not; the mount point's own name is
    not on this filesystem. Directories *inside* the root need no
    reconfirming: they are entries in the root, which every publication
    fsyncs after naming anything in it.
    """
    chain = []
    probe = os.path.abspath(path)
    while not os.path.isdir(probe) or (reconfirm and not os.path.ismount(probe)):
        chain.append(probe)
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    for directory in reversed(chain):
        if not os.path.isdir(directory):
            try:
                os.mkdir(directory)
            except FileExistsError:
                pass
        _fsync_dir(os.path.dirname(directory), strict=True)


class _NotJson(Exception):
    """A metadata file exists but is not JSON text."""


def _read_json(path: str) -> object:
    """Decode one of the store's JSON files. Every metadata read goes here.

    Raises ``FileNotFoundError`` when there is no file, ``_NotJson`` when
    there is one that does not decode — invalid UTF-8 included, which
    ``json`` reports as a ``UnicodeDecodeError`` rather than a
    ``JSONDecodeError`` — and any other ``OSError`` when it cannot be read.
    One decoder, so no reader can forget a failure mode the others handle.
    """
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (ValueError, RecursionError) as exc:
        raise _NotJson(str(exc)) from exc


def _read_manifest(path: str) -> dict | None:
    """A manifest, or None when there is none, it is not one, or it cannot
    be read. Lenient, for decisions that fail safe on None (pruning); the
    store scan reads through ``_load_record`` instead.
    """
    try:
        manifest = _read_json(path)
    except (OSError, _NotJson):
        return None
    return manifest if isinstance(manifest, dict) else None


def _record_problem(record: object) -> str | None:
    """Why a firmware record cannot be interpreted, or None if it can.

    Checked before any field is hashed, put in a set or compared as an
    identity: a record of the wrong shape is not "some other firmware", it is
    a record nobody can say anything about — and so it may not be skipped
    either, because what it would have reserved is unknown.
    """
    if not isinstance(record, dict):
        return "not a JSON object"
    sha256 = record.get("sha256")
    if not isinstance(sha256, str) or not SHA256_RE.match(sha256):
        return "no usable sha256"
    for field in ("version", "build_hash"):
        value = record.get(field)
        if not isinstance(value, str) or not value:
            return f"no usable {field}"
    if not isinstance(record.get("changelog"), (str, type(None))):
        return "changelog is neither text nor null"
    size = record.get("file_size")
    if size is not None and (type(size) is not int or size < 0):
        return "file_size is not a byte count"
    if not isinstance(record.get("uploaded_at"), (str, type(None))):
        return "uploaded_at is not text"
    return None


def _load_record(path: str) -> tuple[dict | None, str | None]:
    """A record from the store scan: ``(record, None)``, ``(None, why)`` when
    the file exists but cannot be interpreted, or ``(None, None)`` when there
    is no file. A file that cannot be *read* (EIO, EACCES) raises: the scan
    is then incomplete, which is a different outcome again.
    """
    try:
        record = _read_json(path)
    except FileNotFoundError:
        return None, None
    except _NotJson:
        return None, "not valid JSON"
    problem = _record_problem(record)
    return (None, problem) if problem else (record, None)


def _listdir(path: str) -> list[str]:
    """Entries of a directory that may legitimately not exist yet.

    Any other failure raises: the store scan must not mistake a directory it
    could not read for an empty one.
    """
    try:
        return os.listdir(path)
    except FileNotFoundError:
        return []


def _identity(record: dict) -> tuple:
    return (record.get("version"), record.get("build_hash"))


def _changelog_of(record: dict) -> str | None:
    """A record's changelog as identity compares it.

    A missing key and an explicit null are the same "no changelog" (pre-H1
    manifests may lack the key). Any text is a changelog, and text against
    no changelog is a difference like any other: the published metadata is
    part of what an artifact is, and is never filled in or replaced later.
    """
    return record.get("changelog")


def _contradiction(a: dict, b: dict) -> str | None:
    """Why two firmware records cannot both be true, or None if they can.

    The rule an upload is held to, applied to records already on disk: one
    SHA-256 has one identity, and one identity names one SHA-256.
    """
    same_bytes = a.get("sha256") == b.get("sha256")
    same_identity = _identity(a) == _identity(b)
    if same_bytes and not same_identity:
        return "the same bytes under two version/build_hash identities"
    if same_identity and not same_bytes:
        return "one version/build_hash naming two different binaries"
    if same_bytes and _changelog_of(a) != _changelog_of(b):
        return "the same bytes with two different changelogs"
    return None


def _describe(source: str, record: dict | None) -> dict:
    record = record if isinstance(record, dict) else {}
    text = lambda key: record.get(key) if isinstance(record.get(key), str) else None  # noqa: E731
    return {"source": source, "sha256": text("sha256"),
            "version": text("version"), "build_hash": text("build_hash")}


@dataclass(frozen=True)
class _MigrationFindings:
    """What the last scan of the store found. Replaced whole, never mutated."""

    state: str                    # not_run | ok | degraded | failed
    conflicts: tuple = ()
    shas: frozenset = frozenset()
    identities: frozenset = frozenset()
    at: float = 0.0               # time.monotonic() of a failed scan
    # (sha256, (version, build_hash), changelog) of every record on disk,
    # whether or not its bytes are still there and intact. What a record
    # *says* reserves that identity; whether its bytes can be served is a
    # separate question. An upload is held to all of them.
    reserved: tuple = ()


# A failed scan is retried by the next upload or restart at once, and by the
# next firmware hand-out once this long has passed — often enough to recover
# by itself from a transient storage fault, rarely enough that a store that
# stays broken is not rescanned on every request.
_RESCAN_INTERVAL = 30.0


# ── Byte ranges ────────────────────────────────────────────────
# NodeGarden parses Range itself rather than delegating to the web framework.
#
# The hub pins `fastapi>=0.115,<1.0` and does not constrain Starlette at all,
# so the transfer semantics of a framework FileResponse are whatever the
# resolver happened to choose at image build time. This repository already
# learned that lesson from esptool, which "silently drifted between 5.3.0 and
# 5.3.1 across images". A node resuming a download over bad WiFi is not a good
# place to discover that an unpinned dependency changed its mind, so the rules
# below are the hub's own and are covered by the hub's own tests.
#
# Nothing here touches the filesystem or imports a web framework: it is pure
# arithmetic over a header string and a length, which is what makes it
# exhaustively testable.

# Returned when the Range header names nothing this artifact can satisfy.
UNSATISFIABLE = object()

# RFC 9110 positions are 1*DIGIT, and DIGIT is ASCII 0-9 only. str.isdigit()
# also accepts superscripts, which int() then refuses, and other scripts'
# digits, which int() quietly accepts — the first turned a malformed header
# into a 500, the second served a range the client never wrote.
_RANGE_POSITION_RE = re.compile(r"[0-9]+")


def _range_position(text: str) -> int | None:
    """An RFC 9110 byte position, or None when ``text`` is not one."""
    if not _RANGE_POSITION_RE.fullmatch(text):
        return None
    try:
        return int(text)
    except ValueError:
        # Past Python's integer-string limit. No artifact is that large, and
        # an ignorable Range is answered with the whole artifact, never a 500.
        return None


@dataclass(frozen=True)
class ByteRange:
    """One inclusive byte range, already clamped to the artifact."""

    start: int
    end: int

    @property
    def length(self) -> int:
        return self.end - self.start + 1

    def content_range(self, total: int) -> str:
        return f"bytes {self.start}-{self.end}/{total}"


def parse_byte_range(header: str | None, total: int):
    """Resolve a Range header against an artifact of ``total`` bytes.

    Returns one of:

    * ``None``        — serve the whole artifact with 200. Used both when no
                        Range was sent and when a Range was sent that this
                        server declines to honour. RFC 9110 permits ignoring a
                        Range that is unsatisfiable-as-written or that uses an
                        unknown unit, and answering 200 is always safe: a
                        client that asked for part and received the whole
                        thing can still complete.
    * ``ByteRange``   — serve that slice with 206.
    * ``UNSATISFIABLE`` — the range was well formed and asked for bytes that
                        do not exist, which is the one case RFC 9110 says must
                        be refused with 416 rather than quietly widened.

    Multi-range requests are deliberately ignored rather than answered. This
    server does not implement `multipart/byteranges`, and claiming a format it
    cannot produce would be worse than declining: a resumable single-range
    download is all Phase 1 needs.
    """
    if not header:
        return None

    value = header.strip()
    if not value.lower().startswith("bytes="):
        # Unknown unit. RFC 9110: ignore it.
        return None
    spec = value[len("bytes="):].strip()
    if not spec or "," in spec:
        # Empty, or multi-range which this server does not produce.
        return None
    if spec.count("-") != 1:
        return None

    first, _, last = spec.partition("-")
    first, last = first.strip(), last.strip()

    # A zero-length artifact can satisfy no range at all.
    if total <= 0:
        return UNSATISFIABLE

    if not first:
        # Suffix form: bytes=-N, the final N bytes.
        suffix = _range_position(last)
        if suffix is None:
            return None
        if suffix == 0:
            # "the last zero bytes" is well formed and unsatisfiable.
            return UNSATISFIABLE
        start = max(0, total - suffix)
        return ByteRange(start, total - 1)

    start = _range_position(first)
    if start is None:
        return None

    if not last:
        # Open-ended: bytes=N-
        if start >= total:
            return UNSATISFIABLE
        return ByteRange(start, total - 1)

    end = _range_position(last)
    if end is None:
        return None

    if end < start:
        # Reversed and therefore malformed; ignore rather than refuse.
        return None
    if start >= total:
        return UNSATISFIABLE
    # An end past EOF is legal and clamps.
    return ByteRange(start, min(end, total - 1))


def stream_fd(fd: int, start: int, length: int, chunk: int = 65536):
    """Yield ``length`` bytes from ``start`` of an already-open descriptor.

    The descriptor, not the path, is a response's hold on one generation. A
    superseded generation is unlinked while requests that resolved it may
    still be in flight; on Linux an open descriptor keeps reading the bytes it
    was opened on regardless, so a response that opened before the unlink is
    unaffected by it. Callers therefore open first and stream second.

    ``pread`` rather than seek-and-read because the offset is carried here and
    never in shared descriptor state.

    Does **not** close ``fd``. Closing belongs to whoever can tell that the
    reader has finished or gone away, and a generator cannot: a client that
    disappears mid-download leaves this one suspended at a yield, to be closed
    whenever the collector gets round to it. On a hub serving a fleet over bad
    WiFi that is a descriptor leak in all but name. The response owns the
    descriptor — see ``ota.api._ArtifactResponse``.
    """
    remaining = length
    offset = start
    while remaining > 0:
        data = os.pread(fd, min(chunk, remaining), offset)
        if not data:
            break
        offset += len(data)
        remaining -= len(data)
        yield data


def _hash_fd(fd: int, chunk: int = 65536) -> str:
    """SHA-256 of everything behind a descriptor, without moving its offset.

    Verifying through the descriptor a response will stream from is what makes
    the check cover the bytes actually sent, rather than whatever a second open
    of the same path might find.
    """
    digest = hashlib.sha256()
    offset = 0
    while True:
        data = os.pread(fd, chunk, offset)
        if not data:
            return digest.hexdigest()
        digest.update(data)
        offset += len(data)


def _verify_fd(fd: int, sha256: object, file_size: object) -> None:
    """Refuse a descriptor whose bytes are not the artifact they claim to be."""
    if not isinstance(sha256, str) or not SHA256_RE.match(sha256):
        raise FirmwareIntegrityError(
            "The stored firmware manifest carries no usable checksum.")
    if isinstance(file_size, int) and os.fstat(fd).st_size != file_size:
        raise FirmwareIntegrityError(
            "The stored firmware binary does not match its recorded size.")
    if _hash_fd(fd) != sha256:
        raise FirmwareIntegrityError(
            "The stored firmware binary does not match its recorded checksum.")


@dataclass(frozen=True)
class StoredArtifact:
    """One content-addressed artifact: its immutable manifest and its bytes."""

    sha256: str
    binary_path: str
    manifest: dict

    @property
    def version(self) -> str:
        return self.manifest.get("version", "")

    @property
    def build_hash(self) -> str:
        return self.manifest.get("build_hash", "")

    @property
    def etag(self) -> str:
        return f'"{self.sha256}"'


@dataclass(frozen=True)
class FirmwareArtifact:
    """One coherent resolution of the current artifact.

    Bytes and metadata are read through a single pointer resolution, so a
    caller holding this object cannot combine the checksum of one generation
    with the bytes of another — which is the whole point. A replacement that
    lands mid-request simply means the next request resolves the new
    generation; the in-flight one keeps serving the generation it already
    named, because the directory it points at is immutable.
    """

    generation: str
    binary_path: str
    manifest: dict

    @property
    def version(self) -> str:
        return self.manifest.get("version", "")

    @property
    def build_hash(self) -> str:
        return self.manifest.get("build_hash", "")

    @property
    def sha256(self) -> str:
        return self.manifest.get("sha256", "")

    @property
    def size(self) -> int:
        """The size actually on disk, not the size the manifest claims."""
        return os.path.getsize(self.binary_path)

    @property
    def etag(self) -> str:
        """Strong validator derived from the hub-computed SHA256.

        The checksum is the integrity authority, so it is also the identity of
        the bytes. Different bytes therefore always mean a different ETag, and
        the same artifact always presents the same ETag whether it is answering
        200 or 206.
        """
        return f'"{self.sha256}"'


@dataclass(frozen=True)
class _Resolution:
    """What the pointer names, as far as it can be interpreted.

    ``published``: something was published here, usable or not — a pointer
    file, or a pre-generation flat pair. ``artifact``: set only for a binary
    beside a record of the documented shape (``_record_problem``); its bytes
    are not verified here. ``problem``: why a published current firmware
    cannot be interpreted (pointer or manifest present but unreadable,
    undecodable or malformed); None when it can, or when files are missing.
    """

    published: bool
    artifact: FirmwareArtifact | None = None
    problem: str | None = None


# The current firmware's metadata as the status API reports it. All of them
# are validated by ``_record_problem``; the last three may be null, because
# historical records need not carry them.
_STATUS_FIELDS = ("version", "build_hash", "sha256", "file_size",
                  "uploaded_at", "changelog")


class FirmwareStore:
    """Manages the current firmware binary and manifest."""

    def __init__(self, base_path: str):
        self._base_path = base_path
        self._pointer_path = os.path.join(base_path, _POINTER_NAME)
        self._generations_path = os.path.join(base_path, _GENERATIONS_DIR)
        # Legacy flat paths, read as a fallback so an existing install keeps
        # the artifact it already has. Never written.
        self._legacy_binary = os.path.join(base_path, _LEGACY_BINARY)
        self._legacy_manifest = os.path.join(base_path, _LEGACY_MANIFEST)
        # Resolving names a generation; opening holds one. Between those two
        # steps a reader owns nothing that pruning has to respect, so the two
        # steps are made indivisible with respect to pruning — and with
        # respect to nothing else, because publication writes megabytes and a
        # node's download must not wait behind it.
        self._prune_lock = threading.Lock()
        # Set by every scan (``migrate``, every upload). Read without a lock:
        # it is one immutable object, replaced whole.
        self._findings = _MigrationFindings("not_run")

    # ── Resolution ─────────────────────────────────────────────
    # Every read goes through here, once. This is the narrowest place that can
    # guarantee bytes and metadata describe the same artifact, so it is the
    # only place that decides what "current" means.

    def _read_pointer(self) -> str | None:
        try:
            pointer = _read_json(self._pointer_path)
        except (OSError, _NotJson):
            return None
        if not isinstance(pointer, dict):
            return None
        generation = pointer.get("generation")
        if not isinstance(generation, str):
            return None
        # The id was minted by this class; anything else is not ours and is
        # refused rather than joined onto a path.
        if not _GENERATION_ID_RE.match(generation):
            return None
        return generation

    def _current_paths(self) -> tuple[str, str, str] | None:
        """``(generation, binary, manifest)`` the pointer names, or None when
        a pointer file exists but names nothing this store minted.

        Only the *absence* of a pointer falls back to the pre-generation flat
        layout. A pointer that cannot be interpreted is not an absent one:
        reading it as absent would quietly serve whatever legacy pair is
        still beside it, which is not what was published last.
        """
        generation = self._read_pointer()
        if generation is not None:
            gen_dir = os.path.join(self._generations_path, generation)
            return (generation, os.path.join(gen_dir, _LEGACY_BINARY),
                    os.path.join(gen_dir, _LEGACY_MANIFEST))
        if os.path.lexists(self._pointer_path):
            return None
        return "legacy", self._legacy_binary, self._legacy_manifest

    def _resolve_current(self) -> _Resolution:
        """The one interpretation of "current" every reader shares.

        Decoding, shape and presence are decided here once, so no consumer
        can meet a current record of the wrong shape or an undecodable file:
        it gets an artifact whose record is interpretable, or none.
        """
        paths = self._current_paths()
        if paths is None:
            return _Resolution(True, problem="its pointer cannot be interpreted")
        generation, binary, manifest_path = paths
        published = generation != "legacy" or any(
            os.path.lexists(p) for p in (binary, manifest_path))
        if not os.path.exists(binary) or not os.path.exists(manifest_path):
            return _Resolution(published)
        try:
            manifest = _read_json(manifest_path)
        except FileNotFoundError:
            return _Resolution(published)
        except _NotJson:
            return _Resolution(True, problem="its manifest is not valid JSON")
        except OSError:
            return _Resolution(True, problem="its manifest cannot be read")
        problem = _record_problem(manifest)
        if problem:
            return _Resolution(True, problem=f"its manifest is malformed ({problem})")
        return _Resolution(True, FirmwareArtifact(generation, binary, manifest))

    def current(self) -> FirmwareArtifact | None:
        """Resolve the current artifact coherently, or return None.

        One pointer read, then both paths come from the same immutable
        generation directory. Callers that need bytes *and* metadata should
        use this rather than pairing ``binary_path`` with ``get_manifest()``,
        because those are two resolutions and a replacement can land between
        them.

        None also when something is published but cannot be interpreted —
        ``has_firmware()`` tells that apart from an empty store, and every
        hand-out path refuses it explicitly. The record returned is of the
        documented shape; its bytes are verified only by the hand-out paths.
        """
        return self._resolve_current().artifact

    def _unusable_current(self) -> str | None:
        """Why the published current firmware cannot be interpreted, if so.

        Asked only after ``current()`` found nothing usable, to choose the
        refusal; whatever this second resolution finds, nothing is served
        from it.
        """
        return self._resolve_current().problem

    def open_current(self) -> tuple[FirmwareArtifact, int] | None:
        """Resolve the current artifact **and** open its bytes, as one act.

        Returns ``(artifact, fd)``, or ``None`` when nothing is published. The
        caller owns the descriptor and must close it.

        ``current()`` alone is not enough for anything that reads the bytes
        later. It returns a path inside a generation directory, and
        publication reclaims superseded generations: a caller that resolved,
        returned, and only then opened could find the directory unlinked
        underneath it. Two uploads in quick succession are enough, because the
        grace buffer spares exactly one generation.

        Holding the prune lock across resolve-and-open removes the window
        rather than narrowing it. Once the descriptor exists the lock is no
        longer needed — an open file on Linux survives the unlink of its last
        name — so a download proceeds with nothing held, however long it takes.

        The bytes behind the descriptor are verified against the manifest's
        size and SHA-256 before it is returned, outside the lock. A mismatch
        raises ``FirmwareIntegrityError`` and the descriptor is closed: an
        artifact that is not what its checksum says is never served. Firmware
        whose records on this hub contradict each other raises
        ``FirmwareIdentityContested`` instead, and any firmware while the store
        could not be fully checked raises ``FirmwareStoreUnverified``.
        """
        self._refuse_unverified()       # may scan; never under the prune lock
        with self._prune_lock:
            artifact = self.current()
            if artifact is None:
                problem = self._unusable_current()
                if problem:
                    raise FirmwareIntegrityError(
                        "The current firmware cannot be interpreted "
                        f"({problem}), so this hub cannot say which firmware "
                        "it is.")
                return None
            try:
                fd = os.open(artifact.binary_path, os.O_RDONLY)
            except OSError:
                return None
        try:
            self._refuse_contested(artifact.manifest)
            _verify_fd(fd, artifact.sha256, artifact.manifest.get("file_size"))
        except BaseException:
            os.close(fd)
            raise
        return artifact, fd

    # ── Content-addressed artifacts ────────────────────────────

    def _artifact_dir(self, sha256: str) -> str:
        # Only ever joined after SHA256_RE has matched, so no request can
        # steer this path.
        return os.path.join(self._base_path, _ARTIFACTS_DIR, sha256)

    def get_artifact(self, sha256: str) -> StoredArtifact | None:
        """The artifact stored under ``sha256``, unverified, or None."""
        if not isinstance(sha256, str) or not SHA256_RE.match(sha256):
            return None
        art_dir = self._artifact_dir(sha256)
        binary = os.path.join(art_dir, _LEGACY_BINARY)
        try:
            manifest = _read_json(os.path.join(art_dir, _LEGACY_MANIFEST))
        except (OSError, _NotJson):
            return None
        if _record_problem(manifest) or manifest.get("sha256") != sha256:
            return None
        if not os.path.isfile(binary):
            return None
        return StoredArtifact(sha256, binary, manifest)

    def open_artifact(self, sha256: str) -> tuple[StoredArtifact, int] | None:
        """Open one artifact by its SHA-256 and verify it, as one act.

        Returns ``(artifact, fd)`` or None when no such artifact exists. The
        caller owns the descriptor. Artifacts are never removed, so unlike
        ``open_current`` no lock is needed between resolving and opening.
        Raises ``FirmwareIntegrityError`` when the bytes on disk are not the
        ones the name promises, and ``FirmwareIdentityContested`` when records
        on this hub disagree about what they are.
        """
        self._refuse_unverified()       # before the lookup: no 404 vs 503 oracle
        artifact = self.get_artifact(sha256)
        if artifact is None:
            return None
        try:
            fd = os.open(artifact.binary_path, os.O_RDONLY)
        except OSError:
            return None
        try:
            self._refuse_contested(artifact.manifest)
            _verify_fd(fd, sha256, artifact.manifest.get("file_size"))
        except BaseException:
            os.close(fd)
            raise
        return artifact, fd

    def open_artifact_strict(
            self, sha256: str) -> tuple[StoredArtifact, int] | None:
        """``open_artifact`` for a caller that acts on absence permanently.

        ``open_artifact`` answers None for anything it cannot read, which is
        right for a download (404, try again later). OTA delivery instead
        fails an operation whose bound artifact is gone, so it must never
        mistake a storage error for absence. Here None means **proven
        absent**: the artifacts directory is there and the artifact's record
        or binary is not. A storage error raises
        ``FirmwareArtifactUnreadable``; a record that does not describe the
        artifact, or bytes that do not match it, raise
        ``FirmwareIntegrityError`` (contested and unverified as for
        ``open_artifact``). The caller owns the returned descriptor.
        """
        self._refuse_unverified()
        if not isinstance(sha256, str) or not SHA256_RE.match(sha256):
            return None
        art_dir = self._artifact_dir(sha256)
        record = os.path.join(art_dir, _LEGACY_MANIFEST)
        try:
            manifest = _read_json(record)
        except (FileNotFoundError, NotADirectoryError):
            self._require_artifacts_dir()
            return None
        except OSError as exc:
            raise FirmwareArtifactUnreadable(_UNREADABLE) from exc
        except _NotJson as exc:
            raise FirmwareIntegrityError(
                "The stored firmware record cannot be read as a record.") from exc
        if _record_problem(manifest) or manifest.get("sha256") != sha256:
            raise FirmwareIntegrityError(
                "The stored firmware record does not describe this artifact.")
        binary = os.path.join(art_dir, _LEGACY_BINARY)
        try:
            fd = os.open(binary, os.O_RDONLY)
        except FileNotFoundError:
            # The store can vanish between reading the record and opening
            # the binary: missing is proven only while both are still there.
            self._require_artifacts_dir()
            try:
                os.stat(record)
            except OSError as exc:
                raise FirmwareArtifactUnreadable(_UNREADABLE) from exc
            return None
        except OSError as exc:
            raise FirmwareArtifactUnreadable(_UNREADABLE) from exc
        try:
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise FirmwareIntegrityError(
                        "The stored firmware binary is not a regular file.")
                self._refuse_contested(manifest)
                _verify_fd(fd, sha256, manifest.get("file_size"))
            except OSError as exc:
                raise FirmwareArtifactUnreadable(_UNREADABLE) from exc
        except BaseException:
            os.close(fd)
            raise
        return StoredArtifact(sha256, binary, manifest), fd

    def _require_artifacts_dir(self) -> None:
        """Absence is only proven inside a store that is there."""
        try:
            present = stat.S_ISDIR(os.stat(
                os.path.join(self._base_path, _ARTIFACTS_DIR)).st_mode)
        except OSError as exc:
            raise FirmwareArtifactUnreadable(_UNREADABLE) from exc
        if not present:
            raise FirmwareArtifactUnreadable(_UNREADABLE)

    def list_artifacts(self) -> list[StoredArtifact]:
        """Every stored artifact, oldest publication first. Unverified."""
        try:
            names = os.listdir(os.path.join(self._base_path, _ARTIFACTS_DIR))
        except OSError:
            return []
        found = [a for a in map(self.get_artifact, names) if a is not None]
        return sorted(found, key=lambda a: (a.manifest.get("uploaded_at") or "",
                                            a.sha256))

    def describe_artifacts(self) -> list[dict] | None:
        """Stored, uncontested metadata only. None if the listing failed.

        list_artifacts() intentionally treats I/O errors like missing records.
        A visible library must distinguish a failed read from an empty store.
        Reuse the strict record scan, without reading any firmware bytes.
        """
        try:
            self._refuse_unverified()
            records, problems = self._scan_artifacts()
            if problems:
                return None
            entries = []
            for sha, record in records:
                path = os.path.join(self._artifact_dir(sha), _LEGACY_BINARY)
                try:
                    self._refuse_contested(record)
                    if not stat.S_ISREG(os.stat(path).st_mode):
                        continue
                except (FileNotFoundError, FirmwareIdentityContested):
                    continue
                entries.append({k: record.get(k) for k in _STATUS_FIELDS})
        except (OSError, FirmwareIntegrityError):
            return None
        # _scan_artifacts already breaks ties by SHA. Missing dates come last.
        return sorted(entries, key=lambda e: e["uploaded_at"] or "", reverse=True)

    def read_for_flash(self) -> tuple[dict, bytes]:
        """The current firmware for a USB flash: ``(manifest, bytes)``.

        Resolved, gated, verified and read as one act. The flash plan carries
        these exact bytes to every executor, so what was verified is what is
        written — a publication landing between plan and write cannot swap
        them, and no second resolution can pair one generation's checksum
        with another's bytes. Raises ``FirmwareIntegrityError`` (or one of
        its subclasses: contested, unverified store) with a user-safe message.
        """
        opened = self.open_current()
        if opened is None:
            raise FirmwareIntegrityError(
                "The stored firmware binary could not be read from this hub.")
        artifact, fd = opened
        try:
            data = b"".join(stream_fd(fd, 0, os.fstat(fd).st_size))
        finally:
            os.close(fd)
        # Verified through the descriptor already; hashing the bytes actually
        # read closes even the gap between that hash and this read.
        if hashlib.sha256(data).hexdigest() != artifact.sha256:
            raise FirmwareIntegrityError(
                "The stored firmware binary does not match its recorded "
                "checksum. Upload the firmware again before flashing.")
        return artifact.manifest, data

    def servable_artifact(self, sha256: str | None = None) -> StoredArtifact | None:
        """An artifact that is safe to serve *by path*, or None.

        Gated and verified like ``open_artifact``, and its path is the
        content-addressed copy: immutable and never deleted, so a later
        publication can neither change nor remove what the path names.
        ``None`` selects the current firmware. For routes that hand a path
        to a file response (Web Serial, the flash download alias).
        """
        if sha256 is None:
            opened = self.open_current()
            if opened is None:
                return None
            os.close(opened[1])
            sha256 = opened[0].sha256
        opened = self.open_artifact(sha256)
        if opened is None:
            return None
        os.close(opened[1])
        return opened[0]

    @property
    def binary_path(self) -> str:
        """Path to the current binary.

        Retained for existing callers and tests. It is **not** a way to hand
        firmware to a node: it is neither verified nor gated, and the
        generation it names can be superseded the moment after. Flashing
        reads through ``read_for_flash``, serving through ``open_current``,
        ``open_artifact`` or ``servable_artifact``.
        """
        artifact = self.current()
        if artifact is not None:
            return artifact.binary_path
        # Nothing published yet: report where a legacy artifact would be, so
        # existing "does this path exist" callers behave exactly as before.
        return self._legacy_binary

    def has_firmware(self) -> bool:
        """Whether firmware was published here — usable or not.

        False only for a store nothing was ever published to. A current
        firmware whose bytes or record are damaged is still the one this hub
        holds: the bundled release seeds an *empty* store only and must not
        replace it, and flash reports it as damaged rather than as missing.
        """
        return self.current() is not None or self._resolve_current().published

    def get_manifest(self) -> dict | None:
        """The current record, of the documented shape, or None. Permissive:
        the store's scan state and the bytes are not checked."""
        artifact = self.current()
        return artifact.manifest if artifact is not None else None

    def describe_current(self) -> dict:
        """The current firmware as the status API may report it.

        ``state`` is ``available``, ``absent`` (nothing published) or
        ``unavailable`` (published, but nothing this hub can vouch for), and
        ``firmware`` holds the record's ``_STATUS_FIELDS`` only when
        available. Available needs a completed scan, a record of the
        documented shape and firmware no contradiction involves — the same
        conditions every hand-out path checks before verifying the bytes. A
        record that fails them is withheld whole rather than reported field
        by field. Metadata only: the bytes are verified on every hand-out.
        """
        findings = self._checked_findings()     # may scan, like every gate
        artifact = self.current()
        if artifact is None:
            state = "unavailable" if self.has_firmware() else "absent"
            return {"state": state, "firmware": None}
        record = artifact.manifest
        if (findings.state not in ("ok", "degraded")
                or record["sha256"] in findings.shas
                or _identity(record) in findings.identities):
            return {"state": "unavailable", "firmware": None}
        return {"state": "available",
                "firmware": {field: record.get(field) for field in _STATUS_FIELDS}}

    def get_manifest_strict(self) -> dict | None:
        """Return a usable manifest, or fail on incomplete/corrupt storage.

        The permissive ``get_manifest`` method remains unchanged for existing
        OTA consumers.  Fleet uses this strict read because it must never
        publish an existing but unreadable artifact as ``absent``.
        """
        paths = self._current_paths()
        if paths is None:
            raise FirmwareManifestError("Firmware pointer cannot be read")
        _, binary_path, manifest_path = paths

        binary_exists = os.path.exists(binary_path)
        manifest_exists = os.path.exists(manifest_path)
        if not binary_exists and not manifest_exists:
            return None
        if not binary_exists or not manifest_exists:
            raise FirmwareManifestError(
                "Firmware artifact storage is incomplete"
            )

        try:
            manifest = _read_json(manifest_path)
        except (OSError, _NotJson) as exc:
            raise FirmwareManifestError(
                "Firmware manifest cannot be read"
            ) from exc

        if not isinstance(manifest, dict):
            raise FirmwareManifestError("Firmware manifest must be an object")
        for field in ("version", "build_hash"):
            value = manifest.get(field)
            if not isinstance(value, str) or not value:
                raise FirmwareManifestError(
                    f"Firmware manifest has invalid {field}"
                )
        return manifest

    def validate_binary(self, data: bytes) -> bool:
        """Quick sanity check: ESP32 image magic byte at offset 0."""
        return len(data) > 1024 and data[0] == ESP32_IMAGE_MAGIC

    def compute_sha256(self, path: str | None = None) -> str:
        """Hash the bytes currently on disk, streaming.

        ``path`` lets a caller hash the exact artifact it already resolved,
        rather than re-resolving and risking a different generation.
        """
        target = path if path is not None else self.binary_path
        digest = hashlib.sha256()
        with open(target, "rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def verify_integrity(self) -> dict:
        """Prove the stored binary is still the one the manifest describes.

        Called before every flash, on all three executor paths, while the node
        is still intact. An artifact that was truncated by a half-finished
        copy, corrupted on disk, or swapped underneath the hub must be refused
        here — writing it would leave a node running bytes nobody vouched for,
        and the erase would already have happened.

        Returns the manifest on success. Raises FirmwareIntegrityError with a
        user-safe message otherwise.
        """
        # A closed store says so first, on this path as on every other one,
        # rather than whatever the record it would have read is wrong with.
        self._refuse_unverified()
        try:
            manifest = self.get_manifest_strict()
        except FirmwareManifestError as exc:
            raise FirmwareIntegrityError(str(exc)) from exc
        if manifest is None:
            raise FirmwareIntegrityError("No firmware is stored on this hub.")
        # Contested firmware, or a store that could not be fully checked, is
        # refused here as on every other hand-out path.
        self._refuse_contested(manifest)

        expected = manifest.get("sha256")
        if not isinstance(expected, str) or not expected:
            raise FirmwareIntegrityError(
                "The stored firmware manifest carries no checksum, so this "
                "hub cannot prove which binary it holds."
            )

        # Resolve once and hash exactly the bytes that resolution named, so
        # this check cannot straddle a replacement and compare the checksum of
        # one generation against the bytes of another.
        artifact = self.current()
        if artifact is None:
            raise FirmwareIntegrityError("No firmware is stored on this hub.")

        try:
            actual = self.compute_sha256(artifact.binary_path)
            actual_size = os.path.getsize(artifact.binary_path)
        except OSError as exc:
            raise FirmwareIntegrityError(
                "The stored firmware binary could not be read from this hub."
            ) from exc

        declared_size = manifest.get("file_size")
        if isinstance(declared_size, int) and declared_size != actual_size:
            raise FirmwareIntegrityError(
                "The stored firmware binary does not match its recorded size. "
                "Upload the firmware again before flashing."
            )

        if actual != expected:
            log.error(
                "Firmware integrity check failed: manifest sha256=%s, "
                "actual sha256=%s", expected, actual,
            )
            raise FirmwareIntegrityError(
                "The stored firmware binary does not match its recorded "
                "checksum. Upload the firmware again before flashing."
            )
        return manifest

    def store(
        self,
        data: bytes,
        version: str,
        build_hash: str,
        changelog: str | None = None,
    ) -> dict:
        """Store new firmware atomically.

        Returns the manifest. Raises ValueError on invalid input.
        """
        if not self.validate_binary(data):
            raise ValueError(
                "File does not appear to be a valid ESP32 firmware image"
            )

        if not version or not build_hash:
            raise ValueError("version and build_hash are required")
        # Both are served verbatim as X-Firmware-Version / X-Build-Hash on
        # every download. A value HTTP cannot carry (non-Latin-1, CR/LF) made
        # that route fail for every node until the next upload, so it is
        # refused here, where the operator can still correct it.
        for field, value in (("version", version), ("build_hash", build_hash)):
            if not _METADATA_TOKEN_RE.fullmatch(value):
                raise ValueError(
                    f"{field} must be 1-{_METADATA_TOKEN_MAX} printable ASCII "
                    "characters without spaces"
                )

        # Every publication, not only the first: the root's name may be one a
        # failed creation left unconfirmed, before this process even started.
        _mkdir_durable(self._base_path, reconfirm=True)
        # One writer at a time, across threads and processes. Two publications
        # interleaving could each prune the other's half-built generation, or
        # both pass the identity checks below before either artifact exists.
        with self._publish_lock():
            return self._store_locked(data, version, build_hash, changelog)

    def _store_locked(self, data, version, build_hash, changelog) -> dict:
        self._discard_incoming()
        # Anything published before artifacts existed is adopted first, so
        # the identity checks below see it and nothing pruned later is lost.
        # This is also the re-check a failed store needs: nothing is
        # published unless it completes.
        try:
            self._adopt_unaddressed()
        except FirmwareStoreCheckFailed:
            raise
        except Exception as exc:
            raise FirmwareStoreCheckFailed(
                "This hub could not finish checking its stored firmware, so "
                "no firmware can be published until that check succeeds."
            ) from exc

        sha256 = hashlib.sha256(data).hexdigest()

        # Records already on this hub contradict each other about these bytes
        # or this identity: binding either to anything would pick a side.
        findings = self._findings
        if (sha256 in findings.shas
                or (version, build_hash) in findings.identities):
            raise FirmwareIdentityConflict(
                f"Firmware {version}/{build_hash} (sha256 {sha256}) is "
                "contested by contradicting firmware records already on this "
                "hub; resolve those first"
            )

        # Check version differs from current
        current_artifact = self.current()
        current = current_artifact.manifest if current_artifact else None
        if current and current.get("version") == version and current.get(
            "build_hash"
        ) == build_hash:
            if current.get("sha256") != sha256:
                raise FirmwareIdentityConflict(
                    f"Firmware {version}/{build_hash} is already current with "
                    f"different bytes (sha256 {current['sha256']})"
                )
            if self._copy_is_intact(current_artifact.binary_path, current):
                # Already published — but this may be the retry of a
                # publication whose durability was never confirmed
                # (FirmwarePublicationUncertain), in this process or before a
                # restart. Nothing else would ever confirm it, so it is
                # confirmed here before "already current" is said.
                self._confirm_publication(current_artifact)
                raise ValueError(
                    f"Firmware {version}/{build_hash} is already current"
                )
            # The current copy is damaged, and the integrity refusal told the
            # operator to upload again: this is that upload. A fresh
            # generation is published from these verified bytes; the damaged
            # one is kept, since pruning only removes a provably intact copy.
            log.warning("Current firmware %s/%s is damaged on disk; "
                        "republishing it from the upload", version, build_hash)

        # Records on disk name these bytes or this identity — even records
        # whose own bytes are gone or damaged. An upload contradicting any
        # of them would only be quarantined by the next scan.
        self._check_reservations(sha256, version, build_hash, changelog)

        # Bind (or confirm) the immutable artifact before anything can point
        # at it. Re-uploading an older artifact republishes exactly it.
        artifact = self._bind_artifact(data, sha256, version, build_hash,
                                       changelog)

        _mkdir_durable(self._generations_path)

        previous_version = current.get("version") if current else None
        previous_generation = self._read_pointer()

        manifest = {
            "version": version,
            "build_hash": build_hash,
            "sha256": sha256,
            "file_size": len(data),
            "uploaded_at": _now(),
            "changelog": artifact.get("changelog"),
        }

        # ── Publish ────────────────────────────────────────────
        # The whole generation is built and durable before anything points at
        # it, and the switch is one rename. Crash anywhere before that rename
        # and the previous complete artifact is still current; crash after it
        # and the new complete artifact is current. There is no ordering in
        # which a reader can observe one generation's bytes beside another
        # generation's checksum.
        generation = secrets.token_hex(16)
        gen_dir = os.path.join(self._generations_path, generation)
        os.mkdir(gen_dir)

        try:
            self._write_durable(os.path.join(gen_dir, _LEGACY_BINARY), data)
            # The manifest is what makes a generation a record (see
            # ``_sources``), so it is named only once complete: a power cut
            # mid-write leaves a staging file, never a torn record — which the
            # scan could not interpret and would close the whole store over.
            staged = os.path.join(gen_dir, _MANIFEST_STAGING)
            self._write_durable(
                staged, json.dumps(manifest, indent=2).encode("utf-8"))
            os.rename(staged, os.path.join(gen_dir, _LEGACY_MANIFEST))
            _fsync_dir(gen_dir, strict=True)
            # And the link that names the directory itself. fsync on a
            # directory makes *its* entries durable, not its own entry in its
            # parent, so without this the pointer below could reach the medium
            # while the generation it names had not. That fails closed rather
            # than mixing artifacts, but it loses an artifact that was
            # reported as stored, which the publication contract does not
            # allow.
            _fsync_dir(self._generations_path, strict=True)
            durable = self._switch_pointer(generation)
        except OSError:
            shutil.rmtree(gen_dir, ignore_errors=True)
            raise

        # Superseded generations are an implementation detail of atomic
        # publication, not firmware history, so they are reclaimed — but not
        # immediately.
        #
        # A request that resolved the previous generation holds a path, and
        # opens it slightly later when the response body is sent. Deleting
        # that directory the instant the pointer moves would turn a
        # replacement into a mid-download ENOENT for a node. The immediately
        # previous generation is therefore kept as a grace buffer and only
        # reclaimed by the *next* publication, which bounds disk at two
        # artifacts while giving in-flight readers a full publication cycle to
        # finish. Best effort: a failure here wastes disk, never correctness.
        #
        # Since artifacts exist, a generation is only ever a *copy*: pruning
        # it removes a publication record, never the last copy of firmware.
        # Both helpers check that before unlinking anything.
        manifest["previous_version"] = previous_version
        if not durable:
            # The switch is visible but may not survive a power cut, in which
            # case the hub comes back with the *previous* pointer. So nothing
            # that pointer could still need is reclaimed, and the caller is
            # told the outcome is uncertain rather than that it succeeded.
            log.error(
                "Firmware %s/%s is current but its publication is not "
                "confirmed durable (generation %s); nothing was reclaimed",
                version, build_hash, generation)
            raise FirmwarePublicationUncertain(manifest)
        self._prune_generations(keep=generation, grace=previous_generation)
        if previous_generation is None:
            self._retire_legacy()

        log.info(
            "Firmware stored: version=%s, build_hash=%s, size=%d, generation=%s",
            version, build_hash, len(data), generation,
        )
        return manifest

    @staticmethod
    def _write_durable(path: str, payload: bytes, mode: int | None = None) -> None:
        """Write bytes and get them on the medium before anyone can see them.

        ``mode`` is applied before the fsync, so the permission bits are as
        durable as the bytes they protect.
        """
        with open(path, "wb") as handle:
            handle.write(payload)
            handle.flush()
            if mode is not None:
                os.fchmod(handle.fileno(), mode)
            os.fsync(handle.fileno())

    def _switch_pointer(self, generation: str) -> bool:
        """Make ``generation`` current: one atomic rename of the pointer.

        Raises only before the rename, when nothing has changed. Returns
        whether the switch is confirmed durable; ``False`` means it is
        visible but may not survive a power cut, and the caller must say so.
        """
        pointer = json.dumps(
            {"schema": _POINTER_SCHEMA, "generation": generation},
            indent=2,
        ).encode("utf-8")
        tmp_pointer = os.path.join(
            self._base_path, f".{_POINTER_NAME}.{generation}.tmp"
        )
        try:
            self._write_durable(tmp_pointer, pointer)
            os.rename(tmp_pointer, self._pointer_path)   # ← the atomic switch
        except OSError:
            try:
                os.unlink(tmp_pointer)
            except OSError:
                pass
            raise
        # Visible from here on; durable once this lands. Lenient, because
        # nothing after the switch may unwind it (see _fsync_dir) — but a
        # failure is reported by the caller, never swallowed.
        return _fsync_dir(self._base_path)

    def _confirm_artifact_durable(self, sha256: str) -> None:
        """Confirm, strictly, that an existing artifact survives a power cut.

        For an artifact this upload did not write. Whoever wrote it may have
        failed at exactly the fsync that makes its name durable — the upload
        was then refused, but the complete artifact stayed visible — so a
        reuse confirms the whole chain again: both files, the directory
        holding them, the entry naming it, and the entry naming ``artifacts``.
        """
        art_dir = self._artifact_dir(sha256)
        for name in (_LEGACY_BINARY, _LEGACY_MANIFEST):
            _fsync_file(os.path.join(art_dir, name))
        _fsync_dir(art_dir, strict=True)
        _fsync_dir(os.path.join(self._base_path, _ARTIFACTS_DIR), strict=True)
        _fsync_dir(self._base_path, strict=True)

    def _confirm_publication(self, artifact: FirmwareArtifact) -> None:
        """Confirm the current publication is durable, or raise.

        Re-does what a publication confirms — generation files, generation
        directory, its entry, the artifact — and then re-switches the pointer
        to the generation it already names. A fresh write and rename rather
        than another fsync of the old ones: after a reported fsync failure,
        Linux may already have dropped the unwritten pages, and a second
        fsync of them would succeed without proving anything. Rewriting the
        same pointer is harmless at every crash point: before and after the
        rename it names the same generation.

        Raises ``FirmwarePublicationUncertain`` whenever any step cannot be
        confirmed: the firmware is current either way, and that is exactly
        the state that exception reports.
        """
        if artifact.generation == "legacy":
            return          # pre-H1 layout: no pointer this store published
        gen_dir = os.path.dirname(artifact.binary_path)
        try:
            for name in (_LEGACY_BINARY, _LEGACY_MANIFEST):
                _fsync_file(os.path.join(gen_dir, name))
            _fsync_dir(gen_dir, strict=True)
            _fsync_dir(self._generations_path, strict=True)
            if self.get_artifact(artifact.sha256) is not None:
                self._confirm_artifact_durable(artifact.sha256)
            durable = self._switch_pointer(artifact.generation)
        except OSError as exc:
            raise FirmwarePublicationUncertain(artifact.manifest) from exc
        if not durable:
            raise FirmwarePublicationUncertain(artifact.manifest)

    def _check_reservations(self, sha256, version, build_hash, changelog) -> None:
        """Refuse an upload that contradicts any record the last scan read.

        Includes records whose bytes are missing or damaged: the identity a
        record names is reserved whether or not its bytes can still be
        served. Same rule as ``_contradiction``, held against the upload.
        """
        changelog = _changelog_of({"changelog": changelog})
        for reserved_sha, identity, reserved_changelog in self._findings.reserved:
            if reserved_sha == sha256 and identity != (version, build_hash):
                raise FirmwareIdentityConflict(
                    "These exact bytes are already stored as firmware "
                    f"{identity[0]}/{identity[1]}, not {version}/{build_hash} "
                    f"(sha256 {reserved_sha})")
            if reserved_sha == sha256 and reserved_changelog != changelog:
                raise FirmwareIdentityConflict(
                    "These exact bytes are already stored with a different "
                    "changelog (published metadata is never changed) "
                    f"(sha256 {reserved_sha})")
            if reserved_sha != sha256 and identity == (version, build_hash):
                raise FirmwareIdentityConflict(
                    f"Firmware {version}/{build_hash} is already stored with "
                    f"different bytes (sha256 {reserved_sha})")

    @staticmethod
    def _copy_is_intact(binary_path: str, record: dict) -> bool:
        """Whether a stored binary is exactly what its record says, by its
        SHA-256 and size. Anything that prevents proving it is a no."""
        try:
            fd = os.open(binary_path, os.O_RDONLY)
        except OSError:
            return False
        try:
            _verify_fd(fd, record.get("sha256"), record.get("file_size"))
        except (FirmwareIntegrityError, OSError):
            return False
        finally:
            os.close(fd)
        return True

    def _prune_generations(self, keep: str, grace: str | None = None) -> None:
        """Reclaim generations that no reader can still be holding.

        ``keep`` is current; ``grace`` is the one it just superseded and is
        spared for exactly one publication cycle.

        Which generations may go is decided first, without the prune lock:
        proving a copy redundant hashes whole binaries, and a reader resolving
        the current generation must not wait behind that. The decision cannot
        go stale — writers are serialised by the publish lock this runs
        under, and no reader can newly resolve a superseded generation. The
        prune lock is then held for the unlinking only, so that cannot land
        between a reader's resolution and its open.
        """
        try:
            entries = os.listdir(self._generations_path)
        except OSError:
            return
        redundant = []
        for entry in entries:
            if entry in (keep, grace) or not _GENERATION_ID_RE.match(entry):
                continue
            gen_dir = os.path.join(self._generations_path, entry)
            if not self._is_addressed(os.path.join(gen_dir, _LEGACY_BINARY),
                                      os.path.join(gen_dir, _LEGACY_MANIFEST)):
                # Not provably kept as an artifact: keep the copy.
                log.warning("Keeping generation %s: its firmware is not "
                            "provably kept as an artifact", entry)
                continue
            redundant.append(gen_dir)
        with self._prune_lock:
            for gen_dir in redundant:
                shutil.rmtree(gen_dir, ignore_errors=True)

    def _retire_legacy(self) -> None:
        """Drop the pre-generation flat pair once a pointer supersedes it.

        Only ever called after a successful switch, so the artifact it removes
        is provably no longer the current one — and only once its bytes and
        its record are provably kept as an artifact, so retiring never loses
        firmware or the identity it reserves.
        """
        if not self._is_addressed(self._legacy_binary, self._legacy_manifest):
            if (os.path.lexists(self._legacy_binary)
                    or os.path.lexists(self._legacy_manifest)):
                log.warning("Keeping the legacy firmware pair: it is not "
                            "provably kept as an artifact")
            return
        for path in (self._legacy_binary, self._legacy_manifest):
            try:
                os.unlink(path)
            except OSError:
                pass

    # ── Artifact writing, adoption and recovery ────────────────

    @contextmanager
    def _publish_lock(self):
        """Exclusive writer lock on the store directory.

        ``flock`` on a file inside the store, so it holds across threads (each
        call opens its own description) and across processes (a second worker,
        an operator tool). Released by the kernel if the holder dies, so a
        crash mid-publication cannot wedge the store.
        """
        fd = os.open(os.path.join(self._base_path, _PUBLISH_LOCK_NAME),
                     os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _is_addressed(self, binary_path: str, manifest_path: str) -> bool:
        """Whether a copy is provably redundant, and so may be removed.

        Only when an artifact holds exactly the record the copy carries —
        same SHA-256, identity, changelog and size — *and* both binaries
        verify against that SHA-256 and size, so they are byte-identical and
        whole, *and* the artifact is confirmed durable. Then the copy's bytes
        and its identity outlive it. Anything less keeps the copy: a damaged
        or unreadable binary on either side, a missing binary (its record
        still reserves an identity), contested firmware, a store whose check
        did not complete. When integrity is unclear, nothing is deleted.
        """
        source = _read_manifest(manifest_path)
        if source is None or _record_problem(source):
            return False
        findings = self._findings
        if findings.state not in ("ok", "degraded"):
            return False
        if (source["sha256"] in findings.shas
                or _identity(source) in findings.identities):
            return False
        artifact = self.get_artifact(source["sha256"])
        if (artifact is None
                or _contradiction(source, artifact.manifest) is not None
                or source.get("file_size") not in (
                    None, artifact.manifest.get("file_size"))):
            return False
        if not (self._copy_is_intact(artifact.binary_path, artifact.manifest)
                and self._copy_is_intact(binary_path, source)):
            return False
        try:
            self._confirm_artifact_durable(source["sha256"])
        except OSError:
            return False
        return True

    def _checked_findings(self) -> _MigrationFindings:
        """The findings a firmware hand-out is gated on.

        A store that was never scanned is scanned now; one whose last scan
        failed is rescanned once ``_RESCAN_INTERVAL`` has passed. Anything
        else is answered from the last completed scan.
        """
        findings = self._findings
        if findings.state == "not_run" or (
                findings.state == "failed"
                and time.monotonic() - findings.at >= _RESCAN_INTERVAL):
            self.migrate()
            findings = self._findings
        return findings

    def _refuse_unverified(self) -> _MigrationFindings:
        """Refuse everything unless the last scan of the store completed."""
        findings = self._checked_findings()
        if findings.state not in ("ok", "degraded"):
            raise FirmwareStoreUnverified(
                "This hub could not finish checking its stored firmware for "
                "contradicting records, so no firmware is served, flashed or "
                "published until that check succeeds.")
        return findings

    def _refuse_contested(self, record: dict) -> None:
        """Refuse to hand out firmware nobody can currently vouch for.

        ``failed``: the scan for contradicting records is incomplete, so no
        firmware is known to be uncontested — everything is refused.
        ``degraded``: the contradictions are fully known — only firmware they
        involve is refused.
        """
        findings = self._refuse_unverified()
        if _record_problem(record):
            # Changed since the last scan; the next one closes the store.
            raise FirmwareIntegrityError(
                "The stored firmware manifest is malformed, so this hub "
                "cannot say which firmware it describes.")
        if (record.get("sha256") in findings.shas
                or _identity(record) in findings.identities):
            raise FirmwareIdentityContested(
                "Firmware records on this hub contradict each other about "
                "this firmware, so it is not served or flashed until an "
                "operator resolves them.")

    def migration_report(self) -> dict:
        """The outcome of the last scan, for the status API and operators.

        ``state`` is ``ok``, ``degraded`` (contradicting records found and
        quarantined), ``failed`` (the scan itself could not complete) or
        ``not_run``.
        """
        findings = self._findings
        return {"state": findings.state,
                "conflicts": [dict(c) for c in findings.conflicts]}

    def _discard_incoming(self) -> None:
        """Remove staging directories a crashed publication left behind.

        Only called under the publish lock, so no live writer owns one. They
        never carried an artifact name, so nothing ever referenced them.
        """
        artifacts = os.path.join(self._base_path, _ARTIFACTS_DIR)
        try:
            entries = os.listdir(artifacts)
        except OSError:
            return
        for entry in entries:
            if entry.startswith(_INCOMING_PREFIX):
                shutil.rmtree(os.path.join(artifacts, entry),
                              ignore_errors=True)

    def _write_artifact(self, data: bytes, manifest: dict) -> None:
        """Stage, make durable, then name: a whole artifact or none at all."""
        artifacts = os.path.join(self._base_path, _ARTIFACTS_DIR)
        _mkdir_durable(artifacts)
        incoming = os.path.join(artifacts,
                                _INCOMING_PREFIX + secrets.token_hex(8))
        os.mkdir(incoming)
        try:
            for name, payload in (
                (_LEGACY_BINARY, data),
                (_LEGACY_MANIFEST,
                 json.dumps(manifest, indent=2).encode("utf-8")),
            ):
                self._write_durable(os.path.join(incoming, name), payload,
                                    mode=0o444)
            _fsync_dir(incoming, strict=True)
            os.rename(incoming, self._artifact_dir(manifest["sha256"]))
            # Visible from the rename; durable once this lands. Strict even so:
            # nothing points at the artifact yet, so failing here only fails
            # the upload and leaves a complete artifact a re-upload confirms.
            _fsync_dir(artifacts, strict=True)
        except OSError:
            shutil.rmtree(incoming, ignore_errors=True)
            raise

    def _bind_artifact(self, data, sha256, version, build_hash,
                       changelog) -> dict:
        """Return the artifact manifest for these bytes, creating it if new.

        Identity is bound once, at first publication, and never rewritten:
        identical bytes must arrive with the identity they already have, and an
        identity that already names other bytes cannot name these.
        """
        existing = self.get_artifact(sha256)
        if existing is None and os.path.lexists(self._artifact_dir(sha256)):
            # Observed but not usable (bytes or manifest gone or damaged).
            # The artifact name is immutable, so no upload replaces it.
            raise FirmwareIntegrityError(
                "The stored copy of this firmware is damaged, and an upload "
                "cannot replace it; an operator has to resolve it first.")
        if existing is not None:
            bound = existing.manifest
            if (bound.get("version"), bound.get("build_hash")) != (
                    version, build_hash):
                raise FirmwareIdentityConflict(
                    "These exact bytes are already stored as firmware "
                    f"{bound.get('version')}/{bound.get('build_hash')}, not "
                    f"{version}/{build_hash} (sha256 {sha256})"
                )
            # Strict, in both directions: omitting the changelog is not "keep
            # whatever is stored", and a stored null is not filled in later.
            if _changelog_of({"changelog": changelog}) != _changelog_of(bound):
                raise FirmwareIdentityConflict(
                    "These exact bytes are already stored with a different "
                    "changelog (published metadata is never changed) "
                    f"(sha256 {sha256})"
                )
            opened = self.open_artifact(sha256)   # raises if corrupted
            if opened is None:
                raise FirmwareIntegrityError(
                    "The stored copy of this firmware could not be read.")
            os.close(opened[1])
            # Reused, not written: confirm it before anything points at it.
            self._confirm_artifact_durable(sha256)
            return bound

        for other in self.list_artifacts():
            if (other.version, other.build_hash) == (version, build_hash):
                raise FirmwareIdentityConflict(
                    f"Firmware {version}/{build_hash} is already stored with "
                    f"different bytes (sha256 {other.sha256})"
                )

        manifest = {
            "schema": _ARTIFACT_SCHEMA,
            "sha256": sha256,
            "file_size": len(data),
            "version": version,
            "build_hash": build_hash,
            "changelog": changelog,
            "uploaded_at": _now(),
            "origin": "upload",
        }
        self._write_artifact(data, manifest)
        return manifest

    def _adopt(self, binary_path: str, source: dict, origin: str) -> bool:
        """Keep one pre-artifact publication as an artifact. True when kept.

        Only called for a record ``_adopt_unaddressed`` found uncontradicted,
        so an existing artifact under its SHA-256 already holds this exact
        record. Adopted only if its bytes verifiably match its own manifest;
        anything else is left exactly where it is and reported, never guessed
        at.
        """
        sha256 = source["sha256"]
        if self.get_artifact(sha256) is not None:
            return True
        try:
            fd = os.open(binary_path, os.O_RDONLY)
        except FileNotFoundError:
            return False
        # Any other failure to read it leaves the scan incomplete: it raises.
        try:
            _verify_fd(fd, sha256, source.get("file_size"))
            data = b"".join(stream_fd(fd, 0, os.fstat(fd).st_size))
        except FirmwareIntegrityError:
            log.error("Not adopting %s: bytes do not match its manifest",
                      binary_path)
            return False
        finally:
            os.close(fd)
        self._write_artifact(data, {
            "schema": _ARTIFACT_SCHEMA,
            "sha256": sha256,
            "file_size": len(data),
            "version": source.get("version"),
            "build_hash": source.get("build_hash"),
            "changelog": source.get("changelog"),
            "uploaded_at": source.get("uploaded_at"),
            "origin": origin,
        })
        log.info("Adopted %s firmware %s/%s as artifact %s", origin,
                 source.get("version"), source.get("build_hash"), sha256)
        return True

    def _sources(self) -> tuple[list[tuple[str, str, dict]], list[tuple[str, str]]]:
        """Every pre-artifact publication record on disk.

        Returns ``(found, problems)``: ``found`` as (label, binary, record)
        whether or not the binary is still there and intact — what a record
        says reserves its identity either way — and ``problems`` as (label,
        why) for every manifest that exists but cannot be interpreted. A
        binary without a manifest is no record (a publication names its
        generation manifest last) and stays where it is. Nothing is moved or
        deleted. Storage that cannot be read raises: an unreadable record is
        not an absent one.
        """
        candidates = [("legacy", self._legacy_binary, self._legacy_manifest)]
        for entry in sorted(_listdir(self._generations_path)):
            if _GENERATION_ID_RE.match(entry):
                gen_dir = os.path.join(self._generations_path, entry)
                candidates.append((f"generation {entry}",
                                   os.path.join(gen_dir, _LEGACY_BINARY),
                                   os.path.join(gen_dir, _LEGACY_MANIFEST)))
        found, problems = [], []
        for label, binary, manifest_path in candidates:
            source, problem = _load_record(manifest_path)
            if problem:
                problems.append((label, problem))
            elif source is not None:
                found.append((label, binary, source))
        return found, problems

    def _scan_artifacts(self) -> tuple[list[tuple[str, dict]], list[tuple[str, str]]]:
        """Every artifact record, read strictly: ``(found, problems)``, with
        ``found`` as (sha256, manifest) and ``problems`` as (label, why).

        An artifact directory is complete before it gets its name, so one
        whose manifest is missing, unreadable as a record, or names other
        bytes is damage — never something to skip.
        """
        root = os.path.join(self._base_path, _ARTIFACTS_DIR)
        found, problems = [], []
        for name in sorted(_listdir(root)):
            if not SHA256_RE.match(name):
                continue                     # staging debris, never a record
            manifest, problem = _load_record(
                os.path.join(root, name, _LEGACY_MANIFEST))
            if manifest is None and problem is None:
                problem = "no manifest"
            elif manifest is not None and manifest["sha256"] != name:
                problem = "its manifest names other bytes"
            if problem:
                problems.append((f"artifact {name}", problem))
                continue
            found.append((name, manifest))
        return found, problems

    def _adopt_unaddressed(self) -> int:
        """Adopt the legacy pair and every H1 generation that is unambiguous.

        Every record on disk — artifacts and earlier publications alike — is
        first compared with every other. A record that contradicts another is
        not adopted, and is never deleted either, because pruning and
        retirement only remove a copy whose exact record an artifact already
        holds. The bytes and identities involved become *contested*: serving
        them by either URL, and binding an upload to them, are refused until
        an operator resolves the contradiction. Unrelated firmware keeps
        working.

        Returns how many earlier publications are now kept as artifacts.

        The outcome is ``ok`` or ``degraded`` only once every record has been
        read *and* every adoption has landed. Anything less — a directory or
        manifest that cannot be read, an adoption that cannot be written — is
        ``failed`` and raises: an incomplete check proves nothing about the
        records it did not reach, so every firmware hand-out is refused until
        a later scan completes (see ``_refuse_contested``).
        """
        try:
            sources, problems = self._sources()
            artifacts, artifact_problems = self._scan_artifacts()
            problems = artifact_problems + problems
            records = [(f"artifact {sha}", manifest) for sha, manifest in artifacts]
            records += [(label, source) for label, _, source in sources]

            conflicts, involved = [], set()
            for index, (label, record) in enumerate(records):
                for other_label, other in records[index + 1:]:
                    reason = _contradiction(record, other)
                    if reason is None:
                        continue
                    involved.update((label, other_label))
                    conflicts.append({"reason": reason, "records": [
                        _describe(label, record), _describe(other_label, other)]})
            contested = [record for label, record in records if label in involved]
            findings = _MigrationFindings(
                "degraded" if conflicts else "ok",
                tuple(conflicts),
                frozenset(r["sha256"] for r in contested),
                frozenset(_identity(r) for r in contested),
                reserved=tuple((r["sha256"], _identity(r), _changelog_of(r))
                               for _, r in records),
            )

            if problems:
                # Every record was read, but not every one interpreted: what
                # those would reserve or contradict is unknown, so no firmware
                # is known to be uncontested. Closed like an incomplete scan,
                # with the records named for the operator. Nothing is adopted
                # or deleted.
                self._findings = _MigrationFindings(
                    "failed",
                    findings.conflicts + tuple(
                        {"reason": "a firmware record that cannot be "
                                   f"interpreted ({why})",
                         "records": [_describe(label, None)]}
                        for label, why in problems),
                    findings.shas, findings.identities, at=time.monotonic())
                raise FirmwareStoreCheckFailed(
                    "This hub found firmware records it cannot interpret, so "
                    "no firmware is served, flashed or published until an "
                    "operator repairs or removes them.")

            adopted = 0
            for label, binary, source in sources:
                if label in involved:
                    continue
                adopted += self._adopt(
                    binary, source,
                    "legacy" if label == "legacy" else "generation")
        except Exception as exc:
            if not isinstance(exc, OSError):
                log.exception("Unexpected failure while checking the "
                              "firmware store")
            self._mark_scan_failed()
            raise

        self._findings = findings
        if conflicts:
            log.error(
                "Firmware store is degraded: %d contradiction(s) between "
                "firmware records. The firmware involved is neither adopted, "
                "deleted, served nor flashed until an operator resolves "
                "them: %s", len(conflicts), json.dumps(conflicts))
        return adopted

    def _mark_scan_failed(self) -> None:
        previous = self._findings
        self._findings = _MigrationFindings(
            "failed", previous.conflicts, previous.shas, previous.identities,
            at=time.monotonic())
        log.error("Firmware store check is incomplete: no firmware is "
                  "served, flashed or published until a check succeeds")

    def migrate(self) -> int:
        """Make every firmware already on this hub addressable by SHA-256.

        Called at startup, and again by the first firmware hand-out of a
        store that was never scanned or whose scan failed. Idempotent,
        copy-only (nothing is moved or deleted), and never raises — not for
        storage trouble, not for a malformed record, not for anything else —
        so the rest of the hub keeps starting and running. A scan that cannot
        complete, or finds a record it cannot interpret, reports ``failed``
        in ``migration_report`` and firmware stays fail-closed until one
        does; contradicting records are reported as ``degraded`` and
        quarantined (see ``_adopt_unaddressed``).
        """
        if not os.path.isdir(self._base_path):
            self._findings = _MigrationFindings("ok")
            return 0
        try:
            with self._publish_lock():
                self._discard_incoming()
                return self._adopt_unaddressed()
        except Exception:
            log.exception("Could not check the firmware store")
            self._mark_scan_failed()       # (re)starts the rescan interval
            return 0
