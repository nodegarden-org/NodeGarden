-- Pass A5: retain historical evidence across active registration removal and
-- give every registration lifecycle an immutable correlation identity.

ALTER TABLE nodes ADD COLUMN registration_generation TEXT;
ALTER TABLE nodes ADD COLUMN generation_required INTEGER NOT NULL DEFAULT 0
    CHECK (generation_required IN (0, 1));
ALTER TABLE nodes ADD COLUMN removed_at TEXT;

UPDATE nodes
SET registration_generation = 'gen_' || lower(hex(randomblob(16)))
WHERE registration_generation IS NULL;

CREATE UNIQUE INDEX idx_nodes_registration_generation
    ON nodes(registration_generation);
CREATE INDEX idx_nodes_active
    ON nodes(removed_at, provisioning_state);

CREATE TABLE node_lifecycle_history (
    generation_id       TEXT PRIMARY KEY,
    node_id             TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
    generation_number   INTEGER NOT NULL CHECK (generation_number > 0),
    node_name           TEXT,
    garden_id           TEXT,
    garden_name         TEXT,
    system_id           TEXT,
    system_name         TEXT,
    board_profile_id    TEXT,
    hardware_json       TEXT,
    discovered_at       TEXT NOT NULL,
    provisioned_at      TEXT,
    removed_at          TEXT,
    created_at          TEXT NOT NULL,
    UNIQUE (node_id, generation_number)
) STRICT;

INSERT INTO node_lifecycle_history (
    generation_id, node_id, generation_number, node_name,
    garden_id, garden_name, system_id, system_name, board_profile_id,
    hardware_json, discovered_at, provisioned_at, removed_at, created_at
)
SELECT n.registration_generation, n.node_id, 1, n.name,
       n.garden_id, g.name, n.system_id, s.name, n.board_profile_id,
       n.discovered_hardware_json, n.discovered_at, n.provisioned_at,
       NULL, n.created_at
FROM nodes n
LEFT JOIN gardens g ON g.garden_id = n.garden_id
LEFT JOIN systems s ON s.system_id = n.system_id;

-- Direct SQL fixtures and internal maintenance may still insert a node row
-- without knowing about lifecycle generations.  Give those rows one stable
-- legacy-compatible registration exactly once. Product discovery supplies an
-- explicit generation and therefore bypasses the random-id branch.
CREATE TRIGGER nodes_initialize_lifecycle
AFTER INSERT ON nodes
BEGIN
    UPDATE nodes
    SET registration_generation = COALESCE(
        NEW.registration_generation,
        'gen_' || lower(hex(randomblob(16)))
    )
    WHERE node_id = NEW.node_id;

    INSERT INTO node_lifecycle_history (
        generation_id, node_id, generation_number, node_name,
        garden_id, system_id, board_profile_id, hardware_json,
        discovered_at, provisioned_at, created_at
    )
    SELECT registration_generation, node_id, 1, name,
           garden_id, system_id, board_profile_id, discovered_hardware_json,
           discovered_at, provisioned_at, created_at
    FROM nodes
    WHERE node_id = NEW.node_id;
END;

ALTER TABLE node_runtime_state ADD COLUMN generation_id TEXT;
ALTER TABLE node_config_state ADD COLUMN generation_id TEXT;
ALTER TABLE node_commands ADD COLUMN generation_id TEXT;
ALTER TABLE node_events ADD COLUMN generation_id TEXT;
ALTER TABLE alert_events ADD COLUMN generation_id TEXT;
ALTER TABLE camera_snapshots ADD COLUMN generation_id TEXT;
ALTER TABLE timelapse_assets ADD COLUMN generation_id TEXT;
ALTER TABLE journal_entries ADD COLUMN node_generation_snapshot TEXT;

UPDATE node_runtime_state SET generation_id =
    (SELECT registration_generation FROM nodes WHERE nodes.node_id = node_runtime_state.node_id);
UPDATE node_config_state SET generation_id =
    (SELECT registration_generation FROM nodes WHERE nodes.node_id = node_config_state.node_id);
UPDATE node_commands SET generation_id =
    (SELECT registration_generation FROM nodes WHERE nodes.node_id = node_commands.node_id);
UPDATE node_events SET generation_id =
    (SELECT registration_generation FROM nodes WHERE nodes.node_id = node_events.node_id);
UPDATE alert_events SET generation_id =
    (SELECT registration_generation FROM nodes WHERE nodes.node_id = alert_events.node_id);
UPDATE camera_snapshots SET generation_id =
    (SELECT registration_generation FROM nodes WHERE nodes.node_id = camera_snapshots.node_id);
UPDATE timelapse_assets SET generation_id =
    (SELECT registration_generation FROM nodes WHERE nodes.node_id = timelapse_assets.node_id)
WHERE node_id IS NOT NULL;
UPDATE journal_entries SET node_generation_snapshot = (
    SELECT registration_generation FROM nodes
    WHERE nodes.node_id = journal_entries.node_id_snapshot
) WHERE node_id_snapshot IS NOT NULL;

