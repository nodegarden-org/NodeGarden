"""The NodeGarden Appliance local retry-convergence helper.

D4.3.1. The one privileged recovery action the appliance has: ask systemd to
run the convergence worker NOW instead of when its pending ``RestartSec=60``
retry would have fired. It is run as root by
``nodegarden-appliance-retry-convergence.service`` and by nothing else.

ONE CAPABILITY, NO VOCABULARY

The helper takes no argument. It has no action name, no unit name, no path, no
flag and no environment input; any argument at all is refused before anything
is read. The target unit and both ``systemctl`` command lines are constants
below. Nothing it reads -- no status value, no unit property, no limiter value
-- is ever placed on a command line, sourced, evaluated or used as a path. It
cannot restart, stop, reset, reboot, touch Docker, or run anything but the two
fixed ``systemctl`` invocations. The only thing it writes anywhere is its own
cooldown reservation, in its own ``/run`` directory (see RATE LIMIT).

WHAT IT READS

1. The CURRENT VOLATILE status record, ``/run/nodegarden-appliance/status``,
   through the production D4.0 ``status.read_record``: the same parser, framing
   rules and validators the rest of the appliance uses, loaded by explicit
   sibling path. Deliberately NOT ``status.resolve``: resolution folds in the
   persistent tier and prior-boot history, and a retry must be authorized by
   what the convergence worker says about THIS boot, now.
2. The kernel boot id, ``/proc/sys/kernel/random/boot_id``.
3. Five properties of ``nodegarden-appliance-converge.service``, through one
   fixed ``systemctl show``.

THE PREDICATE (ratified in D4.3.0). Default DENY. ALLOW only when all hold:

    status  record present and valid, BOOT_ID == live boot id, STATE=failed,
            RETRYABLE=true, SOURCE=converge, ACTION_REQUIRED=none, REASON in
            {docker_unavailable, service_convergence_failed}
    unit    LoadState=loaded, ActiveState=activating, SubState=auto-restart,
            Result=exit-code, ExecMainStatus not 0 and not terminal (20-23)

DETAIL, timestamps and persistent history are never consulted. A unit that is
running, stopped, failed, or anything else but waiting for its automatic retry
is DENY -- ``systemctl start`` would be harmless there, but the helper must not
claim to have initiated a retry that it did not.

RACES

Convergence itself stays systemd's to serialize: it never runs two workers, so
the worst an interleaving can do is turn the start into a no-op on a worker
that has just auto-restarted (D4.3.0 finding 4). The start is issued with
``--job-mode=fail`` so it never replaces a job systemd already has queued.

What the helper guarantees is a coherent snapshot and one dispatcher. The
status record is read before AND after the unit properties and must be
identical, so a record published while the unit was being inspected cannot
pair with unit state from a different attempt; it is read once more, and must
still be identical, after the limiter lock is held. The lock (``flock`` on one
file in the limiter directory) serializes helper invocations only -- it is
local, root-owned, volatile, and is emphatically not a second convergence
lock. It is taken non-blocking: a concurrent manual request IS a second manual
action inside the window, so contention is a rate-limit denial rather than
something to queue behind.

RATE LIMIT

The helper owns it. A manual retry is a privileged recovery ACTION, and at
most one is dispatched every 60 s per boot. The limiter is:

* timed on the MONOTONIC clock (``time.monotonic_ns``), never on wall-clock
  time, file timestamps or any status timestamp;
* stored only in ``/run/nodegarden-appliance-recovery`` -- the unit's
  ``RuntimeDirectory=``, mode 0700, ``RuntimeDirectoryPreserve=yes``, so the
  reservation outlives this run, the unit going inactive, unit garbage
  collection and ``daemon-reload``, and is gone after a reboot because ``/run``
  is tmpfs. Nothing persistent is ever written;
* consulted only AFTER the whole predicate has already said ALLOW, so a DENY
  never consumes or extends the cooldown;
* reserved BEFORE the start is issued, so a crash between the two cannot hand
  out a second manual retry; a reservation is never rolled back;
* parsed strictly, its BOOT_ID against the production ``status.valid_field``
  authority that defines the field everywhere else. Limiter state this helper
  would not have written -- including a noncanonical BOOT_ID -- is malformed
  and DENIES. Only a canonical boot id that is not this boot's is a stale
  reservation that may be replaced.

It is NOT a retry scheduler and it schedules nothing. Automatic convergence
retry stays entirely ``nodegarden-appliance-converge.service``'s own, through
its unchanged ``Restart=on-failure`` / ``RestartSec=60``, and is unaffected by
anything here.

Deliberately NOT systemd's ``StartLimitIntervalSec``/``StartLimitBurst`` on the
helper unit: D4.3.0 showed on systemd 257.13 that a SUCCESSFUL static oneshot
is garbage-collected and loses its start counter, so that limiter held only on
the DENY path -- the path that never reaches convergence -- and it would also
let denied requests delay a later legitimate retry. The unit sets
``StartLimitIntervalSec=0``. See APPLIANCE_RETRY_CONVERGENCE.md §5.

EXIT STATUS

    0   ALLOW, and the start job was accepted by systemd.
    1   ALLOW, but ``systemctl start`` failed or could not run. The cooldown
        reservation is kept.
    2   Refused: unexpected arguments. Nothing was read.
    3   DENY, or the limiter itself could not be used. Nothing was started.
    4   Rate limited: authorized, but inside the 60 s manual cooldown, or
        another helper invocation held the limiter lock.

Every run writes exactly one decision line to stderr, which the unit sends to
the journal.
"""

