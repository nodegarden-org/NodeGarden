-- ============================================================
-- Migration 003 — Overview first-run completion state
--
-- Reuse the existing hub_settings persistence. The JSON null is a
-- deliberate nullable value until the hub's first-run choice completes.
-- ============================================================

INSERT OR IGNORE INTO hub_settings (
    setting_key,
    value_json,
    description,
    created_at,
    updated_at
) VALUES (
    'first_run_completed_at',
    'null',
    'Hub-wide completion time for the Overview first-run welcome.',
    strftime('%Y-%m-%dT%H:%M:%SZ', 'now'),
    strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
);
