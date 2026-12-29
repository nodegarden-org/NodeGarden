#!/usr/bin/env python3
"""Golden T01 / I1 records for test/test_journal_build.cpp (F1-B2C-B2 step 1).

    python3 test/journal_build_vectors.py           rewrite test/vectors/ngj1_build.txt
    python3 test/journal_build_vectors.py --check   fail if the file is not current

(run from firmware/). An independent derivation of what buildT01 / buildI1
must produce for the fixtures of test_journal_build.cpp: the record bytes are
packed by journal_record_vectors.py (the §7.2 layout transcribed with
`struct`, CRC by `zlib.crc32`), the fingerprint is the Hub's
(hub/nodegarden/ota/protocol.py fingerprint), and every snapshot and
prediction value is written here as a literal worked out from B-3 / B-5, not
computed. Nothing is taken from the C++ code.

Lines: `fp <hex>` (the fingerprint of the fixture `ota`), then
`<name> <hex>` per record.
"""

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "vectors" / "ngj1_build.txt"

_spec = importlib.util.spec_from_file_location("journal_record_vectors", HERE / "journal_record_vectors.py")
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)
HUB = sys.modules["ngota_protocol"]  # loaded by journal_record_vectors

pat, label, code, build = R.pat, R.label, R.code, R.build
OTA, OUTCOME, PHASE, SUBTYPE, OFFSET = R.OTA, R.OUTCOME, R.PHASE, R.SUBTYPE, R.OFFSET

# ---- fixture inputs (test_journal_build.cpp uses the same values) ----------

RUN_SHA, RUN_LEN = pat(3, 32), 1055952
CMD, GEN, OP, ART, SIZE = pat(60, 8), pat(1, 16), 5, pat(62, 32), 1084704
TV, TB, TGT = "0.4.0-alpha.3", "859c94d", "esp32"
SRC_V, SRC_B = "0.4.0-alpha.2", "a937489-dirty"
BOOT, SNONCE, ANONCE = pat(50, 16), pat(51, 16), pat(70, 16)
FP = HUB.fingerprint("cmd_" + CMD.hex(), "gen_" + GEN.hex(), OP, ART.hex(), SIZE, TV, TB, TGT)

# The idle record T01 starts from: as journal_record_vectors.idle, with a
# tombstone that T01 must keep.
TOMB = {"last_command_id": pat(90, 8), "last_op_seq": 4, "last_outcome": OUTCOME["failed"],
        "last_reason": code("failed_reason", "checksum_mismatch")}


def base(**over):
    f = R.idle(**TOMB)
    f.update(over)
    return f


def t01(b, run_slot, snap):
    other = "ota_1" if run_slot == "ota_0" else "ota_0"
    f = dict(b)
    f.update({"record_seq": b["record_seq"] + 1, "hw_op_seq": OP, "phase": PHASE["admit_requested"],
              "txn_generation": b["assoc_generation"], "txn_ordinal": b["assoc_ordinal"], "command_id": CMD,
              "op_seq": OP, "fingerprint": bytes.fromhex(FP), "admission_nonce": ANONCE,
              "session_nonce": SNONCE, "admit_boot_id": BOOT, "artifact_sha256": ART, "artifact_size": SIZE,
              "target_version": label(TV, 32), "target_build_hash": label(TB, 40),
              "source_subtype": SUBTYPE[run_slot], "source_offset": OFFSET[run_slot],
              "dest_subtype": SUBTYPE[other], "dest_offset": OFFSET[other],
              "source_sha256": RUN_SHA, "source_len": RUN_LEN,
              "source_version": label(SRC_V, 32), "source_build_hash": label(SRC_B, 40)})
    f.update(snap)
    return build(f)


def snap(seq0, st0, seq1, st1, flags, pred):
    return {"snap_seq0": seq0, "snap_state0": st0, "snap_seq1": seq1, "snap_state1": st1,
            "snap_flags": flags, "pred_seq": pred}


# snap_flags bits: 0x01 / 0x02 sector 0 / 1 CRC-intact, 0x04 / 0x08 blank,
# 0x10 pred_sector = 1.
INTACT0, INTACT1, BLANK0, BLANK1, PRED1 = 0x01, 0x02, 0x04, 0x08, 0x10


def i1(decision, hw, running_slot=0, **extra):
    f = {"record_seq": 1, "life_flags": 0x0001, "last_running_sha256": RUN_SHA, "last_running_len": RUN_LEN,
         "last_running_slot": running_slot, "hw_op_seq": hw}
    f.update(decision)
    f.update(extra)
    if "life_flags_add" in f:
        f["life_flags"] |= f.pop("life_flags_add")
    return build(f)


def decision(bsl, gen, ordinal, rev, floor):
    return {"baseline_id": pat(bsl, 16), "assoc_generation": pat(gen, 16), "assoc_ordinal": ordinal,
            "assoc_grant_rev": rev, "baseline_floor": floor}


