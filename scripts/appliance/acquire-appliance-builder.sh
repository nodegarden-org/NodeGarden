#!/usr/bin/env bash
#
# acquire-appliance-builder.sh — make the pinned Appliance builder toolchain
# available, and preserve it where Docker cannot lose it.
#
#   ./scripts/appliance/acquire-appliance-builder.sh
#   ./scripts/appliance/acquire-appliance-builder.sh --status
#   ./scripts/appliance/acquire-appliance-builder.sh --preserve
#   ./scripts/appliance/acquire-appliance-builder.sh --archive=PATH
#
#   --status      report what is present. Changes nothing.
#   --preserve    export the verified local builder to the object store.
#   --archive=P   use this archive instead of the store's own path.
#
# WHY THIS IS A SEPARATE COMMAND
#
# Because acquiring a toolchain and using one are different acts, and the
# whole of D3.6.2 rests on keeping them apart. An image build that can
# quietly produce its own builder cannot say what built it; that is what
# every Appliance entry point used to do, four times over, with a
# `docker build` at the top of its dispatch path.
#
# So the builder became a frozen input, and inputs are ACQUIRED — explicitly,
# by a human, as a decision — exactly like the frozen .deb closure that
# acquire-appliance-dependencies.sh writes. Nothing in a normal build runs
# this script.
#
# WHAT THIS DOES NOT DO
#
# It does not build a builder. There is no `docker build` here and there will
# not be one: if the preserved object is gone, reconstructing an equivalent
# builder is a provenance question — which Debian snapshot, which package
# closure — and answering it by re-running apt-get today would produce a
# third toolchain while looking like a repair.
#
# It does not pull one either. Every operation below is against the local
# Docker store or a local file.
#
# WHERE THE PRESERVED OBJECT LIVES
#
#   ~/.cache/nodegarden/toolchain/appliance-builder/sha256-<config>/
#
# Outside Git, because a 149 MB container image is not source, and addressed
# by the builder's own config digest, so that preserving a builder can never
# land on top of a different one.

set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
# shellcheck source=scripts/appliance/lib.sh
source "${SCRIPT_DIR}/lib.sh"
# shellcheck source=scripts/appliance/builder/lib.sh
source "${SCRIPT_DIR}/builder/lib.sh"

MODE="restore"
ARCHIVE=""

while [ $# -gt 0 ]; do
  case "$1" in
    --status)    MODE="status" ;;
    --preserve)  MODE="preserve" ;;
    --archive=*) ARCHIVE="${1#*=}" ;;
    -h|--help)   sed -n '2,45p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)           app_fail "Unknown option: $1" "" "Run with --help." ;;
  esac
  shift
done

command -v docker >/dev/null 2>&1 || app_fail \
  "Docker is not available" \
  "The builder toolchain is a container image; loading and inspecting it needs Docker." \
  "Install Docker and re-run."

[ -n "$ARCHIVE" ] || ARCHIVE="$(appliance_builder_store_path)"

echo
echo "NodeGarden Appliance — builder toolchain"
echo "  pin:      ${APPLIANCE_BUILDER_PIN}"
echo "  image:    ${APPLIANCE_BUILDER_IMAGE}"
echo "  archive:  ${ARCHIVE}"
echo

# ── What is present right now ──────────────────────────────────
# Asked once, up front, because all three modes want the answer and none of
# them should ask Docker a second time and risk getting a different one.
LOCAL_HANDLE=""
if LOCAL_HANDLE="$(appliance_builder_runtime_handle 2>/dev/null)"; then
  LOCAL_STATE="verified"
else
  LOCAL_HANDLE=""
  LOCAL_STATE="absent-or-wrong"
fi

