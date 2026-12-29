"""The NodeGarden Appliance bootstrap evidence reader and resolver.

D4.1a. The read-only half of the bootstrap status service. ``service.py`` owns
HTTP; this module owns nothing but *reading* the evidence an early-boot status
page may show and *resolving* it into one answer.

WHAT IT READS, AND NOTHING ELSE

1. The D4.0 effective status, through ``status.resolve`` from the accepted
   ``scripts/appliance/status/status.py``. It is loaded by explicit path and
   called, never re-implemented: D4.0 owns the schema, the parser and the
   precedence, and this module does not second-guess any of them.
2. The D3.7 ``rootfs-growth-failure`` marker, parsed against an exact
   allow-list of the fields the accepted convergence worker writes.
3. Five properties of ``nodegarden-appliance-converge.service``, through one
   fixed ``systemctl show`` invocation.
4. ``/proc/sys/kernel/random/boot_id``, because ``status.resolve`` needs it.

It writes nothing, creates nothing, deletes nothing, starts or stops nothing,
and makes no network, Docker, Hub, MQTT or InfluxDB call. Every path it reads is
fixed at construction; nothing a caller of the HTTP service sends can become a
path or a command argument.

THE ONE RULE THE DERIVATION EXISTS UNDER

    A D4.0 status that says anything other than ``unknown`` always wins.

Converge-unit evidence is consulted only when D4.0 resolved to ``unknown``, and
it can only ever produce ``failed`` -- with ``storage_growth_failed`` when, and
only when, the unit exited 21 *and* a strictly valid, active growth-failure
marker exists. Exit 21 alone is not a storage diagnosis: the accepted worker
also exits 21 for insufficient or undeterminable free space. A derivation is
not a record and asserts no more than the evidence proves, so its
``action_required`` and ``retryable`` are not known and its ``data_safe`` is
``unknown``.

EVERY FAILURE DEGRADES, NONE RAISES

The service exists for the boot on which things are broken. A missing or
broken ``status.py``, an unreadable boot id, a missing ``systemctl``, a hung
system bus, a malformed marker -- each becomes a note and a more conservative
answer, never an exception out of :meth:`Collector.collect`.
"""

from __future__ import annotations

import errno
import hashlib
import importlib.util
import os
import re
import stat
import subprocess
import sys
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

# ── Schema ─────────────────────────────────────────────────────
SCHEMA = "nodegarden-appliance-bootstrap/1"

# ── Canonical sources ──────────────────────────────────────────
# The installed layout mirrors the repository: <root>/bootstrap/evidence.py
# beside <root>/status/status.py. See APPLIANCE_BOOTSTRAP_CONTRACT.md §12.
DEFAULT_STATUS_MODULE = str(
    Path(__file__).resolve().parent.parent / "status" / "status.py"
)
ROOTFS_MARKER_PATH = "/var/lib/nodegarden-appliance/rootfs-growth-failure"
BOOT_ID_PATH = "/proc/sys/kernel/random/boot_id"
SYSTEMCTL_PATH = "/usr/bin/systemctl"
SYSTEMCTL_TIMEOUT_SECONDS = 2.0

CONVERGE_UNIT = "nodegarden-appliance-converge.service"
CONVERGE_PROPERTIES = (
    "LoadState", "ActiveState", "SubState", "Result", "ExecMainStatus",
)
# The only subprocess this service ever runs. A read of unit properties; no
# verb here changes any unit. Nothing from a request is ever appended.
SYSTEMCTL_ARGS = (
    "show",
    "--no-pager",
    "--no-ask-password",
    "--property=" + ",".join(CONVERGE_PROPERTIES),
    "--",
    CONVERGE_UNIT,
)
_SYSTEMCTL_ENV = {"LC_ALL": "C", "PATH": "/usr/bin:/bin", "SYSTEMD_COLORS": "0"}

# The exit statuses the converge unit declares terminal
# (RestartPreventExitStatus). Any other failure is one systemd will retry, so it
# is not evidence that setup has stopped.
CONVERGE_TERMINAL_EXITS = frozenset({20, 21, 22, 23})
CAPACITY_EXIT = 21

# ── D4.0 vocabulary used by the derivation ─────────────────────
# Values, not a vocabulary: the conformance test asserts each is a member of
# status.STATES / status.REASONS, so these cannot drift into a second one.
UNKNOWN = "unknown"
FAILED = "failed"
STORAGE_GROWTH_FAILED = "storage_growth_failed"
ORIGIN_SYNTHETIC = "synthetic"

