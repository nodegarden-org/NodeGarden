-- OTA F1-B: migration 020 — the operator re-anchor's audit record
-- (docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §5.6.3 step 6: "record
-- the re-anchor (audit evidence)"; docs/OTA_DURABLE_ADMISSION.md §6).
--
-- Why a migration: 019 created every table §10.6 lists, and §10.6 lists no
-- re-anchor record, while §5.6.3 requires one. The re-anchor transaction
-- (nodegarden.ota.session.reanchor) inserts exactly one row per re-anchor,
-- in the same transaction that opens the new generation, raises
-- op_seq_last, queues the recovery configuration, clears the fence and
-- recomputes the grant. Nothing else writes it.
--
-- Append-only, under the application's own SQLite settings
-- (recursive_triggers = 0, so a REPLACE conflict resolution deletes WITHOUT
-- firing a DELETE trigger): rows are never updated, deleted or replaced.
--   * UPDATE and DELETE abort (triggers).
--   * INSERT aborts BEFORE any conflict resolution when the row would
--     collide with an existing one: the same reanchor_id, the same new
--     generation, or the same (node, generation number). INSERT OR REPLACE
--     and REPLACE INTO therefore can neither replace nor delete a record.
--     The UNIQUE indexes repeat the authority boundary for plain INSERT.
--   * Each re-anchor opens exactly one generation (§5.6.3 step 2), so the
--     new generation and its (node, number) identify the authority boundary.
--     The row must name the node's lifecycle generations and a session of
--     that node: the consistency the single-column foreign keys cannot say.
--
-- Not in this migration: M7 (§10.5, §10.6.1). M7 stays a separate,
-- separately approved migration, NNN_ota_legacy_transition_gate.sql with the
-- next free version, applied only once its preconditions hold (§10.6.1;
-- docs/OTA_DURABLE_ADMISSION.md). This file adds one table, its indexes and
-- its guards; it changes no existing table, trigger or row.
CREATE TABLE ota_reanchors (
    reanchor_id              INTEGER PRIMARY KEY,
    node_id                  TEXT NOT NULL
                             REFERENCES nodes(node_id) ON DELETE RESTRICT,
    session_id               INTEGER NOT NULL
                             REFERENCES node_sessions(session_id) ON DELETE RESTRICT,
    operator                 TEXT NOT NULL
                             CHECK (length(operator) BETWEEN 1 AND 128),
    previous_generation      TEXT NOT NULL
                             REFERENCES node_lifecycle_history(generation_id)
                             ON DELETE RESTRICT,
    new_generation           TEXT NOT NULL
                             REFERENCES node_lifecycle_history(generation_id)
                             ON DELETE RESTRICT
                             CHECK (length(new_generation) = 36
                                    AND substr(new_generation, 1, 4) = 'gen_'
                                    AND substr(new_generation, 5) NOT GLOB '*[^0-9a-f]*'
                                    AND substr(new_generation, 5) GLOB '*[1-9a-f]*'),
    generation_number        INTEGER NOT NULL
                             CHECK (generation_number BETWEEN 1 AND 2147483647),
    reported_ordinal         INTEGER NOT NULL CHECK (reported_ordinal >= 0),
    reported_mark            INTEGER NOT NULL CHECK (reported_mark >= 0),
    reported_config_version  INTEGER NOT NULL CHECK (reported_config_version >= 1),
    op_seq_last              INTEGER NOT NULL
                             CHECK (op_seq_last BETWEEN 0 AND 2147483647),
    config_version           INTEGER NOT NULL
                             CHECK (config_version BETWEEN 1 AND 4294967295),
    previous_fence           TEXT,
    previous_fence_evidence_json TEXT,
    decided_at               TEXT NOT NULL,
    CHECK (generation_number > reported_ordinal),
    CHECK (config_version > reported_config_version),
    CHECK (new_generation <> previous_generation)
) STRICT;

CREATE INDEX idx_ota_reanchors_node ON ota_reanchors(node_id);
CREATE UNIQUE INDEX idx_ota_reanchors_generation ON ota_reanchors(new_generation);
CREATE UNIQUE INDEX idx_ota_reanchors_node_number ON ota_reanchors(node_id, generation_number);

CREATE TRIGGER ota_reanchors_insert_guard
BEFORE INSERT ON ota_reanchors
WHEN EXISTS (SELECT 1 FROM ota_reanchors r
             WHERE r.reanchor_id = NEW.reanchor_id
                OR r.new_generation = NEW.new_generation
                OR (r.node_id = NEW.node_id AND r.generation_number = NEW.generation_number))
BEGIN
    SELECT RAISE(ABORT, 'ota_reanchors: append-only');
END;

CREATE TRIGGER ota_reanchors_binding
BEFORE INSERT ON ota_reanchors
WHEN NOT EXISTS (SELECT 1 FROM node_lifecycle_history h
                 WHERE h.generation_id = NEW.new_generation AND h.node_id = NEW.node_id
                   AND h.generation_number = NEW.generation_number)
  OR NOT EXISTS (SELECT 1 FROM node_lifecycle_history h
                 WHERE h.generation_id = NEW.previous_generation AND h.node_id = NEW.node_id)
  OR NOT EXISTS (SELECT 1 FROM node_sessions s
                 WHERE s.session_id = NEW.session_id AND s.node_id = NEW.node_id)
BEGIN
    SELECT RAISE(ABORT, 'ota_reanchors: binding');
END;

CREATE TRIGGER ota_reanchors_immutable
BEFORE UPDATE ON ota_reanchors
BEGIN
    SELECT RAISE(ABORT, 'ota_reanchors: append-only');
END;

CREATE TRIGGER ota_reanchors_no_delete
BEFORE DELETE ON ota_reanchors
BEGIN
    SELECT RAISE(ABORT, 'ota_reanchors: append-only');
END;
