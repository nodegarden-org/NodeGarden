"""D4.3.1 Appliance local retry-convergence control plane.

The code under test is ``scripts/appliance/recovery/``: an argument-less helper
that reads the current volatile D4.0 record through the production
``status.read_record``, reads five live properties of the convergence unit, and
on ALLOW that is outside its own per-boot manual-retry cooldown issues exactly

    systemctl start --no-block --job-mode=fail -- nodegarden-appliance-converge.service

plus the dedicated oneshot unit that runs it.

The invariants under test throughout:

    Default DENY; exactly one combination ALLOWs.
    No DENY ever reaches ``systemctl start``.
    The only mutation is the ratified start; never restart, never reset-failed.
    No argument, status value or unit property can choose a command or a unit.
    At most one manual retry is dispatched per 60 s per boot, on the monotonic
      clock, from state that exists only under /run; a DENY never consumes it;
      the reservation is taken before the action and never rolled back.
    Automatic convergence retry is untouched.
    The D4.1 bootstrap status service stays read-only.

Nothing here needs root, a running systemd, Docker or a network. Every evidence
path is a pytest ``tmp_path``; ``systemctl`` is either an injected recorder or
a fake script.
"""

from __future__ import annotations

import ast
import configparser
import fcntl
import hashlib
import http.client
import importlib.util
import os
import re
import shlex
import subprocess
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
RECOVERY_DIR = APPLIANCE / "recovery"
HELPER_PY = RECOVERY_DIR / "retry_convergence.py"
UNIT = RECOVERY_DIR / "nodegarden-appliance-retry-convergence.service"
STATUS_PY = APPLIANCE / "status" / "status.py"
STATUS_LIB = APPLIANCE / "status" / "lib.sh"
CONVERGE_SCRIPT = APPLIANCE / "firstboot" / "nodegarden-appliance-converge"
CONVERGE_SERVICE = APPLIANCE / "firstboot" / "nodegarden-appliance-converge.service"
BOOTSTRAP_DIR = APPLIANCE / "bootstrap"
BOOTSTRAP_UNIT = BOOTSTRAP_DIR / "nodegarden-appliance-bootstrap.service"


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


helper = _load("appliance_retry_convergence", HELPER_PY)
status = _load("appliance_retry_convergence_status_reference", STATUS_PY)
bootstrap_service = _load("appliance_retry_convergence_bootstrap_service", BOOTSTRAP_DIR / "service.py")
bootstrap_evidence = bootstrap_service.evidence

BOOT_A = "11111111-2222-3333-4444-555555555555"
BOOT_B = "99999999-8888-7777-6666-555555555555"
STAMP = "2026-09-22T08:41:07Z"
CONVERGE_UNIT = "nodegarden-appliance-converge.service"
RATIFIED_START = ["start", "--no-block", "--job-mode=fail", "--", CONVERGE_UNIT]


# ── Fixtures ───────────────────────────────────────────────────


def _record(**overrides: str | None) -> str:
    """The one ALLOW-able record by default; ``None`` drops a key."""
    values: dict[str, str | None] = {
        "SCHEMA": status.SCHEMA,
        "STATE": "failed",
        "BOOT_ID": BOOT_A,
        "UPDATED_UTC": STAMP,
        "RETRYABLE": "true",
        "ACTION_REQUIRED": "none",
        "DATA_SAFE": "unknown",
        "SOURCE": "converge",
        "DETAIL": "docker_unavailable",
        "SINCE_UTC": STAMP,
        "REASON": "docker_unavailable",
    }
    values.update(overrides)
    return "".join(f"{k}={v}\n" for k, v in values.items() if v is not None)


def _show(
    *, load: str = "loaded", active: str = "activating", sub: str = "auto-restart",
    result: str = "exit-code", code: int | str = 1,
) -> str:
    return (
        f"LoadState={load}\nActiveState={active}\nSubState={sub}\n"
        f"Result={result}\nExecMainStatus={code}\n"
    )


class Recorder:
    """An injected runner: canned ``show`` output, every argv recorded."""

    def __init__(self, show: str = "", *, show_rc: int = 0, start_rc: int = 0) -> None:
        self.show = show
        self.show_rc = show_rc
        self.start_rc = start_rc
        self.calls: list[list[str]] = []
        self.on_show: Any = None

    def __call__(self, argv: list[str], timeout: float) -> subprocess.CompletedProcess[bytes]:
        self.calls.append(list(argv))
        verb = argv[1]
        if verb == "show":
            if self.on_show is not None:
                self.on_show()
            return subprocess.CompletedProcess(argv, self.show_rc, self.show.encode("ascii"), b"")
        if verb == "start":
            return subprocess.CompletedProcess(argv, self.start_rc, b"", b"")
        raise AssertionError(f"unexpected systemctl verb: {argv}")

    @property
    def starts(self) -> list[list[str]]:
        return [call for call in self.calls if call[1:2] == ["start"]]


class Appliance:
    """A throwaway evidence tree for one helper run."""

    def __init__(self, root: Path) -> None:
        self.root = root
        (root / "run").mkdir()
        (root / "var").mkdir()
        self.volatile = root / "run" / "status"
        self.persistent = root / "var" / "status"
        self.boot_id = root / "boot_id"
        self.boot_id.write_text(BOOT_A + "\n")
        self.systemctl = root / "systemctl"
        self.status_module: Path = STATUS_PY
        # The helper's RuntimeDirectory=. Deliberately NOT created here: the
        # helper must be able to make it itself, root-owned and owner-only.
        self.runtime = root / "recovery-run"

    def sources(self) -> Any:
        return helper.Sources(
            status_module=self.status_module,
            volatile_status=self.volatile,
            boot_id=self.boot_id,
            systemctl=self.systemctl,
            systemctl_timeout=5.0,
            runtime_dir=self.runtime,
        )

    def run(self, recorder: Recorder) -> int:
        return helper.run(self.sources(), recorder)

    # ── the per-boot cooldown, as an earlier run leaves it ──

    @property
    def state(self) -> Path:
        return self.runtime / helper.STATE_NAME

    def cooldown(self) -> dict[str, str]:
        return dict(
            line.split("=", 1) for line in self.state.read_text().splitlines()
        )

    def reserve(self, monotonic_ns: int, boot_id: str = BOOT_A) -> None:
        """Plant a reservation exactly as the helper writes one."""
        # The helper only ever writes a monotonic reading, which is never
        # negative. A negative value here means the test subtracted more time
        # than the host had been up -- malformed state, not an old reservation.
        # Malformed state belongs in plant(); timing tests use frozen_clock.
        assert monotonic_ns >= 0, "not a reservation the helper could write"
        self.runtime.mkdir(mode=0o700, exist_ok=True)
        self.state.write_text(
            f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID={boot_id}\n"
            f"MONOTONIC_NS={monotonic_ns}\n"
        )

    def plant(self, text: str) -> None:
        """Plant limiter state that the helper would never have written."""
        self.runtime.mkdir(mode=0o700, exist_ok=True)
        self.state.write_text(text)


@pytest.fixture
def appliance(tmp_path: Path) -> Appliance:
    return Appliance(tmp_path)


# ── The ratified 23-case authorization matrix ──────────────────
#
# Each case: (volatile record text or None, persistent record text or None,
#             systemctl show output, expected DENY code).
# Only the "allow" case below may ever reach `systemctl start`.

RETRYABLE_SHOW = _show()

MATRIX: dict[str, tuple[str | None, str | None, str, str]] = {
    "failed_retryable_false": (
        _record(RETRYABLE="false"), None, RETRYABLE_SHOW, "status:not_retryable",
    ),
    "ready": (
        _record(STATE="ready", REASON=None, RETRYABLE="false", DETAIL="ready_after_runtime_health"),
        None, RETRYABLE_SHOW, "status:state_not_failed",
    ),
    "preparing": (
        _record(STATE="preparing", REASON=None, DETAIL="fresh_preparation"),
        None, RETRYABLE_SHOW, "status:state_not_failed",
    ),
    "waiting": (
        _record(STATE="waiting", REASON="network_unavailable", DETAIL=None),
        None, RETRYABLE_SHOW, "status:state_not_failed",
    ),
    "starting": (
        _record(STATE="starting", REASON=None, DETAIL="installer_and_health_verification"),
        None, RETRYABLE_SHOW, "status:state_not_failed",
    ),
    "unknown": (
        _record(STATE="unknown", REASON=None, DETAIL=None),
        None, RETRYABLE_SHOW, "status:state_not_failed",
    ),
    "missing_volatile_record": (None, None, RETRYABLE_SHOW, "status:absent"),
    "malformed_volatile_record": (
        _record().replace("STATE=failed\n", "STATE=failed\r\n"), None, RETRYABLE_SHOW,
        "status:malformed_framing",
    ),
    "wrong_boot_id": (
        _record(BOOT_ID="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"), None, RETRYABLE_SHOW,
        "status:boot_id_mismatch",
    ),
    # A valid, retryable record left in /run by a previous boot, beside a
    # current-boot persistent copy that says the same thing. Neither counts.
    "prior_boot_volatile_record": (
        _record(BOOT_ID=BOOT_B), _record(), RETRYABLE_SHOW, "status:boot_id_mismatch",
    ),
    # History says a retryable failure happened this boot; the current tier is
    # silent. History never authorizes.
    "persistent_history_only": (None, _record(), RETRYABLE_SHOW, "status:absent"),
    "storage_readonly": (
        _record(REASON="storage_readonly", RETRYABLE="false", ACTION_REQUIRED="required",
                DETAIL="storage_readonly"),
        None, RETRYABLE_SHOW, "status:not_retryable",
    ),
    "payload_invalid": (
        _record(REASON="payload_invalid", RETRYABLE="false", ACTION_REQUIRED="required",
                DETAIL="payload_invalid"),
        None, RETRYABLE_SHOW, "status:not_retryable",
    ),
    "wrong_source": (
        _record(SOURCE="installer"), None, RETRYABLE_SHOW, "status:source_not_converge",
    ),
    "action_required_contradiction": (
        _record(ACTION_REQUIRED="required"), None, RETRYABLE_SHOW, "status:action_required",
    ),
    "detail_claims_retry_while_retryable_false": (
        _record(RETRYABLE="false", DETAIL="docker_unavailable"), None, RETRYABLE_SHOW,
        "status:not_retryable",
    ),
    "terminal_exit_20": (_record(), None, _show(code=20), "unit:exit_status_terminal"),
    "terminal_exit_21": (_record(), None, _show(code=21), "unit:exit_status_terminal"),
    "terminal_exit_22": (_record(), None, _show(code=22), "unit:exit_status_terminal"),
    "terminal_exit_23": (_record(), None, _show(code=23), "unit:exit_status_terminal"),
    "unit_not_loaded": (
        _record(), None,
        _show(load="not-found", active="inactive", sub="dead", result="success", code=0),
        "unit:not_loaded",
    ),
    "unit_already_running": (
        _record(), None, _show(active="activating", sub="start", result="success", code=0),
        "unit:not_waiting_for_auto_restart",
    ),
    "unit_not_in_auto_restart": (
        _record(), None, _show(active="failed", sub="failed", code=1),
        "unit:not_waiting_for_auto_restart",
    ),
}

