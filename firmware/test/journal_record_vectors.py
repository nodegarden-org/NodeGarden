#!/usr/bin/env python3
"""Golden NGJ1 journal records for test/test_journal_record.cpp (F1-B1C).

    python3 test/journal_record_vectors.py           rewrite test/vectors/ngj1_records.txt
    python3 test/journal_record_vectors.py --check   fail if the file is not current

(run from firmware/). This is an independent derivation of the record bytes:
the layout below is transcribed from the §7.2 table of
docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md, fields are packed with
`struct` at their contract offsets, and the CRC is `zlib.crc32` (IEEE 802.3).
Token codes come from the Hub's TOKENS tables (hub/nodegarden/ota/protocol.py),
numbered 1, 2, ... in token order as firmware/src/ota/codes.h documents; the
codes §7.2 / §7.2.1 fix are written here as literals. Nothing is taken from
the C++ codec.

Each vector line is `name class check mark hex`: the class and first failing
check the decoder must report (the names of journal_record.cpp), and the
§5.5.4 surviving-mark evidence survivingMark() must report (`-` = absent).
For a valid record the C++ test also rebuilds it field by field and compares
the encoded bytes.

Envelope (closed-Alpha v1 decision, F1-B1C R-01): magic "NGJ1", schema at 4,
u16 rec_len at 6 equal to the blob length, CRC-32 over all bytes before the
final four, stored there. Framing or CRC wrong: bad. Framed schema > 1 / < 1:
future / past, nothing else read. Framed schema 1: a record only at 752
bytes, else invalid1/size. The mark (132-135) is evidence only for framed
schema 1 with all four bytes before the CRC trailer (length >= 140).
"""

import importlib.util
import struct
import sys
import zlib
from pathlib import Path

FIRMWARE = Path(__file__).resolve().parents[1]
OUT = FIRMWARE / "test" / "vectors" / "ngj1_records.txt"
PROTOCOL = FIRMWARE.parent / "hub" / "nodegarden" / "ota" / "protocol.py"


