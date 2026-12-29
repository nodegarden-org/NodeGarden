-- ============================================================
-- Migration 001 — Initial Schema
-- Applies the complete NodeGarden SQLite schema.
-- Source of truth: sqlite_files.md (frozen)
--
-- Note: PRAGMA foreign_keys and journal_mode are set by the
-- migration runner at the connection level, not here.
-- ============================================================

-- ============================================================
-- Domain A — Inventory / Identity / Structure
-- ============================================================

CREATE TABLE gardens (
    garden_id      TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    description    TEXT,
    display_order  INTEGER NOT NULL DEFAULT 0
                   CHECK (display_order >= 0),
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
) STRICT;


CREATE TABLE systems (
    system_id      TEXT PRIMARY KEY,
    garden_id      TEXT NOT NULL
                   REFERENCES gardens(garden_id) ON DELETE CASCADE,
    name           TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,

    UNIQUE (garden_id, name)
) STRICT;

CREATE INDEX idx_systems_garden_id
    ON systems(garden_id);


CREATE TABLE board_profiles (
    board_profile_id      TEXT PRIMARY KEY,
    profile_key           TEXT NOT NULL UNIQUE,
    display_name          TEXT NOT NULL,
    pin_map_json          TEXT NOT NULL,
    i2c_sda_pin           INTEGER NOT NULL,
    i2c_scl_pin           INTEGER NOT NULL,
    power_defaults_json   TEXT,
    deep_sleep_current_ua INTEGER
                          CHECK (deep_sleep_current_ua IS NULL
                                 OR deep_sleep_current_ua >= 0),
    has_camera            INTEGER NOT NULL DEFAULT 0
                          CHECK (has_camera IN (0, 1)),
    standard_pinout_json  TEXT,
    created_at            TEXT NOT NULL
) STRICT;


CREATE TABLE nodes (
    node_id                TEXT PRIMARY KEY,
    name                   TEXT,
    garden_id              TEXT
                           REFERENCES gardens(garden_id) ON DELETE RESTRICT,
    system_id              TEXT
                           REFERENCES systems(system_id) ON DELETE SET NULL,
    board_profile_id       TEXT
                           REFERENCES board_profiles(board_profile_id)
                           ON DELETE SET NULL,
    provisioning_state     TEXT NOT NULL DEFAULT 'discovered'
                           CHECK (provisioning_state IN (
                               'discovered',
                               'onboarding',
                               'provisioned'
                           )),

    chip_model             TEXT,
    psram_size             INTEGER
                           CHECK (psram_size IS NULL OR psram_size >= 0),
    flash_size             INTEGER
                           CHECK (flash_size IS NULL OR flash_size > 0),
    has_camera             INTEGER NOT NULL DEFAULT 0
                           CHECK (has_camera IN (0, 1)),
    has_microsd            INTEGER NOT NULL DEFAULT 0
                           CHECK (has_microsd IN (0, 1)),
    microsd_capacity       INTEGER
                           CHECK (microsd_capacity IS NULL
                                  OR microsd_capacity > 0),
    discovered_hardware_json TEXT,

    discovered_at          TEXT NOT NULL,
    provisioned_at         TEXT,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL,

    CHECK (provisioning_state != 'provisioned' OR garden_id IS NOT NULL),
    CHECK (system_id IS NULL OR garden_id IS NOT NULL)
) STRICT;

CREATE INDEX idx_nodes_garden_id
    ON nodes(garden_id);

CREATE INDEX idx_nodes_system_id
    ON nodes(system_id);

CREATE INDEX idx_nodes_board_profile_id
    ON nodes(board_profile_id);

CREATE INDEX idx_nodes_provisioning_state
    ON nodes(provisioning_state);


-- ============================================================
-- Domain B — Runtime State
-- ============================================================

