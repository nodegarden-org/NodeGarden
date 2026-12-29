-- Board profile → firmware target.
--
-- A board profile describes runtime hardware (pins, buses, power, camera).
-- Which compiled artifacts the chip needs in order to boot at all is a
-- separate fact: its firmware target. Many profiles share one target — that
-- is what "one universal firmware" means, and it holds within a target, not
-- across MCU families.
--
-- Deliberately nullable with no default: a profile whose target has never
-- been stated must fail the flash path loudly rather than inherit 'esp32' by
-- accident. Guessing the MCU family from a display name or an id substring
-- would brick a board.
--
-- Every profile that exists today is a classic ESP32 and is mapped by id
-- below. Later MCU families (e.g. esp32c6) arrive as new target ids and new
-- profiles pointing at them; nothing here needs to change.

ALTER TABLE board_profiles ADD COLUMN firmware_target TEXT;

UPDATE board_profiles SET firmware_target = 'esp32'
WHERE board_profile_id IN (
    'bp_devkit30',
    'bp_devkit38',
    'bp_firebeetle',
    'bp_esp32cam'
);
