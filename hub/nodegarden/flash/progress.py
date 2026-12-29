"""Flash stages, and reading real progress out of esptool.

STATE FIRST
-----------
A flash is a sequence of named phases, most of which have no measurable
progress at all. Connecting to a board either works or does not; erasing a chip
reports nothing until it finishes. The old UI stretched a single 0-100% bar
over the whole job and jumped it to 20% the moment the erase returned, which
made a number up for phases that had none.

So progress here is a *stage*, and a percentage only exists during the one
phase that genuinely measures itself:

    preparing    staging artifacts             no percentage
    connecting   handshake with the board      no percentage
    erasing      full chip erase               no percentage
    writing      bytes going onto the chip     REAL percentage
    verifying    reading back the checksums    no percentage
    restarting   resetting into the new app    no percentage
    completed    terminal, success
    failed       terminal, failure

`progress_percent` is None for every stage except writing. Nothing interpolates
and nothing guesses; a stage with no measurement is shown as active without a
number.

WHERE THE PERCENTAGE COMES FROM
-------------------------------
esptool 5 exposes a logger interface (`TemplateLogger`) whose `progress_bar`
hook receives the byte counters as *arguments*. The runner subclasses it, so
the primary path reads structured numbers and parses no text at all.

The text parsers below exist for the diagnostics stream that flows alongside —
they classify esptool's human lines into stages and recover a percentage if a
build ever reports one without the structured hook. They understand both the
esptool 5 bar

    Writing at 0x00010000 [=====>    ]  35.2%  123/456 bytes...

and the esptool 4 form

    Writing at 0x00010000... (35 %)

which is the cheap version-fallback: one extra branch, covered by tests.

Note that the *address* esptool prints alongside a bar is deliberately not
used to decide which file is being written. It reads `base + bytes_written`,
so on a file's last tick it equals the start of the next region — see
_State.on_progress in esptool_runner.py for what that cost.
"""

from __future__ import annotations

import re

# ── Stages ─────────────────────────────────────────────────────

STAGE_PREPARING = "preparing"
STAGE_CONNECTING = "connecting"
STAGE_ERASING = "erasing"
STAGE_WRITING = "writing"
STAGE_VERIFYING = "verifying"
STAGE_RESTARTING = "restarting"
STAGE_COMPLETED = "completed"
STAGE_FAILED = "failed"

# Ordered, so a consumer can render a checklist and so the worker can tell how
# far it got. Terminal states are deliberately outside this sequence.
STAGE_SEQUENCE = (
    STAGE_PREPARING,
    STAGE_CONNECTING,
    STAGE_ERASING,
    STAGE_WRITING,
    STAGE_VERIFYING,
    STAGE_RESTARTING,
)

TERMINAL_STAGES = (STAGE_COMPLETED, STAGE_FAILED)
ALL_STAGES = STAGE_SEQUENCE + TERMINAL_STAGES

# The single stage that owns a real number. Anything else reporting a
# percentage is fabricating one.
MEASURED_STAGES = (STAGE_WRITING,)


def stage_measures_progress(stage: str) -> bool:
    return stage in MEASURED_STAGES


# ── Text parsing ───────────────────────────────────────────────

# esptool 5: "[=====>    ]  35.2%"  (bar, then percent with one decimal)
_V5_PERCENT = re.compile(r"\[[=>\s]*\]\s*(\d+(?:\.\d+)?)\s*%")
# esptool 4: "(35 %)"
_V4_PERCENT = re.compile(r"\((\d+)\s*%\)")



def parse_percent(line: str) -> float | None:
    """Recover a write percentage from one line of esptool output.

    Tries the esptool 5 bar first, then the esptool 4 parenthesised form.
    Returns None for a line that carries no percentage — which is most of
    them, and is not an error.
    """
    if not line:
        return None
    match = _V5_PERCENT.search(line)
    if match is None:
        match = _V4_PERCENT.search(line)
    if match is None:
        return None
    try:
        value = float(match.group(1))
    except ValueError:  # pragma: no cover — the pattern only matches numbers
        return None
    return max(0.0, min(100.0, value))


# Wording esptool controls, mapped to the stage it means. Ordered: the first
# match wins, so more specific phrases come first.
_STAGE_MARKERS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"hash of data verified|verifying", re.I), STAGE_VERIFYING),
    (re.compile(r"hard resetting|resetting via|staying in bootloader", re.I),
     STAGE_RESTARTING),
    (re.compile(r"writing at|compressed \d+ bytes", re.I), STAGE_WRITING),
    (re.compile(r"erasing flash|flash will be erased|chip erase", re.I),
     STAGE_ERASING),
    (re.compile(r"connecting|detecting chip type|chip is |uploading stub",
                re.I), STAGE_CONNECTING),
)


def classify_line(line: str) -> str | None:
    """Which stage one line of esptool output belongs to, if it says.

    Used to keep the stage honest when the structured hook is unavailable.
    Returns None for lines that carry no stage evidence.
    """
    if not line:
        return None
    for pattern, stage in _STAGE_MARKERS:
        if pattern.search(line):
            return stage
    return None


def overall_write_percent(
    written_bytes: int, total_bytes: int,
) -> float | None:
    """Bytes of the plan written, as a percentage of the whole plan.

    A per-file percentage would restart at zero five times over — real, but
    useless and alarming. Weighting by the plan's own step sizes gives one
    number that only ever moves forward, and it is still a measurement rather
    than an interpolation: both operands are counted bytes.
    """
    if total_bytes <= 0:
        return None
    ratio = written_bytes / total_bytes
    return round(max(0.0, min(1.0, ratio)) * 100.0, 1)
