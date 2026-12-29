-- ============================================================================
--  015 — Firmware reinstall / recovery
--
--  Reflashing a node erases its flash, which is where its configuration
--  lived. Before this migration the hub had no way to notice: a node that came
--  back with nothing announced itself as unprovisioned while the hub still
--  recorded it as provisioned / in_sync, and it sat there — listening on the
--  unprovisioned command topic that the hub was no longer talking on.
--
--  Recovering from that safely needs the hub to open a new registration
--  generation, because a generation is what makes a stale pre-erase command or
--  ack fail closed. But "new generation" already meant something else here:
--  reassociation, where the same board is repurposed and deliberately loses
--  its name, its garden and its history.
--
--  Those are two different intents and this migration separates them.
--
--    continuity = 'initial'        the node's first registration
--    continuity = 'reassociation'  same board, different logical node.
--                                  Identity cleared, history not carried.
--    continuity = 'reinstall'      same logical node, repaired. Identity and
--                                  history carried across the boundary.
--
--  History queries follow the reinstall chain, so reflashing a node does not
--  make its readings vanish. Command and ack correlation deliberately do NOT
--  follow it: those stay pinned to the exact current generation, which is what
--  keeps a pre-reinstall ack from landing on the recovered lifecycle.
-- ============================================================================

-- How this generation began. Every generation that already exists is either
-- the node's first, or came from the reassociation branch in
-- onboarding/discovery_handler.py — nothing before now carried history
-- forward, and backfilling it as 'reassociation' keeps that behaviour exactly.
ALTER TABLE node_lifecycle_history ADD COLUMN continuity TEXT;

UPDATE node_lifecycle_history
   SET continuity = CASE WHEN generation_number = 1
                         THEN 'initial'
                         ELSE 'reassociation'
                    END
 WHERE continuity IS NULL;

-- The hub flashed this node itself and expects it back unprovisioned.
-- Context for the UI and for diagnostics — never the evidence recovery is
-- triggered on, because a node reflashed from another machine, or from Web
-- Serial, has to recover just as reliably. See flash/recovery.py.
ALTER TABLE nodes ADD COLUMN reinstall_expected_at TEXT;

-- What a recovery has and has not managed to put back. One open row per node
-- at a time; resolved_at closes it.
CREATE TABLE node_recovery_state (
    node_id                  TEXT NOT NULL
                             REFERENCES nodes(node_id) ON DELETE CASCADE,
    generation_id            TEXT NOT NULL,
    previous_generation_id   TEXT,

    -- Whether the hub could replay the desired configuration by itself, and
    -- which revision it created doing so.
    config_restored          INTEGER NOT NULL DEFAULT 0
                             CHECK (config_restored IN (0, 1)),
    restored_config_version  INTEGER,

    -- Set when the hub holds no replayable truth for one of these and the
    -- user has to redo it. Both are 0 in the normal case: analog scaling
    -- anchors live inside the config revision, and pH/EC coefficients live in
    -- calibration_records, so both are hub-side canonical and replayable.
    calibration_required     INTEGER NOT NULL DEFAULT 0
                             CHECK (calibration_required IN (0, 1)),
    scaling_required         INTEGER NOT NULL DEFAULT 0
                             CHECK (scaling_required IN (0, 1)),

    detected_at              TEXT NOT NULL,
    resolved_at              TEXT,

    PRIMARY KEY (node_id, generation_id)
) STRICT;

CREATE INDEX idx_node_recovery_open
    ON node_recovery_state(node_id, resolved_at);

-- Provenance for a coefficient the hub put back rather than measured. The
-- restored record is a new row in the new generation — the lifecycle tables
-- bind records to generations, so reusing the old row would leave it
-- unpromotable — and this column keeps the chain visible.
ALTER TABLE calibration_records ADD COLUMN restored_from_calibration_id TEXT;
