#
# fwimage.py — strict validation of the bytes an OTA build produces.
#
# Plain Python, no SCons: imported by ota_slot_gate.py and export_release.py
# (from $PROJECT_DIR/scripts) and by the hub tests. Nothing here is trusted to
# have been "probably fine"; every function either returns a fully validated
# result or raises ImageError. A partially parsed input is never returned.
#
# AUTHORITY
# ---------
# The rules mirror the pinned framework (Arduino-ESP32 2.0.17 on ESP-IDF
# v4.4.7, docs/OTA_F1_A1_BUILD_PROVENANCE.md §1), not a newer IDF:
#
#   partition table  components/bootloader_support/src/flash_partitions.c
#                    esp_partition_table_verify() — what the bootloader
#                    accepts — plus tools/gen_esp32part.py of the pinned
#                    package — what the build is allowed to emit
#   application      components/bootloader_support/src/esp_image_format.c
#                    (verify_image_header, verify_segment_header,
#                    process_segment, verify_load_addresses, process_checksum,
#                    process_appended_hash_and_sig) and esp_ota_ops.c
#                    esp_ota_get_partition_description() (the app descriptor
#                    is the first word of segment 0)
#   memory map       soc/esp32/include/soc/soc.h of the pinned package
#   bootloader RAM   symbols of the pinned tools/sdk/esp32/bin/
#                    bootloader_dio_40m.elf, the ELF the shipped
#                    bootloader.bin is converted from
#
# Every rule names its source:
#   BOOTLOADER      the pinned 2nd-stage bootloader refuses to boot otherwise
#   GEN_ESP32PART   the pinned partition-table tool refuses to emit it
#   IDF-API         an ESP-IDF runtime API depends on it (the bootloader does not)
#   POLICY          NodeGarden only, deliberately stricter; says why
#
# NOT CHECKED (cannot be decided from the bytes alone): the chip revision
# range against a real chip, the bootloader stack (it depends on the run-time
# stack pointer), and whether the code runs. The bootloader re-verifies all of
# its own rules at boot; this gate exists so that an image the bootloader
# would refuse is never built, exported or uploaded as a candidate.
#
import hashlib
import re
import struct


class ImageError(Exception):
    """The image, the layout or the identity is not acceptable."""


# ── Partition table (esp_flash_partitions.h, gen_esp32part.py) ─────────────

PARTITION_TABLE_OFFSET = 0x8000     # CONFIG_PARTITION_TABLE_OFFSET
PARTITION_TABLE_MAX_LEN = 0xC00     # ESP_PARTITION_TABLE_MAX_LEN
PARTITION_TABLE_SECTOR = 0x1000     # gen_esp32part PARTITION_TABLE_SIZE
PARTITION_ENTRY_SIZE = 32
# ESP_PARTITION_TABLE_MAX_ENTRIES = 0xC00 / 32 = 96 entry slots, "including
# terminating entry". esp_partition_table_verify() scans all 96, and the
# partitions, the MD5 entry and the end marker all occupy slots. With MD5 the
# largest table is therefore 94 partitions (slot 94 MD5, slot 95 end marker);
# gen_esp32part agrees, refusing partitions + MD5 >= 0xC00 bytes.
PARTITION_MAX_ENTRIES = PARTITION_TABLE_MAX_LEN // PARTITION_ENTRY_SIZE   # 96
PARTITION_MAGIC = 0x50AA
PARTITION_MAGIC_MD5 = 0xEBEB
PARTITION_MD5_OFFSET = 16           # ESP_PARTITION_MD5_OFFSET
APP_TYPE = 0x00
DATA_TYPE = 0x01
SUBTYPE_FACTORY = 0x00
SUBTYPE_OTA_MIN = 0x10              # ota_0
SUBTYPE_OTA_MAX = 0x1F              # ota_15
SUBTYPE_TEST = 0x20
SUBTYPE_DATA_OTA = 0x00
SUBTYPE_DATA_NVS = 0x02
APP_ALIGN = 0x10000                 # gen_esp32part ALIGNMENT[APP_TYPE]
SECTOR = 0x1000
OTADATA_SIZE = 0x2000
KNOWN_FLAGS = 0x1                   # bit 0: encrypted


