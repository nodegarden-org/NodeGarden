"""The NodeGarden Appliance retry bridge -- a one-capability HTTP surface.

D4.4.2.1. Lets the first-boot page on port 8090 ask for the one privileged
recovery action the appliance already has (D4.3.1), without giving port 8090
or this process any authority of its own.

ONE CAPABILITY, NO VOCABULARY

Four route/method pairs, and only one of them does anything:

    GET|HEAD /health       this bridge is alive enough to answer. Never about
                           the appliance.
    OPTIONS  /api/retry    CORS preflight for the 8090 page.
    POST     /api/retry    start nodegarden-appliance-retry-convergence.service.

The request carries NO command, unit, reason, retryability, service name or
mode: its body must be exactly the empty JSON object. On a request that passes
every check, the bridge runs exactly one fixed argv, with no shell:

    /usr/bin/systemctl --no-ask-password start --job-mode=fail -- \\
        nodegarden-appliance-retry-convergence.service

It never starts, restarts or stops anything else, and in particular never
the convergence unit directly.

NOT A RETRY AUTHORITY

Whether a retry is allowed is decided by the qualified D4.3.1 helper that unit
runs, which re-reads the current-boot status and live unit state, holds its own
lock and enforces its own 60 s per-boot cooldown. The bridge implements none of
that. Its own limiter -- one dispatch in flight, and at least 5 s between
dispatch attempts -- only keeps the journal and systemd from being spammed, and
resets when the bridge restarts.

PRIVILEGE

The process runs as the unprivileged ``nodegarden-retry-bridge`` account with
no capability. The single operation above is authorized by one polkit rule
(60-nodegarden-appliance-retry-bridge.rules) that allows that account the
``start`` verb on that unit and refuses it everything else.

WHAT A RESPONSE MEANS

``202 accepted`` means only: the helper allowed the retry and systemd accepted
the convergence start job. It never means recovered, ready or healthy. Any
other outcome is mapped from a PROVEN new helper invocation (its InvocationID
changed across the start) or reported as ``unavailable``; an old helper result
is never re-used. See docs/distribution/APPLIANCE_RETRY_BRIDGE.md.

Standard library only. The bridge reads no file, writes no file, echoes no
request value and logs no request; it logs one line per dispatch attempt.
"""

from __future__ import annotations

import ipaddress
import json
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from typing import Any, Callable
from urllib.parse import urlsplit

SERVICE_NAME = "nodegarden-appliance-retry-bridge"
BIND_HOST = "0.0.0.0"
BIND_PORT = 8091
# The first-boot page that is the only intended caller. Its origin is derived
# from the request's own Host, never configured.
PRESENTATION_PORT = 8090
# Each connection is a thread, and a dispatch adds one systemctl child: 8 + 1
# + the listener stays well inside the unit's TasksMax=16.
MAX_CONCURRENT_REQUESTS = 8
REQUEST_TIMEOUT_SECONDS = 3
MAX_BODY_BYTES = 64

SCHEMA = "nodegarden-appliance-retry-bridge-1"
HEALTH_BODY = b'{"status":"ok"}'
JSON_TYPE = "application/json"

HEALTH_PATH = "/health"
RETRY_PATH = "/api/retry"
ROUTES = {
    HEALTH_PATH: ("GET", "HEAD"),
    RETRY_PATH: ("OPTIONS", "POST"),
}

REQUEST_HEADER = "X-NodeGarden-Request"
REQUEST_HEADER_VALUE = "retry-convergence"
PREFLIGHT_METHOD = "POST"
PREFLIGHT_HEADERS = frozenset({"content-type", "x-nodegarden-request"})
PREFLIGHT_MAX_AGE = "60"

