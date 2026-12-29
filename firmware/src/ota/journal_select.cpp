// NGJ1 dual-journal read and selection (F1-B2A). See journal_select.h.
#include "ota/journal_select.h"

#include <cstring>

#include "ota/codes.h"

namespace OtaJournal {

const char kNamespace[] = "ng_ota";
const char kKeyA[] = "jrnl_a";
const char kKeyB[] = "jrnl_b";

namespace {

KeyClass fromCodec(Class c) {
  switch (c) {
    case Class::Valid1: return KeyClass::Valid1;
    case Class::Invalid1: return KeyClass::Invalid1;
    case Class::Future: return KeyClass::Future;
    case Class::Past: return KeyClass::Past;
    case Class::Bad: break;
  }
  return KeyClass::Bad;
}

const MarkEvidence kNoMark = {false, 0};

MarkEvidence maxOf(const MarkEvidence& x, const MarkEvidence& y) {
  if (!x.present) return y;
  if (!y.present) return x;
  return x.mark >= y.mark ? x : y;
}

MarkEvidence markOf(const KeyRead& held) {
  MarkEvidence m = {true, held.rec.hw_op_seq};
  return m;
}

bool any(const KeyRead& a, const KeyRead& b, KeyClass c) { return a.cls == c || b.cls == c; }

bool initIncomplete(const KeyRead& k) {
  return k.cls == KeyClass::Valid1 && (k.rec.life_flags & kLifeInitIncomplete) != 0;
}

// S3: is `other` byte for byte the I2 image of the I1 record `i1`? §5.5.4:
// the same R with record_seq + 1 and init_incomplete clear, as encode()
// writes it.
bool isI2Image(const KeyRead& i1, const KeyRead& other, SelectScratch* s) {
  if (other.cls != KeyClass::Valid1 || other.len != kRecordSize) return false;
  if (i1.rec.record_seq >= kRecordSeqMax) return false;  // no successor (V5: seq is 1)
  s->rec = i1.rec;
  s->rec.record_seq = i1.rec.record_seq + 1;
  s->rec.life_flags = static_cast<uint16_t>(i1.rec.life_flags & ~kLifeInitIncomplete);
  if (encode(s->rec, s->image) != Check::Ok) return false;
  return std::memcmp(s->image, other.blob, kRecordSize) == 0;
}

Selection make(Rule rule, State state, Holder holder, Next next) {
  Selection s = {rule, state, holder, next, kNoMark, kNoMark};
  return s;
}

}  // namespace

void readKey(JournalReader& port, const char* key, KeyRead* out) {
  std::memset(out, 0, sizeof *out);
  out->check = Check::Ok;
  size_t len = 0;
  const ReadStatus st = port.readBlob(key, out->blob, kRecordSize, &len);
  // On anything but Ok the port may have written into blob; discard it.
  if (st == ReadStatus::NotFound) {
    std::memset(out->blob, 0, kRecordSize);
    out->cls = KeyClass::Missing;
    return;
  }
  if (st != ReadStatus::Ok || len > kRecordSize) {
    std::memset(out->blob, 0, kRecordSize);
    out->cls = KeyClass::ReadError;
    return;
  }
  std::memset(out->blob + len, 0, kRecordSize - len);
  out->len = static_cast<uint16_t>(len);
  const Decoded d = decode(out->blob, len, &out->rec);
  out->cls = fromCodec(d.cls);
  out->check = d.check;
  out->mark = survivingMark(out->blob, len);
}

Selection selectRecord(const KeyRead& a, const KeyRead& b, SelectScratch* scratch) {
  const MarkEvidence maxMark = maxOf(a.mark, b.mark);

  // S1: any READ_ERROR. The unread copy may hold a higher mark.
  if (any(a, b, KeyClass::ReadError)) return make(Rule::S1, State::ReadError, Holder::None, Next::RetryNextBoot);

  Selection s;
  // S2: any FUTURE.
  if (any(a, b, KeyClass::Future)) {
    s = make(Rule::S2, State::Unreadable, Holder::None, Next::NeverWrite);
    s.maxMark = maxMark;
    return s;
  }

  // S3: exactly one VALID1 with init_incomplete.
  const bool ia = initIncomplete(a);
  const bool ib = initIncomplete(b);
  if (ia != ib) {
    const KeyRead& i1 = ia ? a : b;
    const KeyRead& other = ia ? b : a;
    if (isI2Image(i1, other, scratch)) {
      s = make(Rule::S3, State::Selected, ia ? Holder::B : Holder::A, Next::Derive);
      s.reportMark = markOf(other);
    } else {
      s = make(Rule::S3, State::Initializing, ia ? Holder::A : Holder::B, Next::CompleteI2);
      s.reportMark = markOf(i1);
    }
    s.maxMark = maxMark;
    return s;
  }

  // S4: any INVALID1 or PAST, or both init_incomplete.
  if ((ia && ib) || any(a, b, KeyClass::Invalid1) || any(a, b, KeyClass::Past)) {
    s = make(Rule::S4, State::Inconsistent, Holder::None, Next::OperatorBaseline);
    s.reportMark = maxMark;
    s.maxMark = maxMark;
    return s;
  }

  // Left: MISSING, BAD and VALID1 without init_incomplete.
  if (a.cls == KeyClass::Valid1 && b.cls == KeyClass::Valid1) {
    const uint32_t sa = a.rec.record_seq;
    const uint32_t sb = b.rec.record_seq;
    if (sa == sb) {
      if (std::memcmp(a.blob, b.blob, kRecordSize) == 0) {
        s = make(Rule::S6, State::Selected, Holder::Both, Next::Derive);  // S6
        s.reportMark = markOf(a);
      } else {
        s = make(Rule::S7, State::Conflict, Holder::None, Next::OperatorBaseline);  // S7
        s.reportMark = maxMark;
      }
    } else if ((sa > sb ? sa - sb : sb - sa) == 1) {
      s = make(Rule::S5, State::Selected, sa > sb ? Holder::A : Holder::B, Next::Derive);  // S5
      s.reportMark = markOf(sa > sb ? a : b);
    } else {
      s = make(Rule::S8, State::Inconsistent, Holder::None, Next::OperatorBaseline);  // S8
      s.reportMark = maxMark;
    }
    s.maxMark = maxMark;
    return s;
  }

  // S9: VALID1 + MISSING or BAD. The survivor is a lower bound.
  if (a.cls == KeyClass::Valid1 || b.cls == KeyClass::Valid1) {
    const bool survivorA = a.cls == KeyClass::Valid1;
    const KeyRead& survivor = survivorA ? a : b;
    const uint8_t phase = survivor.rec.phase;
    const Next next = (phase == OtaCodes::kPhaseNone || phase == OtaCodes::kPhaseUnresolved) ? Next::AwaitBaseline : Next::RD1;
    s = make(Rule::S9, State::Degraded, survivorA ? Holder::A : Holder::B, next);
    s.reportMark = markOf(survivor);
    s.maxMark = maxMark;
    return s;
  }

  // S10: MISSING + MISSING.
  if (a.cls == KeyClass::Missing && b.cls == KeyClass::Missing) {
    s = make(Rule::S10, State::Absent, Holder::None, Next::AwaitBaseline);
  } else {
    // S11: BAD + BAD or BAD + MISSING, the only pairs left.
    s = make(Rule::S11, State::Corrupt, Holder::None, Next::OperatorBaseline);
  }
  s.maxMark = maxMark;
  return s;
}

const char* keyClassName(KeyClass c) {
  switch (c) {
    case KeyClass::Missing: return "MISSING";
    case KeyClass::ReadError: return "READ_ERROR";
    case KeyClass::Bad: return "BAD";
    case KeyClass::Future: return "FUTURE";
    case KeyClass::Past: return "PAST";
    case KeyClass::Invalid1: return "INVALID1";
    case KeyClass::Valid1: return "VALID1";
  }
  return "?";
}

const char* ruleName(Rule r) {
  switch (r) {
    case Rule::S1: return "S1";
    case Rule::S2: return "S2";
    case Rule::S3: return "S3";
    case Rule::S4: return "S4";
    case Rule::S5: return "S5";
    case Rule::S6: return "S6";
    case Rule::S7: return "S7";
    case Rule::S8: return "S8";
    case Rule::S9: return "S9";
    case Rule::S10: return "S10";
    case Rule::S11: return "S11";
  }
  return "?";
}

const char* stateName(State s) {
  switch (s) {
    case State::ReadError: return "read_error";
    case State::Unreadable: return "unreadable";
    case State::Initializing: return "initializing";
    case State::Inconsistent: return "inconsistent";
    case State::Conflict: return "conflict";
    case State::Degraded: return "degraded";
    case State::Absent: return "absent";
    case State::Corrupt: return "corrupt";
    case State::Selected: return "selected";
  }
  return "?";
}

const char* nextName(Next n) {
  switch (n) {
    case Next::Derive: return "derive";
    case Next::RetryNextBoot: return "retry_next_boot";
    case Next::NeverWrite: return "never_write";
    case Next::CompleteI2: return "complete_i2";
    case Next::OperatorBaseline: return "operator_baseline";
    case Next::RD1: return "r_d1";
    case Next::AwaitBaseline: return "await_baseline";
  }
  return "?";
}

}  // namespace OtaJournal
