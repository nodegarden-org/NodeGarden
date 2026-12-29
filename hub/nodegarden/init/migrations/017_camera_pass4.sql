-- Wired Camera Pass 4: manual capture is a real generation-bound command;
-- timelapse admission and source ownership are persisted rather than inferred
-- from process-local thread state.

ALTER TABLE node_commands RENAME TO node_commands_p3;

CREATE TABLE node_commands (
    command_id        TEXT PRIMARY KEY,
    node_id           TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
    cmd_type          TEXT NOT NULL CHECK (cmd_type IN (
        'config', 'calibrate', 'calibrate_save', 'calibrate_abort',
        'ota', 'find', 'on_demand', 'sleep', 'image_ack', 'camera_capture'
    )),
    payload_json      TEXT,
    config_version    INTEGER,
    origin            TEXT NOT NULL DEFAULT 'user' CHECK (origin IN ('user', 'system')),
    expects_ack       INTEGER NOT NULL DEFAULT 1 CHECK (expects_ack IN (0, 1)),
    restart_expected  INTEGER NOT NULL DEFAULT 0 CHECK (restart_expected IN (0, 1)),
    delivery_status   TEXT NOT NULL DEFAULT 'pending' CHECK (delivery_status IN (
        'pending', 'sent', 'completed', 'failed', 'expired', 'superseded'
    )),
    ack_status        TEXT CHECK (ack_status IS NULL OR ack_status IN (
        'applied', 'rejected', 'started', 'already_current', 'captured'
    )),
    ack_reason        TEXT,
    ack_payload_json  TEXT,
    retry_count       INTEGER NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
    retry_of_command_id TEXT REFERENCES node_commands(command_id) ON DELETE SET NULL
        DEFERRABLE INITIALLY DEFERRED,
    delivery_attempts INTEGER NOT NULL DEFAULT 0 CHECK (delivery_attempts >= 0),
    failure_reason    TEXT,
    created_at        TEXT NOT NULL,
    last_sent_at      TEXT,
    ack_deadline_at   TEXT,
    next_attempt_at   TEXT,
    acked_at          TEXT,
    terminal_at       TEXT,
    expires_at        TEXT,
    generation_id     TEXT,
    CHECK (
        (cmd_type = 'config' AND config_version IS NOT NULL AND payload_json IS NULL)
        OR (cmd_type != 'config' AND config_version IS NULL)
    ),
    CHECK (
        (delivery_status = 'completed' AND expects_ack = 1
             AND ack_status IN ('applied', 'started', 'already_current', 'captured')
             AND acked_at IS NOT NULL)
        OR (delivery_status = 'completed' AND expects_ack = 0
             AND ack_status IS NULL AND acked_at IS NULL)
        OR (delivery_status = 'failed' AND (
             (ack_status = 'rejected' AND acked_at IS NOT NULL)
             OR (ack_status IS NULL AND acked_at IS NULL)))
        OR (delivery_status NOT IN ('completed', 'failed')
             AND ack_status IS NULL AND acked_at IS NULL)
    ),
    CHECK (ack_status IS NOT NULL OR (ack_reason IS NULL AND ack_payload_json IS NULL)),
    CHECK (ack_status = 'rejected' OR ack_reason IS NULL),
    CHECK (delivery_status NOT IN ('sent', 'completed') OR last_sent_at IS NOT NULL),
    CHECK (
        (delivery_status IN ('completed', 'failed', 'expired', 'superseded')
             AND terminal_at IS NOT NULL)
        OR (delivery_status IN ('pending', 'sent') AND terminal_at IS NULL)
    ),
    FOREIGN KEY (node_id, config_version)
        REFERENCES node_config_revisions(node_id, config_version) ON DELETE RESTRICT
) STRICT;

