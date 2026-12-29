"""The NodeGarden Appliance status record — parser, validator and read-model.

D4.0. The reader half of the contract whose writer half is ``lib.sh``.

This module owns the schema, the parser, the validators and the precedence
rules that turn two files plus a boot id into one effective state. It owns
nothing else: no systemd, no HTTP, no recovery, no network, no product copy.

WHY A SECOND IMPLEMENTATION EXISTS

The accepted D3.7 convergence worker is Bash and must stay that way -- it runs
in the one place on the appliance where a new interpreter dependency is least
welcome. So the writer is Bash. The eventual bootstrap service is Python and
needs a read-model with precedence, not just a parser, so the reader is here.

Two implementations of one contract can drift. The constants below are
compared against the Bash ones, field for field and value for value, by
``hub/tests/test_appliance_status_contract.py``. That conformance test is what
keeps the two honest; adding a field on one side fails it until the other side
agrees.

THE PRODUCT INVARIANT THIS MODULE EXISTS TO ENFORCE

    A missing, malformed, unreadable or stale record is ``unknown``.
    It is never ``ready``.

READY is reachable through exactly one code path in :func:`resolve`, and it
requires a structurally valid record that explicitly says ``STATE=ready``,
carried by the volatile tier, stamped with the boot id of the boot doing the
asking. Nothing is inferred, nothing defaults, and there is no branch in which
the absence of a failure becomes evidence of health.

A RECORD IS AN OBSERVATION, NOT LIVE HEALTH

Everything this module returns is a status *record*: what a component observed
and published at ``UPDATED_UTC``. A selected ``ready`` means NodeGarden was
proven ready when that record was published. It does not mean NodeGarden is
healthy now, and nothing here checks. Combining the record with live checks
before telling a user the appliance is usable belongs to D4.1 (decision D-4).

Every entry point takes its paths as arguments. Nothing here reads /run,
/var/lib or /proc on its own, so a test never touches a real appliance path.
"""

from __future__ import annotations

import errno
import os
import re
import stat
from dataclasses import dataclass, field
from datetime import datetime

# ── Schema ─────────────────────────────────────────────────────
SCHEMA = "nodegarden-appliance-status/1"

# ── Canonical paths ────────────────────────────────────────────
# Definitions only; nothing in this module opens them implicitly.
VOLATILE_DIR = "/run/nodegarden-appliance"
VOLATILE_PATH = "/run/nodegarden-appliance/status"
PERSISTENT_DIR = "/var/lib/nodegarden-appliance"
PERSISTENT_PATH = "/var/lib/nodegarden-appliance/status"

# ── Allow-list ─────────────────────────────────────────────────
REQUIRED_KEYS = (
    "SCHEMA", "STATE", "BOOT_ID", "UPDATED_UTC",
    "RETRYABLE", "ACTION_REQUIRED", "DATA_SAFE", "SOURCE",
)
OPTIONAL_KEYS = ("REASON", "DETAIL", "SINCE_UTC")
ALLOWED_KEYS = frozenset(REQUIRED_KEYS + OPTIONAL_KEYS)

# ── Enumerations ───────────────────────────────────────────────
UNKNOWN = "unknown"
PREPARING = "preparing"
WAITING = "waiting"
STARTING = "starting"
READY = "ready"
FAILED = "failed"

STATES = (UNKNOWN, PREPARING, WAITING, STARTING, READY, FAILED)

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

ACTIONS = ("none", "optional", "required")
BOOLEANS = ("true", "false")
TRISTATE = ("true", "false", "unknown")
SOURCES = ("converge", "installer", "bootstrap", "recovery")

# ── Bounds ─────────────────────────────────────────────────────
MAX_BYTES = 4096
MAX_DETAIL = 200
MAX_VALUE = 64

# ── Provenance of an effective state ───────────────────────────
ORIGIN_VOLATILE = "volatile"
ORIGIN_PERSISTENT = "persistent"
ORIGIN_SYNTHETIC = "synthetic"

_LINE = re.compile(r"^([A-Z][A-Z0-9_]*)=(.*)$")
# Always used with ``fullmatch``, never ``match``: ``$`` also matches just
# before a final newline, which let ``"<boot id>\n"`` through (decision P-5).
_BOOT_ID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
_TIMESTAMP_SHAPE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

