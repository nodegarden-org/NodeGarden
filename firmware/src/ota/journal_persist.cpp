// Journal persistence orchestration (F1-B2C-B2 step 2). See journal_persist.h.
#include "ota/journal_persist.h"

#include <cstring>

#include "ota/codes.h"

namespace OtaJournal {

namespace {

const WriteResult kNoWrite = {Durability::DefiniteNotWritten, Basis::Refused, Check::Ok, Holder::None};

int index(Holder k) { return k == Holder::B ? 1 : 0; }

PersistResult start(const Authorization& a) {
  PersistResult r;
  r.progress = Progress::Refused;
  r.effect = Effect::None;
  r.auth = a;
  r.build = BuildError::None;
  r.check = Check::Ok;
  r.record_written = false;
  r.i2_written = false;
  r.record = kNoWrite;
  r.i2 = kNoWrite;
  return r;
}

void set(PersistResult* r, Progress o, Effect e) {
  r->progress = o;
  r->effect = e;
}

// DEFINITE_NOT_WRITTEN as §7.3 decided it: after W3 (W5: both keys as
// before) or before any write (gate, W1, C-3). `ordinary` is the caller
// rule for a write that did not happen; a W1Invalid is not one of those but
// a programming error, reported `inconsistent` (§7.3 W1) in its place.
void notWritten(PersistResult* r, const WriteResult& w, Effect ordinary) {
  if (w.basis == Basis::W1Invalid)
    set(r, Progress::WriteRefused, Effect::ReportInconsistent);
  else
    set(r, w.basis == Basis::W5 ? Progress::NotWritten : Progress::WriteRefused, ordinary);
}

// A DURABLE result that is not what this call built: fail closed (§7.3:
// anything but the expected record is not DURABLE).
void invariant(Journal* j, PersistResult* r) {
  j->blocked = true;
  set(r, Progress::Invariant, Effect::Restart);
}

// The key `t` holds exactly `image`, and the selection is not blocked.
bool holds(const Journal& j, Holder t, const uint8_t* image) {
  if (j.blocked || (t != Holder::A && t != Holder::B)) return false;
  const KeyRead& k = j.key[index(t)];
  return k.cls == KeyClass::Valid1 && k.len == kRecordSize && std::memcmp(k.blob, image, kRecordSize) == 0;
}

// I2 (T15) of the held I1 record, gated by the local rule (R-I). The
// expected I2 bytes are built from the selected I1 record into *scratch
// first, and the result is checked against them; if they do not encode,
// nothing is written (§7.3 W1). False: the gate refused and nothing was
// written (`*r` untouched).
bool runI2(JournalStore& port, Journal* j, Built* scratch, PersistResult* r) {
  if (authorizeLocalI2(*j).action != Action::CompleteI2) return false;
  scratch->rec = j->key[index(j->sel.holder)].rec;
  scratch->rec.record_seq = scratch->rec.record_seq + 1;
  scratch->rec.life_flags = static_cast<uint16_t>(scratch->rec.life_flags & ~kLifeInitIncomplete);
  const Check c = encode(scratch->rec, scratch->image);
  if (c != Check::Ok) {
    r->check = c;
    set(r, Progress::Refused, Effect::ReportInconsistent);
    return true;
  }
  r->i2_written = true;
  r->i2 = completeI2(port, j);
  switch (r->i2.outcome) {
    case Durability::Durable:
      // S3 with the I2 present: the I2 key holds the normal record.
      if (holds(*j, r->i2.target, scratch->image) && j->sel.rule == Rule::S3 && j->sel.state == State::Selected &&
          j->sel.holder == r->i2.target)
        set(r, Progress::Durable, Effect::RefreshHello);
      else
        invariant(j, r);
      break;
    case Durability::DefiniteNotWritten: notWritten(r, r->i2, Effect::None); break;
    case Durability::Uncertain: set(r, Progress::Uncertain, Effect::Restart); break;
  }
  return true;
}

PersistResult t01(JournalStore& port, Journal* j, const NodeEvidence& ev, const Session& s, const OtaRequest& req,
                  const uint8_t admission_nonce[16], Built* scratch) {
  const BuildResult b = buildT01(*j, ev, s, req, admission_nonce, scratch);
  PersistResult r = start(b.auth);
  r.build = b.error;
  r.check = b.check;
  switch (b.error) {
    case BuildError::None: break;
    case BuildError::NotAuthorized: return r;  // `auth` is the fresh decision; the dispatcher answers it
    case BuildError::Fingerprint: set(&r, Progress::Refused, Effect::RejectFingerprintInvalid); return r;
    case BuildError::Label:  // local inputs, not storage: no reply token fits
    case BuildError::Nonce: set(&r, Progress::Refused, Effect::LocalFault); return r;
    case BuildError::Encode: set(&r, Progress::Refused, Effect::ReportInconsistent); return r;
  }
  r.record_written = true;
  r.record = writeTransition(port, j, scratch->rec);
  switch (r.record.outcome) {
    case Durability::Durable: {
      const DerivedState d = deriveState(*j, ev.running);
      if (holds(*j, r.record.target, scratch->image) && j->sel.state == State::Selected &&
          j->sel.holder == r.record.target && d.state == JournalState::Active &&
          d.phase == OtaCodes::kPhaseAdmitRequested)
        set(&r, Progress::Durable, Effect::SendAdmissionRequest);
      else
        invariant(j, &r);
      break;
    }
    case Durability::DefiniteNotWritten: notWritten(&r, r.record, Effect::RejectJournalWriteFailed); break;
    case Durability::Uncertain: set(&r, Progress::Uncertain, Effect::Restart); break;
  }
  return r;
}

PersistResult baseline(JournalStore& port, Journal* j, const NodeEvidence& ev, const Session& s,
                       const BaselineRequest& req, Built* scratch) {
  const BuildResult b = buildI1(*j, ev, s, req, scratch);
  PersistResult r = start(b.auth);
  r.build = b.error;
  r.check = b.check;
  if (b.error != BuildError::None) {
    // A replay of the held I1's decision while initializing completes I2.
    if (b.auth.action == Action::CompleteI2)
      runI2(port, j, scratch, &r);
    else if (b.error == BuildError::Encode)
      set(&r, Progress::Refused, Effect::ReportInconsistent);
    return r;
  }
  r.record_written = true;
  r.record = writeBaselineI1(port, j, scratch->rec);
  switch (r.record.outcome) {
    case Durability::Durable:
      // §5.5.4: I1 is DURABLE only as `initializing` on I1's key.
      if (!holds(*j, r.record.target, scratch->image) || j->sel.state != State::Initializing ||
          j->sel.holder != r.record.target || j->sel.next != Next::CompleteI2) {
        invariant(j, &r);
        break;
      }
      if (!runI2(port, j, scratch, &r)) {
        invariant(j, &r);  // initializing on I1's key, yet the local gate refused
        break;
      }
      // I2 not written: I1 stays selected; the effect (none, or the
      // `inconsistent` report) stands.
      if (r.progress == Progress::NotWritten || r.progress == Progress::WriteRefused || r.progress == Progress::Refused)
        r.progress = Progress::Initializing;
      break;
    case Durability::DefiniteNotWritten: notWritten(&r, r.record, Effect::None); break;
    case Durability::Uncertain: set(&r, Progress::Uncertain, Effect::Restart); break;
  }
  return r;
}

PersistResult localI2(JournalStore& port, Journal* j, Built* scratch) {
  PersistResult r = start(authorizeLocalI2(*j));
  runI2(port, j, scratch, &r);
  return r;
}

}  // namespace

PersistResult persistT01(JournalStore& port, Journal* j, const NodeEvidence& ev, const Session& s,
                         const OtaRequest& r, const uint8_t admission_nonce[16], Built* scratch) {
  const PersistResult out = t01(port, j, ev, s, r, admission_nonce, scratch);
  std::memset(scratch, 0, sizeof *scratch);
  return out;
}

PersistResult persistBaseline(JournalStore& port, Journal* j, const NodeEvidence& ev, const Session& s,
                              const BaselineRequest& b, Built* scratch) {
  const PersistResult out = baseline(port, j, ev, s, b, scratch);
  std::memset(scratch, 0, sizeof *scratch);
  return out;
}

PersistResult persistLocalI2(JournalStore& port, Journal* j, Built* scratch) {
  const PersistResult out = localI2(port, j, scratch);
  std::memset(scratch, 0, sizeof *scratch);
  return out;
}

const char* progressName(Progress o) {
  switch (o) {
    case Progress::Refused: return "refused";
    case Progress::Durable: return "durable";
    case Progress::Initializing: return "initializing";
    case Progress::NotWritten: return "not_written";
    case Progress::WriteRefused: return "write_refused";
    case Progress::Uncertain: return "uncertain";
    case Progress::Invariant: return "invariant";
  }
  return "?";
}

const char* effectName(Effect e) {
  switch (e) {
    case Effect::None: return "none";
    case Effect::SendAdmissionRequest: return "send_admission_request";
    case Effect::RejectJournalWriteFailed: return "reject_journal_write_failed";
    case Effect::RejectFingerprintInvalid: return "reject_fingerprint_invalid";
    case Effect::RefreshHello: return "refresh_hello";
    case Effect::LocalFault: return "local_fault";
    case Effect::ReportInconsistent: return "report_inconsistent";
    case Effect::Restart: return "restart";
  }
  return "?";
}

}  // namespace OtaJournal
