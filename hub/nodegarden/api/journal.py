"""Manual journal entries — Journal Slice 7A.

Journal context is captured as historical snapshots. Snapshot IDs deliberately
have no foreign keys: inventory entities may be physically deleted while their
journal history must remain readable and filterable.
"""

import hashlib
import heapq
import json
import re
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from .deps import get_db
from ..db.sqlite import SQLiteManager
from ..node_detail.registration import registration_id, require_registration

router = APIRouter(prefix="/api/journal", tags=["journal"])

Subtype = Literal[
    "note", "observation", "care", "planting",
    "nutrient_change", "repotting", "other", "expectation",
]
ScopeType = Literal["global", "garden", "system", "node"]
EventType = Literal["manual", "alerts"]

# The one subtype that records what the grower expects rather than what
# happened. It is the only manual subtype allowed to sit ahead of the hub
# clock, and it carries no reminder/task lifecycle.
FUTURE_SUBTYPE = "expectation"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_MAX_RANGE_DAYS = 93


class EffectiveRequest(BaseModel):
    date: str
    time: str | None = None
    timezone: str | None = None
    offset: str | None = None


class ScopeRequest(BaseModel):
    type: ScopeType
    id: str | None = None
    expected_registration_id: str | None = None


class CreateEntryRequest(BaseModel):
    client_request_id: str = Field(min_length=1, max_length=200)
    subtype: Subtype
    title: str
    body: str | None = Field(default=None, max_length=20000)
    effective: EffectiveRequest
    scope: ScopeRequest


class PatchEntryRequest(BaseModel):
    expected_revision: int = Field(ge=1)
    subtype: Subtype | None = None
    title: str | None = None
    body: str | None = Field(default=None, max_length=20000)
    effective: EffectiveRequest | None = None
    scope: ScopeRequest | None = None


def _domain_error(status: int, code: str, message: str, **extra) -> None:
    detail = {"error": code, "message": message}
    detail.update(extra)
    raise HTTPException(status, detail=detail)


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hub_zone(request: Request) -> tuple[str, ZoneInfo]:
    tz_name = request.app.state.settings.tz
    try:
        return tz_name, ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        _domain_error(
            500,
            "invalid_hub_timezone",
            f"The configured hub timezone '{tz_name}' is invalid.",
        )


def _parse_date(value: str, *, range_error: bool = False) -> date:
    try:
        if not _DATE_RE.fullmatch(value):
            raise ValueError
        return date.fromisoformat(value)
    except ValueError:
        code = "invalid_date_range" if range_error else "invalid_effective_date"
        _domain_error(422, code, f"'{value}' is not a valid ISO date (YYYY-MM-DD).")


def _future_message(kind: str) -> str:
    return (
        f"A {kind} journal entry cannot be in the future. "
        "Only expectations may be dated ahead of the hub clock."
    )


def _normalize_effective(
    effective: EffectiveRequest, zone: ZoneInfo, subtype: str
) -> dict[str, str | None]:
    if effective.timezone is not None and effective.timezone != zone.key:
        _domain_error(409, "timezone_changed", "The hub timezone changed. Check the local time.")
    local_date = _parse_date(effective.date)
    now_local = datetime.now(zone)
    allows_future = subtype == FUTURE_SUBTYPE

    if effective.time is None:
        if effective.offset is not None:
            _domain_error(422, "invalid_effective_time", "An offset requires a time.")
        if local_date > now_local.date() and not allows_future:
            _domain_error(
                422, "future_journal_entry", _future_message("date-only")
            )
        return {
            "effective_date": local_date.isoformat(),
            "effective_at": None,
            "time_precision": "date",
        }

    if not _TIME_RE.fullmatch(effective.time):
        _domain_error(422, "invalid_effective_time", "Time must use HH:MM.")
    hour, minute = (int(part) for part in effective.time.split(":"))
    effective_at = datetime(
        local_date.year, local_date.month, local_date.day,
        hour, minute, tzinfo=zone,
    )
    # During a repeated hour the opening clock can identify the second
    # occurrence. A user-entered wall time alone retains the first occurrence.
    if effective.offset is not None:
        offset = "+00:00" if effective.offset == "Z" else effective.offset
        if effective_at.isoformat(timespec="minutes")[16:] != offset:
            effective_at = effective_at.replace(fold=1)
            if effective_at.isoformat(timespec="minutes")[16:] != offset:
                _domain_error(422, "invalid_effective_time", "Offset does not match the hub clock.")
    try:
        instant = effective_at.astimezone(timezone.utc)
        if instant.astimezone(zone) != effective_at:
            _domain_error(422, "invalid_effective_time", "That local time does not exist.")
    except OverflowError:
        _domain_error(422, "invalid_effective_time", "Time is outside the supported range.")
    if instant > now_local.astimezone(timezone.utc) and not allows_future:
        _domain_error(422, "future_journal_entry", _future_message("timed"))
    return {
        "effective_date": local_date.isoformat(),
        "effective_at": effective_at.isoformat(timespec="minutes"),
        "time_precision": "datetime",
    }


