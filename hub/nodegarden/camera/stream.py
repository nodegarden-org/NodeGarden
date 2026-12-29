"""Live Camera view: one upstream per Node, validated, proxied, cleaned up.

The Hub is a byte relay here and deliberately nothing more.  It does not store
live frames, does not turn them into snapshots, and does not buffer a stream —
Live is transient, and Snapshots remain the only persistence path.

WHAT THIS MODULE EXISTS TO PREVENT
----------------------------------
The previous implementation opened a new ``urlopen`` per browser request with a
flat 30-second timeout, labelled whatever came back as MJPEG without looking at
it, and swallowed exceptions once the response had started.  So two tabs on one
Node opened two upstream streams against hardware that can serve one; a captive
portal's HTML login page was forwarded to an ``<img>`` as if it were video; and
a browser closing left the Node's camera held by a connection nobody was
reading.

Each of those is a resource contract, and each is enforced below:

  one upstream per Node   StreamLeaseRegistry, released in ``finally``
  a real MJPEG upstream   status, content type and boundary checked before
                          a single byte reaches the browser
  honest failures         a bounded taxonomy, never a raw socket error
  prompt cleanup          closing the proxy closes the Node connection, which
                          is what lets the node release its camera
"""

from __future__ import annotations

import http.client
import logging
import socket
import threading
from dataclasses import dataclass

from .network import UnsafeCameraAddress, normalize_camera_ipv4

log = logging.getLogger(__name__)

# The node's live contract, restated as the hub's expectation.  A stream that
# does not match this is not labelled MJPEG for a browser.
STREAM_BOUNDARY = "frame"
STREAM_MEDIA_TYPE = "multipart/x-mixed-replace"
STREAM_CONTENT_TYPE = f"{STREAM_MEDIA_TYPE}; boundary={STREAM_BOUNDARY}"

# Camera HTTP is fixed on port 80.  It is not configurable and never comes from
# a payload: an attacker-chosen port is an attacker-chosen destination.
CAMERA_PORT = 80

# Two DIFFERENT timeouts, because they answer different questions.
#
# CONNECT bounds "is anything there at all" — a node that is off, asleep or on
# a stale address must fail quickly, because a person is waiting for a picture.
CONNECT_TIMEOUT = 5.0
# STALL bounds "is it still sending" — and it is deliberately NOT a maximum
# session length.  A healthy live view may stay open all afternoon; a dead one
# that stopped producing frames without closing must not.
STALL_TIMEOUT = 15.0

# Bytes handed to the browser per read.  The stream is relayed incrementally
# and never accumulated: nothing here holds more than one chunk.
CHUNK_BYTES = 8 * 1024


class CameraStreamError(Exception):
    """A live view that could not start, or could not continue.

    ``category`` is a stable product code.  Raw urllib/socket text never
    becomes user-facing copy — "[Errno 111] Connection refused" is not an
    answer to "why can't I see my plants".
    """

    def __init__(self, category: str, detail: str = ""):
        super().__init__(category)
        self.category = category
        self.detail = detail


# The full taxonomy, in one place so the UI and the tests read the same list.
CAMERA_NOT_READY = "camera_not_ready"
NODE_UNREACHABLE = "node_unreachable"
STREAM_IN_USE = "stream_in_use"
STREAM_CONNECT_FAILED = "stream_connect_failed"
STREAM_TIMEOUT = "stream_timeout"
STREAM_INVALID_RESPONSE = "stream_invalid_response"
STREAM_ENDED = "stream_ended"

#: What each category means to a browser that has not received headers yet.
STREAM_ERROR_STATUS = {
    CAMERA_NOT_READY: 503,
    NODE_UNREACHABLE: 503,
    STREAM_IN_USE: 409,
    STREAM_CONNECT_FAILED: 502,
    STREAM_TIMEOUT: 504,
    STREAM_INVALID_RESPONSE: 502,
    STREAM_ENDED: 502,
}

#: Calm, bounded product copy.  No IP, no port, no exception text.
STREAM_ERROR_MESSAGE = {
    CAMERA_NOT_READY: "The camera is not ready.",
    NODE_UNREACHABLE: "The node is not reachable right now.",
    STREAM_IN_USE: "Live view is already open elsewhere.",
    STREAM_CONNECT_FAILED: "The live view could not be opened.",
    STREAM_TIMEOUT: "The live view stopped responding.",
    STREAM_INVALID_RESPONSE: "The node did not return a live view.",
    STREAM_ENDED: "The live view ended.",
}