ALLOW_CASE = (_record(), None, RETRYABLE_SHOW)


def _prepare(appliance: Appliance, volatile: str | None, persistent: str | None) -> None:
    if volatile is not None:
        appliance.volatile.write_text(volatile)
    if persistent is not None:
        appliance.persistent.write_text(persistent)


def test_the_matrix_has_the_ratified_23_deny_cases():
    assert len(MATRIX) == 23


@pytest.mark.parametrize("case", list(MATRIX))
def test_authorization_matrix_denies(appliance: Appliance, case: str, capsys):
    volatile, persistent, show, code = MATRIX[case]
    _prepare(appliance, volatile, persistent)
    recorder = Recorder(show)

    assert helper.authorize(appliance.sources(), recorder) == helper.Decision(False, code)
    rc = appliance.run(recorder)

    assert rc == helper.EXIT_DENIED
    assert recorder.starts == [], "a DENY reached systemctl start"
    assert all(call[1] == "show" for call in recorder.calls)
    assert f"DENY {code}" in capsys.readouterr().err


def test_authorization_matrix_allows_exactly_the_one_ratified_combination(
    appliance: Appliance, capsys,
):
    volatile, persistent, show = ALLOW_CASE
    _prepare(appliance, volatile, persistent)
    recorder = Recorder(show)

    rc = appliance.run(recorder)

    assert rc == helper.EXIT_STARTED
    assert recorder.calls == [
        [str(appliance.systemctl), *helper.SHOW_ARGS],
        [str(appliance.systemctl), *RATIFIED_START],
    ]
    assert "ALLOW" in capsys.readouterr().err


# ── Beyond the 23: further DENY evidence ───────────────────────

EXTRA_DENY: dict[str, tuple[str | None, str, str]] = {
    "forged_retryable_storage_readonly": (
        _record(REASON="storage_readonly"), RETRYABLE_SHOW, "status:reason_not_allowlisted",
    ),
    "forged_retryable_payload_invalid": (
        _record(REASON="payload_invalid"), RETRYABLE_SHOW, "status:reason_not_allowlisted",
    ),
    "storage_growth_failed": (
        _record(REASON="storage_growth_failed"), RETRYABLE_SHOW, "status:reason_not_allowlisted",
    ),
    "storage_io_failed": (
        _record(REASON="storage_io_failed"), RETRYABLE_SHOW, "status:reason_not_allowlisted",
    ),
    "network_unavailable": (
        _record(REASON="network_unavailable"), RETRYABLE_SHOW, "status:reason_not_allowlisted",
    ),
    "interrupted_initialization": (
        _record(REASON="interrupted_initialization"), RETRYABLE_SHOW,
        "status:reason_not_allowlisted",
    ),
    "action_optional": (
        _record(ACTION_REQUIRED="optional"), RETRYABLE_SHOW, "status:action_required",
    ),
    "source_recovery": (_record(SOURCE="recovery"), RETRYABLE_SHOW, "status:source_not_converge"),
    "source_bootstrap": (_record(SOURCE="bootstrap"), RETRYABLE_SHOW, "status:source_not_converge"),
    "failed_without_reason_is_invalid": (_record(REASON=None), RETRYABLE_SHOW, "status:incoherent"),
    "unknown_key": (_record() + "RETRY=now\n", RETRYABLE_SHOW, "status:unknown_key"),
    "duplicate_retryable": (
        _record() + "RETRYABLE=true\n", RETRYABLE_SHOW, "status:duplicate_key",
    ),
    "retryable_uppercase": (_record(RETRYABLE="TRUE"), RETRYABLE_SHOW, "status:invalid_value"),
    "retryable_padded": (_record(RETRYABLE="true "), RETRYABLE_SHOW, "status:invalid_value"),
    "empty_volatile": ("", RETRYABLE_SHOW, "status:missing_key"),
    "exit_status_zero": (_record(), _show(code=0), "unit:exit_status_zero"),
    "result_start_limit_hit": (
        _record(), _show(active="failed", sub="failed", result="start-limit-hit"),
        "unit:not_waiting_for_auto_restart",
    ),
    "auto_restart_with_other_result": (
        _record(), _show(result="signal"), "unit:result_not_exit_code",
    ),
    "auto_restart_queued": (
        _record(), _show(sub="auto-restart-queued"), "unit:not_waiting_for_auto_restart",
    ),
    "auto_restart_but_inactive": (
        _record(), _show(active="inactive"), "unit:not_waiting_for_auto_restart",
    ),
    "unit_masked": (
        _record(), _show(load="masked", active="inactive", sub="dead", result="success", code=0),
        "unit:not_loaded",
    ),
    "show_missing_property": (
        _record(), "LoadState=loaded\nActiveState=activating\nSubState=auto-restart\nResult=exit-code\n",
        "unit:unavailable",
    ),
    "show_extra_property": (_record(), RETRYABLE_SHOW + "Id=evil.service\n", "unit:unavailable"),
    "show_duplicate_property": (_record(), RETRYABLE_SHOW + "SubState=auto-restart\n", "unit:unavailable"),
    "show_non_numeric_status": (_record(), _show(code="1; reboot"), "unit:unavailable"),
    "show_injected_state": (_record(), _show(sub="auto-restart "), "unit:unavailable"),
    "show_empty": (_record(), "", "unit:unavailable"),
}


@pytest.mark.parametrize("case", list(EXTRA_DENY))
def test_further_deny_cases(appliance: Appliance, case: str):
    volatile, show, code = EXTRA_DENY[case]
    _prepare(appliance, volatile, None)
    recorder = Recorder(show)
    assert helper.authorize(appliance.sources(), recorder) == helper.Decision(False, code)
    assert appliance.run(recorder) == helper.EXIT_DENIED
    assert recorder.starts == []


BOOT_HEX = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


@pytest.mark.parametrize(
    "content",
    ["", "not-a-boot-id\n", BOOT_HEX + "\n\n", BOOT_HEX.upper() + "\n", " " + BOOT_HEX, BOOT_HEX + "\r\n"],
)
def test_an_invalid_live_boot_id_denies(appliance: Appliance, content: str):
    _prepare(appliance, _record(BOOT_ID=BOOT_HEX), None)
    appliance.boot_id.write_text(content)
    recorder = Recorder(RETRYABLE_SHOW)
    assert helper.authorize(appliance.sources(), recorder) == helper.Decision(False, "boot_id:unavailable")
    assert recorder.calls == []


def test_an_unreadable_live_boot_id_denies(appliance: Appliance):
    _prepare(appliance, _record(), None)
    appliance.boot_id.unlink()
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_DENIED
    assert recorder.calls == []


def test_a_symlinked_volatile_record_denies(appliance: Appliance):
    real = appliance.root / "elsewhere"
    real.write_text(_record())
    appliance.volatile.symlink_to(real)
    recorder = Recorder(RETRYABLE_SHOW)
    assert helper.authorize(appliance.sources(), recorder) == helper.Decision(False, "status:symlink")
    assert recorder.starts == []


def test_a_fifo_at_the_volatile_path_denies_without_blocking(appliance: Appliance):
    os.mkfifo(appliance.volatile)
    recorder = Recorder(RETRYABLE_SHOW)
    assert helper.authorize(appliance.sources(), recorder) == helper.Decision(False, "status:not_regular")


def test_a_missing_status_module_denies(appliance: Appliance):
    _prepare(appliance, _record(), None)
    appliance.status_module = appliance.root / "missing" / "status.py"
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_DENIED
    assert recorder.calls == []


@pytest.mark.parametrize("show_rc", [1, 4])
def test_a_failing_systemctl_show_denies(appliance: Appliance, show_rc: int):
    _prepare(appliance, _record(), None)
    recorder = Recorder(RETRYABLE_SHOW, show_rc=show_rc)
    assert appliance.run(recorder) == helper.EXIT_DENIED
    assert recorder.starts == []


