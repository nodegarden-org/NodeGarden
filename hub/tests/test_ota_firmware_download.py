"""OTA-H1 — firmware artifact authority and resumable download.

Two things are under test, and they are separable on purpose.

**The artifact must be crash-consistent.** The hub-computed SHA256 is the OTA
integrity authority: it is what a node is told to expect before it downloads.
Publication therefore has to switch bytes and checksum together. The previous
implementation used two independent renames, so a crash between them left new
bytes described by the previous checksum — a node would have downloaded
firmware that could not match its own command.

**Resume must actually work.** ``/api/ota/firmware.bin`` advertised
``Accept-Ranges: bytes`` while delegating transfer to the framework, and the
hub pins ``fastapi>=0.115,<1.0`` without constraining Starlette. Range
behaviour was therefore whatever the resolver picked, and no test exercised
it. These tests exercise the hub's own parser.

Layering note: everything about Range semantics and artifact resolution lives
in ``firmware_store`` and imports no web framework, so the majority of this
file runs against the real implementation without FastAPI. The route tests at
the end need the full ASGI stack.
"""

from __future__ import annotations

import hashlib
import http.client
import importlib.util
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
STORE_PATH = REPO_ROOT / "hub" / "nodegarden" / "ota" / "firmware_store.py"

# Loaded by path so the pure layer can be tested with no web framework
# present. Registered in sys.modules before exec because @dataclass resolves
# annotations through sys.modules[cls.__module__].
_spec = importlib.util.spec_from_file_location("ota_firmware_store", STORE_PATH)
assert _spec and _spec.loader
fwstore = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = fwstore
_spec.loader.exec_module(fwstore)

FirmwareStore = fwstore.FirmwareStore
parse_byte_range = fwstore.parse_byte_range
stream_fd = fwstore.stream_fd
UNSATISFIABLE = fwstore.UNSATISFIABLE


# ── Fixtures ───────────────────────────────────────────────────

def _firmware(seed: int, size: int = 4096) -> bytes:
    """Deterministic, non-repeating ESP32-shaped test firmware.

    Byte 0 is the ESP32 magic so the store's own validation accepts it. The
    remainder is a counter keyed on ``seed``, never a constant fill: a slice
    taken from the wrong offset, or bytes from the wrong artifact, must be
    detectable by value and not merely by length.
    """
    body = bytes(((i * 7 + seed * 131) % 251) + 1 for i in range(size - 1))
    return bytes([fwstore.ESP32_IMAGE_MAGIC]) + body


FW_A = _firmware(seed=1)
FW_B = _firmware(seed=2, size=5000)


@pytest.fixture
def store(tmp_path):
    return FirmwareStore(str(tmp_path / "firmware"))


# ── Range parsing: the matrix ──────────────────────────────────
# parse_byte_range is pure, so each case names an exact expected outcome
# rather than a shape.

TOTAL = 1000


@pytest.mark.parametrize(
    "header,expected",
    [
        # first bytes
        ("bytes=0-99", (0, 99)),
        # middle
        ("bytes=100-199", (100, 199)),
        # open ended
        ("bytes=100-", (100, 999)),
        # suffix
        ("bytes=-100", (900, 999)),
        # exact final byte
        ("bytes=999-999", (999, 999)),
        # entire file expressed as a range
        ("bytes=0-999", (0, 999)),
        # end past EOF clamps rather than failing
        ("bytes=900-99999", (900, 999)),
        # suffix larger than the artifact yields the whole artifact
        ("bytes=-99999", (0, 999)),
        # whitespace tolerated
        (" bytes=10-20 ", (10, 20)),
        ("bytes= 10 - 20 ", (10, 20)),
    ],
)
def test_range_satisfiable(header, expected):
    result = parse_byte_range(header, TOTAL)
    assert isinstance(result, fwstore.ByteRange), result
    assert (result.start, result.end) == expected
    assert result.length == expected[1] - expected[0] + 1


@pytest.mark.parametrize(
    "header",
    [
        "bytes=1000-",       # start exactly at EOF
        "bytes=1000-1010",   # start beyond EOF
        "bytes=5000-6000",   # far beyond EOF
        "bytes=-0",          # "the last zero bytes" — well formed, impossible
    ],
)
def test_range_unsatisfiable_is_416(header):
    assert parse_byte_range(header, TOTAL) is UNSATISFIABLE


