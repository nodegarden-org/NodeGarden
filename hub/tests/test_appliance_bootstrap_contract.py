"""D4.1a/D4.1b Appliance bootstrap status service — evidence, HTTP, page, units.

The service under test is ``scripts/appliance/bootstrap/``: a read-only,
early-boot HTTP surface that consumes the accepted D4.0 read-model
(``scripts/appliance/status/status.py``) and never writes status.

D4.1b adds the source half of its image integration: the 3-second request
timeout, the early identity unit that makes the running device ``nodegarden``,
and the bootstrap unit's ordering before Docker and convergence — ordering
only, never activation.

The product invariants under test throughout:

    D4.0 decides. A D4.0 state other than ``unknown`` is never overridden.
    Exit 21 alone is never ``storage_growth_failed``.
    ``unknown`` and ``null`` are never turned into reassurance.
    ``ready`` is a past report, never present health; ``live_verified`` is false.
    No request can mutate anything, choose a path, or choose a command.

Nothing here needs root, Docker, a running systemd, a network or port 8090.
Every evidence path is a pytest ``tmp_path``; ``systemctl`` is a fake script;
the HTTP server binds an ephemeral loopback port.
"""

from __future__ import annotations

import ast
import base64
import builtins
import html
import hashlib
import http.client
import importlib.util
import inspect
import json
import os
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
BOOTSTRAP_DIR = REPO_ROOT / "scripts" / "appliance" / "bootstrap"
EVIDENCE_PY = BOOTSTRAP_DIR / "evidence.py"
SERVICE_PY = BOOTSTRAP_DIR / "service.py"
NETWORK_PY = BOOTSTRAP_DIR / "network.py"
UNIT = BOOTSTRAP_DIR / "nodegarden-appliance-bootstrap.service"
SYSUSERS = BOOTSTRAP_DIR / "nodegarden-appliance-bootstrap.sysusers"
IDENTITY_UNIT = BOOTSTRAP_DIR / "nodegarden-appliance-identity.service"
STATUS_PY = REPO_ROOT / "scripts" / "appliance" / "status" / "status.py"
CONTRACT = REPO_ROOT / "docs" / "distribution" / "APPLIANCE_BOOTSTRAP_CONTRACT.md"
FIRSTBOOT_DIR = REPO_ROOT / "scripts" / "appliance" / "firstboot"
CONVERGE_SCRIPT = FIRSTBOOT_DIR / "nodegarden-appliance-converge"
CONVERGE_SERVICE = FIRSTBOOT_DIR / "nodegarden-appliance-converge.service"


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # Registered before exec_module: @dataclass needs sys.modules[__module__].
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


service = _load("appliance_bootstrap_service", SERVICE_PY)
evidence = service.evidence
network = service.network
status = _load("appliance_bootstrap_status_reference", STATUS_PY)


BOOT_A = "11111111-2222-3333-4444-555555555555"
BOOT_B = "99999999-8888-7777-6666-555555555555"
STAMP = "2026-09-15T08:41:07Z"
OBSERVED = datetime(2026, 9, 15, 9, 0, 0, tzinfo=timezone.utc)
OBSERVED_TEXT = "2026-09-15T09:00:00Z"

STATES = ("unknown", "preparing", "waiting", "starting", "ready", "failed")
REASONS = (
    "storage_growth_failed",
    "storage_io_failed",
    "storage_readonly",
    "network_unavailable",
    "payload_invalid",
    "docker_unavailable",
    "service_convergence_failed",
    "interrupted_initialization",
)

VALID_MARKER = (
    "SCHEMA=nodegarden-appliance-rootfs-failure/1\n"
    "ACTIVE=true\n"
    "FAILURE=ROOT_FILESYSTEM_GROWTH_INCOMPLETE\n"
    "OBSERVED_UTC=2026-09-15T08:40:00Z\n"
    "ATTEMPTS=120\n"
    "ROOT_PARTITION=/dev/mmcblk0p2\n"
    "PARENT_DISK=/dev/mmcblk0\n"
    "DISK_BYTES=31914983424\n"
    "PARTITION_START_BYTES=545259520\n"
    "PARTITION_BYTES=4294967296\n"
    "PARTITION_END_GAP_BYTES=27074756608\n"
    "FILESYSTEM_BYTES=4000000000\n"
    "REQUIRED_FILESYSTEM_PERCENT=95\n"
    "PARTITION_END_TOLERANCE_BYTES=1048576\n"
)

# Present-tense health claims no page may make.
FORBIDDEN_CLAIMS = (
    "is ready",
    "is running",
    "is healthy",
    "is usable",
    "is working",
    "healthy now",
    "usable now",
    "everything is working",
    "no action required",
    "nothing to do",
)


# ── Fixtures and helpers ───────────────────────────────────────


def _record(**overrides: str | None) -> str:
    """A valid D4.0 record (STATE=ready by default); ``None`` drops a key."""
    values: dict[str, str | None] = {
        "SCHEMA": status.SCHEMA,
        "STATE": "ready",
        "BOOT_ID": BOOT_A,
        "UPDATED_UTC": STAMP,
        "RETRYABLE": "false",
        "ACTION_REQUIRED": "none",
        "DATA_SAFE": "true",
        "SOURCE": "converge",
    }
    values.update(overrides)
    return "".join(f"{k}={v}\n" for k, v in values.items() if v is not None)


SPECIFIC_RECORDS = {
    "preparing": _record(STATE="preparing", RETRYABLE="true"),
    "waiting": _record(
        STATE="waiting", REASON="network_unavailable", RETRYABLE="true",
        ACTION_REQUIRED="optional",
    ),
    "starting": _record(STATE="starting", RETRYABLE="true"),
    "ready": _record(),
    "failed": _record(
        STATE="failed", REASON="payload_invalid", ACTION_REQUIRED="required",
        DATA_SAFE="unknown",
    ),
}
UNKNOWN_RECORD = _record(
    STATE="unknown", DATA_SAFE="unknown", RETRYABLE="true", ACTION_REQUIRED="none"
)


def _props(
    active: str = "failed",
    code: int | str = 21,
    *,
    load: str = "loaded",
    sub: str | None = None,
    result: str = "exit-code",
) -> str:
    return (
        f"LoadState={load}\nActiveState={active}\nSubState={sub or active}\n"
        f"Result={result}\nExecMainStatus={code}\n"
    )


class Appliance:
    """A throwaway evidence tree plus a fake ``systemctl``."""

    def __init__(self, root: Path) -> None:
        self.root = root
        (root / "run").mkdir()
        (root / "var").mkdir()
        (root / "bin").mkdir()
        self.volatile = root / "run" / "status"
        self.persistent = root / "var" / "status"
        self.marker = root / "var" / "rootfs-growth-failure"
        self.boot_id = root / "boot_id"
        self.boot_id.write_text(BOOT_A + "\n")
        self.systemctl = root / "bin" / "systemctl"
        self.systemctl_out = root / "systemctl.out"
        self.args_log = root / "systemctl.args"
        self.timeout = 5.0
        self.status_module: Path = STATUS_PY

    def converge(self, output: str = "", *, rc: int = 0, hang: bool = False) -> None:
        self.systemctl_out.write_text(output)
        lines = [
            "#!/bin/sh",
            f"printf '%s\\n' \"$@\" > {shlex.quote(str(self.args_log))}",
        ]
        if hang:
            lines.append("exec sleep 30")
        lines += [f"cat {shlex.quote(str(self.systemctl_out))}", f"exit {rc}"]
        self.systemctl.write_text("\n".join(lines) + "\n")
        self.systemctl.chmod(0o755)

    def collector(self) -> Any:
        return evidence.Collector(
            evidence.Sources(
                status_module=self.status_module,
                volatile_status=self.volatile,
                persistent_status=self.persistent,
                rootfs_marker=self.marker,
                boot_id=self.boot_id,
                systemctl=self.systemctl,
                systemctl_timeout=self.timeout,
            ),
            clock=lambda: OBSERVED,
        )

    def snapshot(self) -> Any:
        return self.collector().collect()

    def document(self) -> dict[str, Any]:
        return service.status_document(self.snapshot())

    def page(self) -> str:
        return service.render_page(self.document())


@pytest.fixture
def appliance(tmp_path: Path) -> Appliance:
    return Appliance(tmp_path)