def test_a_hung_systemctl_show_denies(appliance: Appliance):
    _prepare(appliance, _record(), None)

    def hung(argv: list[str], timeout: float) -> Any:
        raise subprocess.TimeoutExpired(argv, timeout)

    assert helper.run(appliance.sources(), hung) == helper.EXIT_DENIED


def test_an_unexpected_exception_denies(appliance: Appliance, monkeypatch):
    _prepare(appliance, _record(), None)
    monkeypatch.setattr(helper, "authorize", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    recorder = Recorder(RETRYABLE_SHOW)
    assert helper.run(appliance.sources(), recorder) == helper.EXIT_DENIED
    assert recorder.calls == []


# ── Races ──────────────────────────────────────────────────────


def test_a_record_published_while_the_unit_is_inspected_denies(appliance: Appliance):
    """A worker that runs and republishes between the two status reads must not
    pair its new record with unit state from a different attempt."""
    _prepare(appliance, _record(), None)
    recorder = Recorder(RETRYABLE_SHOW)
    recorder.on_show = lambda: appliance.volatile.write_text(
        _record(UPDATED_UTC="2026-09-22T08:42:07Z")
    )
    assert helper.authorize(appliance.sources(), recorder) == helper.Decision(
        False, "status:changed_during_authorization"
    )
    assert recorder.starts == []


def test_a_record_removed_while_the_unit_is_inspected_denies(appliance: Appliance):
    _prepare(appliance, _record(), None)
    recorder = Recorder(RETRYABLE_SHOW)
    recorder.on_show = appliance.volatile.unlink
    assert helper.run(appliance.sources(), recorder) == helper.EXIT_DENIED
    assert recorder.starts == []


def test_status_is_read_again_after_the_unit_on_every_allow(appliance: Appliance, monkeypatch):
    _prepare(appliance, _record(), None)
    reads: list[str] = []
    real = helper.load_status_module

    def spy(path: Any) -> Any:
        module = real(path)
        original = module.read_record

        def read_record(p: Any) -> Any:
            reads.append("status")
            return original(p)

        module.read_record = read_record
        return module

    monkeypatch.setattr(helper, "load_status_module", spy)
    recorder = Recorder(RETRYABLE_SHOW)
    recorder.on_show = lambda: reads.append("unit")
    assert helper.authorize(appliance.sources(), recorder).allow
    assert reads == ["status", "unit", "status"]


# ── Positive action ────────────────────────────────────────────


def test_allow_issues_exactly_one_ratified_start(appliance: Appliance):
    _prepare(appliance, _record(), None)
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_STARTED
    assert recorder.starts == [[str(appliance.systemctl), *RATIFIED_START]]


@pytest.mark.parametrize("reason", ["docker_unavailable", "service_convergence_failed"])
@pytest.mark.parametrize("code", [1, 2, 19, 24, 255])
def test_every_allowlisted_reason_and_retryable_exit_allows(appliance: Appliance, reason: str, code: int):
    _prepare(appliance, _record(REASON=reason), None)
    recorder = Recorder(_show(code=code))
    assert appliance.run(recorder) == helper.EXIT_STARTED
    assert len(recorder.starts) == 1


@pytest.mark.parametrize("detail", [None, "compose_failed_rc_1", "unexpected_worker_failure"])
def test_detail_is_never_consulted_for_allow(appliance: Appliance, detail: str | None):
    _prepare(appliance, _record(REASON="service_convergence_failed", DETAIL=detail), None)
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_STARTED


def test_a_failed_start_is_reported_not_retried(appliance: Appliance, capsys):
    _prepare(appliance, _record(), None)
    recorder = Recorder(RETRYABLE_SHOW, start_rc=1)
    assert appliance.run(recorder) == helper.EXIT_START_FAILED
    assert len(recorder.starts) == 1
    assert "failed" in capsys.readouterr().err


def test_allow_end_to_end_through_a_fake_systemctl_and_the_production_writer(
    appliance: Appliance, tmp_path: Path,
):
    """The real subprocess path, a record written by the production D4.0 Bash
    writer exactly as the worker's retryable path writes it, and a fake
    ``systemctl`` that logs every argv it is given."""
    publish = subprocess.run(
        [
            "bash", "-c",
            'source "$1"; ng_status_publish "$2" "" STATE=failed "BOOT_ID=$3" '
            'UPDATED_UTC=2026-09-22T08:41:07Z RETRYABLE=true ACTION_REQUIRED=none '
            'DATA_SAFE=unknown SOURCE=converge DETAIL=docker_unavailable '
            'SINCE_UTC=2026-09-22T08:41:07Z REASON=docker_unavailable',
            "publish", str(STATUS_LIB), str(appliance.volatile), BOOT_A,
        ],
        text=True, capture_output=True,
    )
    assert publish.returncode == 0, publish.stderr
    log = tmp_path / "systemctl.log"
    show = tmp_path / "show.out"
    show.write_text(RETRYABLE_SHOW)
    appliance.systemctl.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
        f"[ \"$1\" = show ] && cat {shlex.quote(str(show))}\n"
        "exit 0\n"
    )
    appliance.systemctl.chmod(0o755)

    assert helper.run(appliance.sources()) == helper.EXIT_STARTED
    assert log.read_text().splitlines() == [
        " ".join(helper.SHOW_ARGS),
        " ".join(RATIFIED_START),
    ]


def test_deny_end_to_end_never_invokes_start(appliance: Appliance, tmp_path: Path):
    _prepare(appliance, _record(RETRYABLE="false"), None)
    log = tmp_path / "systemctl.log"
    appliance.systemctl.write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {shlex.quote(str(log))}\nexit 0\n"
    )
    appliance.systemctl.chmod(0o755)
    assert helper.run(appliance.sources()) == helper.EXIT_DENIED
    assert not log.exists()


def test_the_helper_never_writes_status_or_history(appliance: Appliance):
    """An ALLOW writes its cooldown reservation and nothing else, anywhere."""
    _prepare(appliance, _record(), _record())
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in (appliance.volatile, appliance.persistent)}
    listing = {p for p in appliance.root.rglob("*")}
    assert appliance.run(Recorder(RETRYABLE_SHOW)) == helper.EXIT_STARTED
    assert {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in before} == before
    appeared = {p for p in appliance.root.rglob("*")} - listing
    assert appeared <= {
        appliance.runtime, appliance.state, appliance.runtime / helper.LOCK_NAME,
    }, appeared


# ── No arguments, no vocabulary ────────────────────────────────


@pytest.mark.parametrize(
    "argv",
    [
        ["restart"],
        ["reset-failed"],
        ["start"],
        [CONVERGE_UNIT],
        ["docker.service"],
        ["--unit=nodegarden-appliance-converge.service"],
        ["--force"],
        [""],
        ["-c", "import os"],
        ["start", "--", "reboot.target"],
    ],
)
def test_any_argument_is_refused_before_anything_is_read(argv: list[str], monkeypatch, capsys):
    monkeypatch.setattr(helper, "run", lambda *a, **k: pytest.fail("helper ran with arguments"))
    monkeypatch.setattr(helper.os, "open", lambda *a, **k: pytest.fail("helper read with arguments"))
    monkeypatch.setattr(helper.subprocess, "run", lambda *a, **k: pytest.fail("helper ran a command"))
    assert helper.main(["retry_convergence.py", *argv]) == helper.EXIT_USAGE
    assert "takes no arguments" in capsys.readouterr().err


def test_no_arguments_runs_the_fixed_production_sources(monkeypatch):
    seen: list[Any] = []
    monkeypatch.setattr(helper, "run", lambda sources=None, *a: seen.append(sources) or 0)
    assert helper.main(["retry_convergence.py"]) == 0
    assert seen == [None]
    production = helper.Sources()
    assert production.volatile_status is None  # status.VOLATILE_PATH
    assert production.boot_id == "/proc/sys/kernel/random/boot_id"
    assert production.systemctl == "/usr/bin/systemctl"
    assert production.runtime_dir == "/run/nodegarden-appliance-recovery"
    assert Path(production.status_module) == STATUS_PY.resolve()


def test_the_installed_entry_point_refuses_arguments(tmp_path: Path):
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(HELPER_PY), "restart", CONVERGE_UNIT],
        text=True, capture_output=True, cwd=tmp_path, env={"PATH": "/nonexistent"},
    )
    assert result.returncode == helper.EXIT_USAGE
    assert "takes no arguments" in result.stderr
    assert result.stdout == ""


def test_the_command_lines_are_fixed_constants():
    assert list(helper.START_ARGS) == RATIFIED_START
    assert list(helper.SHOW_ARGS) == [
        "show", "--no-pager", "--no-ask-password",
        "--property=LoadState,ActiveState,SubState,Result,ExecMainStatus",
        "--", CONVERGE_UNIT,
    ]
    assert isinstance(helper.START_ARGS, tuple) and isinstance(helper.SHOW_ARGS, tuple)
    assert helper.CONVERGE_UNIT == CONVERGE_UNIT


# ── Static source guarantees ───────────────────────────────────


def _code_strings(tree: ast.AST) -> list[str]:
    """Every string constant that is not a docstring."""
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


HELPER_TREE = ast.parse(HELPER_PY.read_text())


def test_no_restart_reset_failed_or_other_mutating_verb_exists():
    strings = _code_strings(HELPER_TREE)
    for verb in (
        "restart", "try-restart", "reload-or-restart", "reset-failed", "stop", "kill",
        "isolate", "reboot", "poweroff", "halt", "enable", "disable", "mask", "unmask",
        "set-property", "daemon-reload", "edit", "--force", "--job-mode=replace",
        "--job-mode=replace-irreversibly",
    ):
        assert verb not in strings, verb
    assert [s for s in strings if s in ("start", "show")] == ["show", "start"]


