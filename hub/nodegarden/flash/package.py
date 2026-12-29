"""Offline flash package — the download-package executor.

Renders a canonical FlashPlan into a self-contained ZIP: every artifact the
plan names, a machine-readable copy of the plan, and a flasher that executes
it. The package must work on a machine that has never seen this repository —
no PlatformIO build directory, no checkout, no hub reachable.

The package contains the node's provisioning image, so the ZIP as a whole is
sensitive. The plan copy inside it describes layout only; credentials exist
solely inside nvs.bin.
"""

from __future__ import annotations

import io
import json
import zipfile
from importlib.metadata import PackageNotFoundError, version as _package_version

from .plan import ORIGIN_GENERATED, FlashPlan
from .targets import REQUIRED_ROLES, ROLE_NVS

# The flasher refuses any plan that is not exactly these roles.
_REQUIRED_ROLES = (*REQUIRED_ROLES, ROLE_NVS)

PLAN_FILENAME = "flash-plan.json"
FLASHER_FILENAME = "flash.py"
README_FILENAME = "README.txt"

# esptool is invoked as a module, not as the `esptool.py` console script: the
# script name disappeared in esptool 5, `python -m esptool` works on both.
_ESPTOOL = '[sys.executable, "-m", "esptool"]'


def _esptool_requirement() -> str:
    """The pip requirement to put in the package README.

    Read from the esptool the hub itself ships (pinned in requirements.txt) so
    the person flashing from their own machine gets the version this release
    was qualified against, rather than whatever is newest on the day they run
    pip. One source of truth, no second place to update.
    """
    try:
        return f"esptool=={_package_version('esptool')}"
    except PackageNotFoundError:
        return "esptool"


def _plan_document(plan: FlashPlan, *, board_profile_id: str,
                   firmware_version: str | None,
                   firmware_build_hash: str | None) -> dict:
    """The plan as shipped in the package. Layout only — never secrets."""
    return {
        "schema_version": 1,
        "target_id": plan.target_id,
        "mcu_family": plan.mcu_family,
        "chip": plan.chip,
        "board_profile_id": board_profile_id,
        "firmware_version": firmware_version,
        "firmware_build_hash": firmware_build_hash,
        "flash_size": plan.flash_size,
        "flash_mode": plan.flash_mode,
        "flash_freq": plan.flash_freq,
        "erase_before_write": plan.erase_before_write,
        "steps": [
            {
                "role": step.role,
                "offset": step.offset,
                "offset_hex": hex(step.offset),
                "size": step.size,
                "file": step.filename,
                "origin": step.origin,
                # A digest of the provisioning image fingerprints the
                # credentials inside it, so only static artifacts carry one.
                "sha256": step.sha256 if step.origin != ORIGIN_GENERATED else None,
            }
            for step in plan.steps
        ],
    }


def _render_readme(plan: FlashPlan, *, board_profile_id: str,
                   firmware_version: str | None,
                   firmware_build_hash: str | None) -> str:
    rows = "\n".join(
        f"  {hex(step.offset):<9} {step.filename:<20} {step.role}"
        for step in plan.steps
    )
    erase_line = (
        "The chip is fully erased first, then every artifact below is written, "
        "so the\nresult is a clean factory state."
        if plan.erase_before_write else
        "Existing flash contents are preserved outside the ranges written below."
    )
    return f"""NodeGarden Flash Package
========================
Firmware target: {plan.target_id} ({plan.mcu_family})
Application:     {firmware_version or "unknown"} ({firmware_build_hash or "unknown"})
Board profile:   {board_profile_id}

This package is self-contained. It needs Python 3 and esptool, and nothing
else — no NodeGarden checkout and no build tools.

  pip install {_esptool_requirement()}
  python {FLASHER_FILENAME} --port /dev/ttyUSB0

{erase_line}

Flash plan
----------
{rows}

What these are
--------------
  bootloader.bin       first-stage boot code. Written by the toolchain, not
                       by NodeGarden. Without it an erased chip never starts.
  partition-table.bin  the flash map the bootloader reads.
  ota_data_initial.bin the OTA-select partition, erased. On first start the
                       bootloader selects the first application slot and
                       records it as valid once that application loaded.
  firmware.bin         the NodeGarden node application. Identical on every
                       node of this firmware target; this is also the image
                       OTA replaces later.
  nvs.bin              THIS node's factory provisioning image: its WiFi and
                       MQTT credentials and its board profile. It is unique to
                       this download and contains secrets — do not share it,
                       and delete this package once the node is flashed.

The same plan is executed by the hub's direct USB flashing and by the
browser's Web Serial flashing. All three produce the same node state.
"""


