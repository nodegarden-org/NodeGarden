"""Read the D4.4.1 auxiliary appliance-network observation safely.

This is presentation evidence, not appliance status.  It can refine an
authoritative D4.0/D4.1 ``starting`` answer into "waiting for network" and can
do nothing else.  In particular, this module has no writer and no state
resolution logic.

The installer owns the record at ``/opt/nodegarden/.appliance-network``.  A
record is accepted only when it is a bounded regular file, is strictly
well-formed, and names the current Linux boot.  Every refusal is represented
as an invalid observation; none raises out of :meth:`Reader.collect`.
"""

from __future__ import annotations

import ipaddress
import os
import re
import stat
from dataclasses import dataclass
from datetime import datetime


SCHEMA = "nodegarden-appliance-network/1"
OBSERVATION_PATH = "/opt/nodegarden/.appliance-network"
BOOT_ID_PATH = "/proc/sys/kernel/random/boot_id"
MAX_BYTES = 1024
MAX_VALUE = 64

WAITING = "waiting_for_network"
READY = "ready"
STATES = (WAITING, READY)
WAIT_REASONS = ("no_lan_address", "ambiguous_lan_address")
READY_REASON = "resolved"

FIELDS = (
    "schema",
    "boot_id",
    "state",
    "reason",
    "hub_address",
    "waiting_since",
    "attempts",
    "updated",
)

_LINE = re.compile(r"([a-z][a-z0-9_]*)=(.*)")
_BOOT_ID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
_UINT = re.compile(r"0|[1-9][0-9]{0,19}")
_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
_FOREIGN_LINE_BREAKS = frozenset("\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")


@dataclass(frozen=True)
class Sources:
    observation: str | os.PathLike[str] = OBSERVATION_PATH
    boot_id: str | os.PathLike[str] = BOOT_ID_PATH


@dataclass(frozen=True)
class Observation:
    valid: bool
    error: str | None = None
    state: str | None = None
    reason: str | None = None
    hub_address: str | None = None
    waiting_since: str | None = None
    attempts: int | None = None
    updated: str | None = None
    boot_id: str | None = None

    @property
    def is_waiting(self) -> bool:
        return self.valid and self.state == WAITING


def _read_regular(path: str | os.PathLike[str], limit: int) -> tuple[bytes | None, str | None]:
    flags = os.O_RDONLY | os.O_NONBLOCK
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None, "absent"
    except OSError:
        return None, "unavailable"
    try:
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return None, "not_regular"
            if info.st_size > limit:
                return None, "oversize"
            raw = os.read(fd, limit + 1)
        except OSError:
            return None, "unavailable"
    finally:
        os.close(fd)
    if len(raw) > limit:
        return None, "oversize"
    return raw, None


def _timestamp(value: str) -> bool:
    if not _TIMESTAMP.fullmatch(value) or value.startswith("0000"):
        return False
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def _usable_ipv4(value: str) -> bool:
    try:
        address = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        return False
    return not (
        address.is_unspecified
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
    )


def parse(text: str, current_boot_id: str) -> Observation:
    """Parse one complete record and reject every ambiguous shape."""

    def refused(code: str) -> Observation:
        return Observation(valid=False, error=code)

    if not _BOOT_ID.fullmatch(current_boot_id):
        return refused("boot_id_unavailable")
    if not text or not text.endswith("\n"):
        return refused("malformed_framing")
    if any(char in _FOREIGN_LINE_BREAKS for char in text):
        return refused("malformed_framing")

    values: dict[str, str] = {}
    comments = 0
    for line in text.split("\n")[:-1]:
        if not (line.isascii() and line.isprintable()):
            return refused("malformed_line")
        if line.startswith("#"):
            if values or comments == 2:
                return refused("malformed_comment")
            comments += 1
            continue
        match = _LINE.fullmatch(line)
        if not match:
            return refused("malformed_line")
        key, value = match.group(1), match.group(2)
        if key not in FIELDS:
            return refused("unknown_key")
        if key in values:
            return refused("duplicate_key")
        if len(value) > MAX_VALUE:
            return refused("value_too_long")
        values[key] = value

    if tuple(values) != FIELDS:
        return refused("missing_or_out_of_order_key")
    if values["schema"] != SCHEMA:
        return refused("unknown_schema")
    if not _BOOT_ID.fullmatch(values["boot_id"]):
        return refused("invalid_boot_id")
    if values["boot_id"] != current_boot_id:
        return refused("stale_boot_id")
    if values["state"] not in STATES:
        return refused("invalid_state")
    if not _UINT.fullmatch(values["attempts"]):
        return refused("invalid_attempts")
    if not _timestamp(values["updated"]):
        return refused("invalid_updated")

    attempts = int(values["attempts"])
    waiting_since = values["waiting_since"]
    if waiting_since and not _timestamp(waiting_since):
        return refused("invalid_waiting_since")

    if values["state"] == WAITING:
        if values["reason"] not in WAIT_REASONS:
            return refused("invalid_reason")
        if values["hub_address"] or not waiting_since or attempts < 1:
            return refused("incoherent")
    else:
        if values["reason"] != READY_REASON:
            return refused("invalid_reason")
        if not _usable_ipv4(values["hub_address"]):
            return refused("invalid_hub_address")

    return Observation(
        valid=True,
        state=values["state"],
        reason=values["reason"],
        hub_address=values["hub_address"] or None,
        waiting_since=waiting_since or None,
        attempts=attempts,
        updated=values["updated"],
        boot_id=values["boot_id"],
    )


class Reader:
    def __init__(self, sources: Sources | None = None) -> None:
        self.sources = sources if sources is not None else Sources()

    def collect(self) -> Observation:
        try:
            boot_raw, boot_error = _read_regular(self.sources.boot_id, 64)
            if boot_raw is None:
                return Observation(valid=False, error=f"boot_id_{boot_error}")
            try:
                boot_text = boot_raw.decode("ascii")
            except UnicodeDecodeError:
                return Observation(valid=False, error="boot_id_undecodable")
            if boot_text.endswith("\n"):
                boot_text = boot_text[:-1]
            if not _BOOT_ID.fullmatch(boot_text):
                return Observation(valid=False, error="boot_id_invalid")

            raw, error = _read_regular(self.sources.observation, MAX_BYTES)
            if raw is None:
                return Observation(valid=False, error=error)
            try:
                text = raw.decode("ascii")
            except UnicodeDecodeError:
                return Observation(valid=False, error="undecodable")
            return parse(text, boot_text)
        except Exception:
            return Observation(valid=False, error="internal_error")
