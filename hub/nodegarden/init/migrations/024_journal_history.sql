-- A pre-existing empty Journal cannot prove whether entries once existed.
-- NULL means unknown until the first authoritative item is observed.
CREATE TABLE journal_history (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    has_history INTEGER CHECK (has_history IN (0, 1))
) STRICT;

INSERT INTO journal_history VALUES (1, CASE
    WHEN EXISTS (SELECT 1 FROM journal_entries) OR EXISTS (SELECT 1 FROM alert_events) THEN 1
    WHEN previous_schema_version() < 2 THEN 0
END);

CREATE TRIGGER journal_record_entry AFTER INSERT ON journal_entries
BEGIN
    UPDATE journal_history SET has_history = 1 WHERE has_history IS NOT 1;
END;

CREATE TRIGGER journal_record_episode AFTER INSERT ON alert_events
BEGIN
    UPDATE journal_history SET has_history = 1 WHERE has_history IS NOT 1;
END;

-- Keep only the request key after a deletion, even when an old client omits
-- the revision. Do not keep deleted titles, text, context or fingerprints.
CREATE TABLE journal_deleted_requests (
    client_request_id TEXT PRIMARY KEY
) STRICT;

CREATE TRIGGER journal_record_deletion AFTER DELETE ON journal_entries
BEGIN
    INSERT OR IGNORE INTO journal_deleted_requests VALUES (OLD.client_request_id);
END;

-- Only the evaluator that opens the episode can attest its original context.
-- No backfill from today's node, its registration history or its latest value.
ALTER TABLE alert_events ADD COLUMN opening_value REAL;
ALTER TABLE alert_events ADD COLUMN node_name_snapshot TEXT;
ALTER TABLE alert_events ADD COLUMN garden_id_snapshot TEXT;
ALTER TABLE alert_events ADD COLUMN garden_name_snapshot TEXT;
ALTER TABLE alert_events ADD COLUMN system_id_snapshot TEXT;
ALTER TABLE alert_events ADD COLUMN system_name_snapshot TEXT;
ALTER TABLE alert_events ADD COLUMN applied_version_snapshot INTEGER;
ALTER TABLE alert_events ADD COLUMN device_id_snapshot TEXT;
ALTER TABLE alert_events ADD COLUMN unit_snapshot TEXT;