def _helper_names() -> set[str]:
    return {
        node.attr if isinstance(node, ast.Attribute) else node.id
        for node in ast.walk(HELPER_TREE)
        if isinstance(node, (ast.Attribute, ast.Name))
    }


def test_no_docker_network_or_code_execution_exists():
    source = HELPER_PY.read_text()
    strings = _code_strings(HELPER_TREE)
    # The one mention is the D4.0 reason code the predicate allowlists.
    assert [s for s in strings if "docker" in s.lower()] == ["docker_unavailable"]
    names = _helper_names()
    for forbidden in (
        "unlink", "remove", "rmdir", "makedirs", "chmod", "chown", "truncate", "replace",
        "system", "popen", "Popen", "execv", "execve", "spawnv", "eval", "exec", "compile",
        "socket", "urlopen", "environ", "getenv", "argv_from_status",
    ):
        assert forbidden not in names, forbidden
    assert "open(" not in re.sub(r"os\.open\(", "", source)
    assert "shell=True" not in source


def test_every_filesystem_mutation_belongs_to_the_limiter():
    """The helper writes. It writes exactly three things -- the limiter
    directory, its lock and its reservation -- from exactly three functions,
    and every creating open is relative to the directory descriptor, never to
    a path the helper composed."""
    owners: dict[str, set[str]] = {}
    for function in [n for n in ast.walk(HELPER_TREE) if isinstance(n, ast.FunctionDef)]:
        for call in ast.walk(function):
            if (
                isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name) and call.func.value.id == "os"
            ):
                owners.setdefault(call.func.attr, set()).add(function.name)
    assert owners.get("mkdir") == {"open_runtime_dir"}
    assert owners.get("write") == {"reserve"}
    assert owners.get("rename") == {"reserve"}

    creating = [
        call for call in ast.walk(HELPER_TREE)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
        and call.func.attr == "open" and "O_CREAT" in ast.unparse(call)
    ]
    assert len(creating) == 2, "only the lock and the reservation are created"
    for call in creating:
        rendered = ast.unparse(call)
        assert "dir_fd=dir_fd" in rendered, rendered
        assert "O_NOFOLLOW" in rendered, rendered
        assert isinstance(call.args[0], ast.Name), rendered
        assert call.args[0].id in {"LOCK_NAME", "STATE_TEMP_NAME"}, rendered
    renames = [
        call for call in ast.walk(HELPER_TREE)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
        and call.func.attr == "rename"
    ]
    assert len(renames) == 1
    rendered = ast.unparse(renames[0])
    assert rendered == (
        "os.rename(STATE_TEMP_NAME, STATE_NAME, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)"
    ), rendered


def test_subprocess_is_called_in_exactly_one_place_with_a_fixed_argv():
    calls = [
        node for node in ast.walk(HELPER_TREE)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr == "run"
        and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess"
    ]
    assert len(calls) == 1
    # Both argv lists are built from the fixed systemctl path and one constant.
    argv_lists = [
        node for node in ast.walk(HELPER_TREE)
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "argv" for t in node.targets
        )
    ]
    rendered = sorted(ast.unparse(node.value) for node in argv_lists)
    assert rendered == [
        "[os.fspath(sources.systemctl), *SHOW_ARGS]",
        "[os.fspath(sources.systemctl), *START_ARGS]",
    ]


def test_sys_argv_is_read_only_by_the_entry_point():
    uses = [
        node for node in ast.walk(HELPER_TREE)
        if isinstance(node, ast.Attribute) and node.attr == "argv"
        and isinstance(node.value, ast.Name) and node.value.id == "sys"
    ]
    assert len(uses) == 1
    guard = HELPER_PY.read_text().rsplit('if __name__ == "__main__":', 1)[1]
    assert guard.strip() == "raise SystemExit(main(sys.argv))"


def test_authorization_never_uses_resolve_persistent_history_or_timestamps():
    names = [
        node.attr if isinstance(node, ast.Attribute) else node.id
        for node in ast.walk(HELPER_TREE)
        if isinstance(node, (ast.Attribute, ast.Name))
    ]
    # `Path(__file__).resolve()` locates status.py and is the one `resolve`.
    assert names.count("resolve") == 1
    resolve_call = next(
        node for node in ast.walk(HELPER_TREE)
        if isinstance(node, ast.Attribute) and node.attr == "resolve"
    )
    assert ast.unparse(resolve_call) == "Path(__file__).resolve"
    for forbidden in (
        "PERSISTENT_PATH", "persistent", "history", "updated_utc", "since_utc",
        "detail", "Collector", "status_document", "evidence",
    ):
        assert not any(forbidden in name for name in names), forbidden


# ── Conformance with the authorities it depends on ─────────────


def test_terminal_exits_match_the_converge_unit_and_the_bootstrap_reader():
    unit = CONVERGE_SERVICE.read_text()
    declared = re.search(r"^RestartPreventExitStatus=(.*)$", unit, re.M)
    assert declared is not None
    assert helper.CONVERGE_TERMINAL_EXITS == {int(v) for v in declared.group(1).split()}
    assert helper.CONVERGE_TERMINAL_EXITS == bootstrap_evidence.CONVERGE_TERMINAL_EXITS
    assert "RestartSec=60s" in unit and "Restart=on-failure" in unit


def test_unit_properties_match_the_bootstrap_reader():
    assert helper.UNIT_PROPERTIES == bootstrap_evidence.CONVERGE_PROPERTIES
    assert helper.CONVERGE_UNIT == bootstrap_evidence.CONVERGE_UNIT


def test_predicate_values_are_d40_vocabulary():
    assert helper.FAILED in status.STATES
    assert helper.RETRYABLE_TRUE in status.BOOLEANS
    assert helper.SOURCE_CONVERGE in status.SOURCES
    assert helper.ACTION_NONE in status.ACTIONS
    assert helper.RETRYABLE_REASONS <= set(status.REASONS)
    assert helper.load_status_module(STATUS_PY).VOLATILE_PATH == "/run/nodegarden-appliance/status"


def _worker_retryable_reasons() -> set[str]:
    source = CONVERGE_SCRIPT.read_text()
    reasons = set(re.findall(r"retryable_failure ([a-z_]+) ", source))
    reasons.discard("local")  # the function's own definition line, if matched
    return reasons


def test_the_allowlist_is_exactly_what_the_worker_can_publish_as_retryable():
    source = CONVERGE_SCRIPT.read_text()
    # Every retryable publication path, and nothing else, uses RETRYABLE=true
    # with ACTION_REQUIRED=none.
    assert 'finalize_nominal 1 failed "$reason" true none "$detail"' in source
    assert "publish_status failed service_convergence_failed true none unexpected_worker_failure" in source
    reachable = _worker_retryable_reasons() | {"service_convergence_failed"}
    assert reachable == helper.RETRYABLE_REASONS
    # Terminal failures publish RETRYABLE=false, ACTION_REQUIRED=required.
    assert 'finalize_nominal "$code" failed "$reason" false required "$detail"' in source


def test_the_helper_parses_the_same_records_the_production_parser_accepts():
    for case, (volatile, _, _, _) in MATRIX.items():
        if volatile is None:
            continue
        try:
            status.parse(volatile)
        except status.StatusError as exc:
            assert case == "malformed_volatile_record", (case, exc.code)


# ── The dedicated unit ─────────────────────────────────────────


def _directives(path: Path) -> list[str]:
    return [
        line.strip() for line in path.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith(("#", ";"))
    ]


def _unit_config() -> configparser.ConfigParser:
    parser = configparser.ConfigParser(strict=True, interpolation=None)
    parser.optionxform = str  # type: ignore[assignment]
    parser.read_string(UNIT.read_text())
    return parser


def test_unit_is_a_static_fixed_oneshot():
    unit = _unit_config()
    assert unit.sections() == ["Unit", "Service"], "no [Install]: never enabled"
    service = unit["Service"]
    assert service["Type"] == "oneshot"
    assert service["ExecStart"] == (
        "/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/recovery/retry_convergence.py"
    )
    assert service["Restart"] == "no"
    assert service["StandardInput"] == "null"
    directives = _directives(UNIT)
    assert [d for d in directives if d.startswith("Exec")] == [f"ExecStart={service['ExecStart']}"]
    for forbidden in (
        "User=", "Group=", "DynamicUser=", "RemainAfterExit=", "OnFailure=", "OnSuccess=",
        "Requires=", "Wants=", "BindsTo=", "PartOf=", "Upholds=", "WantedBy=", "RequiredBy=",
        "Alias=", "Also=", "RefuseManualStart=",
    ):
        assert not any(d.startswith(forbidden) for d in directives), forbidden


def test_unit_has_no_systemd_start_limiter_of_its_own():
    """D4.3.0 recommended StartLimitIntervalSec=60 / StartLimitBurst=1 here and
    the D4.3.1 source review disqualified it: on systemd 257.13 a SUCCESSFUL
    static oneshot is garbage-collected and loses its start counter, so it held
    only on the DENY path, and it would let denied requests delay a later
    legitimate retry. The limiter is the helper's own per-boot cooldown; the
    unit turns systemd's off so nothing can refuse a start behind its back."""
    unit = _unit_config()
    assert unit["Unit"]["StartLimitIntervalSec"] == "0"
    directives = _directives(UNIT)
    assert [d for d in directives if d.startswith("StartLimit")] == [
        "StartLimitIntervalSec=0",
    ]
    assert "StartLimitBurst" not in UNIT.read_text().replace(
        "StartLimitIntervalSec=60 / StartLimitBurst=1", ""
    ), "StartLimitBurst may survive only in the comment explaining its removal"
    assert not any(d.startswith("StartLimitAction") for d in directives)
    assert not any("reset-failed" in d for d in directives)
    # The historical finding is documented, not hidden.
    assert "garbage-collected" in UNIT.read_text()