def _assert_stored_not_future(
    effective: dict[str, str | None], zone: ZoneInfo, subtype: str
) -> None:
    """Guard a subtype change that leaves an already-future date behind.

    Turning a future expectation into a note without moving its date would
    otherwise create exactly the record the create path refuses.
    """
    if subtype == FUTURE_SUBTYPE:
        return

    now_local = datetime.now(zone)
    if effective["time_precision"] == "datetime":
        stored_at = effective["effective_at"]
        assert stored_at is not None
        if datetime.fromisoformat(stored_at) > now_local:
            _domain_error(422, "future_journal_entry", _future_message("timed"))
        return

    stored_date = effective["effective_date"]
    assert stored_date is not None
    if date.fromisoformat(stored_date) > now_local.date():
        _domain_error(422, "future_journal_entry", _future_message("date-only"))


def _normalize_scope(scope: ScopeRequest) -> tuple[str, str | None]:
    if scope.type != "node" and scope.expected_registration_id is not None:
        _domain_error(422, "invalid_scope", "Only a node scope can name a registration.")
    scope_id = scope.id.strip() if scope.id is not None else None
    if scope_id == "":
        scope_id = None
    if scope.type == "global" and scope_id is not None:
        _domain_error(422, "invalid_scope", "Global scope must not include an ID.")
    if scope.type != "global" and scope_id is None:
        _domain_error(422, "invalid_scope", f"{scope.type} scope requires an ID.")
    return scope.type, scope_id


