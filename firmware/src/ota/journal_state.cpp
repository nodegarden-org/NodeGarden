// Derived journal state (F1-B2C-A). See journal_state.h.
#include "ota/journal_state.h"

#include <cstring>

#include "ota/codes.h"

namespace OtaJournal {

namespace {

// C-3, as journal_write.cpp's gate: both keys VALID1 with init_incomplete.
bool twoI1(const Journal& j) {
  for (int k = 0; k < 2; ++k) {
    if (j.key[k].cls != KeyClass::Valid1 || (j.key[k].rec.life_flags & kLifeInitIncomplete) == 0) return false;
  }
  return true;
}

// The selected record, or null. The holder must be VALID1 (S6: both are,
// with identical bytes, so key A stands for both).
const Record* held(const Journal& j) {
  switch (j.sel.holder) {
    case Holder::A:
    case Holder::Both: return j.key[0].cls == KeyClass::Valid1 ? &j.key[0].rec : nullptr;
    case Holder::B: return j.key[1].cls == KeyClass::Valid1 ? &j.key[1].rec : nullptr;
    case Holder::None: break;
  }
  return nullptr;
}

bool holds(State s) { return s == State::Selected || s == State::Initializing || s == State::Degraded; }

// §7.4 D5 against last_running_*: mismatch and not-valid bits are positive
// D5 conditions (kExtPositive); the unknown bits only say an observation is
// unavailable (C-4). 0 only when everything was observed and matches.
uint8_t evidenceBits(const Record& r, const RunningEvidence& run) {
  uint8_t c = 0;
  if (run.slot != kRunningOta0 && run.slot != kRunningOta1) c |= kExtSlotUnknown;
  else if (run.slot != r.last_running_slot) c |= kExtSlotMismatch;
  if (!run.identity_known) c |= kExtIdentityUnknown;
  else if (run.len != r.last_running_len || std::memcmp(run.sha256, r.last_running_sha256, 32) != 0)
    c |= kExtIdentityMismatch;
  if (run.img_state != OtaCodes::kOtaValid) c |= kExtNotValid;
  return c;
}

void setState(DerivedState* d, JournalState s, Via v, Resolution r) {
  d->state = s;
  d->via = v;
  d->resolution = r;
}

}  // namespace

DerivedState deriveState(const Journal& j, const RunningEvidence& run) {
  const Selection& sel = j.sel;
  DerivedState d;
  std::memset(&d, 0, sizeof d);
  d.rule = sel.rule;
  d.holder = sel.holder;
  d.mark = sel.reportMark;

  const Record* rec = held(j);
  if (holds(sel.state) != (rec != nullptr) || (!holds(sel.state) && sel.holder != Holder::None)) {
    // Not reachable from loadJournal or the writer: an in-memory programming
    // error, not an S4/S8 journal on storage. Report inconsistent (as §7.3
    // W1) and authorize nothing: no holder, no resolution, no permit.
    setState(&d, JournalState::Inconsistent, Via::Invariant, Resolution::None);
    d.holder = Holder::None;
    d.mark = sel.maxMark;
  } else {
    switch (sel.state) {
      case State::ReadError: setState(&d, JournalState::ReadError, Via::Selection, Resolution::RetryNextBoot); break;
      case State::Unreadable: setState(&d, JournalState::Unreadable, Via::Selection, Resolution::NotThisImage); break;
      case State::Initializing: setState(&d, JournalState::Initializing, Via::Selection, Resolution::Local); break;
      case State::Inconsistent:
        setState(&d, JournalState::Inconsistent, Via::Selection, twoI1(j) ? Resolution::UsbOnly : Resolution::Operator);
        break;
      case State::Conflict: setState(&d, JournalState::Conflict, Via::Selection, Resolution::Operator); break;
      case State::Degraded:
        setState(&d, JournalState::Degraded, Via::Selection,
                 sel.next == Next::RD1 ? Resolution::RD1First : Resolution::Automatic);
        break;
      case State::Absent: setState(&d, JournalState::Absent, Via::Selection, Resolution::Automatic); break;
      case State::Corrupt: setState(&d, JournalState::Corrupt, Via::Selection, Resolution::Operator); break;
      case State::Selected:
        if ((rec->life_flags & kLifeProtocolError) != 0) {
          setState(&d, JournalState::ProtocolError, Via::D1, Resolution::Operator);
        } else if (rec->phase == OtaCodes::kPhaseUnresolved) {
          setState(&d, JournalState::Unresolved, Via::D2, Resolution::Automatic);
          d.problem = rec->unres_reason;
        } else if (rec->phase != OtaCodes::kPhaseNone) {
          setState(&d, JournalState::Active, Via::D3, Resolution::None);
        } else if (rec->record_seq > kRecordSeqReserve) {
          setState(&d, JournalState::Exhausted, Via::D4, Resolution::Automatic);
        } else if (((d.external = evidenceBits(*rec, run)) & kExtPositive) != 0) {
          setState(&d, JournalState::ExternalChange, Via::D5, Resolution::Automatic);
        } else {
          // D6; d.external may still hold unknown bits (C-4): idle, not ready.
          setState(&d, JournalState::Idle, Via::D6, Resolution::None);
        }
        break;
    }
    if (rec != nullptr) d.phase = rec->phase;
  }

  d.permits_operation = d.state == JournalState::Idle && d.external == 0 && !j.blocked;
  if (run.img_state == OtaCodes::kOtaPendingVerify)
    d.safety = d.state == JournalState::Active ? LocalSafety::Recovery : LocalSafety::NoConfirm;
  else
    d.safety = LocalSafety::NotPending;
  return d;
}

const char* journalStateToken(JournalState s) {
  switch (s) {
    case JournalState::Absent: return "absent";
    case JournalState::Initializing: return "initializing";
    case JournalState::Idle: return "idle";
    case JournalState::Active: return "active";
    case JournalState::Unresolved: return "unresolved";
    case JournalState::Degraded: return "degraded";
    case JournalState::ExternalChange: return "external_change";
    case JournalState::Exhausted: return "exhausted";
    case JournalState::ProtocolError: return "protocol_error";
    case JournalState::Corrupt: return "corrupt";
    case JournalState::Conflict: return "conflict";
    case JournalState::Inconsistent: return "inconsistent";
    case JournalState::Unreadable: return "unreadable";
    case JournalState::ReadError: return "read_error";
  }
  return "?";
}

const char* viaName(Via v) {
  switch (v) {
    case Via::Selection: return "selection";
    case Via::D1: return "D1";
    case Via::D2: return "D2";
    case Via::D3: return "D3";
    case Via::D4: return "D4";
    case Via::D5: return "D5";
    case Via::D6: return "D6";
    case Via::Invariant: return "invariant";
  }
  return "?";
}

const char* resolutionName(Resolution r) {
  switch (r) {
    case Resolution::None: return "none";
    case Resolution::RD1First: return "r_d1_first";
    case Resolution::Automatic: return "automatic";
    case Resolution::Local: return "local";
    case Resolution::Operator: return "operator";
    case Resolution::UsbOnly: return "usb_only";
    case Resolution::RetryNextBoot: return "retry_next_boot";
    case Resolution::NotThisImage: return "not_this_image";
  }
  return "?";
}

const char* localSafetyName(LocalSafety s) {
  switch (s) {
    case LocalSafety::NotPending: return "not_pending";
    case LocalSafety::NoConfirm: return "no_confirm";
    case LocalSafety::Recovery: return "recovery";
  }
  return "?";
}

}  // namespace OtaJournal
