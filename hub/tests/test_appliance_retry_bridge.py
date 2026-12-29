"""D4.4.2.1 Appliance retry bridge and the first-boot page's Try again action.

The code under test:

* ``scripts/appliance/recovery/retry_bridge.py`` -- the unprivileged HTTP
  bridge on 8091 whose one capability is

      systemctl --no-ask-password start --job-mode=fail -- \\
          nodegarden-appliance-retry-convergence.service

* its unit, sysusers entry and polkit rule;
* ``scripts/appliance/bootstrap/retry_action.py`` and its integration into the
  read-only 8090 bootstrap page.

The invariants under test throughout:

    The bridge implements no retry rule: the qualified D4.3.1 helper decides.
    No request value reaches an argv; there is no shell; the argv is fixed.
    Nothing is dispatched before every request check has passed.
    A helper result is reported only when a NEW helper invocation proves it.
    202 means only "the helper allowed it and systemd accepted the job".
    Only the exact page origin on the same host gets CORS, never a wildcard,
      never credentials.
    polkit grants exactly one verb on exactly one unit to exactly one account.
    Port 8090 stays GET/HEAD-only and its status authority is unchanged.
    The D4.3.1 helper and its unit are byte-for-byte the qualified ones.

Nothing here needs root, a running systemd, polkit, a browser or a network
beyond loopback. ``systemctl`` is always an injected fake runner.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import http.client
import importlib.util
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
RECOVERY_DIR = APPLIANCE / "recovery"
BOOTSTRAP_DIR = APPLIANCE / "bootstrap"
BRIDGE_PY = RECOVERY_DIR / "retry_bridge.py"
BRIDGE_UNIT = RECOVERY_DIR / "nodegarden-appliance-retry-bridge.service"
BRIDGE_SYSUSERS = RECOVERY_DIR / "nodegarden-appliance-retry-bridge.sysusers"
POLKIT_RULE = RECOVERY_DIR / "60-nodegarden-appliance-retry-bridge.rules"
HELPER_PY = RECOVERY_DIR / "retry_convergence.py"
HELPER_UNIT_FILE = RECOVERY_DIR / "nodegarden-appliance-retry-convergence.service"
RETRY_ACTION_PY = BOOTSTRAP_DIR / "retry_action.py"
SERVICE_PY = BOOTSTRAP_DIR / "service.py"
STATUS_PY = APPLIANCE / "status" / "status.py"
STAGES = APPLIANCE / "stages.sh"

# The qualified D4.3.1 bytes (commit ea53cde, accepted evidence 86cabef3...).
D431_HELPER_SHA256 = "0f2973340b2d4828405a52b700f7d432629547b5e3b6f5f638e72a2e4ff384bd"
D431_UNIT_SHA256 = "b23ce4ab7fd74643c09c9ce63e912cef4596640f3e74ee88b2b15d137ad924dc"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# Taken before anything below imports the helper, and compared again after.
_HELPER_BYTES_AT_COLLECTION = _sha256(HELPER_PY)


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


bridge = _load("appliance_retry_bridge", BRIDGE_PY)
helper = _load("appliance_retry_bridge_helper_reference", HELPER_PY)
status = _load("appliance_retry_bridge_status_reference", STATUS_PY)
service = _load("appliance_retry_bridge_bootstrap_service", SERVICE_PY)
evidence = service.evidence
retry_action = service.retry_action

BOOT_A = "11111111-2222-3333-4444-555555555555"
STAMP = "2026-09-26T08:41:07Z"
ID_OLD = "0123456789abcdef0123456789abcdef"
ID_NEW = "fedcba9876543210fedcba9876543210"
HELPER_UNIT = "nodegarden-appliance-retry-convergence.service"

MDNS_HOST = "nodegarden.local:8091"
MDNS_ORIGIN = "http://nodegarden.local:8090"
IPV4_HOST = "192.168.4.31:8091"
IPV4_ORIGIN = "http://192.168.4.31:8090"


# ── A fake systemctl ───────────────────────────────────────────


@dataclass
class FakeSystemctl:
    """Answers the bridge's three fixed argvs; records every call.

    ``start`` is the start's exit status, or an exception to raise. ``after``
    is the post-start ``show`` output as (InvocationID, Result, ExecMainStatus).
    """

    before: str = ID_OLD
    start: int | BaseException = 0
    after: tuple[str, str, str] | None = (ID_NEW, "exit-code", "3")
    before_rc: int = 0
    after_rc: int = 0
    before_raw: str | None = None
    after_raw: str | None = None
    gate: threading.Event | None = None
    calls: list[tuple[tuple[str, ...], float]] = field(default_factory=list)

    def __call__(self, argv: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
        self.calls.append((tuple(argv), timeout))
        if tuple(argv) == bridge.SHOW_BEFORE_ARGV:
            out = self.before_raw if self.before_raw is not None else f"InvocationID={self.before}\n"
            return subprocess.CompletedProcess(argv, self.before_rc, out.encode(), b"")
        if tuple(argv) == bridge.START_ARGV:
            if self.gate is not None:
                assert self.gate.wait(10)
            if isinstance(self.start, BaseException):
                raise self.start
            return subprocess.CompletedProcess(argv, self.start, b"", b"")
        if tuple(argv) == bridge.SHOW_AFTER_ARGV:
            if self.after_raw is not None:
                out = self.after_raw
            elif self.after is None:
                out = ""
            else:
                invocation, result, code = self.after
                out = f"InvocationID={invocation}\nResult={result}\nExecMainStatus={code}\n"
            return subprocess.CompletedProcess(argv, self.after_rc, out.encode(), b"")
        raise AssertionError(f"unexpected argv {argv!r}")

    @property
    def starts(self) -> int:
        return sum(1 for argv, _ in self.calls if argv == bridge.START_ARGV)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


# ── A running bridge on loopback ───────────────────────────────


@dataclass
class Response:
    status: int
    headers: dict[str, list[str]]
    body: bytes

    def header(self, name: str) -> str | None:
        values = self.headers.get(name.lower())
        assert values is None or len(values) == 1, (name, values)
        return values[0] if values else None

    def json(self) -> dict[str, Any]:
        return json.loads(self.body)


class Bridge:
    def __init__(self, runner: FakeSystemctl, clock: Clock | None = None) -> None:
        self.runner = runner
        self.clock = clock or Clock()
        self.server = bridge.make_server(
            host="127.0.0.1", port=0, runner=runner,
            limiter=bridge.Limiter(clock=self.clock),
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def raw(self, data: bytes, timeout: float = 15) -> Response:
        with socket.create_connection(("127.0.0.1", self.port), timeout=timeout) as sock:
            sock.sendall(data)
            chunks = []
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        raw = b"".join(chunks)
        if not raw.startswith(b"HTTP/"):
            # http.server answers a request it takes for HTTP/0.9 with a
            # body only: no status line, no headers.
            return Response(0, {}, raw)
        head, _, body = raw.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        status_code = int(lines[0].split(" ", 2)[1])
        headers: dict[str, list[str]] = {}
        for line in lines[1:]:
            name, _, value = line.partition(":")
            headers.setdefault(name.strip().lower(), []).append(value.strip())
        return Response(status_code, headers, body)

    def request(
        self,
        method: str = "POST",
        path: str = "/api/retry",
        headers: list[tuple[str, str]] | None = None,
        body: bytes | None = None,
    ) -> Response:
        lines = [f"{method} {path} HTTP/1.1"]
        for name, value in headers or []:
            lines.append(f"{name}: {value}")
        data = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + (body or b"")
        return self.raw(data)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def serve():
    running: list[Bridge] = []

    def start(runner: FakeSystemctl | None = None, clock: Clock | None = None) -> Bridge:
        instance = Bridge(runner if runner is not None else FakeSystemctl(start=0), clock)
        running.append(instance)
        return instance

    yield start
    for instance in running:
        instance.close()


def _post_headers(
    host: str = MDNS_HOST, origin: str | None = MDNS_ORIGIN, *,
    content_type: str | None = "application/json", marker: str | None = "retry-convergence",
    length: int | None = 2, extra: list[tuple[str, str]] | None = None,
) -> list[tuple[str, str]]:
    headers = [("Host", host)]
    if origin is not None:
        headers.append(("Origin", origin))
    if marker is not None:
        headers.append(("X-NodeGarden-Request", marker))
    if content_type is not None:
        headers.append(("Content-Type", content_type))
    if length is not None:
        headers.append(("Content-Length", str(length)))
    return headers + (extra or [])


def _post(running: Bridge, body: bytes = b"{}", **kwargs: Any) -> Response:
    kwargs.setdefault("length", len(body))
    return running.request("POST", "/api/retry", _post_headers(**kwargs), body)


def _preflight_headers(
    host: str = MDNS_HOST, origin: str | None = MDNS_ORIGIN, *,
    method: str | None = "POST", requested: str | None = "content-type,x-nodegarden-request",
    extra: list[tuple[str, str]] | None = None,
) -> list[tuple[str, str]]:
    headers = [("Host", host)]
    if origin is not None:
        headers.append(("Origin", origin))
    if method is not None:
        headers.append(("Access-Control-Request-Method", method))
    if requested is not None:
        headers.append(("Access-Control-Request-Headers", requested))
    return headers + (extra or [])


COMMON = {
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "content-security-policy": "default-src 'none'; frame-ancestors 'none'",
    "cross-origin-resource-policy": "same-site",
    "vary": "Origin",
}


def _assert_common(response: Response) -> None:
    for name, value in COMMON.items():
        assert response.header(name) == value, (name, response.headers)
    assert "access-control-allow-credentials" not in response.headers
    assert response.header("access-control-allow-origin") != "*"


def _assert_result(response: Response, status_code: int, result: str) -> None:
    _assert_common(response)
    assert response.status == status_code, (response.status, response.body)
    assert response.header("content-type") == "application/json"
    assert response.json() == {"schema": bridge.SCHEMA, "result": result}


# ── The contract constants ─────────────────────────────────────


def test_bridge_binds_ipv4_8091_and_names_its_schema():
    assert bridge.BIND_HOST == "0.0.0.0"
    assert bridge.BIND_PORT == 8091
    assert bridge.PRESENTATION_PORT == 8090
    assert bridge.SCHEMA == "nodegarden-appliance-retry-bridge-1"
    assert bridge.MAX_BODY_BYTES == 64
    assert bridge.RetryBridgeHTTPServer.address_family == socket.AF_INET
    assert set(bridge.RESULTS) == {
        "accepted", "not_eligible", "rate_limited", "start_failed", "unavailable",
        "forbidden", "bad_request", "not_found", "method_not_allowed",
        "length_required", "payload_too_large", "unsupported_media_type",
    }
    assert len(bridge.RESULTS) == len(set(bridge.RESULTS))


def test_the_one_start_argv_is_fixed_and_targets_only_the_helper_unit():
    assert bridge.START_ARGV == (
        "/usr/bin/systemctl", "--no-ask-password", "start", "--job-mode=fail", "--",
        "nodegarden-appliance-retry-convergence.service",
    )
    assert bridge.SHOW_BEFORE_ARGV == (
        "/usr/bin/systemctl", "--no-ask-password", "show", "--no-pager",
        "--property=InvocationID", "--", HELPER_UNIT,
    )
    assert bridge.SHOW_AFTER_ARGV == (
        "/usr/bin/systemctl", "--no-ask-password", "show", "--no-pager",
        "--property=InvocationID,Result,ExecMainStatus", "--", HELPER_UNIT,
    )
    # Synchronous and bounded: the helper's TimeoutStartSec=30s plus margin.
    assert "--no-block" not in bridge.START_ARGV
    assert "TimeoutStartSec=30s" in HELPER_UNIT_FILE.read_text()
    assert 30 < bridge.START_TIMEOUT_SECONDS <= 45


def _code_strings(tree: ast.AST) -> list[str]:
    docstrings: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    return [
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
    ]


BRIDGE_TREE = ast.parse(BRIDGE_PY.read_text())


def test_bridge_never_names_another_unit_or_verb():
    strings = _code_strings(BRIDGE_TREE)
    assert [s for s in strings if s.endswith((".service", ".target", ".socket", ".timer"))] == [HELPER_UNIT]
    for verb in ("restart", "stop", "reload", "try-restart", "reset-failed", "kill", "isolate",
                 "enable", "disable", "mask", "reboot", "poweroff", "--no-block", "daemon-reload"):
        assert verb not in strings, verb
    assert [s for s in strings if s in ("start", "show")] == ["start", "show", "show"]
    text = BRIDGE_PY.read_text()
    assert "nodegarden-appliance-converge.service" not in text
    for token in ("shell=True", "os.system", "os.popen", "sudo", "pkexec", "Popen(", "eval(", "exec("):
        assert token not in text, token


def test_the_runner_is_called_only_with_the_fixed_argvs():
    calls = [
        node for node in ast.walk(BRIDGE_TREE)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "runner"
    ]
    rendered = sorted(ast.unparse(call) for call in calls)
    assert rendered == [
        "runner(list(START_ARGV), START_TIMEOUT_SECONDS)",
        "runner(list(argv), SHOW_TIMEOUT_SECONDS)",
    ]
    reads = sorted(
        ast.unparse(node) for node in ast.walk(BRIDGE_TREE)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "read_helper"
    )
    assert reads == [
        "read_helper(runner, SHOW_AFTER_ARGV, ('InvocationID', 'Result', 'ExecMainStatus'))",
        "read_helper(runner, SHOW_BEFORE_ARGV, ('InvocationID',))",
    ]
    # Exactly one subprocess call, with no shell and a deterministic env.
    runs = [
        node for node in ast.walk(BRIDGE_TREE)
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "subprocess.run"
    ]
    assert len(runs) == 1
    keywords = {k.arg: ast.unparse(k.value) for k in runs[0].keywords}
    assert "shell" not in keywords
    assert keywords["env"] == "_SYSTEMCTL_ENV" and keywords["cwd"] == "'/'"
    assert keywords["stdin"] == "subprocess.DEVNULL" and keywords["timeout"] == "timeout"


def test_systemctl_environment_is_deterministic_and_documents_ignore_chroot():
    assert bridge._SYSTEMCTL_ENV == {
        "LC_ALL": "C", "PATH": "/usr/bin:/bin", "SYSTEMD_COLORS": "0", "SYSTEMD_IGNORE_CHROOT": "1",
    }
    text = BRIDGE_PY.read_text()
    # Why it is set is written beside it: a chroot-detected `start` exits 0
    # without doing anything, which would be a false 202.
    comment = text[:text.index("_SYSTEMCTL_ENV = {")]
    assert "SYSTEMD_IGNORE_CHROOT=1" in comment and "ProtectProc=invisible" in comment
    assert "202 accepted" in comment


def test_real_runner_uses_no_shell_and_passes_argv_through(monkeypatch):
    seen: dict[str, Any] = {}

    def fake_run(argv, **kwargs):
        seen["argv"], seen["kwargs"] = argv, kwargs
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(bridge.subprocess, "run", fake_run)
    bridge._run(list(bridge.START_ARGV), 40.0)
    assert seen["argv"] == list(bridge.START_ARGV)
    assert "shell" not in seen["kwargs"]
    assert seen["kwargs"]["env"] == bridge._SYSTEMCTL_ENV
    assert seen["kwargs"]["timeout"] == 40.0


# ── Dispatch and helper-result proof ───────────────────────────


def test_helper_success_is_202_accepted(serve):
    runner = FakeSystemctl(start=0)
    response = _post(serve(runner))
    _assert_result(response, 202, "accepted")
    assert response.header("access-control-allow-origin") == MDNS_ORIGIN
    assert response.header("retry-after") is None
    assert [argv for argv, _ in runner.calls] == [bridge.SHOW_BEFORE_ARGV, bridge.START_ARGV]
    assert [timeout for _, timeout in runner.calls] == [5.0, 40.0]


@pytest.mark.parametrize(("code", "status_code", "result", "retry_after"), [
    ("3", 409, "not_eligible", None),
    ("4", 429, "rate_limited", "60"),
    ("1", 503, "start_failed", None),
    ("2", 503, "unavailable", None),
    ("0", 503, "unavailable", None),
    ("7", 503, "unavailable", None),
    ("255", 503, "unavailable", None),
])
def test_a_new_helper_invocation_maps_its_exit_status(serve, code, status_code, result, retry_after):
    runner = FakeSystemctl(start=1, after=(ID_NEW, "exit-code", code))
    response = _post(serve(runner))
    _assert_result(response, status_code, result)
    assert response.header("retry-after") == retry_after
    assert [argv for argv, _ in runner.calls] == [
        bridge.SHOW_BEFORE_ARGV, bridge.START_ARGV, bridge.SHOW_AFTER_ARGV,
    ]


@pytest.mark.parametrize("before", [ID_OLD, ""])
def test_a_helper_result_from_the_first_ever_invocation_is_proof(serve, before):
    runner = FakeSystemctl(before=before, start=1, after=(ID_NEW, "exit-code", "3"))
    _assert_result(_post(serve(runner)), 409, "not_eligible")


@pytest.mark.parametrize(("after", "why"), [
    ((ID_OLD, "exit-code", "3"), "unchanged InvocationID: an OLD helper result"),
    ((ID_OLD, "exit-code", "4"), "unchanged InvocationID: an OLD cooldown"),
    (("", "success", "0"), "no invocation at all (polkit refused, or garbage-collected)"),
    ((ID_NEW, "timeout", "0"), "helper timed out under systemd"),
    ((ID_NEW, "signal", "9"), "helper killed"),
    ((ID_NEW, "success", "0"), "no failure result to map"),
])
def test_failure_without_proof_of_a_new_helper_run_is_unavailable(serve, after, why):
    runner = FakeSystemctl(start=1, after=after)
    _assert_result(_post(serve(runner)), 503, "unavailable")


@pytest.mark.parametrize("raw", [
    "",
    "InvocationID=zzzz\nResult=exit-code\nExecMainStatus=3\n",
    f"InvocationID={ID_NEW}\nResult=exit-code\n",
    f"InvocationID={ID_NEW}\nResult=exit-code\nExecMainStatus=3\nExecMainStatus=4\n",
    f"InvocationID={ID_NEW}\nResult=Exit Code\nExecMainStatus=3\n",
    f"InvocationID={ID_NEW}\nResult=exit-code\nExecMainStatus=-3\n",
    f"InvocationID={ID_NEW}\nResult=exit-code\nExecMainStatus=3\nMainPID=1\n",
    f"InvocationID={ID_NEW.upper()}\nResult=exit-code\nExecMainStatus=3\n",
])
def test_an_unreadable_helper_result_is_unavailable(serve, raw):
    runner = FakeSystemctl(start=1, after_raw=raw)
    _assert_result(_post(serve(runner)), 503, "unavailable")


def test_a_failed_result_read_is_unavailable(serve):
    runner = FakeSystemctl(start=1, after_rc=1)
    _assert_result(_post(serve(runner)), 503, "unavailable")


@pytest.mark.parametrize("error", [
    subprocess.TimeoutExpired(["systemctl"], 40.0),
    OSError("no systemctl"),
])
def test_a_start_that_times_out_or_cannot_run_is_unavailable(serve, error):
    runner = FakeSystemctl(start=error)
    _assert_result(_post(serve(runner)), 503, "unavailable")
    assert bridge.SHOW_AFTER_ARGV not in [argv for argv, _ in runner.calls]


@pytest.mark.parametrize(("before_rc", "before_raw"), [
    (1, None),
    (0, "InvocationID=not-an-id\n"),
    (0, ""),
    (0, f"InvocationID={ID_OLD}\nInvocationID={ID_OLD}\n"),
])
def test_without_the_prior_invocation_id_nothing_is_started(serve, before_rc, before_raw):
    runner = FakeSystemctl(start=0, before_rc=before_rc, before_raw=before_raw)
    _assert_result(_post(serve(runner)), 503, "unavailable")
    assert runner.starts == 0


def test_polkit_refusal_is_unavailable_never_not_eligible(serve):
    """systemctl exits 1 on "Access denied", the helper never ran, and its old
    failed invocation is still what the unit shows."""
    runner = FakeSystemctl(before=ID_OLD, start=1, after=(ID_OLD, "exit-code", "3"))
    _assert_result(_post(serve(runner)), 503, "unavailable")


def test_classify_is_the_documented_mapping():
    assert bridge.classify(ID_OLD, None) == bridge.OUTCOME_UNAVAILABLE
    new = {"InvocationID": ID_NEW, "Result": "exit-code"}
    assert bridge.classify(ID_OLD, {**new, "ExecMainStatus": "3"}).status == 409
    assert bridge.classify(ID_OLD, {**new, "ExecMainStatus": "4"}).retry_after == 60
    assert bridge.classify(ID_OLD, {**new, "ExecMainStatus": "1"}).result == "start_failed"


# ── The bridge's own limiter ───────────────────────────────────


def test_bridge_interval_is_429_retry_after_5_and_does_not_dispatch(serve):
    runner, clock = FakeSystemctl(start=0), Clock()
    running = serve(runner, clock)
    _assert_result(_post(running), 202, "accepted")
    clock.now += 4.9
    limited = _post(running)
    _assert_result(limited, 429, "rate_limited")
    assert limited.header("retry-after") == "5"
    assert limited.header("access-control-allow-origin") == MDNS_ORIGIN
    assert runner.starts == 1
    clock.now += 0.1
    _assert_result(_post(running), 202, "accepted")
    assert runner.starts == 2


def test_a_failed_dispatch_still_counts_against_the_interval(serve):
    runner, clock = FakeSystemctl(start=1, after=(ID_NEW, "exit-code", "3")), Clock()
    running = serve(runner, clock)
    _assert_result(_post(running), 409, "not_eligible")
    _assert_result(_post(running), 429, "rate_limited")
    assert runner.starts == 1


def test_a_refused_request_does_not_consume_the_interval(serve):
    runner, clock = FakeSystemctl(start=0), Clock()
    running = serve(runner, clock)
    _assert_result(_post(running, origin="http://evil.example"), 403, "forbidden")
    _assert_result(_post(running, b'{"a":1}'), 400, "bad_request")
    _assert_result(_post(running), 202, "accepted")


def test_an_in_flight_dispatch_makes_a_second_request_429_without_dispatch(serve):
    gate = threading.Event()
    runner = FakeSystemctl(start=0, gate=gate)
    running = serve(runner, Clock())
    first: list[Response] = []
    thread = threading.Thread(target=lambda: first.append(_post(running)))
    thread.start()
    deadline = time.monotonic() + 10
    while runner.starts == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    try:
        second = _post(running)
        _assert_result(second, 429, "rate_limited")
        assert second.header("retry-after") is None
    finally:
        gate.set()
        thread.join(10)
    _assert_result(first[0], 202, "accepted")
    assert runner.starts == 1


def test_the_limiter_resets_with_the_process():
    clock = Clock()
    ran: list[int] = []
    first = bridge.Limiter(clock=clock)
    assert first.run(lambda: ran.append(1) or bridge.OUTCOME_ACCEPTED) == bridge.OUTCOME_ACCEPTED
    assert first.run(lambda: ran.append(2) or bridge.OUTCOME_ACCEPTED) == bridge.OUTCOME_BRIDGE_INTERVAL
    restarted = bridge.Limiter(clock=clock)
    assert restarted.run(lambda: ran.append(3) or bridge.OUTCOME_ACCEPTED) == bridge.OUTCOME_ACCEPTED
    assert ran == [1, 3]
    assert bridge.BRIDGE_MIN_INTERVAL_SECONDS == 5


def test_the_bridge_has_no_cooldown_or_retry_rule_of_its_own():
    """Retry authority is the helper's: the bridge reads no status, no boot id,
    no unit state of convergence, and keeps nothing across restarts."""
    text = BRIDGE_PY.read_text()
    for token in ("/run/", "/var/", "boot_id", "status.py", "read_record", "open(",
                  "RETRYABLE", "docker_unavailable", "auto-restart", "flock"):
        assert token not in text, token
    assert bridge.HELPER_COOLDOWN_SECONDS == helper.MANUAL_RETRY_COOLDOWN_NS // 1_000_000_000
    assert (bridge.HELPER_EXIT_START_FAILED, bridge.HELPER_EXIT_DENIED, bridge.HELPER_EXIT_RATE_LIMITED) == (
        helper.EXIT_START_FAILED, helper.EXIT_DENIED, helper.EXIT_RATE_LIMITED,
    )


# ── Request validation. Nothing is dispatched on any refusal. ──


BAD_BODIES = {
    "malformed": b"{",
    "trailing": b"{}x",
    "extra key": b'{"unit":"docker.service"}',
    "empty key": b'{"":0}',
    "nested": b'{"a":{}}',
    "array": b"[]",
    "null": b"null",
    "number": b"0",
    "string": b'""',
    "true": b"true",
    "nan": b"NaN",
    "bom": "﻿{}".encode(),
    "latin1": b"{\xff}",
    "empty": b"",
    "two objects": b"{}{}",
}


@pytest.mark.parametrize("body", list(BAD_BODIES))
def test_any_body_but_the_empty_object_is_400(serve, body):
    runner = FakeSystemctl()
    response = _post(serve(runner), BAD_BODIES[body])
    _assert_result(response, 400, "bad_request")
    assert runner.calls == []


@pytest.mark.parametrize("body", [b"{}", b"{ }", b" {}\n", b"{\t}"])
def test_the_empty_object_is_accepted_in_any_json_spelling(serve, body):
    _assert_result(_post(serve(FakeSystemctl(start=0)), body), 202, "accepted")


def test_an_oversize_body_is_413_without_dispatch(serve):
    runner = FakeSystemctl()
    body = b"{" + b" " * 63 + b"}"
    assert len(body) == 65
    _assert_result(_post(serve(runner), body), 413, "payload_too_large")
    assert runner.calls == []
    # 64 bytes exactly is within the limit.
    _assert_result(_post(serve(FakeSystemctl(start=0)), b"{" + b" " * 62 + b"}"), 202, "accepted")


def test_a_missing_content_length_is_411(serve):
    runner = FakeSystemctl()
    response = serve(runner).request("POST", "/api/retry", _post_headers(length=None), b"{}")
    _assert_result(response, 411, "length_required")
    assert runner.calls == []


@pytest.mark.parametrize("value", ["-2", "2x", "0x2", "", "1e1", "99999999"])
def test_a_malformed_content_length_is_refused(serve, value):
    runner = FakeSystemctl()
    headers = [h for h in _post_headers() if h[0] != "Content-Length"] + [("Content-Length", value)]
    response = serve(runner).request("POST", "/api/retry", headers, b"{}")
    assert response.status in (400, 413)
    assert runner.calls == []


def test_a_duplicate_content_length_is_400(serve):
    runner = FakeSystemctl()
    response = serve(runner).request(
        "POST", "/api/retry", _post_headers(extra=[("Content-Length", "2")]), b"{}"
    )
    _assert_result(response, 400, "bad_request")
    assert runner.calls == []


def test_a_short_body_is_400_after_the_socket_timeout(serve):
    runner = FakeSystemctl()
    running = serve(runner)
    running.server.RequestHandlerClass.timeout = 0.5
    response = running.request("POST", "/api/retry", _post_headers(length=10), b"{}")
    assert response.status in (400, 503)
    assert runner.calls == []


@pytest.mark.parametrize("encoding", ["chunked", "identity", "gzip, chunked"])
def test_transfer_encoding_is_refused(serve, encoding):
    runner = FakeSystemctl()
    response = serve(runner).request(
        "POST", "/api/retry", _post_headers(extra=[("Transfer-Encoding", encoding)]), b"{}"
    )
    _assert_result(response, 400, "bad_request")
    assert runner.calls == []


@pytest.mark.parametrize("content_type", [
    None,
    "text/plain",
    "text/plain;charset=UTF-8",
    "application/x-www-form-urlencoded",
    "multipart/form-data; boundary=x",
    "application/json; charset=iso-8859-1",
    "application/json-patch+json",
    "application/jsonx",
    "application/json; charset=utf-8; x=y",
])
def test_anything_but_json_is_415(serve, content_type):
    runner = FakeSystemctl()
    _assert_result(_post(serve(runner), content_type=content_type), 415, "unsupported_media_type")
    assert runner.calls == []


@pytest.mark.parametrize("content_type", [
    "application/json", "application/json; charset=utf-8", "Application/JSON;charset=UTF-8",
])
def test_json_with_or_without_utf8_charset_is_accepted(serve, content_type):
    _assert_result(_post(serve(FakeSystemctl(start=0)), content_type=content_type), 202, "accepted")


@pytest.mark.parametrize("marker", [None, "", "retry", "Retry-Convergence", "retry-convergence "])
def test_the_custom_header_is_required_exactly(serve, marker):
    runner = FakeSystemctl()
    response = _post(serve(runner), marker=marker)
    _assert_result(response, 403, "forbidden")
    assert "access-control-allow-origin" not in response.headers
    assert runner.calls == []


def test_a_duplicated_custom_header_is_403(serve):
    runner = FakeSystemctl()
    response = _post(serve(runner), extra=[("X-NodeGarden-Request", "retry-convergence")])
    _assert_result(response, 403, "forbidden")
    assert runner.calls == []


@pytest.mark.parametrize(("method", "path", "allow"), [
    ("GET", "/api/retry", "OPTIONS, POST"),
    ("HEAD", "/api/retry", "OPTIONS, POST"),
    ("PUT", "/api/retry", "OPTIONS, POST"),
    ("DELETE", "/api/retry", "OPTIONS, POST"),
    ("PATCH", "/api/retry", "OPTIONS, POST"),
    ("POST", "/health", "GET, HEAD"),
    ("OPTIONS", "/health", "GET, HEAD"),
    ("PUT", "/health", "GET, HEAD"),
])
def test_a_wrong_method_is_405_with_allow(serve, method, path, allow):
    runner = FakeSystemctl()
    response = serve(runner).request(method, path, _post_headers(), b"{}")
    assert response.status == 405
    _assert_common(response)
    assert response.header("allow") == allow
    if method == "HEAD":
        assert response.body == b""
    else:
        assert response.json() == {"schema": bridge.SCHEMA, "result": "method_not_allowed"}
    assert runner.calls == []


@pytest.mark.parametrize("path", [
    # (A leading "//" is collapsed to "/" by http.server itself before routing.)
    "/", "/api/status", "/api/retry/", "/api/retry?unit=docker.service", "/API/RETRY",
    "/api/retry-convergence", "/health/", "/health?x", "/api/./retry", "/api//retry",
    "http://nodegarden.local:8091/api/retry", "*",
])
def test_every_other_path_is_404(serve, path):
    runner = FakeSystemctl()
    response = serve(runner).request("POST", path, _post_headers(), b"{}")
    _assert_result(response, 404, "not_found")
    assert runner.calls == []


# ── Host, Origin and fetch metadata ────────────────────────────


@pytest.mark.parametrize("origin", [
    None,
    "null",
    "",
    "https://nodegarden.local:8090",
    "http://nodegarden.local:8091",
    "http://nodegarden.local",
    "http://nodegarden.local:8090/",
    "http://nodegarden-2.local:8090",
    "http://NODEGARDEN.local:8090",
    "http://evil.example",
    "http://nodegarden.local.evil.example:8090",
    "http://192.168.4.31:8090",
    "*",
])
def test_an_origin_other_than_the_page_on_this_host_is_403(serve, origin):
    runner = FakeSystemctl()
    response = _post(serve(runner), origin=origin)
    _assert_result(response, 403, "forbidden")
    assert "access-control-allow-origin" not in response.headers
    assert runner.calls == []


def test_a_duplicated_origin_is_403(serve):
    runner = FakeSystemctl()
    response = _post(serve(runner), extra=[("Origin", MDNS_ORIGIN)])
    _assert_result(response, 403, "forbidden")
    assert runner.calls == []


@pytest.mark.parametrize("host", [
    None,
    "nodegarden.local",
    "nodegarden.local:8090",
    "nodegarden.local:80",
    "nodegarden.local:08091",
    "nodegarden.local.:8091",
    "evil.example:8091",
    "nodegarden.local.evil.example:8091",
    "nodegarden-x.local:8091",
    "user@nodegarden.local:8091",
    "[::1]:8091",
    "[fe80::1]:8091",
    "192.168.4.31",
    "192.168.004.31:8091",
    "192.168.4:8091",
    "nodegarden.local:8091/x",
    "localhost:8091",
])
def test_a_host_outside_the_bootstrap_concept_or_port_is_403(serve, host):
    runner = FakeSystemctl()
    headers = [h for h in _post_headers() if h[0] != "Host"]
    if host is not None:
        headers.insert(0, ("Host", host))
    response = serve(runner).request("POST", "/api/retry", headers, b"{}")
    _assert_result(response, 403, "forbidden")
    assert "access-control-allow-origin" not in response.headers
    assert runner.calls == []


def test_a_duplicated_host_is_403(serve):
    runner = FakeSystemctl()
    response = _post(serve(runner), extra=[("Host", MDNS_HOST)])
    _assert_result(response, 403, "forbidden")
    assert runner.calls == []


@pytest.mark.parametrize(("host", "origin"), [
    ("nodegarden.local:8091", "http://nodegarden.local:8090"),
    ("NodeGarden.LOCAL:8091", "http://nodegarden.local:8090"),
    ("nodegarden-12.local:8091", "http://nodegarden-12.local:8090"),
    ("192.168.4.31:8091", "http://192.168.4.31:8090"),
    ("10.0.0.2:8091", "http://10.0.0.2:8090"),
])
def test_the_page_origin_on_the_same_host_is_accepted(serve, host, origin):
    response = _post(serve(FakeSystemctl(start=0)), host=host, origin=origin)
    _assert_result(response, 202, "accepted")
    assert response.header("access-control-allow-origin") == origin


def test_the_host_concept_is_the_bootstrap_pages():
    assert bridge._LOCAL_HOST.pattern == service._LOCAL_HOST.pattern
    assert bridge._LOCAL_HOST.flags == service._LOCAL_HOST.flags
    for hostname in ("nodegarden.local", "NodeGarden-3.Local", "192.168.1.9", "evil.example",
                     "nodegarden.local.", "[::1]", "nodegarden-.local"):
        bridge_ok = bridge.accepted_host(f"{hostname}:8091", 8091) is not None
        page_ok = service.page_hostname(f"{hostname}:8090") is not None
        assert bridge_ok == page_ok, hostname
        link = service.normal_ui_url(f"{hostname}:8090")
        assert (link != "http://nodegarden.local/" or hostname.lower() == "nodegarden.local") == page_ok


@pytest.mark.parametrize("site", ["cross-site", "Cross-Site", " cross-site "])
def test_cross_site_fetch_metadata_is_403(serve, site):
    runner = FakeSystemctl()
    response = _post(serve(runner), extra=[("Sec-Fetch-Site", site)])
    _assert_result(response, 403, "forbidden")
    assert runner.calls == []


@pytest.mark.parametrize("site", ["same-site", "same-origin", "none"])
def test_same_site_fetch_metadata_is_accepted(serve, site):
    response = _post(serve(FakeSystemctl(start=0)), extra=[("Sec-Fetch-Site", site)])
    _assert_result(response, 202, "accepted")


def test_direct_curl_without_origin_is_refused(serve):
    """What `curl -X POST -H 'Content-Type: application/json' -d '{}'` sends."""
    runner = FakeSystemctl()
    response = serve(runner).request(
        "POST", "/api/retry",
        [("Host", MDNS_HOST), ("User-Agent", "curl/8"), ("Accept", "*/*"),
         ("Content-Type", "application/json"), ("Content-Length", "2")],
        b"{}",
    )
    _assert_result(response, 403, "forbidden")
    assert runner.calls == []


@pytest.mark.parametrize(("content_type", "body", "marker"), [
    # <form method=post enctype=...>: no custom header is possible.
    ("application/x-www-form-urlencoded", b"a=b", None),
    ("multipart/form-data; boundary=x", b"--x--", None),
    ("text/plain", b"{}", None),
    # navigator.sendBeacon / fetch no-cors: CORS-safelisted type only.
    ("text/plain;charset=UTF-8", b"{}", None),
])
def test_cross_site_simple_requests_cannot_invoke_the_capability(serve, content_type, body, marker):
    runner = FakeSystemctl()
    response = _post(
        serve(runner), body, origin="http://evil.example", content_type=content_type, marker=marker,
        extra=[("Sec-Fetch-Site", "cross-site")],
    )
    assert response.status == 403
    assert runner.calls == []
    # Even with a forged same-host Origin, a simple request still lacks the
    # custom header or the JSON type.
    response = _post(serve(runner), body, content_type=content_type, marker=marker)
    assert response.status in (403, 415)
    assert runner.calls == []


# ── CORS preflight ─────────────────────────────────────────────


@pytest.mark.parametrize(("host", "origin"), [
    (MDNS_HOST, MDNS_ORIGIN),
    ("nodegarden-4.local:8091", "http://nodegarden-4.local:8090"),
    (IPV4_HOST, IPV4_ORIGIN),
])
def test_an_allowed_preflight_is_204_with_exact_cors(serve, host, origin):
    runner = FakeSystemctl()
    response = serve(runner).request("OPTIONS", "/api/retry", _preflight_headers(host, origin))
    assert response.status == 204
    _assert_common(response)
    assert response.body == b""
    assert response.header("access-control-allow-origin") == origin
    assert response.header("access-control-allow-methods") == "POST"
    assert response.header("access-control-allow-headers") == "content-type, x-nodegarden-request"
    assert response.header("access-control-max-age") == "60"
    assert "access-control-allow-credentials" not in response.headers
    assert "content-length" not in response.headers
    assert runner.calls == []


@pytest.mark.parametrize("requested", [
    None, "", "content-type", "X-NodeGarden-Request", "Content-Type, X-NodeGarden-Request",
])
def test_a_preflight_may_ask_for_any_subset_of_the_two_headers(serve, requested):
    response = serve(FakeSystemctl()).request(
        "OPTIONS", "/api/retry", _preflight_headers(requested=requested)
    )
    assert response.status == 204


HOSTILE_PREFLIGHTS = {
    "evil origin": _preflight_headers(origin="http://evil.example"),
    "null origin": _preflight_headers(origin="null"),
    "no origin": _preflight_headers(origin=None),
    "https origin": _preflight_headers(origin="https://nodegarden.local:8090"),
    "other port": _preflight_headers(origin="http://nodegarden.local:8091"),
    "other host": _preflight_headers(host="evil.example:8091", origin="http://evil.example:8090"),
    "wrong port host": _preflight_headers(host="nodegarden.local:8090"),
    "PUT": _preflight_headers(method="PUT"),
    "DELETE": _preflight_headers(method="DELETE"),
    "lowercase post": _preflight_headers(method="post"),
    "no method": _preflight_headers(method=None),
    "authorization header": _preflight_headers(requested="content-type,authorization"),
    "cookie header": _preflight_headers(requested="cookie"),
    "wildcard header": _preflight_headers(requested="*"),
    "cross-site": _preflight_headers(extra=[("Sec-Fetch-Site", "cross-site")]),
    "private network": _preflight_headers(
        origin="http://evil.example", extra=[("Access-Control-Request-Private-Network", "true")]
    ),
}


@pytest.mark.parametrize("case", list(HOSTILE_PREFLIGHTS))
def test_a_hostile_preflight_is_403_without_cors(serve, case):
    runner = FakeSystemctl()
    response = serve(runner).request("OPTIONS", "/api/retry", HOSTILE_PREFLIGHTS[case])
    _assert_result(response, 403, "forbidden")
    for name in response.headers:
        assert not name.startswith("access-control-"), (case, name)
    assert runner.calls == []


def test_no_response_ever_carries_wildcard_cors_or_credentials(serve):
    runner = FakeSystemctl(start=0)
    running = serve(runner, Clock())
    responses = [
        _post(running),
        _post(running),
        _post(running, origin="http://evil.example"),
        running.request("OPTIONS", "/api/retry", _preflight_headers()),
        running.request("OPTIONS", "/api/retry", HOSTILE_PREFLIGHTS["evil origin"]),
        running.request("GET", "/health", [("Host", MDNS_HOST), ("Origin", MDNS_ORIGIN)]),
        running.request("GET", "/nope", [("Host", MDNS_HOST), ("Origin", MDNS_ORIGIN)]),
    ]
    for response in responses:
        _assert_common(response)
        acao = response.header("access-control-allow-origin")
        assert acao in (None, MDNS_ORIGIN)


def test_health_carries_no_cors(serve):
    response = serve(FakeSystemctl()).request(
        "GET", "/health", [("Host", MDNS_HOST), ("Origin", MDNS_ORIGIN)]
    )
    assert "access-control-allow-origin" not in response.headers


# ── /health ────────────────────────────────────────────────────


def test_health_is_liveness_only(serve):
    runner = FakeSystemctl()
    running = serve(runner)
    response = running.request("GET", "/health", [("Host", "anything")])
    assert response.status == 200
    _assert_common(response)
    assert response.header("content-type") == "application/json"
    assert response.body == b'{"status":"ok"}'
    head = running.request("HEAD", "/health", [("Host", "anything")])
    assert head.status == 200 and head.body == b""
    assert head.header("content-length") == str(len(b'{"status":"ok"}'))
    assert runner.calls == []


# ── Responses never echo the request ───────────────────────────


def test_no_request_value_is_echoed(serve):
    marker = "<script>zzq-injected</script>"
    running = serve(FakeSystemctl(start=0), Clock())
    responses = [
        running.request("POST", "/api/retry?" + "zzq", _post_headers()),
        running.request("POST", "/api/retry", _post_headers(origin="http://zzq.example")),
        running.request("POST", "/api/retry", _post_headers(extra=[("X-Unit", marker)]),
                        b"{}"),
        running.request("POST", "/api/retry", _post_headers(length=len(marker)), marker.encode()),
        running.raw(b"ZZQ / HTTP/1.1\r\nHost: zzq\r\n\r\n"),
        running.raw(b"GET /zzq HTTP/9.9\r\n\r\n"),
    ]
    for response in responses:
        assert b"zzq" not in response.body.lower()
        assert all("zzq" not in v.lower() for values in response.headers.values() for v in values)
        if response.status:
            _assert_common(response)
        body = response.json()
        assert set(body) == {"schema", "result"} and body["result"] in bridge.RESULTS


def test_caller_input_never_changes_the_argv(serve):
    runner = FakeSystemctl(start=0)
    running = serve(runner, Clock())
    running.request(
        "POST", "/api/retry",
        _post_headers(extra=[
            ("X-Unit", "docker.service"), ("X-Verb", "restart"), ("X-Command", "reboot"),
            ("Cookie", "unit=nodegarden-appliance-converge.service"),
        ]),
        b"{}",
    )
    assert [argv for argv, _ in runner.calls] == [bridge.SHOW_BEFORE_ARGV, bridge.START_ARGV]


def test_main_refuses_arguments():
    assert bridge.main(["retry_bridge.py", "--unit=docker.service"]) == 2


# ── polkit: exactly one account, one unit, one verb ────────────


def _rule_code() -> str:
    text = POLKIT_RULE.read_text()
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))
    return " ".join(code.split())


def test_the_polkit_rule_is_exactly_the_reviewed_logic():
    assert _rule_code() == " ".join("""
