#!/usr/bin/env python3
"""Behavioral Package 4 mutants, compiled outside the worktree.

Run from any directory: python3 firmware/test/post_boot_mutations.py --output DIR
The unchanged multi-boot suite must pass first. A mutant is detected only
by exit 1 with a FAIL assertion; compile errors, crashes, setup failures and
timeouts are errors, never detections. Every edit has one exact anchor.
Tests exercise production Core, builders, classifier and real ESP adapter
over the fault-injecting IDF model. Logs and source digests are retained.
"""
import argparse
import hashlib
import json
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

FW = Path(__file__).resolve().parents[1]
SRC = ("ota_core journal_txn journal_persist journal_build journal_authorize "
       "ota_exec candidate_image ota_switch post_boot ota_inbound ota_session "
       "journal_state journal_write journal_select journal_record protocol_v1 "
       "canonical_json sha256 image_identity http_get ota_exec_esp ota_boot_esp restart_budget").split()
MUTANTS = {}


def add(name, file, old, new):
    MUTANTS[name] = (file, old, new)


add("t08_retry_instead_of_restart", "ota_core",
    """      if (st.effect != StepEffect::Written) {
        st.effect = StepEffect::Restart;
        haltFor(Cause::Mandatory);
      }
      break;
    case OtaPostBoot::Write::Confirmed:""",
    """      *trial_due = st.effect != StepEffect::Written;
      break;
    case OtaPostBoot::Write::Confirmed:""")
add("t09_api_error_ignored", "ota_core", "if (ok && r != nullptr && OtaPostBoot::confirmObserved(*r, run, od))",
    "if (r != nullptr && OtaPostBoot::confirmObserved(*r, run, od))")
add("t09_no_post_observation", "ota_core", "ok && r != nullptr && OtaPostBoot::confirmObserved(*r, run, od)",
    "ok && r != nullptr")
add("t09_failed_journal_continues", "ota_core",
    """  st.effect = StepEffect::Restart;
  haltFor(Cause::Mandatory);
  return st;
}

// T10""",
    """  st.effect = StepEffect::None;
  return st;
}

// T10""")
add("t10_deadline_disabled", "ota_core", "const bool expired = deadlinePassed();", "const bool expired = false;")
add("t09_deadline_not_rechecked", "ota_core", "} else if (deadlinePassed()) {", "} else if (false) {")
add("health_without_grant", "ota_core", "return granted(s) && ramFence(s) == 0", "return ramFence(s) == 0")
add("ru_recover_later_same_boot", "ota_core", "recovery_unread_ = pb_unread_ || !run.identity_known || !otadata.read_ok;",
    "recovery_unread_ = !run.identity_known || !otadata.read_ok;")
add("local_safety_disabled", "ota_core", 'st = rollbackOrHold("local_safety", "not_this_boots_trial", now);',
    "st = kNone;")
add("rp3_without_api_valid", "post_boot",
    "dOk && dest == OtaCodes::kOtaValid && trial && run.img_state == OtaCodes::kOtaValid",
    "dOk && dest == OtaCodes::kOtaValid && trial")
add("rp3_without_trial", "post_boot",
    "dOk && dest == OtaCodes::kOtaValid && trial && run.img_state == OtaCodes::kOtaValid",
    "dOk && dest == OtaCodes::kOtaValid && run.img_state == OtaCodes::kOtaValid")
add("rp2_restarts_old_trial", "post_boot", "dOk && dest == OtaCodes::kOtaPendingVerify && !trial",
    "dOk && dest == OtaCodes::kOtaPendingVerify")
add("rollback_wrong_reset_reason", "post_boot",
    "trial ? OtaCodes::kRollbackTrialReset : OtaCodes::kRollbackNotConfirmed",
    "OtaCodes::kRollbackNotConfirmed")
add("fallback_claims_trial_rejected", "post_boot", "OtaCodes::kRollbackFallbackBoot, dest",
    "OtaCodes::kRollbackTrialRejected, dest")
add("rp7_blank_claims_failure", "post_boot",
    "return rolledBack(Row::RP7, OtaCodes::kRollbackUnspecified, dest);",
    "return make(Row::RV2, Write::Failed);")
