-- OTA F1-B: migration 019 — session, authority, baseline, admission and
-- receipt state (docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §10.6).
--
-- This is the contract's one schema boundary for F1-B Hub state. It creates
-- every table §10.6 names, with the constraints §10.6 assigns to them, so
-- later packages add writers, not tables.
--
-- Writers in this package (docs/OTA_SESSION_CONTROL_PLANE.md §7):
--   ota_node_authority   discovery (trigger below, same transaction as the
--                        nodes insert); the hello transaction; registration
--                        transactions (removal, recovery, reassociation) and
--                        the quarantine procedure through
--                        nodegarden.ota.session.apply_registration_change.
--   node_sessions        the hello transaction (nodegarden.ota.session).
--   ota_protocol_conflicts  the hello transaction (kind 'hello').
-- No writer yet (durable admission package): ota_baselines, ota_admissions,
-- ota_event_receipts, ota_operations.protocol_v/op_seq/fingerprint and the
-- reported-evidence pairs. Nothing here creates, admits or dispatches an OTA
-- operation, and no production gate changes.
--
-- Not in this migration: M7, the two legacy-operation triggers ("no legacy
-- operation can be created", "a legacy row can no longer enter
-- verifying/succeeded"). By contract §10.5/§10.6.1 they are a separate,
-- later, versioned migration (NNN_ota_legacy_transition_gate.sql, NNN the
-- next free version), applied once the v1 creation path (§6.6) exists and
-- M7 has its own approval (§10.7). This file is never edited to add them:
-- an applied version never runs again. Legacy creation and transitions are
-- unchanged here (report §8.3).
--
-- Identifier domains are those of §4.2.3: hex128 = 32 lowercase hex digits,
-- not all zero; gen_/bsl_/adm_ ids = prefix + hex128; sha256 = 64 lowercase
-- hex digits; u31 = 0 … 2147483647; pos31 = 1 … 2147483647.
--
-- Deletion: a nodes row is never hard-deleted by the product (removal sets
-- removed_at). ota_node_authority and node_sessions follow a hard delete
-- (database surgery, tests) by CASCADE, exactly like node_lifecycle_history.
-- Evidence tables refuse deletion and use RESTRICT, as migration 018 does;
-- a node with evidence therefore cannot be hard-deleted at all.

-- 1. Sessions (§5.2). One row per (node, boot, connection). The identity
-- columns are immutable; the state only moves forward: candidate → live or
-- expired, live → superseded, and nothing returns.
CREATE TABLE node_sessions (
    session_id          INTEGER PRIMARY KEY,
    node_id             TEXT NOT NULL
                        REFERENCES nodes(node_id) ON DELETE CASCADE,
    boot_id             TEXT NOT NULL
                        CHECK (length(boot_id) = 32
                               AND boot_id NOT GLOB '*[^0-9a-f]*'
                               AND boot_id GLOB '*[1-9a-f]*'),
    conn_seq            INTEGER NOT NULL
                        CHECK (conn_seq BETWEEN 1 AND 2147483647),
    session_nonce       TEXT NOT NULL
                        CHECK (length(session_nonce) = 32
                               AND session_nonce NOT GLOB '*[^0-9a-f]*'
                               AND session_nonce GLOB '*[1-9a-f]*'),
    session_v           INTEGER NOT NULL CHECK (session_v BETWEEN 1 AND 255),
    ota_v               INTEGER CHECK (ota_v IS NULL OR ota_v BETWEEN 1 AND 255),
    executor            TEXT NOT NULL
                        CHECK (executor IN ('absent', 'test_fake', 'ready')),
    first_seen_at       TEXT NOT NULL,

    state               TEXT NOT NULL
                        CHECK (state IN ('candidate', 'live', 'superseded',
                                         'expired')),
    challenge           TEXT NOT NULL
                        CHECK (length(challenge) = 32
                               AND challenge NOT GLOB '*[^0-9a-f]*'
                               AND challenge GLOB '*[1-9a-f]*'),
    challenge_issued_at TEXT NOT NULL,
    promoted_at         TEXT,
    superseded_at       TEXT,

    hello_seq_last      INTEGER NOT NULL
                        CHECK (hello_seq_last BETWEEN 1 AND 2147483647),
    snapshot_json       TEXT NOT NULL
                        CHECK (length(CAST(snapshot_json AS BLOB))
                               BETWEEN 2 AND 1536),
    last_seen_at        TEXT NOT NULL,

    UNIQUE (node_id, boot_id, conn_seq),
    UNIQUE (node_id, session_nonce),
    CHECK (CASE state
        WHEN 'candidate'  THEN promoted_at IS NULL AND superseded_at IS NULL
        WHEN 'expired'    THEN promoted_at IS NULL AND superseded_at IS NULL
        WHEN 'live'       THEN promoted_at IS NOT NULL AND superseded_at IS NULL
        ELSE promoted_at IS NOT NULL AND superseded_at IS NOT NULL END)
) STRICT;

-- At most one live session per node.
CREATE UNIQUE INDEX idx_node_sessions_one_live
    ON node_sessions(node_id) WHERE state = 'live';
CREATE INDEX idx_node_sessions_node_state
    ON node_sessions(node_id, state);

CREATE TRIGGER node_sessions_insert_guard
BEFORE INSERT ON node_sessions
WHEN NEW.state <> 'candidate'
BEGIN
    SELECT RAISE(ABORT, 'node_sessions: a session starts as candidate');
END;

CREATE TRIGGER node_sessions_identity_immutable
BEFORE UPDATE OF session_id, node_id, boot_id, conn_seq, session_nonce,
                 session_v, ota_v, executor, first_seen_at ON node_sessions
WHEN NEW.session_id IS NOT OLD.session_id
  OR NEW.node_id IS NOT OLD.node_id
  OR NEW.boot_id IS NOT OLD.boot_id
  OR NEW.conn_seq IS NOT OLD.conn_seq
  OR NEW.session_nonce IS NOT OLD.session_nonce
  OR NEW.session_v IS NOT OLD.session_v
  OR NEW.ota_v IS NOT OLD.ota_v
  OR NEW.executor IS NOT OLD.executor
  OR NEW.first_seen_at IS NOT OLD.first_seen_at
BEGIN
    SELECT RAISE(ABORT, 'node_sessions: session identity is immutable');
END;

CREATE TRIGGER node_sessions_state_forward
BEFORE UPDATE OF state ON node_sessions
WHEN NEW.state IS NOT OLD.state
 AND NOT ((OLD.state = 'candidate' AND NEW.state IN ('live', 'expired'))
       OR (OLD.state = 'live' AND NEW.state = 'superseded'))
BEGIN
    SELECT RAISE(ABORT, 'node_sessions: state transition not permitted');
END;

-- Only a candidate's challenge changes (fresh-challenge path, C-1
-- invalidation), and a change always stores a new value with its issue time.
CREATE TRIGGER node_sessions_challenge_guard
BEFORE UPDATE OF challenge, challenge_issued_at ON node_sessions
WHEN (NEW.challenge IS NOT OLD.challenge
      OR NEW.challenge_issued_at IS NOT OLD.challenge_issued_at)
 AND (OLD.state <> 'candidate' OR NEW.challenge = OLD.challenge)
