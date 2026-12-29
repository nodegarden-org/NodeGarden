"""OTA protocol v1 wire codec (F1-B1A).

The executable form of the closed-Alpha F1-B0 contract,
``docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md`` §4.2–§4.5 and §4.3
(fingerprint). It is pure: no database, MQTT, clock or global state.

What it does:

* ``parse(channel, data)`` applies the three checks of §4.2 in order: the
  channel's byte cap, the canonical encoding (§4.2.1) and the schema (§4.2.2,
  §4.2.3, the field tables of §4.5). It never raises on bad input; it returns a
  ``Result`` whose ``error`` and ``field`` say exactly what was refused.
* ``encode(channel, message)`` writes canonical bytes and returns them only if
  they parse back as a valid message; otherwise it raises ``ProtocolError``.
* ``fingerprint(...)`` / ``verify_ota_fingerprint(...)`` implement §4.3.
* ``event_digest(...)`` is the ``payload_sha256`` of a durable event (§4.3,
  §4.5.7): SHA-256 of its canonical bytes.

Only protocol version 1 exists: ``session_v`` and ``ota_v`` must be 1. The
canonical rule is applied to the whole input before any schema rule, and the
schema is checked in one fixed order so that this module and the firmware
codec (``firmware/src/ota/protocol_v1.cpp``) report the same error and field
for the same bytes. Both are tested against the shared vectors in
``firmware/test/vectors/ota_protocol_v1.txt``.

Check order (identical in both codecs):

1. ``len(data) > cap`` → ``too_large``.
2. Not in the canonical grammar → ``noncanonical`` (field ``""``). The
   grammar: one object; members sorted strictly by key bytes (so no
   duplicates); strings of printable ASCII without ``"`` or ``\\``; integers
   ``0`` or ``[1-9][0-9]*``; ``true``/``false``; arrays of integers only;
   objects nested at most two deep; no whitespace, no ``null``, nothing after
   the object.
   More than ``MAX_MEMBERS`` members (nested ones and objects counted; no v1
   message has more than 42) → ``unknown_field`` (field ``""``). The firmware
   stores at most that many, so this is checked before the discriminator,
   which a larger message may hold beyond the stored ones.
3. The message kind from its discriminator (``msg`` on session channels,
   ``cmd`` and then ``status`` on the status channel, ``cmd`` on the command
   channel). Absent, not a string or not a kind of that channel →
   ``unknown_message`` naming the discriminator.
4. The variant (§4.2.2), from the raw discriminator value only.
5. Every member in document order: not listed for the variant →
   ``unknown_field``; wrong JSON type (including an object where a value is
   listed, or the reverse) → ``wrong_type``; an empty nested object →
   ``bad_value``; ``session_v``/``ota_v`` other than 1 →
   ``unsupported_version``; outside its domain → ``bad_value``.
6. Every required field of the variant, in table order → ``missing_field``.
7. The message's cross-field rules, in order → ``bad_value`` naming the rule.

A refused field path is reported truncated to ``FIELD_MAX`` bytes, the
firmware's diagnostic buffer; only an unknown key can be that long.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field as dataclass_field
from typing import Any, Callable

PROTOCOL_VERSION = 1

# Channel → canonical byte cap (§4.2.4). The caller picks the channel from the
# MQTT topic; topic/payload node_id matching belongs to the transport (§4.1).
CHANNEL_CAPS = {"hello": 1536, "grant": 768, "cmd": 768, "status": 768}

# Bounds shared with the firmware codec (canonical_json.h kMaxMembers,
# protocol_v1.h kFieldMax - 1); see the check order above.
MAX_MEMBERS = 64
FIELD_MAX = 47

TOO_LARGE = "too_large"
NONCANONICAL = "noncanonical"
UNKNOWN_MESSAGE = "unknown_message"
UNKNOWN_FIELD = "unknown_field"
MISSING_FIELD = "missing_field"
WRONG_TYPE = "wrong_type"
BAD_VALUE = "bad_value"
UNSUPPORTED_VERSION = "unsupported_version"
UNENCODABLE = "unencodable"  # encode() only: a value JSON v1 cannot carry

# ── Closed token sets (§4.2.3) ────────────────────────────────────────────
TOKENS: dict[str, tuple[str, ...]] = {
    "hello_reason": ("connect", "retry", "refresh"),
    "reset_reason": ("poweron", "ext", "sw", "panic", "int_wdt", "task_wdt",
                     "wdt", "deepsleep", "brownout", "sdio", "unknown"),
    "img_state": ("valid", "pending_verify", "new", "invalid", "aborted",
                  "undefined", "no_entry", "error"),
    "journal_state": ("absent", "initializing", "idle", "active", "unresolved",
                      "degraded", "external_change", "exhausted",
                      "protocol_error", "corrupt", "conflict", "inconsistent",
                      "unreadable", "read_error"),
    "phase": ("admit_requested", "authorized", "verified", "selected", "trial",
              "confirmed", "done_failed", "done_rolled_back", "unresolved"),
    "unresolved_reason": ("journal_degraded", "switch_ambiguous",
                          "foreign_otadata", "identity_mismatch",
                          "selection_contradiction", "unclassified"),
    "fence": ("regressed", "conflict"),
    "executor": ("absent", "test_fake", "ready"),
    "registration": ("active", "removed", "unknown", "recovery_pending"),
    "authority": ("ok", "fenced_regressed", "fenced_conflict", "quarantined"),
    "baseline_kind": ("automatic", "operator"),
    "baseline_from": ("absent", "degraded", "external_change", "unresolved",
                      "exhausted", "corrupt", "conflict", "inconsistent",
                      "protocol_error"),
    "decision": ("authorized", "refused"),
    "admission_refusal": ("unknown_operation", "binding_mismatch",
                          "operation_not_admissible", "transport_closed",
                          "dispatch_expired", "registration_changed",
                          "authority_fenced", "session_mismatch", "gate_closed",
                          "source_mismatch", "nonce_reused",
                          "artifact_unavailable", "already_admitted",
                          "admission_conflict"),
    "failed_phase": ("admission", "download", "verify", "switch"),
    "failed_reason": ("not_authorized", "admission_timeout",
                      "admission_interrupted", "generation_replaced",
                      "journal_write_failed", "http_error", "short_body",
                      "write_failed", "install_timeout", "interrupted",
                      "checksum_mismatch", "image_invalid", "readback_mismatch",
                      "noncanonical_image", "target_label_mismatch",
                      "incompatible_target_protocol", "otadata_changed",
                      "interrupted_before_switch", "switch_rejected"),
    "rollback_reason": ("trial_reset", "trial_rejected", "not_confirmed",
                        "fallback_boot", "rollback_unspecified"),
    "dest_img_state": ("pending_verify", "aborted", "invalid", "not_intact"),
    "reject_reason": ("protocol_unsupported", "protocol_invalid",
                      "fingerprint_invalid", "fingerprint_conflict",
                      "stale_operation", "ota_in_progress", "journal_not_ready",
                      "target_mismatch", "image_too_large", "url_invalid",
                      "running_image_unconfirmed", "executor_absent",
                      "storage_insufficient", "journal_write_failed",
                      "otadata_precondition", "record_seq_reserve",
                      "rng_unavailable", "identity_unavailable"),
    "disposition": ("applied", "retained", "superseded", "orphan",
                    "rejected_protocol", "conflict", "awaiting_predecessor"),
}

# Which `failed` reason belongs to which phase (§4.2.3).
FAILED_REASONS_BY_PHASE: dict[str, tuple[str, ...]] = {
    "admission": ("not_authorized", "admission_timeout",
                  "admission_interrupted", "generation_replaced",
                  "journal_write_failed"),
    "download": ("http_error", "short_body", "write_failed", "install_timeout",
                 "interrupted", "generation_replaced", "journal_write_failed"),
    "verify": ("checksum_mismatch", "image_invalid", "readback_mismatch",
               "noncanonical_image", "target_label_mismatch",
               "incompatible_target_protocol", "otadata_changed",
               "install_timeout", "generation_replaced",
               "journal_write_failed"),
    "switch": ("install_timeout", "generation_replaced",
               "interrupted_before_switch", "switch_rejected"),
}

DURABLE_EVENTS = ("accepted", "installed", "confirmed", "rolled_back", "failed")


class ProtocolError(ValueError):
    """``encode`` refused: ``code`` is one of the error constants above."""

    def __init__(self, code: str, field: str):
        super().__init__(f"{code}: {field}" if field else code)
        self.code = code
        self.field = field


@dataclass(frozen=True)
class Result:
    """The outcome of ``parse``. ``ok`` ⇔ ``error is None``."""

    error: str | None = None
    field: str = ""
    kind: str = ""
    variant: str = ""
    message: dict[str, Any] = dataclass_field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.error is None


# ── 1. Canonical grammar (§4.2.1) ─────────────────────────────────────────

class _NonCanonical(Exception):
    pass


def _parse_canonical(data: bytes) -> dict[str, Any]:
    """Return the object if ``data`` is canonical, else raise _NonCanonical.

    A recognizer for exactly the canonical forms, so "parse, re-serialise and
    compare" (§4.2.1) and this scan accept the same inputs.
    """
    n = len(data)

    def peek(i: int) -> int:
        if i >= n:
            raise _NonCanonical
        return data[i]

    def string(i: int) -> tuple[str, int]:
        if peek(i) != 0x22:
            raise _NonCanonical
        j = i + 1
        while True:
            c = peek(j)
            if c == 0x22:
                return data[i + 1:j].decode("ascii"), j + 1
            if c < 0x20 or c > 0x7E or c == 0x5C:
                raise _NonCanonical
            j += 1

    def integer(i: int) -> tuple[int, int]:
        c = peek(i)
        if c == 0x30:
            if i + 1 < n and 0x30 <= data[i + 1] <= 0x39:
                raise _NonCanonical
            return 0, i + 1
        if not 0x31 <= c <= 0x39:
            raise _NonCanonical
        j = i
        while j < n and 0x30 <= data[j] <= 0x39:
            j += 1
        return int(data[i:j]), j

    def array(i: int) -> tuple[list[int], int]:
        i += 1  # '['
        out: list[int] = []
        if peek(i) == 0x5D:
            return out, i + 1
        while True:
            v, i = integer(i)
            out.append(v)
            c = peek(i)
            if c == 0x2C:
                i += 1
            elif c == 0x5D:
                return out, i + 1
            else:
                raise _NonCanonical

    def obj(i: int, depth: int) -> tuple[dict[str, Any], int]:
        if peek(i) != 0x7B:
            raise _NonCanonical
        i += 1
        out: dict[str, Any] = {}
        if peek(i) == 0x7D:
            return out, i + 1
        prev: str | None = None
        while True:
            key, i = string(i)
            if prev is not None and not prev < key:
                raise _NonCanonical  # unsorted or duplicate key
            prev = key
            if peek(i) != 0x3A:
                raise _NonCanonical
            i += 1
            c = peek(i)
            if c == 0x22:
                val, i = string(i)
            elif c == 0x7B:
                if depth >= 2:
                    raise _NonCanonical
                val, i = obj(i, depth + 1)
            elif c == 0x5B:
                val, i = array(i)
            elif data.startswith(b"true", i):
                val, i = True, i + 4
            elif data.startswith(b"false", i):
                val, i = False, i + 5
            else:
                val, i = integer(i)
            out[key] = val
            c = peek(i)
            if c == 0x2C:
                i += 1
            elif c == 0x7D:
                return out, i + 1
            else:
                raise _NonCanonical

    result, end = obj(0, 1)
    if end != n:
        raise _NonCanonical
    return result


def _write_canonical(obj: dict[str, Any], depth: int = 1, path: str = "") -> str:
    """Canonical text of ``obj``; raises ProtocolError(UNENCODABLE)."""
    parts = []
    for key in sorted(obj):
        val = obj[key]
        here = f"{path}{key}"
        if not isinstance(key, str) or not _printable(key):
            raise ProtocolError(UNENCODABLE, here)
        if type(val) is bool:
            text = "true" if val else "false"
        elif type(val) is int and val >= 0:
            text = str(val)
        elif type(val) is str and _printable(val):
            text = f'"{val}"'
        elif type(val) is list and all(type(v) is int and v >= 0 for v in val):
            text = "[" + ",".join(str(v) for v in val) + "]"
        elif type(val) is dict and depth < 2:
            text = _write_canonical(val, depth + 1, here + ".")
        else:
            raise ProtocolError(UNENCODABLE, here)
        parts.append(f'"{key}":{text}')
    return "{" + ",".join(parts) + "}"


def _printable(s: str) -> bool:
    return all(0x20 <= ord(c) <= 0x7E and c not in '"\\' for c in s)


# ── 2. Value domains (§4.2.3) ─────────────────────────────────────────────

def _hex(s: str, n: int) -> bool:
    return len(s) == n and all(c in "0123456789abcdef" for c in s)


def _hex_nonzero(s: str, n: int) -> bool:
    return _hex(s, n) and s != "0" * n


def _prefixed(prefix: str) -> Callable[[str], bool]:
    return lambda s: s.startswith(prefix) and _hex_nonzero(s[len(prefix):], 32)


_LABEL_REST = set("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz._+-")
_ALNUM = set("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")


def _label(maxlen: int) -> Callable[[str], bool]:
    return lambda s: (1 <= len(s) <= maxlen and s[0] in _ALNUM
                      and all(c in _LABEL_REST for c in s))


def _target(s: str) -> bool:
    return 1 <= len(s) <= 16 and all(c in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in s)


def _host(h: str) -> bool:
    """DNS labels or dotted IPv4, ≤ 63 bytes of [a-z0-9.-] (§4.2.3 `url`).

    Interpretation: a host made only of digits and dots must be a dotted IPv4
    address (four octets 0–255, no leading zero); any other host is DNS
    labels of 1–63 bytes of [a-z0-9-] that neither start nor end with '-'.
    """
    if not 1 <= len(h) <= 63 or not all(c in "abcdefghijklmnopqrstuvwxyz0123456789.-" for c in h):
        return False
    labels = h.split(".")
    if all(c in "0123456789." for c in h):
        return len(labels) == 4 and all(
            1 <= len(p) <= 3 and (p == "0" or p[0] != "0") and int(p) <= 255
            for p in labels)
    return all(1 <= len(p) <= 63 and p[0] != "-" and p[-1] != "-" for p in labels)


_URL_PATH = "/api/ota/artifacts/"


def _url(s: str) -> bool:
    if len(s) > 163 or not s.startswith("http://"):
        return False
    rest = s[len("http://"):]
    slash = rest.find("/")
    if slash < 0:
        return False
    hostport, path = rest[:slash], rest[slash:]
    host, sep, port = hostport.partition(":")
    if sep and not (re.fullmatch(r"[1-9][0-9]{0,4}", port) and int(port) <= 65535):
        return False
    if not _host(host):
        return False
    return (path.startswith(_URL_PATH) and path.endswith(".bin")
            and len(path) == len(_URL_PATH) + 64 + 4
            and _hex(path[len(_URL_PATH):-4], 64))


def _int_range(lo: int, hi: int) -> Callable[[int], bool]:
    return lambda v: lo <= v <= hi


def _set(lo_len: int, hi_len: int, lo: int, hi: int) -> Callable[[list[int]], bool]:
    def check(v: list[int]) -> bool:
        return (lo_len <= len(v) <= hi_len and all(lo <= x <= hi for x in v)
                and all(a < b for a, b in zip(v, v[1:])))
    return check


# domain name → (JSON type, value check)
_DOMAINS: dict[str, tuple[type, Callable[[Any], bool]]] = {
    "node_id": (str, lambda s: len(s) == 6 and _hex(s, 6)),
    "hex128": (str, lambda s: _hex_nonzero(s, 32)),
    "gen_id": (str, _prefixed("gen_")),
    "adm_id": (str, _prefixed("adm_")),
    "bsl_id": (str, _prefixed("bsl_")),
    "cmd_id": (str, lambda s: s.startswith("cmd_") and _hex_nonzero(s[4:], 16)),
    "sha256": (str, lambda s: _hex(s, 64)),
    "version_label": (str, _label(32)),
    "build_label": (str, _label(40)),
    "target": (str, _target),
    "slot": (str, lambda s: s in ("ota_0", "ota_1")),
    "url": (str, _url),
    "u31": (int, _int_range(0, 2147483647)),
    "pos31": (int, _int_range(1, 2147483647)),
    "u32pos": (int, _int_range(1, 4294967295)),
    "ver": (int, _int_range(1, 255)),
    "window_s": (int, _int_range(1, 86400)),
    "event_seq": (int, _int_range(1, 3)),
    "bool": (bool, lambda v: True),
    "ver_set": (list, _set(1, 1, 1, 1)),  # §0.5 item 1: exactly [1] in the Alpha
    "seq_set0": (list, _set(0, 3, 1, 3)),
    "seq_set1": (list, _set(1, 3, 1, 3)),
}
for _name, _toks in TOKENS.items():
    _DOMAINS["tok:" + _name] = (str, (lambda t: lambda s: s in t)(_toks))

_VERSION_FIELDS = ("session_v", "ota_v")


# ── 3. Message tables (§4.5) ──────────────────────────────────────────────

@dataclass(frozen=True)
class _Field:
    path: str
    domain: str          # a _DOMAINS key, '="text"' or '=n'
    variants: tuple[str, ...] | None  # None = every variant
    required: bool


def _f(path: str, domain: str, presence: str) -> _Field:
    """``presence`` as in the contract tables: 'all: req', 'txn: opt', …"""
    where, kind = (p.strip() for p in presence.split(":"))
    return _Field(path, domain, None if where == "all" else (where,), kind == "req")


@dataclass(frozen=True)
class _Kind:
    name: str
    channel: str
    variants: tuple[str, ...]
    fields: tuple[_Field, ...]
    objects: tuple[str, ...] = ()
    rules: tuple[Callable[[dict[str, Any], str], str | None], ...] = ()


def _common_ota(status: str | None) -> list[_Field]:
    head = [_f("cmd", '="ota"', "all: req")]
    if status is not None:
        head.append(_f("status", f'="{status}"', "all: req"))
    return head + [
        _f("ota_v", "ver", "all: req"),
        _f("command_id", "cmd_id", "all: req"),
        _f("node_generation", "gen_id", "all: req"),
        _f("op_seq", "pos31", "all: req"),
    ]


def _session_head(msg: str) -> list[_Field]:
    return [
        _f("msg", f'="{msg}"', "all: req"),
        _f("session_v", "ver", "all: req"),
        _f("node_id", "node_id", "all: req"),
        _f("boot_id", "hex128", "all: req"),
        _f("conn_seq", "pos31", "all: req"),
    ]


# hello cross-field rules (§4.5.1 conditional rules; variant definition §4.5.1
# and the derived journal states of §7.4). Each returns its rule id on failure.
_SELECTED_STATES = ("initializing", "idle", "active", "unresolved", "degraded",
                    "external_change", "exhausted", "protocol_error")
_ASSOC_CORE = ("assoc.node_generation", "assoc.generation_ordinal",
               "assoc.grant_rev", "assoc.baseline_id")


def _r_cfg_pair(m: dict[str, Any], v: str) -> str | None:
    if ("cfg.node_generation" in m) != ("cfg.config_version" in m):
        return "hello.cfg_pair"
    return None


def _r_assoc(m: dict[str, Any], v: str) -> str | None:
    if m["journal.state"] in _SELECTED_STATES:
        ok = all(p in m for p in _ASSOC_CORE)
    else:
        ok = not any(p.startswith("assoc.") for p in m)
    return None if ok else "hello.assoc"


def _r_running_identity(m: dict[str, Any], v: str) -> str | None:
    if ("running.app_sha256" in m) != ("running.image_len" in m):
        return "hello.running_identity"
    return None


def _r_op_seq_mark(m: dict[str, Any], v: str) -> str | None:
    state, present = m["journal.state"], "journal.op_seq_mark" in m
    if state in ("absent", "corrupt", "unreadable", "read_error") and present:
        return "hello.op_seq_mark"
    if (state in _SELECTED_STATES or state == "conflict") and not present:
        return "hello.op_seq_mark"
    return None  # inconsistent: a mark may or may not be known


def _r_problem(m: dict[str, Any], v: str) -> str | None:
    if ("journal.problem" in m) != (m["journal.state"] == "unresolved"):
        return "hello.problem"
    return None


def _r_txn_state(m: dict[str, Any], v: str) -> str | None:
    state = m["journal.state"]
    if v == "txn" and state not in ("active", "unresolved", "degraded"):
        return "hello.txn_state"
    if v == "idle" and state in ("active", "unresolved"):
        return "hello.txn_state"
    return None


def _r_phase_state(m: dict[str, Any], v: str) -> str | None:
    if v != "txn":
        return None
    state, phase = m["journal.state"], m["journal.phase"]
    if (state == "active" and phase == "unresolved") or (state == "unresolved" and phase != "unresolved"):
        return "hello.phase_state"
    return None


def _r_pending_admit(m: dict[str, Any], v: str) -> str | None:
    if v == "txn" and m["journal.phase"] == "admit_requested" and m["journal.pending"] != []:
        return "hello.pending_admit"
    return None


def _r_grant_unknown(m: dict[str, Any], v: str) -> str | None:
    if m["registration"] == "unknown" and (m["grant_rev"] != 0 or "ota_v" in m):
        return "grant.unknown_stateless"
    return None


def _r_failed_reason(m: dict[str, Any], v: str) -> str | None:
    if m["reason"] not in FAILED_REASONS_BY_PHASE[m["phase"]]:
        return "failed.reason_phase"
    return None


def _r_failed_admission_bytes(m: dict[str, Any], v: str) -> str | None:
    if m["phase"] == "admission" and m.get("bytes") != 0:
        return "failed.admission_bytes"
    return None


def _r_failed_image_bytes(m: dict[str, Any], v: str) -> str | None:
    # verify and switch follow a complete download: bytes is the full size,
    # never unknown or 0. Equality to the bound size needs the operation.
    if m["phase"] in ("verify", "switch") and m.get("bytes", 0) == 0:
        return "failed.image_bytes"
    return None


def _r_progress(m: dict[str, Any], v: str) -> str | None:
    return "progress.bytes_total" if m["bytes"] > m["total"] else None


def _r_receipt(m: dict[str, Any], v: str) -> str | None:
    staged = m["disposition"] == "awaiting_predecessor"
    return None if staged == (v == "staged") else "receipt.disposition"


def _r_receipt_need(m: dict[str, Any], v: str) -> str | None:
    # need lists predecessors (§4.5.9): never the event itself or a later one,
    # so no staged receipt exists for event 1. Which are missing is the ledger's.
    if v == "staged" and any(seq >= m["event_seq"] for seq in m["need"]):
        return "receipt.need_predecessor"
    return None


_KINDS: tuple[_Kind, ...] = (
    _Kind("hello", "hello", ("idle", "txn"), tuple(_session_head("hello")[:5] + [
        _f("hello_seq", "pos31", "all: req"),
        _f("session_nonce", "hex128", "all: req"),
        _f("reason", "tok:hello_reason", "all: req"),
        _f("challenge", "hex128", "all: opt"),
        _f("reset_reason", "tok:reset_reason", "all: req"),
        _f("uptime_s", "u31", "all: req"),
        _f("provisioned", "bool", "all: req"),
        _f("cfg.node_generation", "gen_id", "all: opt"),
        _f("cfg.config_version", "u32pos", "all: opt"),
        _f("assoc.node_generation", "gen_id", "all: opt"),
        _f("assoc.generation_ordinal", "pos31", "all: opt"),
        _f("assoc.grant_rev", "u31", "all: opt"),
        _f("assoc.baseline_id", "bsl_id", "all: opt"),
        _f("assoc.fence", "tok:fence", "all: opt"),
        _f("running.slot", "slot", "all: req"),
        _f("running.img_state", "tok:img_state", "all: req"),
        _f("running.fw_version", "version_label", "all: req"),
        _f("running.fw_build_hash", "build_label", "all: req"),
        _f("running.app_sha256", "sha256", "all: opt"),
        _f("running.image_len", "pos31", "all: opt"),
        _f("journal.state", "tok:journal_state", "all: req"),
        _f("journal.op_seq_mark", "u31", "all: opt"),
        _f("journal.problem", "tok:unresolved_reason", "all: opt"),
        _f("journal.command_id", "cmd_id", "txn: req"),
        _f("journal.op_seq", "pos31", "txn: req"),
        _f("journal.phase", "tok:phase", "txn: req"),
        _f("journal.pending", "seq_set0", "txn: req"),
        _f("supports.session", "ver_set", "all: req"),
        _f("supports.ota", "ver_set", "all: req"),
        _f("supports.journal_r", "ver_set", "all: req"),
        _f("supports.journal_w", "ver_set", "all: req"),
        _f("executor", "tok:executor", "all: req"),
    ]), ("cfg", "assoc", "running", "journal", "supports"),
        (_r_cfg_pair, _r_assoc, _r_running_identity, _r_op_seq_mark,
         _r_problem, _r_txn_state, _r_phase_state, _r_pending_admit)),
    _Kind("challenge", "grant", ("all",), tuple(_session_head("challenge") + [
        _f("session_nonce", "hex128", "all: req"),
        _f("challenge", "hex128", "all: req"),
    ])),
    _Kind("grant", "grant", ("active", "other"), tuple(_session_head("grant") + [
        _f("session_nonce", "hex128", "all: req"),
        _f("grant_rev", "u31", "all: req"),
        _f("registration", "tok:registration", "all: req"),
        _f("node_generation", "gen_id", "active: req"),
        _f("generation_ordinal", "pos31", "active: req"),
        _f("authority", "tok:authority", "active: req"),
        _f("ota_v", "ver", "all: opt"),
    ]), rules=(_r_grant_unknown,)),
    _Kind("baseline", "grant", ("all",), tuple(_session_head("baseline") + [
        _f("session_nonce", "hex128", "all: req"),
        _f("grant_rev", "pos31", "all: req"),
        _f("baseline_id", "bsl_id", "all: req"),
        _f("kind", "tok:baseline_kind", "all: req"),
        _f("node_generation", "gen_id", "all: req"),
        _f("generation_ordinal", "pos31", "all: req"),
        _f("op_seq_floor", "u31", "all: req"),
        _f("expect_journal", "tok:baseline_from", "all: req"),
        _f("expect_slot", "slot", "all: req"),
        _f("expect_app_sha256", "sha256", "all: req"),
        _f("expect_image_len", "pos31", "all: req"),
    ])),
    _Kind("ota", "cmd", ("all",), tuple(_common_ota(None) + [
        _f("artifact_sha256", "sha256", "all: req"),
        _f("size", "pos31", "all: req"),
        _f("url", "url", "all: req"),
        _f("target_version", "version_label", "all: req"),
        _f("target_build_hash", "build_label", "all: req"),
        _f("firmware_target", "target", "all: req"),
        _f("fingerprint", "sha256", "all: req"),
    ])),
    _Kind("ota_authorize", "cmd", ("authorized", "refused"), (
        _f("cmd", '="ota_authorize"', "all: req"),
        _f("ota_v", "ver", "all: req"),
        _f("decision", "tok:decision", "all: req"),
        _f("admission_nonce", "hex128", "all: req"),
        _f("boot_id", "hex128", "all: req"),
        _f("session_nonce", "hex128", "all: req"),
        _f("command_id", "cmd_id", "all: req"),
        _f("node_generation", "gen_id", "all: req"),
        _f("op_seq", "pos31", "all: req"),
        _f("fingerprint", "sha256", "all: req"),
        _f("admission_id", "adm_id", "authorized: req"),
        _f("start_within_s", "window_s", "authorized: req"),
        _f("install_within_s", "window_s", "authorized: req"),
        _f("reason", "tok:admission_refusal", "refused: req"),
    )),
    _Kind("ota_receipt", "cmd", ("final", "staged"), (
        _f("cmd", '="ota_receipt"', "all: req"),
        _f("ota_v", "ver", "all: req"),
        _f("command_id", "cmd_id", "all: req"),
        _f("node_generation", "gen_id", "all: req"),
        _f("event_seq", "event_seq", "all: req"),
        _f("payload_sha256", "sha256", "all: req"),
        _f("disposition", "tok:disposition", "all: req"),
        _f("final", "bool", "all: req"),
        _f("need", "seq_set1", "staged: req"),
    ), rules=(_r_receipt, _r_receipt_need)),
    _Kind("admission_request", "status", ("all",), tuple(_common_ota("admission_request") + [
        _f("fingerprint", "sha256", "all: req"),
        _f("boot_id", "hex128", "all: req"),
        _f("session_nonce", "hex128", "all: req"),
        _f("admission_nonce", "hex128", "all: req"),
        _f("source_slot", "slot", "all: req"),
        _f("source_app_sha256", "sha256", "all: req"),
        _f("source_image_len", "pos31", "all: req"),
        _f("source_fw_version", "version_label", "all: req"),
        _f("source_fw_build_hash", "build_label", "all: req"),
        _f("dest_slot", "slot", "all: req"),
    ])),
    _Kind("accepted", "status", ("all",), tuple(_common_ota("accepted") + [
        _f("admission_id", "adm_id", "all: req"),
        _f("event_seq", "=1", "all: req"),
        _f("boot_id", "hex128", "all: req"),
        _f("admission_nonce", "hex128", "all: req"),
    ])),
    _Kind("installed", "status", ("all",), tuple(_common_ota("installed") + [
        _f("admission_id", "adm_id", "all: req"),
        _f("event_seq", "=2", "all: req"),
        _f("boot_id", "hex128", "all: req"),
        _f("slot", "slot", "all: req"),
        _f("fw_version", "version_label", "all: req"),
        _f("fw_build_hash", "build_label", "all: req"),
        _f("app_sha256", "sha256", "all: req"),
        _f("image_len", "pos31", "all: req"),
    ])),
    _Kind("confirmed", "status", ("all",), tuple(_common_ota("confirmed") + [
        _f("admission_id", "adm_id", "all: req"),
        _f("event_seq", "=3", "all: req"),
        _f("boot_id", "hex128", "all: req"),
        _f("img_state", '="valid"', "all: req"),
        _f("reset_reason", "tok:reset_reason", "all: req"),
        _f("fw_version", "version_label", "all: req"),
        _f("fw_build_hash", "build_label", "all: req"),
        _f("app_sha256", "sha256", "all: req"),
        _f("image_len", "pos31", "all: req"),
    ])),
    _Kind("rolled_back", "status", ("all",), tuple(_common_ota("rolled_back") + [
        _f("admission_id", "adm_id", "all: req"),
        _f("event_seq", "=3", "all: req"),
        _f("boot_id", "hex128", "all: req"),
        _f("reason", "tok:rollback_reason", "all: req"),
        _f("dest_img_state", "tok:dest_img_state", "all: req"),
        _f("fw_version", "version_label", "all: req"),
        _f("fw_build_hash", "build_label", "all: req"),
        _f("app_sha256", "sha256", "all: req"),
        _f("image_len", "pos31", "all: req"),
    ])),
    _Kind("failed", "status", ("admission", "post"), tuple(_common_ota("failed") + [
        _f("admission_id", "adm_id", "post: req"),
        _f("event_seq", "=3", "all: req"),
        _f("boot_id", "hex128", "all: req"),
        _f("phase", "tok:failed_phase", "all: req"),
        _f("reason", "tok:failed_reason", "all: req"),
        _f("bytes", "u31", "all: opt"),
    ]), rules=(_r_failed_reason, _r_failed_admission_bytes, _r_failed_image_bytes)),
    _Kind("rejected", "status", ("all",), tuple(_common_ota("rejected") + [
        _f("reason", "tok:reject_reason", "all: req"),
    ])),
    _Kind("already_current", "status", ("all",), tuple(_common_ota("already_current") + [
        _f("fw_version", "version_label", "all: req"),
        _f("fw_build_hash", "build_label", "all: req"),
        _f("app_sha256", "sha256", "all: req"),
        _f("image_len", "pos31", "all: req"),
    ])),
    _Kind("progress", "status", ("all",), tuple(_common_ota("progress") + [
        _f("bytes", "u31", "all: req"),
        _f("total", "pos31", "all: req"),
    ]), rules=(_r_progress,)),
)
_BY_NAME = {k.name: k for k in _KINDS}


def _kind_of(channel: str, msg: dict[str, Any]) -> tuple[_Kind | None, str]:
    """The kind, or (None, discriminator) for unknown_message."""
    names = [k.name for k in _KINDS if k.channel == channel]
    if channel in ("hello", "grant"):
        disc, value = "msg", msg.get("msg")
    elif channel == "cmd":
        disc, value = "cmd", msg.get("cmd")
    else:
        if msg.get("cmd") != "ota" or type(msg.get("cmd")) is not str:
            return None, "cmd"
        disc, value = "status", msg.get("status")
    if type(value) is str and value in names:
        return _BY_NAME[value], disc
    return None, disc


def _variant_of(kind: _Kind, msg: dict[str, Any]) -> str:
    if kind.name == "hello":
        journal = msg.get("journal")
        return "txn" if type(journal) is dict and "command_id" in journal else "idle"
    if kind.name == "grant":
        return "active" if msg.get("registration") == "active" else "other"
    if kind.name == "ota_authorize":
        return "authorized" if msg.get("decision") == "authorized" else "refused"
    if kind.name == "failed":
        return "admission" if msg.get("phase") == "admission" else "post"
    if kind.name == "ota_receipt":
        return "final" if msg.get("final") is True else "staged"
    return "all"


def _check_value(fdef: _Field, val: Any) -> str | None:
    """None if ``val`` is valid for ``fdef``, else the error code."""
    dom = fdef.domain
    if dom.startswith('="'):
        if type(val) is not str:
            return WRONG_TYPE
        return None if val == dom[2:-1] else BAD_VALUE
    if dom.startswith("="):
        if type(val) is not int:
            return WRONG_TYPE
        return None if val == int(dom[1:]) else BAD_VALUE
    want, check = _DOMAINS[dom]
    if type(val) is not want:
        return WRONG_TYPE
    if fdef.path in _VERSION_FIELDS:
        return None if val == PROTOCOL_VERSION else UNSUPPORTED_VERSION
    return None if check(val) else BAD_VALUE


def parse(channel: str, data: bytes) -> Result:
    """Validate ``data`` received on ``channel``; never raises on bad input."""
    result = _parse(channel, data)
    if len(result.field) > FIELD_MAX:
        result = Result(result.error, result.field[:FIELD_MAX], result.kind, result.variant)
    return result


def _parse(channel: str, data: bytes) -> Result:
    if channel not in CHANNEL_CAPS:
        raise ValueError(f"unknown channel {channel!r}")
    if len(data) > CHANNEL_CAPS[channel]:
        return Result(TOO_LARGE)
    try:
        msg = _parse_canonical(bytes(data))
    except _NonCanonical:
        return Result(NONCANONICAL)
    members = sum(1 + (len(v) if type(v) is dict else 0) for v in msg.values())
    if members > MAX_MEMBERS:
        return Result(UNKNOWN_FIELD)

    kind, disc = _kind_of(channel, msg)
    if kind is None:
        return Result(UNKNOWN_MESSAGE, disc)
    variant = _variant_of(kind, msg)
    fields = {f.path: f for f in kind.fields
              if f.variants is None or variant in f.variants}

    flat: dict[str, Any] = {}
    for key, val in msg.items():
        if type(val) is dict:
            if key not in kind.objects:
                known = "." not in key and key in fields
                return Result(WRONG_TYPE if known else UNKNOWN_FIELD, key, kind.name, variant)
            if not val:
                return Result(BAD_VALUE, key, kind.name, variant)
            for sub, sval in val.items():
                path = f"{key}.{sub}"
                if path not in fields:
                    return Result(UNKNOWN_FIELD, path, kind.name, variant)
                err = _check_value(fields[path], sval)
                if err:
                    return Result(err, path, kind.name, variant)
                flat[path] = sval
            continue
        if key in kind.objects:
            return Result(WRONG_TYPE, key, kind.name, variant)
        if "." in key or key not in fields:  # a dotted path names a nested field only
            return Result(UNKNOWN_FIELD, key, kind.name, variant)
        err = _check_value(fields[key], val)
        if err:
            return Result(err, key, kind.name, variant)
        flat[key] = val

    for fdef in fields.values():
        if fdef.required and fdef.path not in flat:
            return Result(MISSING_FIELD, fdef.path, kind.name, variant)
    for rule in kind.rules:
        failed = rule(flat, variant)
        if failed:
            return Result(BAD_VALUE, failed, kind.name, variant)
    return Result(None, "", kind.name, variant, msg)


def encode(channel: str, message: dict[str, Any]) -> bytes:
    """Canonical bytes of ``message``, which must be a valid v1 message."""
    data = _write_canonical(message).encode("ascii")
    result = parse(channel, data)
    if not result.ok:
        raise ProtocolError(result.error or "", result.field)
    return data


# ── 4. Fingerprint and event digest (§4.3, §4.5.7) ────────────────────────

def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fingerprint_preimage(command_id: str, node_generation: str, op_seq: int,
                          artifact_sha256: str, size: int, target_version: str,
                          target_build_hash: str, firmware_target: str) -> bytes:
    parts = ["NGOTA-FP1", command_id, node_generation, str(op_seq),
             artifact_sha256, str(size), f"{_URL_PATH}{artifact_sha256}.bin",
             target_version, target_build_hash, firmware_target]
    return "".join(p + "\n" for p in parts).encode("ascii")


def fingerprint(command_id: str, node_generation: str, op_seq: int,
                artifact_sha256: str, size: int, target_version: str,
                target_build_hash: str, firmware_target: str) -> str:
    """Lowercase hex SHA-256 of the §4.3 preimage. The host is excluded."""
    return _sha256_hex(_fingerprint_preimage(
        command_id, node_generation, op_seq, artifact_sha256, size,
        target_version, target_build_hash, firmware_target))


def verify_ota_fingerprint(result: Result) -> bool:
    """True iff a parsed ``ota`` carries the fingerprint of its own fields."""
    if not result.ok or result.kind != "ota":
        return False
    m = result.message
    return m["fingerprint"] == fingerprint(
        m["command_id"], m["node_generation"], m["op_seq"],
        m["artifact_sha256"], m["size"], m["target_version"],
        m["target_build_hash"], m["firmware_target"])


def event_digest(payload: bytes) -> str:
    """``payload_sha256`` of a durable event; raises ProtocolError otherwise."""
    result = parse("status", payload)
    if not result.ok:
        raise ProtocolError(result.error or "", result.field)
    if result.kind not in DURABLE_EVENTS:
        raise ProtocolError(UNKNOWN_MESSAGE, "status")
    return _sha256_hex(bytes(payload))


def verify_event_digest(payload: bytes, expected: str) -> bool:
    """True iff ``payload`` is a valid durable event with digest ``expected``."""
    try:
        return event_digest(payload) == expected
    except ProtocolError:
        return False