# ── The one capability ─────────────────────────────────────────
HELPER_UNIT = "nodegarden-appliance-retry-convergence.service"
SYSTEMCTL_PATH = "/usr/bin/systemctl"
# Synchronous: the helper is a oneshot, so this returns when it has exited.
# --job-mode=fail never replaces a job systemd already has for the unit.
START_ARGV = (
    SYSTEMCTL_PATH,
    "--no-ask-password",
    "start",
    "--job-mode=fail",
    "--",
    HELPER_UNIT,
)
# Reads, before and after the start, that prove which helper invocation a
# result belongs to. Unprivileged property reads; they change nothing.
SHOW_BEFORE_ARGV = (
    SYSTEMCTL_PATH,
    "--no-ask-password",
    "show",
    "--no-pager",
    "--property=InvocationID",
    "--",
    HELPER_UNIT,
)
SHOW_AFTER_ARGV = (
    SYSTEMCTL_PATH,
    "--no-ask-password",
    "show",
    "--no-pager",
    "--property=InvocationID,Result,ExecMainStatus",
    "--",
    HELPER_UNIT,
)
# The helper unit's TimeoutStartSec is 30 s; 40 s leaves systemd the margin
# to report its own timeout before this one fires.
START_TIMEOUT_SECONDS = 40.0
SHOW_TIMEOUT_SECONDS = 5.0
MAX_SHOW_BYTES = 1024
# SYSTEMD_IGNORE_CHROOT=1: systemctl skips "online-only" verbs such as start,
# and still exits 0, when it believes it runs in a chroot. It decides that by
# comparing /proc/1/root with /, which ProtectProc=invisible hides from this
# unprivileged account. A silent no-op with exit 0 would be reported as
# 202 accepted, so the detection is switched off rather than left to depend on
# how a given systemd version treats an unreadable /proc/1.
_SYSTEMCTL_ENV = {
    "LC_ALL": "C",
    "PATH": "/usr/bin:/bin",
    "SYSTEMD_COLORS": "0",
    "SYSTEMD_IGNORE_CHROOT": "1",
}

# The D4.3.1 helper's exit contract, as a new invocation proves it.
HELPER_EXIT_START_FAILED = 1
HELPER_EXIT_DENIED = 3
HELPER_EXIT_RATE_LIMITED = 4
HELPER_RESULT_EXIT_CODE = "exit-code"
HELPER_COOLDOWN_SECONDS = 60

# The bridge's own request limiter. Spam control, not retry authority.
BRIDGE_MIN_INTERVAL_SECONDS = 5

# ── Response vocabulary ────────────────────────────────────────
ACCEPTED = "accepted"
NOT_ELIGIBLE = "not_eligible"
RATE_LIMITED = "rate_limited"
START_FAILED = "start_failed"
UNAVAILABLE = "unavailable"
FORBIDDEN = "forbidden"
BAD_REQUEST = "bad_request"
NOT_FOUND = "not_found"
METHOD_NOT_ALLOWED = "method_not_allowed"
LENGTH_REQUIRED = "length_required"
PAYLOAD_TOO_LARGE = "payload_too_large"
UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"
RESULTS = (
    ACCEPTED, NOT_ELIGIBLE, RATE_LIMITED, START_FAILED, UNAVAILABLE, FORBIDDEN,
    BAD_REQUEST, NOT_FOUND, METHOD_NOT_ALLOWED, LENGTH_REQUIRED,
    PAYLOAD_TOO_LARGE, UNSUPPORTED_MEDIA_TYPE,
)