BEGIN
    SELECT RAISE(ABORT, 'node_sessions: challenge change not permitted');
END;

-- hello_seq_last strictly increases; the snapshot changes only with it.
CREATE TRIGGER node_sessions_hello_seq_increases
BEFORE UPDATE OF hello_seq_last ON node_sessions
WHEN NEW.hello_seq_last <= OLD.hello_seq_last
BEGIN
    SELECT RAISE(ABORT, 'node_sessions: hello_seq_last must increase');
END;

CREATE TRIGGER node_sessions_snapshot_with_seq
BEFORE UPDATE OF snapshot_json ON node_sessions
WHEN NEW.snapshot_json IS NOT OLD.snapshot_json
 AND NEW.hello_seq_last <= OLD.hello_seq_last
BEGIN
    SELECT RAISE(ABORT, 'node_sessions: snapshot changes only with a newer hello');
END;

-- 2. Per-node OTA authority (§10.6). Created by discovery in the same
-- transaction as the nodes row (trigger below), and here for every node that
-- already exists.
CREATE TABLE ota_node_authority (
    node_id             TEXT PRIMARY KEY
                        REFERENCES nodes(node_id) ON DELETE CASCADE,
    op_seq_last         INTEGER NOT NULL DEFAULT 0
                        CHECK (op_seq_last BETWEEN 0 AND 2147483647),
    grant_rev           INTEGER NOT NULL DEFAULT 0
                        CHECK (grant_rev BETWEEN 0 AND 2147483647),
    grant_body_json     TEXT
                        CHECK (grant_body_json IS NULL
                               OR length(grant_body_json) BETWEEN 2 AND 512),
    live_session_id     INTEGER
                        REFERENCES node_sessions(session_id) ON DELETE SET NULL,
    fence              TEXT
                        CHECK (fence IS NULL
                               OR fence IN ('regressed', 'conflict',
                                            'quarantined')),
    fence_evidence_json TEXT,
    conflicts_dropped   INTEGER NOT NULL DEFAULT 0
                        CHECK (conflicts_dropped >= 0),
    orphans_dropped     INTEGER NOT NULL DEFAULT 0
                        CHECK (orphans_dropped >= 0),
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    CHECK ((fence IS NULL) = (fence_evidence_json IS NULL))
) STRICT;

