-- Board identity provenance.
--
-- Board identity is a flash-time declaration, not a silicon fact. The node is
-- flashed with a board_profile_id, stores it in NVS, and reports it back in
-- hardware_info. Chip-level facts (chip_model, flash_size, psram_size) and
-- attached-hardware hints (camera_module, microsd) may refine capabilities,
-- but they never identify the carrier board.
--
-- Before this column existed, discovery guessed: absent evidence it wrote
-- 'bp_devkit30' (or 'bp_esp32cam' when a camera_module field appeared, which
-- production firmware never publishes). Every real node therefore carried a
-- board_profile_id that looked authoritative and was not. There is no way to
-- tell those rows apart from a genuinely correct one after the fact, so this
-- migration records what we actually know: nothing.
--
--   reported — the node published this exact id in hardware_info and the hub
--              knows the profile. Trustworthy.
--   manual   — a human selected it. Trustworthy, and never overwritten by a
--              guess.
--   unknown  — identity has not been established. board_profile_id may still
--              hold a legacy value; it is NOT trustworthy and downstream code
--              must treat it as unset for any decision that matters.
--
-- Existing board_profile_id values are deliberately preserved rather than
-- nulled: they are load-bearing for provisioned installations (pin maps, FK
-- targets, onboarding config that already validated against them). Marking
-- them 'unknown' makes them untrusted without destroying user data. A
-- reflashed node reporting a valid id upgrades itself to 'reported' on its
-- next hardware_info; anything else is a manual decision.

ALTER TABLE nodes ADD COLUMN board_identity_source TEXT NOT NULL
    DEFAULT 'unknown'
    CHECK (board_identity_source IN ('reported', 'manual', 'unknown'));
