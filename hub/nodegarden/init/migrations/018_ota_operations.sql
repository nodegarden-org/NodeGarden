-- OTA H3-B1: persistent OTA operations.
--
-- An OTA operation is one operator request to install one immutable artifact
-- on one node registration. It is not a command: node_commands stays the
-- MQTT transport (pending -> sent -> completed/failed/expired/superseded,
-- one command_id, the generic retry and generation rules), and each operation
-- owns exactly one 'ota' transport row. Everything the transport cannot say —
-- download, install, reboot, confirmation, health, "outcome unknown" — lives
-- here, so the generic ack semantics ('started' is terminal) stay exactly as
-- every other command relies on them.
--
-- Evidence is retained, never deleted: foreign keys are RESTRICT (nodes are
-- soft-removed, so nothing legitimate deletes a referenced node or command),
-- and delete triggers refuse removal of operations, events and requests.
--
-- NOTE for future migrations: ota_operations references node_commands. A
-- rebuild of node_commands in the 005/017 style (RENAME, CREATE, copy, DROP)
-- would rewrite or orphan that reference and must rebuild ota_operations too.
--
-- Nothing here enables OTA. 'ota' stays outside FIRMWARE_SUPPORTED_COMMANDS
-- and the delivery engine fails every active 'ota' transport row.

-- 1. Historical OTA transport rows. No product path has created one since the
-- trigger started refusing every node, and the delivery engine fails any it
-- finds; one can still sit active in a database the hub never delivered from.
-- None of them has an operation, so none can be delivered under the new model.
-- Close them the way the delivery engine would, so the one-active index below
-- can be created even over duplicates.
UPDATE node_commands
SET delivery_status = 'failed', failure_reason = 'firmware_not_supported',
    ack_deadline_at = NULL, next_attempt_at = NULL,
    terminal_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE cmd_type = 'ota' AND delivery_status IN ('pending', 'sent');

CREATE UNIQUE INDEX idx_commands_one_active_ota
    ON node_commands(node_id)
    WHERE cmd_type = 'ota' AND delivery_status IN ('pending', 'sent');

-- 2. Client idempotency keys. One key names one request — one artifact for a
-- set of nodes — and its digest covers the canonical parameters, so the same
-- key with different parameters is a conflict rather than a replay.
CREATE TABLE ota_requests (
    request_key      TEXT PRIMARY KEY
                     CHECK (length(request_key) BETWEEN 1 AND 128
                            AND request_key NOT GLOB '*[^!-~]*'),
    request_digest   TEXT NOT NULL
                     CHECK (length(request_digest) = 64
                            AND request_digest NOT GLOB '*[^0-9a-f]*'),
    artifact_sha256  TEXT NOT NULL
                     CHECK (length(artifact_sha256) = 64
                            AND artifact_sha256 NOT GLOB '*[^0-9a-f]*'),
    node_ids_json    TEXT NOT NULL,
    created_at       TEXT NOT NULL
) STRICT;