CREATE TRIGGER ota_node_authority_node_immutable
BEFORE UPDATE OF node_id ON ota_node_authority
WHEN NEW.node_id IS NOT OLD.node_id
BEGIN
    SELECT RAISE(ABORT, 'ota_node_authority: node_id is immutable');
END;

-- grant_rev never decreases, and a body change ⇔ grant_rev + 1.
CREATE TRIGGER ota_node_authority_grant_rev
BEFORE UPDATE OF grant_rev, grant_body_json ON ota_node_authority
WHEN NOT ((NEW.grant_body_json IS OLD.grant_body_json
           AND NEW.grant_rev = OLD.grant_rev)
       OR (NEW.grant_body_json IS NOT OLD.grant_body_json
           AND NEW.grant_rev = OLD.grant_rev + 1))
BEGIN
    SELECT RAISE(ABORT, 'ota_node_authority: a grant body change is exactly grant_rev + 1');
END;

CREATE TRIGGER ota_node_authority_op_seq_monotonic
BEFORE UPDATE OF op_seq_last ON ota_node_authority
WHEN NEW.op_seq_last < OLD.op_seq_last
BEGIN
    SELECT RAISE(ABORT, 'ota_node_authority: op_seq_last never decreases');
END;

CREATE TRIGGER ota_node_authority_counters_monotonic
BEFORE UPDATE OF conflicts_dropped, orphans_dropped ON ota_node_authority
WHEN NEW.conflicts_dropped < OLD.conflicts_dropped
  OR NEW.orphans_dropped < OLD.orphans_dropped
BEGIN
    SELECT RAISE(ABORT, 'ota_node_authority: drop counters never decrease');
END;

-- The live pointer names a live session of this node.
CREATE TRIGGER ota_node_authority_live_session
BEFORE UPDATE OF live_session_id ON ota_node_authority
WHEN NEW.live_session_id IS NOT NULL
 AND NOT EXISTS (SELECT 1 FROM node_sessions s
                 WHERE s.session_id = NEW.live_session_id
                   AND s.node_id = NEW.node_id
                   AND s.state = 'live')
BEGIN
    SELECT RAISE(ABORT, 'ota_node_authority: live_session_id must name a live session of the node');
END;

CREATE TRIGGER ota_node_authority_insert_guard
BEFORE INSERT ON ota_node_authority
WHEN NEW.live_session_id IS NOT NULL OR NEW.grant_rev <> 0
  OR NEW.grant_body_json IS NOT NULL OR NEW.op_seq_last <> 0
BEGIN
    SELECT RAISE(ABORT, 'ota_node_authority: a new authority row starts empty');
END;

-- Discovery: the authority row is created with the nodes row (§5.2, F-08).
CREATE TRIGGER ota_node_authority_on_discovery
AFTER INSERT ON nodes
BEGIN
    INSERT INTO ota_node_authority (node_id, created_at, updated_at)
    VALUES (NEW.node_id, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),
            strftime('%Y-%m-%dT%H:%M:%SZ', 'now'));
END;

INSERT INTO ota_node_authority (node_id, created_at, updated_at)
SELECT node_id, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),
       strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
FROM nodes;

