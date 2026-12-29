-- Frozen Alpha Alert Lifecycle:
-- - preserve a truthful, additive reason for every closed episode;
-- - reconcile pre-existing stranded/duplicate OPEN rows without deleting history;
-- - enforce at most one OPEN episode per Rule/Node/Measurement/generation.

ALTER TABLE alert_events ADD COLUMN closure_reason TEXT
    CHECK (closure_reason IS NULL OR closure_reason IN (
        'measurement_recovered',
        'manual',
        'rule_disabled',
        'rule_changed',
        'rule_deleted',
        'node_removed',
        'node_moved',
        'node_generation_changed',
        'topology_changed',
        'legacy_duplicate'
    ));

ALTER TABLE alert_events ADD COLUMN rule_name_snapshot TEXT;

UPDATE alert_events
SET rule_name_snapshot = (
    SELECT ar.name FROM alert_rules ar
    WHERE ar.alert_rule_id = alert_events.alert_rule_id
)
WHERE rule_name_snapshot IS NULL AND alert_rule_id IS NOT NULL;

-- Existing auto closure only occurred after a value no longer breached its
-- frozen threshold. Existing user closure remains explicitly non-physical.
UPDATE alert_events
SET closure_reason = CASE resolution_source
    WHEN 'auto' THEN 'measurement_recovered'
    WHEN 'user' THEN 'manual'
END
WHERE lifecycle_status = 'resolved' AND closure_reason IS NULL;

-- A deleted Rule is the only schema-supported way for an event Rule FK to
-- become NULL. Such an OPEN row can no longer legitimately monitor anything.
UPDATE alert_events
SET lifecycle_status = 'resolved',
    resolution_source = 'auto',
    closure_reason = 'rule_deleted',
    resolved_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE lifecycle_status = 'open' AND alert_rule_id IS NULL;

-- Reconcile lifecycle rows that pre-date deterministic topology hooks.
UPDATE alert_events
SET lifecycle_status = 'resolved',
    resolution_source = 'auto',
    closure_reason = 'node_removed',
    resolved_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE lifecycle_status = 'open'
  AND EXISTS (
      SELECT 1 FROM nodes n
      WHERE n.node_id = alert_events.node_id AND n.removed_at IS NOT NULL
  );

UPDATE alert_events
SET lifecycle_status = 'resolved',
    resolution_source = 'auto',
    closure_reason = 'node_generation_changed',
    resolved_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE lifecycle_status = 'open'
  AND EXISTS (
      SELECT 1 FROM nodes n
      WHERE n.node_id = alert_events.node_id
        AND COALESCE(alert_events.generation_id, '')
            <> COALESCE(n.registration_generation, '')
  );

UPDATE alert_events
SET lifecycle_status = 'resolved',
    resolution_source = 'auto',
    closure_reason = 'rule_disabled',
    resolved_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE lifecycle_status = 'open'
  AND EXISTS (
      SELECT 1 FROM alert_rules ar
      WHERE ar.alert_rule_id = alert_events.alert_rule_id
        AND ar.enabled = 0
  );

UPDATE alert_events
SET lifecycle_status = 'resolved',
    resolution_source = 'auto',
    closure_reason = 'rule_changed',
    resolved_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE lifecycle_status = 'open'
  AND EXISTS (
      SELECT 1 FROM alert_rules ar
      WHERE ar.alert_rule_id = alert_events.alert_rule_id
        AND ar.measurement_id <> alert_events.measurement_id
  );

UPDATE alert_events
SET lifecycle_status = 'resolved',
    resolution_source = 'auto',
    closure_reason = 'topology_changed',
    resolved_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE lifecycle_status = 'open'
  AND EXISTS (
      SELECT 1
      FROM alert_rules ar
      JOIN nodes n ON n.node_id = alert_events.node_id
      WHERE ar.alert_rule_id = alert_events.alert_rule_id
        AND ar.enabled = 1
        AND NOT (
            ar.scope_type = 'global'
            OR (ar.scope_type = 'garden' AND ar.scope_id = n.garden_id)
            OR (ar.scope_type = 'system' AND ar.scope_id = n.system_id)
            OR (ar.scope_type = 'node' AND ar.scope_id = n.node_id)
        )
  );

-- Retain every duplicate as history. The earliest episode remains OPEN; later
-- duplicate rows are closed as migration reconciliation, never deleted.
WITH ranked AS (
    SELECT alert_event_id,
           ROW_NUMBER() OVER (
               PARTITION BY
                   COALESCE(alert_rule_id, ''),
                   node_id,
                   COALESCE(measurement_id, ''),
                   COALESCE(generation_id, '')
               ORDER BY triggered_at ASC, alert_event_id ASC
           ) AS duplicate_rank
    FROM alert_events
    WHERE lifecycle_status = 'open'
)
UPDATE alert_events
SET lifecycle_status = 'resolved',
    resolution_source = 'auto',
    closure_reason = 'legacy_duplicate',
    resolved_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE alert_event_id IN (
    SELECT alert_event_id FROM ranked WHERE duplicate_rank > 1
);

CREATE UNIQUE INDEX idx_alert_events_one_open
    ON alert_events (
        COALESCE(alert_rule_id, ''),
        node_id,
        COALESCE(measurement_id, ''),
        COALESCE(generation_id, '')
    )
    WHERE lifecycle_status = 'open';

CREATE INDEX idx_alert_events_closure_reason
    ON alert_events(closure_reason, resolved_at DESC);

CREATE TRIGGER alert_events_require_closure_reason_insert
BEFORE INSERT ON alert_events
WHEN (NEW.lifecycle_status = 'resolved' AND NEW.closure_reason IS NULL)
  OR (NEW.lifecycle_status = 'open' AND NEW.closure_reason IS NOT NULL)
BEGIN
    SELECT RAISE(ABORT, 'alert episode closure_reason does not match lifecycle');
END;

CREATE TRIGGER alert_events_require_closure_reason_update
BEFORE UPDATE OF lifecycle_status, closure_reason ON alert_events
WHEN (NEW.lifecycle_status = 'resolved' AND NEW.closure_reason IS NULL)
  OR (NEW.lifecycle_status = 'open' AND NEW.closure_reason IS NOT NULL)
BEGIN
    SELECT RAISE(ABORT, 'alert episode closure_reason does not match lifecycle');
END;
