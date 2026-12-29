"""Runs one flash and reports what is happening, as structured events.

    python -m nodegarden.flash.esptool_runner <job.json>

WHY A SEPARATE PROCESS
----------------------
esptool talks to a serial port, blocks for minutes, and can wedge on bad
hardware. None of that belongs inside the hub's own process: a wedged flash
must be killable without taking the API down with it, and a crash inside a
vendor library must not be able to end the hub.

So the flash runs out of process — and because it does, it can be replaced in
tests by a script that prints a scripted event stream. The worker on the other
side has no idea whether it is talking to esptool or to a fixture, which is
what makes the worker itself testable (see flash/executor.py).

WHY NOT JUST PARSE THE CLI OUTPUT
---------------------------------
esptool 5 exposes `TemplateLogger`, a documented interface whose `progress_bar`
hook is handed the byte counters as arguments. Subclassing it gives exact
numbers with no screen-scraping, and lets this module drive the phases itself —
`detect_chip`, `erase_flash`, `write_flash`, `reset_chip` are separate calls, so
the stage boundaries reported here are the real ones rather than guesses at
what a log line implied.

THE EVENT STREAM
----------------
One JSON object per line on stdout, flushed as it happens:

    {"event": "stage",    "stage": "connecting"}
    {"event": "chip",     "chip": "ESP32", "mac": "aa:bb:cc:dd:ee:ff"}
    {"event": "progress", "written_bytes": 123456, "total_bytes": 987654}
    {"event": "log",      "level": "info", "text": "..."}
    {"event": "result",   "ok": true}
    {"event": "result",   "ok": false, "stage": "writing", "error": "..."}

Exactly one `result` event is emitted, always, and it is always last.

SECRETS
-------
The job file names staged artifact paths with each one's size and SHA-256;
the NVS image among them holds live WiFi and MQTT credentials. The runner
reads every staged file once, holds it against the job before the board is
contacted, and hands esptool those verified bytes (issue #48, R4c F1).
Nothing here puts artifact *content* into a log, and the job file is written
and removed by the caller inside a 0700 directory.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import traceback

# Stage names are shared with the rest of the flash module rather than
# restated, so the runner and the worker cannot drift apart.
from .errors import TARGET_IDENTITY_FAILED
from .node_identity import matches_reinstall, valid_target
from .progress import (
    STAGE_CONNECTING,
    STAGE_ERASING,
    STAGE_PREPARING,
    STAGE_RESTARTING,
    STAGE_VERIFYING,
    STAGE_WRITING,
)

# Bytes of a log line we are willing to forward. esptool is not chatty, but a
# runaway device can emit garbage and the parent bounds its buffer anyway.
_MAX_LOG_LINE = 400


def emit(**event) -> None:
    """Write one event. Line-buffered and flushed so the parent sees it live."""
    sys.stdout.write(json.dumps(event, separators=(",", ":")) + "\n")
    sys.stdout.flush()


# The progress tracker the installed logger reports through.
#
# Module-level rather than an instance attribute, and that is not a shortcut:
# esptool's set_logger swaps the *class* of its own singleton
# (`self.__class__ = new_logger.__class__`) and keeps its own instance dict, so
# anything stored on the object handed to it is discarded. State has to live
# somewhere the swapped-in methods can still reach.
_state: "_State | None" = None


def _make_logger_class():
    """Build the logger class esptool will adopt.

    Two things about esptool's logger machinery decide the shape of this, and
    both were found the hard way on real hardware:

    1. `set_logger` does `self.__class__ = new_logger.__class__`, and CPython
       refuses that assignment unless the layouts match. A class mixing a
       plain base with TemplateLogger raises "object layout differs from
       EsptoolLogger". Subclassing EsptoolLogger is what makes it legal.

    2. `EsptoolLogger.__new__` is a singleton keyed on a ClassVar. Without
       shadowing it, `NodeGardenEventLogger()` hands back the *existing*
       EsptoolLogger instance, `set_logger` assigns the class it already had,
       and the override silently does nothing at all — no error, no events,
       just esptool's normal output and a progress bar that never moves.

    Built lazily inside a function because esptool may not be importable.
    """
    from typing import ClassVar

    from esptool.logger import EsptoolLogger

    class NodeGardenEventLogger(EsptoolLogger):
        # Shadowing the singleton slot: see (2) above.
        instance: ClassVar = None

        def print(self, *args, **kwargs):
            text = "".join(str(a) for a in args).strip()
            if text:
                _forward("info", text)

        def note(self, message: str):
            _forward("info", str(message))

        def warning(self, message: str):
            _forward("warning", str(message))

        def error(self, message: str):
            _forward("error", str(message))

        def stage(self, finish: bool = False):
            # esptool's collapsible-output grouping. Not a flash phase, and
            # conflating the two would report stages this runner never entered.
            return

        def progress_bar(self, cur_iter, total_iters, prefix="", suffix="",
                         bar_length=30):
            if _state is not None:
                _state.on_progress(int(cur_iter), int(total_iters), str(prefix))

        def set_verbosity(self, verbosity: str):
            return

    return NodeGardenEventLogger


def _forward(level: str, text: str) -> None:
    # Carriage returns are how esptool overwrites a bar in place; they would
    # turn one log entry into an unreadable smear.
    cleaned = text.replace("\r", " ").strip()
    if not cleaned:
        return
    emit(event="log", level=level, text=cleaned[:_MAX_LOG_LINE])


class _State:
    """Tracks which plan step is being written, to report one moving number."""

    def __init__(self, steps: list[dict]):
        # Ordered exactly as they are handed to esptool.
        self._steps = steps
        self._total = sum(int(s["size"]) for s in steps) or 1
        self._index = 0
        self._seen_progress = False
        self._completed_before = 0
        self._last_emitted = -1.0

    @property
    def total_bytes(self) -> int:
        return self._total

    def on_progress(self, cur: int, total: int, prefix: str) -> None:
        """One progress tick from esptool, for the file it is currently on.

        esptool counts per file and restarts at zero for the next one, so a
        `cur == 0` marks a file boundary. It writes the files in the order
        they were handed to it — this plan's order — which makes counting
        those resets an exact identification.

        It deliberately does NOT use the address in the prefix, which reads
        `base + bytes_written` and is an *exclusive* end boundary on the last
        tick of each file. Real hardware showed what that costs: the final
        tick of the otadata step (0xe000 + 8192) reports 0x10000, which is exactly
        where the application begins. Attributing it to the application at
        fraction 1.0 declared the whole plan written, and the monotonic guard
        then suppressed every genuine update for the next fourteen seconds —
        a bar that hit 100% and sat there while the flash was barely started.
        """
        from .progress import overall_write_percent

        if cur == 0 and self._seen_progress:
            self._index = min(self._index + 1, len(self._steps) - 1)

        self._seen_progress = True
        self._completed_before = sum(
            int(s["size"]) for s in self._steps[:self._index]
        )

        step_size = int(self._steps[self._index]["size"]) if self._steps else 0
        fraction = (cur / total) if total > 0 else 0.0
        written = self._completed_before + int(step_size * min(fraction, 1.0))
        written = max(0, min(written, self._total))

        percent = overall_write_percent(written, self._total)
        # Emitting on every 1 KB block would flood the pipe for no visible
        # benefit; 0.1% is finer than anything a person can read.
        if percent is not None and percent <= self._last_emitted:
            return
        self._last_emitted = percent if percent is not None else -1.0
        emit(event="progress", written_bytes=written, total_bytes=self._total)


def install_logger(state: "_State") -> bool:
    """Route esptool's output into the event stream.

    Returns False when this esptool has no logger interface (pre-5) or the
    override cannot be installed, in which case esptool still prints normally
    and the parent classifies the text instead. Never fatal: a flash with a
    coarse progress report is far better than no flash.
    """
    global _state
    _state = state
    try:
        from esptool.logger import log
    except ImportError:
        return False

    try:
        log.set_logger(_make_logger_class()())
    except (TypeError, AttributeError) as exc:
        emit(event="log", level="warning",
             text=f"detailed progress unavailable: {exc}")
        return False
    return True


def verified_images(steps: list[dict]) -> tuple[list[tuple[int, bytes]] | None, str]:
    """The bytes to write, read once and held against the job (R4c F1).

    Every staged file must be exactly the job's ``size`` and match its
    ``sha256``; anything missing, short, long or altered refuses the whole
    flash, before the board is contacted. The returned bytes are the ones
    esptool writes: no file is opened again after this check.
    """
    images = []
    for s in steps:
        role = s.get("role", "?")
        try:
            with open(s["path"], "rb") as handle:
                data = handle.read()
        except (OSError, KeyError):
            return None, f"the staged {role} artifact cannot be read"
        if len(data) != int(s.get("size", -1)):
            return None, f"the staged {role} artifact is {len(data)} bytes, the plan says {s.get('size')}"
        if hashlib.sha256(data).hexdigest() != s.get("sha256"):
            return None, f"the staged {role} artifact does not match its checksum"
        images.append((int(s["offset"]), data))
    return images, ""


def run(job: dict) -> int:
    """Execute one flash job. Returns a process exit code."""
    steps = job["steps"]
    state = _State(steps)

    emit(event="stage", stage=STAGE_PREPARING)

    # The final check before anything destructive: the device is not even
    # contacted when a staged artifact is not the plan's.
    images, problem = verified_images(steps)
    if images is None:
        emit(event="result", ok=False, stage=STAGE_PREPARING, code="artifact_integrity_failed",
             error=f"Refusing to flash: {problem}. Nothing was erased.", erase_completed=False)
        return 4

    # The worker always supplies an explicit intent, even for first installs.
    # Missing or contradictory job fields must never downgrade a repair.
    intent, target = job.get("intent"), job.get("expect_node_id")
    if not valid_target(intent, target):
        emit(event="result", ok=False, stage=STAGE_PREPARING,
             code=TARGET_IDENTITY_FAILED, error=TARGET_IDENTITY_FAILED, erase_completed=False)
        return 5

    try:
        from esptool.cmds import (
            attach_flash,
            detect_chip,
            erase_flash,
            reset_chip,
            run_stub,
            write_flash,
        )
    except ImportError as exc:
        emit(event="result", ok=False, stage=STAGE_PREPARING,
             error=f"esptool is not installed on this hub: {exc}",
             code="flash_tool_unavailable")
        return 2

    install_logger(state)

    stage = STAGE_PREPARING
    esp = None
    erase_completed = False
    try:
        # ── Connect ───────────────────────────────────────────
        stage = STAGE_CONNECTING
        emit(event="stage", stage=stage)
        # Sync at the ROM baud, then raise it — exactly what esptool's own CLI
        # does (`initial_baud = min(ESP_ROM_BAUD, baud)`). Handing the flash
        # baud straight to detect_chip makes the ROM bootloader handshake
        # negotiate at a rate it may not manage; on real hardware that showed
        # up as "No serial data received" against a board esptool could
        # otherwise talk to perfectly.
        from esptool.loader import ESPLoader

        flash_baud = int(job.get("baud") or 460800)
        initial_baud = min(ESPLoader.ESP_ROM_BAUD, flash_baud)
        esp = detect_chip(
            port=job["port"],
            baud=initial_baud,
            connect_attempts=int(job.get("connect_attempts") or 7),
        )

        chip_name = getattr(esp, "CHIP_NAME", None)
        mac = None
        try:
            raw_mac = esp.read_mac()
            if (isinstance(raw_mac, (tuple, list, bytes, bytearray)) and len(raw_mac) == 6
                    and all(type(b) is int and 0 <= b <= 255 for b in raw_mac)):
                mac = ":".join(f"{b:02x}" for b in raw_mac)
        except Exception:
            # First installs can still proceed. A reinstall fails closed below.
            mac = None
        emit(event="chip", chip=chip_name, mac=mac)

        # The board in hand must be the family the plan was built for. Writing
        # an ESP32 bundle to an ESP32-S3 produces a brick, so this is checked
        # while the chip is still intact — before the erase, not after.
        expected = re.sub(r"[ _-]", "", (job.get("expect_chip") or "").lower())
        actual = re.sub(r"[ _-]", "", (chip_name or "").lower())
        # As on Web Serial, distinguish ESP32-S3/C3 from classic ESP32
        # revisions (e.g. ESP32-D0WD-V3) despite their shared prefix.
        if expected and actual and (not actual.startswith(expected)
                                    or re.match(r"[schp]\d", actual[len(expected):])):
            emit(event="result", ok=False, stage=stage, code="chip_mismatch",
                 error=(f"Connected chip is {chip_name}, but the selected "
                        f"board needs {job.get('expect_chip')}."))
            return 3

        if intent == "reinstall" and not matches_reinstall(target, mac):
            emit(event="result", ok=False, stage=stage, code=TARGET_IDENTITY_FAILED,
                 error=TARGET_IDENTITY_FAILED, erase_completed=False)
            return 5

        # The stub flasher, before anything else touches the flash. The ESP32
        # ROM loader cannot erase the whole chip at all —
        # "NotImplementedInROMError: ESP32 ROM does not support function
        # erase_flash" — and a factory flash starts with exactly that. It also
        # makes writing far faster. This mirrors step 4 of esptool's own CLI,
        # which runs the stub before changing baud for the same reason.
        try:
            esp = run_stub(esp)
        except Exception as exc:  # noqa: BLE001 — vendor-specific
            # Some chips and secure-download modes legitimately refuse. Say so
            # rather than failing here; the erase will report the real limit.
            emit(event="log", level="warning",
                 text=f"stub flasher unavailable: {exc}")

        attach_flash(esp)

        # Faster writing, but never at the cost of the flash: a loader that
        # cannot change rate keeps the one that already worked.
        if flash_baud > initial_baud:
            try:
                esp.change_baud(flash_baud)
            except Exception as exc:  # noqa: BLE001 — vendor-specific
                emit(event="log", level="info",
                     text=f"keeping {initial_baud} baud: {exc}")

        # ── Erase ─────────────────────────────────────────────
        if job.get("erase_before_write"):
            stage = STAGE_ERASING
            emit(event="stage", stage=stage)
            erase_flash(esp)
            erase_completed = True
            emit(event="erased")

        # ── Write ─────────────────────────────────────────────
        stage = STAGE_WRITING
        emit(event="stage", stage=stage)
        addr_data = images  # the verified bytes themselves (esptool 5 accepts bytes)
        # esptool verifies each image's checksum as part of write_flash, so
        # verifying is reported around the same call rather than pretending to
        # be a separate round trip the tool does not make.
        write_flash(
            esp,
            addr_data,
            flash_freq=job.get("flash_freq") or "keep",
            flash_mode=job.get("flash_mode") or "keep",
            flash_size=job.get("flash_size") or "keep",
        )
        emit(event="progress", written_bytes=state.total_bytes,
             total_bytes=state.total_bytes)

        stage = STAGE_VERIFYING
        emit(event="stage", stage=stage)

        # ── Restart ───────────────────────────────────────────
        stage = STAGE_RESTARTING
        emit(event="stage", stage=stage)
        reset_chip(esp, "hard-reset")

        emit(event="result", ok=True, erase_completed=erase_completed)
        return 0

    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}".strip()
        emit(event="log", level="error", text=detail[:_MAX_LOG_LINE])
        emit(event="result", ok=False, stage=stage, error=detail,
             erase_completed=erase_completed,
             traceback=traceback.format_exc()[-2000:])
        return 1
    finally:
        if esp is not None:
            try:
                esp._port.close()
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 1:
        emit(event="result", ok=False, stage=STAGE_PREPARING,
             error="usage: esptool_runner <job.json>")
        return 64
    try:
        with open(args[0], "r", encoding="utf-8") as handle:
            job = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        emit(event="result", ok=False, stage=STAGE_PREPARING,
             error=f"unreadable job file: {exc}")
        return 65
    return run(job)


if __name__ == "__main__":  # pragma: no cover — process entry point
    sys.exit(main())