# Every character ``str.splitlines`` would treat as a line boundary, except the
# one the format uses. A record is framed by LF alone; each of these is refused
# rather than normalised (decision P-4).
_FOREIGN_LINE_BREAKS = frozenset("\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")


class StatusError(Exception):
    """A record that cannot be trusted, with a stable machine-readable code.

    The code exists so a caller can log *why* a record was refused without
    parsing prose, and so tests can assert on the refusal rather than on a
    message that is free to change.
    """

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _clean(value: str) -> bool:
    """Printable **ASCII**, single-line, and not padded.

    ``str.isprintable()`` is false for every control character including
    newline and carriage return, which is what refuses injection outright
    rather than escaping it.

    ``str.isascii()`` is the other half, and it is a deliberate product rule
    rather than an implementation shortcut. Every value in this record is
    machine diagnostic text: enums, digests, timestamps, and a bounded DETAIL
    written by the convergence path for an operator or a log. None of it is
    localized human copy -- that is derived later, by presentation layers, from
    STATE and REASON. Restricting the record to ASCII means the Bash writer
    (which pins ``LC_ALL=C`` and tests ``[:print:]``, so it can only ever emit
    ASCII) and this reader agree exactly, with no locale in the contract at
    all. See P-1 in the D4.0 review.

    An empty string is legal here -- emptiness is decided per key, because
    ``DETAIL=`` is ambiguous while an absent DETAIL is not.
    """
    if value != value.strip(" "):
        return False
    if not value.isascii():
        return False
    return value.isprintable() or value == ""


def _valid_timestamp(value: str) -> bool:
    """Strict RFC-3339-in-UTC, calendar included, years 0001-9999.

    The shape check alone would accept 2026-02-30. ``strptime`` rejects it,
    and the Bash side round-trips through ``date -u -d`` to reach the same
    answer, so a record either implementation accepts the other accepts too.

    Year 0000 is the one place the two disagreed: GNU ``date`` accepts and
    round-trips it, while ``datetime`` has ``MINYEAR = 1``. The ratified range
    is 0001-9999 and the Bash side now rejects year 0000 explicitly. The
    four-digit shape supplies the upper bound. See P-2 in the D4.0 review.
    """
    if not _TIMESTAMP_SHAPE.match(value):
        return False
    if value[:4] == "0000":
        return False
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def valid_field(key: str, value: str) -> bool:
    """One answer to 'is this a legal value', for every key in the allow-list."""
    if not _clean(value):
        return False
    limit = MAX_DETAIL if key == "DETAIL" else MAX_VALUE
    if len(value) > limit:
        return False
    if key == "SCHEMA":
        return value == SCHEMA
    if key == "STATE":
        return value in STATES
    if key == "REASON":
        return value in REASONS
    if key == "ACTION_REQUIRED":
        return value in ACTIONS
    if key == "RETRYABLE":
        return value in BOOLEANS
    if key == "DATA_SAFE":
        return value in TRISTATE
    if key == "SOURCE":
        return value in SOURCES
    if key == "BOOT_ID":
        return bool(_BOOT_ID.fullmatch(value))
    if key in ("UPDATED_UTC", "SINCE_UTC"):
        return _valid_timestamp(value)
    if key == "DETAIL":
        # Bounded and clean above; a DETAIL that is present must say something.
        return value != ""
    return False


def coherent(state: str, reason: str | None, data_safe: str) -> bool:
    """Cross-field rules.

    ``failed`` without a reason is an alarm with no diagnosis and no sentence
    the product could show. ``ready`` with a reason is a contradiction: every
    code in this vocabulary is a fault, and a record saying the appliance was
    proven ready when it was published cannot also name one -- a writer forgot
    to clear a field and a reader would have to guess which half to believe.

    ``unknown`` with a ``DATA_SAFE`` other than ``unknown`` is a contradiction
    as well (decision D-6). ``unknown`` asserts nothing, so it cannot assert
    that data is safe or unsafe. Such a record is refused, never normalised.
    The Bash writer refuses the same combination, and this check does not rely
    on it, so a record written by anything else is held to the same rule.
    """
    if state == FAILED and not reason:
        return False
    if state == READY and reason:
        return False
    if state == UNKNOWN and data_safe != UNKNOWN:
        return False
    return True