CREATE TABLE node_runtime_state (
    node_id                  TEXT PRIMARY KEY
                             REFERENCES nodes(node_id) ON DELETE CASCADE,

    last_seen_at             TEXT,
    connectivity_status      TEXT NOT NULL DEFAULT 'unknown'
                             CHECK (connectivity_status IN (
                                 'online',
                                 'stale',
                                 'offline',
                                 'unknown'
                             )),
    offline_since            TEXT,

    ip                       TEXT,
    last_rssi                INTEGER
                             CHECK (last_rssi IS NULL
                                    OR (last_rssi >= -120 AND last_rssi <= 0)),

    power_policy             TEXT
                             CHECK (power_policy IS NULL
                                    OR power_policy IN (
                                        'wired',
                                        'battery',
                                        'backup'
                                    )),
    runtime_mode             TEXT
                             CHECK (runtime_mode IS NULL
                                    OR runtime_mode IN (
                                        'continuous',
                                        'sleep_cycle',
                                        'conservation',
                                        'on_demand',
                                        'safe_mode'
                                    )),
    usb_present              INTEGER
                             CHECK (usb_present IS NULL
                                    OR usb_present IN (0, 1)),
    battery_voltage          REAL
                             CHECK (battery_voltage IS NULL
                                    OR battery_voltage >= 0),
    battery_percent          INTEGER
                             CHECK (battery_percent IS NULL
                                    OR (battery_percent >= 0
                                        AND battery_percent <= 100)),

    fw_version               TEXT,
    fw_build_hash            TEXT,
    ota_validation_pending   INTEGER NOT NULL DEFAULT 0
                             CHECK (ota_validation_pending IN (0, 1)),
    ota_validation_deadline  TEXT,

    diag_i2c_resets          INTEGER
                             CHECK (diag_i2c_resets IS NULL
                                    OR diag_i2c_resets >= 0),
    diag_heap_free           INTEGER
                             CHECK (diag_heap_free IS NULL
                                    OR diag_heap_free >= 0),
    diag_heap_min            INTEGER
                             CHECK (diag_heap_min IS NULL
                                    OR diag_heap_min >= 0),
    diag_wifi_reconnects     INTEGER
                             CHECK (diag_wifi_reconnects IS NULL
                                    OR diag_wifi_reconnects >= 0),
    diag_mqtt_reconnects     INTEGER
                             CHECK (diag_mqtt_reconnects IS NULL
                                    OR diag_mqtt_reconnects >= 0),
    diag_watchdog_resets     INTEGER
                             CHECK (diag_watchdog_resets IS NULL
                                    OR diag_watchdog_resets >= 0),

    created_at               TEXT NOT NULL,
    updated_at               TEXT NOT NULL,

    CHECK (
        (battery_voltage IS NULL AND battery_percent IS NULL)
        OR (battery_voltage IS NOT NULL AND battery_percent IS NOT NULL)
    ),
    CHECK (
        (connectivity_status = 'offline' AND offline_since IS NOT NULL)
        OR (connectivity_status != 'offline' AND offline_since IS NULL)
    )
) STRICT;

CREATE INDEX idx_runtime_state_connectivity
    ON node_runtime_state(connectivity_status);

CREATE INDEX idx_runtime_state_last_seen
    ON node_runtime_state(last_seen_at);


-- ============================================================
-- Domain C — Configuration / Commands
-- ============================================================

CREATE TABLE node_config_revisions (
    node_id           TEXT NOT NULL
                      REFERENCES nodes(node_id) ON DELETE CASCADE,
    config_version    INTEGER NOT NULL
                      CHECK (config_version > 0),
    payload_json      TEXT NOT NULL,
    origin            TEXT NOT NULL
                      CHECK (origin IN (
                          'onboarding',
                          'user_edit',
                          'recovery'
                      )),
    created_at        TEXT NOT NULL,

    PRIMARY KEY (node_id, config_version)
) STRICT;


