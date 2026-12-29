"""What went wrong with a flash, in product terms.

A flash fails for a handful of genuinely different reasons, and the difference
matters to the person holding the board: a node that could not be reached is
still a working node, a node whose erase succeeded but whose write failed is
not. Raw tool output cannot make that distinction, and a raw Python traceback
makes it worse — `CalledProcessError(2, ['python', '-m', 'esptool', ...])` tells
a grower nothing and reads like their fault.

So each failure carries three things:

    code            a stable machine identity
    message         what happened, in the user's terms
    next_action     what to do about it

plus, separately, the technical log — kept for the "Technical details"
disclosure, never used as the primary copy.

STAGE AWARENESS
---------------
Two of these codes depend on how far the flash got, not on what the tool
printed. A write that fails after a completed erase leaves a node that will not
boot until it is flashed again, and the copy has to say so. classify_failure()
takes the stage precisely so that distinction comes from what actually
happened rather than from string matching.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .progress import (
    STAGE_CONNECTING,
    STAGE_ERASING,
    STAGE_PREPARING,
    STAGE_RESTARTING,
    STAGE_VERIFYING,
    STAGE_WRITING,
)

# ── Error codes ────────────────────────────────────────────────

USB_NOT_FOUND = "usb_not_found"
USB_BUSY = "usb_busy"
USB_PERMISSION = "usb_permission"
USB_DISCONNECTED = "usb_disconnected"
CONNECT_FAILED = "connect_failed"
ERASE_FAILED = "erase_failed"
WRITE_FAILED = "write_failed"
VERIFY_FAILED = "verify_failed"
FLASH_TIMEOUT = "flash_timeout"
CHIP_MISMATCH = "chip_mismatch"
TARGET_IDENTITY_FAILED = "target_identity_failed"
ARTIFACT_INVALID = "artifact_invalid"
ARTIFACT_TOO_LARGE = "artifact_too_large"
ARTIFACT_INTEGRITY_FAILED = "artifact_integrity_failed"
FLASH_TOOL_UNAVAILABLE = "flash_tool_unavailable"
INTERNAL_ERROR = "internal_error"


@dataclass(frozen=True)
class FlashFailure:
    """A classified flash failure, ready to show someone."""

    code: str
    message: str
    next_action: str
    # True once the chip has definitely been erased, so the node will not boot
    # until a flash succeeds. Drives the strongest warning in the UI.
    node_needs_reflash: bool = False

    def public(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "next_action": self.next_action,
            "node_needs_reflash": self.node_needs_reflash,
        }


# ── Copy ───────────────────────────────────────────────────────
#
# One entry per code. Written for someone setting up a garden, not for someone
# reading a stack trace: name the physical thing to check, and give exactly one
# next step.

_COPY: dict[str, tuple[str, str]] = {
    USB_NOT_FOUND: (
        "The USB port is no longer available on this hub.",
        "Reconnect the Node's USB cable, then refresh the port list and try "
        "again.",
    ),
    USB_BUSY: (
        "Another program on this hub is using that USB port.",
        "Close any serial monitor or upload tool using the port, then try "
        "again.",
    ),
    USB_PERMISSION: (
        "NodeGarden is not allowed to use that USB port.",
        "The hub needs permission to access the USB device. Check that the "
        "hub container has access to the serial port, then try again.",
    ),
    USB_DISCONNECTED: (
        "The Node was disconnected during the flash.",
        "Reconnect the USB cable and flash again.",
    ),
    CONNECT_FAILED: (
        "NodeGarden could not talk to the Node.",
        "Make sure the Node is connected and in flashing mode, then try "
        "again. On boards without auto-reset, hold BOOT while the flash "
        "starts.",
    ),
    ERASE_FAILED: (
        "The Node's flash memory could not be erased.",
        "Try again. The Node still has its previous firmware and should keep "
        "working in the meantime.",
    ),
    WRITE_FAILED: (
        "The firmware could not be written to the Node.",
        "Flash the Node again. It will not start up until a flash finishes "
        "successfully.",
    ),
    VERIFY_FAILED: (
        "The firmware was written but did not read back correctly.",
        "Flash the Node again — the firmware on it right now cannot be "
        "trusted. If this repeats, try a different USB cable or port.",
    ),
    FLASH_TIMEOUT: (
        "The flash took too long and was stopped.",
        "Check the USB cable and try again. A different cable or port often "
        "helps.",
    ),
    CHIP_MISMATCH: (
        "The connected board is a different kind of chip than the selected "
        "board uses.",
        "Pick the board that matches your hardware, or connect the board you "
        "meant to flash.",
    ),
    ARTIFACT_INVALID: (
        "The firmware stored on this hub cannot be flashed.",
        "On the Firmware page, choose Upload firmware next to the search "
        "field and select a valid file, or reinstall NodeGarden.",
    ),
    ARTIFACT_TOO_LARGE: (
        "The firmware stored on this hub is too large for this board.",
        "On the Firmware page, choose Upload firmware next to the search "
        "field and select a build made for this board.",
    ),
    ARTIFACT_INTEGRITY_FAILED: (
        "The firmware stored on this hub failed its integrity check.",
        "Nothing was written to your Node. On the Firmware page, choose "
        "Upload firmware next to the search field and upload the file again.",
    ),
    FLASH_TOOL_UNAVAILABLE: (
        "This hub cannot run the flashing tool.",
        "This is a hub installation problem. Flashing needs the esptool "
        "package, which ships with the NodeGarden hub image.",
    ),
    INTERNAL_ERROR: (
        "The flash stopped unexpectedly.",
        "Try again. If it keeps happening, open Technical details and include "
        "them in a bug report.",
    ),
}


# ── Classification ─────────────────────────────────────────────
#
# Patterns are matched against esptool's own diagnostics. Each is anchored on
# wording esptool controls, and every one of them falls back to a stage-derived
# code, so a reworded message degrades to "the write failed" rather than to a
# raw exception.

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"could not open port|permission denied", re.I), USB_PERMISSION),
    (re.compile(r"port is busy|resource (temporarily )?unavailable|device or "
                r"resource busy", re.I), USB_BUSY),
    (re.compile(r"no such file or directory|could not find|does not exist",
                re.I), USB_NOT_FOUND),
    (re.compile(r"device (was )?disconnected|readiness to read but returned no "
                r"data|device reports readiness", re.I), USB_DISCONNECTED),
    (re.compile(r"failed to connect|no serial data received|wrong boot mode|"
                r"invalid head of packet|connecting\.\.\.\.\.", re.I),
     CONNECT_FAILED),
    (re.compile(r"erase.{0,20}fail|failed to erase", re.I), ERASE_FAILED),
    (re.compile(r"hash of data verified|verification failed|md5 of file does "
                r"not match|does not match the checksum", re.I), VERIFY_FAILED),
    (re.compile(r"timed out|timeout", re.I), FLASH_TIMEOUT),
    (re.compile(r"write.{0,20}fail|failed to write|compressed data error",
                re.I), WRITE_FAILED),
)

# Which code a failure gets when nothing more specific matched, based purely
# on how far the flash actually got.
_STAGE_DEFAULT = {
    STAGE_PREPARING: ARTIFACT_INVALID,
    STAGE_CONNECTING: CONNECT_FAILED,
    STAGE_ERASING: ERASE_FAILED,
    STAGE_WRITING: WRITE_FAILED,
    STAGE_VERIFYING: VERIFY_FAILED,
    STAGE_RESTARTING: WRITE_FAILED,
}

# Stages after which the chip has definitely been erased.
_POST_ERASE_STAGES = (STAGE_WRITING, STAGE_VERIFYING, STAGE_RESTARTING)


def failure(code: str, *, node_needs_reflash: bool = False) -> FlashFailure:
    """Build a failure from a known code."""
    message, next_action = _COPY.get(code, _COPY[INTERNAL_ERROR])
    return FlashFailure(
        code=code,
        message=message,
        next_action=next_action,
        node_needs_reflash=node_needs_reflash,
    )


def classify_failure(
    stage: str,
    diagnostics: str = "",
    *,
    erase_completed: bool = False,
    timed_out: bool = False,
) -> FlashFailure:
    """Turn "the flash stopped here, saying this" into something showable.

    `stage` is where the worker actually was; `diagnostics` is esptool's own
    output. The stage decides the fallback and whether the node is now
    unbootable — both are facts the worker observed, not guesses from text.
    """
    if timed_out:
        code = FLASH_TIMEOUT
    else:
        code = None
        for pattern, candidate in _PATTERNS:
            if pattern.search(diagnostics or ""):
                code = candidate
                break
        if code is None:
            code = _STAGE_DEFAULT.get(stage, INTERNAL_ERROR)

    # A verify-shaped message before the write even started is not a verify
    # failure; trust the stage over the wording.
    if code == VERIFY_FAILED and stage in (STAGE_PREPARING, STAGE_CONNECTING):
        code = _STAGE_DEFAULT.get(stage, INTERNAL_ERROR)

    needs_reflash = erase_completed or stage in _POST_ERASE_STAGES
    # A node whose erase never finished still holds its previous firmware.
    if code in (ERASE_FAILED, CONNECT_FAILED, USB_NOT_FOUND, USB_BUSY,
                USB_PERMISSION) and not erase_completed:
        needs_reflash = False

    return failure(code, node_needs_reflash=needs_reflash)
