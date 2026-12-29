-- Pass A3: durable command correlation, retry lineage, timeout scheduling,
-- and the superseded terminal state.

ALTER TABLE node_commands RENAME TO node_commands_a2;

CREATE TABLE node_commands (
    command_id        TEXT PRIMARY KEY,
    node_id           TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
    cmd_type          TEXT NOT NULL CHECK (cmd_type IN (
        'config', 'calibrate', 'calibrate_save', 'calibrate_abort',
        'ota', 'find', 'on_demand', 'sleep', 'image_ack'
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
        'applied', 'rejected', 'started', 'already_current'
    )),
    ack_reason        TEXT,
    ack_payload_json  TEXT,
    retry_count       INTEGER NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
    retry_of_command_id TEXT REFERENCES node_commands(command_id) ON DELETE SET NULL,
    delivery_attempts INTEGER NOT NULL DEFAULT 0 CHECK (delivery_attempts >= 0),
    failure_reason    TEXT,
    created_at        TEXT NOT NULL,
    last_sent_at      TEXT,
    ack_deadline_at   TEXT,
    next_attempt_at   TEXT,
    acked_at          TEXT,
    terminal_at       TEXT,
    expires_at        TEXT,
    CHECK (
        (cmd_type = 'config' AND config_version IS NOT NULL AND payload_json IS NULL)
        OR (cmd_type != 'config' AND config_version IS NULL)
    ),
    CHECK (
        (delivery_status = 'completed' AND expects_ack = 1
             AND ack_status IN ('applied', 'started', 'already_current') AND acked_at IS NOT NULL)
        OR (delivery_status = 'completed' AND expects_ack = 0
             AND ack_status IS NULL AND acked_at IS NULL)
        OR (delivery_status = 'failed' AND (
             (ack_status = 'rejected' AND acked_at IS NOT NULL)
             OR (ack_status IS NULL AND acked_at IS NULL)))
        OR (delivery_status NOT IN ('completed', 'failed') AND ack_status IS NULL AND acked_at IS NULL)
    ),
    CHECK (ack_status IS NOT NULL OR (ack_reason IS NULL AND ack_payload_json IS NULL)),
    CHECK (ack_status = 'rejected' OR ack_reason IS NULL),
    CHECK (delivery_status NOT IN ('sent', 'completed') OR last_sent_at IS NOT NULL),
    CHECK (
        (delivery_status IN ('completed', 'failed', 'expired', 'superseded') AND terminal_at IS NOT NULL)
        OR (delivery_status IN ('pending', 'sent') AND terminal_at IS NULL)
    ),
    FOREIGN KEY (node_id, config_version)
        REFERENCES node_config_revisions(node_id, config_version) ON DELETE RESTRICT
) STRICT;

INSERT INTO node_commands (
    command_id, node_id, cmd_type, payload_json, config_version,
    origin, expects_ack, restart_expected, delivery_status,
    ack_status, ack_reason, ack_payload_json, retry_count,
    delivery_attempts, failure_reason, created_at, last_sent_at,
    acked_at, terminal_at, expires_at
)
SELECT
    command_id, node_id, cmd_type, payload_json, config_version,
    origin, expects_ack, restart_expected,
    CASE WHEN delivery_status = 'completed' AND ack_status = 'rejected'
         THEN 'failed' ELSE delivery_status END,
    ack_status, ack_reason, ack_payload_json, retry_count,
    CASE WHEN last_sent_at IS NULL THEN 0 ELSE retry_count + 1 END,
    failure_reason, created_at, last_sent_at, acked_at,
    CASE WHEN delivery_status IN ('completed', 'failed', 'expired')
         THEN COALESCE(acked_at, last_sent_at, created_at) ELSE NULL END,
    expires_at
FROM node_commands_a2;

DROP TABLE node_commands_a2;

CREATE INDEX idx_commands_node_delivery ON node_commands(node_id, delivery_status);
CREATE INDEX idx_commands_delivery_status ON node_commands(delivery_status);
CREATE INDEX idx_commands_expires_at ON node_commands(expires_at);
CREATE INDEX idx_commands_next_attempt ON node_commands(next_attempt_at);
CREATE INDEX idx_commands_ack_deadline ON node_commands(ack_deadline_at);
CREATE INDEX idx_commands_node_created_id
    ON node_commands(node_id, created_at DESC, command_id DESC);
CREATE INDEX idx_commands_retry_of ON node_commands(retry_of_command_id);

CREATE UNIQUE INDEX idx_commands_one_active_config
    ON node_commands(node_id) WHERE cmd_type = 'config' AND delivery_status IN ('pending', 'sent');
CREATE UNIQUE INDEX idx_commands_one_active_find
    ON node_commands(node_id) WHERE cmd_type = 'find' AND delivery_status IN ('pending', 'sent');