CREATE TABLE node_config_state (
    node_id                      TEXT PRIMARY KEY
                                 REFERENCES nodes(node_id) ON DELETE CASCADE,
    desired_config_version       INTEGER,
    last_sent_config_version     INTEGER,
    last_applied_config_version  INTEGER,
    last_rejected_config_version INTEGER,
    sync_status                  TEXT NOT NULL DEFAULT 'unknown'
                                 CHECK (sync_status IN (
                                     'in_sync',
                                     'pending_delivery',
                                     'pending_ack',
                                     'rejected',
                                     'unknown'
                                 )),
    confirmation_source          TEXT
                                 CHECK (confirmation_source IS NULL
                                        OR confirmation_source IN (
                                            'cmd_ack',
                                            'traffic_observed'
                                        )),
    created_at                   TEXT NOT NULL,
    updated_at                   TEXT NOT NULL,

    CHECK (
        (last_applied_config_version IS NULL AND confirmation_source IS NULL)
        OR (last_applied_config_version IS NOT NULL
            AND confirmation_source IS NOT NULL)
    ),

    CHECK (
        sync_status != 'in_sync'
        OR (
            desired_config_version IS NOT NULL
            AND last_applied_config_version IS NOT NULL
            AND desired_config_version = last_applied_config_version
        )
    ),

    CHECK (
        sync_status != 'rejected'
        OR last_rejected_config_version IS NOT NULL
    ),

    FOREIGN KEY (node_id, desired_config_version)
        REFERENCES node_config_revisions(node_id, config_version)
        ON DELETE RESTRICT,
    FOREIGN KEY (node_id, last_sent_config_version)
        REFERENCES node_config_revisions(node_id, config_version)
        ON DELETE RESTRICT,
    FOREIGN KEY (node_id, last_applied_config_version)
        REFERENCES node_config_revisions(node_id, config_version)
        ON DELETE RESTRICT,
    FOREIGN KEY (node_id, last_rejected_config_version)
        REFERENCES node_config_revisions(node_id, config_version)
        ON DELETE RESTRICT
) STRICT;


CREATE TABLE node_commands (
    command_id        TEXT PRIMARY KEY,
    node_id           TEXT NOT NULL
                      REFERENCES nodes(node_id) ON DELETE CASCADE,
    cmd_type          TEXT NOT NULL
                      CHECK (cmd_type IN (
                          'config',
                          'calibrate',
                          'calibrate_save',
                          'calibrate_abort',
                          'ota',
                          'find',
                          'on_demand',
                          'sleep',
                          'image_ack'
                      )),
    payload_json      TEXT,
    config_version    INTEGER,

    origin            TEXT NOT NULL DEFAULT 'user'
                      CHECK (origin IN ('user', 'system')),
    expects_ack       INTEGER NOT NULL DEFAULT 1
                      CHECK (expects_ack IN (0, 1)),
    restart_expected  INTEGER NOT NULL DEFAULT 0
                      CHECK (restart_expected IN (0, 1)),

    delivery_status   TEXT NOT NULL DEFAULT 'pending'
                      CHECK (delivery_status IN (
                          'pending',
                          'sent',
                          'completed',
                          'failed',
                          'expired'
                      )),
    ack_status        TEXT
                      CHECK (ack_status IS NULL OR ack_status IN (
                          'applied',
                          'rejected',
                          'started',
                          'already_current'
                      )),
    ack_reason        TEXT,
    ack_payload_json  TEXT,

    retry_count       INTEGER NOT NULL DEFAULT 0
                      CHECK (retry_count >= 0),
    failure_reason    TEXT,

    created_at        TEXT NOT NULL,
    last_sent_at      TEXT,
    acked_at          TEXT,
    expires_at        TEXT,

    CHECK (
        (cmd_type = 'config' AND config_version IS NOT NULL
                              AND payload_json IS NULL)
        OR (cmd_type != 'config' AND config_version IS NULL)
    ),

    CHECK (
        (delivery_status = 'completed' AND expects_ack = 1
                                       AND ack_status IS NOT NULL)
        OR (delivery_status = 'completed' AND expects_ack = 0
                                          AND ack_status IS NULL)
        OR (delivery_status != 'completed' AND ack_status IS NULL)
    ),

    CHECK (
        (delivery_status = 'completed' AND expects_ack = 1
                                       AND acked_at IS NOT NULL)
        OR (delivery_status = 'completed' AND expects_ack = 0
                                          AND acked_at IS NULL)
        OR (delivery_status != 'completed' AND acked_at IS NULL)
    ),

    CHECK (
        ack_status IS NOT NULL
        OR (ack_reason IS NULL AND ack_payload_json IS NULL)
    ),

    CHECK (
        ack_status = 'rejected'
        OR ack_reason IS NULL
    ),

    CHECK (
        delivery_status NOT IN ('sent', 'completed', 'expired')
        OR last_sent_at IS NOT NULL
    ),

    FOREIGN KEY (node_id, config_version)
        REFERENCES node_config_revisions(node_id, config_version)
        ON DELETE RESTRICT
) STRICT;