def parse_partition_table(blob, flash_size, table_offset=PARTITION_TABLE_OFFSET):
    """Parse and verify a built partitions.bin. Returns [entry dict].

    BOOTLOADER (esp_partition_table_verify): entry magic, at most one MD5
    entry and its digest, an end marker within the 96 slots, every region
    inside the flash chip. GEN_ESP32PART: unique names, no overlap, nothing
    below the table sector, app offsets 64 KiB aligned, one otadata of
    0x2000. POLICY, each marked below: MD5 entry required and last, its
    padding, data offsets 4 KiB aligned, names, flags.
    """
    if not isinstance(blob, (bytes, bytearray)):
        raise ImageError("partition table is not bytes")
    if len(blob) > PARTITION_TABLE_MAX_LEN:
        raise ImageError("partition table is %d bytes, more than the %d the "
                         "bootloader maps" % (len(blob), PARTITION_TABLE_MAX_LEN))
    if not flash_size or flash_size <= 0:
        raise ImageError("flash size unknown; regions cannot be bounded")

    entries = []
    md5_seen = False
    terminated = False
    index = 0
    for index in range(PARTITION_MAX_ENTRIES):
        pos = index * PARTITION_ENTRY_SIZE
        raw = bytes(blob[pos:pos + PARTITION_ENTRY_SIZE])
        if len(raw) < PARTITION_ENTRY_SIZE:
            raise ImageError("partition table truncated at entry %d (byte %d) "
                             "before its end marker" % (index, pos))
        magic, ptype, subtype, offset, size = struct.unpack_from("<HBBII", raw)
        if magic == PARTITION_MAGIC:
            if md5_seen:
                # POLICY: gen_esp32part writes the MD5 entry after the last
                # partition. The bootloader would accept one more entry, but
                # the digest would then not cover it.
                raise ImageError("partition entry %d follows the MD5 entry, "
                                 "so the MD5 does not cover it" % index)
            entries.append(_decode_entry(index, raw))
        elif magic == PARTITION_MAGIC_MD5:
            if md5_seen:
                # BOOTLOADER: "Only one MD5 checksum is allowed"
                raise ImageError("more than one MD5 entry (IDF: only one MD5 "
                                 "checksum is allowed)")
            # POLICY: neither the bootloader nor gen_esp32part's parser reads
            # bytes 2..15 of the MD5 entry; gen_esp32part writes them as 0xFF
            # (MD5_PARTITION_BEGIN), so anything else did not come from it.
            if raw[2:PARTITION_MD5_OFFSET] != b"\xff" * (PARTITION_MD5_OFFSET - 2):
                raise ImageError("malformed MD5 entry %d" % index)
            # BOOTLOADER: MD5 over every slot before this one
            digest = hashlib.md5(bytes(blob[:pos])).digest()
            if raw[PARTITION_MD5_OFFSET:] != digest:
                raise ImageError("partition table MD5 mismatch (stored %s, "
                                 "computed %s)" % (raw[16:].hex(), digest.hex()))
            md5_seen = True
        elif magic == 0xFFFF and ptype == 0xFF and subtype == 0xFF:
            terminated = True
            break
        else:
            raise ImageError("partition entry %d has invalid magic 0x%04x"
                             % (index, magic))
    if not terminated:
        # BOOTLOADER: "partition table has no terminating entry, not valid"
        raise ImageError("partition table has no terminating entry within "
                         "its %d entry slots" % PARTITION_MAX_ENTRIES)
    # POLICY: gen_esp32part always emits the MD5 entry unless built with
    # --disable-md5sum, which this project never does
    # (CONFIG_ESP32_PARTITION_TABLE_MD5 is on). A table without it did not
    # come from this build.
    if not md5_seen:
        raise ImageError("partition table carries no MD5 entry")
    if not entries:
        raise ImageError("partition table defines no partitions")

    names = [e["label"] for e in entries]
    # GEN_ESP32PART from here on (unique names, offsets, overlap, otadata),
    # except where marked.
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        raise ImageError("duplicate partition name(s): %s" % ", ".join(duplicates))

    floor = table_offset + PARTITION_TABLE_SECTOR
    last = None
    for entry in sorted(entries, key=lambda e: e["offset"]):
        label, offset, size = entry["label"], entry["offset"], entry["size"]
        if size == 0:
            raise ImageError("partition %s has size 0" % label)
        # BOOTLOADER: offset > chip || offset + size > chip
        if offset > flash_size or offset + size > flash_size:
            raise ImageError("partition %s 0x%x+0x%x exceeds the %d-byte flash"
                             % (label, offset, size, flash_size))
        if offset < floor:
            raise ImageError("partition %s at 0x%x is below 0x%x (bootloader "
                             "and partition table)" % (label, offset, floor))
        if entry["type"] == APP_TYPE and offset % APP_ALIGN:
            raise ImageError("app partition %s at 0x%x is not 64 KiB aligned"
                             % (label, offset))
        # gen_esp32part: data offsets must be 4-byte aligned (error) and
        # should be 4 KiB aligned (deprecated warning in 4.4, error in 5.0).
        # POLICY: an error here — the bootloader and esp_partition_erase_range
        # erase whole 4 KiB sectors, so a misaligned data partition would let
        # an otadata/NVS write erase its neighbour.
        if entry["type"] != APP_TYPE and offset % SECTOR:
            raise ImageError("data partition %s at 0x%x is not 4 KiB aligned"
                             % (label, offset))
        if last is not None and offset < last["offset"] + last["size"]:
            raise ImageError("partition %s at 0x%x overlaps %s 0x%x-0x%x"
                             % (label, offset, last["label"], last["offset"],
                                last["offset"] + last["size"] - 1))
        last = entry

    otadata = [e for e in entries
               if e["type"] == DATA_TYPE and e["subtype"] == SUBTYPE_DATA_OTA]
    if len(otadata) > 1:
        raise ImageError("more than one otadata partition")
    if otadata and otadata[0]["size"] != OTADATA_SIZE:
        raise ImageError("otadata partition must be 0x2000 bytes, is 0x%x"
                         % otadata[0]["size"])
    return entries


