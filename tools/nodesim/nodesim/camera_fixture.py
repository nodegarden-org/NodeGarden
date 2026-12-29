"""Reusable local HTTP Camera producer for tests and NodeSim scenarios.

This is test/tooling code, not a Hub service.  It models the firmware's exact
correlated ``GET /capture?capture_id=...`` contract, its ``GET /stream`` live
contract, and the deterministic failures of both.

One fixture owns both endpoints on purpose.  A camera node is one HTTP service,
and a separate stream fake could drift from the capture fake's idea of what the
node is — which is precisely the class of bug the correlated capture contract
exists to prevent.
"""

from __future__ import annotations

import base64
import socket
import struct
import sys
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


MAX_JPEG_BYTES = 2 * 1024 * 1024
CAPTURE_HEADER = "X-NodeGarden-Capture-Id"

# The frozen firmware live contract.  One word, no quoting question.
STREAM_BOUNDARY = "frame"
STREAM_CONTENT_TYPE = f"multipart/x-mixed-replace; boundary={STREAM_BOUNDARY}"

# Generated locally from a 32x24 solid NodeGarden-green frame.  The bytes are
# repository-owned, deterministic, tiny, and require no network or runtime
# image dependency.  Per-capture identity is injected as a legal JPEG COM
# segment, so different captures remain deterministic distinct frames.
_BASE_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAgAAAQABAAD//gAQTGF2YzYwLjMxLjEwMgD/2wBDAAgICAkICQsL"
    "CwsLCw0MDQ0NDQ0NDQ0NDQ0ODg4REREODg4NDQ4OEBARERITEhERERETExQUFBgYFxcc"
    "HB0iIin/xABNAAEBAAAAAAAAAAAAAAAAAAAABQEBAQEAAAAAAAAAAAAAAAAAAAMGEAEA"
    "AAAAAAAAAAAAAAAAAAAAEQEAAAAAAAAAAAAAAAAAAAAA/8AAEQgAGAAgAwEiAAIRAAMR"
    "AP/aAAwDAQACEQMRAD8AigIMuAAAAAA//9k="
)


def synthetic_jpeg(capture_id: str) -> bytes:
    """Return a legal deterministic JPEG carrying a bounded identity marker."""
    comment = f"NodeGarden capture {capture_id}".encode("ascii", "strict")
    if len(comment) > 250:
        raise ValueError("capture marker too long")
    segment = b"\xff\xfe" + struct.pack(">H", len(comment) + 2) + comment
    return _BASE_JPEG[:2] + segment + _BASE_JPEG[2:]


def stream_frame_jpeg(index: int) -> bytes:
    """A deterministic, visually distinguishable live frame.

    Distinguishable matters: a proxy that repeats one frame forever and a proxy
    that forwards the stream look identical unless the frames differ.
    """
    return synthetic_jpeg(f"frame {index}")


@dataclass(frozen=True)
class CaptureBehavior:
    mode: str = "valid"
    delay_seconds: float = 0.0


@dataclass(frozen=True)
class StreamBehavior:
    """How ``GET /stream`` behaves for the next viewer.

    ``mode`` shapes the response; ``frames`` bounds how many parts a healthy
    stream produces before it ends on its own, which is what keeps a test from
    depending on a timeout to finish.  ``stall_after`` models the nastier real
    failure: a stream that starts perfectly and then stops producing data
    without closing the socket.
    """

    mode: str = "valid"
    frames: int = 3
    frame_interval: float = 0.0
    header_delay: float = 0.0
    stall_after: int | None = None
    stall_seconds: float = 30.0


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        # Disconnects are a tested behaviour here, so they do not get a
        # traceback.  Anything else still does.
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