def _render_flasher(plan: FlashPlan) -> str:
    """A standalone flasher that executes the packaged plan."""
    return f'''#!/usr/bin/env python3
"""NodeGarden standalone node flasher.

Executes {PLAN_FILENAME} exactly as written: the offsets come from the plan
the hub generated, not from anything hardcoded here. Run it from the directory
this package was extracted into.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ESPTOOL = {_ESPTOOL}
# Every flash writes exactly these roles, each once.
REQUIRED_ROLES = {sorted(_REQUIRED_ROLES)!r}


def verified_images(plan):
    """Every step's bytes, held against the plan, before the board is touched.

    Each file must exist and be exactly the plan's length; every release
    artifact (origin "static") must also match the plan's SHA-256. The
    provisioning image has no digest in the plan (it would fingerprint the
    credentials inside it): its length is checked. Returns [(step, bytes)]
    or exits; nothing is erased or written on any refusal.
    """
    roles = [step.get("role") for step in plan["steps"]]
    if sorted(roles) != sorted(REQUIRED_ROLES):
        sys.exit("This flash plan does not describe a complete node (roles: %s). "
                 "Refusing to flash; nothing was erased." % ", ".join(map(str, roles)))
    images, missing, wrong = [], [], []
    for step in plan["steps"]:
        try:
            with open(os.path.join(HERE, step["file"]), "rb") as handle:
                data = handle.read()
        except OSError:
            missing.append(step["file"])
            continue
        if len(data) != step["size"]:
            wrong.append("%s is %d bytes, the plan says %d" % (step["file"], len(data), step["size"]))
            continue
        if step.get("origin") != "generated":
            digest = step.get("sha256") or ""
            if len(digest) != 64 or hashlib.sha256(data).hexdigest() != digest:
                wrong.append("%s does not match the plan's checksum" % step["file"])
                continue
        images.append((step, data))
    if missing:
        sys.exit("Incomplete package, refusing to flash. Missing: " + ", ".join(missing))
    if wrong:
        sys.exit("This package was altered or damaged, refusing to flash (nothing was erased): "
                 + "; ".join(wrong) + ". Download a new package from the hub.")
    return images


def main():
    parser = argparse.ArgumentParser(description="Flash a NodeGarden node.")
    parser.add_argument("--port", default="/dev/ttyUSB0",
                        help="serial port of the ESP32 (default: %(default)s)")
    parser.add_argument("--baud", default="460800", help="upload baud rate")
    args = parser.parse_args()

    with open(os.path.join(HERE, "{PLAN_FILENAME}"), "r") as handle:
        plan = json.load(handle)

    # Verify the whole plan before touching the board: an erase that is
    # followed by a missing or wrong artifact leaves a node that cannot boot.
    images = verified_images(plan)

    # esptool is handed a private copy of exactly the bytes just verified
    # (0700 directory, removed afterwards), never the package files again.
    staging = tempfile.mkdtemp(prefix="nodegarden-flash-")
    try:
        staged = []
        for step, data in images:
            path = os.path.join(staging, os.path.basename(step["file"]))
            with open(path, "wb") as handle:
                handle.write(data)
            staged.append((step, path))

        chip = ["--chip", plan["chip"]]
        if plan.get("erase_before_write"):
            print("Erasing flash...")
            subprocess.run(ESPTOOL + chip + ["--port", args.port, "erase_flash"],
                           check=True)

        write = ESPTOOL + chip + [
            "--port", args.port, "--baud", args.baud, "write_flash",
            "--flash_mode", plan["flash_mode"],
            "--flash_freq", plan["flash_freq"],
            "--flash_size", plan["flash_size"],
        ]
        for step, path in sorted(staged, key=lambda s: s[0]["offset"]):
            print("  %-9s %s" % (step["offset_hex"], step["file"]))
            write += [step["offset_hex"], path]

        print("Writing %d artifacts..." % len(staged))
        subprocess.run(write, check=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    print("Done. Power-cycle the board; it should join WiFi and appear in "
          "NodeGarden onboarding.")


if __name__ == "__main__":
    main()
'''


def build_download_package(
    plan: FlashPlan,
    *,
    board_profile_id: str,
    firmware_version: str | None = None,
    firmware_build_hash: str | None = None,
) -> bytes:
    """Assemble the offline ZIP for a validated plan.

    The plan is already complete by the time it gets here — build_flash_plan
    refuses to produce a partial one — so the package cannot ship a flash that
    would erase a node and leave it unbootable.
    """
    meta = {
        "board_profile_id": board_profile_id,
        "firmware_version": firmware_version,
        "firmware_build_hash": firmware_build_hash,
    }
    document = _plan_document(plan, **meta)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(README_FILENAME, _render_readme(plan, **meta))
        zf.writestr(PLAN_FILENAME, json.dumps(document, indent=2) + "\n")
        zf.writestr(FLASHER_FILENAME, _render_flasher(plan))
        for step in plan.steps:
            zf.writestr(step.filename, step.read())
    buf.seek(0)
    return buf.getvalue()