def test_unit_owns_the_per_boot_limiter_runtime_directory():
    """The cooldown state must survive a successful exit, the unit going
    inactive, unit garbage collection and daemon-reload, and must NOT survive
    a reboot. RuntimeDirectoryPreserve=yes plus /run being tmpfs is exactly
    that, and the mode keeps the directory root-only."""
    service = _unit_config()["Service"]
    assert service["RuntimeDirectory"] == "nodegarden-appliance-recovery"
    assert service["RuntimeDirectoryMode"] == "0700"
    assert service["RuntimeDirectoryPreserve"] == "yes"
    # The unit's directory and the helper's constant are the same place.
    assert helper.RUNTIME_DIR == "/run/" + service["RuntimeDirectory"]
    # One runtime directory, and no persistent one of any kind.
    directives = _directives(UNIT)
    assert [d for d in directives if d.startswith("RuntimeDirectory")] == [
        "RuntimeDirectory=nodegarden-appliance-recovery",
        "RuntimeDirectoryMode=0700",
        "RuntimeDirectoryPreserve=yes",
    ]
    for forbidden in ("StateDirectory", "CacheDirectory", "LogsDirectory",
                      "ConfigurationDirectory"):
        assert not any(d.startswith(forbidden) for d in directives), forbidden


def test_unit_hardening():
    service = _unit_config()["Service"]
    expected = {
        "NoNewPrivileges": "yes",
        "CapabilityBoundingSet": "",
        "AmbientCapabilities": "",
        "ProtectSystem": "strict",
        "ProtectHome": "yes",
        "PrivateTmp": "yes",
        "PrivateDevices": "yes",
        "PrivateNetwork": "yes",
        "RestrictAddressFamilies": "AF_UNIX",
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
        "UMask": "0077",
    }
    for key, value in expected.items():
        assert service.get(key) == value, key
    text = "\n".join(_directives(UNIT))
    for forbidden in (
        "ReadWritePaths", "BindPaths", "docker", "SupplementaryGroups",
        "network-online.target", "ProcSubset=pid", "ReadOnlyPaths", "InaccessiblePaths",
    ):
        assert forbidden not in text, forbidden


def test_unit_never_touches_convergence_directives():
    text = _directives(UNIT)
    assert not any("nodegarden-appliance-converge" in d for d in text)
    assert not any(d.startswith(("Before=", "After=", "Conflicts=")) for d in text)


def test_unit_is_not_a_status_writer_by_the_qualifier_scan(tmp_path: Path):
    text = UNIT.read_text()
    assert "/usr/lib/nodegarden-appliance/status/lib.sh" not in text
    assert "ng_status_" not in text
    assert "/usr/lib/nodegarden-appliance/runtime/nodegarden-appliance-converge" not in text