def _check_framing(text: str) -> None:
    """Refuse any framing other than the one the Bash writer emits.

    A record is lines, each terminated by exactly one LF, the last one
    included. ``str.splitlines`` would quietly accept CRLF, a lone CR, VT, FF,
    the FS/GS/RS separators, NEL, U+2028 and U+2029 as line breaks, and would
    parse a record whose final newline is missing -- including one cut off in
    the middle of its last line, where the truncated value can still be legal.
    None of those is a record the writer produced, so each is refused here,
    before a single line is interpreted (decision P-4).

    An empty text passes framing and is refused afterwards for its missing
    keys.
    """
    if text == "":
        return
    if not text.endswith("\n"):
        raise StatusError("malformed_framing", "record does not end with LF")
    for offset, char in enumerate(text):
        if char in _FOREIGN_LINE_BREAKS:
            raise StatusError(
                "malformed_framing",
                f"U+{ord(char):04X} line break at offset {offset}",
            )


@dataclass(frozen=True)
class Record:
    """One structurally valid status record. Construction implies validity."""

    state: str
    boot_id: str
    updated_utc: str
    retryable: str
    action_required: str
    data_safe: str
    source: str
    reason: str | None = None
    detail: str | None = None
    since_utc: str | None = None

    @property
    def is_ready(self) -> bool:
        """The record says ``ready``: readiness was proven when it was published."""
        return self.state == READY


def parse(text: str) -> Record:
    """Parse an allow-listed KEY=VALUE record, or raise :class:`StatusError`.

    The record is data. It is never sourced and never evaluated, so a status
    file cannot run a command no matter who wrote it.

    Framing is checked first and is exact: LF-terminated lines only, the final
    LF required. See :func:`_check_framing`.

    Unknown keys, duplicate keys, malformed lines, missing required keys and
    illegal values are all refusals rather than warnings. An unknown key is
    refused rather than ignored for the same reason the payload pins refuse
    one: a misspelled DATA_SAFE must not silently become a record that claims
    nothing about data safety.
    """
    if len(text.encode("utf-8", "surrogatepass")) > MAX_BYTES:
        raise StatusError("oversize", f"record exceeds {MAX_BYTES} bytes")
    _check_framing(text)

    fields: dict[str, str] = {}
    # Framing guarantees every line ends in LF, so the last element of the
    # split is the empty remainder after the final LF and is not a line.
    for lineno, line in enumerate(text.split("\n")[:-1], start=1):
        if line == "":
            continue
        if line.startswith("#"):
            # Ignored, not unchecked: the whole record is printable ASCII,
            # comments included.
            if not (line.isascii() and line.isprintable()):
                raise StatusError("malformed_line", f"line {lineno}")
            continue
        match = _LINE.match(line)
        if not match:
            raise StatusError("malformed_line", f"line {lineno}")
        key, value = match.group(1), match.group(2)
        if key not in ALLOWED_KEYS:
            raise StatusError("unknown_key", f"{key} at line {lineno}")
        if key in fields:
            raise StatusError("duplicate_key", f"{key} at line {lineno}")
        if not valid_field(key, value):
            raise StatusError("invalid_value", f"{key} at line {lineno}")
        fields[key] = value

    for key in REQUIRED_KEYS:
        if key not in fields:
            raise StatusError("missing_key", key)

    if not coherent(fields["STATE"], fields.get("REASON"), fields["DATA_SAFE"]):
        raise StatusError("incoherent", fields["STATE"])

    return Record(
        state=fields["STATE"],
        boot_id=fields["BOOT_ID"],
        updated_utc=fields["UPDATED_UTC"],
        retryable=fields["RETRYABLE"],
        action_required=fields["ACTION_REQUIRED"],
        data_safe=fields["DATA_SAFE"],
        source=fields["SOURCE"],
        reason=fields.get("REASON"),
        detail=fields.get("DETAIL"),
        since_utc=fields.get("SINCE_UTC"),
    )


@dataclass(frozen=True)
class ReadResult:
    """What one tier had to say. Exactly one of record/error is set."""

    record: Record | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.record is not None


