
PRAGMA foreign_keys = ON;

## Node Detail A1 projection ownership (2026-08-09)

Pass A1 adds no SQLite table or migration. The three public Node Detail truth
resources reuse the existing schema with one shared Applied-Revision mapping:

```text
node_config_state.last_applied_config_version
→ AppliedRevisionIdentity
→ Node Snapshot / Measurement Inventory / Node Assessment
```

A known version remains `known` even when its referenced
`node_config_revisions.payload_json` cannot currently be decoded; only
Inventory coverage becomes unknown. No config-state row is known absence. A
present state row with `sync_status=unknown` and no Applied version is identity
unknown.

`node_runtime_state.updated_at` remains a row-maintenance timestamp and is not
used as a public field-specific `observed_at`.

## Node Detail A2 runtime persistence (2026-08-09)

Migration `004_runtime_fact_observations.sql` rebuilds
`node_runtime_state` with one nullable `*_observed_at` column per sparse
runtime fact. A delivered and valid fact updates its own value and observation
time. An omitted or invalid fact retains both. An explicit protocol null stores
`value=NULL` with the new observation time. Existing pre-migration values are
retained with null observation times because the former shared `updated_at`
cannot prove when any individual value was observed.

Battery voltage and percentage are independently nullable after migration 004;
one arriving without the other no longer violates a paired-value constraint.
`sleep_phase` stores only explicitly reported `awake` or `sleeping` facts.
Safe Mode reason and entered-at are independently sparse facts and never derive
from diagnostic counters. The current firmware has no periodic Deep Sleep
scheduler or automatic Safe Mode detector.

`nodes.discovered_hardware_json` remains the private retained discovery
payload. The public Snapshot projects only bounded schema-versioned `i2c[]`
and `onewire.ds18b20[]`; it never exposes the stored JSON wholesale. Existing
`has_camera`/`has_microsd` integer defaults are not treated as observed false
when no discovery payload exists.

Current Calibration joins use `calibration_records.status='active'` separately
from `pending_apply` and the in-memory active session. No Analog Scaling rows
participate. Latest sensor errors continue to come from `node_events`; a newer
Influx success makes that historical event non-current without deleting it.

## Node Detail A3 command truth (2026-08-09)

Migration `005_command_truth.sql` rebuilds `node_commands` forward-only. The
persisted delivery lifecycle is `pending → sent → completed|failed`, with
`expired` and `superseded` as additional terminal outcomes. `pending` includes
durable `queued_until_contact`; it never proves that the node is sleeping.
`sent` is written only after the canonical MQTT transport accepts a real
publish attempt. A successful device Ack produces `completed`; a correlated
`rejected` Ack produces `failed`. Every terminal row has `terminal_at`.

Hub-to-device payloads carry the persistent `command_id`, and firmware Acks
must echo it. Ack ingestion never selects the latest command by type. Timeout
scheduling uses `ack_deadline_at`, `next_attempt_at`, and
`delivery_attempts`; overall expiry uses `expires_at`. Automatic delivery
retry keeps the same command record and correlation ID. A user-requested retry
creates a new record with `retry_of_command_id`, preserving the old terminal
history.