DERIVATION_STORAGE_GROWTH = "converge_exit_21+rootfs_growth_marker"

RESOLVED_FROM_RECORD = "status_record"
RESOLVED_FROM_CONVERGE = "converge_evidence"
RESOLVED_FROM_NONE = "none"

# ── D3.7 rootfs-growth-failure marker ──────────────────────────
MARKER_SCHEMA = "nodegarden-appliance-rootfs-failure/1"
MARKER_FAILURE = "ROOT_FILESYSTEM_GROWTH_INCOMPLETE"

MAX_EVIDENCE_BYTES = 4096
MAX_BOOT_ID_BYTES = 64

_LINE = re.compile(r"([A-Z][A-Z0-9_]*)=(.*)")
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_UINT = re.compile(r"[0-9]{1,20}")
_DEVICE = re.compile(r"/dev/[A-Za-z0-9._:+!/-]{1,58}")
_UNIT_WORD = re.compile(r"[a-z0-9-]{1,32}")
_EXIT_STATUS = re.compile(r"[0-9]{1,3}")
# Every line break other than LF, as D4.0 P-4 refuses for its own records.
_FOREIGN_LINE_BREAKS = frozenset("\r\x0b\x0c\x1c\x1d\x1e\x85  ")


def _exact(expected: str) -> Callable[[str], bool]:
    return lambda value: value == expected


def _uint(value: str) -> bool:
    return bool(_UINT.fullmatch(value))


def _uint_or_unknown(value: str) -> bool:
    return value == "unknown" or _uint(value)


def _device_or_unknown(value: str) -> bool:
    return value == "unknown" or bool(_DEVICE.fullmatch(value))


def _timestamp_or_unknown(value: str) -> bool:
    # The worker writes `unknown` when `date` itself fails.
    if value == "unknown":
        return True
    if not _TIMESTAMP.fullmatch(value) or value.startswith("0000"):
        return False
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


# Exactly the fields `write_rootfs_growth_failure` emits, in its order. The
# writer renders all of them in one printf and publishes by rename, so a marker
# missing any of them is not one the writer produced.
MARKER_FIELDS: dict[str, Callable[[str], bool]] = {
    "SCHEMA": _exact(MARKER_SCHEMA),
    "ACTIVE": _exact("true"),
    "FAILURE": _exact(MARKER_FAILURE),
    "OBSERVED_UTC": _timestamp_or_unknown,
    "ATTEMPTS": _uint,
    "ROOT_PARTITION": _device_or_unknown,
    "PARENT_DISK": _device_or_unknown,
    "DISK_BYTES": _uint_or_unknown,
    "PARTITION_START_BYTES": _uint_or_unknown,
    "PARTITION_BYTES": _uint_or_unknown,
    "PARTITION_END_GAP_BYTES": _uint_or_unknown,
    "FILESYSTEM_BYTES": _uint_or_unknown,
    "REQUIRED_FILESYSTEM_PERCENT": _exact("95"),
    "PARTITION_END_TOLERANCE_BYTES": _uint,
}


# ── Evidence types ─────────────────────────────────────────────


@dataclass(frozen=True)
class RootfsMarker:
    """What the growth-failure marker had to say.

    ``valid`` is true only for a marker that passed every check, which
    includes ``ACTIVE=true``. Otherwise ``error`` names why, and no other field
    is populated: a refused marker's content is never passed on.

    The marker carries no boot id and can outlive its condition, so on its own
    it is never current evidence. It only qualifies a current-boot exit 21.
    """

    valid: bool
    error: str | None = None
    failure: str | None = None
    observed_utc: str | None = None
    attempts: str | None = None

    @property
    def present(self) -> bool:
        return self.error != "absent"


@dataclass(frozen=True)
class ConvergeUnit:
    """The converge unit's systemd state in the current boot."""

    load_state: str
    active_state: str
    sub_state: str
    result: str
    exec_main_status: int


@dataclass(frozen=True)
class Derived:
    """A ``failed`` inferred from converge-unit evidence. Not a record.

    It never satisfies, and is never presented as, a D4.0 record: its
    ``reason`` may be ``None`` (the worker stopped, and why is not proven), and
    it asserts nothing about action, retry or data (D-5, D-6 carried over).
    """

    state: str
    reason: str | None
    derivation: str
    action_required: str | None = field(default=None, init=False)
    retryable: str | None = field(default=None, init=False)
    data_safe: str = field(default=UNKNOWN, init=False)