def _tokens():
    spec = importlib.util.spec_from_file_location("ngota_protocol", PROTOCOL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # protocol.py's dataclasses look themselves up here
    spec.loader.exec_module(mod)
    return mod.TOKENS


TOKENS = _tokens()


def code(table, token):
    """codes.h numbering of the §4.2.3 tables: 1-based token position."""
    return TOKENS[table].index(token) + 1


# §7.2.1 codes, as literals from the contract.
PHASE = {"none": 0, "admit_requested": 1, "authorized": 2, "verified": 3, "selected": 4, "trial": 5,
         "confirmed": 6, "done_failed": 7, "done_rolled_back": 8, "unresolved": 9}
OTA = {"new": 1, "pending_verify": 2, "valid": 3, "invalid": 4, "aborted": 5, "undefined": 6, "other": 7}
OUTCOME = {"none": 0, "failed": 1, "rolled_back": 2, "confirmed": 3, "unresolved": 4, "operator_cleared": 5}
KIND = {"empty": 0, "accepted": 1, "installed": 2, "failed": 3, "confirmed": 4, "rolled_back": 5}
SUBTYPE = {"ota_0": 0x10, "ota_1": 0x11}           # ESP-IDF app subtypes (partitions.csv)
OFFSET = {"ota_0": 0x10000, "ota_1": 0x150000}     # partitions.csv app0 / app1

# phase tokens of §4.2.3 must be the §7.2.1 codes 1..9
assert all(PHASE[t] == code("phase", t) for t in TOKENS["phase"])

# §7.2 layout: name -> (offset, struct format). Reserved bytes are absent and
# stay zero; slot8 is (subtype at +0, offset at +4).
LAYOUT = {
    "record_seq": (8, "<I"), "life_flags": (16, "<H"),
    "assoc_generation": (20, "16s"), "assoc_ordinal": (36, "<I"), "assoc_grant_rev": (40, "<I"),
    "baseline_id": (44, "16s"), "baseline_floor": (60, "<I"),
    "fence_generation": (64, "16s"), "fence_ordinal": (80, "<I"),
    "last_running_sha256": (84, "32s"), "last_running_len": (116, "<I"), "last_running_slot": (120, "B"),
    "hw_op_seq": (132, "<I"), "last_command_id": (136, "8s"), "last_op_seq": (144, "<I"),
    "last_outcome": (148, "B"), "last_reason": (149, "B"),
    "phase": (152, "B"), "entry_phase": (153, "B"), "unres_reason": (154, "B"),
    "txn_generation": (156, "16s"), "txn_ordinal": (172, "<I"), "command_id": (176, "8s"),
    "op_seq": (184, "<I"), "fingerprint": (188, "32s"), "admission_id": (220, "16s"),
    "admission_nonce": (236, "16s"), "session_nonce": (252, "16s"), "admit_boot_id": (268, "16s"),
    "artifact_sha256": (284, "32s"), "artifact_size": (316, "<I"),
    "target_version": (320, "32s"), "target_build_hash": (352, "40s"),
    "source_subtype": (392, "B"), "source_offset": (396, "<I"),
    "dest_subtype": (400, "B"), "dest_offset": (404, "<I"),
    "source_sha256": (408, "32s"), "source_len": (440, "<I"),
    "source_version": (444, "32s"), "source_build_hash": (476, "40s"),
    "snap_seq0": (516, "<I"), "snap_seq1": (520, "<I"), "pred_seq": (524, "<I"),
    "snap_state0": (528, "B"), "snap_state1": (529, "B"), "snap_flags": (530, "B"),
    "trial_boot_id": (532, "16s"),
}
SLOTS = (552, 616, 680)
SLOT_LAYOUT = {"kind": (0, "B"), "flags": (1, "B"), "reason": (2, "B"), "aux8": (3, "B"), "aux32": (4, "<I"),
               "event_boot_id": (8, "16s"), "reset_reason": (24, "B"), "payload_sha256": (32, "32s")}
SIZE, CRC_AT = 752, 748
MARK_AT = 132


def pat(seed, n):
    """Deterministic non-zero bytes; test_journal_record.cpp has the same pat()."""
    return bytes(((seed + i) % 255) + 1 for i in range(n))


def label(text, n):
    return text.encode("ascii").ljust(n, b"\0")


def build(fields, slots=(None, None, None)):
    rec = bytearray(SIZE)
    rec[0:4] = b"NGJ1"
    rec[4] = 1
    struct.pack_into("<H", rec, 6, SIZE)
    for name, value in fields.items():
        off, fmt = LAYOUT[name]
        struct.pack_into(fmt, rec, off, value)
    for base, slot in zip(SLOTS, slots):
        for name, value in (slot or {}).items():
            off, fmt = SLOT_LAYOUT[name]
            struct.pack_into(fmt, rec, base + off, value)
    return seal(rec)


def seal(rec):
    rec = bytearray(rec)
    struct.pack_into("<I", rec, len(rec) - 4, zlib.crc32(bytes(rec[:-4])))
    return bytes(rec)


def frame(schema, n, mark=None):
    """A framed, sealed n-byte blob: header, optional mark at 132, zeros."""
    rec = bytearray(n)
    rec[0:4] = b"NGJ1"
    rec[4] = schema
    struct.pack_into("<H", rec, 6, n)
    if mark is not None:
        struct.pack_into("<I", rec, MARK_AT, mark)
    return seal(rec)


def mark_evidence(blob):
    """The surviving mark the envelope decision exposes, or '-'."""
    n = len(blob)
    if n < 16 or blob[:4] != b"NGJ1" or struct.unpack_from("<H", blob, 6)[0] != n:
        return "-"
    if zlib.crc32(blob[:-4]) != struct.unpack_from("<I", blob, n - 4)[0]:
        return "-"
    if blob[4] != 1 or MARK_AT + 4 > n - 4:
        return "-"
    return str(struct.unpack_from("<I", blob, MARK_AT)[0])


# ---- the records ---------------------------------------------------------

def idle(**over):
    f = {"record_seq": 2, "assoc_generation": pat(1, 16), "assoc_ordinal": 3, "assoc_grant_rev": 9,
         "baseline_id": pat(2, 16), "baseline_floor": 4, "last_running_sha256": pat(3, 32),
         "last_running_len": 1055952, "last_running_slot": 0, "hw_op_seq": 4}
    f.update(over)
    return f


def snapshot_first_usb():
    # sector 0 {1, valid} (B-4 first boot), sector 1 blank; source ota_0,
    # dest ota_1: active sector 0, pred_sector 1, pred_seq 2 (B-5).
    return {"snap_seq0": 1, "snap_state0": OTA["valid"], "snap_seq1": 0, "snap_state1": 0,
            "snap_flags": 0x01 | 0x08 | 0x10, "pred_seq": 2}


def txn(phase, **over):
    f = idle(hw_op_seq=5)
    f.update({"phase": PHASE[phase], "txn_generation": pat(1, 16), "txn_ordinal": 3, "command_id": pat(10, 8),
              "op_seq": 5, "fingerprint": pat(11, 32), "admission_nonce": pat(13, 16),
              "session_nonce": pat(14, 16), "admit_boot_id": pat(15, 16), "artifact_sha256": pat(16, 32),
              "artifact_size": 1100000, "target_version": label("0.4.0-alpha.3", 32),
              "target_build_hash": label("859c94d", 40), "source_subtype": SUBTYPE["ota_0"],
              "source_offset": OFFSET["ota_0"], "dest_subtype": SUBTYPE["ota_1"],
              "dest_offset": OFFSET["ota_1"], "source_sha256": pat(3, 32), "source_len": 1055952,
              "source_version": label("0.4.0-alpha.2", 32), "source_build_hash": label("a937489-dirty", 40)})
    f.update(snapshot_first_usb())
    if PHASE[phase] >= PHASE["authorized"] and phase not in ("done_failed",):
        f["admission_id"] = pat(12, 16)
    f.update(over)
    return f


def ev(kind, boot, **over):
    s = {"kind": KIND[kind], "event_boot_id": boot, "payload_sha256": pat(40 + KIND[kind], 32)}
    s.update(over)
    return s


ADMIT = pat(15, 16)
TRIAL = pat(20, 16)
ACC = ev("accepted", ADMIT)
INS = ev("installed", ADMIT)
CONF = ev("confirmed", TRIAL, aux8=OTA["valid"], reset_reason=code("reset_reason", "sw"))
RB = ev("rolled_back", pat(21, 16), reason=code("rollback_reason", "trial_reset"), aux8=OTA["aborted"])


def vectors():
    v = []

    def add(name, cls, check, rec, mark=None):
        got = mark_evidence(rec)
        assert mark is None or str(mark) == got, (name, mark, got)
        v.append((name, cls, check, got, rec))

    # -- valid (exact bytes are also rebuilt by the C++ test) --
    add("idle_i1", "valid1", "ok",
        build(idle(record_seq=1, life_flags=0x0001, hw_op_seq=0, baseline_floor=0)))
    add("idle_tombstone_fenced", "valid1", "ok",
        build(idle(life_flags=0x0002 | 0x0008, fence_generation=pat(30, 16), fence_ordinal=7,
                   last_running_slot=1, hw_op_seq=6, last_command_id=pat(10, 8), last_op_seq=6,
                   last_outcome=OUTCOME["failed"], last_reason=code("failed_reason", "checksum_mismatch"))))
    add("admit_requested_e0", "valid1", "ok", build(txn("admit_requested")))
    add("authorized_e1", "valid1", "ok", build(txn("authorized"), (ACC, None, None)))
    add("trial_e2", "valid1", "ok", build(txn("trial", trial_boot_id=TRIAL), (ACC, INS, None)))
    add("confirmed_e3c_t16", "valid1", "ok",
        build(txn("confirmed", trial_boot_id=TRIAL, assoc_generation=pat(50, 16), assoc_ordinal=4),
              (ACC, INS, CONF)))
    add("done_rolled_back_e3r", "valid1", "ok",
        build(txn("done_rolled_back", trial_boot_id=TRIAL), (ACC, INS, RB)))
    add("done_failed_e3fa", "valid1", "ok",
        build(txn("done_failed"),
              (None, None, ev("failed", ADMIT, flags=1, aux8=code("failed_phase", "admission"),
                               reason=code("failed_reason", "not_authorized")))))
    add("done_failed_e3fp", "valid1", "ok",
        build(txn("done_failed", admission_id=pat(12, 16)),
              (ACC, None, ev("failed", pat(22, 16), flags=1, aux8=code("failed_phase", "verify"),
                              reason=code("failed_reason", "checksum_mismatch"), aux32=1100000))))
    add("unresolved_rd1", "valid1", "ok",
        build(txn("unresolved", entry_phase=PHASE["done_rolled_back"],
                  unres_reason=code("unresolved_reason", "journal_degraded"), trial_boot_id=TRIAL,
                  admission_id=pat(12, 16)), (ACC, INS, RB)))
    # sequence reuse after a rollback: {1 valid, 2 aborted} -> ota_1 again gets 2
    add("seq_reuse_admit", "valid1", "ok",
        build(txn("admit_requested", snap_seq1=2, snap_state1=OTA["aborted"], snap_flags=0x01 | 0x02 | 0x10,
                  pred_seq=2)))
    # boundaries: record_seq max, every counter at its top, full-width labels,
    # source ota_1 active in sector 1, dest ota_0 -> pred_sector 0
    top = 0xFFFFFFFF
    add("boundary_max", "valid1", "ok",
        build(txn("admit_requested", record_seq=0xFFFFFFFE, assoc_ordinal=top, txn_ordinal=top,
                  hw_op_seq=top, op_seq=top, baseline_floor=top, artifact_size=top,
                  target_version=b"V" * 32, target_build_hash=b"b" * 40, source_version=b"9" * 32,
                  source_build_hash=b"x" * 40, source_subtype=SUBTYPE["ota_1"], source_offset=OFFSET["ota_1"],
                  dest_subtype=SUBTYPE["ota_0"], dest_offset=OFFSET["ota_0"],
                  snap_seq0=0xFFFFFFFD, snap_state0=OTA["aborted"], snap_seq1=0xFFFFFFFE,
                  snap_state1=OTA["valid"], snap_flags=0x01 | 0x02, pred_seq=0xFFFFFFFF)))

    # -- integrity (§7.4 BAD / FUTURE / PAST) --
    good = build(txn("admit_requested"))
    add("bad_short", "bad", "short", good[:15])
    add("bad_magic", "bad", "magic", seal(b"NGJ2" + good[4:-4] + b"\0\0\0\0"))
    add("bad_length_field", "bad", "length", seal(good[:6] + struct.pack("<H", 751) + good[8:]))
    add("bad_truncated", "bad", "length", good[:751])
    add("bad_oversized", "bad", "length", good + b"\0")
    add("bad_crc", "bad", "crc", good[:-1] + bytes([good[-1] ^ 0x01]))
    add("bad_bitflip", "bad", "crc", good[:300] + bytes([good[300] ^ 0x80]) + good[301:])
    add("future_schema2", "future", "ok", seal(good[:4] + b"\x02" + good[5:]), mark="-")
    big = bytearray(800)
    big[0:6] = b"NGJ1\x02\x00"
    struct.pack_into("<H", big, 6, 800)
    add("future_schema2_800", "future", "ok", seal(big))
    add("past_schema0", "past", "ok", seal(good[:4] + b"\x00" + good[5:]), mark="-")
    long1 = bytearray(good[:-4] + bytes(12))
    struct.pack_into("<H", long1, 6, 760)
    add("invalid1_size_760", "invalid1", "size", seal(long1), mark=5)

    # -- envelope contrasts (R-01): fixed §7.2 CRC vs. tail CRC, mark cover --
    fixed = bytearray(good + bytes(8))  # rec_len 760, right CRC at 748 only
    struct.pack_into("<H", fixed, 6, 760)
    struct.pack_into("<I", fixed, CRC_AT, zlib.crc32(bytes(fixed[:CRC_AT])))
    add("env_760_fixed_crc_only", "bad", "crc", bytes(fixed), mark="-")
    tail = bytearray(fixed)
    tail[CRC_AT:CRC_AT + 4] = b"BAD!"  # wrong at 748, right tail CRC at 756
    add("env_760_tail_crc_bad_748", "invalid1", "size", seal(tail), mark=5)
    add("env_140_mark_covered", "invalid1", "size", frame(1, 140, 99), mark=99)
    add("env_139_mark_uncovered", "invalid1", "size", frame(1, 139, 99), mark="-")
    add("env_136_mark_is_crc", "invalid1", "size", frame(1, 136), mark="-")
    add("env_16_minimal", "invalid1", "size", frame(1, 16), mark="-")
    wrong_len = bytearray(frame(1, 140, 99))
    struct.pack_into("<H", wrong_len, 6, 141)
    add("env_140_wrong_rec_len", "bad", "length", seal(wrong_len), mark="-")
    m140 = frame(1, 140, 99)
    add("env_140_crc_wrong", "bad", "crc", m140[:-1] + bytes([m140[-1] ^ 0x01]), mark="-")
    add("env_future_140_mark_bytes", "future", "ok", frame(2, 140, 99), mark="-")
    add("env_past_140_mark_bytes", "past", "ok", frame(0, 140, 99), mark="-")
    add("env_future_16", "future", "ok", frame(255, 16), mark="-")
    f2 = frame(2, 140, 99)
    add("env_future_crc_wrong", "bad", "crc", f2[:100] + bytes([f2[100] ^ 0x04]) + f2[101:], mark="-")
    p0 = frame(0, 752, 99)
    add("env_past_752_crc_wrong", "bad", "crc", p0[:-4] + b"\0\0\0\0", mark="-")

    # -- semantic (INVALID1) --
    def poke(rec, off, value):
        return seal(rec[:off] + bytes([value]) + rec[off + 1:])

    idle_rec = build(idle())
    add("v1_reserved_hdr5", "invalid1", "V1_reserved", poke(idle_rec, 5, 1))
    add("v1_reserved_744", "invalid1", "V1_reserved", poke(idle_rec, 744, 1))
    add("v1_label_after_nul", "invalid1", "V1_label", poke(good, 320 + 20, ord("x")))
    add("v7_none_stray_slot3", "invalid1", "V7", poke(idle_rec, 680 + 40, 1))
    add("v9_empty_slot_payload", "invalid1", "V9", poke(good, 616 + 40, 1))
    add("v14_confirmed_on_admit_boot", "invalid1", "V14",
        build(txn("confirmed", trial_boot_id=TRIAL), (ACC, INS, dict(CONF, event_boot_id=ADMIT))))
    add("v15b_snapshot_missing", "invalid1", "V15b",
        build(txn("admit_requested", snap_seq0=0, snap_state0=0, snap_flags=0, pred_seq=0)))
    add("v15b_pred_seq_wrong", "invalid1", "V15b", build(txn("admit_requested", pred_seq=3)))
    add("v15a_record_seq_ffffffff", "invalid1", "V15a", build(idle(record_seq=0xFFFFFFFF)))
    return v


def render():
    lines = ["# NGJ1 journal blobs: name class check mark hex (mark '-' = absent)",
             "# generated by test/journal_record_vectors.py; do not edit"]
    for name, cls, check, mark, rec in vectors():
        lines.append(f"{name} {cls} {check} {mark} {rec.hex()}")
    return "\n".join(lines) + "\n"


def main():
    text = render()
    if "--check" in sys.argv[1:]:
        if OUT.read_text() != text:
            print(f"{OUT} is not current; run {Path(__file__).name}")
            return 1
        print(f"{OUT.name}: {text.count(chr(10)) - 2} vectors current")
        return 0
    OUT.write_text(text)
    print(f"wrote {OUT} ({text.count(chr(10)) - 2} vectors)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
