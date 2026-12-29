#!/usr/bin/env python3
"""Fail-closed build-time /boot/firmware fstab boundary (D4.5.2a-1).

The PARTUUID argument is measured by the builder from the image's FAT
partition, never inferred from fstab or pinned to a historical image.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys


OPTIONS = b"defaults,uid=0,gid=0,fmask=0177,dmask=0077"
MOUNTPOINT = b"/boot/firmware"
# blkid's DOS partition identifier or GPT partition UUID.
PARTUUID = re.compile(
    r"(?:[0-9a-fA-F]{8}-[0-9a-fA-F]{2}|"
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)


def boot_entry(data: bytes, source: bytes, options: bytes) -> tuple[int, int]:
    """Validate the logical entry and return only its options byte span."""
    entries = []
    offset = 0
    for line in data.splitlines(keepends=True):
        fields = []
        for field in re.finditer(rb"[^ \t\r\n]+", line):
            if field.group().startswith(b"#"):
                break
            fields.append(field)
        if len(fields) > 1 and fields[1].group() == MOUNTPOINT:
            entries.append((offset, fields))
        offset += len(line)

    if len(entries) != 1:
        raise ValueError("expected exactly one active /boot/firmware entry")
    offset, fields = entries[0]
    expected = [source, MOUNTPOINT, b"vfat", options, b"0", b"2"]
    if [field.group() for field in fields] != expected:
        raise ValueError(
            "expected /boot/firmware fields: " + b" ".join(expected).decode("ascii")
        )
    return offset + fields[3].start(), offset + fields[3].end()


def apply(mode: str, fstab: Path, partuuid: str) -> None:
    if not PARTUUID.fullmatch(partuuid):
        raise ValueError("invalid measured boot PARTUUID")
    source = b"PARTUUID=" + partuuid.encode("ascii")
    before = fstab.read_bytes()
    start, end = boot_entry(before, source, OPTIONS if mode == "verify" else b"defaults")
    if mode != "harden":
        return

    # Change one field, preserving all other bytes, including whitespace,
    # comments, unrelated entries and the exact measured source spelling.
    after = before[:start] + OPTIONS + before[end:]
    boot_entry(after, source, OPTIONS)
    fstab.write_bytes(after)
    # Re-read the file, not merely the buffer we intended to write. A failure
    # leaves only this run's disposable working image, never a published one.
    written = fstab.read_bytes()
    boot_entry(written, source, OPTIONS)
    if written != after:
        raise ValueError("fstab changed outside the /boot/firmware options field")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "harden", "verify"))
    parser.add_argument("fstab", type=Path)
    parser.add_argument("partuuid")
    args = parser.parse_args()
    try:
        apply(args.mode, args.fstab, args.partuuid)
    except (OSError, ValueError) as error:
        print(f"Boot-FAT fstab contract: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
