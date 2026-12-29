-- A lost HTTP response must be recoverable even after the command finished.
-- The command already identifies the generation, node and immutable revision.
-- Several explicitly checked no-op requests can refer to that same command.
CREATE TABLE onboarding_requests (
    request_id TEXT PRIMARY KEY,
    request_digest TEXT NOT NULL,
    target_digest TEXT NOT NULL,
    command_id TEXT NOT NULL REFERENCES node_commands(command_id) ON DELETE CASCADE
) STRICT;

CREATE INDEX idx_onboarding_command ON onboarding_requests(command_id);