class StreamLeaseRegistry:
    """At most one live upstream per Node.

    PER NODE, not global.  Two camera nodes in two gardens are two cameras and
    may both be watched; one camera cannot serve two viewers, because the node
    holds one framebuffer pipeline.  A single global lock would have made the
    second garden's camera unwatchable for no hardware reason at all.
    """

    def __init__(self):
        self._held: set[str] = set()
        self._lock = threading.Lock()

    def acquire(self, node_id: str) -> bool:
        with self._lock:
            if node_id in self._held:
                return False
            self._held.add(node_id)
            return True

    def release(self, node_id: str) -> None:
        with self._lock:
            self._held.discard(node_id)

    def held(self, node_id: str) -> bool:
        with self._lock:
            return node_id in self._held

    @property
    def active(self) -> set[str]:
        with self._lock:
            return set(self._held)


@dataclass(frozen=True)
class UpstreamTarget:
    """Where a live view is fetched from.  Built by the Hub, never supplied.

    There is no URL, host, port or path parameter anywhere in the live path.
    The accepted provisioned runtime address is the only network authority, and
    the port and path are constants — so a browser, an MQTT payload or a Camera
    event cannot choose a destination.
    """

    ip: str
    port: int = CAMERA_PORT
    path: str = "/stream"

    @property
    def url(self) -> str:
        return f"http://{self.ip}:{self.port}{self.path}"


def safe_stream_target(ip: object) -> UpstreamTarget:
    """Normalize a runtime address into the one allowed live destination."""
    try:
        return UpstreamTarget(normalize_camera_ipv4(ip))
    except UnsafeCameraAddress as error:
        raise CameraStreamError(NODE_UNREACHABLE, str(error)) from error


class LiveTargetPolicy:
    """Turns persisted runtime truth into the one address a live view may use.

    Injectable for the same reason ``ImageFetcher`` takes a port and an address
    validator: a test fixture answers on loopback, and loopback is exactly what
    the shipping policy must refuse.  Weakening the rule so tests can pass would
    delete the protection the rule exists for, so the rule stays strict and the
    seam is explicit and narrow — a port and a validator, nothing else.  There
    is still no way for a request, a payload or a browser to reach it.
    """

    def __init__(self, port: int = CAMERA_PORT, address_validator=None):
        self._port = port
        self._validate = address_validator or normalize_camera_ipv4

    def target_for(self, ip: object) -> UpstreamTarget:
        try:
            return UpstreamTarget(self._validate(ip), port=self._port)
        except UnsafeCameraAddress as error:
            raise CameraStreamError(NODE_UNREACHABLE, str(error)) from error


def validate_stream_headers(status: int, content_type: str | None) -> None:
    """Refuse anything that is not the frozen live contract.

    Checked BEFORE a byte reaches the browser, which is the only moment a
    truthful status code is still available.  A 302 is refused here rather than
    followed: a node that can redirect the hub chooses the hub's destination.
    """
    if status != 200:
        raise CameraStreamError(
            STREAM_INVALID_RESPONSE, f"upstream status {status}"
        )
    if not content_type:
        raise CameraStreamError(STREAM_INVALID_RESPONSE, "no content type")

    parts = [segment.strip() for segment in content_type.split(";")]
    media = parts[0].lower()
    if media != STREAM_MEDIA_TYPE:
        # A single JPEG, a JSON error or a portal's HTML page all arrive as a
        # perfectly valid 200.  None of them is a live view, and an <img> given
        # one shows a broken image with no explanation.
        raise CameraStreamError(
            STREAM_INVALID_RESPONSE, f"content type {media}"
        )

    boundary = None
    for segment in parts[1:]:
        key, _, value = segment.partition("=")
        if key.strip().lower() == "boundary":
            boundary = value.strip().strip('"')
    if boundary != STREAM_BOUNDARY:
        raise CameraStreamError(
            STREAM_INVALID_RESPONSE, f"boundary {boundary!r}"
        )


