#!/usr/bin/env python3
#
# otadata.py — decode and build ESP-IDF 4.4 `otadata` partition images.
#
# Bench tooling for the OTA rollback qualification (docs/OTA_F1_A1_BUILD_
# PROVENANCE.md §7). Not part of the firmware build, and never run by the hub.
#
# The otadata partition (0x2000 bytes at 0xE000 in firmware/partitions.csv)
# holds two 4 KiB sectors. Each starts with one esp_ota_select_entry_t:
#
#     uint32_t ota_seq;        1-based; slot = (ota_seq - 1) % ota_app_count
#     uint8_t  seq_label[20];  unused here (0xFF)
#     uint32_t ota_state;      esp_ota_img_states_t
#     uint32_t crc;            esp_rom_crc32_le(UINT32_MAX, &ota_seq, 4)
#
# `decode` reads an otadata dump (`esptool.py read_flash 0xe000 0x2000 ...`)
# and reports two different things, which must not be confused:
#
#   selection   what the STORED records select right now —
#               bootloader_common_get_active_otadata(), which is also what the
#               running app's esp_ota_get_boot_partition() reports. A
#               PENDING_VERIFY record still counts here.
#
#   next_boot   what the 2nd-stage bootloader will do on the next NORMAL boot
#               (bootloader_utility_get_selected_boot_partition() with
#               CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE, no factory app): it
#               first rewrites every PENDING_VERIFY record as ABORTED, then
#               selects, then rewrites a NEW selected record as
#               PENDING_VERIFY. A reset into ROM download mode does not run
#               the 2nd-stage bootloader and changes nothing.
#
# Mirrors ESP-IDF v4.4.7 (the pinned framework):
#   bootloader_common_loader.c  bootloader_common_ota_select_crc/_invalid/
#                               _valid, bootloader_common_select_otadata
#   bootloader_utility.c        bootloader_utility_get_selected_boot_partition,
#                               set_actual_ota_seq, bootloader_utility_load_
#                               boot_image (fallback order)
#
# It is a reading aid for evidence, not a substitute for observing the real
# bootloader. `build` writes a dump-sized image from explicit entries, e.g.
# "select ota_1 as a NEW image", which is exactly what
# esp_ota_set_boot_partition() would have written after an update from a
# factory-flashed node (each record write erases its whole sector first, so
# the rest of a sector is 0xFF).
#
import argparse
import binascii
import json
import struct
import sys

SECTOR_SIZE = 0x1000
OTADATA_SIZE = 2 * SECTOR_SIZE
ENTRY_FORMAT = "<I20sII"
ENTRY_SIZE = struct.calcsize(ENTRY_FORMAT)  # 32
UINT32_MAX = 0xFFFFFFFF

STATES = {
    0x00000000: "new",
    0x00000001: "pending_verify",
    0x00000002: "valid",
    0x00000003: "invalid",
    0x00000004: "aborted",
    0xFFFFFFFF: "undefined",
}
STATE_VALUES = {name: value for value, name in STATES.items()}


def seq_crc(seq):
    """esp_rom_crc32_le(UINT32_MAX, &seq, 4) — matches the shipped boot_app0.bin."""
    return binascii.crc32(struct.pack("<I", seq), 0xFFFFFFFF) & 0xFFFFFFFF


def encode_entry(seq, state):
    return struct.pack(ENTRY_FORMAT, seq, b"\xff" * 20, STATE_VALUES[state],
                       seq_crc(seq))


def _record(sector):
    seq, _label, state, crc = struct.unpack_from(ENTRY_FORMAT, sector, 0)
    return {"seq": seq, "state": state, "crc": crc}


def _invalid(rec):
    """bootloader_common_ota_select_invalid()"""
    return (rec["seq"] == UINT32_MAX
            or rec["state"] == STATE_VALUES["invalid"]
            or rec["state"] == STATE_VALUES["aborted"])


def _crc_ok(rec):
    return rec["crc"] == seq_crc(rec["seq"])


def _valid(rec):
    """bootloader_common_ota_select_valid()"""
    return not _invalid(rec) and _crc_ok(rec)


def _active(records):
    """bootloader_common_get_active_otadata() -> sector index or None.

    Both valid: the higher ota_seq; on EQUAL ota_seq the condition
    `MAX(seq0, seq1) == seq0` holds, so sector 0 wins. Otherwise the first
    valid sector.
    """
    valid = [_valid(r) for r in records]
    if valid[0] and valid[1]:
        return 0 if max(records[0]["seq"], records[1]["seq"]) == records[0]["seq"] else 1
    for index in (0, 1):
        if valid[index]:
            return index
    return None


def _state_name(value):
    return STATES.get(value, "0x%08x" % value)


def decode_entry(sector):
    rec = _record(sector)
    blank = sector[:ENTRY_SIZE] == b"\xff" * ENTRY_SIZE
    return {
        "blank": blank,
        "seq": None if blank else rec["seq"],
        "state": None if blank else _state_name(rec["state"]),
        "crc_ok": (not blank) and rec["seq"] != UINT32_MAX and _crc_ok(rec),
        # bootloader_common_ota_select_valid() as stored (rollback-enabled
        # builds treat invalid/aborted records as not selectable).
        "selectable": _valid(rec),
    }


def _slot(seq, ota_app_count):
    return "ota_%d" % ((seq - 1) % ota_app_count)


