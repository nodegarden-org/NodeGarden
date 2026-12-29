-- ============================================================
-- Migration 004 — Field-exact runtime observations
--
-- Existing values are retained, but their observation timestamps remain
-- NULL: node_runtime_state.updated_at cannot prove when an individual sparse
-- fact was observed. Battery voltage and percent become independently
-- nullable, matching the wire protocol's sparse semantics.
-- ============================================================

DROP INDEX idx_runtime_state_connectivity;
DROP INDEX idx_runtime_state_last_seen;

ALTER TABLE node_runtime_state RENAME TO node_runtime_state_a2_old;

CREATE TABLE node_runtime_state (
    node_id                  TEXT PRIMARY KEY
                             REFERENCES nodes(node_id) ON DELETE CASCADE,

    last_seen_at             TEXT,
    connectivity_status      TEXT NOT NULL DEFAULT 'unknown'
                             CHECK (connectivity_status IN (
                                 'online', 'stale', 'offline', 'unknown'
                             )),
    offline_since            TEXT,

    ip                       TEXT,
    ip_observed_at           TEXT,
    last_rssi                INTEGER
                             CHECK (last_rssi IS NULL
                                    OR (last_rssi >= -120 AND last_rssi <= 0)),
    last_rssi_observed_at    TEXT,

    power_policy             TEXT
                             CHECK (power_policy IS NULL
                                    OR power_policy IN (
                                        'wired', 'battery', 'backup'
                                    )),
    power_policy_observed_at TEXT,
    runtime_mode             TEXT
                             CHECK (runtime_mode IS NULL
                                    OR runtime_mode IN (
                                        'continuous', 'sleep_cycle',
                                        'conservation', 'on_demand', 'safe_mode'
                                    )),
    runtime_mode_observed_at TEXT,
    sleep_phase              TEXT
                             CHECK (sleep_phase IS NULL
                                    OR sleep_phase IN ('awake', 'sleeping')),
    sleep_phase_observed_at  TEXT,

    usb_present              INTEGER
                             CHECK (usb_present IS NULL
                                    OR usb_present IN (0, 1)),
    usb_present_observed_at  TEXT,
    battery_voltage          REAL
                             CHECK (battery_voltage IS NULL
                                    OR battery_voltage >= 0),
    battery_voltage_observed_at TEXT,
    battery_percent          INTEGER
                             CHECK (battery_percent IS NULL
                                    OR (battery_percent >= 0
                                        AND battery_percent <= 100)),
    battery_percent_observed_at TEXT,

    fw_version               TEXT,
    fw_version_observed_at   TEXT,
    fw_build_hash            TEXT,
    fw_build_hash_observed_at TEXT,
    ota_validation_pending   INTEGER NOT NULL DEFAULT 0
                             CHECK (ota_validation_pending IN (0, 1)),
    ota_validation_deadline  TEXT,

    safe_mode_reason_code    TEXT
                             CHECK (safe_mode_reason_code IS NULL OR (
                                 length(safe_mode_reason_code) BETWEEN 1 AND 64
                                 AND substr(safe_mode_reason_code, 1, 1)
                                     GLOB '[a-z]'
                                 AND safe_mode_reason_code
                                     NOT GLOB '*[^a-z0-9_]*'
                             )),
    safe_mode_reason_code_observed_at TEXT,
    safe_mode_entered_at     TEXT,
    safe_mode_entered_at_observed_at TEXT,

    diag_i2c_resets          INTEGER
                             CHECK (diag_i2c_resets IS NULL
                                    OR diag_i2c_resets >= 0),
    diag_i2c_resets_observed_at TEXT,
    diag_heap_free           INTEGER
                             CHECK (diag_heap_free IS NULL
                                    OR diag_heap_free >= 0),
    diag_heap_free_observed_at TEXT,
    diag_heap_min            INTEGER
                             CHECK (diag_heap_min IS NULL
                                    OR diag_heap_min >= 0),
    diag_heap_min_observed_at TEXT,
    diag_wifi_reconnects     INTEGER
                             CHECK (diag_wifi_reconnects IS NULL
                                    OR diag_wifi_reconnects >= 0),
    diag_wifi_reconnects_observed_at TEXT,
    diag_mqtt_reconnects     INTEGER
                             CHECK (diag_mqtt_reconnects IS NULL
                                    OR diag_mqtt_reconnects >= 0),
    diag_mqtt_reconnects_observed_at TEXT,
    diag_watchdog_resets     INTEGER
                             CHECK (diag_watchdog_resets IS NULL
                                    OR diag_watchdog_resets >= 0),
    diag_watchdog_resets_observed_at TEXT,

    created_at               TEXT NOT NULL,
    updated_at               TEXT NOT NULL,

    CHECK (
        (connectivity_status = 'offline' AND offline_since IS NOT NULL)
        OR (connectivity_status != 'offline' AND offline_since IS NULL)
    )
) STRICT;

INSERT INTO node_runtime_state (
    node_id, last_seen_at, connectivity_status, offline_since,
    ip, last_rssi, power_policy, runtime_mode,
    usb_present, battery_voltage, battery_percent,
    fw_version, fw_build_hash,
    ota_validation_pending, ota_validation_deadline,
    diag_i2c_resets, diag_heap_free, diag_heap_min,
    diag_wifi_reconnects, diag_mqtt_reconnects, diag_watchdog_resets,
    created_at, updated_at
)
SELECT
    node_id, last_seen_at, connectivity_status, offline_since,
    ip, last_rssi, power_policy, runtime_mode,
    usb_present, battery_voltage, battery_percent,
    fw_version, fw_build_hash,
    ota_validation_pending, ota_validation_deadline,
    diag_i2c_resets, diag_heap_free, diag_heap_min,
    diag_wifi_reconnects, diag_mqtt_reconnects, diag_watchdog_resets,
    created_at, updated_at
FROM node_runtime_state_a2_old;

DROP TABLE node_runtime_state_a2_old;

CREATE INDEX idx_runtime_state_connectivity
    ON node_runtime_state(connectivity_status);

CREATE INDEX idx_runtime_state_last_seen
    ON node_runtime_state(last_seen_at);
