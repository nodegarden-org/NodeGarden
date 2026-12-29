#!/usr/bin/env bash
#
# manage-storage.sh — what the Appliance factory is holding, and what may go.
#
#   ./scripts/appliance/manage-storage.sh status
#   ./scripts/appliance/manage-storage.sh cleanup stale-runs [--dry-run]
#   ./scripts/appliance/manage-storage.sh cleanup runs --run=NAME
#   ./scripts/appliance/manage-storage.sh cleanup legacy-scratch [--dry-run]
#   ./scripts/appliance/manage-storage.sh adopt-payload DIR
#
# An Appliance build keeps several gigabytes on disk, in objects with very
# different rights: some are frozen inputs whose loss costs a re-acquisition,
# some are one invocation's disposable scratch, and some are finished
# artifacts nothing may remove. Before D3.6.4 a developer wanting room back
# had to know which was which, and `rm -rf ~/.cache/nodegarden/appliance`
# was the obvious wrong answer.
#
# So: `status` says what each thing IS, and cleanup can only ever be asked
# for one category, by name.
#
# WHAT THIS COMMAND WILL NEVER DELETE
#
#   the toolchain store        A1 Builder, B binfmt object, qemu-aarch64
#   the host setup record      B's same-boot registration
#   the Pi OS base cache       IMMUTABLE_CONTENT
#   the dependency store       IMMUTABLE_CONTENT
#   payload snapshots          IMMUTABLE_CONTENT
#   any artifact set           FINAL_OUTPUT
#
# and it runs no `docker system prune`, touches no image, and removes no
# volume. Docker garbage is Docker's business.
#
# `status` is READ-ONLY and needs nothing prepared: no binfmt registration,
# no Docker daemon, no root. Looking at files must never require the ability
# to build.

set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
# shellcheck source=scripts/appliance/lib.sh
source "${SCRIPT_DIR}/lib.sh"
# shellcheck source=scripts/appliance/workspace.sh
source "${SCRIPT_DIR}/workspace.sh"
# shellcheck source=scripts/appliance/payload/lib.sh
source "${SCRIPT_DIR}/payload/lib.sh"
# shellcheck source=scripts/appliance/builder/lib.sh
source "${SCRIPT_DIR}/builder/lib.sh"

usage() {
  sed -n '2,33p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'
}

DRY_RUN=0
RUN_NAME=""
ACTION=""
CATEGORY=""
ARG=""

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run)   DRY_RUN=1 ;;
    --run=*)     RUN_NAME="${1#*=}" ;;
    -h|--help)   usage; exit 0 ;;
    -*)          app_fail "Unknown option: $1" "" "Run with --help." ;;
    *)
      if   [ -z "$ACTION" ];   then ACTION="$1"
      elif [ -z "$CATEGORY" ]; then CATEGORY="$1"
      elif [ -z "$ARG" ];      then ARG="$1"
      else app_fail "Unexpected argument: $1" "" "Run with --help."
      fi ;;
  esac
  shift
done

appliance_ws_init

# ── Sizes ──────────────────────────────────────────────────────
# --one-file-system, and never through a symlink: a payload store entry may
# be a link to a snapshot that already lives elsewhere, and counting its
# bytes twice would report space that cannot be reclaimed twice.
#
# A directory holding root-owned scratch makes `du` exit non-zero even though
# it counted everything it could read. One line out, always, and a stated 0
# when there is genuinely nothing to say.
size_of() {
  local path="$1" bytes
  [ -e "$path" ] || { printf '0\n'; return 0; }
  bytes="$( { du -sB1 --one-file-system "$path" 2>/dev/null || true; } | head -1 | cut -f1)"
  printf '%s\n' "${bytes:-0}"
}

line() {  # class, label, size-bytes, note
  printf '  %-18s %-34s %10s  %s\n' "$1" "$2" "$(appliance_human "${3:-0}")" "${4:-}"
}

