#!/usr/bin/env python3
"""The OTA protocol host test must FAIL against deliberately broken codecs.

    python3 test/ota_protocol_mutations.py                  compile and run every mutant
    python3 test/ota_protocol_mutations.py --check-anchors  only check that each applies

(run from firmware/; scripts/ci/run-firmware-host-tests.sh runs it after the
ota_protocol test passes). Each mutant copies src/ota/ to a temporary
directory, replaces one exact text, compiles test/test_ota_protocol.cpp
against the copy and runs it on the shared vectors. The text must occur
exactly once, so a stale mutation is an error, not a silent pass. A mutant
that compiles and passes is a failure of the test suite.

The unmutated copy is built and run the same way first and must pass;
otherwise nothing is reported as detected. A mutant counts as detected only
when the test exits 1 with at least one FAIL line, i.e. a check failed. Any
other outcome (exit 2 for unreadable vectors, a crash, a timeout) is counted
as broken, so an infrastructure failure cannot pass for a detection.

The mutants mirror those of hub/tests/test_ota_protocol_v1.py.
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

FIRMWARE = Path(__file__).resolve().parents[1]

# name: (file in src/ota, exact old text, new text)
MUTANTS = {
    "writer_separator_with_space": ("canonical_json.cpp", "    if (k > 0) o.put(',');", '    if (k > 0) o.put(", ", 2);'),
    "writer_unsorted_keys": ("canonical_json.cpp", "      if (c < 0) break;", "      break;"),
    "parser_accepts_duplicate_keys": ("canonical_json.cpp",
                                      "if (prev != nullptr && !keyLess(prev, prevLen, key, keyLen)) return false;",
                                      "if (prev != nullptr && keyLess(key, keyLen, prev, prevLen)) return false;"),
    "parser_accepts_leading_zero": ("canonical_json.cpp", "  if (c == '0') {", "  if (false) {"),
    "parser_accepts_trailing_bytes": ("canonical_json.cpp", "  return s.i == len;", "  return s.i <= len;"),
    "parser_accepts_escapes": ("canonical_json.cpp", "    if (c < 0x20 || c > 0x7E || c == '\\\\') return false;",
                               "    if (c < 0x20 || c > 0x7E) return false;"),
    "cap_off_by_one": ("protocol_v1.cpp", "  if (len > channelCap(ch))", "  if (len >= channelCap(ch))"),
    "bool_accepted_as_integer": ("protocol_v1.cpp", "  if (m.type != typeOf(f.dom)) return Error::WrongType;",
                                 "  if (m.type != typeOf(f.dom) && !(m.type == JType::Bool && typeOf(f.dom) == JType::Integer))"
                                 " return Error::WrongType;"),
    "any_version_accepted": ("protocol_v1.cpp",
                             "    case kProtoVer: return intIn(m, 1, 1) ? Error::None : Error::UnsupportedVersion;",
                             "    case kProtoVer: return Error::None;"),
    "variant_field_leak": ("protocol_v1.cpp", '    case Kind::Failed: return !topString(p, "phase", "admission");',
                           "    case Kind::Failed: return true;"),
    "missing_fields_ignored": ("protocol_v1.cpp",
                               "    if ((s.variants & mask) != 0 && s.required && out.find(s.path) < 0)",
                               "    if (false)"),
    "rule_dropped_pending_admit": ("protocol_v1.cpp", 'return "hello.pending_admit";', "return nullptr;"),
    "hex128_zero_accepted": ("protocol_v1.cpp", "    case kHex128: ok = hexNonZero(s, n, 32); break;",
                             "    case kHex128: ok = hexN(s, n, 32); break;"),
    "url_query_accepted": ("protocol_v1.cpp", "  return pathLen == kUrlPathLen + 64 + 4 &&",
                           "  return pathLen >= kUrlPathLen + 64 + 4 &&"),
    "digest_over_other_bytes": ("protocol_v1.cpp", "      sha256Hex(data, len, out);\n      return true;",
                                "      sha256Hex(data, len - 1, out);\n      return true;"),
    "fingerprint_without_final_lf": ("protocol_v1.cpp", "  t.line(b.firmware_target);",
                                     "  t.put(b.firmware_target, std::strlen(b.firmware_target));"),
    "fingerprint_with_host": ("protocol_v1.cpp", "  t.put(kUrlPath, kUrlPathLen);  // url_path; the host is excluded",
                              '  t.put("nodegarden.local", 16);\n  t.put(kUrlPath, kUrlPathLen);'),
    "fingerprint_fields_swapped": ("protocol_v1.cpp", "  t.line(b.target_version);\n  t.line(b.target_build_hash);",
                                   "  t.line(b.target_build_hash);\n  t.line(b.target_version);"),
    "rule_dropped_image_bytes": ("protocol_v1.cpp", 'return "failed.image_bytes";', "return nullptr;"),
    "rule_need_off_by_one": ("protocol_v1.cpp", "if (need.arr[k] >= seq)", "if (need.arr[k] > seq)"),
    "ver_set_any_set": ("protocol_v1.cpp", "case kVerSet: ok = setIn(m, 1, 1, 1, 1);", "case kVerSet: ok = setIn(m, 1, 4, 1, 255);"),
    "member_bound_dropped": ("protocol_v1.cpp", '  if (out.doc.total > out.doc.count) return fail(out, Error::UnknownField, "");\n', ""),
    "digest_any_kind": ("protocol_v1.cpp", "    default:\n      return false;\n  }\n}\n\n}  // namespace OtaProtocol",
                        "    default:\n      sha256Hex(data, len, out);\n      return true;\n  }\n}\n\n}  // namespace OtaProtocol"),
    "encoder_wrong_event_seq": ("protocol_v1.cpp", '  m.addUint("event_seq", event_seq);', '  m.addUint("event_seq", 1);'),
    "sha256_round_constant": ("sha256.cpp", "0x428a2f98, 0x71374491", "0x428a2f99, 0x71374491"),
    "sha256_padding": ("sha256.cpp", "  while (used_ != 56) update(&zero, 1);", "  while (used_ != 55) update(&zero, 1);"),
}


def run_copy(work: Path, name: str, edit) -> tuple[str, str]:
    """Build and run the test against src/ota with ``edit`` applied (None = unmutated)."""
    copy = work / "ota"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(FIRMWARE / "src/ota", copy)
    if edit is not None:
        file, old, new = edit
        text = (copy / file).read_text(encoding="utf-8")
        if text.count(old) != 1:
            return "stale", f"anchor occurs {text.count(old)} times in {file}"
        (copy / file).write_text(text.replace(old, new), encoding="utf-8")
    binary = work / f"t_{name}"
    cc = subprocess.run(
        ["g++", "-std=c++17", "-I", str(work), "-I", "src", "test/test_ota_protocol.cpp",
         str(copy / "protocol_v1.cpp"), str(copy / "canonical_json.cpp"), str(copy / "sha256.cpp"),
         "-o", str(binary)], cwd=FIRMWARE, capture_output=True, text=True)
    if cc.returncode != 0:
        return "nocompile", cc.stderr[:1500]
    try:
        run = subprocess.run([str(binary)], cwd=FIRMWARE, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return "broken", "timeout"
    fails = sum(1 for line in run.stdout.splitlines() if line.startswith("FAIL"))
    if run.returncode == 0:
        return "passed", ""
    if run.returncode == 1 and fails > 0:
        return "failed", f"{fails} failing checks"
    return "broken", f"exit {run.returncode}, {fails} FAIL lines: {(run.stdout + run.stderr)[-300:]}"


def main() -> int:
    check_only = sys.argv[1:] == ["--check-anchors"]
    detected = survived = broken = 0
    with tempfile.TemporaryDirectory(prefix="nodegarden-otamut.") as tmp:
        work = Path(tmp)
        if not check_only:
            outcome, detail = run_copy(work, "unmutated", None)
            if outcome != "passed":
                print(f"   BASELINE  unmutated copy {outcome}: {detail}")
                print("ota protocol mutants: not run, the unmutated test does not pass")
                return 2
            print("   baseline  unmutated copy passes")
        for name, edit in MUTANTS.items():
            if check_only:
                file, old, _ = edit
                count = (FIRMWARE / "src/ota" / file).read_text(encoding="utf-8").count(old)
                if count == 1:
                    print(f"   applies   {name}")
                    detected += 1
                else:
                    print(f"   STALE     {name}: anchor occurs {count} times in {file}")
                    broken += 1
                continue
            outcome, detail = run_copy(work, name, edit)
            if outcome == "failed":
                print(f"   detected  {name} ({detail})")
                detected += 1
            elif outcome == "passed":
                print(f"   SURVIVED  {name}")
                survived += 1
            else:
                print(f"   {outcome.upper():<9} {name}: {detail}")
                broken += 1
    verb = "apply" if check_only else "detected"
    print(f"ota protocol mutants: {detected} {verb}, {survived} survived, {broken} stale, not compiling or broken")
    return 0 if survived == 0 and broken == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