class CameraFixture:
    MODES = {
        "valid",
        "duplicate",
        "wrong_capture_id",
        "http_500",
        "redirect",
        "timeout",
        "wrong_content_type",
        "empty",
        "corrupt",
        "truncated",
        "oversized",
        "partial",
    }

    #: How ``GET /stream`` may behave.  Each one is a real failure a node or a
    #: network can produce, not a hypothetical.
    STREAM_MODES = {
        "valid",              # a well-formed MJPEG stream of `frames` parts
        "slow",               # well-formed, but paced by `frame_interval`
        "abrupt_disconnect",  # dies mid-part, without a trailing boundary
        "bad_boundary",       # 200, multipart, boundary the contract forbids
        "bad_content_length", # part header promises a length it does not send
        "not_jpeg",           # multipart, but the parts are not JPEG
        "single_jpeg",        # a plain image/jpeg response, not a stream
        "json",               # a JSON error body under a 200
        "html",               # a captive-portal-style HTML page under a 200
        "http_409",           # the node already has a viewer
        "http_500",           # the node's camera service failed
        "startup_timeout",    # accepts the socket, never sends headers
        "stall",              # headers and some frames, then silence
        "redirect",           # 302 somewhere else
    }

    def __init__(self, host: str = "127.0.0.1", port: int = 0):
        self._server = _Server((host, port), self._handler_type())
        self._server.fixture = self  # type: ignore[attr-defined]
        self._thread: threading.Thread | None = None
        self._captures: dict[str, CaptureBehavior] = {}
        self._requests: list[str] = []
        self._request_targets: list[tuple[str, str]] = []
        self._stream = StreamBehavior()
        self._stream_requests = 0
        self._stream_open = 0
        self._stream_disconnects = 0
        self._stream_frames_sent = 0
        self._stream_completed = 0
        self._lock = threading.Lock()
        self._stream_idle = threading.Condition(self._lock)

    @property
    def address(self) -> tuple[str, int]:
        host, port = self._server.server_address[:2]
        return str(host), int(port)

    @property
    def requests(self) -> list[str]:
        with self._lock:
            return list(self._requests)

    def request_count(self, capture_id: str) -> int:
        return self.requests.count(capture_id)

    @property
    def request_targets(self) -> list[tuple[str, str]]:
        """Pairs of capture ID and local endpoint address reached by a client."""
        with self._lock:
            return list(self._request_targets)

    # ── Live stream ────────────────────────────────────────────

    def set_stream(
        self,
        mode: str = "valid",
        *,
        frames: int = 3,
        frame_interval: float = 0.0,
        header_delay: float = 0.0,
        stall_after: int | None = None,
        stall_seconds: float = 30.0,
    ) -> None:
        if mode not in self.STREAM_MODES:
            raise ValueError(f"unknown CameraFixture stream mode {mode!r}")
        self._stream = StreamBehavior(
            mode=mode,
            frames=frames,
            frame_interval=frame_interval,
            header_delay=header_delay,
            stall_after=stall_after,
            stall_seconds=stall_seconds,
        )

    @property
    def stream_requests(self) -> int:
        """How many times a client asked for the live stream."""
        with self._lock:
            return self._stream_requests

    @property
    def stream_open(self) -> int:
        """How many stream responses are being written right now."""
        with self._lock:
            return self._stream_open

    @property
    def stream_disconnects(self) -> int:
        """How many times a client vanished while the fixture was writing.

        This is the evidence for browser-disconnect propagation: it can only
        increase because something upstream actually closed the connection.
        """
        with self._lock:
            return self._stream_disconnects

    @property
    def stream_frames_sent(self) -> int:
        with self._lock:
            return self._stream_frames_sent

    @property
    def stream_completed(self) -> int:
        """Streams that ran to their configured frame count and ended."""
        with self._lock:
            return self._stream_completed

    def wait_for_stream_idle(self, timeout: float = 2.0) -> bool:
        """Wait for already active stream writers to finish their cleanup."""
        with self._stream_idle:
            return self._stream_idle.wait_for(lambda: self._stream_open == 0, timeout)

    def wait_for_stream(self, timeout: float = 2.0) -> bool:
        """Block until a stream response is being written, or give up."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.stream_open > 0:
                return True
            time.sleep(0.01)
        return False

    def wait_for_disconnect(self, count: int = 1, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.stream_disconnects >= count:
                return True
            time.sleep(0.01)
        return False

    def register(
        self,
        capture_id: str,
        mode: str = "valid",
        *,
        delay_seconds: float = 0.0,
    ) -> None:
        if mode not in self.MODES:
            raise ValueError(f"unknown CameraFixture mode {mode!r}")
        self._captures[capture_id] = CaptureBehavior(mode, delay_seconds)

    def start(self) -> "CameraFixture":
        if self._thread and self._thread.is_alive():
            return self
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="nodegarden-camera-fixture",
            daemon=True,
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        if self._thread:
            self._thread.join(timeout=2)

    def __enter__(self) -> "CameraFixture":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.stop()

    def _handler_type(self):
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):  # noqa: N802 - stdlib handler contract
                fixture: CameraFixture = self.server.fixture  # type: ignore[attr-defined]
                parsed = urlsplit(self.path)
                if parsed.path == "/stream":
                    self._do_stream(fixture)
                    return
                query = parse_qs(parsed.query, keep_blank_values=True)
                capture_ids = query.get("capture_id", [])
                if parsed.path != "/capture" or len(capture_ids) != 1:
                    self._reply(400, b'{"error":"malformed_capture_id"}', "application/json")
                    return
                capture_id = capture_ids[0]
                with fixture._lock:
                    fixture._requests.append(capture_id)
                    fixture._request_targets.append(
                        (capture_id, str(self.connection.getsockname()[0]))
                    )
                behavior = fixture._captures.get(capture_id)
                if behavior is None:
                    self._reply(404, b'{"error":"unknown_capture_id"}', "application/json")
                    return

                delay = behavior.delay_seconds
                if behavior.mode == "timeout" and delay <= 0:
                    delay = 0.25
                if delay > 0:
                    time.sleep(delay)
                if behavior.mode == "http_500":
                    self._reply(500, b'{"error":"capture_service_failed"}', "application/json")
                    return
                if behavior.mode == "redirect":
                    self.send_response(302)
                    self.send_header("Location", "/redirected")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                body = synthetic_jpeg(capture_id)
                content_type = "image/jpeg"
                header_id = capture_id
                if behavior.mode == "wrong_capture_id":
                    header_id = "deadbeef:999"
                elif behavior.mode == "wrong_content_type":
                    content_type = "text/html"
                elif behavior.mode == "empty":
                    body = b""
                elif behavior.mode == "corrupt":
                    body = b"<html>not a jpeg</html>"
                elif behavior.mode == "truncated":
                    body = body[:-17]
                elif behavior.mode == "oversized":
                    body = b"\xff\xd8" + b"X" * (MAX_JPEG_BYTES - 1) + b"\xff\xd9"
                elif behavior.mode == "partial":
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header(CAPTURE_HEADER, header_id)
                    self.send_header("Content-Length", str(len(body) + 100))
                    self.end_headers()
                    self.wfile.write(body[: max(1, len(body) // 2)])
                    self.wfile.flush()
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    self.connection.close()
                    return
                self._reply(200, body, content_type, header_id)

            # ── Live stream ────────────────────────────────────

            def _do_stream(self, fixture: "CameraFixture") -> None:
                with fixture._lock:
                    fixture._stream_requests += 1
                behavior = fixture._stream

                if behavior.mode == "http_409":
                    self._reply(409, b'{"error":"stream_in_use"}', "application/json")
                    return
                if behavior.mode == "http_500":
                    self._reply(500, b'{"error":"capture_service_failed"}', "application/json")
                    return
                if behavior.mode == "redirect":
                    self.send_response(302)
                    self.send_header("Location", "http://127.0.0.1:1/stream")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if behavior.mode == "startup_timeout":
                    # The socket is accepted and then nothing is written.  A
                    # reader with no header timeout waits here forever.
                    time.sleep(behavior.stall_seconds)
                    return
                if behavior.mode == "single_jpeg":
                    body = stream_frame_jpeg(1)
                    self._reply(200, body, "image/jpeg")
                    return
                if behavior.mode == "json":
                    self._reply(200, b'{"error":"camera_not_ready"}', "application/json")
                    return
                if behavior.mode == "html":
                    self._reply(
                        200,
                        b"<html><body>NodeGarden setup</body></html>",
                        "text/html",
                    )
                    return

                if behavior.header_delay > 0:
                    time.sleep(behavior.header_delay)

                boundary = STREAM_BOUNDARY
                content_type = STREAM_CONTENT_TYPE
                if behavior.mode == "bad_boundary":
                    # 200, genuinely multipart, and a boundary the frozen
                    # contract does not name.  The hub must not forward it.
                    boundary = "nodegardenframe"
                    content_type = f"multipart/x-mixed-replace; boundary={boundary}"

                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    self.wfile.flush()
                except OSError:
                    return

                with fixture._lock:
                    fixture._stream_open += 1
                try:
                    self._write_frames(fixture, behavior, boundary)
                finally:
                    with fixture._stream_idle:
                        fixture._stream_open -= 1
                        if fixture._stream_open == 0:
                            fixture._stream_idle.notify_all()

            def _write_frames(
                self,
                fixture: "CameraFixture",
                behavior: "StreamBehavior",
                boundary: str,
            ) -> None:
                sent = 0
                try:
                    for index in range(1, behavior.frames + 1):
                        if (
                            behavior.stall_after is not None
                            and sent >= behavior.stall_after
                        ):
                            # Headers arrived, frames arrived, and now the node
                            # goes quiet without closing.  Only a frame-stall
                            # timeout ends this.
                            time.sleep(behavior.stall_seconds)
                            return

                        if behavior.mode == "not_jpeg":
                            body = b"<html>not a frame</html>"
                        else:
                            body = stream_frame_jpeg(index)

                        declared = len(body)
                        if behavior.mode == "bad_content_length":
                            declared = len(body) + 4096

                        head = (
                            f"--{boundary}\r\n"
                            f"Content-Type: image/jpeg\r\n"
                            f"Content-Length: {declared}\r\n\r\n"
                        ).encode("ascii")
                        self.wfile.write(head)

                        if behavior.mode == "abrupt_disconnect" and index >= 2:
                            # Half a part, then the socket goes.  A reader that
                            # trusts Content-Length must not hang forever.
                            self.wfile.write(body[: len(body) // 2])
                            self.wfile.flush()
                            try:
                                self.connection.shutdown(socket.SHUT_RDWR)
                            except OSError:
                                pass
                            self.connection.close()
                            return

                        self.wfile.write(body)
                        self.wfile.write(b"\r\n")
                        self.wfile.flush()
                        sent += 1
                        with fixture._lock:
                            fixture._stream_frames_sent += 1

                        interval = behavior.frame_interval
                        if behavior.mode == "slow" and interval <= 0:
                            interval = 0.05
                        if interval > 0:
                            time.sleep(interval)

                    # A tidy end: the closing boundary, then the socket.
                    self.wfile.write(f"--{boundary}--\r\n".encode("ascii"))
                    self.wfile.flush()
                    with fixture._lock:
                        fixture._stream_completed += 1
                except (BrokenPipeError, ConnectionResetError, OSError):
                    # The reader went away mid-stream.  This is the observation
                    # that proves a browser leaving actually reached the node.
                    with fixture._lock:
                        fixture._stream_disconnects += 1

            def _reply(
                self,
                status: int,
                body: bytes,
                content_type: str,
                capture_id: str | None = None,
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                if capture_id is not None:
                    self.send_header(CAPTURE_HEADER, capture_id)
                self.end_headers()
                if body:
                    try:
                        self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError):
                        pass

            def log_message(self, format, *args):
                return

            def handle_one_request(self):
                # A client vanishing mid-stream is the behaviour under test, not
                # an error worth a traceback on stderr.
                try:
                    super().handle_one_request()
                except (BrokenPipeError, ConnectionResetError):
                    self.close_connection = True

        return Handler
