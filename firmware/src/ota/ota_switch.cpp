// otadata evidence at the switch. See ota_switch.h.
#include "ota/ota_switch.h"

#include "ota/codes.h"

namespace OtaSwitch {

using OtaJournal::OtadataEntry;
using OtaJournal::OtadataEvidence;
using OtaJournal::Record;

namespace {

// Sector i of the snapshot, as the record stores it.
OtadataEntry snap(const Record& r, int i) {
  OtadataEntry e;
  e.intact = (r.snap_flags & (i == 0 ? OtaJournal::kSnapIntact0 : OtaJournal::kSnapIntact1)) != 0;
  e.blank = (r.snap_flags & (i == 0 ? OtaJournal::kSnapBlank0 : OtaJournal::kSnapBlank1)) != 0;
  e.seq = i == 0 ? r.snap_seq0 : r.snap_seq1;
  e.state = i == 0 ? r.snap_state0 : r.snap_state1;
  return e;
}

bool equal(const OtadataEntry& a, const OtadataEntry& b) {
  return a.intact == b.intact && a.blank == b.blank && a.seq == b.seq && a.state == b.state;
}

int predSector(const Record& r) { return (r.snap_flags & OtaJournal::kSnapPredSector) != 0 ? 1 : 0; }

// N(p): the states the predicted sector can show without a selection by this
// transaction: its own, plus aborted if it was pending_verify (the
// bootloader's rewrite).
bool inN(const OtadataEntry& p, uint8_t state) {
  return state == p.state || (p.state == OtaCodes::kOtaPendingVerify && state == OtaCodes::kOtaAborted);
}

}  // namespace

bool snapshotMatches(const Record& r, const OtadataEvidence& now) {
  if (!now.read_ok) return false;
  return equal(OtaJournal::decodeOtadataEntry(now.entry[0]), snap(r, 0)) &&
         equal(OtaJournal::decodeOtadataEntry(now.entry[1]), snap(r, 1));
}

Verdict classify(const Record& r, const OtadataEvidence& now) {
  Verdict v = {Class::Unread, 0};
  if (!now.read_ok) return v;
  const int ps = predSector(r);
  const OtadataEntry p = snap(r, ps), q = snap(r, 1 - ps);
  const OtadataEntry P = OtaJournal::decodeOtadataEntry(now.entry[ps]);
  const OtadataEntry Q = OtaJournal::decodeOtadataEntry(now.entry[1 - ps]);
  const uint32_t pred = r.pred_seq;
  // FOREIGN: the other sector changed; or P intact with a seq that is
  // neither pred_seq nor p's; or P.seq = p.seq != pred_seq with a state no
  // non-selection explains. A seq "of p" exists only when p was intact.
  const bool pSeq = P.intact && p.intact && P.seq == p.seq;
  if (!equal(Q, q) || (P.intact && P.seq != pred && !pSeq) || (pSeq && p.seq != pred && !inN(p, P.state))) {
    v.cls = Class::Foreign;
    return v;
  }
  // AMBIG: P not intact (blank or garbage: an erase cut after a completed
  // selection looks the same), or sequence reuse restored the snapshot.
  if (!P.intact || (P.seq == pred && pSeq && inN(p, P.state))) {
    v.cls = Class::Ambig;
    return v;
  }
  if (P.seq == pred) {  // set_boot is the only writer of pred_seq into that sector
    v.cls = Class::Sel;
    v.state = P.state;
    return v;
  }
  // Left: P intact, P.seq = p.seq != pred_seq, P.state in N(p): a selection
  // would have erased p irreversibly.
  v.cls = Class::NoSel;
  return v;
}

bool selectedNew(const Verdict& v) { return v.cls == Class::Sel && v.state == OtaCodes::kOtaNew; }

const char* className(Class c) {
  switch (c) {
    case Class::Unread: return "unread";
    case Class::Foreign: return "foreign";
    case Class::Ambig: return "ambig";
    case Class::Sel: return "sel";
    case Class::NoSel: return "nosel";
  }
  return "?";
}

}  // namespace OtaSwitch