def read_record(path: str | os.PathLike[str]) -> ReadResult:
    """Read and parse one tier. Never raises, never blocks, never follows a link.

    Only a regular file is ever parsed. Everything else -- symlink, FIFO,
    directory, block or character device, socket -- is refused, and refusal
    resolves to ``unknown`` upstream. A status record is a small regular file;
    anything else at that path is either a bug or someone's idea.

    THREE PROPERTIES, EACH LOAD-BEARING

    ``O_NOFOLLOW`` refuses a symlink outright. Reading through one would let
    whoever planted it choose what this process reads, and the bootstrap
    service that will call this runs unattended.

    ``O_NONBLOCK`` is what keeps this call from hanging. ``open(O_RDONLY)`` on
    a FIFO blocks until a writer appears -- forever, if none ever does -- and
    ``O_NOFOLLOW`` does nothing about that. A FIFO at the status path would
    otherwise wedge the reader permanently, with no timeout and no error: the
    one component whose whole job is to stay answerable when everything else
    has failed would go silent instead. On a regular file the flag is a no-op.

    ``fstat`` on the *descriptor* -- not a ``stat`` on the path -- is what
    closes the race. A pre-open path check can be invalidated between the check
    and the open; validating the thing actually opened cannot be. If the
    descriptor is not a regular file, it is closed unread.

    The read is bounded before parsing, so a reader's work stays constant no
    matter what is on disk.
    """
    try:
        fd = os.open(
            path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        )
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EMLINK):
            return ReadResult(error="symlink")
        if exc.errno == errno.ENOENT:
            return ReadResult(error="absent")
        # A socket gives ENXIO here; everything else that cannot be opened is
        # equally not a record.
        return ReadResult(error="unreadable")

    try:
        try:
            mode = os.fstat(fd).st_mode
        except OSError:
            return ReadResult(error="unreadable")
        if not stat.S_ISREG(mode):
            return ReadResult(error="not_regular")
        try:
            raw = os.read(fd, MAX_BYTES + 1)
        except OSError:
            return ReadResult(error="unreadable")
    finally:
        os.close(fd)

    if len(raw) > MAX_BYTES:
        return ReadResult(error="oversize")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return ReadResult(error="undecodable")
    try:
        return ReadResult(record=parse(text))
    except StatusError as exc:
        return ReadResult(error=exc.code)


@dataclass(frozen=True)
class Effective:
    """The status record this boot's evidence selects -- not live health.

    ``state`` is always one of :data:`STATES`. ``origin`` says which tier
    supplied it, or ``synthetic`` when the reader had to fall back to
    ``unknown``. ``history`` carries a valid record that does not establish the
    current state -- one from a different boot, or a same-boot persistent
    record that is not latched -- for display as "earlier, the appliance was X"
    and never as current health.

    A selected ``ready`` is a point-in-time observation made at ``updated_utc``
    by ``source`` (decision D-4). Nothing in this module re-checks it, so a
    product surface must not present it as "usable right now" without the live
    checks D4.1 owns.

    ``action_required`` and ``retryable`` are ``None`` whenever ``state`` is
    ``unknown`` (decision D-5). Unknown means those properties are not known;
    ``"none"`` and ``"false"`` would be claims. ``data_safe`` is ``"unknown"``
    whenever ``state`` is ``unknown`` (decision D-6): synthesised that way, or
    read from a record that coherence only accepts with ``DATA_SAFE=unknown``.
    """

    state: str
    origin: str
    reason: str | None = None
    action_required: str | None = None
    retryable: str | None = None
    data_safe: str = UNKNOWN
    source: str | None = None
    detail: str | None = None
    since_utc: str | None = None
    updated_utc: str | None = None
    history: Record | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_ready(self) -> bool:
        """The selected record says ``ready``.

        A point-in-time observation, not a live health check: readiness was
        proven at ``updated_utc``, which says nothing about whether it holds now.
        """
        return self.state == READY


def _from_record(record: Record, origin: str, notes: tuple[str, ...]) -> Effective:
    # D-5. The format requires RETRYABLE and ACTION_REQUIRED on every record,
    # `unknown` included, so their presence in an `unknown` record is not
    # knowledge and is not passed on. `data_safe` needs no such gate: D-6
    # refuses an `unknown` record whose DATA_SAFE is anything but `unknown`.
    asserted = record.state != UNKNOWN
    return Effective(
        state=record.state,
        origin=origin,
        reason=record.reason,
        action_required=record.action_required if asserted else None,
        retryable=record.retryable if asserted else None,
        data_safe=record.data_safe,
        source=record.source,
        detail=record.detail,
        since_utc=record.since_utc,
        updated_utc=record.updated_utc,
        notes=notes,
    )