def _decode_entry(index, raw):
    _magic, ptype, subtype, offset, size = struct.unpack_from("<HBBII", raw)
    name = raw[12:28]
    label_bytes = name.split(b"\x00", 1)[0]
    # POLICY: gen_esp32part writes ASCII names NUL-padded to 16 bytes.
    if b"\x00" in name and name[len(label_bytes):] != b"\x00" * (16 - len(label_bytes)):
        raise ImageError("partition entry %d name is not NUL padded" % index)
    try:
        label = label_bytes.decode("ascii")
    except UnicodeDecodeError:
        raise ImageError("partition entry %d name is not ASCII" % index)
    if not label or not all(0x20 < ord(c) < 0x7F for c in label):
        raise ImageError("partition entry %d has an empty or unprintable name"
                         % index)
    flags, = struct.unpack_from("<I", raw, 28)
    # POLICY: the bootloader ignores flag bits other than "encrypted"; the
    # pinned gen_esp32part emits no others.
    if flags & ~KNOWN_FLAGS:
        raise ImageError("partition %s has unknown flags 0x%08x" % (label, flags))
    return {"label": label, "type": ptype, "subtype": subtype,
            "offset": offset, "size": size, "flags": flags}


def ota_layout(entries):
    """The OTA layout the bootloader will use, validated.

    bootloader_utility_load_partition_table() files each app ota_N partition
    under bs->ota[N] and counts app_count; the selected slot is then
    (seq - 1) % app_count, indexed into bs->ota[]. Slots must therefore be
    ota_0 .. ota_(n-1) without a gap, or a sequence number maps to an empty
    slot. Returns {"slots": [entry, ...] ordered by subtype, "otadata": entry,
    "factory": entry or None}.
    """
    apps = [e for e in entries if e["type"] == APP_TYPE]
    ota = [e for e in apps
           if SUBTYPE_OTA_MIN <= e["subtype"] <= SUBTYPE_OTA_MAX]
    subtypes = [e["subtype"] for e in ota]
    if len(set(subtypes)) != len(subtypes):
        raise ImageError("duplicate OTA app subtype in the partition table")
    ota.sort(key=lambda e: e["subtype"])
    expected = list(range(SUBTYPE_OTA_MIN, SUBTYPE_OTA_MIN + len(ota)))
    if subtypes and sorted(subtypes) != expected:
        raise ImageError("OTA app slots are not contiguous from ota_0 "
                         "(subtypes %s); the bootloader indexes slots by "
                         "subtype" % ", ".join("0x%02x" % s for s in sorted(subtypes)))
    if len(ota) < 2:
        raise ImageError("partition table has %d OTA app partition(s); a "
                         "two-slot OTA layout needs at least 2" % len(ota))
    for slot in ota:
        # POLICY: esp_ota_begin() erases the slot in whole 4 KiB sectors.
        if slot["size"] % SECTOR:
            raise ImageError("OTA slot %s size 0x%x is not a multiple of 4 KiB"
                             % (slot["label"], slot["size"]))
    otadata = [e for e in entries
               if e["type"] == DATA_TYPE and e["subtype"] == SUBTYPE_DATA_OTA]
    if not otadata:
        raise ImageError("OTA app slots without an otadata partition")
    nvs = [e for e in entries
           if e["type"] == DATA_TYPE and e["subtype"] == SUBTYPE_DATA_NVS]
    if not nvs:
        raise ImageError("no nvs partition (initArduino/nvs_flash_init needs one)")
    factory = [e for e in apps if e["subtype"] == SUBTYPE_FACTORY]
    return {"slots": ota, "otadata": otadata[0],
            "factory": factory[0] if factory else None}


