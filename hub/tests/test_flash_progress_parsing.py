"""Reading progress out of esptool, for the esptool that is actually installed.

The bug this file locks down: the worker matched "(35 %)", which esptool 4
printed. The hub image ships esptool 5.3.1, which prints a bar. The regex
never matched anything, so the percentage never moved and the UI sat on a
hardcoded 20% for the entire write.

The primary path no longer parses text at all — esptool 5's logger hands the
byte counters over as arguments — but its human output still flows past as
diagnostics, and a percentage recovered from it is the cheap version
fallback. Both formats are pinned here so neither can silently stop matching
again.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from nodegarden.flash.progress import (
    ALL_STAGES,
    MEASURED_STAGES,
    STAGE_COMPLETED,
    STAGE_CONNECTING,
    STAGE_ERASING,
    STAGE_RESTARTING,
    STAGE_VERIFYING,
    STAGE_WRITING,
    classify_line,
    overall_write_percent,
    parse_percent,
    stage_measures_progress,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


# ── esptool 5 ──────────────────────────────────────────────────
#
# Lines reproduced from esptool 5.3.1's EsptoolLogger.progress_bar, which
# renders f"{prefix}[{bar}] {percent:>5}%{suffix} " with percent to one
# decimal place.

V5_LINES = [
    ("Writing at 0x00010000 [                              ]   0.0%  0/949168 bytes...", 0.0),
    ("Writing at 0x0001a000 [=====>                        ]  18.4%  174647/949168 bytes...", 18.4),
    ("Writing at 0x0005c000 [==============>               ]  49.9%  473635/949168 bytes...", 49.9),
    ("Writing at 0x000f0000 [=============================>]  99.2%  941588/949168 bytes...", 99.2),
    ("Writing at 0x000f2000 [==============================] 100.0%  949168/949168 bytes...", 100.0),
]


@pytest.mark.parametrize("line,expected", V5_LINES)
def test_esptool_v5_bar_is_parsed(line, expected):
    assert parse_percent(line) == expected


def test_esptool_v5_bar_matches_the_installed_renderer():
    """Bind the pattern to esptool's own formatting, not to a remembered shape.

    Reproduces progress_bar's format string directly. If a future esptool
    changes how it renders, this fails here rather than silently in front of
    someone flashing a node.
    """
    def render(cur, total, bar_length=30):
        filled = int(bar_length * cur // total)
        if filled == bar_length:
            bar = "=" * bar_length
        elif filled == 0:
            bar = " " * bar_length
        else:
            bar = f"{'=' * (filled - 1)}>{' ' * (bar_length - filled)}"
        percent = f"{100 * (cur / float(total)):.1f}"
        return (f"\rWriting at 0x00010000 [{bar}] {percent:>5}%"
                f"  {cur}/{total} bytes... ")

    total = 949168
    for cur in (0, 1, 12345, total // 3, total // 2, total - 1, total):
        line = render(cur, total)
        parsed = parse_percent(line)
        assert parsed is not None, f"no percentage parsed from {line!r}"
        assert abs(parsed - (100 * cur / total)) < 0.11


# ── esptool 4 fallback ─────────────────────────────────────────

@pytest.mark.parametrize("line,expected", [
    ("Writing at 0x00010000... (35 %)", 35.0),
    ("Writing at 0x00001000... (100 %)", 100.0),
    ("Writing at 0x00008000... (0 %)", 0.0),
])
def test_esptool_v4_form_still_parses(line, expected):
    assert parse_percent(line) == expected


# ── Non-progress lines ─────────────────────────────────────────

@pytest.mark.parametrize("line", [
    "",
    "esptool v5.3.1",
    "Chip is ESP32-D0WD-V3 (revision v3.1)",
    "Hash of data verified.",
    "Hard resetting via RTS pin...",
    "Compressed 949168 bytes to 601234...",
])
def test_lines_without_a_percentage_yield_none(line):
    assert parse_percent(line) is None


def test_percentages_are_clamped():
    assert parse_percent("[=] 120.0%") == 100.0


# ── Stage classification ───────────────────────────────────────

@pytest.mark.parametrize("line,stage", [
    ("Connecting......", STAGE_CONNECTING),
    ("Chip is ESP32-D0WD-V3 (revision v3.1)", STAGE_CONNECTING),
    ("Uploading stub flasher...", STAGE_CONNECTING),
    ("Erasing flash (this may take a while)...", STAGE_ERASING),
    ("Flash will be erased from 0x00000000 to 0x003fffff...", STAGE_ERASING),
    ("Writing at 0x00010000 [====>] 18.4%", STAGE_WRITING),
    ("Compressed 949168 bytes to 601234...", STAGE_WRITING),
    ("Hash of data verified.", STAGE_VERIFYING),
    ("Hard resetting via RTS pin...", STAGE_RESTARTING),
])
def test_esptool_lines_map_to_stages(line, stage):
    assert classify_line(line) == stage


def test_unrecognised_lines_claim_no_stage():
    assert classify_line("esptool v5.3.1") is None
    assert classify_line("") is None


# ── The stage model ────────────────────────────────────────────

def test_only_writing_measures_progress():
    """Every other phase reports no number, because it has none to report."""
    measured = [s for s in ALL_STAGES if stage_measures_progress(s)]
    assert measured == [STAGE_WRITING]
    assert MEASURED_STAGES == (STAGE_WRITING,)


def test_overall_percent_weights_by_plan_bytes():
    assert overall_write_percent(0, 1000) == 0.0
    assert overall_write_percent(250, 1000) == 25.0
    assert overall_write_percent(1000, 1000) == 100.0
    # Never past the end, never behind the start.
    assert overall_write_percent(1200, 1000) == 100.0
    assert overall_write_percent(-5, 1000) == 0.0
    assert overall_write_percent(5, 0) is None


# ── No fabricated constants (§18) ──────────────────────────────

def test_no_hardcoded_intermediate_percentage_survives_in_the_flash_module():
    """The old worker set progress to 20 the moment the erase returned.

    That number described nothing: the erase is not 20% of the job, and no
    measurement produced it. A source check is the right shape of test here —
    the defect is a literal in the code, and it reappears by someone typing
    one, not by a behaviour changing.
    """
    flash_dir = REPO_ROOT / "hub" / "nodegarden" / "flash"
    assignment = re.compile(
        r"""(progress|percent)\w*\s*[=:]\s*(?!0\b|None|100\b)\d+""",
        re.IGNORECASE)

    offenders = []
    for source in flash_dir.rglob("*.py"):
        for number, line in enumerate(source.read_text().splitlines(), 1):
            code = line.split("#", 1)[0]
            if assignment.search(code):
                offenders.append(f"{source.name}:{number}: {line.strip()}")

    assert not offenders, (
        "a progress value must come from a measurement, never from a "
        "constant:\n" + "\n".join(offenders))


def test_completed_is_the_only_place_a_hundred_percent_is_asserted():
    """100% is a terminal fact, not the end of an interpolation."""
    from nodegarden.flash.session import FlashSession

    session = FlashSession(
        session_id="fs_x", port="/dev/ttyUSB0",
        board_profile_id="bp_devkit30", firmware_target="esp32")
    session.total_bytes = 1000

    session.set_stage(STAGE_VERIFYING)
    assert session.progress_percent is None
    session.set_stage(STAGE_RESTARTING)
    assert session.progress_percent is None

    session.finish_ok()
    assert session.stage == STAGE_COMPLETED
    assert session.progress_percent == 100.0


# ── The esptool logger override (§16) ──────────────────────────
#
# Real hardware caught what the fake-runner tests could not: the runner never
# imports esptool, so nothing exercised the one interface it depends on.
#
# esptool's set_logger does `self.__class__ = new_logger.__class__` on its own
# singleton. That has two consequences the first implementation got wrong, and
# both fail *silently or late* rather than at import:
#
#   1. CPython refuses the assignment unless the layouts match. Mixing a plain
#      base with TemplateLogger raises "object layout differs".
#   2. EsptoolLogger.__new__ is a singleton keyed on a ClassVar, so a subclass
#      that does not shadow it gets handed the existing instance back — and
#      the override then does nothing at all, with no error.
#
# These are skipped where esptool is absent (a dev checkout); they run in the
# container image, which is where flashing actually happens.

try:
    from esptool import logger as esptool_logger
except ImportError:  # a dev checkout without esptool
    esptool_logger = None

requires_esptool = pytest.mark.skipif(
    esptool_logger is None,
    reason="esptool ships in the hub image, not in the dev venv")


@requires_esptool


def test_the_runner_logger_can_actually_be_installed():
    """The exact call the runner makes, against the real esptool."""
    from nodegarden.flash import esptool_runner

    logger_class = esptool_runner._make_logger_class()
    esptool_logger.log.set_logger(logger_class())

    assert type(esptool_logger.log) is logger_class, (
        "set_logger must actually swap the singleton's class — a subclass "
        "that does not shadow EsptoolLogger.instance silently does nothing")


@requires_esptool
def test_progress_reaches_the_runner_through_the_real_logger():
    """esptool's own progress_bar call must produce a progress event."""
    from nodegarden.flash import esptool_runner

    events = []
    original_emit = esptool_runner.emit
    esptool_runner.emit = lambda **event: events.append(event)
    try:
        state = esptool_runner._State([
            {"role": "application", "offset": 0x10000, "size": 1000, "path": "x"},
        ])
        esptool_runner.install_logger(state)
        esptool_logger.log.progress_bar(
            cur_iter=500, total_iters=1000,
            prefix="Writing at 0x00010000 ", suffix=" 500/1000 bytes...")
        esptool_logger.log.print("Chip is ESP32-D0WD-V3")
    finally:
        esptool_runner.emit = original_emit
        esptool_logger.log.set_logger(esptool_logger.EsptoolLogger())

    progress = [e for e in events if e.get("event") == "progress"]
    assert progress, "esptool's progress_bar must produce a progress event"
    assert progress[-1]["written_bytes"] == 500
    assert progress[-1]["total_bytes"] == 1000

    logs = [e for e in events if e.get("event") == "log"]
    assert any("ESP32-D0WD-V3" in e["text"] for e in logs), (
        "esptool's console output must reach the technical log")