from __future__ import annotations

import fcntl
import importlib.util
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

HELPER_NAME = "nodegarden-appliance-retry-convergence"

# ── Fixed sources ──────────────────────────────────────────────
# The installed layout mirrors the repository: <root>/recovery/ beside
# <root>/status/status.py. The volatile path comes from status.py itself.
DEFAULT_STATUS_MODULE = str(
    Path(__file__).resolve().parent.parent / "status" / "status.py"
)
BOOT_ID_PATH = "/proc/sys/kernel/random/boot_id"
SYSTEMCTL_PATH = "/usr/bin/systemctl"
SYSTEMCTL_TIMEOUT_SECONDS = 5.0
MAX_BOOT_ID_BYTES = 64
MAX_SHOW_BYTES = 4096

# ── The per-boot manual-retry cooldown ─────────────────────────
# The helper unit's RuntimeDirectory=, with RuntimeDirectoryPreserve=yes: the
# reservation survives this run, the unit going inactive, unit garbage
# collection and daemon-reload, and dies with the boot because /run is tmpfs.
# The helper creates the directory if it is missing (a root run outside the
# unit) and refuses to use it unless it is a directory owned by this euid with
# no group or other permission bits.
RUNTIME_DIR = "/run/nodegarden-appliance-recovery"
RUNTIME_DIR_MODE = 0o700
STATE_NAME = "retry-convergence.state"
STATE_TEMP_NAME = "retry-convergence.state.new"
LOCK_NAME = "retry-convergence.lock"
STATE_FILE_MODE = 0o600
STATE_SCHEMA = "nodegarden-appliance-retry-cooldown-1"
STATE_KEYS = ("SCHEMA", "BOOT_ID", "MONOTONIC_NS")
MAX_STATE_BYTES = 256
MAX_MONOTONIC_DIGITS = 20
MANUAL_RETRY_COOLDOWN_NS = 60 * 1_000_000_000

# ── The one target ─────────────────────────────────────────────
CONVERGE_UNIT = "nodegarden-appliance-converge.service"
UNIT_PROPERTIES = (
    "LoadState", "ActiveState", "SubState", "Result", "ExecMainStatus",
)
# One bounded read of live unit state. Changes nothing.
SHOW_ARGS = (
    "show",
    "--no-pager",
    "--no-ask-password",
    "--property=" + ",".join(UNIT_PROPERTIES),
    "--",
    CONVERGE_UNIT,
)
# The only mutation this helper can perform, verbatim as ratified in D4.3.0.
# Never `restart` (kills an active worker) and never `reset-failed` (destroys
# Result evidence and does not help a pending retry).
START_ARGS = (
    "start",
    "--no-block",
    "--job-mode=fail",
    "--",
    CONVERGE_UNIT,
)
_SYSTEMCTL_ENV = {"LC_ALL": "C", "PATH": "/usr/bin:/bin", "SYSTEMD_COLORS": "0"}

# ── Authorization vocabulary ───────────────────────────────────
# Values, not a vocabulary: the conformance test holds each against
# status.py, and the terminal exits against the converge unit's
# RestartPreventExitStatus.
FAILED = "failed"
RETRYABLE_TRUE = "true"
SOURCE_CONVERGE = "converge"
ACTION_NONE = "none"
RETRYABLE_REASONS = frozenset({"docker_unavailable", "service_convergence_failed"})
CONVERGE_TERMINAL_EXITS = frozenset({20, 21, 22, 23})