def vectors():
    v = []
    # -- T01 --
    # First USB boot (B-4): sector 0 {1, valid}, sector 1 blank. Active
    # sector 0 (ota_0); dest ota_1: smallest 0 + 2i >= 1 is 2, into sector 1.
    v.append(("t01_first_usb", t01(base(), "ota_0", snap(1, OTA["valid"], 0, 0, INTACT0 | BLANK1 | PRED1, 2))))
    # After an update to ota_1: {1 valid} / {2 valid}. Active sector 1
    # (seq 2, ota_1); dest ota_0: smallest 1 + 2i >= 2 is 3, into sector 0.
    v.append(("t01_after_update", t01(base(last_running_slot=1), "ota_1",
                                      snap(1, OTA["valid"], 2, OTA["valid"], INTACT0 | INTACT1, 3))))
    # After a rollback: {1 valid} / {2 aborted}. Active sector 0 (aborted is
    # not selectable); dest ota_1: 2 again (sequence reuse, CX-17).
    v.append(("t01_rollback_reuse", t01(base(), "ota_0",
                                        snap(1, OTA["valid"], 2, OTA["aborted"], INTACT0 | INTACT1 | PRED1, 2))))
    # Sector 0 neither blank nor CRC-intact (stored as seq 0, state 0);
    # sector 1 {2 valid} (ota_1) active; dest ota_0: 3, into sector 0.
    v.append(("t01_sector0_garbage", t01(base(last_running_slot=1), "ota_1",
                                         snap(0, 0, 2, OTA["valid"], INTACT1, 3))))
    # Sector 0 blank (all 0xFF: not CRC-intact, stored as seq 0, state 0);
    # sector 1 {2 valid} (ota_1) active; dest ota_0: 3, into sector 0.
    v.append(("t01_sector0_blank", t01(base(last_running_slot=1), "ota_1",
                                       snap(0, 0, 2, OTA["valid"], INTACT1 | BLANK0, 3))))
    # The step-9 boundary: active seq 0xFFFFFFF0 (sector 1, ota_1) over
    # {0xFFFFFFEF valid}; dest ota_0: 1 + 0xFFFFFFF0 = 0xFFFFFFF1.
    v.append(("t01_seq_max", t01(base(last_running_slot=1), "ota_1",
                                 snap(0xFFFFFFEF, OTA["valid"], 0xFFFFFFF0, OTA["valid"], INTACT0 | INTACT1,
                                      0xFFFFFFF1))))

    # -- I1 --
    # absent, automatic: nothing survives; mark = floor.
    v.append(("i1_auto_absent", i1(decision(80, 1, 3, 12, 4), 4)))
    # unresolved (from AUTHORIZED, switch_ambiguous, mark 5), automatic, to
    # a newer generation: the transaction is retired as unresolved.
    v.append(("i1_auto_unresolved", i1(decision(81, 5, 4, 13, 4), 5, last_command_id=pat(10, 8), last_op_seq=5,
                                       last_outcome=OUTCOME["unresolved"],
                                       last_reason=code("unresolved_reason", "switch_ambiguous"))))
    # degraded UNRESOLVED survivor of DONE_ROLLED_BACK (R-D1), automatic:
    # outcome = slot 3 kind, its reason.
    v.append(("i1_auto_retire_rolled_back", i1(decision(86, 1, 3, 12, 4), 5, last_command_id=pat(10, 8),
                                               last_op_seq=5, last_outcome=OUTCOME["rolled_back"],
                                               last_reason=code("rollback_reason", "trial_reset"))))
    # degraded idle survivor with protocol_error, a regression fence and a
    # tombstone (mark 9), automatic, same ordinal: all three kept.
    v.append(("i1_auto_degraded_flags", i1(decision(84, 1, 3, 12, 4), 9, life_flags_add=0x0008 | 0x0002,
                                           fence_generation=pat(72, 16), fence_ordinal=2, **TOMB)))
    # corrupt, operator: no mark evidence; mark = floor 7.
    v.append(("i1_operator_corrupt", i1(decision(82, 1, 3, 12, 7), 7)))
    # inconsistent (INVALID1 with mark 6 + VALID1 with a tombstone),
    # operator: the INVALID1 mark counts, nothing else of either copy.
    v.append(("i1_operator_inconsistent", i1(decision(83, 1, 3, 12, 4), 6)))
    # protocol_error with a conflict fence and a tombstone, operator, to a
    # higher ordinal: the flag and the fence cleared, the tombstone kept.
    v.append(("i1_operator_protocol_error", i1(decision(85, 5, 4, 13, 4), 4, **TOMB)))
    return v


def render():
    lines = ["# NGJ1 T01 / I1 records: 'fp <hex>' then '<name> <hex>'",
             "# generated by test/journal_build_vectors.py; do not edit",
             f"fp {FP}"]
    lines += [f"{name} {rec.hex()}" for name, rec in vectors()]
    return "\n".join(lines) + "\n"


def main():
    text = render()
    n = text.count("\n") - 3
    if "--check" in sys.argv[1:]:
        if not OUT.exists() or OUT.read_text() != text:
            print(f"{OUT} is not current; run {Path(__file__).name}")
            return 1
        print(f"{OUT.name}: {n} records current")
        return 0
    OUT.write_text(text)
    print(f"wrote {OUT} ({n} records)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