@requires_esptool
def test_a_logger_that_cannot_be_installed_is_not_fatal(monkeypatch):
    """A flash with coarse progress beats no flash."""
    from nodegarden.flash import esptool_runner

    def refuse(_instance):
        raise TypeError("object layout differs from 'EsptoolLogger'")

    monkeypatch.setattr(esptool_logger.log, "set_logger", refuse)
    state = esptool_runner._State(
        [{"role": "application", "offset": 0x10000, "size": 10, "path": "x"}])

    assert esptool_runner.install_logger(state) is False


# ── Progress attribution across plan files (real-hardware regression) ──

def test_progress_climbs_across_the_whole_plan():
    """The bar must not hit 100% while the flash is barely started.

    This is the exact trace real hardware produced. The last tick of each
    small file reports `base + bytes_written`, which for boot_app0 is
    0xe000 + 8192 = 0x10000 — precisely where the application begins.
    Attributing ticks by that address put the flash at 100% before the
    application had sent a byte, and the monotonic guard then swallowed every
    real update for the following fourteen seconds.
    """
    from nodegarden.flash import esptool_runner

    steps = [
        {"role": "bootloader", "offset": 0x1000, "size": 17536, "path": "x"},
        {"role": "partition_table", "offset": 0x8000, "size": 3072, "path": "x"},
        {"role": "nvs", "offset": 0x9000, "size": 20480, "path": "x"},
        {"role": "ota_data_initial", "offset": 0xE000, "size": 8192, "path": "x"},
        {"role": "application", "offset": 0x10000, "size": 949152, "path": "x"},
    ]

    # (cur, total, prefix) exactly as esptool 5.3.1 reported them.
    trace = [
        (0, 12202, "Writing at 0x00001000 "),
        (12202, 12202, "Writing at 0x00005480 "),
        (0, 146, "Writing at 0x00008000 "),
        (146, 146, "Writing at 0x00008c00 "),
        (0, 43, "Writing at 0x00009000 "),
        (43, 43, "Writing at 0x0000e000 "),
        (0, 47, "Writing at 0x0000e000 "),
        # The boundary tick that broke it: boot_app0's end == the app's start.
        (47, 47, "Writing at 0x00010000 "),
        (0, 598450, "Writing at 0x00010000 "),
        (16384, 598450, "Writing at 0x0001bf2d "),
        (32768, 598450, "Writing at 0x00026d7c "),
        (49152, 598450, "Writing at 0x0003305f "),
        (299225, 598450, "Writing at 0x0007c000 "),
        (598450, 598450, "Writing at 0x000f7ba0 "),
    ]

    events = []
    original = esptool_runner.emit
    esptool_runner.emit = lambda **event: events.append(event)
    try:
        state = esptool_runner._State(steps)
        for cur, total, prefix in trace:
            state.on_progress(cur, total, prefix)
    finally:
        esptool_runner.emit = original

    percents = [
        round(e["written_bytes"] / e["total_bytes"] * 100, 1) for e in events
    ]

    assert percents == sorted(percents), "progress must only move forward"

    # The four small files are ~4.9% of the plan between them. Nothing may
    # claim to be finished until the application actually is.
    before_application = [p for p in percents if p < 99]
    assert max(before_application) < 99
    assert percents[-1] == 100.0

    # And the application must produce a real climb, not one jump.
    mid = [p for p in percents if 5 < p < 99]
    assert len(mid) >= 3, (
        f"expected the application write to report intermediate progress, "
        f"got {percents}")


def test_the_boundary_tick_alone_does_not_finish_the_plan():
    """Narrowest statement of the defect."""
    from nodegarden.flash import esptool_runner

    steps = [
        {"role": "ota_data_initial", "offset": 0xE000, "size": 8192, "path": "x"},
        {"role": "application", "offset": 0x10000, "size": 949152, "path": "x"},
    ]
    events = []
    original = esptool_runner.emit
    esptool_runner.emit = lambda **event: events.append(event)
    try:
        state = esptool_runner._State(steps)
        state.on_progress(0, 47, "Writing at 0x0000e000 ")
        state.on_progress(47, 47, "Writing at 0x00010000 ")
    finally:
        esptool_runner.emit = original

    final = events[-1]
    percent = final["written_bytes"] / final["total_bytes"] * 100
    assert percent < 5, (
        f"boot_app0 finishing must not report {percent:.0f}% of the plan")
