"""What is actually plugged into this hub's USB ports.

The old scan labelled every /dev/ttyUSB* and /dev/ttyACM* it found "ESP32 USB
serial". That claim was never checked: the same device nodes are used by
printers, GPS pucks, Arduinos and USB-to-RS485 dongles. Telling someone their
label printer is an ESP32 and then erasing it is the worst outcome this page
has, and the label was the only thing suggesting it.

So this module reports what it can actually see and nothing more:

    path     the device node, which is always known
    vendor / model / serial   from udev, when udev knows them
    vid / pid                 from udev, when present
    likely_esp32              only when the VID:PID is a USB-serial bridge
                              chip that ESP32 development boards use

`description` is derived from those facts and degrades honestly: a device with
no metadata reads "USB serial device", never "ESP32 USB serial".

WHAT THIS IS NOT
----------------
Not board detection. A CP2102 says "something with a Silicon Labs bridge is
attached" — it does not say which board, and it cannot, because the bridge chip
is not the ESP32 and knows nothing about it. Board choice stays with the user.
"""

from __future__ import annotations

import logging
import os
import pathlib
import subprocess

log = logging.getLogger(__name__)

# Device node prefixes worth scanning, and how many of each.
_PREFIXES = ("/dev/ttyUSB", "/dev/ttyACM")
_MAX_INDEX = 10

_UDEVADM_TIMEOUT_SECONDS = 5

# Where the kernel exposes tty devices. Named rather than inlined so the
# reader can be pointed at a fixture tree in tests.
SYSFS_TTY_ROOT = pathlib.Path("/sys/class/tty")

# USB-serial bridges commonly fitted to ESP32 development boards. Presence
# means "this could plausibly be a dev board"; absence means nothing either
# way. Never used to auto-erase anything — only to sort and to pre-select when
# there is exactly one candidate.
_KNOWN_BRIDGES = {
    ("10c4", "ea60"): "Silicon Labs CP210x",
    ("10c4", "ea70"): "Silicon Labs CP2105",
    ("1a86", "7523"): "WCH CH340",
    ("1a86", "55d4"): "WCH CH9102",
    ("0403", "6001"): "FTDI FT232R",
    ("0403", "6015"): "FTDI FT231X",
    # Espressif's own USB peripheral, on boards with native USB.
    ("303a", "1001"): "Espressif USB JTAG/serial",
}


def _sysfs_properties(port: str) -> dict:
    """Read USB identity straight out of sysfs.

    The primary source, because it is the one that actually works. udevadm
    inside a container answers with kernel properties only — DEVPATH, MAJOR,
    MINOR — because the udev *database* lives in /run/udev on the host and is
    not mounted. Real hardware showed this: a CH340 the host identified
    perfectly came back from the hub as an anonymous serial device.

    sysfs needs no database and no extra bind mount. Walking up from the tty
    to the first ancestor carrying idVendor finds the USB device node, which
    is where the identity lives.
    """
    device = SYSFS_TTY_ROOT / os.path.basename(port) / "device"
    try:
        node = device.resolve(strict=True)
    except (OSError, RuntimeError):
        return {}

    # Bounded walk: interface → device is one or two levels, never deep.
    for _ in range(4):
        node = node.parent
        if (node / "idVendor").is_file():
            break
    else:
        return {}

    def read(name: str) -> str | None:
        try:
            value = (node / name).read_text().strip()
        except OSError:
            return None
        return value or None

    properties = {}
    for source, key in (("idVendor", "ID_VENDOR_ID"),
                        ("idProduct", "ID_MODEL_ID"),
                        ("manufacturer", "ID_VENDOR"),
                        ("product", "ID_MODEL"),
                        ("serial", "ID_SERIAL_SHORT")):
        value = read(source)
        if value is not None:
            properties[key] = value
    return properties


def _udev_properties(port: str) -> dict:
    """Ask udev what it knows about a device node. Never raises.

    Adds the human-readable names from udev's hardware database
    (ID_*_FROM_DATABASE) when it is reachable. Never the sole source — see
    _sysfs_properties.
    """
    try:
        result = subprocess.run(
            ["udevadm", "info", "--query=property", f"--name={port}"],
            capture_output=True, text=True, timeout=_UDEVADM_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        # No udev in this container, or the call failed. The port is still
        # real and still usable; it just has no metadata.
        return {}
    if result.returncode != 0:
        return {}

    properties = {}
    for line in result.stdout.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            properties[key.strip()] = value.strip()
    return properties


def _clean(value: str | None) -> str | None:
    """udev encodes spaces as underscores; undo that, drop empties."""
    if not value:
        return None
    text = value.replace("_", " ").strip()
    return text or None


def describe_port(port: str, properties: dict) -> dict:
    """One device, described only by what is actually known about it."""
    vendor = _clean(properties.get("ID_VENDOR_FROM_DATABASE")
                    or properties.get("ID_VENDOR"))
    model = _clean(properties.get("ID_MODEL_FROM_DATABASE")
                   or properties.get("ID_MODEL"))
    serial = _clean(properties.get("ID_SERIAL_SHORT"))
    vid = (properties.get("ID_VENDOR_ID") or "").lower() or None
    pid = (properties.get("ID_MODEL_ID") or "").lower() or None

    bridge = _KNOWN_BRIDGES.get((vid, pid)) if vid and pid else None

    if bridge:
        description = bridge
    elif vendor and model:
        description = f"{vendor} {model}"
    elif model:
        description = model
    elif vendor:
        description = vendor
    else:
        # The honest floor. This is a serial device; that is the whole claim.
        description = "USB serial device"

    return {
        "port": port,
        "description": description,
        "vendor": vendor,
        "model": model,
        "serial": serial,
        "vid": vid,
        "pid": pid,
        # A plausible dev-board bridge, not a detected board. The UI may
        # pre-select a lone candidate; it must not label it a specific board.
        "likely_esp32": bridge is not None,
    }


def detect_serial_devices() -> list[dict]:
    """Every serial device this hub can see, with truthful descriptions."""
    devices = []
    for prefix in _PREFIXES:
        for index in range(_MAX_INDEX):
            port = f"{prefix}{index}"
            if not os.path.exists(port):
                continue
            # sysfs first because it always works; udev's database names
            # refine the description where they are available.
            properties = _sysfs_properties(port)
            properties.update(
                {k: v for k, v in _udev_properties(port).items() if v})
            devices.append(describe_port(port, properties))

    # Plausible adapters first so the likeliest choice is easiest to reach,
    # then by path for a stable order.
    devices.sort(key=lambda d: (not d["likely_esp32"], d["port"]))
    return devices