cmd_status() {
  local toolchain; toolchain="$(appliance_ws_toolchain_dir)"
  echo
  echo "NodeGarden Appliance storage"
  echo "  builder root: ${APPLIANCE_WS_ROOT}"
  echo "  toolchain:    ${toolchain}"
  echo

  app_step "IMMUTABLE_CONTENT — verified on every use, never removed here"
  line IMMUTABLE_CONTENT "toolchain/appliance-builder" \
    "$(size_of "${toolchain}/appliance-builder")" "preserved A1 Builder OCI"
  line IMMUTABLE_CONTENT "toolchain/appliance-binfmt" \
    "$(size_of "${toolchain}/appliance-binfmt")" "preserved B object + qemu-aarch64"
  line IMMUTABLE_CONTENT "cache" \
    "$(size_of "$APPLIANCE_WS_CACHE")" "pinned Pi OS base"
  line IMMUTABLE_CONTENT "deps" \
    "$(size_of "$APPLIANCE_WS_DEPS")" "frozen package objects + metadata"
  local pcount=0 p
  while IFS= read -r p; do [ -n "$p" ] && pcount=$((pcount + 1)); done \
    < <(appliance_ws_payload_candidates)
  line IMMUTABLE_CONTENT "payloads" \
    "$(size_of "$APPLIANCE_WS_PAYLOADS")" "store — ${pcount} entr(ies), searched by --payload-id"

  # The snapshots themselves, wherever this repository's tooling has written
  # them. Listed individually with their candidate id, because "which of
  # these is the qualified one" is the question the old layout could not
  # answer from a directory listing.
  local snap candidate
  for snap in "$APPLIANCE_WS_ROOT"/payload "$APPLIANCE_WS_ROOT"/payload-*; do
    [ -d "$snap" ] || continue
    [ -f "${snap}/${PAYLOAD_MANIFEST_NAME}" ] || continue
    candidate="$(sed -n 's/^CANDIDATE_ID=//p' "${snap}/${PAYLOAD_MANIFEST_NAME}" | head -1)"
    line IMMUTABLE_CONTENT "$(basename "$snap")" "$(size_of "$snap")" \
      "payload ${candidate:-<no candidate id>}"
  done

  app_step "HOST_BOOT_STATE — this boot's authority, never removed here"
  local record="${toolchain}/host/arm64-binfmt.json"
  if [ -f "$record" ]; then
    local recorded current
    recorded="$(sed -n 's/.*"boot_id": *"\([^"]*\)".*/\1/p' "$record" | head -1)"
    current="$(appliance_ws_boot_id)"
    if [ "$recorded" = "$current" ]; then
      line HOST_BOOT_STATE "toolchain/host" "$(size_of "${toolchain}/host")" \
        "ARM64 registration valid for this boot"
    else
      line HOST_BOOT_STATE "toolchain/host" "$(size_of "${toolchain}/host")" \
        "from an earlier boot — re-run setup-builder-host.sh"
    fi
  else
    line HOST_BOOT_STATE "toolchain/host" 0 "no setup record on this machine"
  fi
  line HOST_BOOT_STATE "state/locks" "$(size_of "$APPLIANCE_WS_LOCKS")" \
    "flock files — content-free, never removed"

  app_step "RUN_SCRATCH — one invocation each"
  local legacy
  while IFS= read -r legacy; do
    [ -n "$legacy" ] || continue
    line RUN_SCRATCH "${legacy#"${APPLIANCE_WS_ROOT}/"}" \
      "$(size_of "$legacy")" "legacy fixed workspace (cleanup legacy-scratch)"
  done < <(appliance_ws_list_legacy_scratch)

  local state dir any=0
  while IFS=$'\t' read -r state dir; do
    [ -n "$dir" ] || continue
    any=1
    local note
    case "$state" in
      live)    note="LIVE — a running operation owns this" ;;
      kept)    note="kept for debugging (cleanup runs --run=...)" ;;
      stale)   note="stale — reclaimable (cleanup stale-runs)" ;;
      unowned) note="NO OWNERSHIP MARKER — left alone, inspect by hand" ;;
      *)       note="$state" ;;
    esac
    line RUN_SCRATCH "runs/$(basename "$dir")" "$(size_of "$dir")" "$note"
  done < <(appliance_ws_list_runs)
  [ "$any" -eq 1 ] || line RUN_SCRATCH "runs" 0 "none"

  app_step "FINAL_OUTPUT — artifact sets, never removed here"
  local d found=0
  for d in "$APPLIANCE_WS_ROOT"/output*; do
    [ -d "$d" ] || continue
    local imgs=0 f
    for f in "$d"/*.img.xz; do [ -e "$f" ] && imgs=$((imgs + 1)); done
    [ "$imgs" -gt 0 ] || continue
    found=1
    line FINAL_OUTPUT "$(basename "$d")" "$(size_of "$d")" "${imgs} artifact set(s)"
  done
  [ "$found" -eq 1 ] || line FINAL_OUTPUT "output" 0 "none"

  # Anything under the builder root the taxonomy does not account for. It is
  # reported and never touched: an object with no lifecycle class is exactly
  # the thing this pass exists to stop happening quietly.
  app_step "Unclassified — reported, never removed"
  local unknown=0 entry
  for entry in "$APPLIANCE_WS_ROOT"/*; do
    [ -e "$entry" ] || continue
    [ "$(appliance_ws_class "$entry")" = "UNKNOWN" ] || continue
    unknown=1
    line UNKNOWN "$(basename "$entry")" "$(size_of "$entry")" "no lifecycle class"
  done
  [ "$unknown" -eq 1 ] || app_info "  (nothing)"

  echo
  app_info "Free space at ${APPLIANCE_WS_ROOT}: $(appliance_ws_free_mb "$APPLIANCE_WS_ROOT") MB"
  echo
}

# ── Cleanup ────────────────────────────────────────────────────
# Category-specific by construction: there is no "cleanup everything", and
# the only category that removes anything is run scratch.
cmd_cleanup() {
  case "$CATEGORY" in
    stale-runs)     cleanup_stale_runs ;;
    runs)           cleanup_named_run ;;
    legacy-scratch) cleanup_legacy_scratch ;;
    "")         app_fail "cleanup needs a category" \
                  "There is deliberately no 'cleanup everything': the categories have different owners and different rights." \
                  "  ${SCRIPT_PATH} cleanup stale-runs [--dry-run]
      ${SCRIPT_PATH} cleanup runs --run=NAME
      ${SCRIPT_PATH} cleanup legacy-scratch [--dry-run]" ;;
    *)          app_fail "Unknown cleanup category '${CATEGORY}'" \
                  "Only run scratch is ever removed by this command. Immutable content, host setup state and final outputs are not categories it accepts." \
                  "Try: stale-runs, runs, legacy-scratch" ;;
  esac
}

cleanup_stale_runs() {
  local state dir selected=0 skipped=0
  app_step "Stale run scratch"
  while IFS=$'\t' read -r state dir; do
    [ -n "$dir" ] || continue
    case "$state" in
      stale)
        selected=$((selected + 1))
        if [ "$DRY_RUN" -eq 1 ]; then
          app_info "would remove  $(basename "$dir")  ($(appliance_human "$(size_of "$dir")"))"
        else
          app_info "removing      $(basename "$dir")  ($(appliance_human "$(size_of "$dir")"))"
          appliance_ws_rm_run "$dir" || app_warn "Could not remove $(basename "$dir")"
        fi ;;
      live)
        skipped=$((skipped + 1))
        app_info "keeping       $(basename "$dir")  — a running operation owns it" ;;
      kept)
        skipped=$((skipped + 1))
        app_info "keeping       $(basename "$dir")  — preserved deliberately with --keep-work" ;;
      unowned)
        skipped=$((skipped + 1))
        app_warn "keeping       $(basename "$dir")  — no ownership marker, so nothing here can prove it is dead" ;;
    esac
  done < <(appliance_ws_list_runs)

  if [ "$selected" -eq 0 ]; then
    app_ok "No stale run scratch"
  elif [ "$DRY_RUN" -eq 1 ]; then
    app_info "Dry run: nothing was removed. Re-run without --dry-run."
  else
    app_ok "Reclaimed ${selected} run workspace(s)"
  fi
  [ "$skipped" -eq 0 ] || app_info "${skipped} left alone."
}

# The fixed workspaces the pre-D3.6.4 tooling shared. Nothing writes to them
# any more, so on a machine that has run a build since this change they hold
# only what the last old-style invocation left — which on this developer's
# disk is around fifteen gigabytes of 5 GB working images.
cleanup_legacy_scratch() {
  local dir count=0
  app_step "Legacy fixed workspaces"
  while IFS= read -r dir; do
    [ -n "$dir" ] || continue
    count=$((count + 1))
    if [ "$DRY_RUN" -eq 1 ]; then
      app_info "would remove  ${dir}  ($(appliance_human "$(size_of "$dir")"))"
    else
      app_info "removing      ${dir}  ($(appliance_human "$(size_of "$dir")"))"
      appliance_ws_rm_legacy_scratch "${dir#"${APPLIANCE_WS_ROOT}/"}" \
        || app_warn "Could not remove ${dir}"
    fi
  done < <(appliance_ws_list_legacy_scratch)

  if [ "$count" -eq 0 ]; then
    app_ok "No legacy fixed workspaces"
  elif [ "$DRY_RUN" -eq 1 ]; then
    app_info "Dry run: nothing was removed. Re-run without --dry-run."
  else
    app_ok "Reclaimed ${count} legacy workspace(s)"
  fi
}

cleanup_named_run() {
  [ -n "$RUN_NAME" ] || app_fail "cleanup runs needs --run=NAME" \
    "Naming the run is deliberate: this is the category that can also hold a workspace somebody kept on purpose with --keep-work." \
    "  ${SCRIPT_PATH} status"
  local dir="${APPLIANCE_WS_RUNS}/${RUN_NAME}"
  [ -d "$dir" ] || app_fail "No such run: ${RUN_NAME}" "" "  ${SCRIPT_PATH} status"
  local state; state="$(appliance_ws_run_state "$dir")"
  [ "$state" != "live" ] || app_fail \
    "Run ${RUN_NAME} is live" \
    "A process is using this workspace right now. Removing it would pull a mounted image out from under a running build." \
    "Wait for it to finish."
  if [ "$DRY_RUN" -eq 1 ]; then
    app_info "would remove ${dir} ($(appliance_human "$(size_of "$dir")"))"
    return 0
  fi
  appliance_ws_rm_run "$dir"
  app_ok "Removed ${RUN_NAME}"
}

# ── Publishing a payload into the store ────────────────────────
# The store is what --payload-id searches. Adoption does not verify the
# payload's contents against anything except its own manifest — selection
# does that, every time, against the pin — so this is a filing operation and
# says so. It never copies gigabytes: the entry is a link to where the
# snapshot already lives.
cmd_adopt_payload() {
  local dir="${CATEGORY}"
  [ -n "$dir" ] || app_fail "adopt-payload needs a directory" "" \
    "  ${SCRIPT_PATH} adopt-payload ~/.cache/nodegarden/appliance/payload-clean-520fa81"
  dir="$(readlink -f "$dir")"
  [ -d "$dir" ] || app_fail "No such directory: ${dir}" "" ""
  [ -f "${dir}/${PAYLOAD_MANIFEST_NAME}" ] || app_fail \
    "That is not a payload directory" \
    "It carries no ${PAYLOAD_MANIFEST_NAME}." ""

  local candidate identity pinned
  candidate="$(sed -n 's/^CANDIDATE_ID=//p' "${dir}/${PAYLOAD_MANIFEST_NAME}" | head -1)"
  [ -n "$candidate" ] || app_fail "${PAYLOAD_MANIFEST_NAME} declares no CANDIDATE_ID" "" ""
  identity="$(payload_identity "$dir")" || app_fail \
    "Could not compute the payload's identity" "" ""

  mkdir -p "$APPLIANCE_WS_PAYLOADS"
  local entry="${APPLIANCE_WS_PAYLOADS}/${candidate}"
  if [ -e "$entry" ] || [ -L "$entry" ]; then
    local existing; existing="$(readlink -f "$entry")"
    [ "$existing" = "$dir" ] || app_fail \
      "The store already holds a different ${candidate}" \
      "Present: ${existing}
  Offered: ${dir}" \
      "Remove the store entry yourself if you meant to replace it."
    app_ok "Already in the store: ${candidate}"
  else
    ln -s -- "$dir" "$entry"
    app_ok "Adopted ${candidate} into ${APPLIANCE_WS_PAYLOADS}"
  fi
  app_info "identity ${identity}"
  if pinned="$(payload_identity_pinned "$candidate")"; then
    if [ "$pinned" = "$identity" ]; then
      app_ok "Matches the pin — selectable with --payload-id=${candidate}"
    else
      app_warn "identity.pin records ${pinned} for ${candidate}"
      app_warn "This payload will NOT be selected by --payload-id=${candidate}."
    fi
  else
    app_warn "${candidate} is not pinned in identity.pin — a build will refuse it"
    app_warn "unless it is run with --unqualified-payload."
  fi
}

case "$ACTION" in
  status)        cmd_status ;;
  cleanup)       cmd_cleanup ;;
  adopt-payload) cmd_adopt_payload ;;
  ""|help)       usage ;;
  *)             app_fail "Unknown action '${ACTION}'" "" "Run with --help." ;;
esac