add("identity_length_ignored", "post_boot", "run.identity_known && run.len == len &&", "run.identity_known &&")
add("identity_hash_ignored", "post_boot", "std::memcmp(run.sha256, sha, 32) == 0", "true")
add("t09_wrong_phase_allowed", "post_boot", "if (r.phase != OtaCodes::kPhaseTrial) return Guard::Phase;", "")
add("t09_wrong_boot_allowed", "post_boot",
    "if (boot_id == nullptr || std::memcmp(r.trial_boot_id, boot_id, 16) != 0) return Guard::Boot;", "")
add("t09_labels_ignored", "post_boot",
    """  if (!sameLabel(fw_version, r.target_version, sizeof r.target_version) ||
      !sameLabel(fw_build_hash, r.target_build_hash, sizeof r.target_build_hash))
    return Guard::Labels;""", "")
add("t09_pre_state_ignored", "post_boot",
    "  else if (run.img_state != OtaCodes::kOtaPendingVerify) return Guard::State;\n", "\n")
add("t09_pre_raw_ignored", "post_boot",
    "if (v.cls != OtaSwitch::Class::Sel || v.state != OtaCodes::kOtaPendingVerify) return Guard::Otadata;", "")
add("t09_post_api_ignored", "post_boot", "if (run.img_state != OtaCodes::kOtaValid) return false;", "")
add("t09_post_identity_ignored", "post_boot",
    "if (!runs(run, r.dest_slot, r.artifact_sha256, r.artifact_size)) return false;", "")
add("t09_post_raw_ignored", "post_boot",
    "return v.cls == OtaSwitch::Class::Sel && v.state == OtaCodes::kOtaValid;", "return true;")
add("rollback_wrong_active_slot", "post_boot",
    "return a.present && a.slot == run.slot && a.state == OtaCodes::kOtaPendingVerify;",
    "return a.present && a.state == OtaCodes::kOtaPendingVerify;")
add("foreign_other_sector_ignored", "ota_switch", "!equal(Q, q) || ", "")
add("blank_is_nonselection", "ota_switch",
    "v.cls = Class::Ambig;", "v.cls = Class::NoSel;")
add("trial_id_is_admitting_boot", "journal_txn",
    "std::memcpy(r.trial_boot_id, boot_id, 16);", "std::memcpy(r.trial_boot_id, r.admit_boot_id, 16);")
add("installed_wrong_boot", "journal_txn",
    "std::memcpy(s.event_boot_id, r->admit_boot_id, 16);",
    "std::memcpy(s.event_boot_id, r->trial_boot_id, 16);")
add("confirmed_wrong_reset", "journal_txn",
    "s.reset_reason = reset_reason;", "s.reset_reason = OtaCodes::kResetUnknown;")
add("rollback_uses_target_identity", "journal_txn",
    "const bool confirmed = s.kind == OtaCodes::kKindConfirmed;", "const bool confirmed = true;")
add("health_armed_before_receipt", "ota_core",
    "same(r->slots[2].event_boot_id, boot_, 16) && (finalMask(s, *r) & 4u) != 0",
    "same(r->slots[2].event_boot_id, boot_, 16)")
add("health_from_old_boot", "ota_core",
    "same(r->slots[2].event_boot_id, boot_, 16) && (finalMask(s, *r) & 4u) != 0",
    "(finalMask(s, *r) & 4u) != 0")
add("retire_on_partial_receipts", "journal_txn",
    "if ((final_mask & present) != present) return refuse(out, TxnError::Nothing);",
    "if ((final_mask & present) == 0) return refuse(out, TxnError::Nothing);")
add("receipt_wrong_digest_accepted", "ota_core",
    "r->slots[slot].kind == OtaCodes::kKindEmpty || !same(digest, r->slots[slot].payload_sha256, 32)",
    "r->slots[slot].kind == OtaCodes::kKindEmpty")
add("replay_drops_earlier_boot_confirmation", "ota_core",
    "if (r == nullptr || slot < 0 || slot > 2) return 0;",
    "if (r == nullptr || slot < 0 || slot > 2 || (slot == 2 && !same(r->slots[2].event_boot_id, boot_, 16))) return 0;")