class CameraStreamProxy:
    """One live session: lease, upstream connection, incremental relay.

    Sync on purpose.  The whole contract — lease, validation, cleanup — is
    exercised directly in tests without an event loop, and the route wraps it in
    a generator whose ``finally`` calls ``close()``.
    """

    def __init__(
        self,
        node_id: str,
        target: UpstreamTarget,
        leases: StreamLeaseRegistry,
        *,
        connect_timeout: float = CONNECT_TIMEOUT,
        stall_timeout: float = STALL_TIMEOUT,
    ):
        self.node_id = node_id
        self.target = target
        self._leases = leases
        self._connect_timeout = connect_timeout
        self._stall_timeout = stall_timeout
        self._conn: http.client.HTTPConnection | None = None
        self._response: http.client.HTTPResponse | None = None
        self._leased = False
        self._closed = False
        self.bytes_relayed = 0

    # ── Lifecycle ──────────────────────────────────────────────

    def open(self) -> None:
        """Take the lease and open a validated upstream, or raise."""
        if not self._leases.acquire(self.node_id):
            # Someone is already watching.  Not an error about the camera, and
            # emphatically not a reason to call the node offline.
            raise CameraStreamError(STREAM_IN_USE)
        self._leased = True

        try:
            # HTTPConnection, not urlopen: it gives the socket back so reads can
            # carry their own stall timeout, and it does not follow redirects at
            # all — refusal is the default rather than a handler to remember.
            conn = http.client.HTTPConnection(
                self.target.ip, self.target.port, timeout=self._connect_timeout
            )
            conn.request("GET", self.target.path, headers={"Accept": "*/*"})
            response = conn.getresponse()
        except socket.timeout as error:
            self.close()
            raise CameraStreamError(STREAM_TIMEOUT, "connect timed out") from error
        except OSError as error:
            self.close()
            raise CameraStreamError(STREAM_CONNECT_FAILED, str(error)) from error
        except Exception as error:  # malformed HTTP from the node
            self.close()
            raise CameraStreamError(STREAM_CONNECT_FAILED, str(error)) from error

        self._conn = conn
        self._response = response
        try:
            validate_stream_headers(
                response.status, response.getheader("Content-Type")
            )
        except CameraStreamError:
            self.close()
            raise

        # Headers are in.  Reads from here on are bounded by the stall timeout,
        # not by the connect timeout, and there is no total session limit.
        if conn.sock is not None:
            conn.sock.settimeout(self._stall_timeout)

    def read_chunk(self) -> bytes:
        """Next bytes from the node, or ``b""`` when the stream ends."""
        if self._response is None or self._closed:
            return b""
        try:
            # read1(), NOT read().  read(n) on a buffered response blocks until
            # it has all n bytes or the stream ends, so an 8 KiB chunk size
            # would hold every frame smaller than that until enough of the NEXT
            # ones arrived — turning a live view into a stuttering one, and
            # throwing the buffered remainder away if the stall timeout fired
            # first.  read1() hands over whatever the socket has right now,
            # which is what "relay incrementally" actually means.
            chunk = self._response.read1(CHUNK_BYTES)
        except socket.timeout as error:
            raise CameraStreamError(STREAM_TIMEOUT, "frame stall") from error
        except OSError as error:
            raise CameraStreamError(STREAM_ENDED, str(error)) from error
        except Exception as error:
            raise CameraStreamError(STREAM_ENDED, str(error)) from error
        self.bytes_relayed += len(chunk)
        return chunk

    def close(self) -> None:
        """Drop the upstream and the lease.  Idempotent, and always safe.

        Closing the node connection is what lets the node release its camera,
        so this runs on every exit path — normal end, upstream failure, browser
        cancellation, timeout and exception alike.
        """
        if self._closed:
            return
        self._closed = True
        try:
            if self._response is not None:
                self._response.close()
        except Exception:
            pass
        try:
            if self._conn is not None:
                self._conn.close()
        except Exception:
            pass
        self._response = None
        self._conn = None
        if self._leased:
            self._leased = False
            self._leases.release(self.node_id)

    # Context-manager form for tests and any caller that wants the guarantee
    # without remembering it.
    def __enter__(self) -> "CameraStreamProxy":
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def chunks(self):
        """Relay the upstream incrementally, cleaning up whatever happens.

        Nothing accumulates: one chunk is read, yielded and forgotten.  A
        generator close — which is what a browser leaving produces — runs the
        ``finally`` and takes the node's camera back with it.
        """
        try:
            while True:
                chunk = self.read_chunk()
                if not chunk:
                    return
                yield chunk
        except CameraStreamError as error:
            # The browser already has headers, so there is no status code left
            # to tell it anything.  End the response honestly and record why.
            log.info(
                "Live view for %s ended: %s (%s)",
                self.node_id,
                error.category,
                error.detail,
            )
        finally:
            self.close()