def test_unit_parses_with_systemd_analyze(tmp_path: Path):
    unit = tmp_path / UNIT.name
    unit.write_text(
        UNIT.read_text().replace(
            "/usr/lib/nodegarden-appliance/recovery/retry_convergence.py", str(HELPER_PY)
        )
    )
    result = subprocess.run(
        ["systemd-analyze", "verify", "--man=no", str(unit)],
        text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stderr


# ── The per-boot manual-retry cooldown ─────────────────────────
#
# The ratified D4.3.1 limiter: at most one DISPATCHED manual retry per 60 s per
# boot, timed on the monotonic clock, from state that exists only under /run,
# reserved before the action and never rolled back. It is not a retry
# scheduler: automatic convergence retry is nodegarden-appliance-converge's
# own and is untouched by everything here.

COOLDOWN_NS = 60 * 1_000_000_000


def _authorized(appliance: Appliance) -> None:
    _prepare(appliance, _record(), None)


def test_a_first_authorized_manual_retry_is_dispatched(appliance: Appliance, capsys):
    """(1) Nothing has been reserved this boot, so the action goes through."""
    _authorized(appliance)
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_STARTED
    assert recorder.starts == [[str(appliance.systemctl), *RATIFIED_START]]
    assert "ALLOW" in capsys.readouterr().err


def test_a_dispatched_retry_reserves_the_current_boot_cooldown(appliance: Appliance):
    """(2) And the reservation is exactly what the contract says it is."""
    _authorized(appliance)
    before = time.monotonic_ns()
    assert appliance.run(Recorder(RETRYABLE_SHOW)) == helper.EXIT_STARTED
    after = time.monotonic_ns()

    state = appliance.cooldown()
    assert list(state) == ["SCHEMA", "BOOT_ID", "MONOTONIC_NS"]
    assert state["SCHEMA"] == helper.STATE_SCHEMA
    assert state["BOOT_ID"] == BOOT_A, "the live boot id, not the record's"
    assert before <= int(state["MONOTONIC_NS"]) <= after, "a monotonic reading"
    # Nothing wall-clock, nothing from the status record, in the reservation.
    assert "UTC" not in appliance.state.read_text()
    assert STAMP not in appliance.state.read_text()
    assert appliance.runtime.stat().st_mode & 0o777 == 0o700
    assert appliance.state.stat().st_mode & 0o777 == 0o600


def test_a_second_authorized_retry_inside_the_window_is_rate_limited(
    appliance: Appliance, capsys,
):
    """(3) Fully authorized again -- and it must not reach convergence."""
    _authorized(appliance)
    assert appliance.run(Recorder(RETRYABLE_SHOW)) == helper.EXIT_STARTED
    reserved = appliance.state.read_bytes()
    capsys.readouterr()

    second = Recorder(RETRYABLE_SHOW)
    assert helper.authorize(appliance.sources(), Recorder(RETRYABLE_SHOW)).allow, \
        "the predicate still says ALLOW; only the cooldown stops it"
    assert appliance.run(second) == helper.EXIT_RATE_LIMITED
    assert second.starts == [], "a rate-limited request reached systemctl start"
    assert helper.CODE_COOLDOWN_ACTIVE in capsys.readouterr().err
    assert appliance.state.read_bytes() == reserved, "the window was extended"


# Window-boundary tests read the helper's monotonic clock from here, not the
# host's. A real reading is the host's uptime: on a freshly booted CI runner,
# "now minus an hour" is negative, which the helper rightly refuses as
# malformed state. Frozen, the boundaries are also exact rather than "at least
# this much, plus however long the test took".
FROZEN_NOW_NS = 7 * 24 * 3600 * 10**9


@pytest.fixture
def frozen_clock(monkeypatch) -> int:
    # The helper's only clock is time.monotonic_ns (asserted statically by
    # test_no_wall_clock_source_is_referenced), so this replaces all of it.
    monkeypatch.setattr(helper, "time", types.SimpleNamespace(monotonic_ns=lambda: FROZEN_NOW_NS))
    return FROZEN_NOW_NS


@pytest.mark.parametrize(
    "elapsed_ns", [COOLDOWN_NS, COOLDOWN_NS + 1, COOLDOWN_NS + 10**9, 3600 * 10**9],
)
def test_an_authorized_retry_after_the_window_is_dispatched(
    appliance: Appliance, frozen_clock: int, elapsed_ns: int,
):
    """(4) At the boundary and beyond, without any reset-failed."""
    _authorized(appliance)
    appliance.reserve(frozen_clock - elapsed_ns)
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_STARTED
    assert recorder.starts == [[str(appliance.systemctl), *RATIFIED_START]]
    assert int(appliance.cooldown()["MONOTONIC_NS"]) == frozen_clock, "a fresh reservation"


@pytest.mark.parametrize("elapsed_ns", [COOLDOWN_NS - 1, COOLDOWN_NS - 500_000_000, 0])
def test_just_inside_the_window_is_still_rate_limited(
    appliance: Appliance, frozen_clock: int, elapsed_ns: int,
):
    _authorized(appliance)
    appliance.reserve(frozen_clock - elapsed_ns)
    reserved = appliance.state.read_bytes()
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_RATE_LIMITED
    assert recorder.starts == []
    assert appliance.state.read_bytes() == reserved


def test_a_reservation_older_than_the_boot_is_malformed_not_expired(
    appliance: Appliance, monkeypatch, capsys,
):
    """CI regression: an hour-old reservation on a host up for only 30 minutes
    is a negative monotonic reading. That is impossible state, refused as
    malformed -- never treated as a long-expired window and acted on."""
    uptime_ns = 1800 * 10**9
    monkeypatch.setattr(helper, "time", types.SimpleNamespace(monotonic_ns=lambda: uptime_ns))
    _authorized(appliance)
    with pytest.raises(AssertionError, match="not a reservation the helper could write"):
        appliance.reserve(uptime_ns - 3600 * 10**9)
    appliance.plant(
        f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID={BOOT_A}\n"
        f"MONOTONIC_NS={uptime_ns - 3600 * 10**9}\n"
    )
    planted = appliance.state.read_bytes()
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_DENIED
    assert recorder.starts == []
    assert "ratelimit:state_malformed" in capsys.readouterr().err
    assert appliance.state.read_bytes() == planted


@pytest.mark.parametrize("case", list(MATRIX))
def test_a_denied_request_never_creates_cooldown_state(appliance: Appliance, case: str):
    """(5) All 23 ratified denials: the limiter is never even opened."""
    volatile, persistent, show, _ = MATRIX[case]
    _prepare(appliance, volatile, persistent)
    assert appliance.run(Recorder(show)) == helper.EXIT_DENIED
    assert not appliance.runtime.exists(), "a DENY created limiter state"


def test_a_denied_request_never_touches_an_existing_reservation(appliance: Appliance):
    """(6) A denial neither consumes nor extends a live cooldown."""
    _authorized(appliance)
    assert appliance.run(Recorder(RETRYABLE_SHOW)) == helper.EXIT_STARTED
    reserved = appliance.state.read_bytes()
    stamp = appliance.state.stat().st_mtime_ns

    # Authorization now fails, well inside the window.
    appliance.volatile.write_text(_record(RETRYABLE="false"))
    denied = Recorder(RETRYABLE_SHOW)
    assert appliance.run(denied) == helper.EXIT_DENIED
    assert denied.starts == []
    assert appliance.state.read_bytes() == reserved
    assert appliance.state.stat().st_mtime_ns == stamp

    # And the window it left alone still runs from the original dispatch.
    appliance.volatile.write_text(_record())
    again = Recorder(RETRYABLE_SHOW)
    assert appliance.run(again) == helper.EXIT_RATE_LIMITED
    assert again.starts == []


def test_a_reservation_from_another_boot_does_not_limit_this_one(appliance: Appliance):
    """(7) /run is tmpfs so this should be unreachable; if it ever happens the
    stale reservation is replaced, not obeyed."""
    _authorized(appliance)
    appliance.reserve(time.monotonic_ns(), boot_id=BOOT_B)
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_STARTED
    assert len(recorder.starts) == 1
    assert appliance.cooldown()["BOOT_ID"] == BOOT_A


# ── A cooldown BOOT_ID is the production BOOT_ID, or it is nothing ──
#
# "Belongs to another boot" and "is not a boot id at all" are two different
# facts and must not collapse into one. Only the first may replace the
# reservation and act; the second is malformed limiter state, which DENIES.
# The single authority for which is which is the production
# ``status.valid_field("BOOT_ID", ...)`` -- never a second copy of the shape.

def _cooldown_text(boot_id: str, monotonic_ns: int = 1) -> str:
    """Limiter state that is well-formed in every respect but its BOOT_ID."""
    return (
        f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID={boot_id}\n"
        f"MONOTONIC_NS={monotonic_ns}\n"
    )


NONCANONICAL_BOOT_IDS = {
    "not_a_boot_id": "not-a-boot-id",
    # BOOT_A and BOOT_B are all-digit, so an uppercase case needs hex letters
    # to be an uppercase case at all.
    "uppercase_canonical": BOOT_HEX.upper(),
    "mixed_case_canonical": BOOT_HEX[:18] + BOOT_HEX[18:].upper(),
    "malformed_dashed_shape": "1111111-22222-3333-4444-555555555555",
    "too_few_groups": "11111111-2222-3333-555555555555",
    "undashed_hex": BOOT_B.replace("-", ""),
    "non_hex_digits": "gggggggg-2222-3333-4444-555555555555",
    "canonical_with_suffix": BOOT_B + "0",
    "canonical_with_space": BOOT_B + " ",
    "braced_uuid": "{" + BOOT_B + "}",
}


def test_a_canonical_boot_id_from_another_boot_parses_and_is_stale():
    """(7a) The one case that may proceed: a real boot id, not this boot's."""
    assert status.valid_field("BOOT_ID", BOOT_B)
    parsed = helper.parse_cooldown(_cooldown_text(BOOT_B), status)
    assert parsed == helper.Cooldown(boot_id=BOOT_B, monotonic_ns=1)
    assert helper.cooldown_decision(parsed, BOOT_A, 10**12) == helper.Decision(
        True, "ratelimit:stale_boot",
    )


@pytest.mark.parametrize("case", list(NONCANONICAL_BOOT_IDS))
def test_a_noncanonical_cooldown_boot_id_does_not_parse_at_all(case: str):
    """(7b) Noncanonical never reaches ``cooldown_decision``, so it can never
    be mistaken there for another boot's reservation."""
    value = NONCANONICAL_BOOT_IDS[case]
    assert not status.valid_field("BOOT_ID", value)
    assert helper.parse_cooldown(_cooldown_text(value), status) is None


def test_the_cooldown_boot_id_authority_is_the_production_status_module(monkeypatch):
    """(7c) Not an equivalent local check that could drift: the helper asks
    ``status.valid_field`` by that name, for that key, and honours the answer."""
    asked: list[tuple[str, str]] = []

    class Spy:
        def valid_field(self, key: str, value: str) -> bool:
            asked.append((key, value))
            return status.valid_field(key, value)

    assert helper.parse_cooldown(_cooldown_text(BOOT_B), Spy()) is not None
    assert asked == [("BOOT_ID", BOOT_B)]

    asked.clear()

    class Refuses:
        def valid_field(self, key: str, value: str) -> bool:
            asked.append((key, value))
            return False

    assert helper.parse_cooldown(_cooldown_text(BOOT_A), Refuses()) is None
    assert asked == [("BOOT_ID", BOOT_A)]


def test_the_helper_carries_no_boot_id_shape_of_its_own():
    """(7d) One definition of the field, in status.py. The helper has no regex
    module, and no string of its own that could be a boot-id pattern."""
    imported = {
        name.name.split(".")[0]
        for node in ast.walk(HELPER_TREE)
        if isinstance(node, ast.Import) for name in node.names
    } | {
        node.module.split(".")[0]
        for node in ast.walk(HELPER_TREE)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert "re" not in imported
    suspicious = [
        text for text in _code_strings(HELPER_TREE)
        if "0-9a-f" in text or re.search(r"\{\d+\}-", text)
    ]
    assert suspicious == []


@pytest.mark.parametrize("case", list(NONCANONICAL_BOOT_IDS))
def test_a_noncanonical_cooldown_boot_id_denies_end_to_end(
    appliance: Appliance, case: str, capsys,
):
    """(7e) A fully authorized request whose only defect is a noncanonical
    cooldown BOOT_ID: malformed limiter state, DENY, and the reservation is
    left exactly as found rather than replaced by a fresh one."""
    _authorized(appliance)
    appliance.plant(_cooldown_text(NONCANONICAL_BOOT_IDS[case], time.monotonic_ns()))
    planted = appliance.state.read_bytes()
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_DENIED
    assert recorder.starts == []
    assert "ratelimit:state_malformed" in capsys.readouterr().err
    assert appliance.state.read_bytes() == planted


def test_a_noncanonical_cooldown_boot_id_never_reaches_systemctl(
    appliance: Appliance, tmp_path: Path,
):
    """(7f) The invariant that matters, through a real executable: with an
    otherwise fully authorized request, ``systemctl`` is never run at all."""
    _authorized(appliance)
    appliance.plant(_cooldown_text("not-a-boot-id", time.monotonic_ns()))
    log = tmp_path / "systemctl.log"
    appliance.systemctl.write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
        f"if [ \"$1\" = show ]; then printf '%s' {shlex.quote(RETRYABLE_SHOW)}; fi\n"
        "exit 0\n"
    )
    appliance.systemctl.chmod(0o755)
    assert helper.run(appliance.sources()) == helper.EXIT_DENIED
    # The predicate legitimately runs `show`; `start` must not appear.
    invocations = log.read_text().splitlines() if log.exists() else []
    assert [line for line in invocations if line.startswith("start")] == []


MALFORMED_STATE = {
    "empty": "",
    "no_trailing_newline": f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID={BOOT_A}\nMONOTONIC_NS=1",
    "unknown_schema": f"SCHEMA=something-else\nBOOT_ID={BOOT_A}\nMONOTONIC_NS=1\n",
    "missing_schema": f"BOOT_ID={BOOT_A}\nMONOTONIC_NS=1\n",
    "missing_boot_id": f"SCHEMA={helper.STATE_SCHEMA}\nMONOTONIC_NS=1\n",
    "missing_monotonic": f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID={BOOT_A}\n",
    "reordered": f"BOOT_ID={BOOT_A}\nSCHEMA={helper.STATE_SCHEMA}\nMONOTONIC_NS=1\n",
    "extra_line": (
        f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID={BOOT_A}\nMONOTONIC_NS=1\nEXTRA=1\n"
    ),
    "empty_boot_id": f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID=\nMONOTONIC_NS=1\n",
    "boot_id_not_a_boot_id": f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID=not-a-boot-id\nMONOTONIC_NS=1\n",
    "boot_id_uppercase": f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID={BOOT_HEX.upper()}\nMONOTONIC_NS=1\n",
    "monotonic_not_a_number": (
        f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID={BOOT_A}\nMONOTONIC_NS=soon\n"
    ),
    "monotonic_negative": (
        f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID={BOOT_A}\nMONOTONIC_NS=-1\n"
    ),
    "monotonic_empty": f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID={BOOT_A}\nMONOTONIC_NS=\n",
    "monotonic_absurdly_long": (
        f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID={BOOT_A}\nMONOTONIC_NS={'9' * 21}\n"
    ),
    "not_ascii": f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID=é\nMONOTONIC_NS=1\n",
    "oversized": f"SCHEMA={helper.STATE_SCHEMA}\nBOOT_ID={'a' * 300}\nMONOTONIC_NS=1\n",
    "a_status_record_instead": _record(),
}


@pytest.mark.parametrize("case", list(MALFORMED_STATE))
def test_malformed_limiter_state_fails_closed(appliance: Appliance, case: str, capsys):
    """(8) Ambiguous limiter state never manufactures a recovery action, and is
    never quietly replaced by a fresh reservation either."""
    _authorized(appliance)
    appliance.plant(MALFORMED_STATE[case])
    planted = appliance.state.read_bytes()
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_DENIED
    assert recorder.starts == []
    assert "ratelimit:state_malformed" in capsys.readouterr().err
    assert appliance.state.read_bytes() == planted


def test_a_reservation_in_the_future_fails_closed(appliance: Appliance, capsys):
    """(9) One monotonic clock, one boot: a future reading is impossible, so it
    is evidence that something is wrong -- not a reason to act."""
    _authorized(appliance)
    appliance.reserve(time.monotonic_ns() + 5 * 10**9)
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_DENIED
    assert recorder.starts == []
    assert "ratelimit:state_in_the_future" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["retry"], ["--now"], [helper.RUNTIME_DIR], [""]])