def _fingerprint(
    subtype: str,
    title: str,
    body: str | None,
    effective: EffectiveRequest,
    scope_type: str,
    scope_id: str | None,
    expected_registration_id: str | None,
) -> str:
    semantic = {
        "subtype": subtype,
        "title": title,
        "body": body,
        "effective": {
            "date": effective.date,
            "time": effective.time,
        },
        "scope": {"type": scope_type, "id": scope_id},
    }
    # Keep legacy fingerprints stable while distinguishing new guarded intents.
    if expected_registration_id is not None:
        semantic["scope"]["expected_registration_id"] = expected_registration_id
    if effective.timezone is not None:
        semantic["effective"]["timezone"] = effective.timezone
    if effective.offset is not None:
        semantic["effective"]["offset"] = effective.offset
    encoded = json.dumps(
        semantic, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _resolve_context(
    conn: sqlite3.Connection, scope_type: str, scope_id: str | None,
    expected_registration_id: str | None,
) -> dict[str, str | None]:
    result = {
        "scope_type": scope_type,
        "scope_id_snapshot": scope_id,
        "garden_id_snapshot": None,
        "garden_name_snapshot": None,
        "system_id_snapshot": None,
        "system_name_snapshot": None,
        "node_id_snapshot": None,
        "node_name_snapshot": None,
        "node_generation_snapshot": None,
    }
    if scope_type == "global":
        return result

    if scope_type == "garden":
        garden = conn.execute(
            "SELECT garden_id, name FROM gardens WHERE garden_id = ?", (scope_id,)
        ).fetchone()
        if not garden:
            raise HTTPException(404)
        result.update(
            garden_id_snapshot=garden["garden_id"],
            garden_name_snapshot=garden["name"],
        )
        return result

    if scope_type == "system":
        system = conn.execute(
            """
            SELECT s.system_id, s.name AS system_name,
                   g.garden_id, g.name AS garden_name
            FROM systems s
            JOIN gardens g ON g.garden_id = s.garden_id
            WHERE s.system_id = ?
            """,
            (scope_id,),
        ).fetchone()
        if not system:
            raise HTTPException(404)
        result.update(
            system_id_snapshot=system["system_id"],
            system_name_snapshot=system["system_name"],
            garden_id_snapshot=system["garden_id"],
            garden_name_snapshot=system["garden_name"],
        )
        return result

    node = conn.execute(
        "SELECT node_id, name, garden_id, system_id, registration_generation FROM nodes "
        "WHERE node_id = ? AND removed_at IS NULL",
        (scope_id,),
    ).fetchone()
    if not node:
        raise HTTPException(404)
    require_registration(node, expected_registration_id)
    result.update(
        node_id_snapshot=node["node_id"],
        node_name_snapshot=node["name"],
        node_generation_snapshot=node["registration_generation"],
    )

    if node["system_id"] is not None:
        system = conn.execute(
            """
            SELECT s.system_id, s.name AS system_name,
                   g.garden_id, g.name AS garden_name
            FROM systems s
            JOIN gardens g ON g.garden_id = s.garden_id
            WHERE s.system_id = ?
            """,
            (node["system_id"],),
        ).fetchone()
        if not system:
            _domain_error(409, "context_inconsistent", "Node system context is missing.")
        if node["garden_id"] != system["garden_id"]:
            _domain_error(
                409,
                "context_inconsistent",
                "Node and system refer to different gardens.",
            )
        result.update(
            system_id_snapshot=system["system_id"],
            system_name_snapshot=system["system_name"],
            garden_id_snapshot=system["garden_id"],
            garden_name_snapshot=system["garden_name"],
        )
    elif node["garden_id"] is not None:
        garden = conn.execute(
            "SELECT garden_id, name FROM gardens WHERE garden_id = ?",
            (node["garden_id"],),
        ).fetchone()
        if not garden:
            _domain_error(409, "context_inconsistent", "Node garden context is missing.")
        result.update(
            garden_id_snapshot=garden["garden_id"],
            garden_name_snapshot=garden["name"],
        )
    return result


_READ_SELECT = """
    SELECT je.*,
           cg.garden_id AS current_garden_id, cg.name AS current_garden_name,
           cs.system_id AS current_system_id, cs.name AS current_system_name,
           cn.node_id AS current_node_id, cn.name AS current_node_name
    FROM journal_entries je
    LEFT JOIN gardens cg ON cg.garden_id = je.garden_id_snapshot
    LEFT JOIN systems cs ON cs.system_id = je.system_id_snapshot
    LEFT JOIN nodes cn ON cn.node_id = je.node_id_snapshot
      AND cn.registration_generation = je.node_generation_snapshot
      AND cn.removed_at IS NULL
"""


def _context_item(row, entity: str) -> dict | None:
    entity_id = row[f"{entity}_id_snapshot"]
    if entity_id is None:
        return None
    current_id = row[f"current_{entity}_id"]
    result = {
        "entity_type": entity,
        "entity_id": entity_id,
        "snapshot_name": row[f"{entity}_name_snapshot"],
        "current_name": row[f"current_{entity}_name"] if current_id else None,
        "availability": "available" if current_id else "deleted",
    }
    if entity == "node":
        generation = row["node_generation_snapshot"]
        result["registration_id"] = registration_id(generation) if generation else None
    return result


def _read_model(row, *, detail: bool = False) -> dict:
    body = row["body"]
    result = {
        "item_id": row["entry_id"],
        "item_type": "entry",
        "category": "activity",
        "subtype": row["subtype"],
        "title": row["title"],
        "body_preview": body[:240] if body is not None else None,
        "revision": row["revision"],
        "time": {
            "effective_date": row["effective_date"],
            "effective_at": row["effective_at"],
            "precision": row["time_precision"],
            "recorded_at": row["created_at"],
            "timezone": row["timezone"],
        },
        "context": {
            "garden": _context_item(row, "garden"),
            "system": _context_item(row, "system"),
            "node": _context_item(row, "node"),
            "related": [],
        },
        "grow": None,
        "media": [],
        "allowed_actions": ["open", "edit", "delete"],
    }
    if detail:
        result["body"] = body
    return result


_ALERT_READ_SELECT = """
    SELECT ae.*,
           COALESCE(ae.rule_name_snapshot, ar.name) AS rule_name,
           ae.node_id AS node_id_snapshot,
           ae.generation_id AS node_generation_snapshot,
           cg.garden_id AS current_garden_id,
           cg.name AS current_garden_name,
           cs.system_id AS current_system_id,
           cs.name AS current_system_name,
           cn.node_id AS current_node_id,
           cn.name AS current_node_name,
           cfg.last_applied_config_version AS current_version
    FROM alert_events ae
    LEFT JOIN alert_rules ar ON ar.alert_rule_id = ae.alert_rule_id
    LEFT JOIN gardens cg ON cg.garden_id = ae.garden_id_snapshot
    LEFT JOIN systems cs ON cs.system_id = ae.system_id_snapshot
    LEFT JOIN nodes cn ON cn.node_id = ae.node_id
      AND cn.removed_at IS NULL
      AND cn.registration_generation = ae.generation_id
    LEFT JOIN node_config_state cfg ON cfg.node_id = cn.node_id
      AND cfg.generation_id = ae.generation_id
      AND cn.garden_id IS ae.garden_id_snapshot
      AND cn.system_id IS ae.system_id_snapshot
      AND cn.provisioning_state = 'provisioned'
"""


def _alert_binding(row) -> dict | None:
    # The generation and placement are part of the current_version JOIN.
    # Changed revisions can reuse a channel name for another physical device.
    version = row["applied_version_snapshot"]
    if (version is None or version != row["current_version"]
            or not row["device_id_snapshot"] or not row["unit_snapshot"]):
        return None
    return {
        "registration_id": registration_id(row["generation_id"]),
        "applied_version": version,
        "device_id": row["device_id_snapshot"],
        "measurement_id": row["measurement_id"],
        "unit": row["unit_snapshot"],
    }


def _instant_in_zone(value: str | None, zone: ZoneInfo) -> str | None:
    if value is None:
        return None
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        instant = instant.replace(tzinfo=timezone.utc)
    return instant.astimezone(zone).isoformat()


def _alert_read_model(row, tz_name: str, zone: ZoneInfo) -> dict:
    start_at = _instant_in_zone(row["triggered_at"], zone)
    end_at = _instant_in_zone(row["resolved_at"], zone)
    assert start_at is not None
    return {
        "item_id": f"alert:{row['alert_event_id']}",
        "item_type": "alert",
        "category": "alert",
        "subtype": "alert_episode",
        "title": row["title"],
        "body_preview": None,
        "revision": None,
        "time": {
            "effective_date": start_at[:10],
            "effective_at": start_at,
            "end_at": end_at,
            "precision": "datetime",
            "recorded_at": row["created_at"],
            "timezone": tz_name,
        },
        "context": {
            "garden": _context_item(row, "garden"),
            "system": _context_item(row, "system"),
            "node": _context_item(row, "node"),
            "related": [],
        },
        "grow": None,
        "media": [],
        "alert_episode": {
            "alert_event_id": row["alert_event_id"],
            "alert_rule_id": row["alert_rule_id"],
            "rule_name": row["rule_name"],
            "measurement_id": row["measurement_id"],
            "severity": row["severity"],
            "trigger_value": row["trigger_value"],
            "opening_value": row["opening_value"],
            "binding": _alert_binding(row),
            "threshold_context": (
                json.loads(row["threshold_context_json"])
                if row["threshold_context_json"] else None
            ),
            "lifecycle_status": row["lifecycle_status"],
            "resolution_source": row["resolution_source"],
            "closure_reason": row["closure_reason"],
            "triggered_at": row["triggered_at"],
            "last_triggered_at": row["last_triggered_at"],
            "resolved_at": row["resolved_at"],
        },
        "allowed_actions": ["open"],
    }


def read_attention_window(request: Request, conn: sqlite3.Connection) -> dict:
    """The caller pins both independent sections to one read snapshot."""
    tz_name, zone = _hub_zone(request)
    now = _now_utc()
    instant = datetime.fromisoformat(now)
    active = _attention_rows(
        conn, tz_name, zone, instant,
        _ALERT_READ_SELECT + """
            WHERE ae.lifecycle_status = 'open'
            ORDER BY ae.triggered_at DESC, ae.alert_event_id DESC
        """,
    )
    recent = _recent_closures(conn, tz_name, zone, instant)
    return {"hub_now": now, "timezone": tz_name, "active": active, "recent": recent}


# Migration 008 enforces a reason exactly on resolved episodes. Select row
# IDs from its covering (closure_reason, resolved_at) index before fetching
# event IDs, so old payloads need not be read. Include invalid clocks for
# explicit partial results.
_RECENT_CANDIDATES = """
    SELECT alert_event_id, resolved_at FROM alert_events
    WHERE rowid IN (
        SELECT rowid FROM alert_events WHERE closure_reason IS NOT NULL
          AND (julianday(resolved_at) >= julianday(?) OR julianday(resolved_at) IS NULL)
    )
"""


def _recent_closures(conn, tz_name, zone, now):
    # SQLite's julianday rounds to milliseconds. Use it only to skip old
    # history, then compare full instants including offsets and fractions.
    # Keep ten narrow keys in memory and join historical context only once.
    cutoff = now - timedelta(days=7)
    latest = []
    complete = True
    total = 0
    try:
        for event_id, value in conn.execute(_RECENT_CANDIDATES, (cutoff.isoformat(),)):
            try:
                end = datetime.fromisoformat(value)
                if end > now:
                    complete = False
                elif end >= cutoff:
                    total += 1
                    heapq.heappush(latest, (end, event_id))
                    if len(latest) > 10:
                        heapq.heappop(latest)
            except (ValueError, OverflowError, TypeError):
                complete = False
    except sqlite3.Error:
        complete = False
    ids = [key for _, key in sorted(latest, reverse=True)]
    if not ids:
        return {"items": [], "complete": complete, "total": 0 if complete else None}
    marks = ",".join("?" for _ in ids)
    recent = _attention_rows(
        conn, tz_name, zone, now,
        _ALERT_READ_SELECT + f" WHERE ae.alert_event_id IN ({marks})", ids,
    )
    recent["items"].sort(key=lambda item: ids.index(item["alert_episode"]["alert_event_id"]))
    recent["complete"] = complete and recent["complete"] and len(recent["items"]) == len(ids)
    recent["total"] = total if recent["complete"] else None
    return recent


def _attention_rows(conn, tz_name, zone, now, sql, params=()):
    """Retain usable evidence on a partial read. Never count a partial list."""
    items = []
    complete = True
    try:
        for row in conn.execute(sql, params):
            try:
                item = _alert_read_model(row, tz_name, zone)
                start = datetime.fromisoformat(row["triggered_at"])
                last = datetime.fromisoformat(row["last_triggered_at"])
                end = datetime.fromisoformat(row["resolved_at"]) if row["resolved_at"] else now
                episode = item["alert_episode"]
                threshold = episode["threshold_context"]
                if not start <= last <= end <= now or (
                    threshold is not None and not isinstance(threshold, dict)
                ):
                    complete = False
                    continue
                # Keep a proven historical unit even after losing today's
                # measurement target. A non-finite value must not break JSON
                # serialization of the other rows or the other section.
                episode["unit_snapshot"] = row["unit_snapshot"]
                json.dumps(episode, allow_nan=False)
                items.append(item)
            except (ValueError, OverflowError, TypeError):
                complete = False
    except sqlite3.Error:
        complete = False
    return {"items": items, "complete": complete, "total": len(items) if complete else None}


def _scan_dates(start: str, end: str) -> tuple[str, str]:
    # The same instant can land two dates apart across the date line. Keep
    # indexed SQL scans bounded and check the exact projected date below.
    first = date.fromordinal(max(1, date.fromisoformat(start).toordinal() - 2))
    last = date.fromordinal(min(date.max.toordinal(), date.fromisoformat(end).toordinal() + 2))
    return first.isoformat(), last.isoformat()


def _fetch_alert_rows(
    conn: sqlite3.Connection,
    start: str,
    end: str,
    zone: ZoneInfo,
    *,
    garden_id: str | None = None,
    system_id: str | None = None,
    node_id: str | None = None,
):
    first, last = _scan_dates(start, end)
    where = ["ae.triggered_at BETWEEN ? AND ?"]
    params: list = [first, last + "T23:59:59Z"]
    for expression, value in (
        ("ae.garden_id_snapshot", garden_id),
        ("ae.system_id_snapshot", system_id),
        ("ae.node_id", node_id),
    ):
        if value is not None:
            where.append(f"{expression} = ?")
            params.append(value)
    rows = conn.execute(
        _ALERT_READ_SELECT
        + " WHERE " + " AND ".join(where)
        + " ORDER BY ae.triggered_at ASC, ae.alert_event_id ASC",
        params,
    )
    return [row for row in rows if start <= _instant_in_zone(row["triggered_at"], zone)[:10] <= end]


def _order_instant(value: str | None) -> datetime | None:
    # The repeated hour on a fall-back day has two distinct UTC offsets.
    return datetime.fromisoformat(value) if value else None


def _projection_order(item: dict) -> tuple:
    """Canonical Journal order: a day runs chronologically, undated last.

    Items that name a time are placed on the day's clock; date-only items
    carry no position within the day and follow them in a deterministic
    recording order. Frontend presentation uses the same rule.
    """
    item_time = item["time"]
    return (
        item_time["effective_date"],
        1 if item_time["effective_at"] is None else 0,
        _order_instant(item_time["effective_at"]),
        item_time["recorded_at"],
        item["item_type"],
        item["item_id"],
    )


def _fetch_entry(conn: sqlite3.Connection, entry_id: str):
    return conn.execute(
        _READ_SELECT + " WHERE je.entry_id = ?", (entry_id,)
    ).fetchone()


def _validate_range(date_from: str, date_to: str) -> tuple[str, str]:
    start = _parse_date(date_from, range_error=True)
    end = _parse_date(date_to, range_error=True)
    days = (end - start).days + 1
    if days < 1 or days > _MAX_RANGE_DAYS:
        _domain_error(
            422,
            "invalid_date_range",
            "Date range must be ordered and contain at most 93 days inclusive.",
        )
    return start.isoformat(), end.isoformat()


@router.post("/entries", status_code=201)
def create_entry(
    body: CreateEntryRequest,
    request: Request,
    response: Response,
    db: SQLiteManager = Depends(get_db),
):
    tz_name, zone = _hub_zone(request)
    title = body.title.strip()
    if not 1 <= len(title) <= 160:
        _domain_error(
            422, "invalid_title", "Trimmed title must contain 1 to 160 characters."
        )
    scope_type, scope_id = _normalize_scope(body.scope)
    fingerprint = _fingerprint(
        body.subtype, title, body.body, body.effective, scope_type, scope_id,
        body.scope.expected_registration_id,
    )

    with db.transaction() as conn:
        existing = conn.execute(
            "SELECT entry_id, request_fingerprint FROM journal_entries "
            "WHERE client_request_id = ?",
            (body.client_request_id,),
        ).fetchone()
        if existing:
            if existing["request_fingerprint"] != fingerprint:
                _domain_error(
                    409,
                    "idempotency_key_reused",
                    "client_request_id was already used for different content.",
                )
            row = _fetch_entry(conn, existing["entry_id"])
            response.status_code = 200
            return _read_model(row, detail=True)

        _check_deleted(conn, body.client_request_id)
        effective = _normalize_effective(body.effective, zone, body.subtype)
        context = _resolve_context(
            conn, scope_type, scope_id, body.scope.expected_registration_id
        )
        entry_id = f"je_{secrets.token_hex(8)}"
        now = _now_utc()
        conn.execute(
            """
            INSERT INTO journal_entries (
                entry_id, client_request_id, request_fingerprint,
                subtype, title, body, effective_date, effective_at,
                time_precision, timezone, scope_type, scope_id_snapshot,
                garden_id_snapshot, garden_name_snapshot,
                system_id_snapshot, system_name_snapshot,
                node_id_snapshot, node_name_snapshot, node_generation_snapshot,
                revision, created_at, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?
            )
            """,
            (
                entry_id, body.client_request_id, fingerprint,
                body.subtype, title, body.body,
                effective["effective_date"], effective["effective_at"],
                effective["time_precision"], tz_name,
                context["scope_type"], context["scope_id_snapshot"],
                context["garden_id_snapshot"], context["garden_name_snapshot"],
                context["system_id_snapshot"], context["system_name_snapshot"],
                context["node_id_snapshot"], context["node_name_snapshot"],
                context["node_generation_snapshot"],
                now, now,
            ),
        )
        row = _fetch_entry(conn, entry_id)
    return _read_model(row, detail=True)


def _check_deleted(conn: sqlite3.Connection, client_request_id: str) -> None:
    if conn.execute(
        "SELECT 1 FROM journal_deleted_requests WHERE client_request_id = ?",
        (client_request_id,),
    ).fetchone():
        _domain_error(410, "entry_deleted", "The entry for this request was deleted.")


@router.get("/requests/{client_request_id}")
def lookup_request(client_request_id: str, db: SQLiteManager = Depends(get_db)):
    """Recover a lost create response without starting a new write."""
    with db.snapshot() as conn:
        row = conn.execute(
            _READ_SELECT + " WHERE je.client_request_id = ?", (client_request_id,)
        ).fetchone()
        if row is not None:
            return _read_model(row, detail=True)
        _check_deleted(conn, client_request_id)
        raise HTTPException(404)


@router.get("/state")
def journal_state(
    request: Request, db: SQLiteManager = Depends(get_db), include_clock: bool = False
):
    """Current contents remain distinct from the history used for first run."""
    tz_name, zone = _hub_zone(request)
    with db.snapshot() as conn:
        manual = bool(conn.execute("SELECT 1 FROM journal_entries LIMIT 1").fetchone())
        alerts = False
        alert_source = "available"
        try:
            alerts = bool(conn.execute("SELECT 1 FROM alert_events LIMIT 1").fetchone())
        except sqlite3.Error:
            alert_source = "unavailable"
        now = datetime.now(zone)
        result = {
            "timezone": tz_name,
            "today": now.date().isoformat(),
            "has_any_items": manual or alerts,
            "sources": {"manual": "available", "alerts": alert_source},
        }
        if include_clock:
            history = conn.execute("SELECT has_history FROM journal_history").fetchone()[0]
            result["has_history"] = (
                None if history is None or (not history and alert_source != "available")
                else bool(history)
            )
            result["hub_now"] = now.isoformat(timespec="seconds")
    return result


def _manual_window(
    conn: sqlite3.Connection,
    start: str,
    end: str,
    tz_name: str,
    zone: ZoneInfo,
    *,
    garden_id: str | None = None,
    system_id: str | None = None,
    node_id: str | None = None,
    subtype: str | None = None,
) -> list[dict]:
    """Select by current Hub day, preserving the authored detail in storage."""
    where = ["je.effective_date BETWEEN ? AND ?"]
    params = list(_scan_dates(start, end))
    for column, value in (
        ("garden_id_snapshot", garden_id),
        ("system_id_snapshot", system_id),
        ("node_id_snapshot", node_id),
        ("subtype", subtype),
    ):
        if value is not None:
            where.append(f"je.{column} = ?")
            params.append(value)
    rows = conn.execute(_READ_SELECT + " WHERE " + " AND ".join(where), params)
    projected = []
    for row in rows:
        view = dict(row)
        if row["time_precision"] == "datetime" and row["timezone"] != tz_name:
            instant = datetime.fromisoformat(row["effective_at"])
            if instant.tzinfo is None:
                raise ValueError("Timed Journal entry lacks its original offset")
            local = instant.astimezone(zone)
            view.update(
                effective_date=local.date().isoformat(),
                effective_at=local.isoformat(timespec="minutes"),
                timezone=tz_name,
            )
        if start <= view["effective_date"] <= end:
            projected.append(view)
    return projected


@router.get("/items")
def list_items(
    request: Request,
    date_from: str = Query(...),
    date_to: str = Query(...),
    garden_id: str | None = Query(None),
    system_id: str | None = Query(None),
    node_id: str | None = Query(None),
    subtype: Subtype | None = Query(None),
    event_type: EventType | None = Query(None),
    db: SQLiteManager = Depends(get_db),
):
    start, end = _validate_range(date_from, date_to)
    tz_name, zone = _hub_zone(request)
    conn = db.get_connection()
    items: list[dict] = []
    sources = {"manual": "not_requested", "alerts": "not_requested"}

    if event_type != "alerts":
        rows = _manual_window(
            conn, start, end, tz_name, zone,
            garden_id=garden_id, system_id=system_id, node_id=node_id, subtype=subtype,
        )
        items.extend(_read_model(row) for row in rows)
        sources["manual"] = "available"

    # A manual subtype is an explicit manual-entry filter. It cannot match an
    # Alert Episode, even when event_type was omitted for backwards compatibility.
    if event_type != "manual" and subtype is None:
        try:
            alert_rows = _fetch_alert_rows(
                conn, start, end, zone,
                garden_id=garden_id,
                system_id=system_id,
                node_id=node_id,
            )
            items.extend([_alert_read_model(row, tz_name, zone) for row in alert_rows])
            sources["alerts"] = "available"
        except (sqlite3.Error, ValueError, OverflowError):
            # Alert projection is additive. A broken/unavailable Alert source
            # must never take the manual Journal authority down with it.
            sources["alerts"] = "unavailable"

    items.sort(key=_projection_order)
    counts: dict[str, int] = {}
    for item in items:
        key = item["time"]["effective_date"]
        counts[key] = counts.get(key, 0) + 1
    return {
        "timezone": tz_name,
        "range": {"date_from": start, "date_to": end},
        "items": items,
        "counts_by_date": counts,
        "sources": sources,
    }


@router.get("/items/{item_id}")
def get_item(item_id: str, db: SQLiteManager = Depends(get_db)):
    if not item_id.startswith("je_"):
        raise HTTPException(404)
    row = _fetch_entry(db.get_connection(), item_id)
    if not row:
        raise HTTPException(404)
    return _read_model(row, detail=True)


@router.patch("/entries/{entry_id}")
def patch_entry(
    entry_id: str,
    body: PatchEntryRequest,
    request: Request,
    db: SQLiteManager = Depends(get_db),
):
    supplied = body.model_fields_set - {"expected_revision"}
    editable = {"subtype", "title", "body", "effective", "scope"}
    if not supplied.intersection(editable):
        _domain_error(422, "empty_patch", "At least one editable field is required.")
    tz_name, zone = _hub_zone(request)

    with db.transaction() as conn:
        current = conn.execute(
            "SELECT * FROM journal_entries WHERE entry_id = ?", (entry_id,)
        ).fetchone()
        if not current:
            raise HTTPException(404)
        if current["revision"] != body.expected_revision:
            _domain_error(
                409,
                "edit_conflict",
                "The journal entry was edited by another request.",
                current_revision=current["revision"],
            )

        updates: dict[str, object] = {}
        if "subtype" in supplied and body.subtype is None:
            _domain_error(422, "invalid_subtype", "subtype cannot be null.")
        next_subtype = (
            body.subtype if "subtype" in supplied else current["subtype"]
        )
        if "subtype" in supplied:
            updates["subtype"] = body.subtype
        if "title" in supplied:
            if body.title is None:
                _domain_error(422, "invalid_title", "title cannot be null.")
            title = body.title.strip()
            if not 1 <= len(title) <= 160:
                _domain_error(
                    422,
                    "invalid_title",
                    "Trimmed title must contain 1 to 160 characters.",
                )
            updates["title"] = title
        if "body" in supplied:
            updates["body"] = body.body
        if "effective" in supplied:
            if body.effective is None:
                _domain_error(422, "invalid_effective", "effective cannot be null.")
            effective = _normalize_effective(body.effective, zone, next_subtype)
            updates.update(
                effective_date=effective["effective_date"],
                effective_at=effective["effective_at"],
                time_precision=effective["time_precision"],
                timezone=tz_name,
            )
        elif "subtype" in supplied and next_subtype != current["subtype"]:
            # A subtype change alone can invalidate a date that was legal for
            # the old subtype. The stored date is re-checked against the
            # resulting subtype rather than silently kept.
            _assert_stored_not_future(
                {
                    "effective_date": current["effective_date"],
                    "effective_at": current["effective_at"],
                    "time_precision": current["time_precision"],
                },
                zone,
                next_subtype,
            )
        if "scope" in supplied:
            if body.scope is None:
                _domain_error(422, "invalid_scope", "scope cannot be null.")
            scope_type, scope_id = _normalize_scope(body.scope)
            expected = body.scope.expected_registration_id
            generation = current["node_generation_snapshot"]
            if (
                scope_type != current["scope_type"]
                or scope_id != current["scope_id_snapshot"]
                or (expected is not None and (not generation or expected != registration_id(generation)))
            ):
                updates.update(_resolve_context(conn, scope_type, scope_id, expected))
            elif expected is not None:
                node = conn.execute(
                    "SELECT registration_generation FROM nodes WHERE node_id=? AND removed_at IS NULL",
                    (scope_id,),
                ).fetchone()
                if not node:
                    raise HTTPException(404)
                require_registration(node, expected)

        updates["revision"] = current["revision"] + 1
        updates["updated_at"] = _now_utc()
        set_clause = ", ".join(f"{key} = ?" for key in updates)
        conn.execute(
            f"UPDATE journal_entries SET {set_clause} WHERE entry_id = ?",
            list(updates.values()) + [entry_id],
        )
        row = _fetch_entry(conn, entry_id)
    return _read_model(row, detail=True)


@router.delete("/entries/{entry_id}", status_code=204)
def delete_entry(
    entry_id: str,
    db: SQLiteManager = Depends(get_db),
    expected_revision: Annotated[int | None, Query(ge=1)] = None,
):
    with db.transaction() as conn:
        # Preserve the old ID-only API. New clients always send the revision
        # the user actually saw. A later edit cannot pass the same DELETE.
        if expected_revision is None:
            cursor = conn.execute(
                "DELETE FROM journal_entries WHERE entry_id = ?", (entry_id,)
            )
        else:
            cursor = conn.execute(
                "DELETE FROM journal_entries WHERE entry_id = ? AND revision = ?",
                (entry_id, expected_revision),
            )
        if cursor.rowcount == 0:
            current = conn.execute(
                "SELECT revision FROM journal_entries WHERE entry_id = ?", (entry_id,)
            ).fetchone()
            if current is not None:
                _domain_error(
                    409, "edit_conflict", "This journal entry changed before deletion.",
                    current_revision=current["revision"],
                )
            raise HTTPException(404)


@router.get("/filter-options")
def filter_options(
    request: Request,
    date_from: str = Query(...),
    date_to: str = Query(...),
    db: SQLiteManager = Depends(get_db),
):
    start, end = _validate_range(date_from, date_to)
    conn = db.get_connection()
    tz_name, zone = _hub_zone(request)
    rows = _manual_window(conn, start, end, tz_name, zone)
    # Keep the latest matching snapshot for each option.
    rows.sort(key=lambda row: (
        row["effective_date"], row["time_precision"] == "datetime",
        _order_instant(row["effective_at"]), row["created_at"], row["entry_id"],
    ), reverse=True)
    alert_items: list[dict] = []
    alert_source = "available"
    try:
        alert_items = [
            _alert_read_model(row, tz_name, zone)
            for row in _fetch_alert_rows(conn, start, end, zone)
        ]
    except (sqlite3.Error, ValueError, OverflowError):
        alert_source = "unavailable"

    result: dict[str, object] = {"gardens": [], "systems": [], "nodes": []}
    for plural, entity in (
        ("gardens", "garden"), ("systems", "system"), ("nodes", "node")
    ):
        seen = set()
        options = []
        contexts = [_context_item(row, entity) for row in rows]
        contexts.extend(item["context"][entity] for item in reversed(alert_items))
        for context in contexts:
            if context is None:
                continue
            identity = context["entity_id"], context.get("registration_id")
            if identity in seen:
                continue
            seen.add(identity)
            options.append({k: v for k, v in context.items() if k != "entity_type"})
        options.sort(
            key=lambda item: (
                (item["current_name"] or item["snapshot_name"] or "").casefold(),
                item["entity_id"],
                item.get("registration_id") or "",
            )
        )
        result[plural] = options
    result["timezone"] = tz_name
    result["subtypes"] = sorted({row["subtype"] for row in rows})
    result["sources"] = {"manual": "available", "alerts": alert_source}
    return result