# ── Initial otadata for a USB install (issue #48, R1) ──────────────────────
#
# A USB install writes the otadata partition fully ERASED (all 0xFF). With no
# factory app and both records erased, the pinned bootloader takes the
# initial-contents path (bootloader_utility_get_selected_boot_partition():
# "No factory image, trying OTA 0", ota_has_initial_contents) and, after
# loading ota_0, set_actual_ota_seq() writes {seq 1, VALID} into sector 0.
# That VALID record is the bootloader's own, written after a successful load.
#
# PlatformIO's boot_app0.bin is NOT that: it holds a selectable record
# {seq 1, UNDEFINED} (sector 1 {seq 0, UNDEFINED}), so the bootloader selects
# ota_0 from it and never writes VALID, and the running image reads
# UNDEFINED for good. NodeGarden therefore never ships boot_app0.bin.

def erased_otadata(entries):
    """(offset, bytes) of the erased otadata image for this partition table.

    The extent is the parsed data/ota partition's own, never a constant: the
    table must hold exactly one (a second one would make "the" otadata
    ambiguous) of the two-sector size the bootloader reads (BOOTLOADER:
    bootloader_utility_load_partition_table() rejects any other size).
    """
    otadata = [e for e in entries
               if e["type"] == DATA_TYPE and e["subtype"] == SUBTYPE_DATA_OTA]
    if len(otadata) != 1:
        raise ImageError("partition table has %d otadata partitions; an "
                         "initial otadata image needs exactly one"
                         % len(otadata))
    part = otadata[0]
    if part["size"] != OTADATA_SIZE:
        raise ImageError("otadata partition %s is 0x%x bytes; the bootloader "
                         "reads exactly 0x%x" % (part["label"], part["size"],
                                                  OTADATA_SIZE))
    if part["offset"] % SECTOR:
        raise ImageError("otadata partition %s at 0x%x is not sector aligned"
                         % (part["label"], part["offset"]))
    return part["offset"], b"\xff" * part["size"]


# ── Application image (esp_app_format.h, esp_image_format.c) ───────────────

ESP_IMAGE_MAGIC = 0xE9
ESP_CHECKSUM_MAGIC = 0xEF
ESP_CHIP_ID_ESP32 = 0x0000           # CONFIG_IDF_FIRMWARE_CHIP_ID
IMAGE_HEADER_SIZE = 24               # esp_image_header_t
SEGMENT_HEADER_SIZE = 8              # esp_image_segment_header_t
DIGEST_SIZE = 32
MAX_SEGMENTS = 16                    # ESP_IMAGE_MAX_SEGMENTS
SIXTEEN_MB = 0x1000000
MMU_PAGE = 0x10000                   # SPI_FLASH_MMU_PAGE_SIZE
APP_DESC_MAGIC = 0xABCD5432          # ESP_APP_DESC_MAGIC_WORD
APP_DESC_SIZE = 256                  # sizeof(esp_app_desc_t)
# should_load(): an unmapped segment below this address is "reserved for
# non-loaded addresses" (0x0 padding block, 0x4 reserved for an MD5 block).
# The bootloader checksums and hashes its bytes but never places them and
# never applies verify_load_addresses() to it.
NON_LOADED_LIMIT = 0x10000000

# soc/esp32/include/soc/soc.h (pinned package)
SOC_DROM_LOW, SOC_DROM_HIGH = 0x3F400000, 0x3F800000
SOC_IROM_LOW, SOC_IROM_HIGH = 0x400D0000, 0x40400000
SOC_DRAM_LOW, SOC_DRAM_HIGH = 0x3FFAE000, 0x40000000
SOC_IRAM_LOW, SOC_IRAM_HIGH = 0x40080000, 0x400A0000
SOC_RTC_IRAM_LOW, SOC_RTC_IRAM_HIGH = 0x400C0000, 0x400C2000
SOC_RTC_DRAM_LOW, SOC_RTC_DRAM_HIGH = 0x3FF80000, 0x3FF82000
SOC_RTC_DATA_LOW, SOC_RTC_DATA_HIGH = 0x50000000, 0x50002000
SOC_DIRAM_IRAM_LOW, SOC_DIRAM_IRAM_HIGH = 0x400A0000, 0x400C0000
SOC_DIRAM_DRAM_LOW, SOC_DIRAM_DRAM_HIGH = 0x3FFE0000, 0x40000000
# SOC_DIRAM_INVERTED is 1 on ESP32.