-- 3. Protocol conflicts (§10.6): append-only, bounded in code.
CREATE TABLE ota_protocol_conflicts (
    conflict_id         INTEGER PRIMARY KEY,
    node_id             TEXT NOT NULL
                        REFERENCES nodes(node_id) ON DELETE RESTRICT,
    kind                TEXT NOT NULL
                        CHECK (kind IN ('hello', 'admission', 'ledger')),
    key_json            TEXT NOT NULL CHECK (length(key_json) BETWEEN 2 AND 512),
    original_sha256     TEXT
                        CHECK (original_sha256 IS NULL
                               OR (length(original_sha256) = 64
                                   AND original_sha256 NOT GLOB '*[^0-9a-f]*')),
    conflicting_sha256  TEXT NOT NULL
                        CHECK (length(conflicting_sha256) = 64
                               AND conflicting_sha256 NOT GLOB '*[^0-9a-f]*'),
    payload_json        TEXT NOT NULL
                        CHECK (length(CAST(payload_json AS BLOB))
                               BETWEEN 2 AND 1536),
    receipt_json        TEXT,
    received_at         TEXT NOT NULL
) STRICT;

CREATE UNIQUE INDEX idx_ota_protocol_conflicts_ledger
    ON ota_protocol_conflicts(key_json, conflicting_sha256)
    WHERE kind = 'ledger';
CREATE INDEX idx_ota_protocol_conflicts_node
    ON ota_protocol_conflicts(node_id, kind);

CREATE TRIGGER ota_protocol_conflicts_append_only
BEFORE UPDATE ON ota_protocol_conflicts
BEGIN
    SELECT RAISE(ABORT, 'ota_protocol_conflicts: append-only');
END;

CREATE TRIGGER ota_protocol_conflicts_no_delete
BEFORE DELETE ON ota_protocol_conflicts
BEGIN
    SELECT RAISE(ABORT, 'ota_protocol_conflicts: append-only');
END;

-- 4. Baseline decisions (§5.5.2, §4.5.3): one immutable row per context.
CREATE TABLE ota_baselines (
    baseline_id         TEXT PRIMARY KEY
                        CHECK (length(baseline_id) = 36
                               AND substr(baseline_id, 1, 4) = 'bsl_'
                               AND substr(baseline_id, 5) NOT GLOB '*[^0-9a-f]*'
                               AND substr(baseline_id, 5) GLOB '*[1-9a-f]*'),
    node_id             TEXT NOT NULL
                        REFERENCES nodes(node_id) ON DELETE RESTRICT,
    session_id          INTEGER NOT NULL
                        REFERENCES node_sessions(session_id) ON DELETE RESTRICT,
    grant_rev           INTEGER NOT NULL
                        CHECK (grant_rev BETWEEN 1 AND 2147483647),
    evidence_sha256     TEXT NOT NULL
                        CHECK (length(evidence_sha256) = 64
                               AND evidence_sha256 NOT GLOB '*[^0-9a-f]*'),
    kind                TEXT NOT NULL CHECK (kind IN ('automatic', 'operator')),
    node_generation     TEXT NOT NULL
                        CHECK (length(node_generation) = 36
                               AND substr(node_generation, 1, 4) = 'gen_'
                               AND substr(node_generation, 5) NOT GLOB '*[^0-9a-f]*'
                               AND substr(node_generation, 5) GLOB '*[1-9a-f]*'),
    generation_ordinal  INTEGER NOT NULL
                        CHECK (generation_ordinal BETWEEN 1 AND 2147483647),
    op_seq_floor        INTEGER NOT NULL
                        CHECK (op_seq_floor BETWEEN 0 AND 2147483647),
    expect_journal      TEXT NOT NULL
                        CHECK (expect_journal IN ('absent', 'degraded',
                               'external_change', 'unresolved', 'exhausted',
                               'corrupt', 'conflict', 'inconsistent',
                               'protocol_error')),
    expect_slot         TEXT NOT NULL CHECK (expect_slot IN ('ota_0', 'ota_1')),
    expect_app_sha256   TEXT NOT NULL
                        CHECK (length(expect_app_sha256) = 64
                               AND expect_app_sha256 NOT GLOB '*[^0-9a-f]*'),
    expect_image_len    INTEGER NOT NULL
                        CHECK (expect_image_len BETWEEN 1 AND 2147483647),
    operator            TEXT,
    node_evidence_json  TEXT NOT NULL,
    decided_at          TEXT NOT NULL,
    response_json       TEXT NOT NULL
                        CHECK (length(response_json) BETWEEN 2 AND 768),
    UNIQUE (session_id, grant_rev, evidence_sha256),
    CHECK ((kind = 'operator') = (operator IS NOT NULL))
) STRICT;

