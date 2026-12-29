-- Per-channel metadata only. No key, secret or fingerprint is exposed.
-- Existing timestamps are retained as history with no proven configuration.
ALTER TABLE notification_channels ADD COLUMN config_version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE notification_channels ADD COLUMN last_test_id TEXT;
ALTER TABLE notification_channels ADD COLUMN last_sent_version INTEGER;

-- Even replacing a pair with the same values starts a new generation.
CREATE TRIGGER notification_config_changed
AFTER UPDATE OF secret_blob, status ON hub_secrets
WHEN OLD.secret_type = 'notification_token'
BEGIN
    UPDATE notification_channels
       SET config_version = config_version + 1, last_test_id = NULL
     WHERE secret_id = OLD.secret_id;
END;

CREATE TRIGGER notification_config_relinked
AFTER UPDATE OF secret_id ON notification_channels
WHEN NEW.secret_id IS NOT OLD.secret_id
BEGIN
    UPDATE notification_channels
       SET config_version = config_version + 1, last_test_id = NULL
     WHERE channel_id = NEW.channel_id;
END;
