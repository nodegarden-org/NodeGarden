"""Registration generation boundaries for active node truth."""

from __future__ import annotations

import secrets

from .db.influxdb import quote_influxql_string_literal


def new_generation_id() -> str:
    return f"gen_{secrets.token_hex(16)}"


def active_registration(conn, node_id: str):
    return conn.execute(
        "SELECT * FROM nodes WHERE node_id = ? AND removed_at IS NULL",
        (node_id,),
    ).fetchone()


def accepts_generation(node, payload: dict) -> bool:
    """Return whether a payload belongs to the active registration.

    Pre-A5 registrations are temporarily compatible with firmware that does
    not yet echo a generation. Reassociated and newly discovered registrations
    are strict: omission and mismatch both fail closed.
    """
    if node is None:
        return False
    supplied = payload.get("node_generation")
    current = node["registration_generation"]
    if supplied is not None:
        return isinstance(supplied, str) and supplied == current
    return not bool(node["generation_required"])


def current_generation(conn, node_id: str) -> str | None:
    node = active_registration(conn, node_id)
    return node["registration_generation"] if node is not None else None


def influx_generation_filter(node) -> str:
    """InfluxQL predicate isolating current evidence for one registration.

    Deliberately strict: this is what "is this node alive now" and "what is
    this node reading now" are built on, and neither may reach back into a
    previous lifecycle. History uses influx_lineage_filter instead.
    """
    generation = quote_influxql_string_literal(node["registration_generation"])
    exact = f'"registration_generation" = {generation}'
    if bool(node["generation_required"]):
        return exact
    # The one upgraded pre-A5 lifecycle may own legacy points that predate the
    # tag. Strict post-A5 generations never accept this compatibility branch.
    return f"({exact} OR \"registration_generation\" = '')"


def generation_lineage(conn, node) -> tuple[str, ...]:
    """Every generation belonging to this node's current continuous life.

    A generation boundary means one of two different things (migration 015):

        reinstall       the same logical node, repaired. The firmware was
                        erased and rewritten; the plant, the pot and the
                        person did not change, so the readings before and
                        after are one series.
        reassociation   the same board, now a different logical node. The
                        previous life's readings are not this node's.

    So the chain is walked back through reinstalls and stops at the first
    boundary that was not one. Returned oldest first; always contains at least
    the current generation.
    """
    current = node["registration_generation"]
    if conn is None or current is None:
        return (current,) if current else ()

    try:
        rows = conn.execute(
            """SELECT generation_id, generation_number, continuity
                 FROM node_lifecycle_history
                WHERE node_id = ?
                ORDER BY generation_number ASC""",
            (node["node_id"],),
        ).fetchall()
    except Exception:  # noqa: BLE001 — history must survive a missing table
        return (current,)

    by_id = {row["generation_id"]: row for row in rows}
    ordered = [row["generation_id"] for row in rows]
    if current not in by_id:
        return (current,)

    lineage = [current]
    index = ordered.index(current)
    while index > 0 and by_id[ordered[index]]["continuity"] == "reinstall":
        index -= 1
        lineage.append(ordered[index])
    return tuple(reversed(lineage))


def influx_lineage_filter(conn, node) -> str:
    """InfluxQL predicate for every generation in this node's current life.

    Used by history and by charted readings, so reflashing a node does not
    make its measurements disappear. Never used for command correlation:
    that stays pinned to the exact current generation, which is what makes a
    stale pre-reinstall ack fail closed.
    """
    lineage = generation_lineage(conn, node)
    if len(lineage) <= 1:
        return influx_generation_filter(node)

    clauses = [
        f'"registration_generation" = {quote_influxql_string_literal(g)}'
        for g in lineage
    ]
    if not bool(node["generation_required"]):
        clauses.append("\"registration_generation\" = ''")
    return "(" + " OR ".join(clauses) + ")"


def lineage_sql_filter(conn, node, column: str = "generation_id"):
    """SQL predicate + params for every generation in this node's current life.

    The SQLite counterpart to influx_lineage_filter, and for the same reason:
    a reinstall repairs a logical node, so the rows written before it still
    belong to the person looking at the product. Camera media is the first
    caller — snapshots and timelapses are owned by the logical node, not by
    the generation that happened to capture them.

    Returned as ``(predicate, params)`` so callers splice it into their own
    WHERE clause without ever building a literal:

        clause, params = lineage_sql_filter(conn, node)
        conn.execute(f"SELECT * FROM camera_snapshots "
                     f"WHERE node_id=? AND {clause}", [node_id, *params])

    Deliberately NOT for writes. Ingestion, command correlation, runtime
    truth and render finalization stay pinned to the exact current generation
    via node["registration_generation"], which is what makes a stale
    pre-reinstall event fail closed. Widening a read is a product decision;
    widening a write would be a safety regression.

    ``column`` is a code-owned identifier, never request text; it is validated
    so this helper can never become a place a caller injects SQL.
    """
    if not column.replace("_", "").replace(".", "").isalnum():
        raise ValueError(f"unsafe generation column: {column!r}")
    lineage = generation_lineage(conn, node)
    if not lineage:
        # No generation at all: match nothing rather than everything.
        return "0", []
    placeholders = ", ".join("?" for _ in lineage)
    return f"{column} IN ({placeholders})", list(lineage)