UNIT_LOADED = "loaded"
UNIT_WAITING_ACTIVE_STATE = "activating"
UNIT_WAITING_SUB_STATE = "auto-restart"
UNIT_FAILED_RESULT = "exit-code"

EXIT_STARTED = 0
EXIT_START_FAILED = 1
EXIT_USAGE = 2
EXIT_DENIED = 3
EXIT_RATE_LIMITED = 4

# The two codes that mean "authorized, but not now": everything else that
# stops the action is a DENY or a fail-closed limiter error.
CODE_COOLDOWN_ACTIVE = "ratelimit:cooldown_active"
CODE_CONCURRENT_REQUEST = "ratelimit:concurrent_request"


@dataclass(frozen=True)
class Sources:
    """Where evidence is read from. Production defaults; tests inject."""

    status_module: str | os.PathLike[str] = DEFAULT_STATUS_MODULE
    # None means status.VOLATILE_PATH, taken from status.py itself.
    volatile_status: str | os.PathLike[str] | None = None
    boot_id: str | os.PathLike[str] = BOOT_ID_PATH
    systemctl: str | os.PathLike[str] = SYSTEMCTL_PATH
    systemctl_timeout: float = SYSTEMCTL_TIMEOUT_SECONDS
    runtime_dir: str | os.PathLike[str] = RUNTIME_DIR


@dataclass(frozen=True)
class UnitState:
    load_state: str
    active_state: str
    sub_state: str
    result: str
    exec_main_status: int


@dataclass(frozen=True)
class Cooldown:
    """A reservation written by an earlier manual retry in this boot."""

    boot_id: str
    monotonic_ns: int


@dataclass(frozen=True)
class Snapshot:
    """What an ALLOW was decided on, carried to the action stage so the record
    can be re-checked once the limiter lock is held, without reading again
    anything the predicate already settled."""

    status_module: Any
    volatile: Any
    boot_id: str
    record: Any


@dataclass(frozen=True)
class Decision:
    """ALLOW or DENY, with one stable machine-readable code."""

    allow: bool
    code: str
    # Evidence, not part of the decision: excluded from equality and repr so a
    # decision stays comparable to the bare ``Decision(allow, code)`` it is.
    snapshot: Snapshot | None = field(default=None, compare=False, repr=False)


def _deny(code: str) -> Decision:
    return Decision(False, code)


# ── Readers ────────────────────────────────────────────────────