CREATE INDEX idx_commands_node_delivery
    ON node_commands(node_id, delivery_status);

CREATE INDEX idx_commands_delivery_status
    ON node_commands(delivery_status);

CREATE INDEX idx_commands_expires_at
    ON node_commands(expires_at);

CREATE INDEX idx_commands_node_created_id
    ON node_commands(node_id, created_at DESC, command_id DESC);


-- ============================================================
-- Domain D1 — Calibration
-- ============================================================

CREATE TABLE calibration_records (
    calibration_id    TEXT PRIMARY KEY,
    node_id           TEXT NOT NULL
                      REFERENCES nodes(node_id) ON DELETE CASCADE,
    device_id         TEXT NOT NULL,
    sensor_class      TEXT NOT NULL
                      CHECK (sensor_class IN ('analog_ph', 'analog_ec')),
    slope             REAL NOT NULL,
    offset            REAL NOT NULL,
    status            TEXT NOT NULL DEFAULT 'pending_apply'
                      CHECK (status IN (
                          'pending_apply',
                          'active',
                          'superseded',
                          'invalid'
                      )),
    calibrated_at     TEXT NOT NULL,
    created_at        TEXT NOT NULL
) STRICT;

CREATE UNIQUE INDEX idx_calibration_one_active_per_device
    ON calibration_records(node_id, device_id)
    WHERE status = 'active';

CREATE UNIQUE INDEX idx_calibration_one_pending_per_device
    ON calibration_records(node_id, device_id)
    WHERE status = 'pending_apply';

CREATE INDEX idx_calibrations_node_device
    ON calibration_records(node_id, device_id);

CREATE INDEX idx_calibrations_status
    ON calibration_records(status);


CREATE TABLE calibration_sample_sets (
    sample_set_id         TEXT PRIMARY KEY,
    calibration_id        TEXT NOT NULL
                          REFERENCES calibration_records(calibration_id)
                          ON DELETE CASCADE,
    reference_points_json TEXT NOT NULL,
    session_context_json  TEXT,
    created_at            TEXT NOT NULL,

    UNIQUE (calibration_id)
) STRICT;


-- ============================================================
-- Domain D2 — Events / Alerts
-- ============================================================

CREATE TABLE node_events (
    event_id          TEXT PRIMARY KEY,
    node_id           TEXT NOT NULL
                      REFERENCES nodes(node_id) ON DELETE CASCADE,
    category          TEXT NOT NULL
                      CHECK (category IN (
                          'lifecycle',
                          'connectivity',
                          'command',
                          'firmware',
                          'sensor',
                          'camera',
                          'system'
                      )),
    severity          TEXT NOT NULL
                      CHECK (severity IN (
                          'info',
                          'warning',
                          'error',
                          'critical'
                      )),
    event_code        TEXT NOT NULL,
    message           TEXT,
    details_json      TEXT,
    occurred_at       TEXT NOT NULL,
    created_at        TEXT NOT NULL
) STRICT;

CREATE INDEX idx_events_node_occurred
    ON node_events(node_id, occurred_at);

CREATE INDEX idx_events_category
    ON node_events(category);

CREATE INDEX idx_events_severity
    ON node_events(severity);

CREATE INDEX idx_events_node_occurred_id
    ON node_events(node_id, occurred_at DESC, event_id DESC);


CREATE TABLE alert_rules (
    alert_rule_id     TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    measurement_id    TEXT NOT NULL,
    severity          TEXT NOT NULL DEFAULT 'warning'
                      CHECK (severity IN ('info','warning','error','critical')),
    operator          TEXT NOT NULL
                      CHECK (operator IN (
                          'lt', 'lte', 'gt', 'gte',
                          'eq', 'neq',
                          'outside_range', 'inside_range'
                      )),
    threshold_value   REAL,
    threshold_min     REAL,
    threshold_max     REAL,
    scope_type        TEXT NOT NULL
                      CHECK (scope_type IN (
                        'global',
                        'garden',
                        'system',
                        'node'
                      )),
    scope_id          TEXT,
    enabled           INTEGER NOT NULL DEFAULT 1
                      CHECK (enabled IN (0, 1)),
    notify            INTEGER NOT NULL DEFAULT 1
                      CHECK (notify IN (0, 1)),
    cooldown_seconds  INTEGER
                      CHECK (cooldown_seconds IS NULL
                             OR cooldown_seconds > 0),
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,

    CHECK (
        operator IN ('outside_range', 'inside_range')
        OR (threshold_value IS NOT NULL
            AND threshold_min IS NULL
            AND threshold_max IS NULL)
    ),
    CHECK (
        operator NOT IN ('outside_range', 'inside_range')
        OR (threshold_min IS NOT NULL
            AND threshold_max IS NOT NULL
            AND threshold_min < threshold_max
            AND threshold_value IS NULL)
    ),
    CHECK (
        (scope_type = 'global' AND scope_id IS NULL)
         OR (scope_type IN ('garden', 'system', 'node')
            AND scope_id IS NOT NULL)
    )
) STRICT;