# Regions the 2nd-stage bootloader itself occupies while it loads the app
# (verify_load_addresses: _dram_start.._dram_end, _loader_text_start..end).
# Symbols of the pinned bootloader_dio_40m.elf; a hub test re-reads them from
# the ELF whenever the pinned toolchain is available.
BOOTLOADER_DRAM = (0x3FFF0000, 0x3FFF04D0)
BOOTLOADER_LOADER_TEXT = (0x40078000, 0x4007B3AF)


def _in(addr, low, high):
    return low <= addr < high


def _overlap(a_start, a_end, b_start, b_end):
    # bootloader_util_regions_overlap(): half-open intervals
    return a_end > b_start and b_end > a_start


def _should_map(addr):
    return _in(addr, SOC_IROM_LOW, SOC_IROM_HIGH) or _in(addr, SOC_DROM_LOW, SOC_DROM_HIGH)


def _diram_dram_to_iram(addr):
    return SOC_DIRAM_IRAM_LOW + (SOC_DIRAM_DRAM_HIGH - addr) - 4


def _diram_iram_to_dram(addr):
    return SOC_DIRAM_DRAM_LOW + (SOC_DIRAM_IRAM_HIGH - addr) - 4


def load_address_problem(start, end, no_recurse=False):
    """verify_load_addresses() of the pinned bootloader, minus the stack test.

    Returns None when [start, end) is a loadable region, else the
    bootloader's own reason string.
    """
    if end == start:
        return None
    last = end - 1
    if _in(start, SOC_DRAM_LOW, SOC_DRAM_HIGH) and _in(last, SOC_DRAM_LOW, SOC_DRAM_HIGH):
        # (The "overlaps bootloader stack" test needs the run-time SP and is
        # left to the bootloader; see the module header.)
        if _overlap(BOOTLOADER_DRAM[0], BOOTLOADER_DRAM[1], start, end):
            return "overlaps bootloader data"
        if not no_recurse and _overlap(SOC_DIRAM_DRAM_LOW, SOC_DIRAM_DRAM_HIGH, start, end):
            lo = _diram_dram_to_iram(start if _in(start, SOC_DIRAM_DRAM_LOW, SOC_DIRAM_DRAM_HIGH)
                                     else SOC_DIRAM_DRAM_LOW)
            hi = _diram_dram_to_iram(end if _in(last, SOC_DIRAM_DRAM_LOW, SOC_DIRAM_DRAM_HIGH)
                                     else SOC_DIRAM_DRAM_HIGH)
            return load_address_problem(min(lo, hi), max(lo, hi), True)
        return None
    if _in(start, SOC_IRAM_LOW, SOC_IRAM_HIGH) and _in(last, SOC_IRAM_LOW, SOC_IRAM_HIGH):
        if _overlap(BOOTLOADER_LOADER_TEXT[0], BOOTLOADER_LOADER_TEXT[1], start, end):
            return "overlaps loader IRAM"
        if not no_recurse and _overlap(SOC_DIRAM_IRAM_LOW, SOC_DIRAM_IRAM_HIGH, start, end):
            lo = _diram_iram_to_dram(start if _in(start, SOC_DIRAM_IRAM_LOW, SOC_DIRAM_IRAM_HIGH)
                                     else SOC_DIRAM_IRAM_LOW)
            hi = _diram_iram_to_dram(end if _in(last, SOC_DIRAM_IRAM_LOW, SOC_DIRAM_IRAM_HIGH)
                                     else SOC_DIRAM_IRAM_HIGH)
            return load_address_problem(min(lo, hi), max(lo, hi), True)
        return None
    for low, high in ((SOC_RTC_IRAM_LOW, SOC_RTC_IRAM_HIGH),
                      (SOC_RTC_DRAM_LOW, SOC_RTC_DRAM_HIGH),
                      (SOC_RTC_DATA_LOW, SOC_RTC_DATA_HIGH)):
        if _in(start, low, high) and _in(last, low, high):
            return None
    return "bad load address range"