add("event_relabelled_to_new_generation", "journal_txn",
    'idText("gen_", r.txn_generation, 16, gen);', 'idText("gen_", r.assoc_generation, 16, gen);')
# ---- Acceptance remediation: one mutant per reviewed defect (§15) ----------------
# A1: an answered hello that is not GRANTED (recovery_pending, unknown,
# fenced authority) counted as health (the reviewed behaviour).
add("health_accepts_any_registration", "ota_core", "return granted(s) && ramFence(s) == 0",
    "return evidenceFlows(s) && ramFence(s) == 0")
add("health_ignores_readiness", "ota_core", " && app_ready_ != nullptr && app_ready_();", ";")
add("health_ignores_fence", "ota_core", "ramFence(s) == 0 && (r.life_flags & kFences) == 0 && ", "")
# Wi-Fi loss during the guard read: the barrier is not sampled at the boundary.
add("boundary_loss_ignored", "ota_core", " || !trialHealthy(s, *r) || !stillCurrent(s)) {",
    " || !trialHealthy(s, *r)) {")
# A2: the single early API observation decides the supervision (reviewed).
add("supervision_from_api_only", "ota_core", "  sup_ = OtaPostBoot::supervision(run, otadata);\n",
    "  sup_ = run.img_state == OtaCodes::kOtaPendingVerify ? OtaPostBoot::Supervision::Pending\n"
    "                                                       : OtaPostBoot::Supervision::NotPending;\n")
add("inconclusive_is_not_pending", "post_boot",
    "  if (!known || run.img_state == OtaCodes::kImgError || run.img_state == OtaCodes::kImgNoEntry)\n"
    "    return Supervision::Unknown;",
    "  if (!known || run.img_state == OtaCodes::kImgError)\n    return Supervision::Unknown;")
add("unread_guard_is_failure", "post_boot", "return unread ? Guard::Unavailable : Guard::Ok;",
    "return unread ? Guard::State : Guard::Ok;")
add("t10_read_error_ends_supervision", "ota_core",
    """  if (c == OtaPostBoot::Rollback::Unavailable) {
    st.why = "evidence_unavailable";""",
    """  if (c == OtaPostBoot::Rollback::Unavailable) {
    sup_ = OtaPostBoot::Supervision::NotPending;
    st.why = "evidence_unavailable";""")
# B2 / PB-5: the reviewed permanent hold after one failed call; unbounded
# retries; an uncertain outcome retried; a hold never reassessed.
add("rollback_failure_holds_forever", "ota_core", "  if (unchanged && ++rb_failed_ < kRollbackAttempts) {",
    "  if (unchanged) {\n    hold_ = true;\n    return st;\n  }\n  if (false) {")
add("rollback_retries_unbounded", "ota_core", "++rb_failed_ < kRollbackAttempts", "++rb_failed_ < 250")
add("rollback_uncertain_retried", "ota_core",
    "const bool unchanged = od.read_ok && std::memcmp(od.entry, before.entry, sizeof od.entry) == 0;",
    "const bool unchanged = true;")
add("hold_never_reassessed", "ota_core", "    reassessAfter(now_ms, hold_wait_ms_);",
    "    reassessAfter(now_ms, 0xFFFFFFF0u);")
# PB-6: the same-slot alternate accepted.
add("alternate_slot_unchecked", "post_boot",
    "rollbackTargetsRunning(run, otadata) && alternateDistinct(run, otadata) ? Rollback::Safe",
    "rollbackTargetsRunning(run, otadata) ? Rollback::Safe")
# C / PB-3: overdue observations scheduled from the receipt (reviewed), and
# the same uptime sent twice.
add("health_scheduled_from_receipt", "ota_core",
    "return beacon_n_ == 0 || elapsed(now_ms, beacon_last_ms_, kHealthEveryMs);",
    "return elapsed(now_ms, beacon_ms_, kHealthFirstMs + static_cast<uint32_t>(beacon_n_) * kHealthEveryMs);")
