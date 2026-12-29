-- ============================================================
-- Migration 009 — Journal Expectations (Journal Alpha Completion)
-- ============================================================
--
-- Journal gains one manual subtype, `expectation`: something the grower
-- expects to happen around a date. It is an ordinary authored record with no
-- reminder/task lifecycle — no due, overdue, or done state exists.
--
-- SQLite cannot widen a CHECK constraint in place, so journal_entries is
-- rebuilt with the same columns, checks and indexes plus the new subtype.
-- Every historical row is carried over unchanged.
--
-- The rule that only expectations may carry a future effective date is a
-- clock comparison, which a CHECK constraint cannot express deterministically.
-- It stays in the API layer with the hub timezone as the single authority.

CREATE TABLE journal_entries_009 (
    entry_id              TEXT PRIMARY KEY,
    client_request_id     TEXT NOT NULL UNIQUE,
    request_fingerprint   TEXT NOT NULL,

    subtype               TEXT NOT NULL
                          CHECK (subtype IN (
                              'note',
                              'observation',
                              'care',
                              'planting',
                              'nutrient_change',
                              'repotting',
                              'other',
                              'expectation'
                          )),
    title                 TEXT NOT NULL
                          CHECK (length(trim(title)) BETWEEN 1 AND 160),
    body                  TEXT
                          CHECK (body IS NULL OR length(body) <= 20000),

    effective_date        TEXT NOT NULL,
    effective_at          TEXT,
    time_precision        TEXT NOT NULL
                          CHECK (time_precision IN ('date', 'datetime')),
    timezone              TEXT NOT NULL,

    scope_type            TEXT NOT NULL
                          CHECK (scope_type IN (
                              'global', 'garden', 'system', 'node'
                          )),
    scope_id_snapshot     TEXT,

    garden_id_snapshot    TEXT,
    garden_name_snapshot  TEXT,
    system_id_snapshot    TEXT,
    system_name_snapshot  TEXT,
    node_id_snapshot      TEXT,
    node_name_snapshot    TEXT,
    node_generation_snapshot TEXT,

    revision              INTEGER NOT NULL DEFAULT 1
                          CHECK (revision >= 1),
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL,

    CHECK (
        (time_precision = 'date' AND effective_at IS NULL)
        OR
        (time_precision = 'datetime' AND effective_at IS NOT NULL)
    ),
    CHECK (
        (scope_type = 'global' AND scope_id_snapshot IS NULL)
        OR
        (scope_type != 'global' AND scope_id_snapshot IS NOT NULL)
    )
) STRICT;

INSERT INTO journal_entries_009 (
    entry_id, client_request_id, request_fingerprint,
    subtype, title, body,
    effective_date, effective_at, time_precision, timezone,
    scope_type, scope_id_snapshot,
    garden_id_snapshot, garden_name_snapshot,
    system_id_snapshot, system_name_snapshot,
    node_id_snapshot, node_name_snapshot, node_generation_snapshot,
    revision, created_at, updated_at
)
SELECT
    entry_id, client_request_id, request_fingerprint,
    subtype, title, body,
    effective_date, effective_at, time_precision, timezone,
    scope_type, scope_id_snapshot,
    garden_id_snapshot, garden_name_snapshot,
    system_id_snapshot, system_name_snapshot,
    node_id_snapshot, node_name_snapshot, node_generation_snapshot,
    revision, created_at, updated_at
FROM journal_entries;

DROP TABLE journal_entries;

ALTER TABLE journal_entries_009 RENAME TO journal_entries;

CREATE INDEX idx_journal_entries_effective_date
    ON journal_entries(effective_date);

CREATE INDEX idx_journal_entries_garden_snapshot
    ON journal_entries(garden_id_snapshot);

CREATE INDEX idx_journal_entries_system_snapshot
    ON journal_entries(system_id_snapshot);

CREATE INDEX idx_journal_entries_node_snapshot
    ON journal_entries(node_id_snapshot);

CREATE INDEX idx_journal_entries_list_order
    ON journal_entries(
        effective_date,
        time_precision,
        effective_at,
        created_at,
        entry_id
    );
