-- One save command can concern only one record. A deliberate retry creates
-- another command for that same pending record. Never infer legacy bindings
-- from coefficients, timestamps or the presence of a pending record.
CREATE TABLE calibration_save_commands (
    command_id TEXT PRIMARY KEY REFERENCES node_commands(command_id) ON DELETE CASCADE,
    calibration_id TEXT NOT NULL REFERENCES calibration_records(calibration_id) ON DELETE CASCADE
) STRICT;

CREATE INDEX idx_calibration_save_record ON calibration_save_commands(calibration_id);