def inspect_app_image(payload):
    """Validate one ESP32 application image that is exactly `payload`.

    BOOTLOADER (esp_image_format.c): magic, chip id, segment count, segment
    length alignment and bound, flash-to-MMU-page alignment of mapped
    segments, loadable addresses of loaded segments (should_load(): unmapped
    and at or above NON_LOADED_LIMIT), the checksum byte at the 16-byte padded
    end, and — when the header says one is appended — the SHA-256 over
    everything before it.

    IDF-API: segment 0's data starts with the esp_app_desc_t magic word.
    bootloader_common_get_partition_description() /
    esp_ota_get_partition_description() read the descriptor at exactly that
    file position (header + first segment header) and return
    ESP_ERR_NOT_FOUND otherwise. The pinned bootloader itself reads it only
    with CONFIG_BOOTLOADER_APP_ANTI_ROLLBACK, which is off, so an image
    without one would still boot; the gate refuses it because it is not an
    IDF application.

    POLICY:
      * segment 0 must load into mapped DROM. IDF does not check where the
        descriptor's segment loads; its linker script places .flash.appdesc
        first in DROM, so every framework application has it there, and a
        bootloader image (segment 0 in its own DRAM) is named as such;
      * the digest must be present (hash_appended=1), so esp_ota_end() and the
        bootloader can detect corruption;
      * the image must end exactly at the end of the file, so the artifact
        SHA-256 covers the whole image;
      * no non-loaded segment (unmapped, below NON_LOADED_LIMIT). IDF accepts
        one — should_load() skips it, so its address is never checked — and
        the pinned esptool's elf2image emits a zero-address padding segment
        when no RAM segment can fill an MMU alignment gap, or for secure
        padding. No NodeGarden build has one (a hub test pins that for the
        seed). The supported candidate profile is therefore: every segment
        mapped (DROM/IROM) or loaded into IRAM/DRAM/RTC memory, so a
        candidate holds no bytes the bootloader would carry but never place.
        A future build that does emit one fails closed here, by name;
        admitting it is a reviewed change, not a silent widening (F1-A1
        final review L1).
    A bootloader image fails the IDF-API rule, the DROM policy and the
    BOOTLOADER load-address rule (it loads into the bootloader's own RAM).
    """
    if len(payload) < IMAGE_HEADER_SIZE:
        raise ImageError("image shorter than its %d-byte header" % IMAGE_HEADER_SIZE)
    (magic, segment_count, spi_mode, spi_size_freq, entry, _wp_pin,
     _drv0, _drv1, _drv2, chip_id, min_chip_rev, min_rev_full, max_rev_full,
     _reserved, hash_appended) = struct.unpack_from("<BBBBIBBBBHBHH4sB", payload, 0)
    if magic != ESP_IMAGE_MAGIC:
        raise ImageError("bad image magic 0x%02x (expected 0x%02x)"
                         % (magic, ESP_IMAGE_MAGIC))
    if chip_id != ESP_CHIP_ID_ESP32:
        raise ImageError("image chip id 0x%04x is not ESP32 (0x%04x)"
                         % (chip_id, ESP_CHIP_ID_ESP32))
    if segment_count > MAX_SEGMENTS:
        raise ImageError("segment count %d exceeds max %d"
                         % (segment_count, MAX_SEGMENTS))
    if segment_count == 0:
        raise ImageError("image has no segments, so no application descriptor")
    if hash_appended != 1:
        raise ImageError("image carries no appended SHA-256 digest (hash_appended"
                         "=%d); the bootloader and esp_ota_end() could not "
                         "verify it" % hash_appended)

    pos = IMAGE_HEADER_SIZE
    checksum = ESP_CHECKSUM_MAGIC
    segments = []
    for index in range(segment_count):
        if pos + SEGMENT_HEADER_SIZE > len(payload):
            raise ImageError("segment %d header runs past the end" % index)
        load_addr, data_len = struct.unpack_from("<II", payload, pos)
        data_offs = pos + SEGMENT_HEADER_SIZE
        # verify_segment_header()
        if data_len % 4 or data_len >= SIXTEEN_MB:
            raise ImageError("segment %d has invalid length 0x%x" % (index, data_len))
        mapped = _should_map(load_addr)
        # App partitions start on a 64 KiB boundary (enforced in the table),
        # so the flash address and the image offset agree modulo the page.
        if mapped and data_offs % MMU_PAGE != load_addr % MMU_PAGE:
            raise ImageError("segment %d load address 0x%08x does not match its "
                             "flash offset 0x%x modulo the 64 KiB MMU page"
                             % (index, load_addr, data_offs))
        if not mapped and load_addr < NON_LOADED_LIMIT:
            # POLICY (see docstring): valid for IDF, outside the profile.
            raise ImageError("segment %d at 0x%08x is a non-loaded (padding/reserved) "
                             "segment: valid for ESP-IDF, refused by NodeGarden "
                             "policy (every candidate segment must be mapped or "
                             "loaded)" % (index, load_addr))
        if not mapped:
            # BOOTLOADER: verify_load_addresses() for every loaded segment
            problem = load_address_problem(load_addr, load_addr + data_len)
            if problem:
                raise ImageError("segment %d 0x%08x-0x%08x invalid: %s"
                                 % (index, load_addr, load_addr + data_len, problem))
        if data_offs + data_len > len(payload):
            raise ImageError("segment %d data runs past the end" % index)
        for byte in payload[data_offs:data_offs + data_len]:
            checksum ^= byte
        segments.append({"load_addr": load_addr, "data_len": data_len,
                         "offset": data_offs, "mapped": mapped})
        pos = data_offs + data_len

    first = segments[0]
    # POLICY (see docstring): the descriptor segment is DROM in every
    # framework application.
    if not _in(first["load_addr"], SOC_DROM_LOW, SOC_DROM_HIGH):
        raise ImageError("segment 0 loads to 0x%08x, not mapped DROM: this is "
                         "not an application image (bootloader?)" % first["load_addr"])
    # IDF-API: esp_app_desc_t at the start of segment 0's data
    if first["data_len"] < APP_DESC_SIZE:
        raise ImageError("segment 0 is too short for an application descriptor")
    desc_magic, secure_version = struct.unpack_from("<II", payload, first["offset"])
    if desc_magic != APP_DESC_MAGIC:
        raise ImageError("no application descriptor (magic 0x%08x, expected "
                         "0x%08x) at the start of segment 0"
                         % (desc_magic, APP_DESC_MAGIC))
    desc = payload[first["offset"]:first["offset"] + APP_DESC_SIZE]

    # process_checksum(): one checksum byte, then pad to 16 bytes.
    pos = (pos + 1 + 15) & ~15
    if pos > len(payload):
        raise ImageError("image truncated before its checksum")
    if payload[pos - 1] != checksum:
        raise ImageError("image checksum mismatch (stored 0x%02x, computed 0x%02x)"
                         % (payload[pos - 1], checksum))
    if pos + DIGEST_SIZE > len(payload):
        raise ImageError("appended SHA-256 digest is truncated")
    digest = payload[pos:pos + DIGEST_SIZE]
    if hashlib.sha256(payload[:pos]).digest() != digest:
        raise ImageError("appended SHA-256 digest does not match the image")
    pos += DIGEST_SIZE
    if pos != len(payload):
        raise ImageError("%d trailing byte(s) after the image; the file must be "
                         "exactly one image" % (len(payload) - pos))
    return {
        "segments": segment_count,
        "segment_table": segments,
        "entry": entry,
        "spi_mode": spi_mode,
        "spi_size_freq": spi_size_freq,
        "min_chip_rev": min_chip_rev,
        "min_chip_rev_full": min_rev_full,
        "max_chip_rev_full": max_rev_full,
        "hash_appended": True,
        "digest_ok": True,
        "image_length": pos,
        "app_desc": {
            "secure_version": secure_version,
            "version": _cstr(desc[16:48]),
            "project_name": _cstr(desc[48:80]),
            "idf_ver": _cstr(desc[112:144]),
            "app_elf_sha256": desc[144:176].hex(),
        },
    }