class Running:
    def __init__(self, collector: Any, network_reader: Any | None = None) -> None:
        if network_reader is None:
            network_reader = _AbsentNetwork()
        self.server = service.make_server(
            collector, host="127.0.0.1", port=0, network_reader=network_reader
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def request(
        self, method: str, path: str, headers: dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            data = response.read()
            return response.status, {k.lower(): v for k, v in response.getheaders()}, data
        finally:
            conn.close()

    def raw(self, payload: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as sock:
            sock.sendall(payload)
            chunks = []
            while True:
                try:
                    chunk = sock.recv(65536)
                except ConnectionResetError:
                    # The server never reads what it does not need; closing
                    # with unread client bytes may reset after the response.
                    break
                if not chunk:
                    break
                chunks.append(chunk)
        return b"".join(chunks)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def serve():
    started: list[Running] = []

    def start(collector: Any, network_reader: Any | None = None) -> Running:
        running = Running(collector, network_reader)
        started.append(running)
        return running

    yield start
    for running in started:
        running.close()


class _AbsentNetwork:
    def collect(self):
        return network.Observation(valid=False, error="absent")


def _split_raw(raw: bytes) -> tuple[str, dict[str, str], bytes]:
    head, _, body = raw.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    headers = {}
    for line in lines[1:]:
        name, _, value = line.partition(":")
        headers[name.strip().lower()] = value.strip()
    return lines[0], headers, body


def _text(page: str) -> str:
    """Visible text only: tags, the style block and the script removed, whitespace folded."""
    page = re.sub(r"<style>.*?</style>", " ", page, flags=re.S)
    page = re.sub(r"<script>.*?</script>", " ", page, flags=re.S)
    page = re.sub(r"<[^>]+>", " ", page)
    return re.sub(r"\s+", " ", html.unescape(page))


def _code_ast(path: Path) -> ast.Module:
    return ast.parse(path.read_text(), str(path))


def _docstring_nodes(tree: ast.Module) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                ids.add(id(body[0].value))
    return ids


def _unit_directives(text: str) -> list[tuple[str, str, str]]:
    section = ""
    directives = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            continue
        key, sep, value = line.partition("=")
        assert sep, f"not a directive: {raw!r}"
        directives.append((section, key.strip(), value.strip()))
    return directives


def _unit(section: str, key: str) -> list[str]:
    return [v for s, k, v in _unit_directives(UNIT.read_text()) if s == section and k == key]


def _identity_directives() -> list[tuple[str, str, str]]:
    return _unit_directives(IDENTITY_UNIT.read_text())


def _identity(section: str, key: str) -> list[str]:
    return [v for s, k, v in _identity_directives() if s == section and k == key]


# ── Contract and schema ────────────────────────────────────────


def test_d40_vocabulary_is_unchanged():
    assert status.STATES == STATES
    assert status.REASONS == REASONS
    assert status.ORIGIN_SYNTHETIC == "synthetic"


def test_d42_does_not_transfer_writer_authority_to_bootstrap():
    for path in (SERVICE_PY, EVIDENCE_PY):
        body = path.read_text()
        assert "ng_status_" not in body
        assert "status/lib.sh" not in body
        assert "open(status." not in body
    directives = _unit_directives(UNIT.read_text())
    assert not any(key == "ReadWritePaths" for _, key, _ in directives)


def test_derivation_uses_only_d40_values():
    assert evidence.UNKNOWN in status.STATES
    assert evidence.FAILED in status.STATES
    assert evidence.STORAGE_GROWTH_FAILED in status.REASONS
    assert evidence.ORIGIN_SYNTHETIC == status.ORIGIN_SYNTHETIC


def test_page_copy_covers_exactly_the_d40_vocabulary():
    assert set(service.STATE_REPORTS) == set(status.STATES)
    assert set(service.REASON_TEXT) == set(status.REASONS)
    assert set(service.ACTION_TEXT) == set(status.ACTIONS) | {None}
    assert set(service.DATA_SAFE_TEXT) == set(status.TRISTATE)
    # No retry guidance exists for an unknown retryability.
    assert set(service.RETRY_TEXT) == set(status.BOOLEANS)


def test_synthetic_fallback_is_exactly_d40_absent_resolution(tmp_path):
    reference = evidence.effective_to_dict(
        status.resolve(tmp_path / "none", tmp_path / "none2", BOOT_A)
    )
    fallback = evidence.synthetic_unknown()
    reference.pop("notes")
    assert fallback.pop("notes") == []
    assert fallback == reference


@pytest.mark.parametrize("state", STATES[1:])
def test_appliance_block_is_effective_verbatim(appliance, state):
    appliance.volatile.write_text(SPECIFIC_RECORDS[state])
    appliance.persistent.write_text(_record(BOOT_ID=BOOT_B, STATE="preparing", RETRYABLE="true"))
    document = appliance.document()
    reference = evidence.effective_to_dict(
        status.resolve(appliance.volatile, appliance.persistent, BOOT_A)
    )
    assert set(document["appliance"]) == {f.name for f in fields(status.Effective)}
    assert document["appliance"] == reference


def test_history_carries_every_record_field(appliance):
    appliance.persistent.write_text(SPECIFIC_RECORDS["failed"].replace(BOOT_A, BOOT_B))
    document = appliance.document()
    assert document["state"] == "unknown"
    history = document["appliance"]["history"]
    assert set(history) == {f.name for f in fields(status.Record)}
    assert history["state"] == "failed"
    assert "persistent:stale_boot_id" in document["appliance"]["notes"]


def test_unknown_preserves_null_and_unknown(appliance):
    appliance.volatile.write_text(UNKNOWN_RECORD)
    document = appliance.document()
    assert document["state"] == "unknown"
    assert document["action_required"] is None
    assert document["retryable"] is None
    assert document["data_safe"] == "unknown"
    assert document["appliance"]["origin"] == "volatile"
    encoded = json.loads(service.encode_json(document))
    assert encoded["action_required"] is None and encoded["retryable"] is None


@pytest.mark.parametrize("state", STATES)
def test_live_verified_is_false_for_every_state(appliance, state):
    if state == "unknown":
        appliance.volatile.write_text(UNKNOWN_RECORD)
    else:
        appliance.volatile.write_text(SPECIFIC_RECORDS[state])
    document = appliance.document()
    assert document["live_verified"] is False
    assert json.loads(service.encode_json(document))["live_verified"] is False


def test_live_verified_is_a_literal_false_in_source():
    tree = _code_ast(SERVICE_PY)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == "live_verified":
                    found.append(value)
    assert len(found) == 1
    assert isinstance(found[0], ast.Constant) and found[0].value is False


def test_document_top_level_shape(appliance):
    document = appliance.document()
    assert list(document) == [
        "schema", "observed_utc", "boot_id", "live_verified",
        "state", "reason", "action_required", "retryable", "data_safe",
        "resolved_from", "appliance", "evidence",
    ]
    assert document["schema"] == "nodegarden-appliance-bootstrap/1"
    assert document["observed_utc"] == OBSERVED_TEXT
    assert document["boot_id"] == BOOT_A
    assert set(document["evidence"]) == {
        "converge_unit", "rootfs_growth_failure", "derived", "notes",
    }


def test_contract_document_separates_recovered_from_ratified():
    text = CONTRACT.read_text()
    for phrase in (
        "Recovered architecture",
        "Newly ratified in D4.1a",
        "0.0.0.0:8090",
        "`/health` is about this service. `/api/status` is about the appliance.",
        "live_verified",
        "storage_growth_failed",
        "Exit 21 alone is therefore **not** a storage-growth diagnosis",
        "nodegarden.local",
        "D4.2 boundary",
        "PORT80_DECISION=KEEP_8090_FOR_NOW",
    ):
        assert phrase in text, phrase


def test_contract_document_records_the_d41b_ratified_integration():
    text = CONTRACT.read_text()
    for phrase in (
        "Newly ratified in D4.1b",
        "`http://nodegarden.local:8090/`",
        "`PORT80_DECISION=KEEP_8090`",
        "`DNS_SD_REQUIRED=NO`",
        "IPv4-only",
        "3-second socket timeout",
        "nodegarden-appliance-identity.service",
        "`/usr/lib/nodegarden-appliance/status/status.py`",
        "has not yet been proven",
        "one appliance per broadcast domain",
        "D4.2 is the only writer",
    ):
        assert phrase in text, phrase
    assert "10-second" not in text


# ── Evidence: D4.0 consumption ─────────────────────────────────


def test_valid_ready_record_is_selected(appliance):
    appliance.volatile.write_text(_record())
    document = appliance.document()
    assert document["state"] == "ready"
    assert document["resolved_from"] == "status_record"
    assert document["appliance"]["origin"] == "volatile"
    assert document["appliance"]["updated_utc"] == STAMP
    assert document["evidence"]["derived"] is None


def test_no_record_is_unknown(appliance):
    document = appliance.document()
    assert document["state"] == "unknown"
    assert document["resolved_from"] == "none"
    assert document["appliance"]["notes"] == ["volatile:absent", "persistent:absent"]


MALFORMED_RECORDS = {
    "crlf": _record().replace("\n", "\r\n"),
    "no_final_lf": _record()[:-1],
    "unknown_key": _record() + "EXTRA=1\n",
    "incoherent_unknown_safe": _record(STATE="unknown", DATA_SAFE="true"),
    "failed_without_reason": _record(STATE="failed"),
    "missing_key": _record(SOURCE=None),
    "oversize": _record() + "#" + "x" * 5000 + "\n",
    "non_ascii": _record(DETAIL="Größe"),
    "empty": "",
    "garbage": "ready\n",
}


@pytest.mark.parametrize("text", MALFORMED_RECORDS.values(), ids=MALFORMED_RECORDS.keys())
def test_malformed_record_is_unknown_never_ready(appliance, text):
    appliance.volatile.write_text(text)
    document = appliance.document()
    assert document["state"] == "unknown"
    assert document["action_required"] is None
    assert document["data_safe"] == "unknown"


@pytest.mark.parametrize("kind", ["symlink", "fifo", "directory"])
def test_non_regular_record_is_unknown(appliance, kind):
    real = appliance.root / "real-record"
    real.write_text(_record())
    if kind == "symlink":
        appliance.volatile.symlink_to(real)
    elif kind == "fifo":
        os.mkfifo(appliance.volatile)
    else:
        appliance.volatile.mkdir()
    done: list[dict] = []
    worker = threading.Thread(target=lambda: done.append(appliance.document()), daemon=True)
    worker.start()
    worker.join(10)
    assert done, "collection hung"
    assert done[0]["state"] == "unknown"


def test_stale_boot_ready_is_not_current(appliance):
    appliance.volatile.write_text(_record(BOOT_ID=BOOT_B))
    document = appliance.document()
    assert document["state"] == "unknown"
    assert "volatile:stale_boot_id" in document["appliance"]["notes"]


def test_latched_failure_beats_current_unknown_through_api(appliance, serve):
    appliance.volatile.write_text(UNKNOWN_RECORD)
    appliance.persistent.write_text(SPECIFIC_RECORDS["failed"])
    running = serve(appliance.collector())
    code, _, body = running.request("GET", "/api/status")
    document = json.loads(body)
    assert code == 200
    assert document["state"] == "failed"
    assert document["reason"] == "payload_invalid"
    assert document["appliance"]["origin"] == "persistent"
    assert "volatile:unknown_yields_to_latched_failure" in document["appliance"]["notes"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root bypasses file permissions")
def test_inaccessible_evidence_degrades(appliance):
    appliance.persistent.write_text(SPECIFIC_RECORDS["failed"])
    appliance.marker.write_text(VALID_MARKER)
    appliance.boot_id.write_text(BOOT_A + "\n")
    appliance.persistent.chmod(0)
    appliance.marker.chmod(0)
    appliance.converge(_props())
    try:
        document = appliance.document()
    finally:
        appliance.persistent.chmod(0o644)
        appliance.marker.chmod(0o644)
    assert "persistent:unreadable" in document["appliance"]["notes"]
    assert document["evidence"]["rootfs_growth_failure"]["error"] == "unreadable"
    assert document["state"] == "failed"
    assert document["reason"] is None


# ── Evidence: boot id and status module ────────────────────────


@pytest.mark.parametrize(
    "content, note",
    [
        (None, "boot_id:absent"),
        (BOOT_A, None),
        (BOOT_A + "\r\n", "boot_id:invalid"),
        (BOOT_A + "\n\n", "boot_id:invalid"),
        (" " + BOOT_A + "\n", "boot_id:invalid"),
        (BOOT_A.upper().replace("1", "A") + "\n", "boot_id:invalid"),
        ("x" * 100, "boot_id:oversize"),
    ],
    ids=["absent", "no_lf", "crlf", "two_lf", "padded", "uppercase", "oversize"],
)
def test_boot_id_problems_never_yield_ready(appliance, content, note):
    appliance.volatile.write_text(_record())
    if content is None:
        appliance.boot_id.unlink()
    else:
        appliance.boot_id.write_text(content)
    document = appliance.document()
    if note is None:
        assert document["state"] == "ready"
        return
    assert document["state"] == "unknown"
    assert document["boot_id"] is None
    assert note in document["evidence"]["notes"]


@pytest.mark.parametrize("variant", ["missing", "syntax_error", "no_resolve", "raises"])
def test_status_module_unavailable_degrades_but_still_derives(appliance, variant):
    broken = appliance.root / "status.py"
    if variant == "syntax_error":
        broken.write_text("def (:\n")
    elif variant == "no_resolve":
        broken.write_text("VOLATILE_PATH = PERSISTENT_PATH = '/nonexistent'\nclass Effective: pass\n")
    elif variant == "raises":
        broken.write_text("raise RuntimeError('boom')\n")
    appliance.status_module = broken
    appliance.volatile.write_text(_record())
    appliance.marker.write_text(VALID_MARKER)
    appliance.converge(_props())
    document = appliance.document()
    assert "status_module:unavailable" in document["evidence"]["notes"]
    assert document["appliance"] == evidence.synthetic_unknown()
    assert document["boot_id"] is None
    assert document["state"] == "failed"
    assert document["reason"] == "storage_growth_failed"


def test_status_module_is_loaded_once_it_appears(appliance):
    missing = appliance.root / "later" / "status.py"
    appliance.status_module = missing
    appliance.volatile.write_text(_record())
    collector = appliance.collector()
    assert collector.collect().appliance["state"] == "unknown"
    missing.parent.mkdir()
    shutil.copyfile(STATUS_PY, missing)
    assert collector.collect().appliance["state"] == "ready"


# ── Evidence: growth-failure marker ────────────────────────────


def _real_writer_marker(tmp_path: Path, *args: str) -> Path:
    """Run the accepted worker's own ``write_rootfs_growth_failure``."""
    script = CONVERGE_SCRIPT.read_text()
    function = re.search(
        r"^write_rootfs_growth_failure\(\) \{\n.*?^\}\n", script, re.S | re.M
    )
    log = re.search(r"^log\(\) \{.*\}$", script, re.M)
    tolerance = re.search(r"^PARTITION_END_TOLERANCE_BYTES=\d+$", script, re.M)
    assert function and log and tolerance
    state = tmp_path / "writer-state"
    body = "\n".join([
        "set -u",
        f"STATE_DIR={shlex.quote(str(state))}",
        'ROOTFS_FAILURE_STATE="${STATE_DIR}/rootfs-growth-failure"',
        tolerance.group(0),
        log.group(0),
        function.group(0),
        "write_rootfs_growth_failure " + " ".join(shlex.quote(a) for a in args),
    ])
    result = subprocess.run(["bash", "-c", body], text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    return state / "rootfs-growth-failure"


@pytest.mark.parametrize(
    "args",
    [
        ("120", "31914983424", "545259520", "4294967296", "4000000000",
         "/dev/mmcblk0p2", "/dev/mmcblk0", "27074756608"),
        ("3", "unknown", "unknown", "unknown", "unknown", "unknown", "unknown", "unknown"),
    ],
    ids=["geometry", "all_unknown"],
)
def test_marker_written_by_the_accepted_worker_is_valid(tmp_path, args):
    path = _real_writer_marker(tmp_path, *args)
    marker = evidence.read_rootfs_marker(path)
    assert marker.valid, marker.error
    assert marker.failure == "ROOT_FILESYSTEM_GROWTH_INCOMPLETE"
    assert marker.attempts == args[0]
    keys = [line.partition("=")[0] for line in path.read_text().splitlines()]
    assert keys == list(evidence.MARKER_FIELDS)


def test_marker_path_matches_the_worker_and_d40():
    script = CONVERGE_SCRIPT.read_text()
    assert 'STATE_DIR="${NODEGARDEN_APPLIANCE_STATE_DIR:-/var/lib/nodegarden-appliance}"' in script
    assert 'ROOTFS_FAILURE_STATE="${STATE_DIR}/rootfs-growth-failure"' in script
    assert evidence.ROOTFS_MARKER_PATH == "/var/lib/nodegarden-appliance/rootfs-growth-failure"
    assert os.path.dirname(evidence.ROOTFS_MARKER_PATH) == status.PERSISTENT_DIR
    assert "CAPACITY_EXIT=21" in script
    assert evidence.CAPACITY_EXIT == 21


def test_exit_21_marker_pairing_rests_on_worker_ordering():
    """Why exit 21 + a valid marker proves growth failed *this* boot.

    The capacity gate also exits 21, but it runs only after the growth wait
    succeeded, and that success path removes the marker first (a failing
    removal ends the worker under errexit with a status other than 21). The
    installed-stack path clears it too and never exits 21. If the worker is
    reordered, this mapping is no longer sound and this test must fail.
    """
    script = CONVERGE_SCRIPT.read_text()
    assert script.startswith("#!/usr/bin/env bash\n# ") and "set -euo pipefail" in script
    main = re.search(r"^main\(\) \{\n(.*?)^\}\n", script, re.S | re.M).group(1)
    order = [main.index(step) for step in ("wait_for_rootfs_growth", "verify_payload", "verify_capacity")]
    assert order == sorted(order)
    installed = main[: main.index("wait_for_rootfs_growth")]
    assert "clear_rootfs_growth_failure" in installed and "$CAPACITY_EXIT" not in installed
    wait = re.search(r"^wait_for_rootfs_growth\(\) \{\n(.*?)^\}\n", script, re.S | re.M).group(1)
    success = wait[: wait.index("return 0")]
    assert success.index("clear_rootfs_growth_failure") < success.index(
        'if [ "$NG_CURRENT_STATE" = waiting ]'
    )
    capacity = re.search(r"^verify_capacity\(\) \{\n(.*?)^\}\n", script, re.S | re.M).group(1)
    assert "write_rootfs_growth_failure" not in capacity


def test_valid_marker_parses():
    marker = evidence.parse_rootfs_marker(VALID_MARKER)
    assert marker.valid and marker.error is None and marker.present
    assert marker.observed_utc == "2026-09-15T08:40:00Z"


def _drop(key: str) -> str:
    return "".join(l + "\n" for l in VALID_MARKER.splitlines() if not l.startswith(key + "="))


MALFORMED_MARKERS = {
    "empty": ("", "missing_key"),
    "truncated_mid_line": (VALID_MARKER[: VALID_MARKER.index("ATTEMPTS=") + 10], "malformed_framing"),
    "truncated_on_line": ("".join(l + "\n" for l in VALID_MARKER.splitlines()[:3]), "missing_key"),
    "no_final_lf": (VALID_MARKER[:-1], "malformed_framing"),
    "crlf": (VALID_MARKER.replace("\n", "\r\n"), "malformed_framing"),
    "active_false": (VALID_MARKER.replace("ACTIVE=true", "ACTIVE=false"), "not_active"),
    "active_upper": (VALID_MARKER.replace("ACTIVE=true", "ACTIVE=TRUE"), "not_active"),
    "active_yes": (VALID_MARKER.replace("ACTIVE=true", "ACTIVE=1"), "not_active"),
    "active_padded": (VALID_MARKER.replace("ACTIVE=true", "ACTIVE= true"), "not_active"),
    "active_missing": (_drop("ACTIVE"), "missing_key"),
    "active_duplicate": (VALID_MARKER + "ACTIVE=true\n", "duplicate_key"),
    "wrong_schema": (VALID_MARKER.replace("failure/1", "failure/2"), "invalid_value"),
    "wrong_failure": (VALID_MARKER.replace("GROWTH_INCOMPLETE", "IO"), "invalid_value"),
    "unknown_key": (VALID_MARKER + "EXTRA=1\n", "unknown_key"),
    "comment": ("# note\n" + VALID_MARKER, "malformed_line"),
    "blank_line": ("\n" + VALID_MARKER, "malformed_line"),
    "arbitrary_text": ("the root filesystem failed\n", "malformed_line"),
    "active_only": ("ACTIVE=true\n", "missing_key"),
    "attempts_text": (VALID_MARKER.replace("ATTEMPTS=120", "ATTEMPTS=many"), "invalid_value"),
    "bad_calendar": (VALID_MARKER.replace("2026-09-15T08:40:00Z", "2026-02-30T08:40:00Z"), "invalid_value"),
    "non_ascii": (VALID_MARKER.replace("/dev/mmcblk0p2", "/dev/mmcblk0pé"), "malformed_line"),
    "lowercase_key": (VALID_MARKER.replace("ATTEMPTS=", "attempts="), "malformed_line"),
}


@pytest.mark.parametrize(
    "text, code", MALFORMED_MARKERS.values(), ids=MALFORMED_MARKERS.keys()
)
def test_malformed_marker_is_refused_with_its_code(text, code):
    marker = evidence.parse_rootfs_marker(text)
    assert not marker.valid
    assert marker.error == code
    assert marker.failure is None and marker.attempts is None


def test_oversize_marker_is_refused(appliance):
    appliance.marker.write_text(VALID_MARKER + "X" * 5000)
    assert evidence.read_rootfs_marker(appliance.marker).error == "oversize"


@pytest.mark.parametrize("kind", ["symlink", "fifo", "directory"])
def test_non_regular_marker_is_refused_without_hanging(appliance, kind):
    real = appliance.root / "real-marker"
    real.write_text(VALID_MARKER)
    if kind == "symlink":
        appliance.marker.symlink_to(real)
    elif kind == "fifo":
        os.mkfifo(appliance.marker)
    else:
        appliance.marker.mkdir()
    appliance.converge(_props())
    done: list[dict] = []
    worker = threading.Thread(target=lambda: done.append(appliance.document()), daemon=True)
    worker.start()
    worker.join(10)
    assert done, "collection hung"
    assert done[0]["evidence"]["rootfs_growth_failure"]["valid"] is False
    assert done[0]["reason"] is None


# ── Evidence: storage-failure mapping and precedence ───────────


def test_exit_21_with_valid_marker_is_storage_growth_failed(appliance):
    appliance.marker.write_text(VALID_MARKER)
    appliance.converge(_props(code=21))
    document = appliance.document()
    assert document["state"] == "failed"
    assert document["reason"] == "storage_growth_failed"
    assert document["resolved_from"] == "converge_evidence"
    assert document["action_required"] is None
    assert document["retryable"] is None
    assert document["data_safe"] == "unknown"
    assert document["evidence"]["derived"] == {
        "state": "failed",
        "reason": "storage_growth_failed",
        "derivation": "converge_exit_21+rootfs_growth_marker",
        "action_required": None,
        "retryable": None,
        "data_safe": "unknown",
    }
    # A derivation is never presented as a record.
    assert document["appliance"]["state"] == "unknown"


def test_exit_21_without_marker_is_generic_failure(appliance):
    appliance.converge(_props(code=21))
    document = appliance.document()
    assert document["state"] == "failed"
    assert document["reason"] is None
    assert document["evidence"]["derived"]["derivation"] == "converge_exit_21"
    assert "rootfs_marker:absent" in document["evidence"]["notes"]


@pytest.mark.parametrize(
    "text", [t for t, _ in MALFORMED_MARKERS.values()], ids=MALFORMED_MARKERS.keys()
)
def test_exit_21_with_invalid_marker_is_never_storage_growth(appliance, text):
    appliance.marker.write_text(text)
    appliance.converge(_props(code=21))
    document = appliance.document()
    assert document["state"] == "failed"
    assert document["reason"] is None


@pytest.mark.parametrize("code", [20, 22, 23])
def test_other_terminal_exits_are_generic_even_with_marker(appliance, code):
    appliance.marker.write_text(VALID_MARKER)
    appliance.converge(_props(code=code))
    document = appliance.document()
    assert document["state"] == "failed"
    assert document["reason"] is None
    assert document["evidence"]["derived"]["derivation"] == f"converge_exit_{code}"
    assert "rootfs_marker:not_current_evidence" in document["evidence"]["notes"]


NON_TERMINAL = {
    "auto_restart": _props("activating", 1, sub="auto-restart"),
    "running": _props("activating", 0, sub="start", result="success"),
    "failed_exit_1": _props("failed", 1),
    "failed_exit_0": _props("failed", 0),
    "signal_21": _props("failed", 21, result="signal"),
    "start_limit_21": _props("failed", 21, result="start-limit-hit"),
    "timeout_21": _props("failed", 21, result="timeout"),
    "inactive_success": _props("inactive", 0, sub="dead", result="success"),
    "not_found": _props("inactive", 0, load="not-found", sub="dead", result="success"),
    "masked_21": _props("failed", 21, load="masked"),
}


@pytest.mark.parametrize("output", NON_TERMINAL.values(), ids=NON_TERMINAL.keys())
def test_non_terminal_converge_state_derives_nothing(appliance, output):
    appliance.marker.write_text(VALID_MARKER)
    appliance.converge(output)
    document = appliance.document()
    assert document["evidence"]["converge_unit"] is not None
    assert document["evidence"]["derived"] is None
    assert document["state"] == "unknown"
    assert "rootfs_marker:not_current_evidence" in document["evidence"]["notes"]


def test_marker_alone_derives_nothing(appliance):
    appliance.marker.write_text(VALID_MARKER)
    document = appliance.document()
    assert document["state"] == "unknown"
    assert document["reason"] is None
    assert document["evidence"]["rootfs_growth_failure"]["valid"] is True


UNAVAILABLE_SYSTEMD = {
    "missing_binary": (None, {}, "converge_unit:unavailable"),
    "nonzero_exit": ("", {"rc": 1}, "converge_unit:unavailable"),
    "hangs": ("", {"hang": True}, "converge_unit:timeout"),
    "garbage": ("hello world\n", {}, "converge_unit:malformed"),
    "missing_property": (_props().replace("Result=exit-code\n", ""), {}, "converge_unit:malformed"),
    "extra_property": (_props() + "MainPID=0\n", {}, "converge_unit:malformed"),
    "duplicate_property": (_props() + "Result=success\n", {}, "converge_unit:malformed"),
    "non_numeric_status": (_props(code="abc"), {}, "converge_unit:malformed"),
    "non_ascii": (_props().replace("loaded", "loadéd"), {}, "converge_unit:malformed"),
}


@pytest.mark.parametrize(
    "output, options, note", UNAVAILABLE_SYSTEMD.values(), ids=UNAVAILABLE_SYSTEMD.keys()
)
def test_unavailable_systemd_evidence_degrades(appliance, serve, output, options, note):
    appliance.marker.write_text(VALID_MARKER)
    appliance.timeout = 0.5
    if output is not None:
        appliance.converge(output, **options)
    running = serve(appliance.collector())
    started = time.monotonic()
    code, _, body = running.request("GET", "/api/status")
    assert time.monotonic() - started < 5
    document = json.loads(body)
    assert code == 200
    assert document["state"] == "unknown"
    assert document["evidence"]["converge_unit"] is None
    assert document["evidence"]["derived"] is None
    assert note in document["evidence"]["notes"]


def test_systemctl_output_order_does_not_matter():
    lines = _props().splitlines()
    unit, error = evidence.parse_converge_properties("\n".join(reversed(lines)) + "\n")
    assert error is None
    assert unit == evidence.ConvergeUnit("loaded", "failed", "failed", "exit-code", 21)


@pytest.mark.parametrize("state", SPECIFIC_RECORDS)
def test_d40_specific_state_is_never_overridden(appliance, state):
    appliance.volatile.write_text(SPECIFIC_RECORDS[state])
    appliance.marker.write_text(VALID_MARKER)
    appliance.converge(_props(code=21))
    document = appliance.document()
    record = status.parse(SPECIFIC_RECORDS[state])
    assert document["state"] == state
    assert document["reason"] == record.reason
    assert document["resolved_from"] == "status_record"
    assert document["evidence"]["derived"] is None


def test_specific_failure_is_not_weakened_by_degraded_evidence(appliance):
    appliance.volatile.write_text(_record(
        STATE="failed", REASON="storage_readonly", ACTION_REQUIRED="required",
    ))
    appliance.marker.write_text("garbage\n")
    # systemctl absent entirely
    document = appliance.document()
    assert document["state"] == "failed"
    assert document["reason"] == "storage_readonly"
    assert document["action_required"] == "required"
    assert document["retryable"] == "false"
    assert document["data_safe"] == "true"


def test_derivation_applies_under_a_current_unknown_record(appliance):
    appliance.volatile.write_text(UNKNOWN_RECORD)
    appliance.marker.write_text(VALID_MARKER)
    appliance.converge(_props(code=21))
    document = appliance.document()
    assert document["appliance"]["origin"] == "volatile"
    assert document["reason"] == "storage_growth_failed"


def test_specific_derivation_outranks_generic():
    marker = evidence.parse_rootfs_marker(VALID_MARKER)
    unit = evidence.ConvergeUnit("loaded", "failed", "failed", "exit-code", 21)
    invalid = evidence.RootfsMarker(valid=False, error="absent")
    assert evidence.derive("unknown", unit, marker).reason == "storage_growth_failed"
    assert evidence.derive("unknown", unit, invalid).reason is None
    for state in STATES[1:]:
        assert evidence.derive(state, unit, marker) is None


def test_no_latch_later_record_supersedes_derivation(appliance):
    appliance.marker.write_text(VALID_MARKER)
    appliance.converge(_props(code=21))
    collector = appliance.collector()
    first = service.status_document(collector.collect())
    assert first["reason"] == "storage_growth_failed"
    appliance.volatile.write_text(SPECIFIC_RECORDS["preparing"])
    second = service.status_document(collector.collect())
    assert second["state"] == "preparing"
    assert second["evidence"]["derived"] is None


# ── HTTP ───────────────────────────────────────────────────────


def test_health(appliance, serve):
    running = serve(appliance.collector())
    code, headers, body = running.request("GET", "/health")
    assert code == 200
    assert headers["content-type"] == "application/json"
    assert body == b'{"status":"ok"}'


class _Exploding:
    calls = 0

    def collect(self):
        self.calls += 1
        raise RuntimeError("secret-internal-detail")


def test_health_reads_no_evidence_and_ignores_appliance_state(serve):
    collector = _Exploding()
    running = serve(collector)
    code, _, body = running.request("GET", "/health")
    assert (code, body) == (200, b'{"status":"ok"}')
    assert collector.calls == 0


def test_api_status(appliance, serve):
    appliance.volatile.write_text(_record())
    running = serve(appliance.collector())
    code, headers, body = running.request("GET", "/api/status")
    assert code == 200
    assert headers["content-type"] == "application/json"
    document = json.loads(body)
    assert document["state"] == "ready"
    assert document["live_verified"] is False


def test_root_page_matches_api_document(appliance, serve):
    appliance.volatile.write_text(_record())
    running = serve(appliance.collector())
    code, headers, body = running.request("GET", "/")
    assert code == 200
    assert headers["content-type"] == "text/html; charset=utf-8"
    assert body.decode("utf-8") == service.render_page(
        appliance.document(),
        network.Observation(valid=False, error="absent"),
        "http://127.0.0.1/",
    )


COMMON_HEADERS = {
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
}


@pytest.mark.parametrize("path", ["/", "/api/status", "/health", "/nope"])
def test_common_headers(appliance, serve, path):
    running = serve(appliance.collector())
    _, headers, _ = running.request("GET", path)
    for name, value in COMMON_HEADERS.items():
        assert headers[name] == value
    assert "default-src 'none'" in headers["content-security-policy"]
    assert headers["server"] == "nodegarden-appliance-bootstrap"
    assert "set-cookie" not in headers
    assert "location" not in headers
    assert "access-control-allow-origin" not in headers


@pytest.mark.parametrize("path", ["/", "/api/status", "/health", "/missing"])
def test_head_mirrors_get_without_body(appliance, serve, path):
    appliance.volatile.write_text(_record())
    running = serve(appliance.collector())
    get_line, get_headers, get_body = _split_raw(
        running.raw(f"GET {path} HTTP/1.0\r\n\r\n".encode())
    )
    head_line, head_headers, head_body = _split_raw(
        running.raw(f"HEAD {path} HTTP/1.0\r\n\r\n".encode())
    )
    assert head_line == get_line
    assert head_body == b""
    assert get_body != b""
    for name in ("content-type", "content-length", "cache-control", "content-security-policy"):
        assert head_headers[name] == get_headers[name]
    assert int(get_headers["content-length"]) == len(get_body)


@pytest.mark.parametrize(
    "path",
    ["/status", "/api", "/api/status/", "/health/", "/index.html", "/api/status/../health",
     "/../../etc/passwd", "/%2e%2e/etc/passwd", "/HEALTH"],
)
def test_unknown_route_is_404(appliance, serve, path):
    running = serve(appliance.collector())
    code, headers, body = running.request("GET", path)
    assert code == 404
    assert body == b"404 Not Found\n"
    assert headers["content-type"] == "text/plain; charset=utf-8"


def test_query_string_is_ignored(appliance, serve):
    running = serve(appliance.collector())
    assert running.request("GET", "/health?x=1")[0] == 200
    code, _, body = running.request("GET", "/api/status?path=/etc/shadow&state=ready")
    assert code == 200
    assert json.loads(body)["state"] == "unknown"


@pytest.mark.parametrize(
    "method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT", "FOO"]
)
@pytest.mark.parametrize("path", ["/", "/api/status", "/health", "/missing"])
def test_other_methods_are_405_and_read_nothing(serve, method, path):
    collector = _Exploding()
    running = serve(collector)
    line, headers, body = _split_raw(
        running.raw(f"{method} {path} HTTP/1.0\r\nContent-Length: 4\r\n\r\nbody".encode())
    )
    assert line.split(" ", 2)[1] == "405"
    assert headers["allow"] == "GET, HEAD"
    assert body == b"405 Method Not Allowed\n"
    assert collector.calls == 0


def test_internal_error_is_500_without_traceback(serve):
    running = serve(_Exploding())
    for path in ("/", "/api/status"):
        code, _, body = running.request("GET", path)
        assert code == 500
        assert body == b"500 Internal Server Error\n"
        assert b"secret-internal-detail" not in body and b"Traceback" not in body


@pytest.mark.parametrize(
    "payload",
    [
        b"GARBAGE\r\n\r\n",
        b"GET / HTTP/9.9<script>\r\n\r\n",
        # Exactly the stdlib's 65537-byte request-line read, so no client byte
        # is left unread when the server answers 414.
        b"GET /" + b"a" * (65537 - 5),
    ],
    ids=["no_version", "bad_version", "too_long"],
)
def test_malformed_requests_get_fixed_bodies(serve, payload):
    collector = _Exploding()
    running = serve(collector)
    raw = running.raw(payload)
    # A request line that never establishes an HTTP version is answered
    # HTTP/0.9-style by the stdlib (body only); otherwise a status line and the
    # common headers precede the same fixed body.
    match = re.fullmatch(rb"(?:HTTP/1\.0 (4\d\d) [^\r\n]*\r\n(.*?)\r\n\r\n)?(4\d\d) [A-Za-z -]+\n", raw, re.S)
    assert match, raw[:200]
    if match.group(1):
        assert match.group(1) == match.group(3)
        assert b"Cache-Control: no-store" in match.group(2)
    # The request is never echoed. (The CSP header itself names script-src.)
    assert b"<script" not in raw and b"GARBAGE" not in raw
    assert collector.calls == 0


def test_method_token_is_not_echoed(serve):
    running = serve(_Exploding())
    line, _, body = _split_raw(running.raw(b"G<script>X / HTTP/1.0\r\n\r\n"))
    assert line.split(" ", 2)[1] == "405"
    assert b"<script>" not in body


def test_concurrency_is_capped(appliance):
    handler = type(
        "Handler", (service.BootstrapRequestHandler,), {"collector": appliance.collector()}
    )
    server = service.BootstrapHTTPServer(("127.0.0.1", 0), handler, max_concurrent=1)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        hold = socket.create_connection(("127.0.0.1", port), timeout=5)
        refused = False
        for _ in range(50):
            with socket.create_connection(("127.0.0.1", port), timeout=5) as extra:
                extra.sendall(b"GET /health HTTP/1.0\r\n\r\n")
                try:
                    answer = extra.recv(64)
                except ConnectionResetError:
                    answer = b""
                if answer == b"":
                    refused = True
                    break
            time.sleep(0.05)
        assert refused, "a second request was served while the only slot was held"
        hold.close()
        for _ in range(50):
            with socket.create_connection(("127.0.0.1", port), timeout=5) as again:
                again.sendall(b"GET /health HTTP/1.0\r\n\r\n")
                if again.recv(64).startswith(b"HTTP/1.0 200"):
                    break
            time.sleep(0.05)
        else:
            pytest.fail("the slot was never released")
    finally:
        server.shutdown()
        server.server_close()


def test_server_bind_does_no_name_lookup(appliance, monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("name lookup at bind")

    monkeypatch.setattr(socket, "getfqdn", refuse)
    server = service.make_server(appliance.collector(), host="127.0.0.1", port=0)
    server.server_close()


def test_bind_defaults():
    assert service.BIND_HOST == "0.0.0.0"
    assert service.BIND_PORT == 8090
    assert service.BIND_PORT > 1024


def test_request_timeout_is_three_seconds_and_the_cap_is_unchanged(appliance):
    assert service.REQUEST_TIMEOUT_SECONDS == 3
    assert service.BootstrapRequestHandler.timeout == service.REQUEST_TIMEOUT_SECONDS
    assert service.BootstrapRequestHandler.protocol_version == "HTTP/1.0"
    assert service.MAX_CONCURRENT_REQUESTS == 16
    signature = inspect.signature(service.BootstrapHTTPServer.__init__)
    assert signature.parameters["max_concurrent"].default == 16
    server = service.make_server(appliance.collector(), host="127.0.0.1", port=0)
    try:
        assert isinstance(server, service.ThreadingHTTPServer)
        assert server.daemon_threads is True
        assert server.RequestHandlerClass.timeout == 3
    finally:
        server.server_close()


def test_incomplete_request_releases_its_slot_at_the_request_timeout(appliance):
    handler = type(
        "Handler", (service.BootstrapRequestHandler,), {"collector": appliance.collector()}
    )
    server = service.BootstrapHTTPServer(("127.0.0.1", 0), handler, max_concurrent=1)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def attempt() -> bytes:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall(b"GET /health HTTP/1.0\r\n\r\n")
            try:
                return sock.recv(64)
            except ConnectionResetError:
                return b""

    try:
        # A request line, then nothing: the header block never ends.
        stalled = socket.create_connection(("127.0.0.1", port), timeout=10)
        stalled.sendall(b"GET /health HTTP/1.0\r\n")
        started = time.monotonic()
        for _ in range(20):
            if attempt() == b"":
                break
            time.sleep(0.05)
        else:
            pytest.fail("the stalled connection was not holding the only slot")

        served_after = None
        deadline = started + service.REQUEST_TIMEOUT_SECONDS + 5
        while time.monotonic() < deadline:
            if attempt().startswith(b"HTTP/1.0 200"):
                served_after = time.monotonic() - started
                break
            time.sleep(0.1)
        assert served_after is not None, "the stalled connection never released its slot"
        bound = service.REQUEST_TIMEOUT_SECONDS
        assert bound - 0.5 <= served_after <= bound + 2.5, served_after

        # Released by closing, never by answering.
        try:
            leftover = stalled.recv(64)
        except ConnectionResetError:
            leftover = b""
        assert leftover == b""
        stalled.close()
    finally:
        server.shutdown()
        server.server_close()


# ── Human semantics ────────────────────────────────────────────


def _page_for(appliance: Appliance, case: str) -> str:
    if case == "synthetic":
        pass
    elif case == "unknown_record":
        appliance.volatile.write_text(UNKNOWN_RECORD)
    elif case == "derived_specific":
        appliance.marker.write_text(VALID_MARKER)
        appliance.converge(_props(code=21))
    elif case == "derived_generic":
        appliance.converge(_props(code=21))
    else:
        appliance.volatile.write_text(SPECIFIC_RECORDS[case])
    return appliance.page()


PAGE_CASES = ["synthetic", "unknown_record", "derived_specific", "derived_generic", *SPECIFIC_RECORDS]


@pytest.mark.parametrize("case", PAGE_CASES)
def test_page_never_claims_present_health(appliance, case):
    text = _text(_page_for(appliance, case)).lower()
    for claim in FORBIDDEN_CLAIMS:
        assert claim not in text, claim
    assert "live check" in text
    assert "live_verified: false" in text
    assert "current health has not been checked by this page" in text


def test_ready_is_rendered_as_a_timestamped_report(appliance):
    text = _text(_page_for(appliance, "ready"))
    assert "NodeGarden reported ready at 2026-09-15 08:41:07 UTC." in text


@pytest.mark.parametrize("case", ["synthetic", "unknown_record", "derived_specific", "derived_generic"])
def test_null_action_is_not_known_yet(appliance, case):
    page = _page_for(appliance, case)
    assert "<dt>Action needed</dt><dd>Not known yet</dd>" in page
    text = _text(page).lower()
    assert "none, according" not in text
    assert "no action" not in text


@pytest.mark.parametrize("case", ["synthetic", "unknown_record", "derived_generic"])
def test_null_retry_gives_no_guidance(appliance, case):
    # The machine-readable copy payload includes retryable=null. It is
    # hidden and must never be turned into instructions.
    page = re.sub(r'<pre id="ng-diagnostics" hidden>.*?</pre>', "", _page_for(appliance, case), flags=re.S)
    text = _text(page).lower()
    assert "trying again" not in text
    assert "retry" not in text
    assert "try again" not in text


@pytest.mark.parametrize("case", ["synthetic", "unknown_record", "derived_specific", "derived_generic"])
def test_unknown_data_safety_is_unknown(appliance, case):
    page = _page_for(appliance, case)
    assert "<dt>Data safety</dt><dd>Unknown</dd>" in page
    assert "Reported safe" not in page


def test_known_values_are_attributed_to_the_record(appliance):
    page = _page_for(appliance, "failed")
    assert "<dt>Action needed</dt><dd>Required, according to the status record</dd>" in page
    assert "The status record says trying again is not expected to help." in page
    assert "<code>payload_invalid</code>" in page


def test_derived_generic_failure_says_cause_not_known(appliance):
    text = _text(_page_for(appliance, "derived_generic"))
    assert "stopped with an error during this boot" in text
    assert "The specific cause is not known." in text
    assert "Reason" not in re.findall(r"<dt>([^<]+)</dt>", appliance.page())


def test_derived_storage_failure_names_the_reason(appliance):
    page = _page_for(appliance, "derived_specific")
    assert "<code>storage_growth_failed</code>" in page
    assert "The specific cause is not known." not in page


def test_detail_cannot_inject_markup(appliance):
    appliance.volatile.write_text(_record(
        STATE="failed", REASON="payload_invalid", DETAIL='<script>alert("x")</script><a href=x>',
    ))
    page = appliance.page()
    assert page.count("<script") == 1
    assert f"<script>{service.PAGE_SCRIPT}</script>" in page
    assert "<a " not in page
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;&lt;a href=x&gt;" in page


@pytest.mark.parametrize("case", PAGE_CASES)
def test_page_is_self_contained(appliance, case):
    page = _page_for(appliance, case)
    # Only the exact packaged assets are permitted. Keep rejecting every
    # other URL, including remote resources in inline CSS.
    icon = base64.b64encode((REPO_ROOT / "frontend/public/favicon.svg").read_bytes()).decode()
    favicon = f'<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,{icon}">'
    assert page.count(favicon) == 1
    assert page.count(service.GROWTH_STYLE) == 1
    lowered = page.replace(favicon, "").replace(service.GROWTH_STYLE, "").lower()
    for token in ("src=", "https://", "<form", "<input", "<link", "<img",
                  "<iframe", "<object", "<embed", "@import", "url(", "@font-face"):
        assert token not in lowered, token
    # Exactly one script: the fixed, hash-pinned in-place refresh.
    assert lowered.count("<script") == 1
    assert f"<script>{service.PAGE_SCRIPT}</script>\n" in page
    if case == "ready":
        assert lowered.count("href=") == lowered.count("http://") == 1
        assert 'href="http://nodegarden.local/"' in lowered
    else:
        assert "href=" not in lowered and "http://" not in lowered
    assert '<meta charset="utf-8">' in page
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in page
    # The whole-page reload remains the no-script fallback, and only that.
    assert '<noscript><meta http-equiv="refresh" content="5"></noscript>' in page
    assert page.count("http-equiv") == 1
    assert (
        f'<p class="brand">{service.BRAND_MARK}{service.BRAND_WORDMARK}'
        '<span class="sr">NodeGarden</span></p>'
    ) in page
    assert page.count("<h1") == 1


# ── D4.4.1 guided presentation and auxiliary network observation ─────────


def _network_record(**overrides: str) -> str:
    values = {
        "schema": network.SCHEMA,
        "boot_id": BOOT_A,
        "state": "waiting_for_network",
        "reason": "no_lan_address",
        "hub_address": "",
        "waiting_since": STAMP,
        "attempts": "3",
        "updated": STAMP,
    }
    values.update(overrides)
    return (
        "# NodeGarden appliance network state - written by install.sh.\n"
        "# Machine-readable status, not a setting. Edits are overwritten.\n"
        + "".join(f"{key}={value}\n" for key, value in values.items())
    )


def _network_observation(**overrides: str):
    return network.parse(_network_record(**overrides), BOOT_A)


def test_current_boot_network_wait_refines_only_starting(appliance):
    observation = _network_observation()
    assert observation.valid and observation.is_waiting
    appliance.volatile.write_text(SPECIFIC_RECORDS["starting"])
    view = service.presentation(appliance.document(), observation)
    assert view["state"] == service.PRESENTATION_NETWORK


@pytest.mark.parametrize(
    ("authority", "expected"),
    [
        ("ready", service.PRESENTATION_READY),
        ("failed", service.PRESENTATION_TERMINAL),
        ("preparing", service.PRESENTATION_CONVERGING),
        ("waiting", service.PRESENTATION_CONVERGING),
    ],
)
def test_network_wait_never_overrides_authoritative_states(appliance, authority, expected):
    appliance.volatile.write_text(SPECIFIC_RECORDS[authority])
    assert service.presentation(appliance.document(), _network_observation())["state"] == expected


def test_network_wait_cannot_turn_unknown_into_starting(appliance):
    view = service.presentation(appliance.document(), _network_observation())
    assert view["state"] == service.PRESENTATION_UNAVAILABLE


@pytest.mark.parametrize(
    ("record", "error"),
    [
        (_network_record(boot_id=BOOT_B), "stale_boot_id"),
        (_network_record(state="installing"), "invalid_state"),
        (_network_record(reason="wifi_password_missing"), "invalid_reason"),
        (_network_record()[:-1], "malformed_framing"),
        (_network_record() + "state=waiting_for_network\n", "duplicate_key"),
        (_network_record().replace("state=", "# misplaced\nstate="), "malformed_comment"),
    ],
)
def test_stale_or_malformed_network_observation_is_ignored(appliance, record, error):
    observation = network.parse(record, BOOT_A)
    assert not observation.valid and observation.error == error
    appliance.volatile.write_text(SPECIFIC_RECORDS["starting"])
    assert service.presentation(appliance.document(), observation)["state"] == service.PRESENTATION_STARTING


def test_network_reader_rejects_wrong_live_boot_id_and_non_regular_files(tmp_path):
    boot_id = tmp_path / "boot-id"
    boot_id.write_text(BOOT_B + "\n")
    observation = tmp_path / "network"
    observation.write_text(_network_record())
    reader = network.Reader(network.Sources(observation=observation, boot_id=boot_id))
    assert reader.collect().error == "stale_boot_id"

    boot_id.write_text(BOOT_A + "\n")
    observation.unlink()
    target = tmp_path / "target"
    target.write_text(_network_record())
    observation.symlink_to(target)
    assert reader.collect().error == "unavailable"
    observation.unlink()
    os.mkfifo(observation)
    assert reader.collect().error == "not_regular"


def test_d40_boot_id_validator_and_network_reader_agree():
    candidates = (BOOT_A, BOOT_A.upper(), BOOT_A + "\n", "not-a-boot-id", "")
    for candidate in candidates:
        assert bool(network._BOOT_ID.fullmatch(candidate)) == status.valid_field(
            "BOOT_ID", candidate
        )


def test_api_status_does_not_read_or_expose_network_observation(appliance, serve):
    appliance.volatile.write_text(SPECIFIC_RECORDS["starting"])

    class ExplodingNetwork:
        calls = 0

        def collect(self):
            self.calls += 1
            raise RuntimeError("network observation must not affect raw status")

    network_reader = ExplodingNetwork()
    running = serve(appliance.collector(), network_reader)
    code, _, body = running.request("GET", "/api/status")
    assert code == 200
    assert json.loads(body)["state"] == "starting"
    assert "network" not in json.loads(body)
    assert network_reader.calls == 0


def test_ready_has_an_explicit_port_80_link_and_no_redirect(appliance, serve):
    appliance.volatile.write_text(SPECIFIC_RECORDS["ready"])
    running = serve(appliance.collector())
    code, headers, body = running.request("GET", "/", {"Host": "192.168.4.31:8090"})
    page = body.decode()
    assert code == 200 and "location" not in headers
    assert '<a class="open" href="http://192.168.4.31/">Open NodeGarden</a>' in page
    assert "http-equiv=\"refresh\"" in page


@pytest.mark.parametrize("reason", ["payload_invalid", "storage_growth_failed", "storage_readonly"])
def test_terminal_guidance_has_no_retry_or_repair_action(appliance, reason):
    appliance.volatile.write_text(_record(
        STATE="failed", REASON=reason, RETRYABLE="false",
        ACTION_REQUIRED="required", DATA_SAFE="unknown",
    ))
    page = appliance.page()
    assert service.presentation(appliance.document(), None)["state"] == service.PRESENTATION_TERMINAL
    for element in ('id="ng-retry"', "<form", "<input", "Retry now", "factory reset"):
        assert element not in page


def test_waiting_page_has_no_wifi_credential_or_input_surface(appliance):
    appliance.volatile.write_text(SPECIFIC_RECORDS["starting"])
    page = service.render_page(appliance.document(), _network_observation())
    lowered = page.lower()
    assert "Waiting for network" in page
    for token in ("<form", "<input", 'id="ng-retry"', "ssid", "passphrase", "password"):
        assert token not in lowered


def test_retryable_failure_explains_existing_automatic_retry_without_a_button(appliance):
    appliance.volatile.write_text(_record(
        STATE="failed", REASON="docker_unavailable", RETRYABLE="true",
        ACTION_REQUIRED="none", DATA_SAFE="unknown",
    ))
    page = appliance.page()
    text = _text(page)
    assert "Startup didn't finish this time" in text
    assert "NodeGarden will try again automatically." in text
    assert "<dt>Automatic retry</dt><dd>Handled by systemd. This page cannot start a retry itself." in page
    # D4.4.2.1: without a validated bridge origin (no Host on port 8090) the
    # page carries no retry action, whatever the state.
    assert "Retry now</" not in page and "Try again</" not in page
    assert '<div class="actions"></div>' in page
    assert 'id="ng-retry"' not in page and "<form" not in page


# ── D4.4.1 first-boot presentation UX ─────────────────────────
# Human copy by default, every machine value under Technical details, and a
# fixed hash-pinned script as the only behaviour.

TOKENS_CSS = REPO_ROOT / "frontend" / "src" / "styles" / "tokens.css"


def _verdict(page: str) -> str:
    match = re.search(r'<section class="verdict".*?</section>', page, re.S)
    assert match, "no verdict region"
    return match.group(0)


def _technical(page: str) -> str:
    match = re.search(r'<details class="tech" id="ng-details"><summary>Technical details</summary>(.*?)</details>', page, re.S)
    assert match, "no Technical details disclosure"
    return match.group(1)


PRESENTATION_EXPECTED = {
    "synthetic": (service.PRESENTATION_UNAVAILABLE, "Checking", "neutral", "Checking in with your hub"),
    "unknown_record": (service.PRESENTATION_UNAVAILABLE, "Checking", "neutral", "Checking in with your hub"),
    "derived_specific": (service.PRESENTATION_TERMINAL, "Needs attention", "attention", "Something needs your attention"),
    "derived_generic": (service.PRESENTATION_TERMINAL, "Needs attention", "attention", "Something needs your attention"),
    "preparing": (service.PRESENTATION_CONVERGING, "Preparing", "active", "Getting things ready"),
    "waiting": (service.PRESENTATION_CONVERGING, "Waiting for network", "active", "Waiting for a connection"),
    "starting": (service.PRESENTATION_STARTING, "Starting", "active", "Bringing NodeGarden to life"),
    "ready": (service.PRESENTATION_READY, "Setup complete", "done", "You're ready to grow"),
    "failed": (service.PRESENTATION_TERMINAL, "Needs attention", "attention", "Something needs your attention"),
}


def test_presentation_expectations_cover_every_page_case():
    assert set(PRESENTATION_EXPECTED) == set(PAGE_CASES)
    assert set(service.PRESENTATION_LABELS) == set(service.PRESENTATION_TONES)
    assert set(service.REASON_HUMAN) == set(status.REASONS)


@pytest.mark.parametrize("case", PAGE_CASES)
def test_every_state_has_a_human_verdict(appliance, case):
    key, label, tone, heading = PRESENTATION_EXPECTED[case]
    page = _page_for(appliance, case)
    verdict = _verdict(page)
    assert f'data-state="{key}" data-tone="{tone}"' in verdict
    assert 'aria-labelledby="ng-title"' in verdict
    assert f'<h1 id="ng-title">{html.escape(heading)}</h1>' in verdict
    assert f"<title>{html.escape(label)} · NodeGarden</title>" in page
    # Verdict first: no machine value, raw code or record detail in the default view.
    assert "<code>" not in verdict and "<dl>" not in verdict
    document = appliance.document()
    for raw in (document["state"], document["reason"], document["resolved_from"]):
        if raw is not None and "_" in raw:
            assert raw not in verdict, raw
    assert "live_verified" not in verdict
    for claim in FORBIDDEN_CLAIMS:
        assert claim not in _text(verdict).lower(), claim


@pytest.mark.parametrize("case", PAGE_CASES)
def test_raw_machine_state_stays_in_technical_details(appliance, case):
    page = _page_for(appliance, case)
    technical = _technical(page)
    document = appliance.document()
    key = PRESENTATION_EXPECTED[case][0]
    assert f"<dt>Authoritative state</dt><dd><code>{document['state']}</code></dd>" in technical
    assert f"<code>{key}</code>" in technical
    assert f"<dt>Resolved from</dt><dd><code>{document['resolved_from']}</code></dd>" in technical
    assert f"<dt>Status record</dt><dd>{html.escape(service._summary(document))}</dd>" in technical
    for term in ("Action needed", "Data safety", "Observed by this page", "Live check", "Boot id"):
        assert f"<dt>{term}</dt>" in technical, term
    assert "live_verified: false" in technical
    if document["reason"] is not None:
        assert f"<code>{document['reason']}</code>" in technical
    if document["appliance"].get("updated_utc"):
        assert "<dt>Record published</dt>" in technical
    # Collapsed by default: the disclosure is not rendered open.
    assert "<details open" not in page and '<details class="tech" open' not in page


@pytest.mark.parametrize("case", PAGE_CASES)
def test_only_ready_offers_open_nodegarden(appliance, case):
    page = _page_for(appliance, case)
    verdict = _verdict(page)
    if case == "ready":
        assert '<div class="actions"><a class="open" href="http://nodegarden.local/">Open NodeGarden</a></div>' in verdict
        assert '<p class="lead">Your hub finished starting up at 2026-09-15 08:41:07 UTC.</p>' in verdict
        assert "A record from startup, not a live health check." in verdict
    else:
        assert "Open NodeGarden" not in page
        assert "<a " not in verdict
        if case in ("waiting", "derived_specific", "derived_generic", "failed"):
            assert "<h2>What to do</h2>" in verdict
            assert '<div class="actions"></div>' in verdict


def test_unknown_is_neither_failure_nor_progress(appliance):
    for case in ("synthetic", "unknown_record"):
        verdict = _text(_verdict(_page_for(appliance, case))).lower()
        for word in ("fail", "error", "problem", "couldn't", "broken", "stopped",
                     "set up", "starting", "preparing", "retry", "try again", "can't tell",
                     "healthy", "ready", "online", "progress", "connected"):
            assert word not in verdict, (case, word)
        assert "no startup status yet. keep your hub powered on." in verdict


def test_network_waits_are_distinct_and_actionable(appliance):
    appliance.volatile.write_text(SPECIFIC_RECORDS["starting"])
    missing = _text(_verdict(service.render_page(appliance.document(), _network_observation())))
    assert "Waiting for a connection" in missing
    assert "Connect your hub to your router with an Ethernet cable" in missing
    assert "Wi-Fi setup isn't available on this screen yet." in missing
    ambiguous = _text(_verdict(service.render_page(
        appliance.document(), _network_observation(reason="ambiguous_lan_address"),
    )))
    assert "more than one network" in ambiguous
    assert "Leave just one network connection plugged in." in ambiguous
    assert "Ethernet cable" not in ambiguous


@pytest.mark.parametrize(
    ("action", "expected"),
    [
        ("none", "NodeGarden doesn't need anything else from you right now."),
        ("optional", "Technical details below show what NodeGarden is waiting for."),
        ("required", "NodeGarden reported that it needs something from you."),
    ],
)
def test_preparation_guidance_follows_recorded_action(appliance, action, expected):
    appliance.volatile.write_text(_record(STATE="preparing", RETRYABLE="true", ACTION_REQUIRED=action))
    verdict = _text(_verdict(appliance.page()))
    assert expected in (verdict if action == "required" else _text(_technical(appliance.page())))
    if action != "none":
        assert "anything else" not in verdict


@pytest.mark.parametrize("reason", ["payload_invalid", "storage_growth_failed", "storage_readonly"])
def test_terminal_failure_keeps_the_approved_guidance(appliance, reason):
    appliance.volatile.write_text(_record(
        STATE="failed", REASON=reason, RETRYABLE="false",
        ACTION_REQUIRED="required", DATA_SAFE="unknown",
    ))
    page = appliance.page()
    verdict = _verdict(page)
    assert f'<p class="guidance">{html.escape(service.TERMINAL_GUIDANCE[reason])}</p>' in verdict
    assert html.escape(service.REASON_HUMAN[reason]) in verdict
    assert reason not in verdict
    assert "payload" not in _text(verdict).lower()
    if reason == "payload_invalid":
        assert "NodeGarden couldn't verify the software on the storage card." in _text(verdict)
    assert f"<code>{reason}</code>" in _technical(page)


def test_terminal_fallback_makes_no_retry_claim(appliance):
    text = _text(_verdict(_page_for(appliance, "derived_generic"))).lower()
    assert "the cause is not known" in text
    assert "retry" not in text and "try again" not in text
    assert "don't erase or reflash the storage card yet" in text


def test_retryable_presentation_requires_both_recorded_conditions(appliance):
    appliance.volatile.write_text(_record(
        STATE="failed", REASON="docker_unavailable", RETRYABLE="true",
        ACTION_REQUIRED="required", DATA_SAFE="unknown",
    ))
    page = appliance.page()
    assert 'data-state="terminal_failure"' in page
    assert "will try again automatically" not in page
    assert "<dt>Automatic retry</dt>" not in page


@pytest.mark.parametrize(("data_safe", "shown"), [("false", True), ("unknown", False), ("true", False)])
def test_reported_unsafe_data_is_surfaced_in_failure(appliance, data_safe, shown):
    appliance.volatile.write_text(_record(
        STATE="failed", REASON="storage_io_failed", RETRYABLE="true",
        ACTION_REQUIRED="none", DATA_SAFE=data_safe,
    ))
    verdict = _verdict(appliance.page())
    assert (html.escape(service.DATA_NOT_SAFE_CAUTION) in verdict) is shown


def test_untrusted_detail_never_reaches_the_verdict(appliance):
    appliance.volatile.write_text(_record(
        STATE="failed", REASON="service_convergence_failed", RETRYABLE="true",
        ACTION_REQUIRED="none", DATA_SAFE="unknown", DETAIL="<b>compose exit 17</b>",
    ))
    page = appliance.page()
    assert "compose exit 17" not in _verdict(page)
    assert "<dt>Record detail</dt><dd><code>&lt;b&gt;compose exit 17&lt;/b&gt;</code></dd>" in _technical(page)
    assert "<b>" not in page


# In-place refresh script and its Content-Security-Policy.


def test_script_hash_is_pinned_in_the_policy():
    digest = base64.b64encode(hashlib.sha256(service.PAGE_SCRIPT.encode("utf-8")).digest()).decode()
    policy = [part.strip() for part in service.CONTENT_SECURITY_POLICY.split(";")]
    assert policy == [
        "default-src 'none'",
        f"script-src 'sha256-{digest}'",
        "connect-src 'self'",
        "style-src 'unsafe-inline'",
        "img-src data:",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    ]
    assert "'unsafe-inline'" not in policy[1] and "'unsafe-eval'" not in service.CONTENT_SECURITY_POLICY


def test_served_page_carries_the_pinned_policy(appliance, serve):
    appliance.volatile.write_text(SPECIFIC_RECORDS["starting"])
    running = serve(appliance.collector())
    code, headers, body = running.request("GET", "/")
    assert code == 200
    assert headers["content-security-policy"] == service.CONTENT_SECURITY_POLICY
    scripts = re.findall(rb"<script>(.*?)</script>", body, re.S)
    assert scripts == [service.PAGE_SCRIPT.encode("ascii")]


def test_script_is_a_same_origin_get_of_this_page_only():
    script = service.PAGE_SCRIPT
    assert script.isascii()
    assert "</" not in script
    assert re.findall(r"fetch\(([^,]+),", script) == ["'/'"]
    assert re.findall(r"method:'([A-Z]+)'", script) == ["GET"]
    assert "credentials:'omit'" in script and "cache:'no-store'" in script
    assert "redirect:'error'" in script
    lowered = script.lower()
    for token in ("post", "put", "delete", "patch", "xmlhttprequest", "websocket", "eventsource",
                  "sendbeacon", "eval(", "function(", "innerhtml", "outerhtml=", "document.write",
                  "insertadjacenthtml", "localstorage", "sessionstorage", "cookie", "/api/",
                  "http:", "https:", "//", "import(", "<"):
        if token == "function(":
            continue  # plain function expressions are expected; `new Function(` is not
        assert token not in lowered, token
    assert "new function" not in lowered
    assert f"PERIOD={service.REFRESH_SECONDS * 1000}" in script


def test_script_degrades_honestly_when_polling_fails():
    script = service.PAGE_SCRIPT
    # Failures only mark the page stale after two misses; the last rendered
    # status stays, the liveness indicator stops and polling continues.
    assert "STALE_AFTER=2" in script
    assert ".catch(function(){settle(false);})" in script
    assert "main.classList.toggle('is-stale',stale)" in script
    assert "notice.hidden=!stale" in script
    assert "busy=false;schedule();" in script
    assert "if(!response.ok||type.indexOf('text/html')!==0)throw" in script
    # No fetch/DOMParser: fall back to a timed whole-page load.
    assert "setTimeout(function(){location.replace(location.href);},PERIOD);return;" in script
    assert ".is-stale .aura{animation:none;" in service.PAGE_STYLE
    assert ".is-stale .actions,.is-stale .foot{display:none}" in service.PAGE_STYLE
    assert "failures>=STALE_AFTER&&e.target.closest('.actions')" in script


def test_offline_notice_is_hidden_semantic_and_honest(appliance):
    page = _page_for(appliance, "starting")
    match = re.search(r'<p class="notice" id="ng-offline" role="status" hidden>(.*?)</p>', page)
    assert match
    assert "may be out of date" in match.group(1)
    assert '<p class="sr" id="ng-announce" aria-live="polite"></p>' in page
    for region in ('id="ng-verdict"', 'id="ng-tech-body"', 'id="ng-checked-wrap"', 'id="ng-checked"'):
        assert page.count(region) == 1, region


# Motion, touch and theme.


def test_motion_is_reduced_and_breathing_only_for_live_states():
    style = service.PAGE_STYLE
    assert (
        "@media (prefers-reduced-motion:reduce){*,*::before,*::after{"
        "animation:none!important;transition:none!important}}"
    ) in style
    assert style.endswith("transition:none!important}}")
    assert "[data-tone=active] .aura,[data-tone=neutral] .aura{animation:ng-breathe" in style
    assert style.count("infinite") == 1
    for duration in re.findall(r"animation:ng-(?:settle|pop) var\(--([a-z-]+)\)", style):
        assert duration == "motion-slow"
    assert "--motion-slow:400ms" in style


def test_actionable_controls_meet_touch_target_and_show_focus():
    style = service.PAGE_STYLE
    open_rule = re.search(r"\.tools button,\.copy,\.open,\.retry\{([^}]*)\}", style).group(1)
    summary_rule = re.search(r"\.tech summary\{([^}]*)\}", style).group(1)
    assert "min-height:var(--touch-target-min)" in open_rule
    assert "min-height:var(--touch-target-min)" in summary_rule
    assert "--touch-target-min:44px" in style
    assert ":focus-visible{outline:2px solid" in style


def _root_tokens(css: str, selector: str) -> dict[str, str]:
    """Collect exact matches in top-level selector lists, in source order.

    The default page uses normal motion. Nested @media overrides and scoped
    reference-only rules must not replace the ordinary document values.
    """
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    tokens = {}
    depth = 0
    matches = False
    for part, brace in re.findall(r"([^{}]*)([{}])", css):
        if brace == "{":
            if depth == 0:
                matches = selector in (item.strip() for item in part.split(","))
            depth += 1
        else:
            depth -= 1
            if depth == 0 and matches:
                for name, value in re.findall(r"--([a-z0-9-]+):\s*([^;]+)", part):
                    tokens[name] = " ".join(value.split())
    assert tokens, f"missing frontend selector {selector}"
    return tokens


def _token_value(tokens: dict[str, str], name: str) -> str:
    # Resolve simple aliases only after applying the dark overrides.
    seen = set()
    while True:
        assert name not in seen, f"circular token alias --{name}"
        seen.add(name)
        value = tokens[name]
        alias = re.fullmatch(r"var\(\s*--([a-z0-9-]+)\s*\)", value)
        if alias is None:
            return value
        name = alias[1]


def test_page_tokens_mirror_the_frontend_tokens():
    css = TOKENS_CSS.read_text()
    light = _root_tokens(css, ":root")
    dark = light | _root_tokens(css, ':root[data-theme="dark"]')
    for theme, tokens, palette in (
        ("light", light, service.PAGE_TOKENS_LIGHT),
        ("dark", dark, service.PAGE_TOKENS_DARK),
    ):
        for name, value in service.PAGE_TOKENS_SHARED.items():
            expected = re.sub(r"\s*,\s*", ",", _token_value(tokens, name))
            assert re.sub(r"\s*,\s*", ",", value) == expected, (theme, name)
        for name, value in palette.items():
            assert value.upper() == _token_value(tokens, name).upper(), (theme, name)


def test_page_paints_the_theme_background_across_the_viewport():
    # In a dark embed the host may override a transparent body.
    assert ":root body{min-height:100svh;background:var(--bg-app)!important" in service.PAGE_STYLE


def test_growth_art_is_the_complete_local_pack():
    css = service.GROWTH_STYLE
    assert 0 < len(css) < 400_000
    seen = set()
    for rule in css.splitlines():
        if rule.startswith("/*") and rule.endswith("*/"):
            continue
        match = re.fullmatch(
            r'\.growth\[data-stage="([0-3])"\](?:\[data-pose="(upright|droop|kink)"\])?'
            r'::after\{background-image:url\(data:image/webp;base64,([A-Za-z0-9+/]+=*)\)\}',
            rule,
        )
        assert match, rule[:100]
        stage, pose, payload = match.groups()
        assert (stage, pose) not in seen
        seen.add((stage, pose))
        data = base64.b64decode(payload, validate=True)
        assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"
        assert int.from_bytes(data[4:8], "little") + 8 == len(data)
    assert seen == {("0", None)} | {
        (stage, pose) for stage in "123" for pose in ("upright", "droop", "kink")
    }


@pytest.mark.parametrize(("state", "stage", "pose"), [
    ("status_unavailable", 0, "upright"),
    ("convergence_in_progress", 1, "upright"),
    ("starting", 2, "upright"),
    ("waiting_for_network", 2, "upright"),
    ("ready", 3, "upright"),
    ("retryable_failure", 0, "droop"),
    ("terminal_failure", 0, "kink"),
])
def test_growth_initial_stage_and_pose(state, stage, pose):
    art = service._growth(state)
    assert f'data-stage="{stage}" data-pose="{pose}" aria-hidden="true"' in art
    assert "<svg" not in art


def test_refresh_keeps_the_same_status_without_resending_the_pack(appliance, serve):
    appliance.volatile.write_text(SPECIFIC_RECORDS["ready"])
    running = serve(appliance.collector())
    _, _, initial = running.request("GET", "/")
    code, headers, update = running.request("GET", "/", {"X-NodeGarden-Refresh": "1"})
    assert code == 200 and headers["cache-control"] == "no-store"
    assert initial.count(b"data:image/webp;base64,") == 10
    assert update == initial.replace(service.GROWTH_STYLE.encode("ascii"), b"")
    assert "'X-NodeGarden-Refresh':'1'" in service.PAGE_SCRIPT


def test_artwork_is_optional_for_a_usable_verdict(appliance, monkeypatch):
    monkeypatch.setattr(service, "GROWTH_STYLE", "")
    page = _page_for(appliance, "ready")
    assert 'class="growth"' not in page
    assert "You're ready to grow" in _text(page)
    assert 'href="http://nodegarden.local/"' in page


def test_growth_uses_theme_tokens_for_each_startup_state():
    for tone in ("status-info", "status-offline", "status-ok", "status-warning"):
        assert f"--tone:var(--{tone})" in service.PAGE_STYLE
    assert "color-mix(in srgb,var(--tone) 26%,transparent)" in service.PAGE_STYLE


def test_both_themes_define_every_colour_the_page_uses():
    style = service.PAGE_STYLE
    used = set(re.findall(r"var\(--([a-z0-9-]+)\)", style)) - {"tone"}
    light = set(service.PAGE_TOKENS_SHARED) | set(service.PAGE_TOKENS_LIGHT)
    assert used <= light, used - light
    assert set(service.PAGE_TOKENS_LIGHT) == set(service.PAGE_TOKENS_DARK)
    assert "@media (prefers-color-scheme:dark){:root{" in style
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b", style.split("*,*::before")[1]), "raw colour outside the token blocks"


def test_bootstrap_matches_alpha_brand():
    brand = REPO_ROOT / "frontend/public/brand"

    def geometry(svg):
        return [
            (node.tag.split("}")[-1], node.get("viewBox"), node.get("transform"), node.get("d"))
            for node in svg.iter() if not node.tag.endswith("title")
        ]

    for name, inline in (("mark", service.BRAND_MARK), ("wordmark", service.BRAND_WORDMARK)):
        master = ET.parse(brand / f"nodegarden-{name}-light.svg").getroot()
        svg = ET.fromstring(inline)
        assert geometry(svg) == geometry(master)
        assert svg.get("aria-hidden") == "true" and "xmlns" not in inline

    assert len(ET.fromstring(service.BRAND_WORDMARK).findall('.//g[@class="garden"]/path')) == 6


def test_diagnostics_copy_only_structured_fields(appliance):
    appliance.volatile.write_text(_record(
        STATE="failed", REASON="payload_invalid", DETAIL="never copy this record detail",
    ))
    page = appliance.page()
    payload = re.search(r'<pre id="ng-diagnostics" hidden>(.*?)</pre>', page, re.S)
    assert payload and "never copy" not in payload[1]
    data = json.loads(html.unescape(payload[1]))
    assert set(data) == {
        "observed_utc", "boot_id", "state", "reason", "action_required",
        "retryable", "data_safe", "resolved_from", "live_verified",
    }
    assert data["reason"] == "payload_invalid" and data["live_verified"] is False
    assert "navigator.clipboard.writeText(text)" in service.PAGE_SCRIPT
    assert "field.focus();field.select()" in service.PAGE_SCRIPT


@pytest.mark.parametrize("case", PAGE_CASES)
def test_page_has_no_mutation_surface(appliance, case):
    lowered = _page_for(appliance, case).lower()
    # The only controls without a validated bridge are local presentation
    # toggles and an explicitly requested copy with a read-only fallback.
    assert re.findall(r"<button[^>]*>", lowered) == [
        '<button type="button" id="ng-toggle" aria-controls="ng-details" aria-expanded="false">',
        '<button type="button" class="theme" id="ng-theme" aria-label="switch theme">',
        '<button type="button" class="copy" id="ng-copy" hidden>',
    ]
    assert re.findall(r"<textarea[^>]*>", lowered) == ['<textarea id="ng-text" readonly rows="8">']
    for token in ("<form", "<input", "<select", "method=\"post\"",
                  "formaction", "contenteditable", "onclick", "onload", "onerror", "javascript:"):
        assert token not in lowered, token


# ── Security ───────────────────────────────────────────────────

FORBIDDEN_OS = {
    "remove", "unlink", "rename", "renames", "replace", "rmdir", "removedirs",
    "mkdir", "makedirs", "chmod", "lchmod", "fchmod", "chown", "lchown", "fchown",
    "truncate", "ftruncate", "write", "pwrite", "writev", "symlink", "link",
    "mkfifo", "mknod", "utime", "system", "popen", "fork", "kill", "killpg",
    "sethostname", "setxattr", "removexattr", "execv", "execve", "execvp",
    "execl", "execlp", "spawnv", "spawnl", "posix_spawn", "posix_spawnp",
}
FORBIDDEN_ANY_ATTRIBUTE = {
    "write_text", "write_bytes", "touch", "unlink", "mkdir", "chmod", "chown",
    "rename", "rmdir", "symlink_to", "hardlink_to", "Popen", "check_call",
    "check_output", "call", "getoutput", "getstatusoutput",
}
FORBIDDEN_OPEN_FLAGS = {"O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND", "O_TMPFILE"}
ALLOWED_IMPORTS = {
    EVIDENCE_PY: {
        "__future__", "errno", "hashlib", "importlib.util", "os", "re", "stat",
        "subprocess", "sys", "threading", "dataclasses", "datetime", "pathlib", "typing",
    },
    SERVICE_PY: {
        "__future__", "base64", "hashlib", "html", "importlib.util", "ipaddress", "json", "re",
        "sys", "threading", "dataclasses", "http", "http.server", "pathlib", "socketserver",
        "typing", "urllib.parse",
    },
    NETWORK_PY: {
        "__future__", "ipaddress", "os", "re", "stat", "dataclasses", "datetime",
    },
}


@pytest.mark.parametrize(
    "path", [EVIDENCE_PY, NETWORK_PY, SERVICE_PY], ids=["evidence", "network", "service"]
)
def test_no_mutation_primitive_in_source(path):
    tree = _code_ast(path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                assert func.id not in {"open", "exec", "eval", "compile", "__import__"}, func.id
            if isinstance(func, ast.Attribute):
                owner = func.value
                if isinstance(owner, ast.Name) and owner.id == "os":
                    assert func.attr not in FORBIDDEN_OS, f"os.{func.attr}"
                assert func.attr not in FORBIDDEN_ANY_ATTRIBUTE, func.attr
                if func.attr == "write":
                    # The one write: the HTTP response onto the client socket.
                    assert ast.unparse(owner) == "self.wfile", ast.unparse(node)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id == "os":
                assert node.attr not in FORBIDDEN_OPEN_FLAGS, node.attr


@pytest.mark.parametrize(
    "path", [EVIDENCE_PY, NETWORK_PY, SERVICE_PY], ids=["evidence", "network", "service"]
)
def test_imports_are_an_allow_listed_stdlib_set(path):
    imported = set()
    for node in ast.walk(_code_ast(path)):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
    assert imported <= ALLOWED_IMPORTS[path], imported - ALLOWED_IMPORTS[path]


def test_only_subprocess_is_the_fixed_systemctl_show():
    service_tree = _code_ast(SERVICE_PY)
    assert "subprocess" not in {
        a.name for n in ast.walk(service_tree) if isinstance(n, ast.Import) for a in n.names
    }
    calls = [
        n for n in ast.walk(_code_ast(EVIDENCE_PY))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name) and n.func.value.id == "subprocess"
    ]
    assert [c.func.attr for c in calls] == ["run"]
    keywords = {k.arg: k.value for k in calls[0].keywords}
    assert "shell" not in keywords
    assert evidence.SYSTEMCTL_ARGS == (
        "show", "--no-pager", "--no-ask-password",
        "--property=LoadState,ActiveState,SubState,Result,ExecMainStatus",
        "--", "nodegarden-appliance-converge.service",
    )
    assert evidence.CONVERGE_UNIT == CONVERGE_SERVICE.name


@pytest.mark.parametrize(
    "path", [EVIDENCE_PY, NETWORK_PY, SERVICE_PY], ids=["evidence", "network", "service"]
)
def test_no_docker_hub_or_network_endpoint_in_code(path):
    tree = _code_ast(path)
    docstrings = _docstring_nodes(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            lowered = node.value.lower()
            for token in ("docker.sock", "docker ", "localhost", "127.0.0.1", ":1883",
                          ":8086", "mosquitto", "influx", "nginx", "http://", "https://",
                          "restart", "start", "stop", "reload", "hostnamectl"):
                if path == SERVICE_PY and token == "http://" and node.value in {
                    "http://",
                    "http://nodegarden.local/",
                }:
                    # D4.4.1's only network target: the explicit Ready link to
                    # the normal port-80 UI on the appliance host.
                    continue
                if token in ("start", "stop") and token in lowered:
                    # Allowed only as page copy, never as an argument.
                    assert node.value not in evidence.SYSTEMCTL_ARGS
                    continue
                assert token not in lowered, (token, node.value)


def _tree_state(*roots: Path) -> dict[str, tuple]:
    state = {}
    for root in roots:
        for path in [root, *sorted(root.rglob("*"))] if root.is_dir() else [root]:
            info = path.lstat()
            content = path.read_bytes() if stat.S_ISREG(info.st_mode) else None
            state[str(path)] = (info.st_mode, info.st_size, info.st_mtime_ns, content)
    return state


def test_serving_everything_mutates_nothing_and_uses_no_request_value(appliance, serve, monkeypatch):
    appliance.volatile.write_text(UNKNOWN_RECORD)
    appliance.persistent.write_text(SPECIFIC_RECORDS["failed"].replace(BOOT_A, BOOT_B))
    appliance.marker.write_text(VALID_MARKER)
    appliance.converge(_props(code=21))
    roots = (appliance.root / "run", appliance.root / "var", appliance.boot_id)
    before = _tree_state(*roots)
    running = serve(appliance.collector())

    opened: list[tuple[str, int]] = []
    builtin_opened: list[tuple[str, str]] = []
    argvs: list[list[str]] = []
    real_os_open, real_builtin_open, real_run = os.open, builtins.open, evidence.subprocess.run

    def spy_os_open(path, flags, *args, **kwargs):
        opened.append((os.fspath(path), flags))
        return real_os_open(path, flags, *args, **kwargs)

    def spy_builtin_open(file, mode="r", *args, **kwargs):
        builtin_opened.append((str(file), mode))
        return real_builtin_open(file, mode, *args, **kwargs)

    def spy_run(argv, *args, **kwargs):
        argvs.append(list(argv))
        return real_run(argv, *args, **kwargs)

    directories = (appliance.root / "run", appliance.root / "var")
    modes = {directory: stat.S_IMODE(directory.stat().st_mode) for directory in directories}
    for directory in directories:
        directory.chmod(0o555)
    monkeypatch.setattr(os, "open", spy_os_open)
    monkeypatch.setattr(builtins, "open", spy_builtin_open)
    monkeypatch.setattr(evidence.subprocess, "run", spy_run)
    hostile = {"X-Path": "/etc/shadow", "X-Command": "systemctl restart docker"}
    try:
        for method in ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"):
            for path in ("/", "/api/status", "/health", "/api/status?file=/etc/passwd",
                         "/../../etc/passwd", "/missing"):
                running.request(method, path, headers=hostile)
    finally:
        monkeypatch.undo()
        for directory, mode in modes.items():
            directory.chmod(mode)

    assert _tree_state(*roots) == before
    write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    # subprocess itself opens os.devnull O_RDWR for stdin=DEVNULL: Python runtime
    # behaviour, not the service's.
    opened = [(path, flags) for path, flags in opened if path != os.devnull]
    assert opened, "no evidence was read"
    assert all(flags & write_flags == 0 for _, flags in opened)
    assert all(not set(mode) & set("wax+") for _, mode in builtin_opened)
    allowed = {str(appliance.volatile), str(appliance.persistent), str(appliance.marker), str(appliance.boot_id)}
    assert {path for path, _ in opened} <= allowed
    assert argvs and all(argv == [str(appliance.systemctl), *evidence.SYSTEMCTL_ARGS] for argv in argvs)
    assert appliance.args_log.read_text().splitlines() == list(evidence.SYSTEMCTL_ARGS)


def test_collection_never_raises_on_exotic_failure(appliance, monkeypatch):
    def explode(*_args, **_kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(evidence, "read_rootfs_marker", explode)
    monkeypatch.setattr(evidence, "read_converge_unit", explode)
    monkeypatch.setattr(evidence, "read_boot_id", explode)
    snapshot = appliance.snapshot()
    document = service.status_document(snapshot)
    assert document["state"] == "unknown"
    for note in ("rootfs_marker:internal_error", "converge_unit:internal_error", "boot_id:internal_error"):
        assert note in document["evidence"]["notes"]


# ── systemd unit template ──────────────────────────────────────


def test_unit_exec_start_and_layout():
    assert _unit("Service", "ExecStart") == [
        "/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/bootstrap/service.py"
    ]
    assert _unit("Service", "Type") == ["exec"]
    # The installed layout mirrors the repository: evidence finds status.py as
    # ../status/status.py, and service finds evidence.py beside itself.
    assert Path(evidence.DEFAULT_STATUS_MODULE) == STATUS_PY
    assert (SERVICE_PY.parent / "evidence.py") == EVIDENCE_PY


DEPENDENCY_KEYS = {
    "After", "Before", "Requires", "Wants", "BindsTo", "PartOf", "Requisite",
    "Upholds", "OnFailure", "OnSuccess", "PropagatesReloadTo",
    "ReloadPropagatedFrom", "JoinsNamespaceOf", "Conflicts",
}
# Every dependency that can start, stop, fail or bind another unit. After= and
# Before= only order jobs that exist for some other reason.
ACTIVATING_KEYS = DEPENDENCY_KEYS - {"After", "Before"}


def test_unit_dependencies_are_exactly_the_d41b_integration():
    directives = _unit_directives(UNIT.read_text())
    for _section, key, _value in directives:
        assert not key.startswith(("Condition", "Assert")), key
    assert [(s, k, v) for s, k, v in directives if k in DEPENDENCY_KEYS] == [
        ("Unit", "Wants", "nodegarden-appliance-identity.service"),
        ("Unit", "After", "network.target nodegarden-appliance-identity.service systemd-sysusers.service"),
        ("Unit", "Before", "docker.service nodegarden-appliance-converge.service"),
    ]


def test_unit_orders_before_docker_and_converge_without_activating_them():
    directives = _unit_directives(UNIT.read_text())
    for _section, key, value in directives:
        if key in ACTIVATING_KEYS or key == "After":
            for token in ("docker", "converge", "payload", "network-online", "hub",
                          "nginx", "mosquitto", "influx"):
                assert token not in value.lower(), (key, value)
    # Docker and convergence are named exactly once, in the one directive that
    # can pull neither in: Before= is ordering only.
    mentions = [
        (k, v) for _, k, v in directives if "docker" in v.lower() or "converge" in v.lower()
    ]
    assert mentions == [("Before", "docker.service nodegarden-appliance-converge.service")]
    whole = "\n".join(f"{k}={v}" for _, k, v in directives).lower()
    assert "network-online" not in whole


def test_unit_wants_but_never_requires_the_identity_unit():
    directives = _unit_directives(UNIT.read_text())
    assert _unit("Unit", "Wants") == ["nodegarden-appliance-identity.service"]
    assert "nodegarden-appliance-identity.service" in _unit("Unit", "After")[0].split()
    # Wanted, so an identity failure cannot keep the status page down.
    assert [k for _, k, v in directives if "nodegarden-appliance-identity" in v] == [
        "Wants", "After",
    ]


def test_static_sysuser_ordering_is_clarity_not_failure_coupling():
    assert "systemd-sysusers.service" in _unit("Unit", "After")[0].split()
    directives = _unit_directives(UNIT.read_text())
    assert [key for _, key, value in directives if "systemd-sysusers.service" in value] == [
        "After"
    ]


def test_sysusers_source_is_the_single_canonical_unallocated_account_entry():
    assert SYSUSERS.read_bytes() == (
        b'u nodegarden-bootstrap - "NodeGarden appliance bootstrap status service" / -\n'
    )
    fields = shlex.split(SYSUSERS.read_text())
    assert fields == [
        "u", "nodegarden-bootstrap", "-",
        "NodeGarden appliance bootstrap status service", "/", "-",
    ]
    assert not any(field.isdigit() for field in fields)
    assert UNIT.read_text().count("User=nodegarden-bootstrap") == 1
    assert UNIT.read_text().count("Group=nodegarden-bootstrap") == 1


HARDENING = {
    "NoNewPrivileges": "yes",
    "CapabilityBoundingSet": "",
    "AmbientCapabilities": "",
    "ProtectSystem": "strict",
    "ProtectHome": "yes",
    "PrivateTmp": "yes",
    "PrivateDevices": "yes",
    "ProtectProc": "invisible",
    "ProtectKernelTunables": "yes",
    "ProtectKernelModules": "yes",
    "ProtectKernelLogs": "yes",
    "ProtectControlGroups": "yes",
    "ProtectClock": "yes",
    "ProtectHostname": "yes",
    "RestrictNamespaces": "yes",
    "RestrictRealtime": "yes",
    "RestrictSUIDSGID": "yes",
    "LockPersonality": "yes",
    "MemoryDenyWriteExecute": "yes",
    "SystemCallArchitectures": "native",
    "SystemCallFilter": "@system-service",
    "RestrictAddressFamilies": "AF_INET AF_INET6 AF_UNIX",
    "UMask": "0077",
}


@pytest.mark.parametrize("key, value", HARDENING.items(), ids=HARDENING.keys())
def test_unit_hardening_directive(key, value):
    assert _unit("Service", key) == [value]


def test_unit_is_unprivileged_and_writes_nowhere():
    directives = _unit_directives(UNIT.read_text())
    keys = {k for _, k, _ in directives}
    assert _unit("Service", "User") == ["nodegarden-bootstrap"]
    assert _unit("Service", "Group") == ["nodegarden-bootstrap"]
    for forbidden in ("DynamicUser", "SupplementaryGroups", "ReadWritePaths",
                      "ReadOnlyPaths", "StateDirectory", "RuntimeDirectory",
                      "LogsDirectory", "CacheDirectory", "ProcSubset",
                      "PrivateNetwork", "RestartPreventExitStatus", "Sockets",
                      "ExecStartPre", "ExecStartPost", "ExecStop", "ExecReload",
                      "PermissionsStartOnly"):
        assert forbidden not in keys, forbidden
    text = UNIT.read_text()
    assert "CAP_" not in text
    assert "CAP_NET_BIND_SERVICE" not in text
    for _, key, value in directives:
        if key.startswith("Exec"):
            assert not value.startswith(("+", "!", "-", "@", ":")), value


def test_unit_restart_and_install_policy():
    assert _unit("Unit", "StartLimitIntervalSec") == ["0"]
    assert _unit("Service", "Restart") == ["always"]
    assert _unit("Service", "RestartSec") == ["5s"]
    assert _unit("Service", "StandardInput") == ["null"]
    assert _unit("Install", "WantedBy") == ["multi-user.target"]


def test_terminal_exits_match_the_converge_unit():
    values = [
        v for s, k, v in _unit_directives(CONVERGE_SERVICE.read_text())
        if s == "Service" and k == "RestartPreventExitStatus"
    ]
    assert len(values) == 1
    assert {int(code) for code in values[0].split()} == evidence.CONVERGE_TERMINAL_EXITS


# ── Early identity unit (D4.1b) ────────────────────────────────


def test_identity_unit_sets_exactly_the_product_hostname():
    assert _identity("Service", "Type") == ["oneshot"]
    assert _identity("Service", "RemainAfterExit") == ["yes"]
    (exec_start,) = _identity("Service", "ExecStart")
    assert shlex.split(exec_start) == ["/usr/bin/hostnamectl", "set-hostname", "nodegarden"]
    # One command: no helper script, no pre/post step, no state of its own.
    assert [k for _, k, _ in _identity_directives() if k.startswith("Exec")] == ["ExecStart"]
    keys = {k for _, k, _ in _identity_directives()}
    for forbidden in ("StateDirectory", "RuntimeDirectory", "LogsDirectory",
                      "CacheDirectory", "ConfigurationDirectory", "Environment",
                      "EnvironmentFile"):
        assert forbidden not in keys, forbidden
    assert _identity("Install", "WantedBy") == ["multi-user.target"]


def test_identity_unit_orders_after_early_facilities_and_before_discovery():
    assert _identity("Unit", "After") == ["local-fs.target dbus.service"]
    assert _identity("Unit", "Before") == [
        "avahi-daemon.service nodegarden-appliance-bootstrap.service"
    ]
    directives = _identity_directives()
    for _section, key, _value in directives:
        assert not key.startswith(("Condition", "Assert")), key
        # It pulls in, requires and binds nothing: a best-effort first step,
        # never a prerequisite another unit can fail on.
        assert key not in ACTIVATING_KEYS, key
    assert "DefaultDependencies" not in {k for _, k, _ in directives}


def test_identity_unit_can_change_the_hostname_and_cannot_hold_boot():
    keys = {k for _, k, _ in _identity_directives()}
    # ProtectHostname= would give the command its own UTS namespace: the unit
    # that owns the hostname would change nothing. No other sandboxing either.
    for forbidden in ("ProtectHostname", "DynamicUser", "User", "PrivateUsers",
                      "RestrictNamespaces", "SystemCallFilter", "PrivateNetwork",
                      "RestrictAddressFamilies", "CapabilityBoundingSet",
                      "ProtectSystem", "ReadOnlyPaths", "InaccessiblePaths"):
        assert forbidden not in keys, forbidden
    # A oneshot has no start timeout by default, and Avahi and the bootstrap
    # service are ordered after it: a hung bus call must be bounded.
    assert _identity("Service", "TimeoutStartSec") == ["30s"]
    assert "Restart" not in keys
    assert _identity("Service", "StandardInput") == ["null"]


def test_identity_unit_touches_nothing_but_the_hostname():
    whole = "\n".join(f"{k}={v}" for _, k, v in _identity_directives()).lower()
    for token in ("docker", "converge", "payload", "network-online", "avahi-publish",
                  "/var/lib", "/run/nodegarden", "_tcp", "8090"):
        assert token not in whole, token


@pytest.mark.skipif(shutil.which("systemd-analyze") is None, reason="systemd-analyze not installed")
def test_unit_parses_with_systemd_analyze(tmp_path: Path):
    # Verified together: the bootstrap unit Wants= the identity unit, which
    # systemd-analyze resolves from the directory the units are in.
    unit = tmp_path / UNIT.name
    unit.write_text(
        UNIT.read_text().replace(
            "/usr/lib/nodegarden-appliance/bootstrap/service.py", str(SERVICE_PY)
        )
    )
    identity = tmp_path / IDENTITY_UNIT.name
    identity.write_text(IDENTITY_UNIT.read_text())
    result = subprocess.run(
        ["systemd-analyze", "verify", "--man=no", str(identity), str(unit)],
        text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    assert "nodegarden-appliance-identity.service" not in result.stderr, result.stderr
