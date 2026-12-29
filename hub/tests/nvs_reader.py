"""Minimal ESP-IDF NVS partition reader — test verification only.

Why this exists: Espressif ships an official *generator*
(``esp-idf-nvs-partition-gen``, which the hub uses in production) but no
installable parser package. Round-tripping the generator against itself would
also be weak evidence — a self-consistent bug would pass. So the tests decode
the image independently, straight from the documented on-disk format, and
assert the exact namespace, keys, types and values the firmware will read.

This is verification code. It is never imported by the hub runtime, and it
decodes only what NodeGarden's provisioning schema uses (primitive integers
and strings) — not blobs, multipage entries or encrypted partitions.

Format reference (ESP-IDF nvs_flash):
  Partition = N pages of 4096 bytes.
  Page  = 32B header | 32B entry-state bitmap | 126 entries x 32B.
  Entry = ns_index u8 | type u8 | span u8 | chunk_index u8 | crc u32
          | key char[16] | data 8B
  For strings the 8B data field holds size u16, and the payload lives in the
  following ``span - 1`` entries, NUL-terminated.
  Entry state is 2 bits per entry: 0b11 empty, 0b10 written, 0b00 erased.
"""

import struct

PAGE_SIZE = 4096
PAGE_HEADER_SIZE = 32
BITMAP_SIZE = 32
ENTRY_SIZE = 32
ENTRIES_PER_PAGE = 126

ENTRY_STATE_WRITTEN = 0b10
PAGE_STATE_UNINITIALIZED = 0xFFFFFFFF

_INT_TYPES = {
    0x01: ("u8", "<B"), 0x11: ("i8", "<b"),
    0x02: ("u16", "<H"), 0x12: ("i16", "<h"),
    0x04: ("u32", "<I"), 0x14: ("i32", "<i"),
    0x08: ("u64", "<Q"), 0x18: ("i64", "<q"),
}
_TYPE_STRING = 0x21


class NvsEntry:
    """One decoded key/value pair."""

    def __init__(self, namespace, key, type_name, value):
        self.namespace = namespace
        self.key = key
        self.type_name = type_name
        self.value = value

    def __repr__(self):  # pragma: no cover - debugging aid
        # Deliberately does NOT include the value: entries hold credentials.
        return f"NvsEntry(ns={self.namespace!r}, key={self.key!r}, type={self.type_name!r})"


def _entry_state(bitmap: bytes, index: int) -> int:
    return (bitmap[index // 4] >> ((index % 4) * 2)) & 0b11


def read_nvs(image: bytes) -> dict:
    """Decode an NVS partition image.

    Returns {namespace: {key: NvsEntry}}. Raises ValueError on a malformed
    image so a broken generator surfaces as a test failure, not a silent {}.
    """
    if len(image) % PAGE_SIZE:
        raise ValueError(
            f"image length {len(image)} is not a multiple of the {PAGE_SIZE}B page size"
        )

    namespaces_by_index: dict[int, str] = {}
    raw_entries: list[tuple[int, str, str, object]] = []

    for page_start in range(0, len(image), PAGE_SIZE):
        page = image[page_start:page_start + PAGE_SIZE]
        if struct.unpack("<I", page[0:4])[0] == PAGE_STATE_UNINITIALIZED:
            continue  # never-written page

        bitmap = page[PAGE_HEADER_SIZE:PAGE_HEADER_SIZE + BITMAP_SIZE]
        entries_base = PAGE_HEADER_SIZE + BITMAP_SIZE

        index = 0
        while index < ENTRIES_PER_PAGE:
            if _entry_state(bitmap, index) != ENTRY_STATE_WRITTEN:
                index += 1
                continue

            offset = entries_base + index * ENTRY_SIZE
            entry = page[offset:offset + ENTRY_SIZE]
            ns_index, type_id, span = entry[0], entry[1], entry[2]
            key = entry[8:24].split(b"\x00")[0].decode("utf-8")

            if ns_index == 0 and type_id == 0x01:
                # Namespace descriptor: the key is the namespace name and the
                # value is the index other entries refer to.
                namespaces_by_index[entry[24]] = key
            elif type_id in _INT_TYPES:
                type_name, fmt = _INT_TYPES[type_id]
                value = struct.unpack(fmt, entry[24:24 + struct.calcsize(fmt)])[0]
                raw_entries.append((ns_index, key, type_name, value))
            elif type_id == _TYPE_STRING:
                size = struct.unpack("<H", entry[24:26])[0]
                data_start = offset + ENTRY_SIZE
                payload = page[data_start:data_start + size]
                # Stored NUL-terminated; strip exactly the terminator.
                raw_entries.append(
                    (ns_index, key, "string", payload.rstrip(b"\x00").decode("utf-8"))
                )
            # Other types are unused by NodeGarden's schema and ignored.

            index += max(span, 1)

    result: dict[str, dict[str, NvsEntry]] = {}
    for ns_index, key, type_name, value in raw_entries:
        namespace = namespaces_by_index.get(ns_index)
        if namespace is None:
            raise ValueError(f"entry '{key}' references unknown namespace index {ns_index}")
        result.setdefault(namespace, {})[key] = NvsEntry(namespace, key, type_name, value)

    # A namespace with no entries is still meaningful to assert on.
    for namespace in namespaces_by_index.values():
        result.setdefault(namespace, {})

    return result