# Every response, whatever it is.
COMMON_HEADERS = (
    ("Cache-Control", "no-store"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
    ("Cross-Origin-Resource-Policy", "same-site"),
    ("Vary", "Origin"),
)

# The bootstrap page's accepted host concept (service.normal_ui_url): the
# product mDNS names, case-insensitively, or an IPv4 literal. A conformance
# test holds this to the bootstrap's own pattern.
_LOCAL_HOST = re.compile(r"nodegarden(?:-[0-9]+)?\.local", re.IGNORECASE)
_INVOCATION_ID = re.compile(r"[0-9a-f]{32}")
_UNIT_WORD = re.compile(r"[a-z0-9-]{1,32}")
_EXIT_STATUS = re.compile(r"[0-9]{1,3}")
_CONTENT_TYPE = re.compile(r"application/json(?:[ \t]*;[ \t]*charset=utf-8)?", re.IGNORECASE)


@dataclass(frozen=True)
class Outcome:
    status: int
    result: str
    retry_after: int | None = None


OUTCOME_ACCEPTED = Outcome(HTTPStatus.ACCEPTED, ACCEPTED)
OUTCOME_NOT_ELIGIBLE = Outcome(HTTPStatus.CONFLICT, NOT_ELIGIBLE)
OUTCOME_HELPER_COOLDOWN = Outcome(
    HTTPStatus.TOO_MANY_REQUESTS, RATE_LIMITED, HELPER_COOLDOWN_SECONDS,
)
OUTCOME_BRIDGE_INTERVAL = Outcome(
    HTTPStatus.TOO_MANY_REQUESTS, RATE_LIMITED, BRIDGE_MIN_INTERVAL_SECONDS,
)
OUTCOME_IN_FLIGHT = Outcome(HTTPStatus.TOO_MANY_REQUESTS, RATE_LIMITED)
OUTCOME_START_FAILED = Outcome(HTTPStatus.SERVICE_UNAVAILABLE, START_FAILED)
OUTCOME_UNAVAILABLE = Outcome(HTTPStatus.SERVICE_UNAVAILABLE, UNAVAILABLE)


# ── Host and Origin ────────────────────────────────────────────


def accepted_host(host_header: str | None, port: int) -> str | None:
    """The normalized hostname of an exact ``<host>:<port>`` Host value, or None.

    ``host`` is a product mDNS name or an IPv4 literal; the port must be
    spelled exactly. Anything else -- no port, another port, IPv6, userinfo,
    a path, a trailing dot, leading zeros -- is refused.
    """
    if not host_header or not host_header.isascii():
        return None
    if any(char in host_header for char in "/?#@\\ \t"):
        return None
    try:
        parsed = urlsplit("//" + host_header)
        hostname = parsed.hostname
        parsed_port = parsed.port
    except ValueError:
        return None
    if not hostname or parsed_port != port:
        return None
    try:
        accepted = isinstance(ipaddress.ip_address(hostname), ipaddress.IPv4Address)
    except ValueError:
        accepted = bool(_LOCAL_HOST.fullmatch(hostname))
    if not accepted:
        return None
    hostname = hostname.lower()
    if host_header.lower() != f"{hostname}:{port}":
        return None
    return hostname


def expected_origin(hostname: str) -> str:
    """The one page origin allowed to call the bridge reached as ``hostname``."""
    return f"http://{hostname}:{PRESENTATION_PORT}"


# ── Dispatch ───────────────────────────────────────────────────

Runner = Callable[[list[str], float], "subprocess.CompletedProcess[bytes]"]


def _run(argv: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=_SYSTEMCTL_ENV,
        cwd="/",
        timeout=timeout,
        check=False,
    )


def parse_show(text: str, keys: tuple[str, ...]) -> dict[str, str] | None:
    """Exactly the requested properties, each once, each well-formed."""
    if len(text) > MAX_SHOW_BYTES or not text.isascii():
        return None
    values: dict[str, str] = {}
    for line in text.split("\n"):
        if line == "":
            continue
        key, sep, value = line.partition("=")
        if not sep or key not in keys or key in values:
            return None
        values[key] = value
    if set(values) != set(keys):
        return None
    invocation = values["InvocationID"]
    if invocation and not _INVOCATION_ID.fullmatch(invocation):
        return None
    if "Result" in values and not _UNIT_WORD.fullmatch(values["Result"]):
        return None
    if "ExecMainStatus" in values and not _EXIT_STATUS.fullmatch(values["ExecMainStatus"]):
        return None
    return values


def read_helper(
    runner: Runner, argv: tuple[str, ...], keys: tuple[str, ...],
) -> dict[str, str] | None:
    try:
        completed = runner(list(argv), SHOW_TIMEOUT_SECONDS)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return None
    if completed.returncode != 0:
        return None
    try:
        return parse_show(completed.stdout.decode("ascii"), keys)
    except UnicodeDecodeError:
        return None


def classify(before: str, after: dict[str, str] | None) -> Outcome:
    """Map a failed start to an outcome, from proof or not at all.

    A helper result counts only if the InvocationID changed across the start,
    which proves a NEW helper invocation ran. An unchanged or missing id --
    polkit refused, systemd refused the job, the unit was never run -- proves
    nothing, and nothing is claimed.
    """
    if after is None:
        return OUTCOME_UNAVAILABLE
    invocation = after["InvocationID"]
    if not invocation or invocation == before:
        return OUTCOME_UNAVAILABLE
    if after["Result"] != HELPER_RESULT_EXIT_CODE:
        return OUTCOME_UNAVAILABLE
    status = int(after["ExecMainStatus"])
    if status == HELPER_EXIT_DENIED:
        return OUTCOME_NOT_ELIGIBLE
    if status == HELPER_EXIT_RATE_LIMITED:
        return OUTCOME_HELPER_COOLDOWN
    if status == HELPER_EXIT_START_FAILED:
        return OUTCOME_START_FAILED
    # 2 (refused arguments) or anything the helper contract does not define.
    return OUTCOME_UNAVAILABLE


def dispatch(runner: Runner = _run) -> Outcome:
    """Start the helper unit once and report what that proves. Never raises."""
    before = read_helper(runner, SHOW_BEFORE_ARGV, ("InvocationID",))
    if before is None:
        # Without the prior id no failure could be attributed, so do not start.
        return OUTCOME_UNAVAILABLE
    try:
        completed = runner(list(START_ARGV), START_TIMEOUT_SECONDS)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return OUTCOME_UNAVAILABLE
    if completed.returncode == 0:
        return OUTCOME_ACCEPTED
    after = read_helper(runner, SHOW_AFTER_ARGV, ("InvocationID", "Result", "ExecMainStatus"))
    return classify(before["InvocationID"], after)


class Limiter:
    """One dispatch at a time, and a minimum interval between dispatches.

    In-process only: a bridge restart forgets it, which is acceptable because
    the helper's own cooldown, not this, is the retry limit.
    """

    def __init__(
        self,
        interval_seconds: float = BRIDGE_MIN_INTERVAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._interval = interval_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._last: float | None = None

    def run(self, action: Callable[[], Outcome]) -> Outcome:
        if not self._lock.acquire(blocking=False):
            return OUTCOME_IN_FLIGHT
        try:
            now = self._clock()
            if self._last is not None and now - self._last < self._interval:
                return OUTCOME_BRIDGE_INTERVAL
            # Stamped before the attempt: a dispatch that fails or hangs still
            # counts, so nothing can be retried faster by making it fail.
            self._last = now
            return action()
        finally:
            self._lock.release()


# ── HTTP ───────────────────────────────────────────────────────


class Refused(Exception):
    """A request that fails a check. Carries its response and nothing else."""

    def __init__(self, status: int, result: str) -> None:
        super().__init__(result)
        self.status = status
        self.result = result


def _body(result: str) -> bytes:
    return json.dumps(
        {"schema": SCHEMA, "result": result}, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")


def _log(message: str) -> None:
    try:
        print(f"{SERVICE_NAME}: {message}", file=sys.stderr, flush=True)
    except Exception:
        pass


class RetryBridgeRequestHandler(BaseHTTPRequestHandler):
    """Every method on every path lands in ``_handle``; nothing else runs."""

    protocol_version = "HTTP/1.0"
    timeout = REQUEST_TIMEOUT_SECONDS
    runner: Any = None
    limiter: Any = None

    def version_string(self) -> str:
        return SERVICE_NAME

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # No per-request logging: an unauthenticated LAN surface that logs
        # each request is a journal-fill vector.
        return

    def __getattr__(self, name: str) -> Any:
        if name.startswith("do_"):
            return self._handle
        raise AttributeError(name)

    # ── Header access. A repeated security header is a refusal. ──

    def _one(self, name: str, refusal: Refused | None = None) -> str | None:
        values = self.headers.get_all(name) or []
        if len(values) > 1:
            raise refusal or Refused(HTTPStatus.BAD_REQUEST, BAD_REQUEST)
        return values[0] if values else None

    def _handle(self) -> None:
        origin: str | None = None
        try:
            try:
                allowed = ROUTES.get(self.path)
                if allowed is None:
                    raise Refused(HTTPStatus.NOT_FOUND, NOT_FOUND)
                if self.command not in allowed:
                    self._allow = ", ".join(allowed)
                    raise Refused(HTTPStatus.METHOD_NOT_ALLOWED, METHOD_NOT_ALLOWED)
                if self.path == HEALTH_PATH:
                    self._send(HTTPStatus.OK, HEALTH_BODY, head=self.command == "HEAD")
                    return
                origin = self._check_origin()
                if self.command == "OPTIONS":
                    self._check_preflight()
                    self._send_preflight(origin)
                    return
                self._check_post()
            except Refused as refused:
                cors = origin if refused.status != HTTPStatus.FORBIDDEN else None
                self._send(refused.status, _body(refused.result), origin=cors)
                return
            outcome = self.limiter.run(self._dispatch)
            self._send(
                outcome.status, _body(outcome.result),
                origin=origin, retry_after=outcome.retry_after,
            )
        except Exception:
            # Never a traceback to the client, and never a dispatch claimed.
            try:
                self._send(HTTPStatus.SERVICE_UNAVAILABLE, _body(UNAVAILABLE))
            except Exception:
                pass

    def _dispatch(self) -> Outcome:
        try:
            outcome = dispatch(self.runner)
        except Exception:
            outcome = OUTCOME_UNAVAILABLE
        _log(f"dispatch {outcome.result} ({int(outcome.status)})")
        return outcome

    # ── Checks, in order. Nothing is dispatched until all pass. ──

    def _check_origin(self) -> str:
        forbidden = Refused(HTTPStatus.FORBIDDEN, FORBIDDEN)
        hostname = accepted_host(self._one("Host", forbidden), BIND_PORT)
        if hostname is None:
            raise forbidden
        origin = self._one("Origin", forbidden)
        expected = expected_origin(hostname)
        if origin != expected:
            raise forbidden
        fetch_site = self._one("Sec-Fetch-Site", forbidden)
        if fetch_site is not None and fetch_site.strip().lower() == "cross-site":
            raise forbidden
        return expected

    def _check_preflight(self) -> None:
        # Every preflight refusal is a 403 without CORS headers.
        forbidden = Refused(HTTPStatus.FORBIDDEN, FORBIDDEN)
        method = self._one("Access-Control-Request-Method", forbidden)
        requested = self._one("Access-Control-Request-Headers", forbidden)
        if method != PREFLIGHT_METHOD:
            raise forbidden
        names = {
            name.strip().lower() for name in (requested or "").split(",") if name.strip()
        }
        if not names <= PREFLIGHT_HEADERS:
            raise forbidden

    def _check_post(self) -> None:
        forbidden = Refused(HTTPStatus.FORBIDDEN, FORBIDDEN)
        if self._one(REQUEST_HEADER, forbidden) != REQUEST_HEADER_VALUE:
            raise forbidden
        content_type = self._one("Content-Type")
        if content_type is None or not _CONTENT_TYPE.fullmatch(content_type.strip()):
            raise Refused(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, UNSUPPORTED_MEDIA_TYPE)
        if self.headers.get_all("Transfer-Encoding"):
            raise Refused(HTTPStatus.BAD_REQUEST, BAD_REQUEST)
        length_text = self._one("Content-Length")
        if length_text is None:
            raise Refused(HTTPStatus.LENGTH_REQUIRED, LENGTH_REQUIRED)
        length_text = length_text.strip()
        if not length_text.isascii() or not length_text.isdigit() or len(length_text) > 6:
            raise Refused(HTTPStatus.BAD_REQUEST, BAD_REQUEST)
        length = int(length_text)
        if length > MAX_BODY_BYTES:
            raise Refused(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, PAYLOAD_TOO_LARGE)
        body = self.rfile.read(length) if length else b""
        if len(body) != length:
            raise Refused(HTTPStatus.BAD_REQUEST, BAD_REQUEST)
        if not valid_body(body):
            raise Refused(HTTPStatus.BAD_REQUEST, BAD_REQUEST)

    # ── Responses ──

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        # Replaces the stdlib error page (malformed request line, oversized
        # headers, ...): fixed JSON, no request echo, the common headers.
        self.close_connection = True
        self._send(code, _body(BAD_REQUEST))

    def _send_preflight(self, origin: str) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        for name, value in COMMON_HEADERS:
            self.send_header(name, value)
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", PREFLIGHT_METHOD)
        self.send_header("Access-Control-Allow-Headers", "content-type, x-nodegarden-request")
        self.send_header("Access-Control-Max-Age", PREFLIGHT_MAX_AGE)
        self.end_headers()

    def _send(
        self,
        status: int,
        body: bytes,
        *,
        head: bool = False,
        origin: str | None = None,
        retry_after: int | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", JSON_TYPE)
        self.send_header("Content-Length", str(len(body)))
        for name, value in COMMON_HEADERS:
            self.send_header(name, value)
        if origin is not None:
            self.send_header("Access-Control-Allow-Origin", origin)
        if retry_after is not None:
            self.send_header("Retry-After", str(retry_after))
        if status == HTTPStatus.METHOD_NOT_ALLOWED:
            self.send_header("Allow", getattr(self, "_allow", ""))
        self.end_headers()
        # A HEAD response never carries a body, whatever it answers.
        if not head and getattr(self, "command", None) != "HEAD":
            self.wfile.write(body)


def valid_body(body: bytes) -> bool:
    """True only for a JSON text whose value is the empty object."""
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        return False
    if text.startswith("﻿"):
        return False

    def refuse_constant(_: str) -> Any:
        raise ValueError("non-finite number")

    try:
        value = json.loads(text, parse_constant=refuse_constant)
    except (ValueError, RecursionError):
        return False
    return type(value) is dict and not value


class RetryBridgeHTTPServer(ThreadingHTTPServer):
    """A threading IPv4 server with a hard cap on concurrent requests."""

    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        max_concurrent: int = MAX_CONCURRENT_REQUESTS,
    ) -> None:
        self._slots = threading.BoundedSemaphore(max_concurrent)
        super().__init__(address, handler)

    def server_bind(self) -> None:
        # HTTPServer.server_bind calls socket.getfqdn(), a resolver lookup that
        # can stall on an early-boot device with no DNS. Bind only.
        TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = port

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request: Any, client_address: Any) -> None:
        # A client that disconnects mid-response is not worth a traceback.
        return


def make_server(
    host: str = BIND_HOST,
    port: int = BIND_PORT,
    runner: Runner = _run,
    limiter: Limiter | None = None,
) -> RetryBridgeHTTPServer:
    handler = type(
        "BoundRetryBridgeRequestHandler",
        (RetryBridgeRequestHandler,),
        {
            "runner": staticmethod(runner),
            "limiter": limiter if limiter is not None else Limiter(),
        },
    )
    return RetryBridgeHTTPServer((host, port), handler)


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        _log("REFUSED: the bridge takes no arguments")
        return 2
    server = make_server()
    _log(f"serving the retry bridge on {BIND_HOST}:{server.server_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