def resolve(
    volatile_path: str | os.PathLike[str],
    persistent_path: str | os.PathLike[str],
    boot_id: str,
) -> Effective:
    """Turn two tiers plus the current boot id into one effective state.

    Precedence, in order:

    1. A valid volatile record stamped with ``boot_id`` is authoritative and
       may establish any of the six states, including READY. It is the most
       recent current-boot observation.

       Except (decision D-3): a current ``unknown`` does not hide a valid
       same-boot persistent FAILED. ``unknown`` says only that the writer does
       not know; a proven failure is more information, not less, so it stays
       effective until a current record states something specific.
    2. A valid persistent record stamped with ``boot_id`` may establish the
       current state **only when it is FAILED**. This is deliberately latched
       negative evidence.
    3. Anything else is ``unknown``. A valid record from a different boot is
       attached as ``history`` and never establishes current state -- not even
       FAILED.

    WHY RULE 2 LATCHES ONLY FAILED

    A matching BOOT_ID proves that a state was true at some earlier moment of
    this boot. It does not prove the state is still live. FAILED is the one
    state for which that distinction does not matter: a recorded failure
    happened, and if anything had recovered since, the volatile tier would say
    so with a specific state and rule 1 would have won. ``preparing``,
    ``waiting`` and ``starting`` are transient by nature, so a persisted copy
    of one is a claim about the past being presented as the present. ``ready``
    is barred outright: a persisted ``ready`` is an old observation, and
    readiness is never latched.

    Ratified as decisions D-1 and D-3; see
    docs/distribution/APPLIANCE_STATUS_CONTRACT.md.

    ``boot_id`` is injected, never read from /proc here, so a test can pin it.
    It must be the canonical form and nothing else. Nothing is stripped, so a
    trailing LF or CR or surrounding whitespace is a ``ValueError`` (decision
    P-5); a caller reading the kernel's boot_id file removes its newline first.
    """
    if not _BOOT_ID.fullmatch(boot_id):
        raise ValueError("boot_id is not a canonical lowercase dashed UUID")

    volatile = read_record(volatile_path)
    persistent = read_record(persistent_path)
    notes: list[str] = []

    if volatile.error:
        notes.append(f"volatile:{volatile.error}")
    if persistent.error:
        notes.append(f"persistent:{persistent.error}")

    same_boot_persistent = (
        persistent.record
        if persistent.record is not None and persistent.record.boot_id == boot_id
        else None
    )
    latched_failure = (
        same_boot_persistent
        if same_boot_persistent is not None and same_boot_persistent.state == FAILED
        else None
    )

    # 1. Current-boot volatile evidence. The only path to READY.
    if volatile.record is not None:
        if volatile.record.boot_id == boot_id:
            if volatile.record.state != UNKNOWN or latched_failure is None:
                return _from_record(volatile.record, ORIGIN_VOLATILE, tuple(notes))
            # D-3. `unknown` is insufficient information, not a recovery. It
            # must not clear a failure this boot already proved.
            notes.append("volatile:unknown_yields_to_latched_failure")
            return _from_record(latched_failure, ORIGIN_PERSISTENT, tuple(notes))
        notes.append("volatile:stale_boot_id")

    # 2. Current-boot persistent evidence, and only as latched negative
    #    evidence. FAILED is the single state that survives the trip through
    #    the persistent tier, because it is the only one that stays true after
    #    the fact: a failure that was recorded happened, and nothing since has
    #    said otherwise. Every other state is transient. A same BOOT_ID proves
    #    only that `preparing`/`waiting`/`starting` were true at some earlier
    #    moment of this boot -- not that they are true now -- and `ready` is
    #    barred outright because readiness is never latched.
    if same_boot_persistent is not None:
        if latched_failure is not None:
            return _from_record(latched_failure, ORIGIN_PERSISTENT, tuple(notes))
        notes.append("persistent:transient_state_not_latched")
        return Effective(
            state=UNKNOWN,
            origin=ORIGIN_SYNTHETIC,
            history=same_boot_persistent,
            notes=tuple(notes),
        )

    # 3. Absence, invalidity and staleness all land here. Never READY, and --
    #    unlike rule 2 -- never FAILED either: a prior boot's failure says
    #    nothing about this one.
    history = persistent.record
    if history is not None:
        notes.append("persistent:stale_boot_id")
    return Effective(
        state=UNKNOWN,
        origin=ORIGIN_SYNTHETIC,
        history=history,
        notes=tuple(notes),
    )