CREATE INDEX idx_alert_rules_scope
    ON alert_rules(scope_type, scope_id);

CREATE INDEX idx_alert_rules_enabled
    ON alert_rules(enabled);


CREATE TABLE alert_events (
    alert_event_id         TEXT PRIMARY KEY,
    alert_rule_id          TEXT
                           REFERENCES alert_rules(alert_rule_id)
                           ON DELETE SET NULL,
    node_id                TEXT NOT NULL
                           REFERENCES nodes(node_id) ON DELETE CASCADE,
    measurement_id         TEXT,
    alert_type             TEXT NOT NULL,
    severity               TEXT NOT NULL
                           CHECK (severity IN (
                               'info',
                               'warning',
                               'error',
                               'critical'
                           )),
    title                  TEXT NOT NULL,
    trigger_value          REAL,
    threshold_context_json TEXT,
    lifecycle_status       TEXT NOT NULL DEFAULT 'open'
                           CHECK (lifecycle_status IN ('open','resolved')),
    resolution_source      TEXT
                           CHECK (resolution_source IS NULL
                                  OR resolution_source IN ('user','auto')),
    triggered_at           TEXT NOT NULL,
    last_triggered_at      TEXT NOT NULL,
    resolved_at            TEXT,
    created_at             TEXT NOT NULL,
    CHECK (
        (lifecycle_status = 'open'
            AND resolved_at IS NULL
            AND resolution_source IS NULL)
        OR (lifecycle_status = 'resolved'
            AND resolved_at IS NOT NULL
            AND resolution_source IS NOT NULL)
    ),
    CHECK (last_triggered_at >= triggered_at)
) STRICT;

CREATE INDEX idx_alert_events_node_status
    ON alert_events(node_id, lifecycle_status);

CREATE INDEX idx_alert_events_lifecycle
    ON alert_events(lifecycle_status);

CREATE INDEX idx_alert_events_triggered
    ON alert_events(triggered_at);

CREATE INDEX idx_alert_events_triggered_id
    ON alert_events(triggered_at DESC, alert_event_id DESC);


-- ============================================================
-- Domain D3 — Media Index
-- ============================================================

CREATE TABLE camera_snapshots (
    snapshot_id       TEXT PRIMARY KEY,
    node_id           TEXT NOT NULL
                      REFERENCES nodes(node_id) ON DELETE CASCADE,
    trigger_type      TEXT NOT NULL
                      CHECK (trigger_type IN (
                          'scheduled',
                          'manual',
                          'alert',
                          'diagnostic'
                      )),
    fetch_status      TEXT NOT NULL DEFAULT 'pending_fetch'
                      CHECK (fetch_status IN (
                          'pending_fetch',
                          'stored',
                          'fetch_failed',
                          'pruned'
                      )),
    file_path         TEXT,
    file_size         INTEGER
                      CHECK (file_size IS NULL OR file_size > 0),
    resolution        TEXT,
    mime_type         TEXT,
    sha256            TEXT,
    last_error        TEXT,
    retry_count       INTEGER NOT NULL DEFAULT 0
                      CHECK (retry_count >= 0),
    captured_at       TEXT NOT NULL,
    stored_at         TEXT,
    retention_until   TEXT,
    created_at        TEXT NOT NULL,

    CHECK (
        fetch_status != 'stored'
        OR (file_path IS NOT NULL
            AND file_size IS NOT NULL
            AND stored_at IS NOT NULL)
    ),
    CHECK (
        fetch_status != 'fetch_failed'
        OR last_error IS NOT NULL
    )
) STRICT;