INSERT INTO node_commands (
    command_id, node_id, cmd_type, payload_json, config_version,
    origin, expects_ack, restart_expected, delivery_status,
    ack_status, ack_reason, ack_payload_json, retry_count,
    retry_of_command_id, delivery_attempts, failure_reason, created_at,
    last_sent_at, ack_deadline_at, next_attempt_at, acked_at, terminal_at,
    expires_at, generation_id
)
SELECT
    command_id, node_id, cmd_type, payload_json, config_version,
    origin, expects_ack, restart_expected, delivery_status,
    ack_status, ack_reason, ack_payload_json, retry_count,
    retry_of_command_id, delivery_attempts, failure_reason, created_at,
    last_sent_at, ack_deadline_at, next_attempt_at, acked_at, terminal_at,
    expires_at, generation_id
FROM node_commands_p3;

DROP TABLE node_commands_p3;

CREATE INDEX idx_commands_node_delivery ON node_commands(node_id, delivery_status);
CREATE INDEX idx_commands_delivery_status ON node_commands(delivery_status);
CREATE INDEX idx_commands_expires_at ON node_commands(expires_at);
CREATE INDEX idx_commands_next_attempt ON node_commands(next_attempt_at);
CREATE INDEX idx_commands_ack_deadline ON node_commands(ack_deadline_at);
CREATE INDEX idx_commands_node_created_id
    ON node_commands(node_id, created_at DESC, command_id DESC);
CREATE INDEX idx_commands_retry_of ON node_commands(retry_of_command_id);
CREATE INDEX idx_commands_generation ON node_commands(generation_id, created_at DESC);

CREATE UNIQUE INDEX idx_commands_one_active_config
    ON node_commands(node_id)
    WHERE cmd_type = 'config' AND delivery_status IN ('pending', 'sent');
CREATE UNIQUE INDEX idx_commands_one_active_find
    ON node_commands(node_id)
    WHERE cmd_type = 'find' AND delivery_status IN ('pending', 'sent');
CREATE UNIQUE INDEX idx_commands_one_active_camera_capture
    ON node_commands(node_id)
    WHERE cmd_type = 'camera_capture' AND delivery_status IN ('pending', 'sent');

CREATE TRIGGER command_assign_lifecycle
AFTER INSERT ON node_commands
WHEN NEW.generation_id IS NULL
BEGIN
    UPDATE node_commands SET generation_id = (
        SELECT registration_generation FROM nodes WHERE node_id = NEW.node_id
    ) WHERE command_id = NEW.command_id;
END;

ALTER TABLE timelapse_assets ADD COLUMN failure_code TEXT
    CHECK (failure_code IS NULL OR failure_code IN (
        'not_enough_frames', 'invalid_range', 'source_missing',
        'source_invalid', 'ffmpeg_failed', 'storage_failed', 'hub_restarted'
    ));
ALTER TABLE timelapse_assets ADD COLUMN snapshot_count INTEGER
    CHECK (snapshot_count IS NULL OR snapshot_count >= 2);

-- Applying this migration necessarily replaces the Hub process. Any old
-- process-local render is therefore abandoned, including duplicate active
-- rows created by the pre-Pass-4 check-then-set race.
UPDATE timelapse_assets
SET render_status='failed', failure_code='hub_restarted',
    file_path=NULL, file_size=NULL, updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now')
WHERE render_status IN ('pending','rendering');

CREATE UNIQUE INDEX idx_timelapse_one_active_per_node
    ON timelapse_assets(node_id)
    WHERE node_id IS NOT NULL AND render_status IN ('pending', 'rendering');

CREATE TABLE timelapse_snapshot_leases (
    timelapse_id TEXT NOT NULL
        REFERENCES timelapse_assets(timelapse_id) ON DELETE CASCADE,
    snapshot_id TEXT NOT NULL
        REFERENCES camera_snapshots(snapshot_id) ON DELETE RESTRICT,
    ordinal INTEGER NOT NULL CHECK (ordinal >= 0),
    PRIMARY KEY (timelapse_id, snapshot_id),
    UNIQUE (timelapse_id, ordinal)
) STRICT;

CREATE INDEX idx_timelapse_snapshot_lease_snapshot
    ON timelapse_snapshot_leases(snapshot_id);