The original A3 handler list covered Config and Calibration. For current
camera capture, OTA and retry eligibility, use the
[command matrix](api_endpoints.md#current-command-support). Live video
uses an HTTP stream.

## Node Detail A4 history/realtime truth (2026-08-09)

Pass A4 adds no SQLite migration. Diagnostics and battery history remain
InfluxDB facts. SQLite is used first to distinguish `node_not_found` from an
existing node with an empty history. `node_events` remains technical history
only: the implemented producers are connectivity transitions, sensor read
failures, and reported Safe Mode entry/confirmed exit. The public event
projection renames stored `event_code` to Frozen wire field `code` and includes
`node_id`; Alert and Command history are not copied into this table.

Calibration timeout warnings are one-shot facts on the existing in-memory
active session (`timeout_warning=true`) and are emitted by a Hub timer using
the seeded `calibration_timeout_seconds` setting. Camera snapshot fetch
failures update `camera_snapshots.fetch_status='fetch_failed'` before the
`snapshot_fetch_failed` invalidation event is sent. No A5 lifecycle,
generation, or retention redesign is included.

## Node Detail A5 lifecycle/integrity truth (2026-08-09)

Migration `006_node_lifecycle_integrity.sql` adds the server-internal active
registration fields `nodes.registration_generation`, `generation_required`
and `removed_at`. Existing Nodes receive one stable initial generation during
upgrade. New/reassociated registrations are strict; direct legacy-compatible
inserts receive a stable generation through `nodes_initialize_lifecycle`.

`node_lifecycle_history` tracks each registration by immutable generation
ID and ordinal. Its name, placement, hardware and lifecycle timestamps can
be finalized at removal. These fields alone cannot establish where a Node
was when an earlier Alert Episode opened. The active `nodes` row is a soft tombstone after
Remove, with active name/Garden/System ownership cleared. An internal hard
delete remains possible and cascades historical rows; the product DELETE route
never uses it.

Generation ownership is stored directly on Runtime State, Config State,
Commands, Node/Alert Events, Snapshots and Timelapses. Config Revisions and
Calibration records retain their existing positional table wire and use
`node_config_revision_lifecycles` and `calibration_record_lifecycles`.
Triggers assign the current generation to legacy/direct inserts. Journal rows
add the FK-free `node_generation_snapshot`, preventing a later same-ID G2 from
being presented as the current target of a G1 journal entry.

[Removal](api_endpoints.md#registration-removal) uses a technical camera
event (`ngrm_` plus a random ID) as a recovery marker. The Hub keeps media
rows until cleanup. `media_removal_started` and `media_restore_pending`
require restoration. The registration transaction switches the event to
`media_cleanup_pending`. The Hub drops this marker with the last cleanup
batch. A cancelled attempt remains visible as `media_removal_cancelled`.
The event details store the number of pre-existing missing files
(`missing_before`) without filesystem paths. Pending markers must survive
retention, backup and recovery.
The final transaction ends active work, rules, runtime and configuration
ownership. Config revisions, terminal commands, calibration samples and
event history retain their separate lifetimes. In-memory cleanup and
`node_removed` follow commit.

**Schema scope.** The SQL below records earlier designs. Use the ordered
[migrations](../hub/nodegarden/init/migrations/) for the installed schema,
including OTA requests and operations, session authority, re-anchor audit,
calibration command bindings, onboarding attempts, Journal history and
notification delivery. SQLite tracks media and firmware operations. File
contents and time series live in [separate stores](development/architecture.md#where-state-lives).

-- ============================================================
-- Domain A — Inventory / Identity / Structure
-- ============================================================

-- Gardens: top-level organizational container
CREATE TABLE gardens (
    garden_id      TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    description    TEXT,
    display_order  INTEGER NOT NULL DEFAULT 0
                   CHECK (display_order >= 0),
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
) STRICT;


-- Systems: optional subgroup inside a garden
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


-- Migration 021. A choice belongs to one garden or one system.
-- The PATCH API validates new IDs. Keeping stored IDs independent of the
-- current catalog lets older clients rename objects without losing choices.
CREATE TABLE object_images (
    garden_id TEXT UNIQUE REFERENCES gardens(garden_id) ON DELETE CASCADE,
    system_id TEXT UNIQUE REFERENCES systems(system_id) ON DELETE CASCADE,
    image_id  TEXT NOT NULL CHECK (length(image_id) > 0),
    CHECK ((garden_id IS NULL) != (system_id IS NULL))
) STRICT;


-- Board profiles: canonical physical description of one reference board.
--
-- Reference data, not user data: nothing but the seed writes this table, and
-- the seed re-syncs it from hub/nodegarden/boards/catalog.py on every start so
-- corrected pin truth reaches installs that have already booted.
CREATE TABLE board_profiles (
    board_profile_id      TEXT PRIMARY KEY,
    profile_key           TEXT NOT NULL UNIQUE,
    display_name          TEXT NOT NULL,
    -- The ONE concrete physical board this profile means, e.g.
    -- "DOIT ESP32 DEVKIT V1 (30-pin)". A profile meaning "some 30-pin ESP32"
    -- cannot produce a wiring diagram anyone can follow.
    reference_layout      TEXT,
    -- Every physically exposed GPIO, keyed by number. Per pin: gpio, label
    -- (printed silkscreen name), adc / adc_channel, analog_in, digital_in,
    -- digital_out, strapping, note, restrictions[]. A pin ABSENT here does not
    -- exist on the board; a pin PRESENT with restrictions exists and is not
    -- offered. Each restriction carries code, severity (hard /
    -- standard_exclusion / pro_warning / conditional), reason, and an optional
    -- condition naming a runtime fact (has_psram / has_microsd / has_camera).
    -- "types" is a derived legacy projection for the current pin editor and
    -- validator: empty for any pin with an active restriction.
    -- No presentation geometry: SVG coordinates belong to the renderer.
    pin_map_json          TEXT NOT NULL,
    i2c_sda_pin           INTEGER NOT NULL,
    i2c_scl_pin           INTEGER NOT NULL,
    -- Electrical rails with their printed labels: [{rail, labels[], nominal_v,
    -- pin_count, note?}]. Multiple GND pins are one rail with a count, never a
    -- choice the user has to make.
    power_rails_json      TEXT,
    -- Ordered board preference per resource class:
    -- {analog: [...], onewire: [...], digital: [...]}. One sensor takes the
    -- first entry, two take the first two. Replaces per-device board defaults.
    preferred_resources_json TEXT,
    -- Whether the Standard WiringPlanner may plan for this board at all:
    -- {enabled, reason, note}. A board fact, not a planner branch — the
    -- ESP32-CAM's camera bus, SD slot and console occupy nearly every exposed
    -- GPIO, and there is no honest Standard sensor plan to produce for it.
    standard_planning_json TEXT,
    power_defaults_json   TEXT,
    deep_sleep_current_ua INTEGER
                          CHECK (deep_sleep_current_ua IS NULL
                                 OR deep_sleep_current_ua >= 0),
    has_camera            INTEGER NOT NULL DEFAULT 0
                          CHECK (has_camera IN (0, 1)),
    -- NOTE: standard_pinout_json was dropped by migration 014 together with
    -- the onboarding checklist that rendered it. The WiringPlanner is the only
    -- automatic device→pin authority; a fresh install never has the column.
    created_at            TEXT NOT NULL
) STRICT;


-- Nodes: known physical hub-managed devices
CREATE TABLE nodes (
    node_id                TEXT PRIMARY KEY,
    name                   TEXT,
    garden_id              TEXT
                           REFERENCES gardens(garden_id) ON DELETE RESTRICT,
    system_id              TEXT
                           REFERENCES systems(system_id) ON DELETE SET NULL,
    -- Board identity: selected at flash time, stored in NVS, and reported
    -- back by the node. Chip-level hardware facts may refine capabilities but
    -- do not identify the carrier board, so discovery never infers one.
    -- NULL whenever board_identity_source = 'unknown' for anything this hub
    -- version discovered; rows migrated from before provenance existed may
    -- still hold a value that is NOT authoritative.
    board_profile_id       TEXT
                           REFERENCES board_profiles(board_profile_id)
                           ON DELETE SET NULL,
    board_identity_source  TEXT NOT NULL DEFAULT 'unknown'
                           CHECK (board_identity_source IN (
                               'reported',   -- node published it (trusted)
                               'manual',     -- human selected it (trusted)
                               'unknown'     -- not established
                           )),
    provisioning_state     TEXT NOT NULL DEFAULT 'discovered'
                           CHECK (provisioning_state IN (
                               'discovered',
                               'onboarding',
                               'provisioned'
                           )),

    -- Stable hardware facts from discovery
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

    -- Lifecycle timestamps
    discovered_at          TEXT NOT NULL,
    provisioned_at         TEXT,
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL,

    -- Business rule: provisioned nodes must have a garden
    CHECK (provisioning_state != 'provisioned' OR garden_id IS NOT NULL),
    -- Business rule: a system assignment requires a garden assignment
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

-- System deletion uses the existing nodes.system_id ON DELETE SET NULL
-- relationship. The service first validates the Garden/System pair, deletes
-- direct system-scoped Alert Rules, deletes the System, and updates affected
-- Node metadata timestamps inside one BEGIN IMMEDIATE transaction. Nodes keep
-- their garden_id and become garden-wide. No migration or extra relationship
-- table is required.



-- ============================================================
-- Domain B — Runtime State
-- ============================================================

CREATE TABLE node_runtime_state (
    node_id                  TEXT PRIMARY KEY
                             REFERENCES nodes(node_id) ON DELETE CASCADE,

    -- Connectivity State
    last_seen_at             TEXT,
    connectivity_status      TEXT NOT NULL DEFAULT 'unknown'
                             CHECK (connectivity_status IN (
                                 'online',
                                 'stale',
                                 'offline',
                                 'unknown'
                             )),
    offline_since            TEXT,

    -- Reachability State
    ip                       TEXT,
    ip_observed_at           TEXT,
    last_rssi                INTEGER
                             CHECK (last_rssi IS NULL
                                    OR (last_rssi >= -120 AND last_rssi <= 0)),
    last_rssi_observed_at    TEXT,

    -- Execution / Power State
    power_policy             TEXT
                             CHECK (power_policy IS NULL
                                    OR power_policy IN (
                                        'wired',
                                        'battery',
                                        'backup'
                                    )),
    power_policy_observed_at TEXT,
    runtime_mode             TEXT
                             CHECK (runtime_mode IS NULL
                                    OR runtime_mode IN (
                                        'continuous',
                                        'sleep_cycle',
                                        'conservation',
                                        'on_demand',
                                        'safe_mode'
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

    -- Firmware / Validation State
    fw_version               TEXT,
    fw_version_observed_at   TEXT,
    fw_build_hash            TEXT,
    fw_build_hash_observed_at TEXT,
    ota_validation_pending   INTEGER NOT NULL DEFAULT 0
                             CHECK (ota_validation_pending IN (0, 1)),
    ota_validation_deadline  TEXT,

    -- Safe Mode (externally/firmware reported only)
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

    -- Latest Diagnostics Snapshot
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

    -- Meta
    created_at               TEXT NOT NULL,
    updated_at               TEXT NOT NULL,

    -- Consistency rules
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
    -- The resolved WiringPlan this revision was built from: exact GPIOs,
    -- printed labels, shared buses and nets, external-part placement, recipe
    -- id/version and match provenance. A SIBLING, never nested in
    -- payload_json — the node must never receive recipe provenance.
    --
    -- NULL for legacy and manual revisions, and never fabricated for one: what
    -- the hub knows about those is a pin number someone typed. Readers report
    -- the absence rather than inferring a plan.
    --
    -- Stored resolved rather than as inputs: a planner or recipe change must
    -- not silently redraw a guide for wires already in a box.
    wiring_plan_json  TEXT,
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

    -- confirmation_source must be set iff last_applied is set
    CHECK (
        (last_applied_config_version IS NULL AND confirmation_source IS NULL)
        OR (last_applied_config_version IS NOT NULL
            AND confirmation_source IS NOT NULL)
    ),

    -- in_sync requires desired = applied
    CHECK (
        sync_status != 'in_sync'
        OR (
            desired_config_version IS NOT NULL
            AND last_applied_config_version IS NOT NULL
            AND desired_config_version = last_applied_config_version
        )
    ),

    -- rejected requires a rejected version on record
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
cmd_type              TEXT NOT NULL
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
                          'expired',
                          'superseded'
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
    retry_of_command_id TEXT
                      REFERENCES node_commands(command_id) ON DELETE SET NULL,
    delivery_attempts INTEGER NOT NULL DEFAULT 0
                      CHECK (delivery_attempts >= 0),
    failure_reason    TEXT,

    created_at        TEXT NOT NULL,
    last_sent_at      TEXT,
    ack_deadline_at   TEXT,
    next_attempt_at   TEXT,
    acked_at          TEXT,
    terminal_at       TEXT,
    expires_at        TEXT,

    -- config commands reference a revision, not a payload
    CHECK (
        (cmd_type = 'config' AND config_version IS NOT NULL
                              AND payload_json IS NULL)
        OR (cmd_type != 'config' AND config_version IS NULL)
    ),

    -- successful ack => completed; rejected ack => failed
    CHECK (
        (delivery_status = 'completed' AND expects_ack = 1
                                       AND ack_status IN (
                                           'applied', 'started', 'already_current'
                                       ) AND acked_at IS NOT NULL)
        OR (delivery_status = 'completed' AND expects_ack = 0
                                          AND ack_status IS NULL
                                          AND acked_at IS NULL)
        OR (delivery_status = 'failed' AND (
            (ack_status = 'rejected' AND acked_at IS NOT NULL)
            OR (ack_status IS NULL AND acked_at IS NULL)
        ))
        OR (delivery_status NOT IN ('completed', 'failed')
            AND ack_status IS NULL AND acked_at IS NULL)
    ),

    -- ack_reason and ack_payload only when ack_status is set
    CHECK (
        ack_status IS NOT NULL
        OR (ack_reason IS NULL AND ack_payload_json IS NULL)
    ),

    -- ack_reason is only meaningful for rejected node acks
    CHECK (
        ack_status = 'rejected'
        OR ack_reason IS NULL
    ),

    -- sent/completed proves a real publish attempt
    CHECK (
        delivery_status NOT IN ('sent', 'completed')
        OR last_sent_at IS NOT NULL
    ),

    CHECK (
        (delivery_status IN ('completed', 'failed', 'expired', 'superseded')
         AND terminal_at IS NOT NULL)
        OR (delivery_status IN ('pending', 'sent') AND terminal_at IS NULL)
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

CREATE INDEX idx_commands_next_attempt
    ON node_commands(next_attempt_at);

CREATE INDEX idx_commands_ack_deadline
    ON node_commands(ack_deadline_at);

CREATE INDEX idx_commands_node_created_id
    ON node_commands(node_id, created_at DESC, command_id DESC);

CREATE INDEX idx_commands_retry_of
    ON node_commands(retry_of_command_id);

CREATE UNIQUE INDEX idx_commands_one_active_config
    ON node_commands(node_id)
    WHERE cmd_type = 'config' AND delivery_status IN ('pending', 'sent');

CREATE UNIQUE INDEX idx_commands_one_active_find
    ON node_commands(node_id)
    WHERE cmd_type = 'find' AND delivery_status IN ('pending', 'sent');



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

-- Only one active calibration per node + device
CREATE UNIQUE INDEX idx_calibration_one_active_per_device
    ON calibration_records(node_id, device_id)
    WHERE status = 'active';

-- Only one pending_apply calibration per node + device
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

-- Initial event schema. Migrations 006 and 008 add generation_id,
-- closure_reason and rule_name_snapshot. For the nullable event fields
-- added by migration 024 see Living Journal persistence below.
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

-- alert_rules.scope_id is intentionally polymorphic and therefore has no
-- foreign key to Gardens, Systems, or Nodes. DELETE
-- /api/gardens/{garden_id}/systems/{system_id} explicitly removes direct Rules
-- where scope_type = 'system' and scope_id = system_id in the same transaction
-- as the System delete. Rules at every other scope remain unchanged.
--
-- The product closes affected open episodes with rule_deleted before
-- removing a Rule. ON DELETE SET NULL then preserves the event and its
-- recorded threshold. An administrative closure does not imply recovery.
-- The lifecycle guards and one-open-episode index are in migration 008.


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

    -- stored snapshots must have file path, size, and stored_at
    CHECK (
        fetch_status != 'stored'
        OR (file_path IS NOT NULL
            AND file_size IS NOT NULL
            AND stored_at IS NOT NULL)
    ),
    -- failed fetches must have an error reason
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
    -- completed timelapses must have a file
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

-- Overview first-run completion
--
-- Migration 003_overview_first_run.sql initializes the existing hub_settings
-- table with setting_key = 'first_run_completed_at' via INSERT OR IGNORE. Its
-- initial value_json is the four-character TEXT 'null': a JSON null value, not
-- an SQL NULL. The Setup State API therefore exposes first_run_completed_at as
-- null until completion; a missing row is treated as unset in the same way.
--
-- After completion, value_json contains a JSON-encoded UTC timestamp string,
-- including the JSON quotation marks in the stored TEXT, for example
-- '"2026-08-03T09:10:11Z"'. The decoded value uses the exact format
-- YYYY-MM-DDTHH:MM:SSZ, with whole seconds and a trailing Z.
--
-- POST /api/setup-state/complete is the only supported writer for this key.
-- It uses Hub time and is idempotent: repeated completion preserves the
-- original timestamp. The generic settings PATCH rejects modifications to
-- first_run_completed_at.
--
-- First Run is suppressed whenever any Garden or any provisioned Node exists,
-- including an unassigned provisioned Node, even while this setting is unset.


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

-- Only one active credential per role
CREATE UNIQUE INDEX idx_broker_one_active_per_role
    ON broker_credentials(role)
    WHERE status = 'active';

CREATE INDEX idx_broker_credentials_status
    ON broker_credentials(status);

-- ============================================================
-- Domain F — Journal / Manual Entries
-- ============================================================

-- effective_date is the authored date. Date-only entries stay on that day.
-- Timed entries also store effective_at with the original Hub offset.
-- Calendar reads project the instant into the current Hub timezone.
-- Snapshot IDs have no foreign keys so an entry survives inventory removal
-- and remains filterable by its original context.
--
-- 'expectation' is the one subtype that may carry a future effective date.
-- That rule is a clock comparison against the hub timezone, which a CHECK
-- constraint cannot express deterministically, so it lives in the API.
CREATE TABLE journal_entries (
    entry_id              TEXT PRIMARY KEY,
    client_request_id     TEXT NOT NULL UNIQUE,
    request_fingerprint   TEXT NOT NULL,
    subtype               TEXT NOT NULL
                          CHECK (subtype IN (
                              'note', 'observation', 'care', 'planting',
                              'nutrient_change', 'repotting', 'other',
                              'expectation'
                          )),
    title                 TEXT NOT NULL
                          CHECK (length(trim(title)) BETWEEN 1 AND 160),
    body                  TEXT
                          CHECK (body IS NULL OR length(body) <= 20000),
    effective_date        TEXT NOT NULL,
    effective_at          TEXT,
    time_precision        TEXT NOT NULL
                          CHECK (time_precision IN ('date', 'datetime')),
    timezone              TEXT NOT NULL,
    scope_type            TEXT NOT NULL
                          CHECK (scope_type IN (
                              'global', 'garden', 'system', 'node'
                          )),
    scope_id_snapshot     TEXT,
    garden_id_snapshot    TEXT,
    garden_name_snapshot  TEXT,
    system_id_snapshot    TEXT,
    system_name_snapshot  TEXT,
    node_id_snapshot      TEXT,
    node_name_snapshot    TEXT,
    node_generation_snapshot TEXT,
    revision              INTEGER NOT NULL DEFAULT 1
                          CHECK (revision >= 1),
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL,
    CHECK (
        (time_precision = 'date' AND effective_at IS NULL)
        OR (time_precision = 'datetime' AND effective_at IS NOT NULL)
    ),
    CHECK (
        (scope_type = 'global' AND scope_id_snapshot IS NULL)
        OR (scope_type != 'global' AND scope_id_snapshot IS NOT NULL)
    )
) STRICT;

CREATE INDEX idx_journal_entries_effective_date
    ON journal_entries(effective_date);
CREATE INDEX idx_journal_entries_garden_snapshot
    ON journal_entries(garden_id_snapshot);
CREATE INDEX idx_journal_entries_system_snapshot
    ON journal_entries(system_id_snapshot);
CREATE INDEX idx_journal_entries_node_snapshot
    ON journal_entries(node_id_snapshot);
CREATE INDEX idx_journal_entries_list_order
    ON journal_entries(
        effective_date, time_precision, effective_at, created_at, entry_id
    );

-- client_request_id and request_fingerprint identify a create intent.
-- revision guards edits and conditional deletions. Only manual entries,
-- including Expectations, live in this table.

## Living Journal persistence (P6.7)

[Migration 024](../hub/nodegarden/init/migrations/024_journal_history.sql)
adds history and deletion metadata plus nullable fields on `alert_events`.
It preserves existing entries, original timestamps, revisions and Alert
lifecycle facts. The [Journal API](api_endpoints.md#journal--frozen-alpha-slice-7a--alert-projection--expectations)
reads these tables directly. Journal has no separate copy of Alert Episodes.

### Upgrade and first use

Run the [project migration runner](../hub/nodegarden/init/migrate.py).
Its connection supplies `previous_schema_version()`, the highest version
already applied before this invocation, or zero on a fresh database. This
allows migration 024 to distinguish an existing Journal from a database
where the runner just created the Journal tables. The migration and its
`schema_version` record commit together. A failed migration rolls back, and
subsequent starts skip completed versions.

`journal_history` has one row with `singleton=1`. Its nullable integer
`has_history` records whether the Hub can establish earlier use.

| Initial evidence | Stored value |
| --- | --- |
| At least one manual entry or Alert Episode | 1 |
| Neither source has items and the prior schema version is below 002 | 0 |
| Existing empty Journal with no surviving evidence | NULL |

The `journal_record_entry` and `journal_record_episode` insert triggers set
the flag to 1 in the same transaction as the first recorded item. Deletions
leave it set. The API checks current contents separately for `has_any_items`.
A source outage cannot prove that a Journal has never been used.

### Authored history and recovery

`journal_entries` retains the original date, optional offset-bearing instant
and zone until an explicit time or date change. Calendar reads scan a bounded
indexed date range with two extra days on either side for international date
line shifts. They then restrict the response to the exact requested Hub days.
The same rule applies to filter options and Alert start dates.

The original `request_fingerprint` stays attached to the create key through
later edits. A sparse text edit preserves the context, including the
registration in `node_generation_snapshot`. A guarded DELETE checks the
entry ID and revision in one statement. The `journal_record_deletion`
trigger records only `client_request_id` in `journal_deleted_requests`
for both guarded and legacy deletes. This primary key prevents the P6.7
create handler from replaying a deleted entry. The record has no expiry
and contains no title, body, context or content fingerprint. Keys deleted
before migration 024 cannot be reconstructed.

### Alert evidence

The evaluator captures the following fields in the opening transaction.
Existing episodes retain NULL in the new columns.

| Columns on `alert_events` | Evidence and limits |
| --- | --- |
| `opening_value` (REAL) | The initial breach value. Retriggers update the existing `trigger_value` and `last_triggered_at` while preserving the opening value. |
| `node_name_snapshot`, `garden_id_snapshot`, `garden_name_snapshot`, `system_id_snapshot`, `system_name_snapshot` (TEXT) | Placement and labels at the opening trigger. A receipt-only timestamp or later Node update leaves the placement unproven. A later Garden or System update can leave its name unknown. |
| `applied_version_snapshot` (INTEGER), `device_id_snapshot`, `unit_snapshot` (TEXT) | The applied revision, configured device and compatible unit for the existing `measurement_id` and `generation_id`. Capture requires an in-sync applied configuration confirmed before the sample, a matching output and the same reported unit. |

The Hub takes the reported unit from the existing reading. An accepted
retrigger with a missing or different unit, or with receipt time only,
clears the unit proof. Older, out-of-order breaches leave the latest
evidence unchanged. The Journal projection withholds a binding after a
change in registration, placement or applied version. This can also hide a
link after an unrelated configuration change. The data cannot distinguish
a physical swap within an unchanged registration and configuration.

### Rollback boundary

Keep a consistent pre-upgrade SQLite backup, including any committed WAL
contents. To roll back fully, stop writers, preserve the current database
and restore the pre-024 backup with its matching Hub and client. Changes
since that backup will be absent. Older clients can omit revision guards,
and older servers can ignore new fields or replay a deleted request.
Removing individual columns or version records cannot restore the former
state.

## Cooldown evidence

[Migration 026](../hub/nodegarden/init/migrations/026_threshold_evidence.sql)
adds one current row at most per node, registration, measurement and rule
in `threshold_evidence`. It also indexes the latest episode per identity.
An empty table is correct on upgrade. Old history cannot prove which
suppressed measurements actually reached the evaluator.

A non-null `breach_value` records the violation, its `observed_at`, nullable
unit and whether only receipt time is known. A null value retains a
confirmed normal timestamp and reported unit to reject delayed breaches.
With cooldown configured, each strictly newer confirmed normal after an
episode advances that row even after expiry. This costs a row update per
such sample and rule and prevents replay on cooldown extension. Disabling
cooldown stops these updates after any outstanding breach clears. No raw
series or notification records are copied.

The evaluator updates the row in the existing rule transaction. Changing
a condition, disabling or deleting a rule, losing scope, removing a
registration or applying an output removal retires affected evidence.
A metadata edit preserves it. Opening an episode removes its own row in
the same transaction. Read models never mutate this state.

Keep a consistent pre-upgrade database backup and matching Hub and frontend
builds. Test restoration on a copy. Restoring a backup loses later changes.
The older software does not maintain this evidence.

## Discovery boot history

[Migration 027](../hub/nodegarden/init/migrations/027_discovery_boots.sql)
keeps the current discovery report in `nodes.discovered_hardware_json`.
When a new report replaces it, a trigger records the previous valid
`discovery_id` in `node_discovery_boots` in the same transaction. The Hub
checks the current ID first so that a reconnect can update an IP during
setup. It checks the indexed history only for a different boot.

Each distinct ID costs at most one row per node. Repeated announcements
do not grow the table. Removing a registration keeps these rows so late
messages cannot reopen it. Deleting the underlying node row cascades to
its IDs. No extra hardware payload or network address is stored.

The upgrade imports valid boot IDs from existing registration snapshots.
It cannot recover IDs that earlier versions already discarded. Restoring
a backup also loses knowledge of later boots. Upgrade the Hub before
installing firmware that refreshes discovery.