def test_arguments_are_refused_before_the_limiter_exists(
    argv: list[str], monkeypatch, tmp_path: Path,
):
    """(10) Refusal still happens before anything is read, opened or created."""
    monkeypatch.setattr(helper, "run", lambda *a, **k: pytest.fail("helper ran"))
    monkeypatch.setattr(helper, "dispatch", lambda *a, **k: pytest.fail("helper acted"))
    monkeypatch.setattr(helper.os, "mkdir", lambda *a, **k: pytest.fail("helper wrote"))
    assert helper.main(["retry_convergence.py", *argv]) == helper.EXIT_USAGE
    assert not Path(helper.RUNTIME_DIR).exists() or Path(helper.RUNTIME_DIR).is_dir()


def test_a_start_that_fails_after_the_reservation_keeps_it(appliance: Appliance, capsys):
    """(11) Conservative: the reservation is never rolled back. It may defer
    another manual attempt for up to 60 s; automatic retry is unaffected."""
    _authorized(appliance)
    failing = Recorder(RETRYABLE_SHOW, start_rc=1)
    assert appliance.run(failing) == helper.EXIT_START_FAILED
    assert len(failing.starts) == 1
    assert appliance.state.exists(), "the reservation was rolled back"
    reserved = appliance.state.read_bytes()
    assert "cooldown reservation is kept" in capsys.readouterr().err

    immediate = Recorder(RETRYABLE_SHOW)
    assert appliance.run(immediate) == helper.EXIT_RATE_LIMITED
    assert immediate.starts == []
    assert appliance.state.read_bytes() == reserved


def test_no_wall_clock_source_is_referenced():
    """(12a) The decision is monotonic. Statically, there is nothing else it
    could be reading."""
    used = {
        node.attr for node in ast.walk(HELPER_TREE)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name) and node.value.id == "time"
    }
    assert used == {"monotonic_ns"}
    names = _helper_names()
    for forbidden in (
        "time_ns", "gmtime", "localtime", "strftime", "strptime", "datetime",
        "utcnow", "now", "today", "clock_gettime", "CLOCK_REALTIME", "timezone",
        "st_mtime", "st_mtime_ns", "st_ctime", "st_atime", "utime",
    ):
        assert forbidden not in names, forbidden
    assert "import datetime" not in HELPER_PY.read_text()
    for value in _code_strings(HELPER_TREE):
        assert "UTC" not in value, value


def test_file_timestamps_are_not_the_cooldown_authority(appliance: Appliance):
    """(12b) And dynamically: an ancient mtime does not release the window."""
    _authorized(appliance)
    assert appliance.run(Recorder(RETRYABLE_SHOW)) == helper.EXIT_STARTED
    os.utime(appliance.state, (0, 0))  # 1970, by every wall clock there is
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_RATE_LIMITED
    assert recorder.starts == []


def test_the_limiter_lives_only_under_run():
    """(13) One directory, under /run, and three bare names inside it."""
    assert helper.RUNTIME_DIR == "/run/nodegarden-appliance-recovery"
    assert helper.Sources().runtime_dir == helper.RUNTIME_DIR
    for name in (helper.STATE_NAME, helper.STATE_TEMP_NAME, helper.LOCK_NAME):
        assert "/" not in name and ".." not in name and not name.startswith(".")
    assert len({helper.STATE_NAME, helper.STATE_TEMP_NAME, helper.LOCK_NAME}) == 3
    absolute = sorted({s for s in _code_strings(HELPER_TREE) if s.startswith("/")})
    assert absolute == [
        "/",                                   # the subprocess cwd
        "/proc/sys/kernel/random/boot_id",
        "/run/nodegarden-appliance-recovery",  # the whole limiter
        "/usr/bin/systemctl",
        "/usr/bin:/bin",                       # the subprocess PATH
    ], absolute
    for persistent_root in ("/var", "/etc", "/home", "/usr/lib/nodegarden", "/boot"):
        assert not any(
            s.startswith(persistent_root) for s in _code_strings(HELPER_TREE)
        ), persistent_root


def test_an_allow_writes_nothing_outside_the_limiter_directory(appliance: Appliance):
    """(14) No persistent path is written -- nor any volatile one but its own."""
    _prepare(appliance, _record(), _record())
    outside = {p: p.stat().st_mtime_ns for p in appliance.root.rglob("*")}
    assert appliance.run(Recorder(RETRYABLE_SHOW)) == helper.EXIT_STARTED
    for path, stamp in outside.items():
        assert path.stat().st_mtime_ns == stamp, path
    created = {p for p in appliance.root.rglob("*")} - set(outside)
    assert all(p == appliance.runtime or p.parent == appliance.runtime for p in created)
    # The temporary file the atomic reservation goes through is not left behind.
    assert not (appliance.runtime / helper.STATE_TEMP_NAME).exists()
    assert sorted(p.name for p in appliance.runtime.iterdir()) == [
        helper.LOCK_NAME, helper.STATE_NAME,
    ]


def test_a_held_limiter_lock_rate_limits_without_starting(appliance: Appliance, capsys):
    """(15a) The lock, not the reservation, is what excludes the second
    dispatcher: here there is no reservation at all yet."""
    _authorized(appliance)
    appliance.runtime.mkdir(mode=0o700)
    held = os.open(
        appliance.runtime / helper.LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o600
    )
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        recorder = Recorder(RETRYABLE_SHOW)
        assert appliance.run(recorder) == helper.EXIT_RATE_LIMITED
        assert recorder.starts == []
        assert not appliance.state.exists()
        assert helper.CODE_CONCURRENT_REQUEST in capsys.readouterr().err
    finally:
        os.close(held)
    # Once it is released, the same request goes through.
    assert appliance.run(Recorder(RETRYABLE_SHOW)) == helper.EXIT_STARTED


def test_a_second_dispatcher_inside_the_lock_cannot_also_start(
    appliance: Appliance, monkeypatch,
):
    """(15b) A whole second helper run, released while the first holds the lock
    and before it has reserved anything."""
    _authorized(appliance)
    real = helper.read_cooldown
    entered: list[bool] = []
    nested: list[tuple[int, list[list[str]]]] = []

    def once(dir_fd: int, status_module: Any) -> Any:
        if not entered:
            entered.append(True)
            inner = Recorder(RETRYABLE_SHOW)
            nested.append((helper.run(appliance.sources(), inner), inner.starts))
        return real(dir_fd, status_module)

    monkeypatch.setattr(helper, "read_cooldown", once)
    outer = Recorder(RETRYABLE_SHOW)
    assert appliance.run(outer) == helper.EXIT_STARTED
    assert nested == [(helper.EXIT_RATE_LIMITED, [])]
    assert len(outer.starts) == 1
    assert appliance.cooldown()["BOOT_ID"] == BOOT_A


def test_concurrent_authorized_helpers_dispatch_at_most_one(
    appliance: Appliance, tmp_path: Path,
):
    """(15c) Eight real processes, all fully authorized, released together by
    one file. Exactly one may reach the convergence start."""
    _authorized(appliance)
    log = tmp_path / "systemctl.log"
    show = tmp_path / "show.out"
    show.write_text(RETRYABLE_SHOW)
    appliance.systemctl.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
        f"[ \"$1\" = show ] && cat {shlex.quote(str(show))}\n"
        "exit 0\n"
    )
    appliance.systemctl.chmod(0o755)

    go = tmp_path / "go"
    driver = tmp_path / "driver.py"
    driver.write_text(
        "import importlib.util, os, sys, time\n"
        "spec = importlib.util.spec_from_file_location('h', {helper!r})\n"
        "h = importlib.util.module_from_spec(spec)\n"
        # Registered before exec_module: @dataclass resolves annotations
        # through sys.modules[cls.__module__], exactly as the helper's own
        # loader does for status.py.
        "sys.modules['h'] = h\n"
        "spec.loader.exec_module(h)\n"
        "while not os.path.exists({go!r}):\n"
        "    time.sleep(0.002)\n"
        "sys.exit(h.run(h.Sources(status_module={status!r}, volatile_status={volatile!r},\n"
        "                         boot_id={boot!r}, systemctl={systemctl!r},\n"
        "                         runtime_dir={runtime!r})))\n".format(
            helper=str(HELPER_PY), go=str(go), status=str(STATUS_PY),
            volatile=str(appliance.volatile), boot=str(appliance.boot_id),
            systemctl=str(appliance.systemctl), runtime=str(appliance.runtime),
        )
    )
    running = [
        subprocess.Popen([sys.executable, "-I", "-B", str(driver)]) for _ in range(8)
    ]
    try:
        go.write_text("")
        codes = [process.wait(timeout=120) for process in running]
    finally:
        for process in running:
            if process.poll() is None:
                process.kill()

    starts = [line for line in log.read_text().splitlines() if line.startswith("start ")]
    assert len(starts) == 1, starts
    assert starts[0] == " ".join(RATIFIED_START)
    assert codes.count(helper.EXIT_STARTED) == 1, codes
    assert set(codes) <= {helper.EXIT_STARTED, helper.EXIT_RATE_LIMITED}, codes
    assert appliance.cooldown()["BOOT_ID"] == BOOT_A