CREATE TABLE node_config_revision_lifecycles (
    node_id          TEXT NOT NULL,
    config_version   INTEGER NOT NULL,
    generation_id    TEXT NOT NULL
                     REFERENCES node_lifecycle_history(generation_id)
                     ON DELETE CASCADE,
    PRIMARY KEY (node_id, config_version),
    FOREIGN KEY (node_id, config_version)
        REFERENCES node_config_revisions(node_id, config_version)
        ON DELETE CASCADE
) STRICT;

INSERT INTO node_config_revision_lifecycles (
    node_id, config_version, generation_id
)
SELECT r.node_id, r.config_version, n.registration_generation
FROM node_config_revisions r
JOIN nodes n ON n.node_id = r.node_id;

CREATE INDEX idx_revision_lifecycles_generation
    ON node_config_revision_lifecycles(generation_id, config_version DESC);

CREATE TABLE calibration_record_lifecycles (
    calibration_id TEXT PRIMARY KEY
                   REFERENCES calibration_records(calibration_id)
                   ON DELETE CASCADE,
    generation_id  TEXT NOT NULL
                   REFERENCES node_lifecycle_history(generation_id)
                   ON DELETE CASCADE
) STRICT;

INSERT INTO calibration_record_lifecycles (calibration_id, generation_id)
SELECT c.calibration_id, n.registration_generation
FROM calibration_records c
JOIN nodes n ON n.node_id = c.node_id;

CREATE INDEX idx_calibration_lifecycles_generation
    ON calibration_record_lifecycles(generation_id);

CREATE TRIGGER config_revision_assign_lifecycle
AFTER INSERT ON node_config_revisions
BEGIN
    INSERT INTO node_config_revision_lifecycles (
        node_id, config_version, generation_id
    )
    SELECT NEW.node_id, NEW.config_version, registration_generation
    FROM nodes
    WHERE node_id = NEW.node_id;
END;

CREATE TRIGGER calibration_assign_lifecycle
AFTER INSERT ON calibration_records
BEGIN
    INSERT INTO calibration_record_lifecycles (
        calibration_id, generation_id
    )
    SELECT NEW.calibration_id, registration_generation
    FROM nodes
    WHERE node_id = NEW.node_id;
END;

CREATE TRIGGER runtime_state_assign_lifecycle
AFTER INSERT ON node_runtime_state
WHEN NEW.generation_id IS NULL
BEGIN
    UPDATE node_runtime_state SET generation_id = (
        SELECT registration_generation FROM nodes WHERE node_id = NEW.node_id
    ) WHERE node_id = NEW.node_id;
END;

CREATE TRIGGER config_state_assign_lifecycle
AFTER INSERT ON node_config_state
WHEN NEW.generation_id IS NULL
BEGIN
    UPDATE node_config_state SET generation_id = (
        SELECT registration_generation FROM nodes WHERE node_id = NEW.node_id
    ) WHERE node_id = NEW.node_id;
END;

CREATE TRIGGER command_assign_lifecycle
AFTER INSERT ON node_commands
WHEN NEW.generation_id IS NULL
BEGIN
    UPDATE node_commands SET generation_id = (
        SELECT registration_generation FROM nodes WHERE node_id = NEW.node_id
    ) WHERE command_id = NEW.command_id;
END;

CREATE TRIGGER node_event_assign_lifecycle
AFTER INSERT ON node_events
WHEN NEW.generation_id IS NULL
BEGIN
    UPDATE node_events SET generation_id = (
        SELECT registration_generation FROM nodes WHERE node_id = NEW.node_id
    ) WHERE event_id = NEW.event_id;
END;

CREATE TRIGGER alert_event_assign_lifecycle
AFTER INSERT ON alert_events
WHEN NEW.generation_id IS NULL
BEGIN
    UPDATE alert_events SET generation_id = (
        SELECT registration_generation FROM nodes WHERE node_id = NEW.node_id
    ) WHERE alert_event_id = NEW.alert_event_id;
END;

CREATE TRIGGER snapshot_assign_lifecycle
AFTER INSERT ON camera_snapshots
WHEN NEW.generation_id IS NULL
BEGIN
    UPDATE camera_snapshots SET generation_id = (
        SELECT registration_generation FROM nodes WHERE node_id = NEW.node_id
    ) WHERE snapshot_id = NEW.snapshot_id;
END;

CREATE TRIGGER timelapse_assign_lifecycle
AFTER INSERT ON timelapse_assets
WHEN NEW.generation_id IS NULL AND NEW.node_id IS NOT NULL
BEGIN
    UPDATE timelapse_assets SET generation_id = (
        SELECT registration_generation FROM nodes WHERE node_id = NEW.node_id
    ) WHERE timelapse_id = NEW.timelapse_id;
END;

CREATE INDEX idx_commands_generation ON node_commands(generation_id, created_at DESC);
CREATE INDEX idx_events_generation ON node_events(generation_id, occurred_at DESC);
CREATE INDEX idx_alert_events_generation ON alert_events(generation_id, triggered_at DESC);
CREATE INDEX idx_snapshots_generation ON camera_snapshots(generation_id, captured_at DESC);
CREATE INDEX idx_timelapses_generation ON timelapse_assets(generation_id);