-- 3. Operations.
--
-- States:
--   active      queued, dispatched, downloading, installed, verifying
--   unresolved  unknown — no deadline, still blocks the node and retains the
--               artifact; only evidence or a lifecycle boundary resolves it
--   terminal    succeeded    verified: confirmed new boot + health evidence
--               failed       node-reported: install attempt failed, the
--                            running image was never switched; or
--                            hub-established BEFORE any possible send: a
--                            recognised pre-dispatch failure (the bound
--                            artifact is missing, damaged, contested or no
--                            longer the bound identity). Never after a send.
--               rolled_back  node-reported: the new image was rejected at
--                            boot and the previous image runs
--               declined     node-reported: the node did not attempt it
--                            (rejected, or claims already current — a claim,
--                            never a success)
--               expired      never dispatch-attempted; TTL elapsed
--               cancelled    never dispatch-attempted; closed administratively
--               abandoned    possibly dispatched; closed administratively
--                            (removal, generation replacement). Says nothing
--                            about what the node physically did.
CREATE TABLE ota_operations (
    operation_id      TEXT PRIMARY KEY
                      CHECK (length(operation_id) = 36
                             AND substr(operation_id, 1, 4) = 'ota_'
                             AND substr(operation_id, 5) NOT GLOB '*[^0-9a-f]*'),
    command_id        TEXT NOT NULL UNIQUE
                      REFERENCES node_commands(command_id) ON DELETE RESTRICT,
    node_id           TEXT NOT NULL
                      REFERENCES nodes(node_id) ON DELETE RESTRICT,
    node_generation   TEXT NOT NULL
                      CHECK (length(node_generation) BETWEEN 1 AND 128),
    request_key       TEXT
                      REFERENCES ota_requests(request_key) ON DELETE RESTRICT,

    -- Bound once, at creation; never re-resolved (trigger below).
    artifact_sha256   TEXT NOT NULL
                      CHECK (length(artifact_sha256) = 64
                             AND artifact_sha256 NOT GLOB '*[^0-9a-f]*'),
    artifact_size     INTEGER NOT NULL CHECK (artifact_size > 0),
    target_version    TEXT NOT NULL
                      CHECK (length(target_version) BETWEEN 1 AND 128
                             AND target_version NOT GLOB '*[^!-~]*'),
    target_build_hash TEXT NOT NULL
                      CHECK (length(target_build_hash) BETWEEN 1 AND 128
                             AND target_build_hash NOT GLOB '*[^!-~]*'),

    -- Target-policy snapshot: what the board/release contract said at
    -- creation. The node's board profile maps to a firmware target, and the
    -- hub's firmware store holds the release line of one target. It is NOT a
    -- verified property of the uploaded binary — artifact manifests carry no
    -- hardware target. Compatibility qualification is H2/F1.
    target_policy_source           TEXT NOT NULL
                                   CHECK (target_policy_source
                                          = 'board_profile_release_target_v1'),
    target_policy_board_profile_id TEXT NOT NULL,
    target_policy_board_target     TEXT NOT NULL,
    target_policy_release_target   TEXT NOT NULL,

    from_fw_version     TEXT,
    from_fw_build_hash  TEXT,

    state             TEXT NOT NULL CHECK (state IN (
                          'queued', 'dispatched', 'downloading', 'installed',
                          'verifying', 'unknown', 'succeeded', 'failed',
                          'rolled_back', 'declined', 'expired', 'cancelled',
                          'abandoned')),
    outcome_reason    TEXT CHECK (outcome_reason IS NULL OR (
                          length(outcome_reason) BETWEEN 1 AND 64
                          AND substr(outcome_reason, 1, 1) GLOB '[a-z]'
                          AND outcome_reason NOT GLOB '*[^a-z0-9_]*')),
    outcome_source    TEXT CHECK (outcome_source IS NULL OR outcome_source IN (
                          'node', 'hub', 'hub_verification', 'transport',
                          'lifecycle', 'operator')),
    unknown_reason    TEXT CHECK (unknown_reason IS NULL OR (
                          length(unknown_reason) BETWEEN 1 AND 64
                          AND substr(unknown_reason, 1, 1) GLOB '[a-z]'
                          AND unknown_reason NOT GLOB '*[^a-z0-9_]*')),
    unknown_at        TEXT,
    phase_deadline_at TEXT,

    -- Evidence. Write-once (trigger below); counters never decrease.
    dispatch_attempted_at   TEXT,
    dispatch_attempts       INTEGER NOT NULL DEFAULT 0
                            CHECK (dispatch_attempts >= 0),
    accepted_at             TEXT,
    installed_at            TEXT,
    installed_boot_id       TEXT,
    confirmed_at            TEXT,
    confirmed_boot_id       TEXT,
    confirmed_fw_version    TEXT,
    confirmed_fw_build_hash TEXT,
    health_observations     INTEGER NOT NULL DEFAULT 0
                            CHECK (health_observations >= 0),
    health_first_at         TEXT,
    health_last_at          TEXT,
    -- The node's own uptime at the last counted observation. Observations
    -- must strictly increase it, so a replayed message never counts twice.
    health_last_uptime_s    INTEGER
                            CHECK (health_last_uptime_s IS NULL
                                   OR health_last_uptime_s >= 0),
    terminal_at             TEXT,

    events_recorded   INTEGER NOT NULL DEFAULT 0 CHECK (events_recorded >= 0),
    events_dropped    INTEGER NOT NULL DEFAULT 0 CHECK (events_dropped >= 0),
    last_event_at     TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,

    UNIQUE (request_key, node_id),

    CHECK (target_policy_board_target = target_policy_release_target),

    -- Terminal means: an outcome, who established it, and when.
    CHECK ((state IN ('succeeded', 'failed', 'rolled_back', 'declined',
                      'expired', 'cancelled', 'abandoned'))
           = (terminal_at IS NOT NULL)),
    CHECK ((state IN ('succeeded', 'failed', 'rolled_back', 'declined',
                      'expired', 'cancelled', 'abandoned'))
           = (outcome_reason IS NOT NULL)),
    CHECK ((state IN ('succeeded', 'failed', 'rolled_back', 'declined',
                      'expired', 'cancelled', 'abandoned'))
           = (outcome_source IS NOT NULL)),
    CHECK (state <> 'unknown' OR (unknown_at IS NOT NULL
                                  AND unknown_reason IS NOT NULL)),
    CHECK (state IN ('queued', 'dispatched', 'downloading', 'installed',
                     'verifying') OR phase_deadline_at IS NULL),

    -- A CHECK that evaluates to NULL passes in SQLite. Every rule below is
    -- therefore written so that a missing value can only make it false:
    -- IS / IS NOT for comparisons with a nullable column, and an explicit
    -- IS NOT NULL before any '=' or IN that required evidence must satisfy.

    -- Who may establish which outcome. Administrative closure can never be
    -- recorded as a node-observed result, and only hub verification succeeds.
    CHECK (state <> 'succeeded' OR outcome_source IS 'hub_verification'),
    CHECK (state NOT IN ('rolled_back', 'declined') OR outcome_source IS 'node'),
    -- A failure is node evidence, or one of the recognised pre-dispatch
    -- failures the hub itself established (the list must match
    -- PREDISPATCH_FAILURE_REASONS in nodegarden/ota/operations.py).
    CHECK (state <> 'failed' OR outcome_source IS 'node'
           OR (outcome_source IS 'hub' AND outcome_reason IS NOT NULL
               AND outcome_reason IN (
                   'artifact_missing', 'artifact_integrity_failed',
                   'artifact_contested', 'artifact_mismatch'))),
    CHECK (outcome_source IS NOT 'hub' OR state = 'failed'),
    CHECK (state <> 'expired' OR outcome_source IS 'transport'),
    CHECK (state <> 'cancelled' OR (outcome_source IS NOT NULL
                                    AND outcome_source IN ('transport',
                                                           'lifecycle'))),
    CHECK (state <> 'abandoned' OR (outcome_source IS NOT NULL
                                    AND outcome_source IN ('lifecycle',
                                                           'operator'))),

    -- Expired, cancelled and a hub-established failure are only safe claims
    -- when no dispatch was ever attempted; every other state implies a
    -- dispatch attempt — so a node-reported failure always follows one. (The
    -- transport's own send history is checked by a trigger below.)
    CHECK ((state IN ('queued', 'expired', 'cancelled')
            OR (state = 'failed' AND outcome_source IS 'hub'))
           = (dispatch_attempted_at IS NULL)),
    CHECK ((dispatch_attempted_at IS NULL) = (dispatch_attempts = 0)),

    CHECK (state <> 'downloading' OR accepted_at IS NOT NULL),
    CHECK ((installed_at IS NULL) = (installed_boot_id IS NULL)),
    CHECK (state NOT IN ('installed', 'verifying', 'succeeded', 'rolled_back')
           OR installed_at IS NOT NULL),
    CHECK (state <> 'failed' OR installed_at IS NULL),

    -- Confirmation is a new boot running the bound identity: recorded
    -- completely or not at all.
    CHECK ((confirmed_at IS NULL) = (confirmed_boot_id IS NULL)
           AND (confirmed_at IS NULL) = (confirmed_fw_version IS NULL)
           AND (confirmed_at IS NULL) = (confirmed_fw_build_hash IS NULL)),
    CHECK (confirmed_at IS NULL OR (
               confirmed_boot_id IS NOT NULL
               AND installed_boot_id IS NOT NULL
               AND confirmed_boot_id <> installed_boot_id
               AND confirmed_fw_version IS NOT NULL
               AND confirmed_fw_version = target_version
               AND confirmed_fw_build_hash IS NOT NULL
               AND confirmed_fw_build_hash = target_build_hash)),
    CHECK (state NOT IN ('verifying', 'succeeded') OR confirmed_at IS NOT NULL),
    -- Health evidence is a count with its first and last hub time and the
    -- node's last uptime — all present once anything was counted.
    CHECK ((health_observations = 0) = (health_first_at IS NULL)),
    CHECK ((health_observations = 0) = (health_last_at IS NULL)),
    CHECK ((health_observations = 0) = (health_last_uptime_s IS NULL)),
    -- Structural floor only; the numeric health policy lives in
    -- nodegarden/ota/policy.py and is enforced by the service.
    CHECK (state <> 'succeeded' OR (health_observations > 0
                                    AND health_first_at IS NOT NULL
                                    AND health_last_at IS NOT NULL
                                    AND health_last_uptime_s IS NOT NULL
                                    AND confirmed_at IS NOT NULL
                                    AND health_last_at > confirmed_at))
) STRICT;

CREATE UNIQUE INDEX idx_ota_one_unresolved_per_node
    ON ota_operations(node_id)
    WHERE state IN ('queued', 'dispatched', 'downloading', 'installed',
                    'verifying', 'unknown');
CREATE INDEX idx_ota_operations_artifact
    ON ota_operations(artifact_sha256, state);
CREATE INDEX idx_ota_operations_deadline
    ON ota_operations(phase_deadline_at)
    WHERE state IN ('queued', 'dispatched', 'downloading', 'installed',
                    'verifying');
CREATE INDEX idx_ota_operations_node_created
    ON ota_operations(node_id, created_at DESC, operation_id DESC);

-- 4. Evidence log. Append-only; every state change is recorded, other
-- dispositions are bounded per operation by the service.
CREATE TABLE ota_operation_events (
    event_id      INTEGER PRIMARY KEY,
    operation_id  TEXT NOT NULL
                  REFERENCES ota_operations(operation_id) ON DELETE RESTRICT,
    seq           INTEGER NOT NULL CHECK (seq >= 1),
    recorded_at   TEXT NOT NULL,
    source        TEXT NOT NULL CHECK (source IN (
                      'hub', 'node', 'transport', 'lifecycle', 'deadline')),
    event         TEXT NOT NULL CHECK (
                      length(event) BETWEEN 1 AND 64
                      AND substr(event, 1, 1) GLOB '[a-z]'
                      AND event NOT GLOB '*[^a-z0-9_]*'),
    disposition   TEXT NOT NULL CHECK (disposition IN (
                      'applied', 'duplicate', 'out_of_order',
                      'ignored_terminal', 'rejected_evidence')),
    from_state    TEXT NOT NULL,
    to_state      TEXT NOT NULL,
    detail_json   TEXT,
    UNIQUE (operation_id, seq),
    CHECK (disposition = 'applied' OR from_state = to_state)
) STRICT;

-- 5. Integrity triggers.

-- An operation is born queued, bound to a pending 'ota' transport row of the
-- same node and the node's current registration.
CREATE TRIGGER ota_operation_insert_guard
BEFORE INSERT ON ota_operations
WHEN NEW.state <> 'queued'
  OR NOT EXISTS (
      SELECT 1 FROM node_commands nc
      WHERE nc.command_id = NEW.command_id
        AND nc.node_id = NEW.node_id
        AND nc.cmd_type = 'ota'
        AND nc.generation_id = NEW.node_generation
        AND nc.delivery_status = 'pending')
  OR NOT EXISTS (
      SELECT 1 FROM nodes n
      WHERE n.node_id = NEW.node_id
        AND n.removed_at IS NULL
        AND n.registration_generation = NEW.node_generation)
BEGIN
    SELECT RAISE(ABORT, 'ota_operation_unbound_transport');
END;

CREATE TRIGGER ota_operation_identity_immutable
BEFORE UPDATE ON ota_operations
WHEN NEW.operation_id IS NOT OLD.operation_id
  OR NEW.command_id IS NOT OLD.command_id
  OR NEW.node_id IS NOT OLD.node_id
  OR NEW.node_generation IS NOT OLD.node_generation
  OR NEW.request_key IS NOT OLD.request_key
  OR NEW.artifact_sha256 IS NOT OLD.artifact_sha256
  OR NEW.artifact_size IS NOT OLD.artifact_size
  OR NEW.target_version IS NOT OLD.target_version
  OR NEW.target_build_hash IS NOT OLD.target_build_hash
  OR NEW.target_policy_source IS NOT OLD.target_policy_source
  OR NEW.target_policy_board_profile_id IS NOT OLD.target_policy_board_profile_id
  OR NEW.target_policy_board_target IS NOT OLD.target_policy_board_target
  OR NEW.target_policy_release_target IS NOT OLD.target_policy_release_target
  OR NEW.from_fw_version IS NOT OLD.from_fw_version
  OR NEW.from_fw_build_hash IS NOT OLD.from_fw_build_hash
  OR NEW.created_at IS NOT OLD.created_at
BEGIN
    SELECT RAISE(ABORT, 'ota_operation_identity_immutable');
END;

-- A terminal outcome is final, and so is the evidence it rests on. Only the
-- bookkeeping of late, non-applied events may still move.
CREATE TRIGGER ota_operation_terminal_final
BEFORE UPDATE ON ota_operations
WHEN OLD.state IN ('succeeded', 'failed', 'rolled_back', 'declined',
                   'expired', 'cancelled', 'abandoned')
 AND (NEW.state IS NOT OLD.state
      OR NEW.outcome_reason IS NOT OLD.outcome_reason
      OR NEW.outcome_source IS NOT OLD.outcome_source
      OR NEW.unknown_reason IS NOT OLD.unknown_reason
      OR NEW.unknown_at IS NOT OLD.unknown_at
      OR NEW.phase_deadline_at IS NOT OLD.phase_deadline_at
      OR NEW.dispatch_attempted_at IS NOT OLD.dispatch_attempted_at
      OR NEW.dispatch_attempts IS NOT OLD.dispatch_attempts
      OR NEW.accepted_at IS NOT OLD.accepted_at
      OR NEW.installed_at IS NOT OLD.installed_at
      OR NEW.installed_boot_id IS NOT OLD.installed_boot_id
      OR NEW.confirmed_at IS NOT OLD.confirmed_at
      OR NEW.confirmed_boot_id IS NOT OLD.confirmed_boot_id
      OR NEW.confirmed_fw_version IS NOT OLD.confirmed_fw_version
      OR NEW.confirmed_fw_build_hash IS NOT OLD.confirmed_fw_build_hash
      OR NEW.health_observations IS NOT OLD.health_observations
      OR NEW.health_first_at IS NOT OLD.health_first_at
      OR NEW.health_last_at IS NOT OLD.health_last_at
      OR NEW.health_last_uptime_s IS NOT OLD.health_last_uptime_s
      OR NEW.terminal_at IS NOT OLD.terminal_at)
BEGIN
    SELECT RAISE(ABORT, 'ota_operation_terminal_final');
END;

CREATE TRIGGER ota_operation_evidence_write_once
BEFORE UPDATE ON ota_operations
WHEN (OLD.dispatch_attempted_at IS NOT NULL
      AND NEW.dispatch_attempted_at IS NOT OLD.dispatch_attempted_at)
  OR NEW.dispatch_attempts < OLD.dispatch_attempts
  OR (OLD.accepted_at IS NOT NULL AND NEW.accepted_at IS NOT OLD.accepted_at)
  OR (OLD.installed_at IS NOT NULL AND NEW.installed_at IS NOT OLD.installed_at)
  OR (OLD.installed_boot_id IS NOT NULL
      AND NEW.installed_boot_id IS NOT OLD.installed_boot_id)
  OR (OLD.confirmed_at IS NOT NULL AND NEW.confirmed_at IS NOT OLD.confirmed_at)
  OR (OLD.confirmed_boot_id IS NOT NULL
      AND NEW.confirmed_boot_id IS NOT OLD.confirmed_boot_id)
  OR (OLD.confirmed_fw_version IS NOT NULL
      AND NEW.confirmed_fw_version IS NOT OLD.confirmed_fw_version)
  OR (OLD.confirmed_fw_build_hash IS NOT NULL
      AND NEW.confirmed_fw_build_hash IS NOT OLD.confirmed_fw_build_hash)
  OR NEW.health_observations < OLD.health_observations
  OR (OLD.health_first_at IS NOT NULL
      AND NEW.health_first_at IS NOT OLD.health_first_at)
  -- The node's uptime only moves forward, and a health observation only
  -- counts together with a strictly later uptime: a replay cannot count.
  OR (OLD.health_last_uptime_s IS NOT NULL
      AND NEW.health_last_uptime_s IS NOT OLD.health_last_uptime_s
      AND (NEW.health_last_uptime_s IS NULL
           OR NEW.health_last_uptime_s <= OLD.health_last_uptime_s))
  OR (NEW.health_observations > OLD.health_observations
      AND (NEW.health_last_uptime_s IS NULL
           OR (OLD.health_last_uptime_s IS NOT NULL
               AND NEW.health_last_uptime_s <= OLD.health_last_uptime_s)))
  OR NEW.events_recorded < OLD.events_recorded
  OR NEW.events_dropped < OLD.events_dropped
BEGIN
    SELECT RAISE(ABORT, 'ota_operation_evidence_write_once');
END;

-- The transition table. nodegarden/ota/operations.py TRANSITIONS must match
-- it exactly; a test compares the two pair by pair.
CREATE TRIGGER ota_operation_transition_guard
BEFORE UPDATE OF state ON ota_operations
WHEN NEW.state IS NOT OLD.state AND NOT (
       (OLD.state = 'queued'
        AND NEW.state IN ('dispatched', 'expired', 'cancelled', 'unknown',
                          'abandoned'))
    -- Only the hub can fail an operation nothing was sent for.
    OR (OLD.state = 'queued' AND NEW.state = 'failed'
        AND NEW.outcome_source IS 'hub')
    OR (OLD.state = 'dispatched'
        AND NEW.state IN ('downloading', 'installed', 'declined', 'failed',
                          'unknown', 'abandoned'))
    OR (OLD.state = 'downloading'
        AND NEW.state IN ('installed', 'failed', 'unknown', 'abandoned'))
    OR (OLD.state = 'installed'
        AND NEW.state IN ('verifying', 'rolled_back', 'unknown', 'abandoned'))
    OR (OLD.state = 'verifying'
        AND NEW.state IN ('succeeded', 'rolled_back', 'unknown', 'abandoned'))
    OR (OLD.state = 'unknown'
        AND NEW.state IN ('installed', 'verifying', 'failed', 'rolled_back',
                          'abandoned')))
BEGIN
    SELECT RAISE(ABORT, 'ota_operation_illegal_transition');
END;

-- W1: a hub-established failure needs the transport's word too. The
-- operation recorded no dispatch intent (CHECK above), and its transport is
-- still pending and shows no send and no publish attempt. After any possible
-- send an unconfirmed outcome stays 'unknown'.
CREATE TRIGGER ota_operation_hub_failure_guard
BEFORE UPDATE OF state ON ota_operations
WHEN NEW.state = 'failed' AND NEW.outcome_source IS 'hub'
 AND (OLD.state <> 'queued'
      OR OLD.dispatch_attempted_at IS NOT NULL
      OR NOT EXISTS (
          SELECT 1 FROM node_commands nc
          WHERE nc.command_id = NEW.command_id
            AND nc.delivery_status = 'pending'
            AND nc.last_sent_at IS NULL
            AND nc.delivery_attempts = 0))
BEGIN
    SELECT RAISE(ABORT, 'ota_hub_failure_after_possible_send');
END;

-- 'expired' and 'cancelled' claim that the node never got the command. The
-- CHECK above holds the operation's own intent to that; this holds the
-- transport's history to it too (last_sent_at, delivery_attempts), so no
-- write can claim certain non-execution after a possible send — the same
-- "intent OR transport history" rule the transport and lifecycle triggers
-- apply when they choose 'unknown' or 'abandoned' instead. Both may only
-- follow 'queued' (the transition guard refuses every other source state).
CREATE TRIGGER ota_operation_never_sent_guard
BEFORE UPDATE OF state ON ota_operations
WHEN NEW.state IN ('expired', 'cancelled') AND OLD.state = 'queued'
 AND (NEW.dispatch_attempted_at IS NOT NULL
      OR NOT EXISTS (
          SELECT 1 FROM node_commands nc
          WHERE nc.command_id = NEW.command_id
            AND nc.last_sent_at IS NULL
            AND nc.delivery_attempts = 0))
BEGIN
    SELECT RAISE(ABORT, 'ota_never_sent_after_possible_send');
END;

CREATE TRIGGER ota_operations_no_delete
BEFORE DELETE ON ota_operations
BEGIN
    SELECT RAISE(ABORT, 'ota_evidence_is_retained');
END;

-- INSERT OR REPLACE (and REPLACE INTO) resolves a key conflict by deleting
-- the existing row, and with recursive_triggers off — SQLite's default and
-- this hub's connection setting — that delete fires no delete trigger. So a
-- recorded row is also protected at insert time: an insert naming any key
-- an existing row holds is refused, whatever its conflict clause.
CREATE TRIGGER ota_operation_no_replace
BEFORE INSERT ON ota_operations
WHEN EXISTS (
    SELECT 1 FROM ota_operations o
    WHERE o.operation_id = NEW.operation_id
       OR o.command_id = NEW.command_id
       OR (o.request_key = NEW.request_key AND o.node_id = NEW.node_id)
       OR (o.node_id = NEW.node_id
           AND o.state IN ('queued', 'dispatched', 'downloading',
                           'installed', 'verifying', 'unknown')))
BEGIN
    SELECT RAISE(ABORT, 'ota_evidence_is_append_only');
END;

CREATE TRIGGER ota_operation_events_no_replace
BEFORE INSERT ON ota_operation_events
WHEN EXISTS (
    SELECT 1 FROM ota_operation_events e
    WHERE e.event_id = NEW.event_id
       OR (e.operation_id = NEW.operation_id AND e.seq = NEW.seq))
BEGIN
    SELECT RAISE(ABORT, 'ota_evidence_is_append_only');
END;

CREATE TRIGGER ota_requests_no_replace
BEFORE INSERT ON ota_requests
WHEN EXISTS (
    SELECT 1 FROM ota_requests r WHERE r.request_key = NEW.request_key)
BEGIN
    SELECT RAISE(ABORT, 'ota_evidence_is_append_only');
END;

CREATE TRIGGER ota_operation_events_no_delete
BEFORE DELETE ON ota_operation_events
BEGIN
    SELECT RAISE(ABORT, 'ota_evidence_is_retained');
END;

CREATE TRIGGER ota_operation_events_append_only
BEFORE UPDATE ON ota_operation_events
BEGIN
    SELECT RAISE(ABORT, 'ota_evidence_is_append_only');
END;

CREATE TRIGGER ota_requests_no_delete
BEFORE DELETE ON ota_requests
BEGIN
    SELECT RAISE(ABORT, 'ota_evidence_is_retained');
END;

CREATE TRIGGER ota_requests_immutable
BEFORE UPDATE ON ota_requests
BEGIN
    SELECT RAISE(ABORT, 'ota_evidence_is_append_only');
END;

-- A transport row an operation is bound to keeps its identity.
CREATE TRIGGER ota_transport_identity_immutable
BEFORE UPDATE OF command_id, node_id, cmd_type, generation_id ON node_commands
WHEN EXISTS (SELECT 1 FROM ota_operations o WHERE o.command_id = OLD.command_id)
 AND (NEW.command_id IS NOT OLD.command_id
      OR NEW.node_id IS NOT OLD.node_id
      OR NEW.cmd_type IS NOT OLD.cmd_type
      OR NEW.generation_id IS NOT OLD.generation_id)
BEGIN
    SELECT RAISE(ABORT, 'ota_transport_identity_immutable');
END;

-- 6. Lifecycle coupling. These triggers only ever touch OTA rows, select
-- their targets by state so they never meet the terminal/transition guards,
-- and never RAISE: no config, calibration, camera, removal or reinstall flow
-- can fail because of them.

-- The transport closed without the node's acceptance (expiry, delivery
-- failure such as the firmware_not_supported gate, supersession). Before any
-- dispatch attempt the node cannot have it: expired/cancelled is certain.
-- After an attempt, silence proves nothing: unknown. A node rejection of an
-- operation the hub dispatched is the one transport outcome that is itself
-- node evidence.
--
-- "Attempted" is the operation's own write-ahead marker OR the transport's
-- own history (last_sent_at, delivery_attempts). The second half is defence
-- in depth: should any path ever hand an 'ota' row to MQTT without marking
-- the operation first, the operation still cannot be called safely expired.
CREATE TRIGGER ota_transport_closed
AFTER UPDATE OF delivery_status ON node_commands
WHEN NEW.cmd_type = 'ota'
 AND OLD.delivery_status IN ('pending', 'sent')
 AND NEW.delivery_status IN ('failed', 'expired', 'superseded')