@dataclass(frozen=True)
class Sources:
    """Where evidence is read from. Fixed per collector, never per request."""

    status_module: str | os.PathLike[str] = DEFAULT_STATUS_MODULE
    # None means the canonical D4.0 path, taken from status.py itself.
    volatile_status: str | os.PathLike[str] | None = None
    persistent_status: str | os.PathLike[str] | None = None
    rootfs_marker: str | os.PathLike[str] = ROOTFS_MARKER_PATH
    boot_id: str | os.PathLike[str] = BOOT_ID_PATH
    systemctl: str | os.PathLike[str] = SYSTEMCTL_PATH
    systemctl_timeout: float = SYSTEMCTL_TIMEOUT_SECONDS


@dataclass(frozen=True)
class Snapshot:
    """Everything one collection observed, plus its resolution."""

    observed_utc: str
    boot_id: str | None
    appliance: dict[str, Any]
    converge_unit: ConvergeUnit | None
    rootfs_marker: RootfsMarker
    derived: Derived | None
    notes: tuple[str, ...]

    def resolved(self) -> dict[str, Any]:
        """The one answer to show: D4.0's, unless D4.0 said ``unknown`` and a
        derivation exists. Values are D4.0's vocabulary throughout."""
        if self.derived is not None:
            return {
                "state": self.derived.state,
                "reason": self.derived.reason,
                "action_required": self.derived.action_required,
                "retryable": self.derived.retryable,
                "data_safe": self.derived.data_safe,
                "resolved_from": RESOLVED_FROM_CONVERGE,
            }
        appliance = self.appliance
        return {
            "state": appliance["state"],
            "reason": appliance["reason"],
            "action_required": appliance["action_required"],
            "retryable": appliance["retryable"],
            "data_safe": appliance["data_safe"],
            "resolved_from": (
                RESOLVED_FROM_NONE
                if appliance["origin"] == ORIGIN_SYNTHETIC
                else RESOLVED_FROM_RECORD
            ),
        }


# ── Readers ────────────────────────────────────────────────────


def _read_regular(
    path: str | os.PathLike[str], limit: int
) -> tuple[bytes | None, str | None]:
    """Bounded read of a regular file, with ``status.read_record``'s discipline.

    ``O_NOFOLLOW`` refuses a symlink, ``O_NONBLOCK`` keeps a FIFO from wedging
    the reader, and ``fstat`` on the descriptor refuses anything that is not a
    regular file. Opened read-only; never created.
    """
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EMLINK):
            return None, "symlink"
        if exc.errno == errno.ENOENT:
            return None, "absent"
        return None, "unreadable"
    try:
        try:
            mode = os.fstat(fd).st_mode
        except OSError:
            return None, "unreadable"
        if not stat.S_ISREG(mode):
            return None, "not_regular"
        try:
            raw = os.read(fd, limit + 1)
        except OSError:
            return None, "unreadable"
    finally:
        os.close(fd)
    if len(raw) > limit:
        return None, "oversize"
    return raw, None


def read_boot_id(path: str | os.PathLike[str]) -> tuple[str | None, str | None]:
    """The kernel's boot id with exactly its one trailing LF removed (P-5).

    Nothing else is stripped; ``status.resolve`` decides whether the rest is a
    canonical boot id.
    """
    raw, error = _read_regular(path, MAX_BOOT_ID_BYTES)
    if raw is None:
        return None, error
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        return None, "undecodable"
    if text.endswith("\n"):
        text = text[:-1]
    return text, None


def parse_rootfs_marker(text: str) -> RootfsMarker:
    """Strictly parse a growth-failure marker. Anything unexpected is refused.

    Refused: empty or partial content, a missing final LF, any other line
    break, blank or comment lines (the writer emits none), a non-printable or
    non-ASCII line, an unknown or duplicate key, a missing key, and any value
    outside its field's shape -- ``ACTIVE`` other than ``true`` included.
    """

    def refused(code: str) -> RootfsMarker:
        return RootfsMarker(valid=False, error=code)

    if text == "":
        return refused("missing_key")
    if not text.endswith("\n"):
        return refused("malformed_framing")
    if any(char in _FOREIGN_LINE_BREAKS for char in text):
        return refused("malformed_framing")

    values: dict[str, str] = {}
    for line in text.split("\n")[:-1]:
        if not (line.isascii() and line.isprintable()):
            return refused("malformed_line")
        match = _LINE.fullmatch(line)
        if not match:
            return refused("malformed_line")
        key, value = match.group(1), match.group(2)
        if key not in MARKER_FIELDS:
            return refused("unknown_key")
        if key in values:
            return refused("duplicate_key")
        if key == "ACTIVE" and value != "true":
            return refused("not_active")
        if not MARKER_FIELDS[key](value):
            return refused("invalid_value")
        values[key] = value

    if any(key not in values for key in MARKER_FIELDS):
        return refused("missing_key")

    return RootfsMarker(
        valid=True,
        failure=values["FAILURE"],
        observed_utc=values["OBSERVED_UTC"],
        attempts=values["ATTEMPTS"],
    )


