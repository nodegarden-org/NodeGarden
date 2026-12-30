-- One current fact per monitored output. A null breach_value records a
-- confirmed normal sample for replay protection. No historical backfill.
CREATE TABLE threshold_evidence (
    node_id          TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
    generation_id    TEXT NOT NULL,
    measurement_id   TEXT NOT NULL,
    alert_rule_id    TEXT NOT NULL REFERENCES alert_rules(alert_rule_id) ON DELETE CASCADE,
    observed_at      TEXT NOT NULL,
    breach_value     REAL,
    receipt_time     INTEGER NOT NULL CHECK (receipt_time IN (0, 1)),
    unit             TEXT,
    PRIMARY KEY (node_id, generation_id, measurement_id, alert_rule_id),
    CHECK (breach_value IS NOT NULL OR receipt_time = 0)
) STRICT;

-- Normal samples arriving during a cooldown must not scan episode history.
CREATE INDEX idx_alert_events_last_for_output ON alert_events (
    node_id, generation_id, measurement_id, alert_rule_id, last_triggered_at DESC
);

-- Retiring an old condition is not a physical recovery. Renaming a rule,
-- changing its severity, or editing notification settings retains the fact.
CREATE TRIGGER threshold_rule_changed
AFTER UPDATE ON alert_rules
WHEN NEW.enabled = 0 OR NEW.measurement_id IS NOT OLD.measurement_id
    OR NEW.operator IS NOT OLD.operator OR NEW.threshold_value IS NOT OLD.threshold_value
    OR NEW.threshold_min IS NOT OLD.threshold_min OR NEW.threshold_max IS NOT OLD.threshold_max
    OR NEW.scope_type IS NOT OLD.scope_type OR NEW.scope_id IS NOT OLD.scope_id
BEGIN
    DELETE FROM threshold_evidence WHERE alert_rule_id = OLD.alert_rule_id;
END;

CREATE TRIGGER threshold_node_changed
AFTER UPDATE OF removed_at, registration_generation, garden_id, system_id ON nodes
BEGIN
    DELETE FROM threshold_evidence WHERE node_id = OLD.node_id AND (
        NEW.removed_at IS NOT NULL OR generation_id IS NOT NEW.registration_generation
        OR alert_rule_id IN (
            SELECT alert_rule_id FROM alert_rules
            WHERE (scope_type = 'garden' AND scope_id IS NOT NEW.garden_id)
               OR (scope_type = 'system' AND scope_id IS NOT NEW.system_id)
        )
    );
END;

-- A new episode takes ownership in the very same transaction.
CREATE TRIGGER threshold_episode_opened
AFTER INSERT ON alert_events WHEN NEW.lifecycle_status = 'open'
BEGIN
    DELETE FROM threshold_evidence
    WHERE node_id = NEW.node_id AND generation_id = NEW.generation_id
      AND measurement_id = NEW.measurement_id AND alert_rule_id = NEW.alert_rule_id;
END;
