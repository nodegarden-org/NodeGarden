// NGJ1 A/B journal write protocol W1-W5 (F1-B2B). See journal_write.h.
#include "ota/journal_write.h"

#include <cstring>

#include "ota/codes.h"

namespace OtaJournal {

namespace {

// §7.2: bytes a R-D1 write may change besides the CRC trailer.
const size_t kSeqAt = 8, kSeqEnd = 12;
const size_t kUnresAt = 152, kUnresEnd = 155;  // phase, entry_phase, unres_reason
const size_t kCrcAt = kRecordSize - 4;

const char* keyName(Holder k) { return k == Holder::B ? kKeyB : kKeyA; }
int index(Holder k) { return k == Holder::B ? 1 : 0; }
Holder other(Holder k) { return k == Holder::A ? Holder::B : Holder::A; }  // Both -> A

WriteResult result(Durability o, Basis b, Holder target) {
  WriteResult r = {o, b, Check::Ok, target};
  return r;
}

WriteResult refused() { return result(Durability::DefiniteNotWritten, Basis::Refused, Holder::None); }

const KeyRead& held(const Journal& j) { return j.key[index(j.sel.holder)]; }  // Both: jrnl_a

bool same(const KeyRead& x, const KeyRead& y) {
  return x.cls == y.cls && x.len == y.len && std::memcmp(x.blob, y.blob, kRecordSize) == 0;
}

// §7.4 derived rows 1-3: a transaction other than UNRESOLVED, without the
// protocol_error flag, is `active`, which no baseline may replace (T13/T14).
bool active(const Record& r) {
  return (r.life_flags & kLifeProtocolError) == 0 && r.phase != OtaCodes::kPhaseNone &&
         r.phase != OtaCodes::kPhaseUnresolved;
}

// §5.5.4 "the key that is missing, bad or older", for states without a holder.
int rank(const KeyRead& k) {
  switch (k.cls) {
    case KeyClass::Missing: return 0;
    case KeyClass::Bad: return 1;
    case KeyClass::Valid1: return 3;
    default: return 2;  // Invalid1, Past (ReadError and Future never get here)
  }
}

Holder baselineTarget(const Journal& j) {
  if (j.sel.holder != Holder::None) return other(j.sel.holder);
  const KeyRead& a = j.key[0];
  const KeyRead& b = j.key[1];
  if (rank(a) != rank(b)) return rank(a) < rank(b) ? Holder::A : Holder::B;
  if (a.cls == KeyClass::Valid1 && b.cls == KeyClass::Valid1 && b.rec.record_seq < a.rec.record_seq) return Holder::B;
  return Holder::A;
}

// §7.4 S4, C-3: both keys VALID1 with init_incomplete (always S4). Whichever
// key an I1 replaces, two I1 records remain, so no baseline can complete;
// local/USB recovery only (§5.5.5).
bool twoI1(const Journal& j) {
  for (int k = 0; k < 2; ++k) {
    if (j.key[k].cls != KeyClass::Valid1 || (j.key[k].rec.life_flags & kLifeInitIncomplete) == 0) return false;
  }
  return true;
}

void reselect(Journal* j) { j->sel = selectRecord(j->key[0], j->key[1], &j->select); }

// "The new record is selected" (W4 and W5 alike), the bytes aside: the
// target holds the selected record, normal or initializing. For an I1 this
// means `initializing` on the I1 key (§5.5.4): S3 never selects an I1 record
// normally, and two I1 records are S4 (C-3).
bool landed(const Selection& s, Holder target) {
  return s.holder == target && (s.state == State::Selected || s.state == State::Initializing);
}

// W1 (encode): j->rec is complete; on failure nothing is written.
bool encodeRec(Journal* j, WriteResult* out, Holder target) {
  const Check c = encode(j->rec, j->image);
  if (c == Check::Ok) return true;
  *out = result(Durability::DefiniteNotWritten, Basis::W1Invalid, target);
  out->check = c;
  return false;
}

// W3-W5 for j->image over `target`.
WriteResult persist(JournalStore& port, Journal* j, Holder target) {
  const int t = index(target);
  // W3. Any error goes to W5.
  if (port.writeBlob(keyName(target), j->image, kRecordSize)) {
    // W4: read the target back and compare byte for byte; select it with the
    // other key as held. j->key stays as before unless DURABLE, for W5.
    readKey(port, keyName(target), &j->reread);
    if (j->reread.len == kRecordSize && std::memcmp(j->reread.blob, j->image, kRecordSize) == 0) {
      const Selection s = selectRecord(t == 0 ? j->reread : j->key[0], t == 1 ? j->reread : j->key[1], &j->select);
      if (landed(s, target)) {
        j->key[t] = j->reread;
        j->sel = s;
        return result(Durability::Durable, Basis::W4, target);
      }
    }
  }
  // W5: re-read both keys and select.
  bool unchanged = true;
  for (int k = 0; k < 2; ++k) {
    readKey(port, k == 0 ? kKeyA : kKeyB, &j->reread);
    unchanged = unchanged && same(j->reread, j->key[k]);
    j->key[k] = j->reread;
  }
  reselect(j);
  const bool selected = landed(j->sel, target) && j->key[t].len == kRecordSize &&
                        std::memcmp(j->key[t].blob, j->image, kRecordSize) == 0;
  if (selected) return result(Durability::Durable, Basis::W5, target);
  // Both keys as before: the previous record (or state) is selected again.
  if (unchanged) return result(Durability::DefiniteNotWritten, Basis::W5, target);
  j->blocked = true;
  return result(Durability::Uncertain, Basis::W5, target);
}

// W1 + W2 + W3-W5 for a successor of the held record (writeTransition,
// writeDegradedUnresolved and completeI2): j->rec is the new record bar its
// record_seq.
WriteResult writeSuccessor(JournalStore& port, Journal* j, bool rd1) {
  const KeyRead& cur = held(*j);
  const Holder target = other(j->sel.holder);
  if (cur.rec.record_seq >= kRecordSeqMax) return result(Durability::DefiniteNotWritten, Basis::W1Seq, target);
  j->rec.record_seq = cur.rec.record_seq + 1;
  WriteResult out;
  if (!encodeRec(j, &out, target)) return out;
  if (rd1) {
    // T12 / R-D1: the survivor wrapped in UNRESOLVED, nothing else changed.
    for (size_t i = 0; i < kCrcAt; ++i) {
      const bool mayChange = (i >= kSeqAt && i < kSeqEnd) || (i >= kUnresAt && i < kUnresEnd);
      if (!mayChange && j->image[i] != cur.blob[i]) return refused();
    }
    if (j->rec.phase != OtaCodes::kPhaseUnresolved || j->rec.entry_phase != cur.rec.phase ||
        j->rec.unres_reason != OtaCodes::kUnresJournalDegraded)
      return refused();
  }
  return persist(port, j, target);
}

}  // namespace

void loadJournal(JournalReader& port, Journal* j) {
  readKey(port, kKeyA, &j->key[0]);
  readKey(port, kKeyB, &j->key[1]);
  reselect(j);
  if (j->sel.rule == Rule::S1) j->blocked = true;
}

WriteResult writeTransition(JournalStore& port, Journal* j, const Record& next) {
  if (j->blocked || j->sel.state != State::Selected) return refused();
  j->rec = next;
  return writeSuccessor(port, j, false);
}

WriteResult writeDegradedUnresolved(JournalStore& port, Journal* j, const Record& next) {
  if (j->blocked || j->sel.state != State::Degraded || j->sel.next != Next::RD1) return refused();
  j->rec = next;
  return writeSuccessor(port, j, true);
}

WriteResult writeBaselineI1(JournalStore& port, Journal* j, const Record& r) {
  if (j->blocked) return refused();
  bool allowed = false;
  switch (j->sel.state) {
    case State::Absent:
    case State::Corrupt:
    case State::Conflict:
    case State::Inconsistent: allowed = true; break;
    case State::Degraded: allowed = j->sel.next == Next::AwaitBaseline; break;
    case State::Selected: allowed = !active(held(*j).rec); break;
    case State::ReadError:
    case State::Unreadable:
    case State::Initializing: break;
  }
  if (!allowed) return refused();
  if (twoI1(*j)) return result(Durability::DefiniteNotWritten, Basis::LocalRecovery, Holder::None);
  // §5.5.4: hw_op_seq = max(floor, every surviving mark).
  if (j->sel.maxMark.present && r.hw_op_seq < j->sel.maxMark.mark) return refused();
  const Holder target = baselineTarget(*j);
  j->rec = r;
  j->rec.record_seq = 1;
  j->rec.life_flags = static_cast<uint16_t>(j->rec.life_flags | kLifeInitIncomplete);
  WriteResult out;
  if (!encodeRec(j, &out, target)) return out;
  return persist(port, j, target);
}

WriteResult completeI2(JournalStore& port, Journal* j) {
  if (j->blocked || j->sel.state != State::Initializing || j->sel.next != Next::CompleteI2) return refused();
  j->rec = held(*j).rec;
  j->rec.life_flags = static_cast<uint16_t>(j->rec.life_flags & ~kLifeInitIncomplete);
  return writeSuccessor(port, j, false);
}

const char* durabilityName(Durability d) {
  switch (d) {
    case Durability::Durable: return "DURABLE";
    case Durability::DefiniteNotWritten: return "DEFINITE_NOT_WRITTEN";
    case Durability::Uncertain: return "UNCERTAIN";
  }
  return "?";
}

const char* basisName(Basis b) {
  switch (b) {
    case Basis::Refused: return "refused";
    case Basis::LocalRecovery: return "local_recovery";
    case Basis::W1Seq: return "W1_seq";
    case Basis::W1Invalid: return "W1_invalid";
    case Basis::W4: return "W4";
    case Basis::W5: return "W5";
  }
  return "?";
}

}  // namespace OtaJournal
