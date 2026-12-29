"""OTA F1-B Hub session handling: hello → challenge → echo → grant.

The executable form of ``docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md``
§5.2 (the session table, C-1 candidate invalidation, the grant steps), §4.5.1
(hello), §4.5.2 (grant), §4.5.13 (challenge), §4.4 (version negotiation) and
§5.6.1 (fence detection), over the state of migration 019.

What it does, and nothing more:

* Every node hello (``nodegarden/session/{node_id}/hello``) is parsed by the
  accepted v1 codec (``protocol.parse``) and handled in ONE ``BEGIN IMMEDIATE``
  transaction against ``node_sessions`` and ``ota_node_authority``.
* The answers — ``challenge`` and ``grant`` on
  ``nodegarden/session/{node_id}/grant``, QoS 1, never retained — are encoded
  by ``protocol.encode`` and published only after the commit.
* A registration, generation, fence or quarantine change recomputes the
  grant in the changing transaction (``recompute_grant``); the caller then
  publishes the stored grant to the live session (``publish_live_grant``).

What it does not do (durable admission package, report §8): no baseline
decision (§5.5.2; ``ota_baselines`` has no writer), no admission, no
operation creation or dispatch, no receipt, no re-anchor. A grant authorizes
nothing on the Hub side: creation and dispatch stay behind the H3-B gates,
which this module does not touch.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import secrets
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from . import protocol

log = logging.getLogger(__name__)

HELLO_SUBSCRIPTION = "nodegarden/session/+/hello"
CHALLENGE_TTL = timedelta(seconds=60)
MAX_CANDIDATES = 4
HELLO_CONFLICTS_KEPT = 16  # per node; later ones are counted only (§10.6)
HUB_SESSION_VERSIONS = (1,)
HUB_OTA_VERSIONS = (1,)
U31_MAX = 2147483647

_AUTHORITY = {None: "ok", "regressed": "fenced_regressed",
              "conflict": "fenced_conflict", "quarantined": "quarantined"}

# Outcomes (counted per handler; also returned for tests and logs).
INVALID = "invalid"                    # codec refused the bytes
TOPIC_MISMATCH = "topic_mismatch"      # payload node_id ≠ topic node_id (§4.1)
NO_SESSION_VERSION = "no_session_version"
UNKNOWN = "unknown"                    # pre-discovery: stateless grant, no row
CANDIDATE = "candidate"                # new candidate, challenge published
CHALLENGE = "challenge"                # fresh-challenge path
PROMOTED = "promoted"
REFRESH = "refresh"                    # live, newer hello_seq: snapshot updated
GRANT = "grant"                        # live, not newer: current grant, no update
OLDER_CONNECTION = "older_connection"  # T-2
IGNORED_STATE = "ignored_state"        # superseded / expired row
CONFLICT = "conflict"                  # same correlation or nonce, other nonce
UNGRANTABLE = "ungrantable"            # no encodable grant: fail closed, no answer
NO_AUTHORITY = "no_authority"          # nodes row without authority row


def grant_topic(node_id: str) -> str:
    return f"nodegarden/session/{node_id}/grant"


def _iso(t: datetime) -> str:
    t = t.astimezone(timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def _parse_iso(s: str) -> datetime:
    fmt = "%Y-%m-%dT%H:%M:%S.%fZ" if "." in s else "%Y-%m-%dT%H:%M:%SZ"
    return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)


def challenge_fresh(issued_at: str, now: datetime) -> bool:
    """§5.2: the stored challenge was issued ≤ 60 s ago (0 ≤ age ≤ 60 s).

    ``challenge_issued_at`` is Hub UTC wall time, stored with the row, so the
    age survives a Hub restart; a monotonic clock would not. A NEGATIVE age
    means the wall clock stepped back behind a time this row recorded: that
    is a clock discontinuity, and it fails closed exactly like expiry (the
    fresh-challenge path issues a new challenge stamped with the current
    time, so the handshake recovers on the node's next retry). A forward
    step only makes a challenge expire early, which is the same fail-closed
    path.
    """
    age = now - _parse_iso(issued_at)
    return timedelta(0) <= age <= CHALLENGE_TTL


def _canonical(obj: dict[str, Any]) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def _sha256(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode()
    return hashlib.sha256(data).hexdigest()


def negotiate(own: tuple[int, ...], theirs: list[int]) -> int | None:
    """§4.4: the highest value present in both sets, never ``≥``."""
    common = set(own) & set(theirs)
    return max(common) if common else None


def _draw_hex128(rng: Callable[[int], str]) -> str:
    while True:
        value = rng(16)
        if value != "0" * 32:  # §4.2.2: no all-zero identifier
            return value


def _gen_id_ok(value: Any) -> bool:
    return (isinstance(value, str) and len(value) == 36
            and value.startswith("gen_")
            and all(c in "0123456789abcdef" for c in value[4:])
            and value[4:] != "0" * 32)


def _history(conn, node_id: str) -> dict[int, str]:
    return {r[0]: r[1] for r in conn.execute(
        "SELECT generation_number, generation_id FROM node_lifecycle_history "
        "WHERE node_id = ?", (node_id,))}


# ── Grant body and fence (pure over one transaction's reads) ────────────────

def evaluate_fence(conn, node, authority, hello: dict) -> tuple[str, dict] | None:
    """§5.6.1 in table order. Returns a NEW fence, or None.

    A recorded fence is kept: only the restore procedure (quarantine) and the
    operator re-anchor change it, never a hello.
    """
    if authority["fence"] is not None:
        return None
    history = _history(conn, node["node_id"])
    max_ord = max(history) if history else 0
    active_gen = node["registration_generation"]
    active_ord = next((n for n, g in history.items() if g == active_gen), None)
    assoc = hello.get("assoc")
    if assoc is not None:
        ordinal = assoc["generation_ordinal"]
        if ordinal > max_ord:
            return "regressed", {"rule": "assoc_ordinal_above_hub", "reported": ordinal,
                                 "hub_max": max_ord}
        if ordinal == active_ord and assoc["node_generation"] != active_gen:
            return "conflict", {"rule": "assoc_generation_differs", "ordinal": ordinal,
                                "reported": assoc["node_generation"], "hub": active_gen}
    mark = hello["journal"].get("op_seq_mark")
    if mark is not None and mark > authority["op_seq_last"]:
        return "regressed", {"rule": "mark_above_op_seq_last", "reported": mark,
                             "op_seq_last": authority["op_seq_last"]}
    cfg = hello.get("cfg")
    if cfg is not None and cfg["node_generation"] not in history.values():
        return "regressed", {"rule": "cfg_generation_unknown",
                             "reported": cfg["node_generation"]}
    return None


def grant_body(conn, node, fence: str | None, hello: dict) -> dict | None:
    """The grant body of §4.5.2 for a registered node (no session fields).

    None when no valid body exists (fail closed: nothing is granted).
    """
    if node["removed_at"] is not None:
        registration = "removed"
    elif node["provisioning_state"] == "provisioned" and (
            not hello["provisioned"] or "cfg" not in hello):
        registration = "recovery_pending"
    else:
        registration = "active"
    body: dict[str, Any] = {"registration": registration}
    if registration == "active":
        generation = node["registration_generation"]
        ordinal = next((n for n, g in _history(conn, node["node_id"]).items()
                        if g == generation), None)
        if not _gen_id_ok(generation) or ordinal is None or not 1 <= ordinal <= U31_MAX:
            return None
        body.update(node_generation=generation, generation_ordinal=ordinal,
                    authority=_AUTHORITY[fence])
    ota_v = negotiate(HUB_OTA_VERSIONS, hello["supports"]["ota"])
    if ota_v is not None:  # §4.4: active / removed / recovery_pending, any authority
        body["ota_v"] = ota_v
    return body


def _store_body(conn, node_id: str, authority, body: dict | None, now: datetime) -> bool:
    """Store ``body``; a change is exactly grant_rev + 1 (trigger-enforced)."""
    body_json = _canonical(body) if body is not None else None
    if body_json == authority["grant_body_json"]:
        return False
    if authority["grant_rev"] >= U31_MAX:
        raise RuntimeError("grant_rev exhausted")  # aborts the transaction (§4.2.4)
    conn.execute(
        "UPDATE ota_node_authority SET grant_body_json = ?, grant_rev = grant_rev + 1, "
        "updated_at = ? WHERE node_id = ?", (body_json, _iso(now), node_id))
    return True


def recompute_grant(conn, node_id: str, now: datetime | None = None) -> bool:
    """Recompute the grant inside a registration/fence transaction (§5.2).

    Call it in the SAME transaction that changed registration, generation,
    fence or quarantine (discovery reassociation, reinstall recovery, removal,
    the restore quarantine). With a live session the body follows from its
    last hello; without one the stored body is cleared. Either change bumps
    grant_rev. Returns whether the stored grant changed; the caller then
    publishes it after the commit (``SessionHandler.publish_live_grant``).
    """
    now = now or datetime.now(timezone.utc)
    authority = conn.execute("SELECT * FROM ota_node_authority WHERE node_id = ?",
                             (node_id,)).fetchone()
    node = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
    if authority is None or node is None:
        return False
    body = None
    if authority["live_session_id"] is not None:
        live = conn.execute("SELECT snapshot_json FROM node_sessions WHERE session_id = ?",
                            (authority["live_session_id"],)).fetchone()
        hello = protocol.parse("hello", live["snapshot_json"].encode())
        if hello.ok:
            body = grant_body(conn, node, authority["fence"], hello.message)
    return _store_body(conn, node_id, authority, body, now)


def quarantine_all(conn, now: datetime | None = None) -> int:
    """The restore procedure's B3 command (§5.6.3): every node quarantined.

    Runs before the Hub services start on a restored database, in one
    transaction; each node's grant is recomputed (authority ``quarantined``).
    A previous fence is kept in the evidence. Only the operator re-anchor
    (durable admission package) clears it.
    """
    now = now or datetime.now(timezone.utc)
    rows = conn.execute("SELECT node_id, fence, fence_evidence_json FROM ota_node_authority "
                        "ORDER BY node_id").fetchall()
    for row in rows:
        if row["fence"] == "quarantined":
            continue
        evidence = {"rule": "restore_quarantine", "at": _iso(now),
                    "previous_fence": row["fence"],
                    "previous_evidence": json.loads(row["fence_evidence_json"])
                    if row["fence_evidence_json"] else None}
        conn.execute("UPDATE ota_node_authority SET fence = 'quarantined', "
                     "fence_evidence_json = ?, updated_at = ? WHERE node_id = ?",
                     (_canonical(evidence), _iso(now), row["node_id"]))
        recompute_grant(conn, row["node_id"], now)
    return len(rows)


# ── Baselines (§5.5.2, §4.5.3) ──────────────────────────────────────────────

AUTOMATIC_STATES = ("absent", "degraded", "external_change", "unresolved", "exhausted")
OPERATOR_STATES = ("corrupt", "conflict", "inconsistent", "protocol_error")


class OtaActionRefused(ValueError):
    """An operator action (baseline, re-anchor) the Hub will not take."""

    def __init__(self, code: str, message: str | None = None):
        super().__init__(message or f"refused: {code}")
        self.code = code


def evidence_sha256(hello: dict) -> str:
    """§5.5.2 context digest: the canonical JSON of journal, assoc, running."""
    return _sha256(_canonical({k: hello[k] for k in ("journal", "assoc", "running") if k in hello}))


def _active_ordinal(conn, node) -> int | None:
    return next((n for n, g in _history(conn, node["node_id"]).items()
                 if g == node["registration_generation"]), None)


def _baseline_problem(conn, node, authority, hello: dict, kind: str) -> str | None:
    """§5.5.2 eligibility for ``kind`` on the live hello, or the reason."""
    journal, running = hello["journal"], hello["running"]
    states = AUTOMATIC_STATES if kind == "automatic" else OPERATOR_STATES
    if journal["state"] not in states:
        return "not_baseline_state"
    if running["img_state"] != "valid" or "app_sha256" not in running:
        return "running_image_unconfirmed"
    if kind == "automatic":
        active = _active_ordinal(conn, node)
        assoc = hello.get("assoc")
        if assoc is not None and (active is None or assoc["generation_ordinal"] > active or (
                assoc["generation_ordinal"] == active
                and assoc["node_generation"] != node["registration_generation"])):
            return "association_ahead"
        if journal.get("op_seq_mark", 0) > authority["op_seq_last"]:
            return "mark_ahead"
    if journal["state"] in ("unresolved", "protocol_error") and journal.get("pending"):
        return "pending_events"
    return None


def decide_baseline(conn, node_id: str, kind: str, rng: Callable[[int], str],
                    now: datetime, operator: str | None = None) -> bytes | None:
    """The decision for the live session's present context (§5.5.2), in the
    caller's transaction: the stored bytes if the context has one, else a new
    immutable row. None when not eligible (automatic); ``OtaActionRefused``
    for an operator request that is not.
    """
    def refuse(code: str):
        if kind == "automatic":
            return None
        raise OtaActionRefused(code)

    authority = conn.execute("SELECT * FROM ota_node_authority WHERE node_id = ?",
                             (node_id,)).fetchone()
    node = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
    if authority is None or node is None or authority["live_session_id"] is None:
        return refuse("no_live_session")
    row = conn.execute("SELECT * FROM node_sessions WHERE session_id = ?",
                       (authority["live_session_id"],)).fetchone()
    parsed = protocol.parse("hello", row["snapshot_json"].encode())
    body = json.loads(authority["grant_body_json"]) if authority["grant_body_json"] else None
    if not parsed.ok or body is None or body.get("registration") != "active" \
            or body.get("authority") != "ok" or authority["grant_rev"] < 1:
        return refuse("not_active_ok")
    hello = parsed.message
    digest = evidence_sha256(hello)
    stored = conn.execute(
        "SELECT response_json FROM ota_baselines WHERE session_id = ? AND grant_rev = ? "
        "AND evidence_sha256 = ?", (row["session_id"], authority["grant_rev"], digest)).fetchone()
    if stored is not None:
        # §4.5.3: the same context gets the same bytes, whichever kind decided
        # it (an operator decision recorded offline reaches the next hello).
        return stored[0].encode()
    problem = _baseline_problem(conn, node, authority, hello, kind)
    if problem is not None:
        return refuse(problem)
    baseline_id = "bsl_" + _draw_hex128(rng)
    running = hello["running"]
    message = _session_fields("baseline", node_id, row)
    message.update(grant_rev=authority["grant_rev"], baseline_id=baseline_id, kind=kind,
                   node_generation=body["node_generation"],
                   generation_ordinal=body["generation_ordinal"],
                   op_seq_floor=authority["op_seq_last"],
                   expect_journal=hello["journal"]["state"], expect_slot=running["slot"],
                   expect_app_sha256=running["app_sha256"], expect_image_len=running["image_len"])
    response = protocol.encode("grant", message)
    conn.execute(
        """INSERT INTO ota_baselines (baseline_id, node_id, session_id, grant_rev,
               evidence_sha256, kind, node_generation, generation_ordinal, op_seq_floor,
               expect_journal, expect_slot, expect_app_sha256, expect_image_len, operator,
               node_evidence_json, decided_at, response_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (baseline_id, node_id, row["session_id"], authority["grant_rev"], digest, kind,
         body["node_generation"], body["generation_ordinal"], authority["op_seq_last"],
         hello["journal"]["state"], running["slot"], running["app_sha256"],
         running["image_len"], operator, row["snapshot_json"], _iso(now), response.decode()))
    log.info("OTA session: %s baseline %s for %s (%s)", kind, baseline_id, node_id,
             hello["journal"]["state"])
    return response


# ── Operator re-anchor (§5.6.3) ─────────────────────────────────────────────

CONFIG_VERSION_MAX = 4294967295


@dataclass
class _ReanchorPlan:
    node: Any
    authority: Any
    live: Any
    o_n: int
    m_n: int
    v_n: int
    number: int
    latest: Any
    version: int


def _reanchor_plan(conn, node_id: str,
                   wall_time: Callable[[], float] | None = None) -> _ReanchorPlan:
    """§5.6.3 steps 1, 2 and 5 with every refusal, in order, writing nothing;
    or ``OtaActionRefused``. ``reanchor`` applies it; ``reanchor_refusal``
    reports it."""
    import time as _time
    node = conn.execute("SELECT * FROM nodes WHERE node_id = ? AND removed_at IS NULL",
                        (node_id,)).fetchone()
    authority = conn.execute("SELECT * FROM ota_node_authority WHERE node_id = ?",
                             (node_id,)).fetchone()
    if node is None or authority is None:
        raise OtaActionRefused("node_not_found")
    if node["provisioning_state"] != "provisioned":
        raise OtaActionRefused("node_not_provisioned")
    if authority["fence"] is None:
        raise OtaActionRefused("not_fenced")
    live = None
    if authority["live_session_id"] is not None:
        live = conn.execute("SELECT * FROM node_sessions WHERE session_id = ? AND state = 'live'",
                            (authority["live_session_id"],)).fetchone()
    if live is None:
        raise OtaActionRefused("no_live_session")
    hello = protocol.parse("hello", live["snapshot_json"].encode())
    if not hello.ok or "cfg" not in hello.message:
        raise OtaActionRefused("no_reported_configuration")
    h = hello.message
    o_n = h["assoc"]["generation_ordinal"] if "assoc" in h else 0               # step 1
    m_n = h["journal"].get("op_seq_mark", 0)
    v_n = h["cfg"]["config_version"]
    number = max(o_n, max(_history(conn, node_id), default=0)) + 1               # step 2
    if number > U31_MAX:
        raise OtaActionRefused("generation_exhausted")
    latest = conn.execute("SELECT payload_json, config_version FROM node_config_revisions "
                          "WHERE node_id = ? ORDER BY config_version DESC LIMIT 1",
                          (node_id,)).fetchone()
    if latest is None:
        raise OtaActionRefused("no_configuration")
    version = max(int((wall_time or _time.time)()), latest[1] + 1, v_n + 1)      # step 5
    if version > CONFIG_VERSION_MAX:
        raise OtaActionRefused("config_version_exhausted")  # then: a USB reinstall
    return _ReanchorPlan(node, authority, live, o_n, m_n, v_n, number, latest, version)


def reanchor_refusal(conn, node_id: str,
                     wall_time: Callable[[], float] | None = None) -> str | None:
    """Read only: the code ``reanchor`` would refuse with now, or None — the
    same plan, every refusal included. It does not decide: ``reanchor``
    evaluates the plan again in its own transaction."""
    try:
        _reanchor_plan(conn, node_id, wall_time)
    except OtaActionRefused as exc:
        return exc.code
    return None


def reanchor(conn, node_id: str, operator: str, now: datetime,
             wall_time: Callable[[], float] | None = None) -> dict:
    """§5.6.3 steps 1-6 in the caller's ONE transaction, on the live session.

    Opens a new generation through the lifecycle (fresh random ``gen_`` id,
    ``generation_number = max(o_n, Hub maximum) + 1``; the 018 lifecycle
    boundary closes every unresolved operation of older generations as
    abandoned / cancelled), raises ``op_seq_last`` to the reported mark,
    queues the recovery configuration with ``config_version = max(time(),
    previous + 1, v_n + 1)``, clears the fence or quarantine, recomputes the
    grant (grant_rev + 1) and records the audit row (migration 020). Raises
    ``OtaActionRefused``; the caller publishes the live grant after commit.
    """
    from ..commands.service import config_restart_expected, create_command
    from ..lifecycle import new_generation_id

    if not isinstance(operator, str) or not 1 <= len(operator) <= 128:
        raise OtaActionRefused("operator_required")
    p = _reanchor_plan(conn, node_id, wall_time)
    node, authority, live = p.node, p.authority, p.live
    o_n, m_n, v_n, number, latest, version = p.o_n, p.m_n, p.v_n, p.number, p.latest, p.version
    stamp = _iso(now)
    previous = node["registration_generation"]
    generation = new_generation_id()
    conn.execute(
        """INSERT INTO node_lifecycle_history (generation_id, node_id, generation_number,
               node_name, garden_id, system_id, board_profile_id, hardware_json,
               discovered_at, created_at, continuity)
           SELECT ?, n.node_id, ?, n.name, n.garden_id, n.system_id, n.board_profile_id,
                  h.hardware_json, h.discovered_at, ?, 'reinstall'
           FROM nodes n JOIN node_lifecycle_history h
             ON h.node_id = n.node_id AND h.generation_id = n.registration_generation
           WHERE n.node_id = ?""", (generation, number, stamp, node_id))
    # Step 4 is the 018 lifecycle boundary trigger: it closes the older
    # generation's unresolved operations (abandoned if possibly sent,
    # cancelled if never sent); no outcome is claimed.
    conn.execute("UPDATE nodes SET registration_generation = ?, updated_at = ? WHERE node_id = ?",
                 (generation, stamp, node_id))
    conn.execute("UPDATE node_commands SET delivery_status = 'superseded', terminal_at = ?, "
                 "failure_reason = 'superseded_by_reanchor', ack_deadline_at = NULL, "
                 "next_attempt_at = NULL WHERE node_id = ? AND generation_id = ? "
                 "AND delivery_status IN ('pending', 'sent')", (stamp, node_id, previous))
    for table in ("node_runtime_state", "node_config_state"):
        conn.execute(f"UPDATE {table} SET generation_id = ?, updated_at = ? WHERE node_id = ?",
                     (generation, stamp, node_id))
    op_seq_last = max(m_n, authority["op_seq_last"])                             # step 3
    conn.execute("UPDATE ota_node_authority SET op_seq_last = ?, updated_at = ? WHERE node_id = ?",
                 (op_seq_last, stamp, node_id))
    conn.execute("INSERT INTO node_config_revisions (node_id, config_version, payload_json, "
                 "origin, created_at) VALUES (?, ?, ?, 'recovery', ?)",
                 (node_id, version, latest[0], stamp))
    conn.execute("UPDATE node_config_state SET desired_config_version = ?, "
                 "sync_status = 'pending_delivery', updated_at = ? WHERE node_id = ?",
                 (version, stamp, node_id))
    command = create_command(conn, node_id, "config", config_version=version, origin="system",
                             restart_expected=config_restart_expected("provisioned"),
                             created_at=now)
    conn.execute("UPDATE ota_node_authority SET fence = NULL, fence_evidence_json = NULL, "
                 "updated_at = ? WHERE node_id = ?", (stamp, node_id))         # step 6
    recompute_grant(conn, node_id, now)
    conn.execute(
        """INSERT INTO ota_reanchors (node_id, session_id, operator, previous_generation,
               new_generation, generation_number, reported_ordinal, reported_mark,
               reported_config_version, op_seq_last, config_version, previous_fence,
               previous_fence_evidence_json, decided_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (node_id, live["session_id"], operator, previous, generation, number, o_n, m_n, v_n,
         op_seq_last, version, authority["fence"], authority["fence_evidence_json"], stamp))
    log.warning("OTA session: node %s re-anchored by %s: generation %s (#%d), op_seq_last %d, "
                "config_version %d", node_id, operator, generation, number, op_seq_last, version)
    return {"generation": generation, "generation_number": number, "op_seq_last": op_seq_last,
            "config_version": version, "config_command_id": command["command_id"]}


# ── The handler ─────────────────────────────────────────────────────────────

@dataclass
class HelloResult:
    outcome: str
    publish: list[tuple[str, bytes]] = field(default_factory=list)


def _session_fields(msg: str, node_id: str, row_or_hello) -> dict[str, Any]:
    return {"msg": msg, "session_v": row_or_hello["session_v"], "node_id": node_id,
            "boot_id": row_or_hello["boot_id"], "conn_seq": row_or_hello["conn_seq"],
            "session_nonce": row_or_hello["session_nonce"]}


def _challenge_bytes(node_id: str, row) -> bytes:
    message = _session_fields("challenge", node_id, row)
    message["challenge"] = row["challenge"]
    return protocol.encode("grant", message)


def _grant_bytes(node_id: str, row, grant_rev: int, body: dict) -> bytes:
    message = _session_fields("grant", node_id, row)
    message["grant_rev"] = grant_rev
    message.update(body)
    return protocol.encode("grant", message)


class SessionHandler:
    """MQTT handler for node hellos. One instance per Hub process.

    ``publish(topic, payload: str, qos=1, retain=False)`` is the MQTT client's
    publish (``MQTTClient.publish``). ``clock`` and ``rng`` are injectable for
    tests; production uses UTC wall time and ``secrets.token_hex``.
    """

    def __init__(self, db, publish: Callable[..., None] | None = None, *,
                 clock: Callable[[], datetime] | None = None,
                 rng: Callable[[int], str] | None = None):
        self._db = db
        self._publish = publish
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._rng = rng or secrets.token_hex
        self.counters: Counter[str] = Counter()

    # MQTT entry point (paho network thread). Never raises.
    def handle_message(self, client, userdata, message) -> None:
        parts = message.topic.split("/")
        if (len(parts) != 4 or parts[0] != "nodegarden" or parts[1] != "session"
                or parts[3] != "hello"):
            return
        try:
            result = self.on_hello(parts[2], message.payload)
        except Exception:
            log.exception("OTA session: hello handling failed (topic=%s)", message.topic)
            return
        self._send(result.publish)

    def _send(self, messages: list[tuple[str, bytes]]) -> None:
        if self._publish is None:
            return
        for topic, payload in messages:
            try:
                self._publish(topic, payload.decode("ascii"), qos=1, retain=False)
            except Exception:
                # Committed state stays; the node's next retry/refresh repairs.
                log.warning("OTA session: publish to %s failed", topic, exc_info=True)

    def publish_live_grant(self, node_id: str) -> bool:
        """After a committed registration/fence change: the stored grant to the live session.

        Reads the COMMITTED row, so it never publishes what a rolled-back
        transaction computed. Never raises: the commit already happened, and
        the node's next hello receives the same stored grant.
        """
        try:
            conn = self._db.get_connection()
            row = conn.execute(
                "SELECT a.grant_rev, a.grant_body_json, s.* FROM ota_node_authority a "
                "JOIN node_sessions s ON s.session_id = a.live_session_id "
                "WHERE a.node_id = ?", (node_id,)).fetchone()
            if row is None or row["grant_body_json"] is None:
                return False
            payload = _grant_bytes(node_id, row, row["grant_rev"],
                                   json.loads(row["grant_body_json"]))
        except Exception:
            log.warning("OTA session: live grant of %s not published", node_id, exc_info=True)
            return False
        self._send([(grant_topic(node_id), payload)])
        return True

    def on_hello(self, topic_node_id: str, payload: bytes) -> HelloResult:
        """One hello: validate, one transaction, return what to publish."""
        result = self._on_hello(topic_node_id, payload)
        self.counters[result.outcome] += 1
        if result.outcome in (INVALID, TOPIC_MISMATCH, NO_SESSION_VERSION, CONFLICT,
                              UNGRANTABLE, NO_AUTHORITY):
            log.warning("OTA session: hello from %s: %s", topic_node_id, result.outcome)
        return result

    def _on_hello(self, topic_node_id: str, payload: bytes) -> HelloResult:
        parsed = protocol.parse("hello", bytes(payload))
        if not parsed.ok:
            return HelloResult(INVALID)
        m = parsed.message
        node_id = m["node_id"]
        if node_id != topic_node_id:
            return HelloResult(TOPIC_MISMATCH)
        if negotiate(HUB_SESSION_VERSIONS, m["supports"]["session"]) != m["session_v"]:
            return HelloResult(NO_SESSION_VERSION)
        topic = grant_topic(node_id)

        with self._db.transaction() as conn:
            # Sampled only once BEGIN IMMEDIATE holds the writer lock: every
            # time decision below (challenge age, issue stamps) is about the
            # instant this transaction commits against, never a time taken
            # before a wait for another writer.
            now = self._clock()
            node = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
            if node is None:
                # Pre-discovery (§5.2): stateless `unknown`, no row of any kind.
                message = _session_fields("grant", node_id, m)
                message.update(grant_rev=0, registration="unknown")
                return HelloResult(UNKNOWN, [(topic, protocol.encode("grant", message))])
            authority = conn.execute("SELECT * FROM ota_node_authority WHERE node_id = ?",
                                     (node_id,)).fetchone()
            if authority is None:
                return HelloResult(NO_AUTHORITY)
            row = conn.execute(
                "SELECT * FROM node_sessions WHERE node_id = ? AND boot_id = ? AND conn_seq = ?",
                (node_id, m["boot_id"], m["conn_seq"])).fetchone()
            if row is None:
                return self._new_connection(conn, node_id, authority, m, payload, now)
            if row["state"] in ("superseded", "expired"):
                return HelloResult(IGNORED_STATE)
            if row["session_nonce"] != m["session_nonce"]:
                self._record_conflict(conn, node_id, authority, row["snapshot_json"],
                                      {"boot_id": m["boot_id"], "conn_seq": m["conn_seq"],
                                       "node_id": node_id}, payload, now)
                return HelloResult(CONFLICT)
            if row["state"] == "live":
                return self._live(conn, node, authority, row, m, payload, now)
            return self._candidate(conn, node, authority, row, m, payload, now)

    # No row for (node, boot, conn_seq).
    def _new_connection(self, conn, node_id, authority, m, payload, now) -> HelloResult:
        live = conn.execute("SELECT * FROM node_sessions WHERE node_id = ? AND state = 'live'",
                            (node_id,)).fetchone()
        if live is not None and live["boot_id"] == m["boot_id"] and live["conn_seq"] > m["conn_seq"]:
            return HelloResult(OLDER_CONNECTION)  # T-2: an older connection's hello
        clash = conn.execute("SELECT snapshot_json FROM node_sessions "
                             "WHERE node_id = ? AND session_nonce = ?",
                             (node_id, m["session_nonce"])).fetchone()
        if clash is not None:  # a nonce reused under another correlation
            self._record_conflict(conn, node_id, authority, clash["snapshot_json"],
                                  {"node_id": node_id, "session_nonce": m["session_nonce"]},
                                  payload, now)
            return HelloResult(CONFLICT)
        candidates = conn.execute(
            "SELECT session_id FROM node_sessions WHERE node_id = ? AND state = 'candidate' "
            "ORDER BY session_id", (node_id,)).fetchall()
        for old in candidates[:max(0, len(candidates) - (MAX_CANDIDATES - 1))]:
            conn.execute("UPDATE node_sessions SET state = 'expired' WHERE session_id = ?",
                         (old["session_id"],))
        stamp = _iso(now)
        cursor = conn.execute(
            """INSERT INTO node_sessions (node_id, boot_id, conn_seq, session_nonce,
                   session_v, ota_v, executor, first_seen_at, state, challenge,
                   challenge_issued_at, hello_seq_last, snapshot_json, last_seen_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'candidate', ?, ?, ?, ?, ?)""",
            (node_id, m["boot_id"], m["conn_seq"], m["session_nonce"], m["session_v"],
             negotiate(HUB_OTA_VERSIONS, m["supports"]["ota"]), m["executor"], stamp,
             _draw_hex128(self._rng), stamp, m["hello_seq"], bytes(payload).decode("ascii"),
             stamp))
        row = conn.execute("SELECT * FROM node_sessions WHERE session_id = ?",
                           (cursor.lastrowid,)).fetchone()
        return HelloResult(CANDIDATE, [(grant_topic(node_id), _challenge_bytes(node_id, row))])

    def _live(self, conn, node, authority, row, m, payload, now) -> HelloResult:
        node_id = node["node_id"]
        if m["hello_seq"] > row["hello_seq_last"]:
            conn.execute("UPDATE node_sessions SET hello_seq_last = ?, snapshot_json = ?, "
                         "last_seen_at = ? WHERE session_id = ?",
                         (m["hello_seq"], bytes(payload).decode("ascii"), _iso(now),
                          row["session_id"]))
            grant = self._grant_steps(conn, node, authority, row, m, now)
            outcome = REFRESH
        else:
            # Not newer (duplicate or delayed): the current grant, no update.
            body = authority["grant_body_json"]
            grant = (None if body is None else
                     [_grant_bytes(node_id, row, authority["grant_rev"], json.loads(body))])
            outcome = GRANT
        if grant is None:
            return HelloResult(UNGRANTABLE)
        return HelloResult(outcome, [(grant_topic(node_id), g) for g in grant])

    def _candidate(self, conn, node, authority, row, m, payload, now) -> HelloResult:
        node_id = node["node_id"]
        fresh = challenge_fresh(row["challenge_issued_at"], now)
        if m.get("challenge") == row["challenge"] and fresh:
            return self._promote(conn, node, authority, row, m, payload, now)
        # Fresh-challenge path: nothing but this row's challenge may change.
        if not fresh:
            conn.execute("UPDATE node_sessions SET challenge = ?, challenge_issued_at = ? "
                         "WHERE session_id = ?",
                         (self._new_challenge(row["challenge"]), _iso(now), row["session_id"]))
            row = conn.execute("SELECT * FROM node_sessions WHERE session_id = ?",
                               (row["session_id"],)).fetchone()
        return HelloResult(CHALLENGE, [(grant_topic(node_id), _challenge_bytes(node_id, row))])

    def _promote(self, conn, node, authority, row, m, payload, now) -> HelloResult:
        node_id, stamp = node["node_id"], _iso(now)
        conn.execute("UPDATE node_sessions SET state = 'superseded', superseded_at = ? "
                     "WHERE node_id = ? AND state = 'live'", (stamp, node_id))
        if m["hello_seq"] > row["hello_seq_last"]:
            conn.execute("UPDATE node_sessions SET state = 'live', promoted_at = ?, "
                         "hello_seq_last = ?, snapshot_json = ?, last_seen_at = ? "
                         "WHERE session_id = ?",
                         (stamp, m["hello_seq"], bytes(payload).decode("ascii"), stamp,
                          row["session_id"]))
        else:
            conn.execute("UPDATE node_sessions SET state = 'live', promoted_at = ?, "
                         "last_seen_at = ? WHERE session_id = ?", (stamp, stamp, row["session_id"]))
        # C-1: every other candidate of the node gets a new, unpublished challenge.
        for other in conn.execute("SELECT session_id, challenge FROM node_sessions "
                                  "WHERE node_id = ? AND state = 'candidate'",
                                  (node_id,)).fetchall():
            conn.execute("UPDATE node_sessions SET challenge = ?, challenge_issued_at = ? "
                         "WHERE session_id = ?",
                         (self._new_challenge(other["challenge"]), stamp, other["session_id"]))
        conn.execute("UPDATE ota_node_authority SET live_session_id = ?, updated_at = ? "
                     "WHERE node_id = ?", (row["session_id"], stamp, node_id))
        authority = conn.execute("SELECT * FROM ota_node_authority WHERE node_id = ?",
                                 (node_id,)).fetchone()
        live = conn.execute("SELECT * FROM node_sessions WHERE session_id = ?",
                            (row["session_id"],)).fetchone()
        hello = protocol.parse("hello", live["snapshot_json"].encode()).message
        grant = self._grant_steps(conn, node, authority, live, hello, now)
        if grant is None:
            return HelloResult(UNGRANTABLE)
        return HelloResult(PROMOTED, [(grant_topic(node_id), g) for g in grant])

    def _grant_steps(self, conn, node, authority, row, hello, now) -> list[bytes] | None:
        """§5.2 grant steps 1-4: fence, body and grant_rev, the automatic
        baseline decision of this context (§5.5.2), then (after the commit)
        the grant followed by that baseline."""
        node_id = node["node_id"]
        # The provisioning confirmation fallback (issue #48, R4e): a node in
        # onboarding whose live hello reports the registration's
        # configuration has applied it, ACKed or not; a promotion here also
        # recomputes the grant in this transaction.
        from ..commands.finalize import confirm_config_observed
        if confirm_config_observed(conn, node_id, hello, _iso(now)):
            node = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
        fence = evaluate_fence(conn, node, authority, hello)
        if fence is not None:
            conn.execute("UPDATE ota_node_authority SET fence = ?, fence_evidence_json = ?, "
                         "updated_at = ? WHERE node_id = ?",
                         (fence[0], _canonical(fence[1]), _iso(now), node_id))
            log.warning("OTA session: node %s fenced (%s)", node_id, fence[1]["rule"])
        authority = conn.execute("SELECT * FROM ota_node_authority WHERE node_id = ?",
                                 (node_id,)).fetchone()
        body = grant_body(conn, node, authority["fence"], hello)
        _store_body(conn, node_id, authority, body, now)
        if body is None:
            return None
        rev = conn.execute("SELECT grant_rev FROM ota_node_authority WHERE node_id = ?",
                           (node_id,)).fetchone()[0]
        out = [_grant_bytes(node_id, row, rev, body)]
        baseline = decide_baseline(conn, node_id, "automatic", self._rng, now)   # step 3
        if baseline is not None:
            out.append(baseline)
        return out

    def operator_baseline(self, node_id: str, operator: str) -> bytes:
        """T14 (§5.5.2 operator eligibility, §5.5.5): one decision, recorded
        with the operator identity and the node's evidence snapshot, then
        published to the live session. Raises ``OtaActionRefused``."""
        if not isinstance(operator, str) or not 1 <= len(operator) <= 128:
            raise OtaActionRefused("operator_required")
        with self._db.transaction() as conn:
            data = decide_baseline(conn, node_id, "operator", self._rng, self._clock(), operator)
        self._send([(grant_topic(node_id), data)])
        return data

    def reanchor(self, node_id: str, operator: str) -> dict:
        """§5.6.3 re-anchor in one transaction, then the live grant."""
        with self._db.transaction() as conn:
            result = reanchor(conn, node_id, operator, self._clock())
        self.publish_live_grant(node_id)
        return result

    def _new_challenge(self, old: str) -> str:
        value = _draw_hex128(self._rng)
        while value == old:
            value = _draw_hex128(self._rng)
        return value

    def _record_conflict(self, conn, node_id, authority, original: str, key: dict,
                         payload, now) -> None:
        """Bounded record of a hello protocol conflict (§5.2, §10.6)."""
        key_json = _canonical(key)
        digest = _sha256(bytes(payload))
        seen = conn.execute(
            "SELECT COUNT(*), SUM(key_json = ? AND conflicting_sha256 = ?) "
            "FROM ota_protocol_conflicts WHERE node_id = ? AND kind = 'hello'",
            (key_json, digest, node_id)).fetchone()
        if seen[1]:
            return  # the same conflicting bytes again: already recorded
        if seen[0] >= HELLO_CONFLICTS_KEPT:
            conn.execute("UPDATE ota_node_authority SET conflicts_dropped = conflicts_dropped + 1 "
                         "WHERE node_id = ?", (node_id,))
            return
        conn.execute(
            """INSERT INTO ota_protocol_conflicts (node_id, kind, key_json, original_sha256,
                   conflicting_sha256, payload_json, received_at)
               VALUES (?, 'hello', ?, ?, ?, ?, ?)""",
            (node_id, key_json, _sha256(original), digest, bytes(payload).decode("ascii"),
             _iso(now)))


def main(argv: list[str] | None = None) -> int:
    """Operator procedures, one transaction each, no MQTT (the node's next
    hello receives the stored grant / decision):

    * ``quarantine --db PATH``: the restore procedure (§5.6.3);
    * ``baseline --db PATH --node ID --operator WHO``: T14 (§5.5.5);
    * ``reanchor --db PATH --node ID --operator WHO``: §5.6.3 re-anchor.
    """
    parser = argparse.ArgumentParser(prog="python -m nodegarden.ota.session")
    sub = parser.add_subparsers(dest="command", required=True)
    q = sub.add_parser("quarantine", help="quarantine every node before the Hub starts "
                                          "on a restored database (§5.6.3)")
    q.add_argument("--db", required=True)
    for name, text in (("baseline", "operator baseline for the node's live session (T14)"),
                       ("reanchor", "re-anchor a fenced or quarantined node (§5.6.3)")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--db", required=True)
        p.add_argument("--node", required=True)
        p.add_argument("--operator", required=True)
    args = parser.parse_args(argv)
    conn = sqlite3.connect(args.db, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("BEGIN IMMEDIATE")
    now = datetime.now(timezone.utc)
    try:
        if args.command == "quarantine":
            result = f"quarantined {quarantine_all(conn)} node(s)"
        elif args.command == "baseline":
            decide_baseline(conn, args.node, "operator", secrets.token_hex, now, args.operator)
            result = f"operator baseline recorded for {args.node}"
        else:
            result = json.dumps(reanchor(conn, args.node, args.operator, now), sort_keys=True)
        conn.execute("COMMIT")
    except OtaActionRefused as exc:
        conn.execute("ROLLBACK")
        print(f"refused: {exc.code}")
        return 1
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