CREATE TRIGGER ota_baselines_insert_guard
BEFORE INSERT ON ota_baselines
WHEN NOT EXISTS (SELECT 1 FROM node_sessions s
                 WHERE s.session_id = NEW.session_id
                   AND s.node_id = NEW.node_id)
  OR NEW.op_seq_floor IS NOT (SELECT a.op_seq_last FROM ota_node_authority a
                              WHERE a.node_id = NEW.node_id)
BEGIN
    SELECT RAISE(ABORT, 'ota_baselines: session of the node, floor = op_seq_last');
END;

CREATE TRIGGER ota_baselines_immutable
BEFORE UPDATE ON ota_baselines
BEGIN
    SELECT RAISE(ABORT, 'ota_baselines: immutable');
END;

CREATE TRIGGER ota_baselines_no_delete
BEFORE DELETE ON ota_baselines
BEGIN
    SELECT RAISE(ABORT, 'ota_baselines: never deleted');
END;

-- 5. Operations: v1 columns (§6.6, §10.6, M4/M5). NULL on every legacy row.
ALTER TABLE ota_operations ADD COLUMN protocol_v INTEGER
    CHECK (protocol_v IS NULL OR protocol_v = 1);
ALTER TABLE ota_operations ADD COLUMN op_seq INTEGER
    CHECK (op_seq IS NULL OR op_seq BETWEEN 1 AND 2147483647);
ALTER TABLE ota_operations ADD COLUMN fingerprint TEXT
    CHECK (fingerprint IS NULL
           OR (length(fingerprint) = 64 AND fingerprint NOT GLOB '*[^0-9a-f]*'));
ALTER TABLE ota_operations ADD COLUMN installed_app_sha256 TEXT
    CHECK (installed_app_sha256 IS NULL
           OR (length(installed_app_sha256) = 64
               AND installed_app_sha256 NOT GLOB '*[^0-9a-f]*'));
ALTER TABLE ota_operations ADD COLUMN installed_image_len INTEGER
    CHECK (installed_image_len IS NULL
           OR installed_image_len BETWEEN 1 AND 2147483647);
ALTER TABLE ota_operations ADD COLUMN confirmed_app_sha256 TEXT
    CHECK (confirmed_app_sha256 IS NULL
           OR (length(confirmed_app_sha256) = 64
               AND confirmed_app_sha256 NOT GLOB '*[^0-9a-f]*'));
ALTER TABLE ota_operations ADD COLUMN confirmed_image_len INTEGER
    CHECK (confirmed_image_len IS NULL
           OR confirmed_image_len BETWEEN 1 AND 2147483647);

CREATE UNIQUE INDEX idx_ota_operations_node_op_seq
    ON ota_operations(node_id, op_seq) WHERE op_seq IS NOT NULL;

-- A v1 row carries op_seq and fingerprint, and its op_seq is the one the same
-- transaction just allocated (§6.6). A legacy row carries neither, and no
-- reported-evidence pair.
CREATE TRIGGER ota_operations_v1_insert_guard
BEFORE INSERT ON ota_operations
WHEN (NEW.protocol_v = 1
      AND (NEW.op_seq IS NULL OR NEW.fingerprint IS NULL
           OR NEW.op_seq IS NOT (SELECT a.op_seq_last FROM ota_node_authority a
                                 WHERE a.node_id = NEW.node_id)))
  OR (NEW.protocol_v IS NULL
      AND (NEW.op_seq IS NOT NULL OR NEW.fingerprint IS NOT NULL))
  OR NEW.installed_app_sha256 IS NOT NULL OR NEW.installed_image_len IS NOT NULL
  OR NEW.confirmed_app_sha256 IS NOT NULL OR NEW.confirmed_image_len IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'ota_operations: v1 columns at creation');
END;

CREATE TRIGGER ota_operations_v1_identity_immutable
BEFORE UPDATE OF protocol_v, op_seq, fingerprint ON ota_operations
WHEN NEW.protocol_v IS NOT OLD.protocol_v
  OR NEW.op_seq IS NOT OLD.op_seq
  OR NEW.fingerprint IS NOT OLD.fingerprint