def test_a_rate_limited_run_mutates_nothing(appliance: Appliance):
    """(16) Not the volatile record, not the persistent tier, not the
    reservation, not the convergence unit."""
    _prepare(appliance, _record(), _record())
    assert appliance.run(Recorder(RETRYABLE_SHOW)) == helper.EXIT_STARTED
    guarded = {
        path: path.read_bytes() for path in (
            appliance.volatile, appliance.persistent, appliance.state,
            CONVERGE_SERVICE, CONVERGE_SCRIPT,
        )
    }
    listing = {p for p in appliance.root.rglob("*")}
    limited = Recorder(RETRYABLE_SHOW)
    assert appliance.run(limited) == helper.EXIT_RATE_LIMITED
    assert limited.starts == []
    assert {path: path.read_bytes() for path in guarded} == guarded
    assert {p for p in appliance.root.rglob("*")} == listing


def test_automatic_convergence_retry_is_untouched():
    """(17) Automatic retry stays the convergence unit's, exactly as D4.2 left
    it, and nothing in D4.3.1 configures, extends or references it."""
    converge = _directives(CONVERGE_SERVICE)
    assert "Restart=on-failure" in converge
    assert "RestartSec=60s" in converge
    assert "RestartPreventExitStatus=20 21 22 23" in converge
    assert not any(d.startswith("StartLimit") for d in converge)
    assert not any(d.startswith("RuntimeDirectory") for d in converge)
    assert not any("retry-convergence" in d for d in converge)
    assert not any("recovery" in d for d in converge)

    unit = _directives(UNIT)
    assert [d for d in unit if d.startswith("Restart")] == ["Restart=no"]
    assert [d for d in unit if d.startswith("StartLimit")] == ["StartLimitIntervalSec=0"]
    assert not any("nodegarden-appliance-converge" in d for d in unit)
    for value in _code_strings(HELPER_TREE):
        assert "Restart" not in value and "StartLimit" not in value, value


def test_the_bootstrap_service_cannot_reach_the_limiter():
    """(20) The D4.1 read-only boundary covers the new state too."""
    for source in ("evidence.py", "service.py"):
        text = (BOOTSTRAP_DIR / source).read_text()
        assert "nodegarden-appliance-recovery" not in text, source
        assert "cooldown" not in text.lower(), source
        assert "flock" not in text and "monotonic" not in text, source
    directives = _directives(BOOTSTRAP_UNIT)
    assert not any(d.startswith("RuntimeDirectory") for d in directives)
    assert "recovery" not in BOOTSTRAP_UNIT.read_text()


# ── The limiter directory itself ───────────────────────────────


@pytest.mark.parametrize("mode", [0o777, 0o770, 0o750, 0o701])
def test_a_group_or_world_accessible_limiter_directory_fails_closed(
    appliance: Appliance, mode: int,
):
    _authorized(appliance)
    appliance.runtime.mkdir()
    os.chmod(appliance.runtime, mode)
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_DENIED
    assert recorder.starts == []
    assert not appliance.state.exists()


def test_a_symlinked_limiter_directory_fails_closed(appliance: Appliance, tmp_path: Path):
    _authorized(appliance)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    appliance.runtime.symlink_to(elsewhere)
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_DENIED
    assert recorder.starts == []
    assert list(elsewhere.iterdir()) == []


def test_a_symlinked_reservation_fails_closed(appliance: Appliance, tmp_path: Path):
    _authorized(appliance)
    elsewhere = tmp_path / "planted"
    elsewhere.write_text("")
    appliance.runtime.mkdir(mode=0o700)
    appliance.state.symlink_to(elsewhere)
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_DENIED
    assert recorder.starts == []
    assert elsewhere.read_text() == ""


def test_a_fifo_reservation_fails_closed_without_blocking(appliance: Appliance):
    _authorized(appliance)
    appliance.runtime.mkdir(mode=0o700)
    os.mkfifo(appliance.state, 0o600)
    recorder = Recorder(RETRYABLE_SHOW)
    assert appliance.run(recorder) == helper.EXIT_DENIED
    assert recorder.starts == []


def test_the_limiter_survives_the_helper_and_is_reused_by_the_next_run(
    appliance: Appliance, frozen_clock: int,
):
    """The state a run leaves is the state the next run reads: the same
    directory, the same file, no reset of any kind in between."""
    _authorized(appliance)
    assert appliance.run(Recorder(RETRYABLE_SHOW)) == helper.EXIT_STARTED
    first = appliance.cooldown()
    assert int(first["MONOTONIC_NS"]) == frozen_clock
    assert appliance.run(Recorder(RETRYABLE_SHOW)) == helper.EXIT_RATE_LIMITED
    assert appliance.cooldown() == first
    # Only the passage of monotonic time releases it.
    appliance.reserve(int(first["MONOTONIC_NS"]) - COOLDOWN_NS)
    assert appliance.run(Recorder(RETRYABLE_SHOW)) == helper.EXIT_STARTED


def test_the_exit_contract_is_stable_and_distinct():
    codes = {
        helper.EXIT_STARTED: 0,
        helper.EXIT_START_FAILED: 1,
        helper.EXIT_USAGE: 2,
        helper.EXIT_DENIED: 3,
        helper.EXIT_RATE_LIMITED: 4,
    }
    assert list(codes) == list(codes.values()) == [0, 1, 2, 3, 4]
    assert helper.MANUAL_RETRY_COOLDOWN_NS == COOLDOWN_NS


# ── D4.1 bootstrap boundary regression ─────────────────────────


def test_bootstrap_service_still_serves_get_and_head_only():
    handler = bootstrap_service.BootstrapRequestHandler
    verbs = sorted(name for name in vars(handler) if name.startswith("do_"))
    assert verbs == ["do_GET", "do_HEAD"]
    assert bootstrap_service.ALLOW == "GET, HEAD"


def test_bootstrap_evidence_runs_only_systemctl_show():
    assert bootstrap_evidence.SYSTEMCTL_ARGS[0] == "show"
    strings = _code_strings(ast.parse((BOOTSTRAP_DIR / "evidence.py").read_text()))
    strings += _code_strings(ast.parse((BOOTSTRAP_DIR / "service.py").read_text()))
    for verb in ("start", "restart", "reset-failed", "stop", "kill", "--no-block", "--job-mode=fail"):
        assert verb not in strings, verb
    for source in ("evidence.py", "service.py"):
        text = (BOOTSTRAP_DIR / source).read_text()
        assert "retry_convergence" not in text and "retry-convergence" not in text, source
        assert "shell=True" not in text and "os.system" not in text, source


def test_bootstrap_unit_privileges_are_unchanged():
    directives = _directives(BOOTSTRAP_UNIT)
    assert "User=nodegarden-bootstrap" in directives
    assert "Group=nodegarden-bootstrap" in directives
    assert "CapabilityBoundingSet=" in directives
    assert "ProtectSystem=strict" in directives
    assert not any(d.startswith(("ReadWritePaths", "AmbientCapabilities=C", "SupplementaryGroups")) for d in directives)
    assert "retry" not in BOOTSTRAP_UNIT.read_text().lower()


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_bootstrap_cannot_trigger_a_retry_even_in_the_retryable_state(
    tmp_path: Path, method: str,
):
    """The exact state that authorizes a retry, served by the real bootstrap
    stack. Mutating methods are 405 on every route, only ``systemctl show`` is
    ever run, and no evidence file changes."""
    (tmp_path / "run").mkdir()
    (tmp_path / "var").mkdir()
    volatile = tmp_path / "run" / "status"
    persistent = tmp_path / "var" / "status"
    volatile.write_text(_record())
    persistent.write_text(_record())
    boot_id = tmp_path / "boot_id"
    boot_id.write_text(BOOT_A + "\n")
    log = tmp_path / "systemctl.log"
    show = tmp_path / "show.out"
    show.write_text(RETRYABLE_SHOW)
    systemctl = tmp_path / "systemctl"
    systemctl.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
        f"cat {shlex.quote(str(show))}\n"
    )
    systemctl.chmod(0o755)
    collector = bootstrap_evidence.Collector(
        bootstrap_evidence.Sources(
            status_module=STATUS_PY,
            volatile_status=volatile,
            persistent_status=persistent,
            rootfs_marker=tmp_path / "var" / "marker",
            boot_id=boot_id,
            systemctl=systemctl,
        )
    )
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (volatile, persistent)}
    server = bootstrap_service.make_server(collector, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for path in ("/", "/api/status", "/health", "/api/retry", "/api/retry-convergence"):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            try:
                conn.request(method, path, body=b"retry=1")
                response = conn.getresponse()
                response.read()
                assert response.status == 405, (method, path)
                assert response.getheader("Allow") == "GET, HEAD"
            finally:
                conn.close()
        conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        conn.request("GET", "/api/status")
        assert conn.getresponse().status == 200
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
    invocations = log.read_text().splitlines()
    assert invocations, "the GET must have read unit state"
    assert all(line.startswith("show ") for line in invocations), invocations
    assert {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in before} == before
