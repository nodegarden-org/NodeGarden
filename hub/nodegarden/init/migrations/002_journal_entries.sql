-- ============================================================
-- Migration 002 — Manual journal entries (Journal Slice 7A)
-- ============================================================

CREATE TABLE journal_entries (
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
                              'other'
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