@pytest.mark.parametrize(
    "header",
    [
        None,                # no Range at all
        "",                  # empty header
        "bytes=",            # empty spec
        "bytes=abc-def",     # non-numeric
        "bytes=200-100",     # reversed
        "bytes=--5",         # malformed
        "bytes=1-2-3",       # too many separators
        "items=0-10",        # unknown unit
        "0-10",              # missing unit
        "bytes=0-9,20-29",   # multi-range: not produced, so not claimed
    ],
)
def test_range_ignored_serves_whole_artifact(header):
    """Ignoring is the safe refusal: the client still gets usable bytes."""
    assert parse_byte_range(header, TOTAL) is None


def test_zero_length_artifact_satisfies_nothing():
    assert parse_byte_range("bytes=0-0", 0) is UNSATISFIABLE
    assert parse_byte_range("bytes=-1", 0) is UNSATISFIABLE


def test_content_range_header_is_exact():
    r = parse_byte_range("bytes=100-199", TOTAL)
    assert r.content_range(TOTAL) == "bytes 100-199/1000"
    assert parse_byte_range("bytes=-1", TOTAL).content_range(TOTAL) == \
        "bytes 999-999/1000"


# ── Slicing returns the right bytes, not just the right count ──

@pytest.mark.parametrize(
    "header",
    ["bytes=0-99", "bytes=100-199", "bytes=100-", "bytes=-100",
     "bytes=4095-4095", "bytes=0-4095"],
)
def test_slice_bytes_match_the_source_exactly(store, header):
    """Read through the same primitive the response body uses, not a copy."""
    store.store(FW_A, "1.0.0", "aaa")
    artifact, fd = store.open_current()
    total = artifact.size
    r = parse_byte_range(header, total)
    body = b"".join(stream_fd(fd, r.start, r.length))
    assert body == FW_A[r.start:r.end + 1]
    assert len(body) == r.length


# ── Artifact authority ─────────────────────────────────────────

def test_store_computes_sha256_from_real_bytes(store):
    manifest = store.store(FW_A, "1.0.0", "build-a")
    assert manifest["sha256"] == hashlib.sha256(FW_A).hexdigest()
    assert manifest["file_size"] == len(FW_A)


def test_current_resolves_bytes_and_metadata_together(store):
    store.store(FW_A, "1.0.0", "build-a")
    artifact = store.current()
    assert Path(artifact.binary_path).read_bytes() == FW_A
    assert artifact.sha256 == hashlib.sha256(FW_A).hexdigest()
    assert artifact.version == "1.0.0"
    assert artifact.build_hash == "build-a"
    assert artifact.size == len(FW_A)
    assert artifact.etag == f'"{hashlib.sha256(FW_A).hexdigest()}"'


def test_no_firmware_resolves_to_none(store):
    assert store.current() is None
    assert store.has_firmware() is False
    assert store.get_manifest() is None


def test_client_build_hash_is_metadata_not_integrity(store):
    """A lying build_hash must not become the integrity authority."""
    manifest = store.store(FW_A, "1.0.0", "definitely-not-the-sha")
    assert manifest["build_hash"] == "definitely-not-the-sha"
    assert manifest["sha256"] == hashlib.sha256(FW_A).hexdigest()


def test_upload_validation_still_rejects_non_esp32(store):
    with pytest.raises(ValueError):
        store.store(b"\x00" * 4096, "1.0.0", "x")


def test_upload_validation_still_rejects_tiny_files(store):
    with pytest.raises(ValueError):
        store.store(bytes([fwstore.ESP32_IMAGE_MAGIC]) + b"\x01" * 10, "1.0.0", "x")


def test_identical_reupload_is_refused(store):
    store.store(FW_A, "1.0.0", "build-a")
    with pytest.raises(ValueError):
        store.store(FW_A, "1.0.0", "build-a")


# ── Replacement ────────────────────────────────────────────────

def test_replacement_switches_bytes_and_metadata_together(store):
    store.store(FW_A, "1.0.0", "build-a")
    a = store.current()
    a_bytes = Path(a.binary_path).read_bytes()
    a_etag = a.etag

    result = store.store(FW_B, "2.0.0", "build-b")
    b = store.current()

    assert result["previous_version"] == "1.0.0"
    assert b.version == "2.0.0"
    assert b.build_hash == "build-b"
    assert Path(b.binary_path).read_bytes() == FW_B
    assert b.sha256 == hashlib.sha256(FW_B).hexdigest()
    assert b.etag != a_etag

    # The precise failure the old two-rename publication allowed.
    assert b.sha256 != hashlib.sha256(a_bytes).hexdigest(), \
        "new metadata paired with old bytes"
    assert hashlib.sha256(Path(b.binary_path).read_bytes()).hexdigest() == b.sha256, \
        "served bytes must hash to the advertised checksum"