BEGIN
    SELECT RAISE(ABORT, 'ota_operations: protocol_v, op_seq and fingerprint are immutable');
END;

-- M4: each reported pair is all-or-none, written once, equal to the binding,
-- and only on v1 rows.
CREATE TRIGGER ota_operations_evidence_pairs
BEFORE UPDATE OF installed_app_sha256, installed_image_len,
                 confirmed_app_sha256, confirmed_image_len ON ota_operations
WHEN ((NEW.installed_app_sha256 IS NULL) <> (NEW.installed_image_len IS NULL))
  OR ((NEW.confirmed_app_sha256 IS NULL) <> (NEW.confirmed_image_len IS NULL))
  OR (OLD.installed_app_sha256 IS NOT NULL
      AND (NEW.installed_app_sha256 IS NOT OLD.installed_app_sha256
           OR NEW.installed_image_len IS NOT OLD.installed_image_len))
  OR (OLD.confirmed_app_sha256 IS NOT NULL
      AND (NEW.confirmed_app_sha256 IS NOT OLD.confirmed_app_sha256
           OR NEW.confirmed_image_len IS NOT OLD.confirmed_image_len))
  OR (NEW.installed_app_sha256 IS NOT NULL
      AND (NEW.installed_app_sha256 IS NOT NEW.artifact_sha256
           OR NEW.installed_image_len IS NOT NEW.artifact_size))
  OR (NEW.confirmed_app_sha256 IS NOT NULL
      AND (NEW.confirmed_app_sha256 IS NOT NEW.artifact_sha256
           OR NEW.confirmed_image_len IS NOT NEW.artifact_size))
  OR (NEW.protocol_v IS NULL
      AND (NEW.installed_app_sha256 IS NOT NULL
           OR NEW.confirmed_app_sha256 IS NOT NULL))
BEGIN
    SELECT RAISE(ABORT, 'ota_operations: reported identity pair');
END;

-- M4/M5: a v1 row is installed only with its installed pair, and verifying or
-- succeeded only with both pairs.
CREATE TRIGGER ota_operations_v1_success_identity
BEFORE UPDATE OF state ON ota_operations
WHEN NEW.protocol_v = 1 AND NEW.state IS NOT OLD.state
 AND ((NEW.state IN ('installed', 'verifying', 'succeeded')
       AND NEW.installed_app_sha256 IS NULL)
   OR (NEW.state IN ('verifying', 'succeeded')
       AND NEW.confirmed_app_sha256 IS NULL))
BEGIN
    SELECT RAISE(ABORT, 'ota_operations: v1 state requires reported identity');
END;

-- 6. Admission decisions (§6.1): one immutable positive decision per
-- operation, with its exact execution context and response bytes.
CREATE TABLE ota_admissions (
    admission_id        TEXT PRIMARY KEY
                        CHECK (length(admission_id) = 36
                               AND substr(admission_id, 1, 4) = 'adm_'
                               AND substr(admission_id, 5) NOT GLOB '*[^0-9a-f]*'
                               AND substr(admission_id, 5) GLOB '*[1-9a-f]*'),
    operation_id        TEXT NOT NULL UNIQUE
                        REFERENCES ota_operations(operation_id) ON DELETE RESTRICT,
    node_id             TEXT NOT NULL
                        REFERENCES nodes(node_id) ON DELETE RESTRICT,
    node_generation     TEXT NOT NULL,
    command_id          TEXT NOT NULL,
    op_seq              INTEGER NOT NULL CHECK (op_seq BETWEEN 1 AND 2147483647),
    fingerprint         TEXT NOT NULL
                        CHECK (length(fingerprint) = 64
                               AND fingerprint NOT GLOB '*[^0-9a-f]*'),
    boot_id             TEXT NOT NULL
                        CHECK (length(boot_id) = 32
                               AND boot_id NOT GLOB '*[^0-9a-f]*'
                               AND boot_id GLOB '*[1-9a-f]*'),
    session_nonce       TEXT NOT NULL
                        CHECK (length(session_nonce) = 32
                               AND session_nonce NOT GLOB '*[^0-9a-f]*'
                               AND session_nonce GLOB '*[1-9a-f]*'),
    admission_nonce     TEXT NOT NULL
                        CHECK (length(admission_nonce) = 32
                               AND admission_nonce NOT GLOB '*[^0-9a-f]*'
                               AND admission_nonce GLOB '*[1-9a-f]*'),
    source_slot         TEXT NOT NULL CHECK (source_slot IN ('ota_0', 'ota_1')),
    source_app_sha256   TEXT NOT NULL
                        CHECK (length(source_app_sha256) = 64
                               AND source_app_sha256 NOT GLOB '*[^0-9a-f]*'),
    source_image_len    INTEGER NOT NULL
                        CHECK (source_image_len BETWEEN 1 AND 2147483647),
    source_fw_version   TEXT NOT NULL,
    source_fw_build_hash TEXT NOT NULL,
    dest_slot           TEXT NOT NULL CHECK (dest_slot IN ('ota_0', 'ota_1')),
    decided_at          TEXT NOT NULL,
    response_json       TEXT NOT NULL
                        CHECK (length(response_json) BETWEEN 2 AND 768),
    UNIQUE (node_id, admission_nonce)
) STRICT;