add("health_same_uptime_resent", "ota_core", "return beacon_n_ == 0 || uptime_s > beacon_up_;", "return true;")
# B1 / PB-7: the cross-boot budget never refuses; a garbled cell trusted.
add("budget_unbounded", "restart_budget", "  if (n >= kMax) return false;\n", "")
add("budget_trusts_garbage", "restart_budget", "return valid(c) ? c.used : 0;", "return c.used <= kMax ? c.used : 0;")
add("journal_uncertainty_continues", "ota_core",
    """    case TxnProgress::Uncertain:
    case TxnProgress::Invariant:""",
    """    case TxnProgress::Uncertain: st.effect = StepEffect::NotWritten; break;
    case TxnProgress::Invariant:""")

# Re-acceptance (docs/OTA_POST_BOOT_RECOVERY.md §16).
# Finding 2: an erased / entry-less otadata read as a positive witness.
add("no_raw_witness_needed", "post_boot", "  if (!own) return Supervision::Unknown;\n",
    "  if (!own) return Supervision::NotPending;\n")
# Finding 5: the reject decision is not latched (a later pass may confirm).
add("reject_not_latched", "ota_core", "  reject_ = true;  // selected: T09 is closed for this boot\n", "\n")
# PB-1: the deferred TRIAL is written after the deadline / after T10.
add("t08_after_deadline", "ota_core", "      if (deadlinePassed()) {\n", "      if (false) {\n")
add("deadline_not_latched", "ota_core",
    "  if (!deadline_passed_ && boot_clock_ != nullptr && elapsed(boot_clock_(), 0, kTrialDeadlineMs))\n"
    "    deadline_passed_ = true;\n  return deadline_passed_;",
    "  return boot_clock_ != nullptr && elapsed(boot_clock_(), 0, kTrialDeadlineMs);")
# PB-7: a boot-state restart classified as storage.
add("switch_restart_is_storage", "ota_core",
    "  st.effect = StepEffect::Restart;\n  haltFor(Cause::Mandatory);\n  return st;\n}\n\n// ---- Post-boot",
    "  st.effect = StepEffect::Restart;\n  halted_ = true;\n  cause_ = Cause::Storage;\n  return st;\n}\n\n"
    "// ---- Post-boot")
add("trial_restart_is_storage", "ota_core",
    "        st.effect = StepEffect::Restart;\n        haltFor(Cause::Mandatory);\n      }\n      break;",
    "        st.effect = StepEffect::Restart;\n        haltFor(Cause::Storage);\n      }\n      break;")
# PB-7: the RTC cell survives any reset / another image.
add("budget_kept_across_power_on", "restart_budget",
    "software_reset && valid(*c) && sameImage(*c, run)", "valid(*c) && sameImage(*c, run)")
add("budget_ignores_image", "restart_budget",
    "software_reset && valid(*c) && sameImage(*c, run)", "software_reset && valid(*c)")
add("budget_prefix_only", "restart_budget", "run.sha256, sizeof c.image", "run.sha256, 4")
add("budget_unknown_identity", "restart_budget", "run.identity_known && ", "")
add("budget_stale_observation", "restart_budget", "!sameImage(c, run) || ", "")
add("budget_ignores_api", "restart_budget", "run.img_state != OtaCodes::kOtaValid || ", "")
add("budget_duplicate_slot", "restart_budget", "found || e.state", "e.state")
add("budget_ignores_raw_state", "restart_budget", "found || e.state != OtaCodes::kOtaValid", "found")
# Finding 3: the startup backstop.
add("backstop_pending_only", "ota_boot_esp", "  s_guard = sup != OtaPostBoot::Supervision::NotPending;",
    "  s_guard = sup == OtaPostBoot::Supervision::Pending;")
add("backstop_failure_tolerated", "ota_boot_esp",
    "  if (!s_backstop && sup == OtaPostBoot::Supervision::Pending) esp_restart();\n", "\n")
add("handoff_trusts_enable", "ota_boot_esp",
    "(!pending || esp_task_wdt_status(nullptr) == ESP_OK)", "(!pending || true)")
add("hold_keeps_startup_timer", "ota_core", "      boot_ctl_->onRollbackHold();\n", "")
add("dispatched_timer_ignores_disarm", "ota_boot_esp",
    "  if (s_backstop.exchange(0)) esp_restart();", "  esp_restart();")