CREATE INDEX idx_snapshots_node_captured
    ON camera_snapshots(node_id, captured_at);

CREATE INDEX idx_snapshots_fetch_status
    ON camera_snapshots(fetch_status);

CREATE INDEX idx_snapshots_retention
    ON camera_snapshots(retention_until);

CREATE INDEX idx_snapshots_node_captured_id
    ON camera_snapshots(node_id, captured_at DESC, snapshot_id DESC);


CREATE TABLE timelapse_assets (
    timelapse_id      TEXT PRIMARY KEY,
    node_id           TEXT
                      REFERENCES nodes(node_id) ON DELETE SET NULL,
    garden_id         TEXT
                      REFERENCES gardens(garden_id) ON DELETE SET NULL,
    system_id         TEXT
                      REFERENCES systems(system_id) ON DELETE SET NULL,
    time_range_start  TEXT NOT NULL,
    time_range_end    TEXT NOT NULL,
    file_path         TEXT,
    file_size         INTEGER
                      CHECK (file_size IS NULL OR file_size > 0),
    render_status     TEXT NOT NULL DEFAULT 'pending'
                      CHECK (render_status IN (
                          'pending',
                          'rendering',
                          'completed',
                          'failed'
                      )),
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL,

    CHECK (time_range_start < time_range_end),
    CHECK (
        render_status != 'completed'
        OR (file_path IS NOT NULL AND file_size IS NOT NULL)
    )
) STRICT;

CREATE INDEX idx_timelapse_node
    ON timelapse_assets(node_id);

CREATE INDEX idx_timelapse_render
    ON timelapse_assets(render_status);


-- ============================================================
-- Domain E — Hub Settings / Secrets
-- ============================================================

CREATE TABLE hub_settings (
    setting_key       TEXT PRIMARY KEY,
    value_json        TEXT NOT NULL,
    description       TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
) STRICT;


CREATE TABLE hub_secrets (
    secret_id         TEXT PRIMARY KEY,
    secret_key        TEXT NOT NULL UNIQUE,
    secret_type       TEXT NOT NULL
                      CHECK (secret_type IN (
                          'wifi_password',
                          'mqtt_password',
                          'notification_token',
                          'integration_token',
                          'other'
                      )),
    secret_blob       TEXT NOT NULL,
    label             TEXT,
    status            TEXT NOT NULL DEFAULT 'active'
                      CHECK (status IN (
                          'active',
                          'revoked',
                          'rotated'
                      )),
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
) STRICT;

CREATE INDEX idx_secrets_type
    ON hub_secrets(secret_type);

CREATE INDEX idx_secrets_status
    ON hub_secrets(status);


CREATE TABLE notification_channels (
    channel_id       TEXT PRIMARY KEY,
    channel_type     TEXT NOT NULL
                     CHECK (channel_type IN (
                         'telegram'
                     )),
    label            TEXT NOT NULL,
    enabled          INTEGER NOT NULL DEFAULT 1
                     CHECK (enabled IN (0, 1)),

    secret_id        TEXT
                     REFERENCES hub_secrets(secret_id)
                     ON DELETE SET NULL,

    last_sent_at     TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
) STRICT;

CREATE INDEX idx_notification_channels_type
    ON notification_channels(channel_type);

CREATE INDEX idx_notification_channels_enabled
    ON notification_channels(enabled);

CREATE INDEX idx_notification_channels_secret
    ON notification_channels(secret_id);


CREATE TABLE broker_credentials (
    broker_credential_id TEXT PRIMARY KEY,
    role                 TEXT NOT NULL
                         CHECK (role IN (
                             'node_shared',
                             'hub_internal'
                         )),
    username             TEXT NOT NULL UNIQUE,
    password_hash        TEXT NOT NULL,
    status               TEXT NOT NULL DEFAULT 'active'
                         CHECK (status IN (
                             'active',
                             'revoked',
                             'rotated'
                         )),
    created_at           TEXT NOT NULL,
    updated_at           TEXT NOT NULL
) STRICT;

CREATE UNIQUE INDEX idx_broker_one_active_per_role
    ON broker_credentials(role)
    WHERE status = 'active';

CREATE INDEX idx_broker_credentials_status
    ON broker_credentials(status);