CREATE TRIGGER ota_admissions_immutable
BEFORE UPDATE ON ota_admissions
BEGIN
    SELECT RAISE(ABORT, 'ota_admissions: immutable');
END;

CREATE TRIGGER ota_admissions_no_delete
BEFORE DELETE ON ota_admissions
BEGIN
    SELECT RAISE(ABORT, 'ota_admissions: never deleted');
END;

-- 7. Receipt ledger (§10.1.1): one row per durable node event; content
-- immutable; staged → final once; final immutable; never deleted.
CREATE TABLE ota_event_receipts (
    receipt_id          INTEGER PRIMARY KEY,
    node_id             TEXT NOT NULL
                        REFERENCES nodes(node_id) ON DELETE RESTRICT,
    node_generation     TEXT NOT NULL,
    command_id          TEXT NOT NULL,
    event_seq           INTEGER NOT NULL CHECK (event_seq BETWEEN 1 AND 3),
    event               TEXT NOT NULL
                        CHECK (event IN ('accepted', 'installed', 'confirmed',
                                         'rolled_back', 'failed')),
    payload_sha256      TEXT NOT NULL
                        CHECK (length(payload_sha256) = 64
                               AND payload_sha256 NOT GLOB '*[^0-9a-f]*'),
    payload_json        TEXT NOT NULL
                        CHECK (length(CAST(payload_json AS BLOB))
                               BETWEEN 2 AND 768),
    operation_id        TEXT
                        REFERENCES ota_operations(operation_id) ON DELETE RESTRICT,
    received_at         TEXT NOT NULL,
    final               INTEGER NOT NULL CHECK (final IN (0, 1)),
    disposition         TEXT NOT NULL
                        CHECK (disposition IN ('awaiting_predecessor',
                               'applied', 'retained', 'superseded', 'orphan',
                               'rejected_protocol', 'conflict')),
    applied             INTEGER NOT NULL CHECK (applied IN (0, 1)),
    h3b_disposition     TEXT,
    need_json           TEXT,
    receipt_json        TEXT,
    finalized_at        TEXT,
    UNIQUE (node_id, node_generation, command_id, event_seq),
    CHECK ((final = 0) = (disposition = 'awaiting_predecessor')),
    CHECK ((applied = 1) = (disposition = 'applied')),
    CHECK ((final = 1) = (finalized_at IS NOT NULL))
) STRICT;

CREATE TRIGGER ota_event_receipts_staged_once
BEFORE UPDATE ON ota_event_receipts
WHEN OLD.final = 1 OR NEW.final <> 1
  OR NEW.node_id IS NOT OLD.node_id
  OR NEW.node_generation IS NOT OLD.node_generation
  OR NEW.command_id IS NOT OLD.command_id
  OR NEW.event_seq IS NOT OLD.event_seq
  OR NEW.event IS NOT OLD.event
  OR NEW.payload_sha256 IS NOT OLD.payload_sha256
  OR NEW.payload_json IS NOT OLD.payload_json
  OR NEW.operation_id IS NOT OLD.operation_id
  OR NEW.received_at IS NOT OLD.received_at
BEGIN
    SELECT RAISE(ABORT, 'ota_event_receipts: content immutable; staged becomes final once');
END;

CREATE TRIGGER ota_event_receipts_no_delete
BEFORE DELETE ON ota_event_receipts
BEGIN
    SELECT RAISE(ABORT, 'ota_event_receipts: never deleted');
END;
