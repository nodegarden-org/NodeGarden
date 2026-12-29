"""The bundled binary partition table, parsed on the hub (issue #48, R4 F6).

``partition-table.bin`` is what the bootloader reads; ``target.json``'s
``partitions`` list is only a description of it (export_release.py writes
both from the same build). A flash plan's offsets must therefore agree with
the binary, not just with the JSON: a manifest whose JSON entries agree with
each other but contradict the binary would write otadata (or the
application, or NVS) somewhere the bootloader never looks.

Fail closed, the same rules firmware/scripts/fwimage.py applies at export
(that module ships with the firmware, not the hub): 32-byte entries with
magic 0x50AA, exactly one MD5 entry (0xEBEB, bytes 2..15 0xFF) last and
covering every entry before it, then an all-0xFF end marker, inside the
0xC00-byte table; sector-aligned, non-overlapping, inside the flash and
above the table.
"""

from __future__ import annotations

import hashlib
import struct

TABLE_OFFSET = 0x8000        # CONFIG_PARTITION_TABLE_OFFSET
TABLE_MAX_LEN = 0xC00        # ESP_PARTITION_TABLE_MAX_LEN
TABLE_SECTOR = 0x1000
ENTRY = 32
MAGIC = 0x50AA
MAGIC_MD5 = 0xEBEB
SECTOR = 0x1000

APP_TYPE, DATA_TYPE = 0x00, 0x01
_TYPE_NAMES = {APP_TYPE: "app", DATA_TYPE: "data"}
_APP_SUBTYPES = {0x00: "factory", **{0x10 + n: f"ota_{n}" for n in range(16)}, 0x20: "test"}
_DATA_SUBTYPES = {0x00: "ota", 0x01: "phy", 0x02: "nvs", 0x03: "coredump",
                  0x04: "nvs_keys", 0x82: "spiffs"}


class PartitionTableError(ValueError):
    """The binary partition table is not one the bootloader would accept."""


def parse(blob: bytes, flash_size: int | None) -> list[dict]:
    """Entries of a built partitions.bin: name, type, subtype, offset, size."""
    if len(blob) > TABLE_MAX_LEN:
        raise PartitionTableError(f"partition table is {len(blob)} bytes; at most {TABLE_MAX_LEN}")
    entries: list[dict] = []
    md5_seen = end_seen = False
    for index in range(len(blob) // ENTRY):
        raw = blob[index * ENTRY:(index + 1) * ENTRY]
        if raw == b"\xff" * ENTRY:
            end_seen = True
            break
        magic, = struct.unpack_from("<H", raw)
        if md5_seen:
            raise PartitionTableError(f"entry {index} follows the MD5 entry")
        if magic == MAGIC_MD5:
            if raw[2:16] != b"\xff" * 14:
                raise PartitionTableError(f"malformed MD5 entry {index}")
            if raw[16:] != hashlib.md5(blob[:index * ENTRY]).digest():
                raise PartitionTableError("partition table MD5 mismatch")
            md5_seen = True
            continue
        if magic != MAGIC:
            raise PartitionTableError(f"entry {index} has magic 0x{magic:04x}")
        _, ptype, subtype, offset, size = struct.unpack_from("<HBBII", raw)
        label = raw[12:28].split(b"\x00", 1)[0]
        try:
            name = label.decode("ascii")
        except UnicodeDecodeError as exc:
            raise PartitionTableError(f"entry {index} name is not ASCII") from exc
        if not name:
            raise PartitionTableError(f"entry {index} has no name")
        names = _APP_SUBTYPES if ptype == APP_TYPE else _DATA_SUBTYPES
        entries.append({
            "name": name,
            "type": _TYPE_NAMES.get(ptype, f"0x{ptype:02x}"),
            "subtype": names.get(subtype, f"0x{subtype:02x}"),
            "offset": offset,
            "size": size,
        })
    if not end_seen:
        raise PartitionTableError("partition table has no end marker")
    if not md5_seen:
        raise PartitionTableError("partition table carries no MD5 entry")
    if not entries:
        raise PartitionTableError("partition table declares no partitions")
    floor = TABLE_OFFSET + TABLE_SECTOR
    previous_end = floor
    for entry in sorted(entries, key=lambda e: e["offset"]):
        if entry["offset"] % SECTOR or entry["size"] % SECTOR or entry["size"] <= 0:
            raise PartitionTableError(f"partition {entry['name']} is not sector-aligned")
        if entry["offset"] < previous_end:
            raise PartitionTableError(
                f"partition {entry['name']} at {hex(entry['offset'])} overlaps the table "
                "or the previous partition")
        previous_end = entry["offset"] + entry["size"]
        if flash_size is not None and previous_end > flash_size:
            raise PartitionTableError(f"partition {entry['name']} ends past the flash")
    if len({e["name"] for e in entries}) != len(entries):
        raise PartitionTableError("partition names are not unique")
    return entries


def boot_partition(entries: list[dict]) -> dict:
    """The app partition the bootloader loads from erased otadata.

    ESP-IDF's bootloader (bootloader_utility_get_selected_boot_partition):
    with no valid otadata it boots the factory app if one exists, otherwise
    the first OTA slot (ota_0).
    """
    apps = [e for e in entries if e["type"] == "app"]
    for subtype in ("factory", "ota_0"):
        for entry in apps:
            if entry["subtype"] == subtype:
                return entry
    raise PartitionTableError("partition table has neither a factory app nor ota_0")