def _cstr(raw):
    return raw.split(b"\x00", 1)[0].decode("utf-8", "replace")


def check_candidate(payload, partition_blob, flash_size):
    """The whole slot gate: a valid app image that fits every OTA slot of a
    valid table. Returns a summary; raises ImageError."""
    image = inspect_app_image(payload)
    layout = ota_layout(parse_partition_table(partition_blob, flash_size))
    smallest = min(layout["slots"], key=lambda e: e["size"])
    size = len(payload)
    if size > smallest["size"]:
        raise ImageError("application is %d bytes, %d over the smallest OTA slot "
                         "%s (%d bytes)" % (size, size - smallest["size"],
                                            smallest["label"], smallest["size"]))
    return {
        "size": size,
        "slot_label": smallest["label"],
        "slot_size": smallest["size"],
        "free": smallest["size"] - size,
        "used_fraction": size / float(smallest["size"]),
        "slots": [(e["label"], e["offset"], e["size"]) for e in layout["slots"]],
        "image": image,
    }


# ── Build identity record (src/build_identity.cpp) ─────────────────────────
#
# The firmware embeds exactly one record "NGFWID1|<FW_VERSION>|<FW_BUILD_HASH>|"
# followed by NUL, compiled from the same macros every reporting site uses.
# The build reads it back out of the final .bin, so what the manifest and the
# build log claim is checked against the bytes, not against the build
# environment that was supposed to produce them.

IDENTITY_PREFIX = b"NGFWID1|"
_IDENTITY = re.compile(rb"NGFWID1\|([!-{}~]{1,64})\|([!-{}~]{1,128})\|\x00")