BEGIN
    INSERT INTO ota_operation_events (
        operation_id, seq, recorded_at, source, event, disposition,
        from_state, to_state, detail_json)
    SELECT o.operation_id, o.events_recorded + 1,
           COALESCE(NEW.terminal_at, strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
           'transport', 'transport_' || NEW.delivery_status, 'applied',
           o.state,
           CASE
               WHEN o.state = 'queued' AND NEW.last_sent_at IS NULL
                    AND NEW.delivery_attempts = 0
                    AND NEW.delivery_status = 'expired'
                   THEN 'expired'
               WHEN o.state = 'queued' AND NEW.last_sent_at IS NULL
                    AND NEW.delivery_attempts = 0
                   THEN 'cancelled'
               WHEN o.state = 'dispatched' AND NEW.ack_status = 'rejected'
                   THEN 'declined'
               ELSE 'unknown'
           END,
           CASE
               WHEN length(NEW.failure_reason) BETWEEN 1 AND 64
                    AND substr(NEW.failure_reason, 1, 1) GLOB '[a-z]'
                    AND NEW.failure_reason NOT GLOB '*[^a-z0-9_]*'
                   THEN '{"failure_reason":"' || NEW.failure_reason || '"}'
               ELSE NULL
           END
    FROM ota_operations o
    WHERE o.command_id = NEW.command_id
      AND o.state IN ('queued', 'dispatched');

    UPDATE ota_operations SET
        state = CASE
            WHEN state = 'queued' AND NEW.last_sent_at IS NULL
                 AND NEW.delivery_attempts = 0
                 AND NEW.delivery_status = 'expired'
                THEN 'expired'
            WHEN state = 'queued' AND NEW.last_sent_at IS NULL
                 AND NEW.delivery_attempts = 0
                THEN 'cancelled'
            WHEN state = 'dispatched' AND NEW.ack_status = 'rejected'
                THEN 'declined'
            ELSE 'unknown'
        END,
        outcome_reason = CASE
            WHEN state = 'queued' AND NEW.last_sent_at IS NULL
                 AND NEW.delivery_attempts = 0 THEN
                CASE
                    WHEN length(NEW.failure_reason) BETWEEN 1 AND 64
                         AND substr(NEW.failure_reason, 1, 1) GLOB '[a-z]'
                         AND NEW.failure_reason NOT GLOB '*[^a-z0-9_]*'
                        THEN NEW.failure_reason
                    ELSE 'transport_' || NEW.delivery_status
                END
            WHEN state = 'dispatched' AND NEW.ack_status = 'rejected' THEN
                CASE
                    WHEN length(NEW.ack_reason) BETWEEN 1 AND 64
                         AND substr(NEW.ack_reason, 1, 1) GLOB '[a-z]'
                         AND NEW.ack_reason NOT GLOB '*[^a-z0-9_]*'
                        THEN NEW.ack_reason
                    ELSE 'node_rejected'
                END
            ELSE NULL
        END,
        outcome_source = CASE
            WHEN state = 'queued' AND NEW.last_sent_at IS NULL
                 AND NEW.delivery_attempts = 0 THEN 'transport'
            WHEN state = 'dispatched' AND NEW.ack_status = 'rejected'
                THEN 'node'
            ELSE NULL
        END,
        unknown_reason = CASE
            WHEN (state = 'queued' AND NEW.last_sent_at IS NULL
                  AND NEW.delivery_attempts = 0)
              OR (state = 'dispatched' AND NEW.ack_status = 'rejected')
                THEN unknown_reason
            ELSE 'transport_' || NEW.delivery_status || '_after_dispatch'
        END,
        unknown_at = CASE
            WHEN (state = 'queued' AND NEW.last_sent_at IS NULL
                  AND NEW.delivery_attempts = 0)
              OR (state = 'dispatched' AND NEW.ack_status = 'rejected')
                THEN unknown_at
            ELSE COALESCE(NEW.terminal_at,
                          strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        END,
        terminal_at = CASE
            WHEN (state = 'queued' AND NEW.last_sent_at IS NULL
                  AND NEW.delivery_attempts = 0)
              OR (state = 'dispatched' AND NEW.ack_status = 'rejected')
                THEN COALESCE(NEW.terminal_at,
                              strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            ELSE NULL
        END,
        -- An attempt evidenced only by the transport is adopted as one.
        dispatch_attempted_at = CASE
            WHEN state = 'queued' AND (NEW.last_sent_at IS NOT NULL
                                       OR NEW.delivery_attempts > 0)
                THEN COALESCE(NEW.last_sent_at, NEW.terminal_at,
                              strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            ELSE dispatch_attempted_at
        END,
        dispatch_attempts = CASE
            WHEN state = 'queued' AND (NEW.last_sent_at IS NOT NULL
                                       OR NEW.delivery_attempts > 0)
                THEN MAX(NEW.delivery_attempts, 1)
            ELSE dispatch_attempts
        END,
        phase_deadline_at = NULL,
        events_recorded = events_recorded + 1,
        last_event_at = COALESCE(NEW.terminal_at,
                                 strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        updated_at = COALESCE(NEW.terminal_at,
                              strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
    WHERE command_id = NEW.command_id
      AND state IN ('queued', 'dispatched');
END;

-- The registration an operation belongs to ended: removal, or a new
-- generation (reinstall, reassociation). The operation is closed
-- administratively — cancelled when nothing was ever dispatched, abandoned
-- otherwise, which records only that the hub stopped tracking it, never that
-- the installation stopped. Its still-active transport row is retired with
-- it, so the one-active index cannot strand the next lifecycle.
CREATE TRIGGER ota_node_lifecycle_boundary
AFTER UPDATE OF registration_generation, removed_at ON nodes
WHEN NEW.registration_generation IS NOT OLD.registration_generation
  OR (OLD.removed_at IS NULL AND NEW.removed_at IS NOT NULL)
BEGIN
    INSERT INTO ota_operation_events (
        operation_id, seq, recorded_at, source, event, disposition,
        from_state, to_state, detail_json)
    SELECT o.operation_id, o.events_recorded + 1,
           strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), 'lifecycle',
           CASE WHEN OLD.removed_at IS NULL AND NEW.removed_at IS NOT NULL
                THEN 'node_removed' ELSE 'generation_replaced' END,
           'applied', o.state,
           CASE WHEN o.state = 'queued' AND NOT EXISTS (
                    SELECT 1 FROM node_commands nc
                    WHERE nc.command_id = o.command_id
                      AND (nc.last_sent_at IS NOT NULL
                           OR nc.delivery_attempts > 0))
                THEN 'cancelled' ELSE 'abandoned' END,
           NULL
    FROM ota_operations o
    WHERE o.node_id = OLD.node_id
      AND o.node_generation = OLD.registration_generation
      AND o.state IN ('queued', 'dispatched', 'downloading', 'installed',
                      'verifying', 'unknown');

    UPDATE ota_operations SET
        state = CASE WHEN state = 'queued' AND NOT EXISTS (
                         SELECT 1 FROM node_commands nc
                         WHERE nc.command_id = ota_operations.command_id
                           AND (nc.last_sent_at IS NOT NULL
                                OR nc.delivery_attempts > 0))
                     THEN 'cancelled' ELSE 'abandoned' END,
        -- As for the transport trigger: an attempt evidenced only by the
        -- transport row is adopted, so the closure is never "cancelled".
        dispatch_attempted_at = CASE WHEN state = 'queued' THEN (
                SELECT CASE WHEN nc.last_sent_at IS NOT NULL
                                 OR nc.delivery_attempts > 0
                            THEN COALESCE(nc.last_sent_at,
                                 strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
                       END
                FROM node_commands nc
                WHERE nc.command_id = ota_operations.command_id)
            ELSE dispatch_attempted_at END,
        dispatch_attempts = CASE WHEN state = 'queued' THEN COALESCE((
                SELECT CASE WHEN nc.last_sent_at IS NOT NULL
                                 OR nc.delivery_attempts > 0
                            THEN MAX(nc.delivery_attempts, 1) END
                FROM node_commands nc
                WHERE nc.command_id = ota_operations.command_id), 0)
            ELSE dispatch_attempts END,
        outcome_reason = CASE
            WHEN OLD.removed_at IS NULL AND NEW.removed_at IS NOT NULL
                THEN 'node_removed' ELSE 'generation_replaced' END,
        outcome_source = 'lifecycle',
        terminal_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),
        phase_deadline_at = NULL,
        events_recorded = events_recorded + 1,
        last_event_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),
        updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
    WHERE node_id = OLD.node_id
      AND node_generation = OLD.registration_generation
      AND state IN ('queued', 'dispatched', 'downloading', 'installed',
                    'verifying', 'unknown');

    UPDATE node_commands SET
        delivery_status = 'superseded',
        failure_reason = 'ota_operation_closed',
        ack_deadline_at = NULL, next_attempt_at = NULL,
        terminal_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
    WHERE node_id = OLD.node_id
      AND cmd_type = 'ota'
      AND generation_id = OLD.registration_generation
      AND delivery_status IN ('pending', 'sent')
      AND command_id IN (SELECT command_id FROM ota_operations);
END;