def test_every_generation_is_self_consistent(store):
    """The invariant, asserted after each of a series of replacements."""
    for i, payload in enumerate([FW_A, FW_B, _firmware(seed=3, size=2048)]):
        store.store(payload, f"{i}.0.0", f"build-{i}")
        art = store.current()
        on_disk = Path(art.binary_path).read_bytes()
        assert on_disk == payload
        assert hashlib.sha256(on_disk).hexdigest() == art.sha256
        assert art.size == len(payload)


def test_failed_publication_leaves_the_old_artifact_current(store, monkeypatch):
    """Interrupt at the publication boundary: old-or-new, never mixed."""
    store.store(FW_A, "1.0.0", "build-a")
    before = store.current()
    before_bytes = Path(before.binary_path).read_bytes()

    real_rename = os.rename

    def fail_on_pointer_switch(src, dst):
        if str(dst).endswith("current.json"):
            raise OSError("simulated crash at the atomic switch")
        return real_rename(src, dst)

    monkeypatch.setattr(fwstore.os, "rename", fail_on_pointer_switch)
    with pytest.raises(OSError):
        store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()

    after = store.current()
    assert after.generation == before.generation
    assert after.version == "1.0.0"
    assert Path(after.binary_path).read_bytes() == before_bytes
    assert after.sha256 == hashlib.sha256(before_bytes).hexdigest()


def test_failed_publication_leaves_no_half_generation(store, monkeypatch):
    store.store(FW_A, "1.0.0", "build-a")
    real_rename = os.rename

    def fail_on_pointer_switch(src, dst):
        if str(dst).endswith("current.json"):
            raise OSError("simulated crash")
        return real_rename(src, dst)

    monkeypatch.setattr(fwstore.os, "rename", fail_on_pointer_switch)
    with pytest.raises(OSError):
        store.store(FW_B, "2.0.0", "build-b")
    monkeypatch.undo()

    gens = os.listdir(os.path.join(store._base_path, "generations"))
    assert len(gens) == 1, f"abandoned generation left behind: {gens}"
    assert store.current().version == "1.0.0"


def test_reader_holding_an_artifact_is_unaffected_by_replacement(store):
    """A response in flight keeps serving one coherent generation.

    The resolved generation directory is immutable, so a replacement changes
    only what the *next* resolution returns. One request receiving the old
    generation while another receives the new one is acceptable; a single
    response mixing the two is not.
    """
    store.store(FW_A, "1.0.0", "build-a")
    in_flight = store.current()           # reader resolved

    store.store(FW_B, "2.0.0", "build-b")  # replacement lands mid-request

    assert Path(in_flight.binary_path).read_bytes() == FW_A
    assert in_flight.sha256 == hashlib.sha256(FW_A).hexdigest()
    assert in_flight.version == "1.0.0"
    assert store.current().version == "2.0.0"


def test_superseded_generation_survives_exactly_one_cycle(store):
    """The grace buffer, asserted as a bound rather than assumed.

    Pruning the previous generation the instant the pointer moves would hand a
    node a mid-download ENOENT. Keeping it forever would grow without limit.
    One cycle is the compromise, so disk stays bounded at two artifacts.
    """
    gens_dir = os.path.join(store._base_path, "generations")

    store.store(FW_A, "1.0.0", "a")
    gen_a = store.current().generation

    store.store(FW_B, "2.0.0", "b")
    assert gen_a in os.listdir(gens_dir), "previous generation pruned too eagerly"
    assert len(os.listdir(gens_dir)) == 2

    store.store(_firmware(seed=9, size=3000), "3.0.0", "c")
    assert gen_a not in os.listdir(gens_dir), "generation never reclaimed"
    assert len(os.listdir(gens_dir)) == 2, "disk use must stay bounded"


# ── Integrity + legacy compatibility ───────────────────────────

def test_verify_integrity_accepts_a_healthy_artifact(store):
    store.store(FW_A, "1.0.0", "build-a")
    assert store.verify_integrity()["sha256"] == hashlib.sha256(FW_A).hexdigest()


def test_verify_integrity_detects_corruption(store):
    store.store(FW_A, "1.0.0", "build-a")
    art = store.current()
    with open(art.binary_path, "r+b") as handle:
        handle.seek(2048)
        handle.write(b"\xff\xff\xff\xff")
    with pytest.raises(fwstore.FirmwareIntegrityError):
        store.verify_integrity()


