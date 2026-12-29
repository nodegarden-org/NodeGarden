-- Wired Camera Pass 2: provisioned runtime truth and correlated media identity.
--
-- Runtime facts remain narrow, typed columns.  Camera snapshots gain the
-- producer's boot-scoped capture identity; the partial unique index leaves
-- historical pre-Pass-2 rows valid while making new events idempotent in the
-- database itself.

ALTER TABLE node_runtime_state ADD COLUMN runtime_status_observed_at TEXT;
ALTER TABLE node_runtime_state ADD COLUMN camera_state TEXT
    CHECK (camera_state IS NULL OR camera_state IN (
        'not_supported', 'ready', 'failed'
    ));
ALTER TABLE node_runtime_state ADD COLUMN camera_state_observed_at TEXT;
ALTER TABLE node_runtime_state ADD COLUMN camera_sensor TEXT
    CHECK (camera_sensor IS NULL OR length(camera_sensor) BETWEEN 1 AND 64);
ALTER TABLE node_runtime_state ADD COLUMN camera_sensor_observed_at TEXT;
ALTER TABLE node_runtime_state ADD COLUMN camera_failure_code TEXT
    CHECK (camera_failure_code IS NULL OR camera_failure_code IN (
        'psram_required', 'sensor_not_detected', 'driver_init_failed',
        'unsupported_profile'
    ));
ALTER TABLE node_runtime_state ADD COLUMN camera_failure_code_observed_at TEXT;

ALTER TABLE camera_snapshots ADD COLUMN capture_id TEXT;

CREATE UNIQUE INDEX idx_camera_snapshots_capture_identity
    ON camera_snapshots(node_id, generation_id, capture_id)
    WHERE generation_id IS NOT NULL AND capture_id IS NOT NULL;