def embedded_identity(payload):
    """(fw_version, fw_build_hash) from the image's single identity record."""
    if payload.count(IDENTITY_PREFIX) != 1:
        raise ImageError("image has %d build identity records, expected exactly "
                         "1" % payload.count(IDENTITY_PREFIX))
    match = _IDENTITY.search(payload)
    if not match:
        raise ImageError("build identity record is malformed")
    return match.group(1).decode("ascii"), match.group(2).decode("ascii")


def check_identity(payload, version, build_hash):
    """The image must embed exactly the identity the build claims."""
    embedded = embedded_identity(payload)
    if embedded != (version, build_hash):
        raise ImageError("image embeds version %r / build %r but this build "
                         "claims %r / %r — an identity macro was overridden"
                         % (embedded[0], embedded[1], version, build_hash))
    return embedded


# ── NGFWID2 (OTA F1-B0 §10.3, decision D-8) ─────────────────────────────────
#
# F1-B images embed, next to the NGFWID1 record above (kept: the F1-A1 export
# and provenance contract reads it), exactly one
#   NGFWID2|<version>|<build_hash>|target=<t>|session=<set>|ota=<set>|jr=<set>|jw=<set>|dv=<0|1>|\0
# compiled by src/build_identity.cpp. The node's executor reads it from a
# candidate (D5: labels and target equal the bound ones; D6: every set holds
# 1 and dv = 1, i.e. the image does not confirm itself). It is a claim about
# the bytes it sits in, never an attestation. <version> / <build_hash> are the
# v1 label domains (§4.2.3), <t> a target, each <set> 1..4 distinct ascending
# decimal values 1..255 without leading zeros. The same grammar is enforced by
# the firmware port (src/ota/candidate_image.cpp).

IDENTITY2_PREFIX = b"NGFWID2|"
_VER = rb"(?:[1-9][0-9]{0,2})"
_SET = rb"(" + _VER + rb"(?:," + _VER + rb"){0,3})"
_IDENTITY2 = re.compile(
    rb"NGFWID2\|([0-9A-Za-z][0-9A-Za-z._+-]{0,31})\|([0-9A-Za-z][0-9A-Za-z._+-]{0,39})"
    rb"\|target=([a-z0-9_]{1,16})"
    rb"\|session=" + _SET + rb"\|ota=" + _SET + rb"\|jr=" + _SET + rb"\|jw=" + _SET + rb"\|dv=([01])\|\x00")

# This firmware's compiled protocol constants (§0.5 item 1: protocol
# version 1 only, every supports.* is [1]).
COMPILED_SETS = {"session": (1,), "ota": (1,), "jr": (1,), "jw": (1,)}


def _ver_set(text):
    values = tuple(int(v) for v in text.split(","))
    if any(v > 255 for v in values) or list(values) != sorted(set(values)):
        raise ImageError("NGFWID2 set %r is not 1-4 distinct ascending values "
                         "1..255" % text)
    return values


def embedded_identity_v2(payload):
    """The image's single NGFWID2 record as a dict; raises ImageError."""
    count = payload.count(IDENTITY2_PREFIX)
    if count != 1:
        raise ImageError("image has %d NGFWID2 identity records, expected "
                         "exactly 1" % count)
    match = _IDENTITY2.search(payload)
    if not match:
        raise ImageError("NGFWID2 identity record is malformed")
    g = [x.decode("ascii") for x in match.groups()]
    return {"version": g[0], "build_hash": g[1], "target": g[2],
            "session": _ver_set(g[3]), "ota": _ver_set(g[4]),
            "jr": _ver_set(g[5]), "jw": _ver_set(g[6]), "dv": int(g[7])}


def check_identity_v2(payload, version, build_hash, target, dv):
    """The NGFWID2 record must match the build's claimed labels, its target,
    its deferred-validation setting and the compiled protocol sets (D-8)."""
    rec = embedded_identity_v2(payload)
    want = {"version": version, "build_hash": build_hash, "target": target, "dv": dv}
    want.update(COMPILED_SETS)
    for key, value in want.items():
        if rec[key] != value:
            raise ImageError("NGFWID2 %s is %r but this build declares %r"
                             % (key, rec[key], value))
    return rec


_FW_VERSION =re.compile(r'^\s*#\s*define\s+FW_VERSION\s+"([^"\\]*)"\s*$', re.M)


def read_fw_version(config_h_text):
    """FW_VERSION exactly as include/config.h defines it (single definition)."""
    found = _FW_VERSION.findall(config_h_text)
    if len(found) != 1:
        raise ImageError("include/config.h must define FW_VERSION exactly once "
                         "as a string literal, found %d" % len(found))
    return found[0]