def read_rootfs_marker(path: str | os.PathLike[str]) -> RootfsMarker:
    raw, error = _read_regular(path, MAX_EVIDENCE_BYTES)
    if raw is None:
        return RootfsMarker(valid=False, error=error)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return RootfsMarker(valid=False, error="undecodable")
    return parse_rootfs_marker(text)


def parse_converge_properties(text: str) -> tuple[ConvergeUnit | None, str | None]:
    """Parse ``systemctl show --property=...`` output: exactly the five keys."""
    if len(text) > MAX_EVIDENCE_BYTES or not text.isascii():
        return None, "malformed"
    values: dict[str, str] = {}
    for line in text.split("\n"):
        if line == "":
            continue
        key, sep, value = line.partition("=")
        if not sep or key not in CONVERGE_PROPERTIES or key in values:
            return None, "malformed"
        values[key] = value
    if set(values) != set(CONVERGE_PROPERTIES):
        return None, "malformed"
    for key in ("LoadState", "ActiveState", "SubState", "Result"):
        if not _UNIT_WORD.fullmatch(values[key]):
            return None, "malformed"
    if not _EXIT_STATUS.fullmatch(values["ExecMainStatus"]):
        return None, "malformed"
    return (
        ConvergeUnit(
            load_state=values["LoadState"],
            active_state=values["ActiveState"],
            sub_state=values["SubState"],
            result=values["Result"],
            exec_main_status=int(values["ExecMainStatus"]),
        ),
        None,
    )


def read_converge_unit(
    systemctl: str | os.PathLike[str], timeout: float
) -> tuple[ConvergeUnit | None, str | None]:
    """One bounded, read-only property query. Absent, failing, hung or garbled
    ``systemctl`` is a note, not an exception."""
    argv = [os.fspath(systemctl), *SYSTEMCTL_ARGS]
    try:
        completed = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_SYSTEMCTL_ENV,
            cwd="/",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, "timeout"
    except (OSError, ValueError):
        return None, "unavailable"
    if completed.returncode != 0:
        return None, "unavailable"
    try:
        text = completed.stdout.decode("ascii")
    except UnicodeDecodeError:
        return None, "malformed"
    return parse_converge_properties(text)


def load_status_module(path: str | os.PathLike[str]) -> Any:
    """Load the accepted D4.0 ``status.py`` by explicit path. Raises on failure.

    The module name is derived from the path so two collectors pointed at two
    files cannot overwrite each other's module.
    """
    resolved = os.path.abspath(os.fspath(path))
    if not os.path.isfile(resolved):
        raise ImportError(f"status module not found: {resolved}")
    digest = hashlib.sha256(resolved.encode("utf-8", "surrogateescape")).hexdigest()
    name = f"_nodegarden_bootstrap_status_{digest[:16]}"
    spec = importlib.util.spec_from_file_location(name, resolved)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load status module: {resolved}")
    module = importlib.util.module_from_spec(spec)
    # Registered before exec_module: @dataclass resolves annotations through
    # sys.modules[cls.__module__].
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        for attribute in ("resolve", "VOLATILE_PATH", "PERSISTENT_PATH", "Effective"):
            if not hasattr(module, attribute):
                raise ImportError(f"status module lacks {attribute}")
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


# ── Resolution ─────────────────────────────────────────────────


def synthetic_unknown() -> dict[str, Any]:
    """The D4.0 synthetic ``unknown``, for when ``status.resolve`` cannot run.

    Field for field what ``status.resolve`` returns for two absent tiers, which
    the conformance test asserts: nothing known, action and retry not asserted
    (D-5), data safety ``unknown`` (D-6).
    """
    return {
        "state": UNKNOWN,
        "origin": ORIGIN_SYNTHETIC,
        "reason": None,
        "action_required": None,
        "retryable": None,
        "data_safe": UNKNOWN,
        "source": None,
        "detail": None,
        "since_utc": None,
        "updated_utc": None,
        "history": None,
        "notes": [],
    }