def test_legacy_flat_layout_is_still_readable(tmp_path):
    """An upgraded hub must not lose the artifact it already had."""
    base = tmp_path / "firmware"
    base.mkdir(parents=True)
    (base / "firmware.bin").write_bytes(FW_A)
    (base / "manifest.json").write_text(json.dumps({
        "version": "0.9.0", "build_hash": "legacy",
        "sha256": hashlib.sha256(FW_A).hexdigest(),
        "file_size": len(FW_A), "uploaded_at": "2026-01-01T00:00:00Z",
        "changelog": None,
    }))
    store = FirmwareStore(str(base))
    art = store.current()
    assert art is not None
    assert art.version == "0.9.0"
    assert Path(art.binary_path).read_bytes() == FW_A
    assert store.verify_integrity()["version"] == "0.9.0"


def test_legacy_is_retired_once_superseded(tmp_path):
    base = tmp_path / "firmware"
    base.mkdir(parents=True)
    (base / "firmware.bin").write_bytes(FW_A)
    (base / "manifest.json").write_text(json.dumps({
        "version": "0.9.0", "build_hash": "legacy",
        "sha256": hashlib.sha256(FW_A).hexdigest(), "file_size": len(FW_A),
        "uploaded_at": "2026-01-01T00:00:00Z", "changelog": None,
    }))
    store = FirmwareStore(str(base))
    store.store(FW_B, "1.0.0", "build-b")
    assert store.current().version == "1.0.0"
    assert Path(store.current().binary_path).read_bytes() == FW_B
    assert not (base / "firmware.bin").exists(), "stale legacy pair still present"


def test_binary_path_still_resolves_for_flash(store):
    """Flash reads store.binary_path; it must follow the current generation."""
    store.store(FW_A, "1.0.0", "build-a")
    assert Path(store.binary_path).read_bytes() == FW_A
    store.store(FW_B, "2.0.0", "build-b")
    assert Path(store.binary_path).read_bytes() == FW_B


# ── Path safety ────────────────────────────────────────────────

def test_pointer_naming_a_foreign_path_is_refused(store):
    """A generation id is minted here; nothing else may steer a path."""
    store.store(FW_A, "1.0.0", "build-a")
    pointer = os.path.join(store._base_path, "current.json")
    for hostile in ("../../etc", "/etc/passwd", "..", "a" * 31, "NOTHEX" * 6):
        with open(pointer, "w") as handle:
            json.dump({"schema": "x", "generation": hostile}, handle)
        art = store.current()
        assert art is None or art.generation == "legacy", \
            f"pointer {hostile!r} was followed"


def test_generation_ids_are_hub_minted_hex(store):
    store.store(FW_A, "1.0.0", "build-a")
    assert fwstore._GENERATION_ID_RE.match(store.current().generation)


# ── Route-level contract (needs the full ASGI stack) ───────────
#
# Driven over a real loopback socket by the declared Uvicorn rather than by
# ``fastapi.testclient``. Starlette's TestClient needs httpx, which is not in
# hub/requirements.txt, so a TestClient-based route test does not skip in the
# declared environment — it *errors*, and the route contract goes unproven
# while the file still looks like it covers it. hub/tests/test_journal_api.py
# already drives the real app this way for the same reason.
#
# Driving it over a socket is also the only way some of this is observable at
# all: Content-Length framing, 206 status lines, and whether the body that
# arrives is the body the handler meant to send are properties of the wire,
# not of a response object.

class _Response:
    def __init__(self, status_code, headers, content):
        self.status_code = status_code
        self.headers = headers
        self.content = content


