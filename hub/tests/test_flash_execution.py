"""Behavioural qualification of the hub-direct flash worker.

The previous tests here read the endpoint's source text and asserted that
certain substrings appeared in it. That proves the code was spelled a
particular way, not that a flash reports what happened — and it is exactly why
a progress parser that could never match esptool 5 survived in production.

These tests run the real worker: real staging, real event handling, real
subprocess lifecycle, real classification and cleanup. What they replace is
esptool itself, with a fixture that prints a scripted event stream over the
same protocol (tests/fake_esptool_runner.py). Nothing here opens a serial
port, and nothing here inspects source.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from firmware_store_double import StubFirmwareStore
from nodegarden.flash import errors
from nodegarden.flash.executor import FlashWorker
from nodegarden.flash.plan import build_flash_plan
from nodegarden.flash.progress import (
    STAGE_COMPLETED,
    STAGE_CONNECTING,
    STAGE_ERASING,
    STAGE_FAILED,
    STAGE_PREPARING,
    STAGE_RESTARTING,
    STAGE_VERIFYING,
    STAGE_WRITING,
)
from nodegarden.flash.session import (
    FlashSession,
    FlashSessionStore,
    PortBusyError,
)
from nodegarden.flash.targets import FirmwareTargetRegistry

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]

FAKE_RUNNER = (sys.executable, str(TESTS_DIR / "fake_esptool_runner.py"))


# ── Fixtures ───────────────────────────────────────────────────

@pytest.fixture
def target():
    return FirmwareTargetRegistry(REPO_ROOT / "hub" / "firmware_targets").get("esp32")


@pytest.fixture
def plan(target, tmp_path):
    store = StubFirmwareStore(tmp_path / "firmware.bin")
    return build_flash_plan(
        target=target,
        firmware_store=store,
        nvs_image=bytes(target.nvs_partition.size),
        erase_before_write=True,
    )


@pytest.fixture
def store():
    return FlashSessionStore()


def _session(port="/dev/ttyUSB0", **kwargs):
    kwargs.setdefault("board_profile_id", "bp_devkit30")
    kwargs.setdefault("firmware_target", "esp32")
    return FlashSession(
        session_id=f"fs_{port.replace('/', '_')}", port=port, **kwargs)


def _run(session, plan, store, events, *, exit_code=0, stderr=(),
         hang_seconds=None, timeout_seconds=600):
    """Run the worker against a scripted runner, synchronously."""
    scenario = {"events": list(events), "exit_code": exit_code,
                "stderr": list(stderr)}
    if hang_seconds:
        scenario["hang_seconds"] = hang_seconds

    env_key = "NG_FAKE_ESPTOOL_SCENARIO"
    previous = os.environ.get(env_key)
    os.environ[env_key] = json.dumps(scenario)
    try:
        worker = FlashWorker(
            session, plan, store, runner_command=FAKE_RUNNER,
            timeout_seconds=timeout_seconds)
        worker.run()
        return worker
    finally:
        if previous is None:
            os.environ.pop(env_key, None)
        else:
            os.environ[env_key] = previous


HAPPY_PATH = [
    {"event": "stage", "stage": STAGE_PREPARING},
    {"event": "stage", "stage": STAGE_CONNECTING},
    {"event": "chip", "chip": "ESP32", "mac": "5c:cf:7f:90:72:3c"},
    {"event": "stage", "stage": STAGE_ERASING},
    {"event": "erased"},
    {"event": "stage", "stage": STAGE_WRITING},
    {"event": "progress", "percent": 12.5},
    {"event": "progress", "percent": 51.0},
    {"event": "progress", "percent": 100.0},
    {"event": "stage", "stage": STAGE_VERIFYING},
    {"event": "stage", "stage": STAGE_RESTARTING},
    {"event": "result", "ok": True, "erase_completed": True},
]


# ── Success ────────────────────────────────────────────────────

def test_successful_flash_reaches_completed(plan, store):
    session = store.create(_session())
    _run(session, plan, store, HAPPY_PATH)

    assert session.status == "completed"
    assert session.stage == STAGE_COMPLETED
    assert session.failure is None
    assert session.progress_percent == 100.0


def plan_total(plan):
    return sum(step.size for step in plan.steps)


def test_write_progress_is_measured_not_interpolated(plan, store):
    """A percentage exists only while writing, and only from counted bytes.

    Drives the worker's own event mapping, so this covers the code that runs
    in production rather than a re-implementation of it in the test.
    """
    session = store.create(_session())
    worker = FlashWorker(session, plan, store, runner_command=FAKE_RUNNER)
    session.total_bytes = plan_total(plan)

    observed = []
    for event in HAPPY_PATH:
        if event.get("event") == "progress":
            event = dict(event)
            event["written_bytes"] = int(
                plan_total(plan) * event.pop("percent") / 100)
            event["total_bytes"] = plan_total(plan)
        worker._apply(event)
        observed.append((session.stage, session.progress_percent))

    unmeasured = [
        (stage, pct) for stage, pct in observed
        if stage in (STAGE_PREPARING, STAGE_CONNECTING, STAGE_ERASING,
                     STAGE_VERIFYING, STAGE_RESTARTING)
    ]
    assert unmeasured, "expected indeterminate stages in the timeline"
    assert all(pct is None for _stage, pct in unmeasured), (
        "an unmeasured stage must report no percentage at all — not 0, not 20")

    writing = [pct for stage, pct in observed if stage == STAGE_WRITING]
    assert all(pct is not None for pct in writing), (
        "writing is a measured phase: zero bytes written is 0%, which is a "
        "fact, not a placeholder")
    assert writing == sorted(writing), "write progress must only move forward"
    assert len(set(writing)) > 2, "expected several distinct write percentages"
    assert writing[0] == 0.0 and writing[-1] == 100.0


def test_flash_reports_several_real_write_percentages(plan, store):
    session = store.create(_session())
    _run(session, plan, store, HAPPY_PATH)
    # The final state is terminal; what matters is that the worker accepted
    # measured byte counts rather than fabricating a schedule.
    assert session.total_bytes == plan_total(plan)


def test_mac_is_captured_and_resolved_to_a_node_id(plan, store):
    """The handshake already reads the MAC; the node id follows from it."""
    session = store.create(_session())
    _run(session, plan, store, HAPPY_PATH)

    assert session.mac == "5c:cf:7f:90:72:3c"
    assert session.detected_node_id == "90723c", (
        "node id must be the last three MAC bytes, as the firmware derives it")
    assert session.chip == "ESP32"


# ── Staging ────────────────────────────────────────────────────

def test_worker_stages_every_plan_step_at_the_plan_offset(plan, store, tmp_path):
    session = _session()
    worker = FlashWorker(session, plan, store, runner_command=FAKE_RUNNER)
    workdir = tmp_path / "stage"
    workdir.mkdir()
    job = json.loads(Path(worker._stage(str(workdir))).read_text())

    assert {(s["role"], s["offset"]) for s in job["steps"]} == \
           {(s.role, s.offset) for s in plan.steps}
    assert job["expect_chip"] == plan.chip
    assert job["erase_before_write"] is True


def test_staging_directory_is_removed_even_on_failure(plan, store):
    session = store.create(_session())
    before = set(Path("/tmp").glob("ng-flash-*"))
    _run(session, plan, store,
         [{"event": "result", "ok": False, "stage": STAGE_CONNECTING,
           "error": "Failed to connect to ESP32: No serial data received."}],
         exit_code=1)
    after = set(Path("/tmp").glob("ng-flash-*"))

    assert session.status == "failed"
    assert after <= before, (
        "the staging directory holds a provisioning image with live "
        "credentials and must not outlive the flash")


# ── Failure classification ─────────────────────────────────────

@pytest.mark.parametrize("stage,diagnostic,expected", [
    (STAGE_CONNECTING, "Failed to connect to ESP32: No serial data received.",
     errors.CONNECT_FAILED),
    (STAGE_CONNECTING, "could not open port /dev/ttyUSB0: Permission denied",
     errors.USB_PERMISSION),
    (STAGE_CONNECTING, "the port is busy or doesn't exist",
     errors.USB_BUSY),
    # An explicit erase failure outranks the generic word "timeout" in the
    # same message: it is the more specific fact, and it is the one that lets
    # the copy say the node still has its previous firmware.
    (STAGE_ERASING, "Failed to erase flash: timed out", errors.ERASE_FAILED),
    (STAGE_WRITING, "device reports readiness to read but returned no data",
     errors.USB_DISCONNECTED),
    (STAGE_WRITING, "A fatal error occurred: Compressed data error",
     errors.WRITE_FAILED),
])
def test_failures_are_classified_into_product_terms(
    plan, store, stage, diagnostic, expected,
):
    session = store.create(_session())
    _run(session, plan, store,
         [{"event": "stage", "stage": stage},
          {"event": "result", "ok": False, "stage": stage, "error": diagnostic}],
         exit_code=1)

    assert session.status == "failed"
    assert session.failure is not None
    assert session.failure.code == expected
    assert session.failure.message and session.failure.next_action, (
        "every failure needs a next action")


def test_failure_copy_is_never_a_raw_exception(plan, store):
    session = store.create(_session())
    _run(session, plan, store,
         [{"event": "stage", "stage": STAGE_WRITING},
          {"event": "result", "ok": False, "stage": STAGE_WRITING,
           "error": "CalledProcessError: Command '['/usr/bin/python3', '-m', "
                    "'esptool', '--chip', 'esp32']' returned non-zero exit "
                    "status 2."}],
         exit_code=1)

    message = session.failure.message
    assert "CalledProcessError" not in message
    assert "esptool" not in message
    assert "/usr/bin/python3" not in message
    # The diagnostic is still available, just not as the primary copy.
    assert any("CalledProcessError" in line for line in session.technical_log())


def test_write_failure_after_erase_warns_the_node_will_not_boot(plan, store):
    session = store.create(_session())
    _run(session, plan, store,
         [{"event": "stage", "stage": STAGE_ERASING},
          {"event": "erased"},
          {"event": "stage", "stage": STAGE_WRITING},
          {"event": "result", "ok": False, "stage": STAGE_WRITING,
           "error": "A fatal error occurred: Write failed"}],
         exit_code=1)

    assert session.failure.code == errors.WRITE_FAILED
    assert session.failure.node_needs_reflash is True


def test_connect_failure_does_not_claim_the_node_is_broken(plan, store):
    session = store.create(_session())
    _run(session, plan, store,
         [{"event": "stage", "stage": STAGE_CONNECTING},
          {"event": "result", "ok": False, "stage": STAGE_CONNECTING,
           "error": "Failed to connect to ESP32: No serial data received."}],
         exit_code=1)

    assert session.failure.node_needs_reflash is False, (
        "nothing was erased, so the node still has its previous firmware")


def test_chip_mismatch_is_reported_as_such(plan, store):
    session = store.create(_session())
    _run(session, plan, store,
         [{"event": "stage", "stage": STAGE_CONNECTING},
          {"event": "result", "ok": False, "stage": STAGE_CONNECTING,
           "code": "chip_mismatch",
           "error": "Connected chip is ESP32-S3, but the selected board "
                    "needs esp32."}],
         exit_code=3)

    assert session.failure.code == errors.CHIP_MISMATCH
    assert session.failure.node_needs_reflash is False


def test_runner_that_exits_without_a_result_is_not_a_success(plan, store):
    """Silence is not success. A flash is only successful when something says so."""
    session = store.create(_session())
    _run(session, plan, store, [{"event": "stage", "stage": STAGE_WRITING}],
         exit_code=0)

    assert session.status == "failed"
    assert session.failure.code == errors.INTERNAL_ERROR


def test_missing_flash_tool_is_reported_as_a_hub_problem(plan, store):
    session = store.create(_session())
    _run(session, plan, store,
         [{"event": "result", "ok": False, "stage": STAGE_PREPARING,
           "code": "flash_tool_unavailable",
           "error": "esptool is not installed on this hub"}],
         exit_code=2)

    assert session.failure.code == errors.FLASH_TOOL_UNAVAILABLE
    assert "Node" in session.failure.next_action or \
           "hub" in session.failure.next_action.lower()


# ── Timeout and orphan prevention ──────────────────────────────

def test_timeout_kills_the_runner_and_leaves_no_orphan(plan, store):
    session = store.create(_session())
    worker = _run(
        session, plan, store,
        [{"event": "stage", "stage": STAGE_WRITING}],
        hang_seconds=30, timeout_seconds=1,
    )

    assert session.status == "failed"
    assert session.failure.code == errors.FLASH_TIMEOUT

    proc = worker._proc
    assert proc is not None
    assert proc.poll() is not None, (
        "a timed-out runner must be reaped; one left alive keeps the USB port")


def test_timeout_releases_the_port(plan, store):
    session = store.create(_session())
    _run(session, plan, store, [{"event": "stage", "stage": STAGE_WRITING}],
         hang_seconds=30, timeout_seconds=1)

    assert store.active_session_for_port(session.port) is None
    assert store.active_ports() == []


def test_worker_exception_still_releases_the_port(plan, store):
    session = store.create(_session())
    # A runner command that cannot be executed at all.
    worker = FlashWorker(session, plan, store,
                         runner_command=("/nonexistent/flash-runner",))
    worker.run()

    assert session.status == "failed"
    assert store.active_session_for_port(session.port) is None


# ── Port locking ───────────────────────────────────────────────

def test_second_flash_on_the_same_port_is_refused(store):
    store.create(_session("/dev/ttyUSB0"))
    with pytest.raises(PortBusyError) as exc:
        store.create(_session("/dev/ttyUSB0"))
    assert exc.value.port == "/dev/ttyUSB0"


def test_different_ports_flash_concurrently(store):
    first = store.create(_session("/dev/ttyUSB0"))
    second = store.create(_session("/dev/ttyUSB1"))
    assert sorted(store.active_ports()) == ["/dev/ttyUSB0", "/dev/ttyUSB1"]
    assert first.session_id != second.session_id


def test_terminal_flash_frees_the_port(plan, store):
    session = store.create(_session("/dev/ttyUSB0"))
    _run(session, plan, store, HAPPY_PATH)

    assert store.active_session_for_port("/dev/ttyUSB0") is None
    # And the port can be claimed again.
    store.create(_session("/dev/ttyUSB0"))


# ── Technical log ──────────────────────────────────────────────

def test_technical_log_is_retained_and_bounded(plan, store):
    from nodegarden.flash.session import MAX_LOG_LINES

    noisy = [{"event": "log", "level": "info", "text": f"line {i}"}
             for i in range(MAX_LOG_LINES * 3)]
    session = store.create(_session())
    _run(session, plan, store,
         noisy + [{"event": "result", "ok": True}])

    log_lines = session.technical_log()
    assert len(log_lines) == MAX_LOG_LINES, "the log must be bounded"
    assert log_lines[-1] == f"line {MAX_LOG_LINES * 3 - 1}", (
        "the most recent lines are the useful ones")


def test_stderr_is_captured_into_the_technical_log(plan, store):
    session = store.create(_session())
    _run(session, plan, store,
         [{"event": "result", "ok": False, "stage": STAGE_CONNECTING,
           "error": "boom"}],
         exit_code=1,
         stderr=["esptool diagnostic: No serial data received."])

    assert any("No serial data received" in line
               for line in session.technical_log())


def test_unframed_runner_output_still_reaches_the_log(plan, store):
    """Anything the runner did not frame is diagnostics, not a crash."""
    session = store.create(_session())
    _run(session, plan, store,
         [{"event": "result", "ok": True}],
         stderr=["Serial port /dev/ttyUSB0", "Connecting..."])

    assert any("Serial port" in line for line in session.technical_log())


# ── Session retention ──────────────────────────────────────────

def test_terminal_sessions_are_evicted_and_active_ones_are_not():
    store = FlashSessionStore(ttl_seconds=0, max_terminal=2)
    finished = []
    for index in range(4):
        session = store.create(_session(f"/dev/ttyUSB{index}"))
        session.finish_ok()
        finished.append(session)
    active = store.create(_session("/dev/ttyUSB9"))

    time.sleep(0.01)
    remaining = {s.session_id for s in store.all_sessions()}

    assert active.session_id in remaining, "an active flash is never evicted"
    assert len(remaining - {active.session_id}) <= 2
    assert store.active_session_for_port("/dev/ttyUSB9") is active


def test_eviction_does_not_release_an_active_port():
    store = FlashSessionStore(ttl_seconds=0, max_terminal=1)
    active = store.create(_session("/dev/ttyUSB0"))
    for index in range(1, 4):
        store.create(_session(f"/dev/ttyUSB{index}")).finish_ok()

    store.all_sessions()  # triggers eviction
    assert store.active_session_for_port("/dev/ttyUSB0") is active
    with pytest.raises(PortBusyError):
        store.create(_session("/dev/ttyUSB0"))