def effective_to_dict(effective: Any) -> dict[str, Any]:
    """``status.Effective``, serialised with every field and nothing added."""
    data = asdict(effective)
    data["notes"] = list(data["notes"])
    return data


def derive(
    appliance_state: str,
    converge: ConvergeUnit | None,
    marker: RootfsMarker,
) -> Derived | None:
    """Converge-unit fallback evidence. Returns ``None`` unless it is proven.

    1. D4.0 said something other than ``unknown``          -> None.
    2. The converge unit did not stop terminally in failure -> None.
       (loaded, ActiveState=failed, Result=exit-code, and an exit status the
       unit declares terminal.)
    3. Exit 21 with a valid active growth-failure marker     -> failed,
       storage_growth_failed.
    4. Any other terminal exit (20, 21, 22, 23)              -> failed, no
       reason.
    """
    if appliance_state != UNKNOWN:
        return None
    if converge is None:
        return None
    if (converge.load_state, converge.active_state, converge.result) != (
        "loaded", "failed", "exit-code",
    ):
        return None
    code = converge.exec_main_status
    if code not in CONVERGE_TERMINAL_EXITS:
        return None
    if code == CAPACITY_EXIT and marker.valid:
        return Derived(FAILED, STORAGE_GROWTH_FAILED, DERIVATION_STORAGE_GROWTH)
    return Derived(FAILED, None, f"converge_exit_{code}")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Collector:
    """Reads every evidence source afresh on each :meth:`collect`. No cache of
    evidence, so a record published mid-boot shows on the next request."""

    def __init__(
        self,
        sources: Sources | None = None,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.sources = sources if sources is not None else Sources()
        self._clock = clock
        self._lock = threading.Lock()
        self._status: Any = None

    def _status_module(self, notes: list[str]) -> Any:
        # Loaded lazily and kept once loaded; a failed load is tried again on
        # the next collection rather than latching the service into degraded.
        with self._lock:
            if self._status is None:
                try:
                    self._status = load_status_module(self.sources.status_module)
                except Exception:
                    notes.append("status_module:unavailable")
                    return None
            return self._status

    def collect(self) -> Snapshot:
        notes: list[str] = []
        try:
            observed_utc = self._clock().strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            observed_utc = _utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")

        status = self._status_module(notes)

        try:
            raw_boot_id, boot_error = read_boot_id(self.sources.boot_id)
        except Exception:
            raw_boot_id, boot_error = None, "internal_error"
        if boot_error:
            notes.append(f"boot_id:{boot_error}")

        appliance: dict[str, Any] | None = None
        boot_id: str | None = None
        if status is not None and raw_boot_id is not None:
            try:
                effective = status.resolve(
                    self.sources.volatile_status or status.VOLATILE_PATH,
                    self.sources.persistent_status or status.PERSISTENT_PATH,
                    raw_boot_id,
                )
                appliance = effective_to_dict(effective)
                boot_id = raw_boot_id
            except ValueError:
                notes.append("boot_id:invalid")
            except Exception:
                notes.append("status:internal_error")
        if appliance is None:
            appliance = synthetic_unknown()

        try:
            marker = read_rootfs_marker(self.sources.rootfs_marker)
        except Exception:
            marker = RootfsMarker(valid=False, error="internal_error")
        if marker.error:
            notes.append(f"rootfs_marker:{marker.error}")

        try:
            converge, converge_error = read_converge_unit(
                self.sources.systemctl, self.sources.systemctl_timeout
            )
        except Exception:
            converge, converge_error = None, "internal_error"
        if converge_error:
            notes.append(f"converge_unit:{converge_error}")

        try:
            derived = derive(appliance["state"], converge, marker)
        except Exception:
            derived = None
            notes.append("derivation:internal_error")
        if marker.valid and (derived is None or derived.reason != STORAGE_GROWTH_FAILED):
            notes.append("rootfs_marker:not_current_evidence")

        return Snapshot(
            observed_utc=observed_utc,
            boot_id=boot_id,
            appliance=appliance,
            converge_unit=converge,
            rootfs_marker=marker,
            derived=derived,
            notes=tuple(notes),
        )