class _RouteClient:
    """Dependency-free HTTP client for the real FastAPI ASGI application."""

    def __init__(self, app):
        import uvicorn

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        config = uvicorn.Config(
            app, host="127.0.0.1", port=self.port, log_level="critical",
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [self._sock]}, daemon=True,
        )
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            if time.monotonic() >= deadline or not self._thread.is_alive():
                raise RuntimeError("Uvicorn test server did not start")
            time.sleep(0.01)

    def get(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            conn.request("GET", path, headers=headers or {})
            response = conn.getresponse()
            body = response.read()
            received = {k.lower(): v for k, v in response.getheaders()}
            return _Response(response.status, received, body)
        finally:
            conn.close()

    def close(self):
        self._server.should_exit = True
        self._thread.join(timeout=10)
        self._sock.close()


def _route_app(store):
    fastapi = pytest.importorskip("fastapi", reason="route tests need FastAPI")
    pytest.importorskip("uvicorn", reason="route tests need Uvicorn")

    from nodegarden.ota.api import router as ota_router

    app = fastapi.FastAPI()
    app.include_router(ota_router)
    app.state.firmware_store = store
    return app


def _real_store(tmp_path):
    from nodegarden.ota.firmware_store import FirmwareStore as RealStore

    return RealStore(str(tmp_path / "firmware"))


@pytest.fixture
def client(tmp_path):
    store = _real_store(tmp_path)
    http_client = _RouteClient(_route_app(store))
    try:
        yield http_client, store
    finally:
        http_client.close()


def test_route_404_without_firmware(client):
    http, _ = client
    assert http.get("/api/ota/firmware.bin").status_code == 404


def test_route_full_download_is_byte_identical(client):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    r = http.get("/api/ota/firmware.bin")
    assert r.status_code == 200
    assert r.content == FW_A
    assert r.headers["content-type"] == "application/octet-stream"
    assert int(r.headers["content-length"]) == len(FW_A)
    assert r.headers["accept-ranges"] == "bytes"
    assert r.headers["etag"] == f'"{hashlib.sha256(FW_A).hexdigest()}"'
    assert r.headers["x-firmware-version"] == "1.0.0"
    assert r.headers["x-build-hash"] == "build-a"


@pytest.mark.parametrize(
    "header,start,end",
    [("bytes=0-99", 0, 99), ("bytes=100-199", 100, 199),
     ("bytes=100-", 100, 4095), ("bytes=-100", 3996, 4095),
     ("bytes=4095-4095", 4095, 4095), ("bytes=0-4095", 0, 4095)],
)
def test_route_range_returns_206_with_exact_slice(client, header, start, end):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    r = http.get("/api/ota/firmware.bin", headers={"Range": header})
    assert r.status_code == 206
    assert r.content == FW_A[start:end + 1]
    assert r.headers["content-range"] == f"bytes {start}-{end}/{len(FW_A)}"
    assert int(r.headers["content-length"]) == end - start + 1
    assert r.headers["accept-ranges"] == "bytes"
    assert r.headers["x-firmware-version"] == "1.0.0"
    assert r.headers["x-build-hash"] == "build-a"


def test_route_etag_identical_between_200_and_206(client):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    full = http.get("/api/ota/firmware.bin")
    part = http.get("/api/ota/firmware.bin", headers={"Range": "bytes=0-9"})
    assert full.headers["etag"] == part.headers["etag"]


@pytest.mark.parametrize("header", ["bytes=4096-", "bytes=9999-10000", "bytes=-0"])
def test_route_unsatisfiable_range_is_416(client, header):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    r = http.get("/api/ota/firmware.bin", headers={"Range": header})
    assert r.status_code == 416
    assert r.headers["content-range"] == f"bytes */{len(FW_A)}"


@pytest.mark.parametrize("header", ["bytes=200-100", "items=0-10", "bytes=abc",
                                    "bytes=0-9,20-29", "bytes="])
def test_route_ignorable_range_serves_full_200(client, header):
    """A Range the hub declines must be answered by the hub, not the framework.

    Starlette's own ``FileResponse`` parses the request's Range header itself
    and answers on its own terms — 400 for a header it considers malformed,
    and ``multipart/byteranges`` for a multi-range request. Handing it the
    body would silently hand it the decision, and the hub would be advertising
    a transfer format it does not implement. These headers are precisely the
    ones the two implementations disagree about.
    """
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    r = http.get("/api/ota/firmware.bin", headers={"Range": header})
    assert r.status_code == 200, f"{header!r} was reinterpreted by the framework"
    assert r.content == FW_A
    assert r.headers["content-type"] == "application/octet-stream"
    assert "multipart/byteranges" not in r.headers["content-type"]
    assert "content-range" not in r.headers
    assert int(r.headers["content-length"]) == len(FW_A)


def test_route_replacement_changes_etag_and_bytes_together(client):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    first = http.get("/api/ota/firmware.bin")
    st.store(FW_B, "2.0.0", "build-b")
    second = http.get("/api/ota/firmware.bin")

    assert first.content == FW_A and second.content == FW_B
    assert first.headers["etag"] != second.headers["etag"]
    assert second.headers["etag"] == f'"{hashlib.sha256(FW_B).hexdigest()}"'
    assert second.headers["x-firmware-version"] == "2.0.0"
    # No response ever pairs one artifact's metadata with another's bytes.
    assert first.headers["x-firmware-version"] == "1.0.0"
    assert hashlib.sha256(first.content).hexdigest() == \
        first.headers["etag"].strip('"')
    assert hashlib.sha256(second.content).hexdigest() == \
        second.headers["etag"].strip('"')


# ── The reader/replacement race, at route level ────────────────
#
# Resolution names a generation; it does not hold one. The store keeps a
# superseded generation for exactly one publication cycle, so *two* uploads
# landing while a request is in flight reclaim the directory that request
# resolved. Whether that matters depends entirely on whether the response has
# opened the file yet — and for a full download the body is read after the
# handler has already returned, which is a much wider window than it looks.

def _pausing_store_class():
    """A real store that stops at the exact instant the race needs.

    Not a fake — the only override is a pause inside ``current()``, which
    ``open_current()`` calls between resolving a generation and opening it.
    That is the one moment a reader holds a name and nothing else, and it is
    where a scheduler is free to stop the real handler.
    """
    from nodegarden.ota.firmware_store import FirmwareStore as RealStore

    class _PausingStore(RealStore):
        def __init__(self, base_path):
            super().__init__(base_path)
            self.resolved = threading.Event()
            self.release = threading.Event()
            self.arm = False

        def current(self):
            artifact = super().current()
            if self.arm:
                self.arm = False
                self.resolved.set()
                self.release.wait(20)
            return artifact

    return _PausingStore


@pytest.fixture
def racing_client(tmp_path):
    pytest.importorskip("fastapi", reason="route tests need FastAPI")
    store = _pausing_store_class()(str(tmp_path / "firmware"))
    http_client = _RouteClient(_route_app(store))
    try:
        yield http_client, store
    finally:
        store.release.set()
        http_client.close()


def _read_during_two_publications(http, store, headers):
    """Stop a request between resolving A and opening it, then replace twice.

    The publications run on their own thread because they are *expected* to
    block: a reader that has resolved but not opened is exactly what pruning
    must not step over, so the store makes those two steps indivisible with
    respect to pruning. The assertion that the publisher is still blocked is
    therefore part of the proof, not incidental timing.
    """
    store.store(FW_A, "1.0.0", "build-a")
    generation_a = store.current().generation
    generations_dir = os.path.join(store._base_path, "generations")
    captured = {}

    def reader():
        captured["response"] = http.get("/api/ota/firmware.bin", headers=headers)

    def publisher():
        store.store(FW_B, "2.0.0", "build-b")
        store.store(_firmware(seed=7, size=6000), "3.0.0", "build-c")
        captured["published"] = True

    reader_thread = threading.Thread(target=reader, daemon=True)
    store.arm = True
    reader_thread.start()
    assert store.resolved.wait(20), "the request never resolved an artifact"

    publisher_thread = threading.Thread(target=publisher, daemon=True)
    publisher_thread.start()
    # Long enough that an unprotected prune would certainly have run.
    time.sleep(0.5)
    assert generation_a in os.listdir(generations_dir), \
        "A was reclaimed while a reader held it unopened"

    store.release.set()
    publisher_thread.join(20)
    reader_thread.join(20)

    assert captured.get("published"), "the replacements never completed"
    assert generation_a not in os.listdir(generations_dir), \
        "A was never reclaimed, so this proves nothing about pruning"
    assert "response" in captured, "the request never completed"
    return captured["response"]


def test_route_survives_two_replacements_mid_request(racing_client):
    """A full download must still complete after its generation is reclaimed."""
    http, store = racing_client
    r = _read_during_two_publications(http, store, headers={})

    assert r.status_code == 200, "the reclaimed generation broke the response"
    assert r.content == FW_A, "a response served bytes from another generation"
    assert r.headers["etag"] == f'"{hashlib.sha256(FW_A).hexdigest()}"'
    assert r.headers["x-firmware-version"] == "1.0.0"
    assert r.headers["x-build-hash"] == "build-a"
    assert int(r.headers["content-length"]) == len(FW_A)
    # The response is one artifact end to end: its own bytes hash to its own
    # advertised checksum, whatever has since become current.
    assert hashlib.sha256(r.content).hexdigest() == r.headers["etag"].strip('"')


def test_route_range_survives_two_replacements_mid_request(racing_client):
    """The same, for the resumable path a node actually uses on bad WiFi."""
    http, store = racing_client
    r = _read_during_two_publications(http, store, {"Range": "bytes=1000-1999"})

    assert r.status_code == 206
    assert r.content == FW_A[1000:2000]
    assert r.headers["content-range"] == f"bytes 1000-1999/{len(FW_A)}"
    assert int(r.headers["content-length"]) == 1000
    assert r.headers["etag"] == f'"{hashlib.sha256(FW_A).hexdigest()}"'
    assert r.headers["x-firmware-version"] == "1.0.0"


def test_route_unsatisfiable_survives_two_replacements_mid_request(racing_client):
    """416 describes the artifact this request resolved, not the current one."""
    http, store = racing_client
    r = _read_during_two_publications(http, store, {"Range": "bytes=99999-"})

    assert r.status_code == 416
    assert r.headers["content-range"] == f"bytes */{len(FW_A)}"
    assert r.headers["etag"] == f'"{hashlib.sha256(FW_A).hexdigest()}"'


def test_open_descriptor_outlives_the_unlink_it_relies_on(store):
    """The Linux behaviour the streaming response depends on, asserted.

    Relying on this without testing it would be relying on an assumption about
    the filesystem, and the appliance image is the thing that decides which
    filesystem that is.
    """
    store.store(FW_A, "1.0.0", "build-a")
    artifact = store.current()
    handle = open(artifact.binary_path, "rb")
    try:
        store.store(FW_B, "2.0.0", "build-b")
        store.store(_firmware(seed=8, size=3000), "3.0.0", "build-c")
        assert not os.path.exists(artifact.binary_path), \
            "the generation was not reclaimed, so this proves nothing"
        assert handle.read() == FW_A
    finally:
        handle.close()


def test_stream_fd_does_not_close_the_descriptor_it_was_given(store):
    """Reading is the generator's job; closing is the response's.

    A generator abandoned at a yield is closed whenever the collector notices,
    which is not a schedule a hub serving a fleet can rely on. Ownership is
    therefore explicit and asserted here so it cannot drift back.
    """
    store.store(FW_A, "1.0.0", "build-a")
    artifact, fd = store.open_current()
    try:
        assert b"".join(fwstore.stream_fd(fd, 0, len(FW_A))) == FW_A
        os.fstat(fd)          # still open after a fully consumed body

        generator = fwstore.stream_fd(fd, 0, len(FW_A))
        next(generator)
        generator.close()     # client vanished mid-download
        os.fstat(fd)          # and still open
    finally:
        os.close(fd)


def test_route_releases_descriptors_when_clients_disappear(client):
    """An abandoned download must not cost the hub a descriptor.

    Nodes on bad WiFi abandon downloads — that is the whole reason Range
    support exists here. If each abandoned attempt held a descriptor until the
    collector ran, a fleet retrying would exhaust the hub's table, and it
    would do it during exactly the fleet-wide update that made the retries
    happen.
    """
    http, st = client
    st.store(FW_B, "1.0.0", "build-a")

    def open_descriptors():
        return len(os.listdir("/proc/self/fd"))

    # The server runs in this process, so its descriptors are ours to count.
    http.get("/api/ota/firmware.bin")          # warm up pools and buffers
    before = open_descriptors()

    for _ in range(30):
        sock = socket.create_connection(("127.0.0.1", http.port), timeout=10)
        sock.sendall(
            b"GET /api/ota/firmware.bin HTTP/1.1\r\nHost: nodegarden\r\n\r\n"
        )
        sock.recv(256)                          # take a sip
        sock.close()                            # then hang up mid-body

    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if open_descriptors() - before <= 2:
            break
        time.sleep(0.2)

    leaked = open_descriptors() - before
    assert leaked <= 2, f"{leaked} descriptors still held after 30 abandoned downloads"


# ── Publication durability ─────────────────────────────────────

def test_publication_fsyncs_every_link_the_pointer_depends_on(store, monkeypatch):
    """Durability is a property of the directories, not just the files.

    A renamed pointer is only as durable as the directory that names it, and
    the generation it points at is only as durable as the directory that names
    *that*. Missing either one lets a power cut leave a pointer whose target
    does not exist.
    """
    fsynced_dirs = []
    fsynced_files = []
    real_fsync = os.fsync

    def record(fd):
        try:
            path = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:          # pragma: no cover — non-Linux
            path = None
        if path and os.path.isdir(path):
            fsynced_dirs.append(os.path.realpath(path))
        elif path:
            fsynced_files.append(os.path.realpath(path))
        return real_fsync(fd)

    monkeypatch.setattr(fwstore.os, "fsync", record)
    store.store(FW_A, "1.0.0", "build-a")
    monkeypatch.undo()

    generation = store.current().generation
    base = os.path.realpath(store._base_path)
    generations = os.path.join(base, "generations")
    gen_dir = os.path.join(generations, generation)

    assert os.path.join(gen_dir, "firmware.bin") in fsynced_files
    # The manifest is written under a staging name and renamed into place
    # once complete, so its bytes are fsynced under that name; the rename is
    # made durable by the generation directory's fsync asserted below.
    assert os.path.join(gen_dir, ".manifest.json.tmp") in fsynced_files
    assert os.path.isfile(os.path.join(gen_dir, "manifest.json"))
    # Matched by name: the staged manifest above also ends in ".tmp".
    assert os.path.join(base, f".current.json.{generation}.tmp") in fsynced_files, \
        "the pointer was renamed without being made durable first"
    assert gen_dir in fsynced_dirs, "generation contents not durable"
    assert generations in fsynced_dirs, \
        "the link naming the generation was never made durable"
    assert base in fsynced_dirs, "the renamed pointer was never made durable"


# ── C1 regressions: headers a node or an operator can actually send ─────────

@pytest.mark.parametrize("header", [
    "bytes=²-", "bytes=0-²", "bytes=-²",   # superscript two: isdigit, not int
    "bytes=١٠-",                               # Arabic-Indic "10": isdigit and int
    "bytes=" + "1" * 5000 + "-",                         # past Python's int-string limit
    "bytes=0-" + "9" * 5000,
], ids=["sup-start", "sup-end", "sup-suffix", "arabic-indic", "huge-start", "huge-end"])
def test_range_positions_are_ascii_digits_only(header):
    """RFC 9110 DIGIT is ASCII. Anything else is ignorable, never an error."""
    assert parse_byte_range(header, 4096) is None


@pytest.mark.parametrize("header", ["bytes=²-", "bytes=" + "1" * 5000 + "-"],
                         ids=["superscript", "huge"])
def test_route_malformed_range_positions_serve_full_200(client, header):
    """These were answered with 500 by the hub's own parser."""
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    r = http.get("/api/ota/firmware.bin", headers={"Range": header})
    assert r.status_code == 200
    assert r.content == FW_A
    assert "content-range" not in r.headers


def test_route_if_range_matching_etag_resumes_with_206(client):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    etag = http.get("/api/ota/firmware.bin").headers["etag"]
    r = http.get("/api/ota/firmware.bin",
                 headers={"Range": "bytes=100-", "If-Range": etag})
    assert r.status_code == 206
    assert r.content == FW_A[100:]
    assert r.headers["etag"] == etag


def test_route_if_range_from_a_superseded_artifact_never_splices(client):
    """A resume across a publication gets the whole new artifact, not its tail.

    The node's first part came from A. Answering its Range from B would hand
    it B's tail to append to A's head — bytes no build ever produced.
    """
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    etag_a = http.get("/api/ota/firmware.bin").headers["etag"]
    st.store(FW_B, "2.0.0", "build-b")

    r = http.get("/api/ota/firmware.bin",
                 headers={"Range": "bytes=100-", "If-Range": etag_a})
    assert r.status_code == 200
    assert r.content == FW_B
    assert "content-range" not in r.headers
    assert r.headers["etag"] == f'"{hashlib.sha256(FW_B).hexdigest()}"'


@pytest.mark.parametrize("if_range", [
    'W/"{sha}"',                          # weak never strongly matches
    "{sha}",                              # unquoted is not the entity-tag
    "Tue, 20 Oct 2026 22:20:49 GMT",      # no Last-Modified is sent, so no date validates
])
def test_route_if_range_that_does_not_strongly_match_serves_full_200(client, if_range):
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    sha = hashlib.sha256(FW_A).hexdigest()
    r = http.get("/api/ota/firmware.bin",
                 headers={"Range": "bytes=100-", "If-Range": if_range.format(sha=sha)})
    assert r.status_code == 200
    assert r.content == FW_A


def test_route_if_range_mismatch_is_not_a_416(client):
    """An unsatisfiable Range under a failed If-Range is simply not applied."""
    http, st = client
    st.store(FW_A, "1.0.0", "build-a")
    r = http.get("/api/ota/firmware.bin",
                 headers={"Range": "bytes=99999-", "If-Range": '"stale"'})
    assert r.status_code == 200
    assert r.content == FW_A


@pytest.mark.parametrize("field,value", [
    ("version", "1.0.0-✓"),          # not Latin-1: cannot be a header at all
    ("version", "1.0.0\r\nX-Evil: 1"),    # header injection / broken framing
    ("version", "1.0.0 beta"),
    ("build_hash", "abc\n"),
    ("build_hash", "a" * 129),
], ids=["non-latin1", "crlf", "space", "lf", "too-long"])
def test_store_refuses_metadata_http_cannot_carry(store, field, value):
    """version and build_hash are served as headers on every download.

    Accepting one HTTP cannot encode broke the download route for every node
    until the next upload. The refusal leaves the current artifact untouched.
    """
    store.store(FW_A, "1.0.0", "build-a")
    kwargs = {"version": "2.0.0", "build_hash": "build-b", field: value}
    with pytest.raises(ValueError):
        store.store(FW_B, **kwargs)
    assert store.current().version == "1.0.0"
    with open(store.current().binary_path, "rb") as handle:
        assert handle.read() == FW_A


def test_store_accepts_the_identities_firmware_actually_reports(store):
    store.store(FW_A, "0.1.0", "0c669a5-dirty")
    store.store(FW_B, "1.2.3-alpha.2+build.7", "a" * 128)
    assert store.current().build_hash == "a" * 128