def next_boot(records, ota_app_count=2):
    """Predict the next normal boot of the pinned rollback-enabled bootloader
    on a layout with `ota_app_count` OTA slots and no factory app.

    Assumes the selected slot holds an image that passes verification. If it
    does not, bootloader_utility_load_boot_image() tries the lower slot
    indices, then the higher ones, and the first bootable one runs.
    """
    records = [dict(r) for r in records]
    transitions = []
    for index, rec in enumerate(records):
        if rec["state"] == STATE_VALUES["pending_verify"]:
            rec["state"] = STATE_VALUES["aborted"]
            transitions.append({"sector": index, "from": "pending_verify",
                                "to": "aborted", "by": "bootloader, before "
                                "selection (trial boot ended unconfirmed)"})
    initial_contents = False
    if _invalid(records[0]) and _invalid(records[1]):
        # No factory partition: "trying OTA 0".
        boot_index = 0
        sector = None
        initial_contents = all(r["seq"] == UINT32_MAX or not _crc_ok(r)
                               for r in records)
        basis = "no selectable record after the transitions: ota_0"
    else:
        sector = _active(records)
        if sector is None:
            # A record is not "invalid" but no CRC checks out: "ota data
            # partition invalid and no factory, will try all partitions" —
            # boot_index = FACTORY_INDEX, the (absent) factory is skipped and
            # the forward scan starts at ota_0. Nothing is written.
            return {"slot": "ota_0", "sector": None, "state_at_boot": None,
                    "transitions": transitions,
                    "basis": "no CRC-valid record and no factory: forward scan "
                             "from ota_0", "initial_contents": False,
                    "fallback": "ota_0, then the higher slot indices"}
        rec = records[sector]
        boot_index = (rec["seq"] - 1) % ota_app_count
        basis = "sector %d seq %d" % (sector, rec["seq"])
        if rec["state"] == STATE_VALUES["new"]:
            rec["state"] = STATE_VALUES["pending_verify"]
            transitions.append({"sector": sector, "from": "new",
                                "to": "pending_verify",
                                "by": "bootloader, after selection (trial boot)"})
    result = {
        "slot": "ota_%d" % boot_index,
        "sector": sector,
        "state_at_boot": None if sector is None else _state_name(records[sector]["state"]),
        "transitions": transitions,
        "basis": basis,
        "initial_contents": initial_contents,
        "fallback": "if ota_%d does not verify, lower then higher slot indices "
                    "are tried" % boot_index,
    }
    if initial_contents:
        # set_actual_ota_seq(): after loading slot `index` it writes
        # seq = index + 1, VALID, into sector 0.
        result["after_load_writes"] = {"sector": 0, "seq": boot_index + 1,
                                       "state": "valid"}
    return result


def decode(blob, ota_app_count=2):
    if len(blob) != OTADATA_SIZE:
        raise ValueError("otadata must be %d bytes, got %d"
                         % (OTADATA_SIZE, len(blob)))
    raw = [blob[i * SECTOR_SIZE:(i + 1) * SECTOR_SIZE] for i in range(2)]
    sectors = [decode_entry(s) for s in raw]
    records = [_record(s) for s in raw]
    sector = _active(records)
    selection = None
    if sector is not None:
        seq = records[sector]["seq"]
        selection = {
            "sector": sector,
            "seq": seq,
            "slot": _slot(seq, ota_app_count),
            "state": _state_name(records[sector]["state"]),
            "basis": "stored records (bootloader_common_get_active_otadata)",
        }
    return {"sectors": sectors, "selection": selection,
            "next_boot": next_boot(records, ota_app_count)}


def build(entries):
    """entries: [(seq, state) or None] for sector 0 and sector 1."""
    out = bytearray(b"\xff" * OTADATA_SIZE)
    for index, entry in enumerate(entries):
        if entry is None:
            continue
        seq, state = entry
        out[index * SECTOR_SIZE:index * SECTOR_SIZE + ENTRY_SIZE] = \
            encode_entry(seq, state)
    return bytes(out)


def _entry_arg(text):
    if text == "blank":
        return None
    seq, _sep, state = text.partition(":")
    if state not in STATE_VALUES:
        raise argparse.ArgumentTypeError("state must be one of %s"
                                         % ", ".join(sorted(STATE_VALUES)))
    return int(seq, 0), state


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Decode or build an ESP-IDF 4.4 otadata image.")
    sub = parser.add_subparsers(dest="command", required=True)
    dec = sub.add_parser("decode", help="decode an otadata dump")
    dec.add_argument("dump")
    dec.add_argument("--app-count", type=int, default=2,
                     help="number of OTA app slots (default 2)")
    bld = sub.add_parser("build", help="write an otadata image")
    bld.add_argument("output")
    bld.add_argument("--sector0", type=_entry_arg, required=True,
                     help="SEQ:STATE or 'blank'")
    bld.add_argument("--sector1", type=_entry_arg, required=True,
                     help="SEQ:STATE or 'blank'")
    args = parser.parse_args(argv)
    if args.command == "decode":
        with open(args.dump, "rb") as handle:
            print(json.dumps(decode(handle.read(), args.app_count), indent=2))
        return 0
    with open(args.output, "wb") as handle:
        handle.write(build([args.sector0, args.sector1]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