case "$MODE" in

  status)
    app_step "Local Docker image store"
    if [ "$LOCAL_STATE" = "verified" ]; then
      app_ok "Pinned builder present"
      app_dim "  ${LOCAL_HANDLE}"
    else
      app_warn "No verified pinned builder under ${APPLIANCE_BUILDER_IMAGE}"
      # Re-run loudly so the operator sees WHY, not just that.
      appliance_builder_runtime_handle >/dev/null || true
    fi

    app_step "Preserved object"
    if [ -f "$ARCHIVE" ]; then
      python3 "$APPLIANCE_BUILDER_PY" verify-archive "$ARCHIVE" >/dev/null \
        && app_ok "Preserved archive verified — $(appliance_human "$(stat -c%s "$ARCHIVE")")" \
        || app_warn "Preserved archive does NOT match the pin"
    else
      app_warn "No preserved archive at ${ARCHIVE}"
    fi
    echo
    ;;

  preserve)
    [ "$LOCAL_STATE" = "verified" ] || app_fail \
      "There is no verified pinned builder to preserve" \
      "Preserving is for capturing the qualified builder that is already here. It cannot manufacture one." \
      "Restore it first: ${SCRIPT_PATH}"

    if [ -f "$ARCHIVE" ]; then
      # Never clobber an unrelated object. The path is content-addressed, so
      # an archive already sitting here is either this same builder — in
      # which case there is nothing to do — or something that does not belong
      # at this address and must be looked at by a human, not overwritten.
      if python3 "$APPLIANCE_BUILDER_PY" verify-archive "$ARCHIVE" >/dev/null 2>&1; then
        app_step "Preserved object"
        app_ok "Already preserved — $(appliance_human "$(stat -c%s "$ARCHIVE")")"
        app_dim "  ${ARCHIVE}"
        echo
        exit 0
      fi
      app_fail \
        "An archive already exists at that path and is NOT the pinned builder" \
        "This path is addressed by the pinned builder's config digest, so nothing else should ever be here." \
        "Inspect it, then move it aside yourself:
      ${ARCHIVE}"
    fi

    app_step "Preserving the verified builder"
    app_info "This exports the exact local object. Nothing is rebuilt."
    EVIDENCE="$(python3 "$APPLIANCE_BUILDER_PY" export "$ARCHIVE")" || app_fail \
      "Could not preserve the builder" "" ""

    # A sidecar so that whoever finds this directory in a year can tell what
    # it is without running anything. It is EVIDENCE, not authority: the
    # archive proves its own identity from its own bytes, and verify-archive
    # never reads this file. Deleting it loses nothing but the explanation.
    printf '%s\n' "$EVIDENCE" > "$(dirname "$ARCHIVE")/identity.json"
    cat > "$(dirname "$ARCHIVE")/README" <<'NOTE'
The NodeGarden Appliance builder toolchain, preserved outside Docker.

builder.oci.tar   a `docker save` archive of the qualified builder image
identity.json     what it measured as when it was written (evidence only)

This directory is addressed by the builder's CONFIG DIGEST. That digest and
the ordered rootfs diff_ids are the builder's identity; the archive's own
sha256 is not — a later re-export of the identical image may hash
differently and still restore the same builder.

Restore it with:

    ./scripts/appliance/acquire-appliance-builder.sh

which verifies the archive before loading it and re-verifies the image
after. Nothing rebuilds a builder, here or anywhere else.
NOTE

    app_ok "Preserved"
    echo "$EVIDENCE" | sed 's/^/  /'
    echo
    ;;

  restore)
    if [ "$LOCAL_STATE" = "verified" ]; then
      app_step "Builder toolchain"
      app_ok "The pinned builder is already present and verified"
      app_dim "  ${LOCAL_HANDLE}"
      app_info "Nothing to do."
      echo
      exit 0
    fi

    app_step "Restoring from the preserved object"
    [ -f "$ARCHIVE" ] || app_fail \
      "No preserved builder archive at ${ARCHIVE}" \
      "The pinned builder is not in Docker's image store and there is no preserved copy to restore it from. This tool does not build one: a builder assembled from today's Debian packages would be a different toolchain wearing the same name." \
      "If another machine or backup holds the archive, put it at that path — or pass --archive=PATH — and re-run."

    # Verified BEFORE the load, so a wrong object never enters the image
    # store at all, and again after, because `docker load` is trusted to move
    # bytes and not to have been handed the right ones.
    HANDLE="$(python3 "$APPLIANCE_BUILDER_PY" load "$ARCHIVE")" || app_fail \
      "Could not restore the pinned builder from ${ARCHIVE}" "" ""
    app_ok "Restored and re-verified"
    app_dim "  ${HANDLE}"
    echo
    ;;
esac