add("halt_loop_unbounded", "ota_boot_esp",
    "  if (s_guard && esp_timer_get_time() >= s_deadlineUs) esp_restart();", "  (void)s_guard;")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check-anchors", action="store_true")
    args = parser.parse_args()
    for name, (file, old, _) in MUTANTS.items():
        count = (FW / "src/ota" / (file + ".cpp")).read_text().count(old)
        if count != 1:
            raise RuntimeError(f"{name}: anchor occurs {count} times")
    if args.check_anchors:
        print(f"{len(MUTANTS)} mutation anchors valid")
        return 0
    out = args.output or Path(tempfile.mkdtemp(prefix="post-boot-mutants-"))
    out.mkdir(parents=True, exist_ok=True)
    sources = [FW / "src/ota" / (s + ".cpp") for s in SRC]
    sources += [FW / "test/idf_shim/idf_shim.cpp", FW / "test/test_ota_post_boot.cpp"]
    flags = ["g++", "-std=c++11", "-DNG_OTA_EXECUTOR_ESP", "-DNG_OTA_DEFERRED_VALIDATION",
             "-I", str(FW / "src"), "-I", str(FW / "test/idf_shim")]
    digests = {str(p.relative_to(FW)): hashlib.sha256(p.read_bytes()).hexdigest()
               for p in sources + list((FW / "src/ota").glob("*.h")) +
               [FW / "test/test_ota_execution.cpp", Path(__file__).resolve()]}
    (out / "source-sha256.json").write_text(json.dumps(digests, indent=2) + "\n")

    def compile_one(p):
        obj = out / (p.stem + ".o")
        result = subprocess.run(flags + ["-c", str(p), "-o", str(obj)], capture_output=True, text=True, timeout=120)
        (out / (p.stem + ".compile.log")).write_text(result.stdout + result.stderr)
        if result.returncode:
            raise RuntimeError(f"baseline compile failed: {p}")
        return obj

    with ThreadPoolExecutor(max_workers=4) as pool:
        objects = list(pool.map(compile_one, sources))

    def link_run(name, objs):
        binary = out / name
        cc = subprocess.run(["g++"] + list(map(str, objs)) + ["-o", str(binary)],
                            capture_output=True, text=True, timeout=120)
        (out / (name + ".link.log")).write_text(cc.stdout + cc.stderr)
        if cc.returncode:
            return "error", ["link failure"]
        try:
            run = subprocess.run([str(binary)], cwd=FW, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            return "error", ["timeout"]
        (out / (name + ".run.log")).write_text(run.stdout + run.stderr)
        failures = [line for line in run.stdout.splitlines() if line.startswith("FAIL ")]
        if run.returncode == 0:
            return "passed", []
        if run.returncode == 1 and failures and "SETUP FAILURE" not in run.stdout:
            return "detected", failures
        return "error", [f"exit {run.returncode}"]

    status, failures = link_run("unmutated", objects)
    if status != "passed":
        raise RuntimeError(f"unmutated suite did not pass: {status} {failures}")
    results = {}
    for name, (file, old, new) in MUTANTS.items():
        source = out / (name + ".cpp")
        source.write_text((FW / "src/ota" / (file + ".cpp")).read_text().replace(old, new))
        obj = out / (name + ".o")
        cc = subprocess.run(flags + ["-c", str(source), "-o", str(obj)],
                            capture_output=True, text=True, timeout=120)
        (out / (name + ".compile.log")).write_text(cc.stdout + cc.stderr)
        if cc.returncode:
            status, failures = "error", ["compile failure"]
        else:
            mutated = [obj if p.stem == file else o for p, o in zip(sources, objects)]
            status, failures = link_run(name, mutated)
        results[name] = {"status": status, "assertions": failures}
        print(name, status, failures[0] if failures else "", flush=True)
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    detected = sum(r["status"] == "detected" for r in results.values())
    print(f"post-boot mutants: {detected}/{len(results)} detected; evidence: {out}")
    return int(detected != len(results))


if __name__ == "__main__":
    raise SystemExit(main())