def load_status_module(path: str | os.PathLike[str]) -> Any:
    """Load the production D4.0 ``status.py`` by explicit path. Raises on failure."""
    resolved = os.path.abspath(os.fspath(path))
    if not os.path.isfile(resolved):
        raise ImportError(f"status module not found: {resolved}")
    name = "_nodegarden_retry_convergence_status"
    spec = importlib.util.spec_from_file_location(name, resolved)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load status module: {resolved}")
    module = importlib.util.module_from_spec(spec)
    # Registered before exec_module: @dataclass resolves annotations through
    # sys.modules[cls.__module__].
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        for attribute in ("read_record", "valid_field", "VOLATILE_PATH"):
            if not hasattr(module, attribute):
                raise ImportError(f"status module lacks {attribute}")
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def read_boot_id(path: str | os.PathLike[str]) -> str | None:
    """The kernel boot id with exactly its one trailing LF removed, or None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        raw = os.read(fd, MAX_BOOT_ID_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(raw) > MAX_BOOT_ID_BYTES:
        return None
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return None
    return text[:-1] if text.endswith("\n") else text


def parse_unit_state(text: str) -> UnitState | None:
    """Exactly the five requested properties, each once, each well-formed."""
    if len(text) > MAX_SHOW_BYTES or not text.isascii():
        return None
    values: dict[str, str] = {}
    for line in text.split("\n"):
        if line == "":
            continue
        key, sep, value = line.partition("=")
        if not sep or key not in UNIT_PROPERTIES or key in values:
            return None
        values[key] = value
    if set(values) != set(UNIT_PROPERTIES):
        return None
    for key in ("LoadState", "ActiveState", "SubState", "Result"):
        value = values[key]
        if not (0 < len(value) <= 32) or not all(c.islower() or c.isdigit() or c == "-" for c in value):
            return None
    status = values["ExecMainStatus"]
    if not (0 < len(status) <= 3) or not status.isdigit():
        return None
    return UnitState(
        load_state=values["LoadState"],
        active_state=values["ActiveState"],
        sub_state=values["SubState"],
        result=values["Result"],
        exec_main_status=int(status),
    )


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


def read_unit_state(sources: Sources, runner: Runner = _run) -> UnitState | None:
    argv = [os.fspath(sources.systemctl), *SHOW_ARGS]
    try:
        completed = runner(argv, sources.systemctl_timeout)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return None
    if completed.returncode != 0:
        return None
    try:
        return parse_unit_state(completed.stdout.decode("ascii"))
    except UnicodeDecodeError:
        return None


# ── The predicate ──────────────────────────────────────────────


def status_decision(record: Any, live_boot_id: str) -> Decision:
    """The status half of the predicate, over one validated volatile record."""
    if record.boot_id != live_boot_id:
        return _deny("status:boot_id_mismatch")
    if record.state != FAILED:
        return _deny("status:state_not_failed")
    if record.retryable != RETRYABLE_TRUE:
        return _deny("status:not_retryable")
    if record.source != SOURCE_CONVERGE:
        return _deny("status:source_not_converge")
    if record.reason not in RETRYABLE_REASONS:
        return _deny("status:reason_not_allowlisted")
    if record.action_required != ACTION_NONE:
        return _deny("status:action_required")
    return Decision(True, "status:retryable")


def unit_decision(unit: UnitState) -> Decision:
    """The live-systemd half of the predicate."""
    if unit.load_state != UNIT_LOADED:
        return _deny("unit:not_loaded")
    if (unit.active_state, unit.sub_state) != (
        UNIT_WAITING_ACTIVE_STATE, UNIT_WAITING_SUB_STATE,
    ):
        return _deny("unit:not_waiting_for_auto_restart")
    if unit.result != UNIT_FAILED_RESULT:
        return _deny("unit:result_not_exit_code")
    if unit.exec_main_status == 0:
        return _deny("unit:exit_status_zero")
    if unit.exec_main_status in CONVERGE_TERMINAL_EXITS:
        return _deny("unit:exit_status_terminal")
    return Decision(True, "unit:auto_restart_pending")


def authorize(sources: Sources, runner: Runner = _run) -> Decision:
    """Read everything afresh and evaluate the whole predicate. Never raises."""
    try:
        status = load_status_module(sources.status_module)
    except Exception:
        return _deny("status:module_unavailable")
    volatile = sources.volatile_status or status.VOLATILE_PATH

    live_boot_id = read_boot_id(sources.boot_id)
    if live_boot_id is None or not status.valid_field("BOOT_ID", live_boot_id):
        return _deny("boot_id:unavailable")

    first = status.read_record(volatile)
    if not first.ok:
        return _deny(f"status:{first.error}")
    decision = status_decision(first.record, live_boot_id)
    if not decision.allow:
        return decision

    unit = read_unit_state(sources, runner)
    if unit is None:
        return _deny("unit:unavailable")
    decision = unit_decision(unit)
    if not decision.allow:
        return decision

    # The status record must not have changed while the unit was inspected.
    second = status.read_record(volatile)
    if not second.ok or second.record != first.record:
        return _deny("status:changed_during_authorization")

    return Decision(True, "allow", Snapshot(
        status_module=status,
        volatile=volatile,
        boot_id=live_boot_id,
        record=first.record,
    ))


def start_convergence(sources: Sources, runner: Runner = _run) -> bool:
    argv = [os.fspath(sources.systemctl), *START_ARGS]
    try:
        completed = runner(argv, sources.systemctl_timeout)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return False
    return completed.returncode == 0


# ── The per-boot manual-retry cooldown ─────────────────────────
#
# Everything below runs only after the predicate has already said ALLOW, and
# every path writes only inside the limiter directory under /run.


def open_runtime_dir(path: str | os.PathLike[str]) -> int | None:
    """A descriptor on the root-owned 0700 limiter directory, or None.

    Every limiter file is opened relative to this descriptor, so nothing the
    helper writes can be redirected by a directory swapped underneath it.
    """
    try:
        os.mkdir(path, RUNTIME_DIR_MODE)
    except FileExistsError:
        pass
    except OSError:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
    except OSError:
        os.close(fd)
        return None
    # Root's own, and no one else's: the limiter is only as good as the
    # directory it lives in.
    if info.st_uid != os.geteuid() or info.st_mode & 0o077:
        os.close(fd)
        return None
    return fd


def acquire_lock(dir_fd: int) -> tuple[int | None, str]:
    """The exclusive limiter lock. ``(descriptor, "")`` or ``(None, code)``.

    Released by closing the descriptor, and by process exit whatever happens.
    """
    try:
        fd = os.open(
            LOCK_NAME,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
            STATE_FILE_MODE,
            dir_fd=dir_fd,
        )
    except OSError:
        return None, "ratelimit:lock_unavailable"
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None, CODE_CONCURRENT_REQUEST
    except OSError:
        os.close(fd)
        return None, "ratelimit:lock_unavailable"
    return fd, ""


def parse_cooldown(text: str, status: Any) -> Cooldown | None:
    """Exactly the three keys this helper writes, in order, each well-formed.

    BOOT_ID is held against the same production authority that defines it
    everywhere else in the appliance, ``status.valid_field``: a reservation is
    only a reservation if its boot id is the canonical thing this helper wrote.
    Anything else is malformed limiter state, which fails closed -- never
    another boot's reservation, which would be replaced and acted on.
    """
    if not text.isascii():
        return None
    lines = text.split("\n")
    if lines[-1:] != [""] or len(lines) - 1 != len(STATE_KEYS):
        return None
    values: dict[str, str] = {}
    for key, line in zip(STATE_KEYS, lines):
        name, sep, value = line.partition("=")
        if not sep or name != key:
            return None
        values[key] = value
    if values["SCHEMA"] != STATE_SCHEMA:
        return None
    boot_id = values["BOOT_ID"]
    if not status.valid_field("BOOT_ID", boot_id):
        return None
    reserved = values["MONOTONIC_NS"]
    if not 0 < len(reserved) <= MAX_MONOTONIC_DIGITS or not reserved.isdigit():
        return None
    return Cooldown(boot_id=boot_id, monotonic_ns=int(reserved))


def read_cooldown(dir_fd: int, status: Any) -> tuple[Cooldown | None, str]:
    """``(reservation or None, error code)``. No file is no reservation; a file
    that is anything but a reservation this helper wrote is an error, never an
    absent one."""
    try:
        fd = os.open(
            STATE_NAME,
            os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
            dir_fd=dir_fd,
        )
    except FileNotFoundError:
        return None, ""
    except OSError:
        return None, "ratelimit:state_unreadable"
    try:
        raw = os.read(fd, MAX_STATE_BYTES + 1)
    except OSError:
        return None, "ratelimit:state_unreadable"
    finally:
        os.close(fd)
    if len(raw) > MAX_STATE_BYTES:
        return None, "ratelimit:state_malformed"
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return None, "ratelimit:state_malformed"
    state = parse_cooldown(text, status)
    if state is None:
        return None, "ratelimit:state_malformed"
    return state, ""


def cooldown_decision(
    state: Cooldown | None, live_boot_id: str, now_ns: int,
) -> Decision:
    """May a manual retry be dispatched now? Ambiguity is never an ALLOW."""
    if state is None:
        return Decision(True, "ratelimit:no_reservation")
    if state.boot_id != live_boot_id:
        # Only a canonical boot id reaches here: ``parse_cooldown`` refuses
        # anything ``status.valid_field`` does not call a BOOT_ID, so a
        # noncanonical one is malformed state and never arrives as a stale one.
        # /run is tmpfs, so this should be unreachable. If it ever happens the
        # reservation belongs to another boot and cannot limit this one; the
        # next allowed action replaces it.
        return Decision(True, "ratelimit:stale_boot")
    if state.monotonic_ns > now_ns:
        # One monotonic clock, one boot: a reservation in the future is
        # impossible. Fail closed rather than guess which value is wrong.
        return _deny("ratelimit:state_in_the_future")
    if now_ns - state.monotonic_ns < MANUAL_RETRY_COOLDOWN_NS:
        return _deny(CODE_COOLDOWN_ACTIVE)
    return Decision(True, "ratelimit:cooldown_elapsed")


def reserve(dir_fd: int, live_boot_id: str, now_ns: int) -> bool:
    """Record this manual retry as taken, atomically.

    Never synced: /run is tmpfs, and this reservation must NOT survive a
    reboot. The rename makes a reader under the lock see the previous
    reservation or this one, never a half-written file.
    """
    payload = "".join(
        f"{key}={value}\n" for key, value in
        zip(STATE_KEYS, (STATE_SCHEMA, live_boot_id, str(now_ns)))
    ).encode("ascii")
    try:
        fd = os.open(
            STATE_TEMP_NAME,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC,
            STATE_FILE_MODE,
            dir_fd=dir_fd,
        )
    except OSError:
        return False
    # One write of about a hundred bytes, and no loop of any kind: a short
    # write is a failure to reserve, which means no action, not another try.
    try:
        written = os.write(fd, payload)
    except OSError:
        return False
    finally:
        os.close(fd)
    if written != len(payload):
        return False
    try:
        os.rename(STATE_TEMP_NAME, STATE_NAME, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except OSError:
        return False
    return True


def gated_start(
    sources: Sources, snapshot: Snapshot, dir_fd: int, runner: Runner = _run,
) -> tuple[int, str]:
    """Under the limiter lock: re-check, consult the cooldown, reserve, act."""
    # Taking the lock is waiting. The record that authorized this run must
    # still be the current one now that it is held.
    again = snapshot.status_module.read_record(snapshot.volatile)
    if not again.ok or again.record != snapshot.record:
        return EXIT_DENIED, "status:changed_during_authorization"

    state, code = read_cooldown(dir_fd, snapshot.status_module)
    if code:
        return EXIT_DENIED, code
    now_ns = time.monotonic_ns()
    decision = cooldown_decision(state, snapshot.boot_id, now_ns)
    if not decision.allow:
        limited = decision.code == CODE_COOLDOWN_ACTIVE
        return (EXIT_RATE_LIMITED if limited else EXIT_DENIED), decision.code

    # BEFORE the action, never after: a crash between the two must not leave
    # the next invocation free to dispatch a second manual retry.
    if not reserve(dir_fd, snapshot.boot_id, now_ns):
        return EXIT_DENIED, "ratelimit:reservation_failed"
    if start_convergence(sources, runner):
        return EXIT_STARTED, "allow"
    # The reservation stays. It may defer another manual attempt for up to
    # 60 s; automatic convergence retry is unaffected either way.
    return EXIT_START_FAILED, "start_failed"


def dispatch(
    sources: Sources, snapshot: Snapshot, runner: Runner = _run,
) -> tuple[int, str]:
    """The whole rate-limited action stage. ``(exit status, decision code)``."""
    dir_fd = open_runtime_dir(sources.runtime_dir)
    if dir_fd is None:
        return EXIT_DENIED, "ratelimit:runtime_dir_unusable"
    try:
        lock_fd, code = acquire_lock(dir_fd)
        if lock_fd is None:
            limited = code == CODE_CONCURRENT_REQUEST
            return (EXIT_RATE_LIMITED if limited else EXIT_DENIED), code
        try:
            return gated_start(sources, snapshot, dir_fd, runner)
        finally:
            os.close(lock_fd)
    finally:
        os.close(dir_fd)


def _log(message: str) -> None:
    try:
        print(f"{HELPER_NAME}: {message}", file=sys.stderr, flush=True)
    except Exception:
        pass


def run(sources: Sources | None = None, runner: Runner = _run) -> int:
    sources = sources if sources is not None else Sources()
    try:
        decision = authorize(sources, runner)
    except Exception:
        decision = _deny("internal_error")
    if not decision.allow:
        _log(f"DENY {decision.code}; convergence not started")
        return EXIT_DENIED
    try:
        if decision.snapshot is None:
            raise ValueError("an ALLOW without the evidence it was decided on")
        exit_status, code = dispatch(sources, decision.snapshot, runner)
    except Exception:
        _log("DENY internal_error; convergence not started")
        return EXIT_DENIED
    if exit_status == EXIT_STARTED:
        _log(f"ALLOW; immediate convergence retry requested for {CONVERGE_UNIT}")
    elif exit_status == EXIT_START_FAILED:
        _log(
            f"ALLOW; systemctl start of {CONVERGE_UNIT} failed; "
            "the manual-retry cooldown reservation is kept"
        )
    elif exit_status == EXIT_RATE_LIMITED:
        _log(f"RATE_LIMITED {code}; convergence not started")
    else:
        _log(f"DENY {code}; convergence not started")
    return exit_status


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        _log("REFUSED: this helper takes no arguments; nothing was read or started")
        return EXIT_USAGE
    return run()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