polkit.addRule(function (action, subject) {
    if (subject.user === "nodegarden-retry-bridge") {
        if (action.id === "org.freedesktop.systemd1.manage-units" &&
            action.lookup("unit") === "nodegarden-appliance-retry-convergence.service" &&
            action.lookup("verb") === "start") {
            return polkit.Result.YES;
        }
        return polkit.Result.NO;
    }
});
""".split())


def test_the_polkit_rule_uses_no_widening_construct():
    code = _rule_code()
    assert code.count("polkit.addRule(") == 1
    assert code.count("polkit.Result.YES") == 1
    assert re.findall(r"[=!]==?", code) == ["==="] * 4
    for token in ("||", "indexOf", "match(", "RegExp", "startsWith", "endsWith", "search(",
                  "includes(", "isInNetGroup", "subject.isInGroup", "AUTH_", "spawn", "*", "!"):
        assert token not in code, token


def _evaluate_rule(action_id: str, user: str, unit: str | None, verb: str | None) -> str | None:
    """The rule, executed as its reviewed text says. Returns YES/NO/None.

    The structure is pinned by the golden test above; this reads the literal
    operands back out of the file so the semantics under test are the file's.
    """
    code = _rule_code()
    literals = dict(re.findall(r'(subject\.user|action\.id|action\.lookup\("(?:unit|verb)"\)) === "([^"]*)"', code))
    assert set(literals) == {
        "subject.user", "action.id", 'action.lookup("unit")', 'action.lookup("verb")',
    }
    if user != literals["subject.user"]:
        return None
    if (
        action_id == literals["action.id"]
        and unit == literals['action.lookup("unit")']
        and verb == literals['action.lookup("verb")']
    ):
        return "YES"
    return "NO"


MANAGE = "org.freedesktop.systemd1.manage-units"
BRIDGE_USER = "nodegarden-retry-bridge"


def test_polkit_grants_the_bridge_exactly_start_of_the_helper_unit():
    assert _evaluate_rule(MANAGE, BRIDGE_USER, HELPER_UNIT, "start") == "YES"


@pytest.mark.parametrize("verb", [
    "restart", "stop", "reload", "try-restart", "reload-or-restart", "try-reload-or-restart",
    "kill", "reset-failed", "freeze", "thaw", "Start", "start ", "", None,
])
def test_polkit_refuses_every_other_verb(verb):
    assert _evaluate_rule(MANAGE, BRIDGE_USER, HELPER_UNIT, verb) == "NO"


@pytest.mark.parametrize("unit", [
    "nodegarden-appliance-converge.service", "docker.service", "reboot.target",
    "shutdown.target", "poweroff.target", "nodegarden-appliance-bootstrap.service",
    "nodegarden-appliance-retry-bridge.service", "nodegarden-appliance-retry-convergence",
    "nodegarden-appliance-retry-convergence.service.d", "*", "nodegarden-*", "", None,
])
def test_polkit_refuses_every_other_unit(unit):
    assert _evaluate_rule(MANAGE, BRIDGE_USER, unit, "start") == "NO"


@pytest.mark.parametrize("action_id", [
    "org.freedesktop.systemd1.manage-unit-files", "org.freedesktop.systemd1.reload-daemon",
    "org.freedesktop.systemd1.set-environment", "org.freedesktop.login1.reboot",
    "org.freedesktop.login1.power-off", "org.freedesktop.hostname1.set-hostname",
])
def test_polkit_refuses_the_bridge_every_other_action(action_id):
    assert _evaluate_rule(action_id, BRIDGE_USER, HELPER_UNIT, "start") == "NO"


@pytest.mark.parametrize("user", [
    "nodegarden-bootstrap", "root", "pi", "nobody", "nodegarden-retry-bridge2",
    "Nodegarden-retry-bridge", "",
])
def test_polkit_leaves_every_other_subject_unhandled(user):
    assert _evaluate_rule(MANAGE, user, HELPER_UNIT, "start") is None


def test_polkit_names_the_same_account_as_unit_and_sysusers():
    literals = dict(re.findall(r'(subject\.user|action\.lookup\("unit"\)) === "([^"]*)"', _rule_code()))
    assert literals["subject.user"] == BRIDGE_USER
    assert literals['action.lookup("unit")'] == HELPER_UNIT == bridge.HELPER_UNIT
    assert BRIDGE_SYSUSERS.read_text() == 'u nodegarden-retry-bridge - "NodeGarden appliance retry bridge" / -\n'
    directives = _directives(BRIDGE_UNIT)
    assert "User=nodegarden-retry-bridge" in directives
    assert "Group=nodegarden-retry-bridge" in directives


# ── The bridge unit ────────────────────────────────────────────


def _directives(path: Path) -> list[str]:
    return [
        line.strip() for line in path.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith(("#", ";"))
    ]


REQUIRED_BRIDGE_DIRECTIVES = (
    "[Unit]", "After=network.target systemd-sysusers.service", "StartLimitIntervalSec=0",
    "[Service]", "Type=exec",
    "ExecStart=/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/bridge/retry_bridge.py",
    "StandardInput=null", "Restart=always", "RestartSec=5s",
    "User=nodegarden-retry-bridge", "Group=nodegarden-retry-bridge",
    "NoNewPrivileges=yes", "CapabilityBoundingSet=", "AmbientCapabilities=",
    "ProtectSystem=strict", "ProtectHome=yes", "PrivateTmp=yes", "PrivateDevices=yes",
    "ProtectProc=invisible", "ProtectKernelTunables=yes", "ProtectKernelModules=yes",
    "ProtectKernelLogs=yes", "ProtectControlGroups=yes", "ProtectClock=yes",
    "ProtectHostname=yes", "RestrictNamespaces=yes", "RestrictRealtime=yes",
    "RestrictSUIDSGID=yes", "LockPersonality=yes", "MemoryDenyWriteExecute=yes",
    "RemoveIPC=yes", "SystemCallArchitectures=native", "SystemCallFilter=@system-service",
    "SystemCallErrorNumber=EPERM", "RestrictAddressFamilies=AF_INET AF_UNIX",
    "UMask=0077", "TasksMax=16", "[Install]", "WantedBy=multi-user.target",
)


def test_bridge_unit_is_exactly_the_hardened_contract():
    directives = _directives(BRIDGE_UNIT)
    assert [d for d in directives if not d.startswith("Description=")] == list(REQUIRED_BRIDGE_DIRECTIVES)


def test_bridge_unit_keeps_its_network_and_depends_on_nothing():
    directives = _directives(BRIDGE_UNIT)
    for forbidden in ("PrivateNetwork", "IPAddressAllow", "IPAddressDeny", "DynamicUser",
                      "SupplementaryGroups", "ReadWritePaths", "Requires", "Requisite", "BindsTo",
                      "PartOf", "Wants", "Before", "Conflicts", "OnFailure", "Condition", "Assert"):
        assert not any(d.startswith(forbidden) for d in directives), forbidden
    joined = "\n".join(directives)
    for unit in ("docker", "nginx", "nodegarden-appliance-converge", "network-online", "compose"):
        assert unit not in joined, unit
    assert "AF_INET6" not in joined


def test_bridge_threads_fit_the_task_limit():
    # listener + request threads + one systemctl child
    assert 1 + bridge.MAX_CONCURRENT_REQUESTS + 1 <= 16


def test_bridge_unit_verifies_with_systemd_analyze(tmp_path: Path):
    if not shutil_which("systemd-analyze"):
        pytest.skip("systemd-analyze not available")
    unit = tmp_path / BRIDGE_UNIT.name
    unit.write_text(BRIDGE_UNIT.read_text().replace(
        "/usr/lib/nodegarden-appliance/bridge/retry_bridge.py", str(BRIDGE_PY)
    ).replace("User=nodegarden-retry-bridge", "User=nobody").replace(
        "Group=nodegarden-retry-bridge", "Group=nogroup"))
    result = subprocess.run(
        ["systemd-analyze", "verify", "--man=no", str(unit)], text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stderr


def shutil_which(name: str) -> str | None:
    import shutil
    return shutil.which(name)


def test_stage_installs_the_bridge_where_the_unit_runs_it():
    stages = STAGES.read_text()
    assert 'install -o 0 -g 0 -m 0644 "${recovery_source}/retry_bridge.py" "${library_root}/bridge/retry_bridge.py"' in stages
    assert 'ln -s "/usr/lib/systemd/system/${bridge_unit}" "${multi_user_wants}/${bridge_unit}"' in stages
    assert 'local bridge_rule=60-nodegarden-appliance-retry-bridge.rules' in stages
    assert 'local polkit_rules="${ROOT_MNT}/usr/share/polkit-1/rules.d"' in stages
    assert "systemctl enable nodegarden" not in stages


# ── The D4.3.1 helper is untouched ─────────────────────────────


def test_d431_helper_and_unit_bytes_are_the_qualified_ones():
    assert _sha256(HELPER_PY) == D431_HELPER_SHA256
    assert _sha256(HELPER_UNIT_FILE) == D431_UNIT_SHA256


def test_loading_the_helper_for_advice_does_not_change_its_bytes():
    assert retry_action.available()
    again = retry_action._load_helper()
    assert again.status_decision.__code__.co_code == helper.status_decision.__code__.co_code
    assert _sha256(HELPER_PY) == _HELPER_BYTES_AT_COLLECTION == D431_HELPER_SHA256
    assert not list(RECOVERY_DIR.glob("*.pyc"))


# ── The 8090 advisory action ───────────────────────────────────


RETRY_ACTION_TREE = ast.parse(RETRY_ACTION_PY.read_text())


def test_retry_action_touches_only_the_helpers_pure_predicates():
    used = {
        node.attr for node in ast.walk(RETRY_ACTION_TREE)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "_helper"
    }
    assert used == {"status_decision", "unit_decision", "UnitState"}
    assert set(retry_action.PURE_PREDICATES) == used
    # Code, not prose: every identifier and non-docstring string in the module.
    code = set(_code_strings(RETRY_ACTION_TREE))
    for node in ast.walk(RETRY_ACTION_TREE):
        if isinstance(node, ast.Name):
            code.add(node.id)
        elif isinstance(node, ast.Attribute):
            code.add(node.attr)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            code.update(alias.name for alias in node.names)
            code.add(getattr(node, "module", None) or "")
    for token in ("subprocess", "system", "popen", "systemctl", "authorize", "dispatch", "run",
                  "gated_start", "start_convergence", "reserve", "open_runtime_dir", "acquire_lock",
                  "read_cooldown", "read_unit_state", "read_record", "write", "write_text",
                  "unlink", "open", "os", "socket", "urllib", "http"):
        assert token not in code, token
    assert not any("nodegarden-appliance-recovery" in value for value in code)


def test_retry_action_is_as_read_only_as_the_bootstrap_boundary():
    """The D4.3.1 boundary tests hold evidence.py and service.py; the same
    boundary holds for the module that carries the retry action."""
    strings = _code_strings(RETRY_ACTION_TREE)
    for verb in ("start", "restart", "reset-failed", "stop", "kill", "--no-block", "--job-mode=fail"):
        assert verb not in strings, verb
    text = RETRY_ACTION_PY.read_text()
    assert "flock" not in text and "monotonic" not in text and "cooldown" not in text.lower()


def test_the_bootstrap_service_still_has_no_mutation_path():
    handler = service.BootstrapRequestHandler
    assert sorted(name for name in vars(handler) if name.startswith("do_")) == ["do_GET", "do_HEAD"]
    assert service.ALLOW == "GET, HEAD"
    assert evidence.SYSTEMCTL_ARGS[0] == "show"
    text = SERVICE_PY.read_text()
    for token in ("retry_convergence", "retry-convergence", "subprocess", "8091", "/api/retry"):
        assert token not in text, token


# Evidence for the 8090 page, served by the real bootstrap stack.

def _record(**overrides: str | None) -> str:
    values: dict[str, str | None] = {
        "SCHEMA": status.SCHEMA,
        "STATE": "failed",
        "BOOT_ID": BOOT_A,
        "UPDATED_UTC": STAMP,
        "RETRYABLE": "true",
        "ACTION_REQUIRED": "none",
        "DATA_SAFE": "unknown",
        "SOURCE": "converge",
        "REASON": "docker_unavailable",
    }
    values.update(overrides)
    return "".join(f"{k}={v}\n" for k, v in values.items() if v is not None)


def _show(active: str = "activating", sub: str = "auto-restart", result: str = "exit-code",
          code: int = 1, load: str = "loaded") -> str:
    return (
        f"LoadState={load}\nActiveState={active}\nSubState={sub}\n"
        f"Result={result}\nExecMainStatus={code}\n"
    )


class Page:
    """A throwaway evidence tree, a fake ``systemctl show`` and the real
    bootstrap collector and server."""

    def __init__(self, root: Path) -> None:
        self.root = root
        (root / "run").mkdir()
        (root / "var").mkdir()
        self.volatile = root / "run" / "status"
        self.persistent = root / "var" / "status"
        self.boot_id = root / "boot_id"
        self.boot_id.write_text(BOOT_A + "\n")
        self.show = root / "show.out"
        self.log = root / "systemctl.log"
        self.systemctl = root / "systemctl"
        self.systemctl.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$*\" >> {shlex.quote(str(self.log))}\n"
            f"cat {shlex.quote(str(self.show))}\n"
        )
        self.systemctl.chmod(0o755)
        self.set(_record(), _show())

    def set(self, record: str | None, show: str, persistent: str | None = None) -> None:
        if record is None:
            self.volatile.unlink(missing_ok=True)
        else:
            self.volatile.write_text(record)
        if persistent is None:
            self.persistent.unlink(missing_ok=True)
        else:
            self.persistent.write_text(persistent)
        self.show.write_text(show)

    def collector(self) -> Any:
        return evidence.Collector(evidence.Sources(
            status_module=STATUS_PY,
            volatile_status=self.volatile,
            persistent_status=self.persistent,
            rootfs_marker=self.root / "var" / "marker",
            boot_id=self.boot_id,
            systemctl=self.systemctl,
        ))

    def document(self) -> dict[str, Any]:
        return service.status_document(self.collector().collect())


class _NoNetwork:
    def collect(self) -> None:
        return None


@pytest.fixture
def page(tmp_path: Path):
    instance = Page(tmp_path)
    server = service.make_server(instance.collector(), host="127.0.0.1", port=0, network_reader=_NoNetwork())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def get(path: str = "/", host: str | None = "nodegarden.local:8090",
            method: str = "GET", extra: list[tuple[str, str]] | None = None) -> tuple[int, dict[str, str], str]:
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            if host is not None:
                conn.putheader("Host", host)
            for name, value in extra or []:
                conn.putheader(name, value)
            conn.endheaders()
            response = conn.getresponse()
            body = response.read().decode()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, body
        finally:
            conn.close()

    instance.get = get  # type: ignore[attr-defined]
    yield instance
    server.shutdown()
    server.server_close()


def _scripts(body: str) -> list[str]:
    return re.findall(r"<script>(.*?)</script>", body, re.S)


def _policy(headers: dict[str, str]) -> dict[str, str]:
    parts = [part.strip() for part in headers["content-security-policy"].split(";")]
    return {part.split(" ", 1)[0]: part.split(" ", 1)[1] for part in parts}


def _hash(script: str) -> str:
    return base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode()


def test_the_button_appears_only_for_the_advisory_eligible_state(page):
    code, headers, body = page.get()
    assert code == 200
    verdict = re.search(r'<section class="verdict".*?</section>', body, re.S).group(0)
    assert 'data-state="retryable_failure"' in verdict
    assert '<div class="actions"><button type="button" class="retry" id="ng-retry">Try again</button></div>' in verdict
    assert body.count('id="ng-retry"') == 1
    assert '<p class="notice" id="ng-retry-note" role="status" tabindex="-1" hidden></p>' in body
    # Hidden until the script proves fetch support.
    assert ".retry{display:none;" in service.PAGE_STYLE
    assert ".ng-can-retry .retry{display:inline-flex}" in service.PAGE_STYLE
    assert "<form" not in body and "<input" not in body


INELIGIBLE = {
    "terminal payload": (_record(REASON="payload_invalid", RETRYABLE="false", ACTION_REQUIRED="required"), _show()),
    "terminal storage": (_record(REASON="storage_readonly", RETRYABLE="false", ACTION_REQUIRED="required"), _show()),
    "not allowlisted": (_record(REASON="network_unavailable"), _show()),
    "action optional": (_record(ACTION_REQUIRED="optional"), _show()),
    "source bootstrap": (_record(SOURCE="bootstrap"), _show()),
    "retryable false": (_record(RETRYABLE="false"), _show()),
    "worker running": (_record(), _show(active="activating", sub="start")),
    "unit failed": (_record(), _show(active="failed", sub="failed")),
    "unit inactive": (_record(), _show(active="inactive", sub="dead", result="success", code=0)),
    "terminal exit": (_record(), _show(code=21)),
    "exit zero": (_record(), _show(code=0)),
    "not loaded": (_record(), _show(load="not-found")),
    "starting": (_record(STATE="starting", REASON=None), _show(active="activating", sub="start")),
    "preparing": (_record(STATE="preparing", REASON=None), _show(active="activating", sub="start")),
    "waiting": (_record(STATE="waiting", REASON="network_unavailable", ACTION_REQUIRED="optional"), _show()),
    "ready": (_record(STATE="ready", REASON=None, RETRYABLE="false", DATA_SAFE="true"),
              _show(active="inactive", sub="dead", result="success", code=0)),
    "other boot": (_record(BOOT_ID="99999999-8888-7777-6666-555555555555"), _show()),
    "no record": (None, _show()),
}


@pytest.mark.parametrize("case", list(INELIGIBLE))
def test_no_button_outside_the_eligible_state(page, case):
    record, show = INELIGIBLE[case]
    page.set(record, show)
    _, headers, body = page.get()
    assert 'id="ng-retry"' not in body and "Try again</button>" not in body
    # The bridge origin is a property of the Host, not the state: the page may
    # become eligible by in-place refresh, so the script and CSP stay.
    assert "http://nodegarden.local:8091" in _policy(headers)["connect-src"]


def test_a_latched_persistent_failure_is_not_advisory_eligible(page):
    """The helper reads only the current volatile tier."""
    unknown = _record(STATE="unknown", REASON=None, RETRYABLE="true")
    page.set(unknown, _show(), persistent=_record())
    document = page.document()
    assert document["state"] == "failed" and document["appliance"]["origin"] == "persistent"
    assert not retry_action.eligible(document)
    assert 'id="ng-retry"' not in page.get()[2]


MATRIX_RECORDS = [
    _record(), _record(REASON="service_convergence_failed"), _record(REASON="payload_invalid"),
    _record(RETRYABLE="false"), _record(ACTION_REQUIRED="required"), _record(SOURCE="installer"),
    _record(STATE="starting", REASON=None),
]
MATRIX_SHOWS = [
    _show(), _show(sub="start"), _show(code=20), _show(code=4), _show(result="signal"),
    _show(active="failed", sub="failed"),
]


@pytest.mark.parametrize("record", MATRIX_RECORDS)
@pytest.mark.parametrize("show", MATRIX_SHOWS)
def test_advice_is_exactly_the_helpers_predicate(tmp_path, record, show):
    """No second retry rule: the advisory answer equals the D4.3.1 helper's own
    status and unit decisions over the same evidence."""
    instance = Page(tmp_path)
    instance.set(record, show)
    document = instance.document()
    parsed = status.parse(record)
    unit = helper.parse_unit_state(show)
    expected = helper.status_decision(parsed, BOOT_A).allow and helper.unit_decision(unit).allow
    assert retry_action.eligible(document) is expected


def test_advice_is_false_when_the_helper_cannot_be_loaded(page, monkeypatch):
    monkeypatch.setattr(retry_action, "_helper", None)
    _, headers, body = page.get()
    assert 'id="ng-retry"' not in body
    assert "8091" not in headers["content-security-policy"]
    assert len(_scripts(body)) == 1


@pytest.mark.parametrize(("host", "bridge_origin"), [
    ("nodegarden.local:8090", "http://nodegarden.local:8091"),
    ("NodeGarden.Local:8090", "http://nodegarden.local:8091"),
    ("nodegarden-7.local:8090", "http://nodegarden-7.local:8091"),
    ("192.168.4.31:8090", "http://192.168.4.31:8091"),
])
def test_the_csp_names_exactly_the_bridge_on_the_requested_host(page, host, bridge_origin):
    code, headers, body = page.get(host=host)
    assert code == 200
    policy = _policy(headers)
    assert policy["connect-src"] == f"'self' {bridge_origin}"
    scripts = _scripts(body)
    assert scripts == [service.PAGE_SCRIPT, retry_action.SCRIPT]
    assert policy["script-src"] == " ".join(f"'sha256-{_hash(s)}'" for s in scripts)
    assert policy["form-action"] == "'none'"
    assert "unsafe-inline" not in policy["script-src"] and "unsafe-eval" not in headers["content-security-policy"]
    assert "*" not in headers["content-security-policy"]
    # HEAD carries the same policy.
    _, head_headers, _ = page.get(host=host, method="HEAD")
    assert head_headers["content-security-policy"] == headers["content-security-policy"]


@pytest.mark.parametrize("host", [
    None, "evil.example:8090", "nodegarden.local", "nodegarden.local:8091", "nodegarden.local:80",
    "nodegarden.local:08090", "[::1]:8090", "nodegarden.local.:8090", "192.168.4.31",
    "localhost:8090",
])
def test_an_invalid_host_gets_no_bridge_and_no_retry_action(page, host):
    code, headers, body = page.get(host=host)
    assert code == 200
    assert headers["content-security-policy"] == service.CONTENT_SECURITY_POLICY
    assert "8091" not in headers["content-security-policy"]
    assert 'id="ng-retry"' not in body and 'id="ng-retry-note"' not in body
    assert _scripts(body) == [service.PAGE_SCRIPT]
    assert "retry-convergence" not in body


def test_a_duplicated_host_gets_no_retry_action(page):
    _, headers, body = page.get(extra=[("Host", "nodegarden.local:8090")])
    assert headers["content-security-policy"] == service.CONTENT_SECURITY_POLICY
    assert 'id="ng-retry"' not in body


def test_other_8090_responses_keep_the_base_policy(page):
    for path in ("/api/status", "/health", "/nope"):
        _, headers, _ = page.get(path)
        assert headers["content-security-policy"] == service.CONTENT_SECURITY_POLICY


def test_8090_status_authority_is_unchanged_by_the_retry_action(page):
    """/api/status is byte-identical whatever the Host, and carries nothing
    new: the button is presentation, never status."""
    bodies = {page.get("/api/status", host=host)[2] for host in (
        "nodegarden.local:8090", "evil.example:8090", None, "192.168.4.31:8090",
    )}
    bodies = {re.sub(r'"observed_utc":"[^"]*"', "", body) for body in bodies}
    assert len(bodies) == 1
    document = json.loads(page.get("/api/status")[2])
    assert set(document) == {
        "schema", "observed_utc", "boot_id", "live_verified", "state", "reason",
        "action_required", "retryable", "data_safe", "resolved_from", "appliance", "evidence",
    }
    assert "retry" not in json.dumps(sorted(document)).lower().replace("retryable", "")
    assert document["live_verified"] is False


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "OPTIONS", "PATCH"])
def test_8090_never_accepts_the_retry_post(page, method):
    for path in ("/api/retry", "/", "/api/status"):
        code, headers, _ = page.get(path, method=method)
        assert code == 405
        assert headers["allow"] == "GET, HEAD"
    # A mutating method never even collected evidence.
    assert not page.log.exists()


def test_8090_runs_only_systemctl_show_while_offering_the_button(page):
    page.get()
    page.get("/api/status")
    lines = page.log.read_text().splitlines()
    assert lines and all(line.startswith("show ") for line in lines)


# The retry script, read as source: no JavaScript engine is available here.


def test_the_retry_script_posts_only_the_empty_object_to_the_same_host_bridge():
    script = retry_action.SCRIPT
    assert script.isascii() and "</" not in script
    assert script.count("fetch(") == 1
    assert "fetch(URL,{method:'POST'," in script
    assert "var URL='http://'+location.hostname+':8091/api/retry'" in script
    assert "credentials:'omit'" in script and "mode:'cors'" in script
    assert "cache:'no-store'" in script and "redirect:'error'" in script
    assert "headers:{'Content-Type':'application/json','X-NodeGarden-Request':'retry-convergence'}" in script
    assert "body:'{}'" in script
    lowered = script.lower()
    for token in ("xmlhttprequest", "sendbeacon", "websocket", "eventsource", "eval(", "new function",
                  "innerhtml", "outerhtml", "insertadjacenthtml", "document.write", "localstorage",
                  "sessionstorage", "cookie", "https:", "import(", "credentials:'include'"):
        assert token not in lowered, token
    assert _hash(script) == retry_action.SCRIPT_HASH


def test_the_retry_script_reports_without_manufacturing_a_state():
    script = retry_action.SCRIPT
    # 202: a calm note, then an immediate authoritative re-read.
    assert "if(status===202){accepted=state();say(BUSY);" in script
    assert "BUSY='Trying again\\u2026'" in script
    # 409: silent reconcile.
    assert "if(status===409){say('');refresh();}" in script
    # 429: already trying.
    assert "else if(status===429){say(LIMITED);}" in script
    assert "LIMITED='NodeGarden is already trying again.'" in script
    # 503, any other answer, or no answer at all (bridge down): honest, and
    # never an appliance failure.
    assert "else{say(FAILED);}" in script
    assert "function(){return 0;}" in script
    assert (
        "FAILED='Couldn\\'t request a retry right now. NodeGarden will still try again automatically.'"
        in script
    )
    # Nothing but the note's text is ever written; the verdict is the server's.
    for token in ("data-state',", "setAttribute('data-state", "textContent=heading", ".pill",
                  "ng-title", "appendChild", "replaceChild"):
        assert token not in script, token
    assert script.count("textContent=") == 1


def test_the_retry_script_disables_and_marks_the_button_busy():
    script = retry_action.SCRIPT
    assert "button.disabled=true;button.setAttribute('aria-busy','true');" in script
    assert "button.disabled=false;button.removeAttribute('aria-busy');" in script
    assert "if(!button||button.disabled||inflight)return;" in script
    # Progressive enhancement: no fetch, no button.
    assert "if(!window.fetch||!window.Promise||!main||!note||!Element.prototype.closest)return;" in script
    assert "d.documentElement.classList.add('ng-can-retry');" in script
    # A bounded request: the bridge's own limit is 40 s.
    assert "abort.abort();},45000)" in script


def test_the_page_script_rereads_on_request_and_is_still_get_only():
    script = service.PAGE_SCRIPT
    assert "d.addEventListener('ng-refresh',function(){if(busy){again=true;return;}" in script
    assert "clearTimeout(timer);timer=0;poll();});" in script
    assert "function schedule(){if(again&&!busy){again=false;poll();return;}" in script
    assert re.findall(r"fetch\(([^,]+),", script) == ["'/'"]
    assert "8091" not in script and "post" not in script.lower()
    assert "d.dispatchEvent(new CustomEvent('ng-refresh'))" in retry_action.SCRIPT


def test_the_retry_copy_is_calm_and_claims_no_recovery():
    assert retry_action.BUTTON_TEXT == "Try again"
    assert retry_action.ACCEPTED_TEXT == "Trying again…"
    assert retry_action.LIMITED_TEXT == "NodeGarden is already trying again."
    assert retry_action.FAILED_TEXT == (
        "Couldn't request a retry right now. NodeGarden will still try again automatically."
    )
    for text in (retry_action.ACCEPTED_TEXT, retry_action.LIMITED_TEXT, retry_action.FAILED_TEXT):
        for claim in ("ready", "recovered", "fixed", "healthy", "starting", "failed"):
            assert not re.search(rf"\b{claim}\b", text.lower()), (claim, text)


def test_focus_motion_and_layout_hooks_for_the_button():
    style = service.PAGE_STYLE
    assert ":focus-visible{outline:2px solid" in style
    assert ".retry[disabled]{opacity:.6;cursor:progress}" in style
    assert ".tools button,.copy,.open,.retry{align-items:center;justify-content:center;" in style
    # The reduced-motion rule still ends the stylesheet and covers the button.
    assert style.endswith("transition:none!important}}")
    assert "min-height:var(--touch-target-min)" in style[style.index(".retry{"):]
