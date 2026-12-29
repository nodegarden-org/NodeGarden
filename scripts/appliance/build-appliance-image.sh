#!/usr/bin/env bash
#
# build-appliance-image.sh — build a NodeGarden-PREPARED Raspberry Pi 4
# ARM64 image from an exact, checksum-pinned Raspberry Pi OS Lite release,
# optionally carrying the embedded product payload.
#
#   ./scripts/appliance/build-appliance-image.sh                    (D3.2)
#   ./scripts/appliance/build-appliance-image.sh --payload=DIR      (D3.3)
#   ./scripts/appliance/build-appliance-image.sh --payload=DIR --firstboot (D3.4)
#   ./scripts/appliance/build-appliance-image.sh --payload=DIR --firstboot --hygiene (D3.5)
#
# WHAT THIS PRODUCES IS NOT A NODEGARDEN APPLIANCE.
#
# It is an operating system prepared to become one: Raspberry Pi OS Lite with
# Docker Engine, Docker Compose v2, avahi-daemon, avahi-utils and chrony
# installed, Pi 4 boot support intact, upstream first-boot root expansion
# intact, and ZERO NodeGarden installation state. NodeGarden is installed by
# install.sh --mode=appliance, and by nothing else. That separation is the
# architecture; it is asserted, not assumed (see stages.sh, stage 90).
#
# WITH --payload THE IMAGE ALSO CARRIES THE PRODUCT, STILL NOT INSTALLED.
#
# The payload is the installer bundle plus one offline-loadable ARM64 archive
# per Compose-required image, produced and verified beforehand by
# payload/build-payload.sh. This builder only COPIES an already-verified
# directory: it contacts no registry, opens no archive, starts no Docker
# daemon and creates no credential. The archives are EMBEDDED; D3.4 loads
# them on first boot. Both halves of that sentence are asserted in stage 90.
#
# Without --payload the D3.2 contract is unchanged, and stage 90 proves it by
# requiring the payload root to be absent.
#
# Root is required — losetup, mount and chroot are not optional here. On a
# machine where you are not root, the builder runs itself inside a privileged
# container so that a developer does not have to hand their laptop's disks to
# a build script. Use --native to run directly when you already are root.

set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
# shellcheck source=scripts/appliance/lib.sh
source "${SCRIPT_DIR}/lib.sh"
# shellcheck source=scripts/appliance/workspace.sh
source "${SCRIPT_DIR}/workspace.sh"
# shellcheck source=scripts/appliance/stages.sh
source "${SCRIPT_DIR}/stages.sh"
# shellcheck source=scripts/appliance/payload/lib.sh
source "${SCRIPT_DIR}/payload/lib.sh"
# shellcheck source=scripts/appliance/deps/lib.sh
source "${SCRIPT_DIR}/deps/lib.sh"
# shellcheck source=scripts/appliance/builder/lib.sh
source "${SCRIPT_DIR}/builder/lib.sh"
# shellcheck source=scripts/appliance/builder/host.sh
source "${SCRIPT_DIR}/builder/host.sh"

# ── Options ────────────────────────────────────────────────────
TARGET="rpi4-arm64"
FORCE=0
RUN_MODE="auto"          # auto | native | runner
DRY_RUN=0
APPLIANCE_TARGET_FREE_MB=2048
APPLIANCE_MIN_WORKSPACE_MB=12288
XZ_PRESET=6
OUTPUT_DIR_OVERRIDE=""
PAYLOAD_SRC=""
PAYLOAD_ID=""
# Closed Alpha Factory: a per-commit payload has no identity.pin line (it
# cannot: it is assembled FROM the commit that would have to pin it). The
# factory instead hands over the identity it verified against the owner's
# exact-commit candidate receipt, plus that candidate's own image pins.
PAYLOAD_EXPECTED_IDENTITY=""
APPLIANCE_PAYLOAD_PINS=""
UNQUALIFIED_PAYLOAD=0
KEEP_WORK=0
FIRSTBOOT=0
HYGIENE=0
# Measured headroom for what the packages themselves consume between the
# expansion stage and the payload stage: D3.2 spends ~360 MB on Docker,
# Compose, Avahi and chrony. Rounded up, because the target-free figure is
# applied BEFORE any of that is installed.
APPLIANCE_PACKAGE_RESERVE_MB=512

usage() {
  sed -n '2,25p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'
  cat <<'USAGE'

Options:
  --target=NAME          Platform definition under base-images/ (default: rpi4-arm64)
  --payload-id=ID        Embed the qualified payload whose identity
                         scripts/appliance/payload/identity.pin pins for this
                         candidate id. Selected by content, never by path.
  --payload=DIR          Embed the payload in DIR (D3.3). Held to the same
                         pin. Omit both for a D3.2 prepared image with no
                         NodeGarden content.
  --payload-identity=SHA Closed Alpha Factory: the whole-payload identity the
                         factory verified for this exact-commit candidate.
                         Selects and admits an identity.pin-less payload as
                         "factory-bound"; never relaxes an existing pin.
  --payload-pins=FILE    Image pins to verify the payload against and to
                         install as the image's runtime pins
                         (default: scripts/appliance/payload/images.pin)
  --unqualified-payload  Permit a payload no pin vouches for. Development
                         only: the artifact is named -unqualified and the
                         manifest records it.
  --firstboot            Add Appliance first-boot/convergence machinery (D3.4).
                         Requires --payload.
  --hygiene              Finalize a clone-safe golden image (D3.5).
                         Requires --firstboot.
  --output-dir=DIR       Where the finished artifact is written
  --target-free-mb=N     Root filesystem free space to build for (default: 2048)
  --xz-preset=N          xz compression preset 0-9 (default: 6)
  --force                Replace an existing output artifact set (never implicit)
  --keep-work            Keep this run's scratch after it finishes, for
                         debugging. Never reused by a later build.
  --dry-run              Print what would be built and where, then stop
  --native               Run directly; requires root and the image tools
  --runner               Force the privileged-container runner
  --help                 This text

Environment:
  NODEGARDEN_APPLIANCE_DIR   Builder root (default: ~/.cache/nodegarden/appliance)
USAGE
}

while [ $# -gt 0 ]; do
  case "$1" in
    --target=*)         TARGET="${1#*=}" ;;
    --output-dir=*)     OUTPUT_DIR_OVERRIDE="${1#*=}" ;;
    --payload=*)        PAYLOAD_SRC="${1#*=}" ;;
    --payload-id=*)     PAYLOAD_ID="${1#*=}" ;;
    --payload-identity=*) PAYLOAD_EXPECTED_IDENTITY="${1#*=}" ;;
    --payload-pins=*)   APPLIANCE_PAYLOAD_PINS="${1#*=}" ;;
    --unqualified-payload) UNQUALIFIED_PAYLOAD=1 ;;
    --keep-work)        KEEP_WORK=1 ;;
    --firstboot)        FIRSTBOOT=1 ;;
    --hygiene)          HYGIENE=1 ;;
    --target-free-mb=*) APPLIANCE_TARGET_FREE_MB="${1#*=}" ;;
    --xz-preset=*)      XZ_PRESET="${1#*=}" ;;
    --force)            FORCE=1 ;;
    --dry-run)          DRY_RUN=1 ;;
    --native)           RUN_MODE="native" ;;
    --runner)           RUN_MODE="runner" ;;
    --help|-h)          usage; exit 0 ;;
    *) app_fail "Unknown option: $1" "" "Run with --help." ;;
  esac
  shift
done

[ -z "$PAYLOAD_ID" ] || [ -z "$PAYLOAD_SRC" ] || app_fail \
  "--payload-id and --payload name the payload two different ways" \
  "One build embeds one payload. --payload-id selects it by the identity this repository pinned; --payload names a directory." \
  "Pass one of them."
[ "$FIRSTBOOT" -eq 0 ] || [ -n "$PAYLOAD_SRC" ] || [ -n "$PAYLOAD_ID" ] || app_fail \
  "--firstboot requires a payload" \
  "D3.4 consumes the already-qualified D3.3 payload; it is not a payload-free profile." \
  "Add --payload-id=<candidate>."
[ "$HYGIENE" -eq 0 ] || [ "$FIRSTBOOT" -eq 1 ] || app_fail \
  "--hygiene requires --firstboot" \
  "D3.5 layers final sanitation on the frozen D3.4 first-boot contract." ""
# The candidate a factory-bound payload must declare. Inside the privileged
# runner the payload arrives by --payload=DIR, and the id travels as data.
PAYLOAD_EXPECTED_CANDIDATE="$PAYLOAD_ID"
if [ "${NG_APPLIANCE_IN_RUNNER:-0}" = "1" ] && [ -z "$PAYLOAD_ID" ]; then
  PAYLOAD_EXPECTED_CANDIDATE="${NG_APPLIANCE_PAYLOAD_ID:-}"
fi
if [ -n "$PAYLOAD_EXPECTED_IDENTITY" ]; then
  [[ "$PAYLOAD_EXPECTED_IDENTITY" =~ ^[0-9a-f]{64}$ ]] || app_fail \
    "--payload-identity must be a lowercase SHA-256" "" ""
  [ -n "$PAYLOAD_EXPECTED_CANDIDATE" ] || app_fail "--payload-identity requires --payload-id" \
    "A factory-bound payload is selected by candidate id AND identity." ""
  [ "$UNQUALIFIED_PAYLOAD" -eq 0 ] || app_fail \
    "--payload-identity and --unqualified-payload contradict each other" "" ""
fi
if [ -n "$APPLIANCE_PAYLOAD_PINS" ]; then
  APPLIANCE_PAYLOAD_PINS="$(readlink -f "$APPLIANCE_PAYLOAD_PINS")"
  [ -f "$APPLIANCE_PAYLOAD_PINS" ] && [ -r "$APPLIANCE_PAYLOAD_PINS" ] || app_fail \
    "--payload-pins is not a readable regular file" "$APPLIANCE_PAYLOAD_PINS" ""
fi
# stages.sh installs these as the image's runtime pins: first-boot convergence
# re-verifies the payload against them on the device.
export APPLIANCE_PAYLOAD_PINS

[[ "$APPLIANCE_TARGET_FREE_MB" =~ ^[0-9]+$ ]] || app_fail "--target-free-mb must be a number" "" ""
[[ "$XZ_PRESET" =~ ^[0-9]$ ]] || app_fail "--xz-preset must be 0-9" "" ""
[[ "$TARGET" =~ ^[a-z0-9][a-z0-9._-]*$ ]] || app_fail "Invalid --target '${TARGET}'" \
  "The target names a definition file under scripts/appliance/base-images/." ""

BASE_CONF="${BASE_IMAGE_DIR}/${TARGET}.conf"
appliance_load_base "$BASE_CONF"
[ "${BASE_TARGET}" = "$TARGET" ] || app_fail \
  "${BASE_CONF} declares TARGET=${BASE_TARGET}, not ${TARGET}" "" ""

# ── Payload preflight ──────────────────────────────────────────
# Everything about the payload is settled HERE, before a single privileged
# operation: is it there, does it verify, how big is it, and how much room
# will D3.4 need to load it. A payload problem must cost seconds, not a
# thirteen-minute build discovered to be wrong at the copy stage.
#
# The verification is the same fail-closed verifier the qualifier runs, over
# the same bytes. There is deliberately no "the payload looked fine when it
# was built" shortcut: this build is what stakes its output on it.
PAYLOAD_SRC_BYTES=0
PAYLOAD_LOAD_BYTES=0
PAYLOAD_CANDIDATE_ID=""
PAYLOAD_STAGED="no"
PAYLOAD_SELECTION="none"

# ── Selection by identity, not by path (D3.6.4) ────────────────
# --payload-id resolves through scripts/appliance/payload/identity.pin and
# then through the CONTENT of what is in the store. A directory sitting at a
# convenient path whose bytes hash to something else is not selected, which
# is the whole reason the mechanism exists: <root>/payload was a mutable
# default that meant "whatever was assembled there last".
if [ -n "$PAYLOAD_ID" ]; then
  app_step "Payload selection"
  PAYLOAD_SRC="$(appliance_ws_resolve_payload_id "$PAYLOAD_ID" "$PAYLOAD_EXPECTED_IDENTITY")"
  PAYLOAD_SELECTION="identity"
  app_ok "Selected ${PAYLOAD_ID} by pinned identity"
  app_dim "$PAYLOAD_SRC"
elif [ -n "$PAYLOAD_SRC" ]; then
  PAYLOAD_SELECTION="path"
fi

if [ -n "$PAYLOAD_SRC" ]; then
  PAYLOAD_SRC="$(readlink -f "$PAYLOAD_SRC")"
  [ -d "$PAYLOAD_SRC" ] || app_fail "No such payload directory: ${PAYLOAD_SRC}" \
    "Build one first:
      scripts/appliance/payload/build-payload.sh" ""

  app_step "Payload preflight"
  bash "${SCRIPT_DIR}/payload/verify-payload.sh" "$PAYLOAD_SRC" \
    ${APPLIANCE_PAYLOAD_PINS:+"--pins=${APPLIANCE_PAYLOAD_PINS}"} --quiet || app_fail \
    "The payload did not verify" \
    "An Appliance payload is complete and intact, or it is not embedded. Nothing privileged has run and no image has been touched." \
    "Rebuild it:
      scripts/appliance/payload/build-payload.sh --force"

  payload_load_manifest "${PAYLOAD_SRC}/${PAYLOAD_MANIFEST_NAME}"
  PAYLOAD_CANDIDATE_ID="$MF_CANDIDATE_ID"
  [ -z "$PAYLOAD_EXPECTED_IDENTITY" ] || [ "$PAYLOAD_CANDIDATE_ID" = "$PAYLOAD_EXPECTED_CANDIDATE" ] || app_fail \
    "The selected payload is candidate ${PAYLOAD_CANDIDATE_ID}, not ${PAYLOAD_EXPECTED_CANDIDATE}" "" ""
  PAYLOAD_SRC_BYTES="$(du -sB1 "$PAYLOAD_SRC" | cut -f1)"
  PAYLOAD_LOAD_BYTES="${MF_LOAD_BYTES:-0}"
  [ "$PAYLOAD_LOAD_BYTES" -gt 0 ] || app_fail \
    "The payload manifest records no measured LOAD_BYTES" \
    "The image is sized from a real measurement of what loading these archives costs. A payload assembled with --skip-load-proof carries no such measurement and must not be staged." \
    "Rebuild the payload without --skip-load-proof."

  # The payload must match the platform this image is being built for. An
  # arm64 payload in an armhf image would only be discovered by a user.
  [ "${MF_PLATFORM}" = "linux/${BASE_ARCH}" ] || app_fail \
    "The payload is ${MF_PLATFORM}, but this image is linux/${BASE_ARCH}" "" ""
  [ "${MF_TARGET}" = "$TARGET" ] || app_fail \
    "The payload targets ${MF_TARGET}, not ${TARGET}" "" ""

  # The whole-object identity, checked here as well as in the verifier: this
  # build is what stakes an image on these bytes, so it asks the question
  # itself rather than trusting that something earlier did.
  PAYLOAD_IDENTITY_SHA256="$(payload_identity "$PAYLOAD_SRC")"
  # One rule for both selection routes, and it lives with the selection model
  # rather than inline here: a build embeds a composition this repository has
  # written down, or it stops.
  PAYLOAD_IDENTITY_STATE="$(appliance_ws_admit_payload_identity \
    "$PAYLOAD_CANDIDATE_ID" "$PAYLOAD_IDENTITY_SHA256" "$UNQUALIFIED_PAYLOAD" \
    "$PAYLOAD_EXPECTED_IDENTITY")" || exit 1
  if [ "$PAYLOAD_IDENTITY_STATE" = "pinned" ]; then
    app_ok "Payload identity matches the pin: ${PAYLOAD_IDENTITY_SHA256}"
  elif [ "$PAYLOAD_IDENTITY_STATE" = "factory-bound" ]; then
    app_ok "Payload identity matches the factory-verified candidate: ${PAYLOAD_IDENTITY_SHA256}"
  else
    app_warn "Payload candidate ${PAYLOAD_CANDIDATE_ID} is NOT pinned — this artifact is development-only"
  fi

  app_ok "Payload verified: ${PAYLOAD_CANDIDATE_ID}"
  app_ok "$(appliance_human "$PAYLOAD_SRC_BYTES") of payload, ${MF_IMAGES}"
  app_ok "Measured load cost: $(appliance_human "$PAYLOAD_LOAD_BYTES") (${MF_LOAD_BYTES_MEASURED_ON})"

  # ── Capacity, derived rather than guessed ──────────────────────
  # The root filesystem is grown BEFORE packages are installed, so the target
  # has to cover all three things that come after: the packages themselves,
  # the payload that is copied in, and the room D3.4 needs to load it.
  #
  # Nothing here is a round number somebody liked. The load figure is
  # measured, the payload size is measured, and the package reserve is what
  # D3.2's own build evidence recorded it spending. If the total exceeds what
  # was asked for, the target is raised and the arithmetic is printed —
  # silently shipping an image too small to load its own payload is the
  # failure this replaces.
  payload_mb=$(( PAYLOAD_SRC_BYTES / 1024 / 1024 ))
  load_mb=$(( PAYLOAD_LOAD_BYTES / 1024 / 1024 ))
  required_free_mb=$(( payload_mb + load_mb + APPLIANCE_PACKAGE_RESERVE_MB ))
  if [ "$APPLIANCE_TARGET_FREE_MB" -lt "$required_free_mb" ]; then
    app_info "Raising --target-free-mb ${APPLIANCE_TARGET_FREE_MB} → ${required_free_mb}"
    app_dim  "${payload_mb} MB payload + ${load_mb} MB measured load + ${APPLIANCE_PACKAGE_RESERVE_MB} MB packages"
    APPLIANCE_TARGET_FREE_MB="$required_free_mb"
  else
    app_ok "Target free space ${APPLIANCE_TARGET_FREE_MB} MB covers the ${required_free_mb} MB this payload needs"
    app_dim "${payload_mb} MB payload + ${load_mb} MB measured load + ${APPLIANCE_PACKAGE_RESERVE_MB} MB packages"
  fi
fi

# ── Source identity ────────────────────────────────────────────
# Resolved on the host, where git lives, and carried into the runner. An
# internal artifact must be able to name the tree it came from.
if [ "${NG_APPLIANCE_IN_RUNNER:-0}" = "1" ]; then
  SOURCE_HEAD="${NG_SOURCE_HEAD:-unknown}"
  SOURCE_SHORT="${NG_SOURCE_SHORT:-unknown}"
  SOURCE_DIRTY="${NG_SOURCE_DIRTY:-true}"
  SOURCE_VERSION="${NG_SOURCE_VERSION:-unknown}"
else
  SOURCE_HEAD="$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
  SOURCE_SHORT="$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"
  if [ -n "$(git -C "$REPO_ROOT" status --porcelain 2>/dev/null)" ]; then
    SOURCE_DIRTY="true"
  else
    SOURCE_DIRTY="false"
  fi
  SOURCE_VERSION="$(tr -d '\n' < "${REPO_ROOT}/VERSION" 2>/dev/null || echo unknown)"
fi

# The privileged runner writes only two developer-facing files: the finished
# image and its evidence sidecar. Record who invoked it so those exact files
# can be handed back without recursively changing a bind-mounted directory.
if [ "${NG_APPLIANCE_IN_RUNNER:-0}" = "1" ]; then
  OUTPUT_UID="${NG_OUTPUT_UID:-0}"
  OUTPUT_GID="${NG_OUTPUT_GID:-0}"
else
  OUTPUT_UID="${SUDO_UID:-$(id -u)}"
  OUTPUT_GID="${SUDO_GID:-$(id -g)}"
fi
[[ "$OUTPUT_UID" =~ ^[0-9]+$ ]] || app_fail "Invalid output UID '${OUTPUT_UID}'" "" ""
[[ "$OUTPUT_GID" =~ ^[0-9]+$ ]] || app_fail "Invalid output GID '${OUTPUT_GID}'" "" ""

# ── Directories ────────────────────────────────────────────────
# Three lifecycle classes, deliberately never the same directory:
#
#   cache/   IMMUTABLE_CONTENT   checksum-verified upstream bytes
#   runs/    RUN_SCRATCH         one directory per invocation, never shared
#   output/  FINAL_OUTPUT        the artifact set — never cache, never GC'd
#
# The workspace used to be a fixed work/<target>, which one invocation could
# hand to the next: a build that died mid-mutation left a 5 GB image there,
# and the only thing standing between it and the next build was an `rm -rf`
# at the top of the workspace stage. That is a cleanup, not an isolation
# boundary, and it is not one on a machine where the previous run might still
# be running. Each run now gets its own directory and can never see another's.
appliance_ws_init
APPLIANCE_ROOT="$APPLIANCE_WS_ROOT"
CACHE_DIR="$APPLIANCE_WS_CACHE"
OUTPUT_DIR="${OUTPUT_DIR_OVERRIDE:-${APPLIANCE_WS_OUTPUT}}"

# ── Artifact identity ──────────────────────────────────────────
# Deliberately unmistakable for a release. It says which stage produced it,
# what it contains, and which source commit it came from — never a NodeGarden
# version, because the source this is built from is newer than v0.1.0-alpha.2
# and an artifact named like an alpha.2 appliance would be a lie. That is not
# a naming preference: the official alpha.2 bundle carries an install.sh from
# before the D3.1 Appliance contract, so the two are genuinely different
# products and must never be confusable.
if [ "$HYGIENE" -eq 1 ]; then
  ARTIFACT_NAME="d3.5-${TARGET}-hygiene-${SOURCE_SHORT}"
elif [ "$FIRSTBOOT" -eq 1 ]; then
  ARTIFACT_NAME="d3.4-${TARGET}-firstboot-${SOURCE_SHORT}"
elif [ -n "$PAYLOAD_SRC" ]; then
  ARTIFACT_NAME="d3.3-${TARGET}-payload-${SOURCE_SHORT}"
else
  ARTIFACT_NAME="d3.2-${TARGET}-prepared-${SOURCE_SHORT}"
fi
[ "$SOURCE_DIRTY" = "true" ] && ARTIFACT_NAME="${ARTIFACT_NAME}-dirty"
# A payload nothing pinned produces an artifact that says so in its own name,
# so a development image cannot be mistaken for a qualified one by a person
# reading a directory listing.
[ "${PAYLOAD_IDENTITY_STATE:-}" = "unpinned" ] && ARTIFACT_NAME="${ARTIFACT_NAME}-unqualified"
OUTPUT_PATH="${OUTPUT_DIR}/${ARTIFACT_NAME}.img.xz"
INPUTS_PATH="${OUTPUT_DIR}/${ARTIFACT_NAME}.inputs.json"
EVIDENCE_PATH="${OUTPUT_DIR}/${ARTIFACT_NAME}.build.json"
# The three members of one artifact set. D3.6.3 made them cryptographically
# one thing; D3.6.4 makes the filesystem treat them as one thing.
APPLIANCE_ARTIFACT_SET=("$OUTPUT_PATH" "$INPUTS_PATH" "$EVIDENCE_PATH")

# ── The captured toolchain evidence (D3.6.2D) ──────────────────
# The three gates that decide whether this build may happen at all run BEFORE
# it does, and two of them run outside the container the build then happens
# in. What they verified would otherwise be unrecoverable by the time the
# sidecar is written, so each one writes down what it measured and the writer
# is handed the result.
#
# Inside THIS RUN's scratch, which is under $APPLIANCE_ROOT and therefore
# already mounted into the runner at its own path, so the file means the same
# thing on both sides of the container boundary and needs no mount of its own.
#
# It used to live at a fixed state/toolchain, cleared with `rm -rf` at the top
# of every dispatch so that one build's gates could not be read as another's.
# A per-run directory is that guarantee by construction: there is nothing to
# clear, because there was never anything there.
RUN_DIR=""            # set by appliance_begin_run, below
TOOLCHAIN_DIR=""
TOOLCHAIN_EVIDENCE=""

# ══ This invocation's workspace (D3.6.4) ═══════════════════════
#
# Called once, on whichever side of the container boundary is the real
# entry point, and never twice:
#
#   * On the HOST it takes the build lock, reclaims scratch from runs this
#     kernel can prove are dead, and creates a fresh run directory.
#   * INSIDE the runner it ADOPTS the directory the dispatcher created and
#     handed in. It does not lock (the dispatcher's flock is held for the
#     container's whole life by the docker client), it does not reap (the
#     container's /proc knows nothing about the host's processes, so every
#     live run out there would look dead from in here), and it does not
#     create (a second directory would be a second workspace).
#
# That asymmetry is the point. Ownership questions are answered exactly once,
# on the machine that can answer them.
appliance_begin_run() {
  if [ "${NG_APPLIANCE_IN_RUNNER:-0}" = "1" ]; then
    RUN_DIR="${NG_APPLIANCE_RUN_DIR:-}"
    [ -n "$RUN_DIR" ] && [ -d "$RUN_DIR" ] || app_fail \
      "This runner was started without the run workspace its build must use" \
      "The workspace is created on the host, under the build lock, so that two
  builds cannot share one. Reaching this point without it means the container
  was started by something that did not take that lock." \
      "Run the build through its own entry point:
      ./scripts/appliance/build-appliance-image.sh"
  else
    appliance_ws_lock "build-${TARGET}" "An Appliance build for ${TARGET}"
    appliance_ws_reap_stale_runs
    RUN_DIR="$(appliance_ws_new_run build "$TARGET")"
  fi
  WORK_DIR="${RUN_DIR}/work"
  TOOLCHAIN_DIR="${RUN_DIR}/toolchain"
  TOOLCHAIN_EVIDENCE="${TOOLCHAIN_DIR}/evidence.json"
  mkdir -p "$TOOLCHAIN_DIR"
}

# Run scratch is disposable, and disposing of it is the default. The
# privileged half of the build is where this runs in a real dispatch, which
# is also the only place with the privileges to unlink what a privileged
# build wrote — so success and ordinary failure both leave nothing behind
# for a later run to inherit.
#
# --keep-work suppresses it and prints the path. A kept workspace is still
# never reused: the next build makes its own directory and cannot see this
# one, and manage-storage.sh can collect it later.
APPLIANCE_RUN_DISPOSED=0
appliance_finish_run() {
  local rc="${1:-0}"
  [ "$APPLIANCE_RUN_DISPOSED" -eq 1 ] && return 0
  APPLIANCE_RUN_DISPOSED=1

  # A staging directory only exists between compression and publication. If
  # this run is ending with one still present, publication did not happen and
  # what is in it is half an artifact set: it goes, whatever --keep-work says
  # about scratch, because an unpublished partial set beside real artifacts
  # is the one thing the output directory must never contain.
  if [ -n "${STAGE_DIR:-}" ]; then
    appliance_ws_rm_staging "$STAGE_DIR" 2>/dev/null \
      || app_warn "Could not remove the artifact staging directory ${STAGE_DIR}"
    STAGE_DIR=""
  fi

  [ -n "$RUN_DIR" ] || return 0
  if [ "$KEEP_WORK" -eq 1 ]; then
    appliance_ws_keep_run "$RUN_DIR"
    app_warn "Run scratch kept at ${RUN_DIR}"
    app_warn "No later build will reuse it. Remove it with:"
    app_warn "  ./scripts/appliance/manage-storage.sh cleanup runs --run=$(basename "$RUN_DIR")"
    return 0
  fi
  appliance_ws_rm_run "$RUN_DIR" || app_warn "Could not remove run scratch ${RUN_DIR}"
  [ "$rc" -eq 0 ] && app_ok "Run scratch removed"
  return 0
}
appliance_add_cleanup_hook appliance_finish_run

# Capture the gate results this invocation produced, and refuse to continue
# without them. Called with the dispatch mode; the records it reads were
# written by the gates themselves, moments ago, in this same invocation.
#
# It verifies NOTHING and repairs NOTHING. Evidence generation that could
# change what it describes would not be evidence — see builder/evidence.py.
capture_toolchain_evidence() {
  local dispatch="$1"; shift
  python3 "$APPLIANCE_EVIDENCE_PY" assemble \
    "--dispatch=${dispatch}" "--out=${TOOLCHAIN_EVIDENCE}" "$@" >/dev/null \
    || app_fail \
      "The build verified its toolchain and could not record what it verified" \
      "An Appliance artifact carries a passport naming the builder object, the
  ARM64 emulator and the host contract result that produced it. Writing an
  image whose passport is missing or does not hold together would produce an
  artifact nobody can account for, so the build stops here instead." \
      "Nothing has been mutated. Re-run the build."
  # The per-gate records have been folded into one document; the intermediate
  # files are this pass's own scratch and are not left lying around.
  rm -f "${TOOLCHAIN_DIR}/builder.json" "${TOOLCHAIN_DIR}/emulation.json" \
        "${TOOLCHAIN_DIR}/host.json"
  app_ok "Toolchain evidence captured (${dispatch})"
}

# ── The privileged-container runner ────────────────────────────
# Everything the builder needs — losetup, sfdisk, resize2fs, chroot — lives
# in the runner image, so the only thing a developer machine must provide is
# Docker and a registered ARM64 binfmt handler.
dispatch_to_runner() {
  command -v docker >/dev/null 2>&1 || app_fail \
    "This build needs root, and Docker is not available to run it in a container instead" \
    "The builder drives losetup, mount and chroot. It can either run as root directly (--native) or inside a privileged container." \
    "Either install Docker, or re-run as root:
      sudo ${SCRIPT_PATH} $*"
  docker info >/dev/null 2>&1 || app_fail \
    "The Docker daemon is not responding, so the container runner cannot start" "" \
    "Start Docker, or re-run as root with --native."

  # A clean slate by construction: this run's directory was created moments
  # ago and no other invocation can name it, so the evidence this build ships
  # can only have come from this build's own gates.

  # The runner is a FROZEN INPUT, not something this build makes. It is
  # verified against the checked-in pin and then executed by immutable
  # handle; there is no rebuild and no pull. See builder/lib.sh. The path it
  # is given is where that verification writes down what it measured.
  local runner_handle
  runner_handle="$(appliance_builder_prepare "${TOOLCHAIN_DIR}/builder.json")" || exit 1

  # Whether this MACHINE may perform the transformation at all — the loop
  # devices, the partition scan, the two filesystems, the network namespace
  # the package transaction runs in, the bind and ownership semantics the
  # finished artifact is handed over through, and D3.6.2B's ARM64 setup.
  #
  # Here, before the runner starts, because every one of those is something
  # the build would otherwise discover halfway through a mounted image. The
  # probe runs in the same verified builder this dispatch is about to run, so
  # it measures the boundary the build will actually use.
  app_step "Builder host contract"
  appliance_host_preflight build "$runner_handle" "${TOOLCHAIN_DIR}/host.json"

  # The ARM64 substrate this host was explicitly prepared with, checked here
  # and mounted through so the in-container gate can check it again.
  appliance_binfmt_prepare_runner_args "${TOOLCHAIN_DIR}/emulation.json"

  # All three gates have now passed, on this host, in this invocation. What
  # they verified becomes the artifact's toolchain evidence.
  app_step "Build toolchain evidence"
  capture_toolchain_evidence privileged-runner \
    "--builder=${TOOLCHAIN_DIR}/builder.json" \
    "--emulation=${TOOLCHAIN_DIR}/emulation.json" \
    "--host=${TOOLCHAIN_DIR}/host.json"

  mkdir -p "$APPLIANCE_ROOT" "$OUTPUT_DIR"
  # The builder root is mounted at the SAME path inside the container, so
  # every path in the log, in the evidence file and in the loop device's
  # backing_file means the same thing on both sides.
  local -a env_args=(
    -e NG_APPLIANCE_IN_RUNNER=1
    -e "NG_SOURCE_HEAD=${SOURCE_HEAD}"
    -e "NG_SOURCE_SHORT=${SOURCE_SHORT}"
    -e "NG_SOURCE_DIRTY=${SOURCE_DIRTY}"
    -e "NG_SOURCE_VERSION=${SOURCE_VERSION}"
    -e "NG_OUTPUT_UID=${OUTPUT_UID}"
    -e "NG_OUTPUT_GID=${OUTPUT_GID}"
    -e "NODEGARDEN_APPLIANCE_DIR=${APPLIANCE_ROOT}"
    -e "NG_APPLIANCE_TOOLCHAIN_EVIDENCE=${TOOLCHAIN_EVIDENCE}"
    # This run's workspace, created on the host under the build lock. The
    # container adopts it rather than making one of its own.
    -e "NG_APPLIANCE_RUN_DIR=${RUN_DIR}"
  )
  [ -n "${NG_APPLIANCE_FAULT:-}" ] && env_args+=(-e "NG_APPLIANCE_FAULT=${NG_APPLIANCE_FAULT}")

  local -a build_args=(
    "--target=${TARGET}" "--output-dir=${OUTPUT_DIR}"
    "--target-free-mb=${APPLIANCE_TARGET_FREE_MB}" "--xz-preset=${XZ_PRESET}"
    --native
  )
  [ "$FORCE" -eq 1 ] && build_args+=(--force)
  [ "$KEEP_WORK" -eq 1 ] && build_args+=(--keep-work)
  [ "$UNQUALIFIED_PAYLOAD" -eq 1 ] && build_args+=(--unqualified-payload)
  [ "$FIRSTBOOT" -eq 1 ] && build_args+=(--firstboot)
  [ "$HYGIENE" -eq 1 ] && build_args+=(--hygiene)

  # The payload is mounted READ-ONLY at its own path. Read-only because the
  # runner has no business modifying the verified directory whose hashes this
  # build is about to stake its output on; at its own path so that every
  # message and every evidence field means the same thing on both sides.
  local -a payload_mount=()
  if [ -n "$PAYLOAD_SRC" ]; then
    build_args+=("--payload=${PAYLOAD_SRC}")
    payload_mount=(-v "${PAYLOAD_SRC}:${PAYLOAD_SRC}:ro")
  fi
  # A factory-bound payload is re-admitted inside the runner against the same
  # identity; --payload replaces --payload-id there, so pass the id as data.
  if [ -n "$PAYLOAD_EXPECTED_IDENTITY" ]; then
    build_args+=("--payload-identity=${PAYLOAD_EXPECTED_IDENTITY}")
    env_args+=(-e "NG_APPLIANCE_PAYLOAD_ID=${PAYLOAD_ID}")
  fi
  if [ -n "$APPLIANCE_PAYLOAD_PINS" ]; then
    build_args+=("--payload-pins=${APPLIANCE_PAYLOAD_PINS}")
    payload_mount+=(-v "${APPLIANCE_PAYLOAD_PINS}:${APPLIANCE_PAYLOAD_PINS}:ro")
  fi

  # Deliberately NOT mounted: ~/.docker, ~/.gitconfig, or any credential
  # directory. The privileged stage copies files; it authenticates to nothing,
  # so there is nothing for it to authenticate with.
  # The trusted factory sets this to "none". Keep the local-development
  # default explicit, and refuse every other spelling: a typo must not turn a
  # requested networkless transformation back into Docker's bridge network.
  local -a network_args=()
  case "${NG_APPLIANCE_RUNNER_NETWORK:-default}" in
    default) ;;
    none) network_args=(--network=none) ;;
    *) app_fail "Invalid NG_APPLIANCE_RUNNER_NETWORK" \
         "Expected 'none' or an unset variable; found '${NG_APPLIANCE_RUNNER_NETWORK}'." "" ;;
  esac

  exec docker run --rm --privileged --pull=never \
    "${network_args[@]+"${network_args[@]}"}" \
    -v "${REPO_ROOT}:${REPO_ROOT}:ro" \
    -v "${APPLIANCE_ROOT}:${APPLIANCE_ROOT}" \
    -v "${OUTPUT_DIR}:${OUTPUT_DIR}" \
    "${payload_mount[@]+"${payload_mount[@]}"}" \
    "${APPLIANCE_BINFMT_RUNNER_ARGS[@]+"${APPLIANCE_BINFMT_RUNNER_ARGS[@]}"}" \
    "${env_args[@]}" \
    -w "$REPO_ROOT" \
    "$runner_handle" \
    "$SCRIPT_PATH" "${build_args[@]}"
}

# ── Preflight ──────────────────────────────────────────────────
# Only tools this builder actually uses, checked before anything is mutated.
# Deliberately no curl and no wget. Since D3.6.4 the build fetches nothing:
# the base image is acquired by an explicit, separate command and this only
# verifies and consumes it. A transfer program in this list would be a tool
# the transformation has no use for and an invitation to use it.
REQUIRED_TOOLS=(
  sha256sum xz truncate losetup mount umount findmnt lsblk blkid
  sfdisk e2fsck resize2fs tune2fs fsck.vfat chroot mknod df stat numfmt awk sed find
  # flock serialises operations that share this machine's one workspace root.
  flock
  # unshare runs the package transaction in a network namespace with no
  # interface but loopback; python3 reads the dependency lock. Both are
  # load-bearing since D3.6.1 and neither may be assumed.
  unshare python3
)

preflight_native() {
  app_step "Builder preflight"
  [ "$(id -u)" -eq 0 ] || app_fail \
    "The image builder must run as root" \
    "It attaches loop devices, mounts filesystems and chroots into an ARM64 rootfs. None of that is possible unprivileged." \
    "Re-run without --native to use the privileged-container runner, or:
      sudo ${SCRIPT_PATH}"
  local tool missing=()
  for tool in "${REQUIRED_TOOLS[@]}"; do
    command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
  done
  [ "${#missing[@]}" -eq 0 ] || app_fail \
    "The builder is missing required tools: ${missing[*]}" \
    "Each of these is used directly: block-device tooling to attach and grow the working image, filesystem tooling to check and resize it, and chroot to install ARM64 packages." \
    "On Debian/Ubuntu:
      sudo apt-get install -y xz-utils coreutils util-linux fdisk e2fsprogs dosfstools
    or drop --native and let the container runner provide them."
  app_ok "All ${#REQUIRED_TOOLS[@]} required tools present"

  # The ARM64 substrate is proved for real once a rootfs exists (stage 60),
  # by running the image's own dpkg. Checking the host half here as well
  # means a developer whose host is not prepared is told immediately, rather
  # than after a 500 MB download — and it is the same check, from the same
  # helper, so the two cannot disagree.
  #
  # In the runner this is the SECOND of two independent B checks and records
  # nothing: the dispatcher already captured what it verified on the host,
  # before this container existed. A direct --native build has no dispatcher,
  # so this IS its emulation gate and it writes the record itself.
  if [ "${NG_APPLIANCE_IN_RUNNER:-0}" = "1" ]; then
    appliance_binfmt_require_verified_host
  else
    appliance_binfmt_require_verified_host "${TOOLCHAIN_DIR}/emulation.json"
  fi
  app_ok "ARM64 emulation verified for this boot (handler '${BINFMT_ENTRY}', flags ${BINFMT_FLAGS})"

  # A direct --native build runs on the host itself. There is no frozen
  # builder object to name and no container for the host contract to have
  # been proved against, so the evidence records neither, and says which of
  # the two it is rather than leaving a reader to guess. What it does record
  # is real: this build still emulates ARM64 through D3.6.2B's verified
  # same-boot registration.
  if [ "${NG_APPLIANCE_IN_RUNNER:-0}" != "1" ]; then
    app_step "Build toolchain evidence"
    capture_toolchain_evidence native "--emulation=${TOOLCHAIN_DIR}/emulation.json"
    export NG_APPLIANCE_TOOLCHAIN_EVIDENCE="$TOOLCHAIN_EVIDENCE"
    app_warn "This is a --native build: no frozen builder object and no host"
    app_warn "contract result. The evidence records that, and says so."
  else
    [ -n "${NG_APPLIANCE_TOOLCHAIN_EVIDENCE:-}" ] || app_fail \
      "This runner was started without the toolchain evidence its build must carry" \
      "The builder object, the ARM64 emulator and the host contract are verified
  on the host, before this container is started, and what they verified is
  handed in. Reaching this point without it means the container was started
  by something that did not perform those gates." \
      "Run the build through its own entry point:
      ./scripts/appliance/build-appliance-image.sh"
  fi
}

# ── Output policy ──────────────────────────────────────────────
#
# A FINAL_OUTPUT is not scratch and is never silently replaced. The unit is
# the SET, not the file: the image, its input manifest and its evidence are
# bound to each other by digest, so replacing one of the three would leave a
# directory holding two generations that arithmetic says belong together and
# do not.
#
# So the check asks about all three, and --force replaces all three or none.
check_output_policy() {
  local path present=()
  for path in "${APPLIANCE_ARTIFACT_SET[@]}"; do
    [ -e "$path" ] && present+=("$(basename "$path")")
  done
  [ "${#present[@]}" -gt 0 ] || return 0

  [ "$FORCE" -eq 1 ] || app_fail \
    "An artifact set for this source tree already exists" \
    "Present in ${OUTPUT_DIR}:
$(printf '    %s\n' "${present[@]}")
  A build product that changes underneath its own checksum is not evidence of
  anything, and a directory holding one member of a new set beside two of an
  old one is worse: the digests say they belong together." \
    "Keep it and inspect it, write elsewhere with --output-dir=DIR, or replace
  the whole set deliberately:
      ${SCRIPT_PATH} --force"

  # --force replaces the SET, and it does so at PUBLICATION rather than now.
  # Deleting the old artifacts here would mean a build that then failed had
  # destroyed what it could not replace — and the old set is somebody's
  # evidence until a new one exists. Refused here only if a member is
  # something this build could not coherently replace.
  local existing
  for existing in "${APPLIANCE_ARTIFACT_SET[@]}"; do
    [ -e "$existing" ] || continue
    [ -f "$existing" ] && [ ! -L "$existing" ] || app_fail \
      "Refusing to replace a non-regular artifact-set member" "$existing" ""
  done
  app_warn "--force: the existing artifact set will be replaced (${#present[@]} of 3 members present)"
}

# ── Disk space, derived rather than remembered ─────────────────
#
# An Appliance build writes a multi-gigabyte working image and then, at the
# moment of peak use, a compressed copy beside it. Discovering there is no
# room for the second one costs the whole build.
#
# The figure comes from the pinned upstream's own stated decompressed size
# plus the growth this invocation asked for, doubled for the compression
# moment, plus a stated margin. Nothing here is a number somebody
# remembered. If the base definition states no size, this says it cannot
# derive one rather than inventing a guarantee.
check_disk_space() {
  local decompressed_mb need_mb free_mb cached="${CACHE_DIR}/${BASE_IMAGE_FILE}"

  # The DECOMPRESSED size, which is what the workspace actually holds. The
  # base definition pins the compressed artifact's size — 501 MB — and sizing
  # a 5 GB workspace from that would be a check that always passes.
  #
  # Read out of the xz container's own index, which states the uncompressed
  # size without decompressing anything. Exact, free, and it needs no new pin.
  decompressed_mb=0
  if [ -f "$cached" ]; then
    decompressed_mb="$( { xz --list --robot "$cached" 2>/dev/null || true; } \
      | awk -F'\t' '$1=="totals"{print int($5/1024/1024)}')"
  fi
  if ! need_mb="$(appliance_ws_required_mb "${decompressed_mb:-0}" "$APPLIANCE_TARGET_FREE_MB")"; then
    # Before the first download there is nothing to measure. Said plainly
    # rather than guessed from the compressed size: stage 20 still refuses to
    # start a build the workspace cannot hold.
    app_info "Base image not cached yet — free space is checked again at stage 20."
    return 0
  fi
  free_mb="$(appliance_ws_free_mb "$APPLIANCE_ROOT")"
  [ -n "$free_mb" ] || return 0
  [ "$free_mb" -ge "$need_mb" ] || app_fail \
    "Not enough free space for this build" \
    "${free_mb} MB free at ${APPLIANCE_ROOT}; this build needs about ${need_mb} MB.

  ${decompressed_mb} MB decompressed base + ${APPLIANCE_TARGET_FREE_MB} MB growth is the working
  image. Counted twice, because the compressed artifact exists beside it
  during compression and the only bound that cannot be wrong is 'no
  compression at all' — in practice it comes out near a fifth of that. Plus
  1024 MB margin. Nothing has been downloaded, decompressed or mounted." \
    "Free space there, or point the builder elsewhere:
      NODEGARDEN_APPLIANCE_DIR=/path/with/room ${SCRIPT_PATH}"
  app_ok "Free space: ${free_mb} MB available, about ${need_mb} MB needed"

  # --output-dir can point at another filesystem, and the compressed artifact
  # is staged where it will land. Half the requirement covers the working
  # image's worth of compressed output plus the margin.
  local out_free out_need=$(( need_mb / 2 ))
  out_free="$(appliance_ws_free_mb "$OUTPUT_DIR")"
  if [ -n "$out_free" ] && [ "$out_free" != "$free_mb" ]; then
    [ "$out_free" -ge "$out_need" ] || app_fail \
      "Not enough free space where the artifact set will be written" \
      "${out_free} MB free at ${OUTPUT_DIR}; about ${out_need} MB is needed for the compressed image and its two manifests." \
      "Free space there, or choose another --output-dir=DIR."
    app_ok "Output directory: ${out_free} MB available, about ${out_need} MB needed"
  fi
}

# ── Publishing the artifact set ────────────────────────────────
#
# One successful build produces one coherent artifact set: the image, the
# canonical input manifest that says what went into it, and the build evidence
# that binds the two by digest. D3.6.3 made them one thing cryptographically.
# This makes the filesystem agree.
#
# The honest protocol, since POSIX offers no multi-file transaction:
#
#   verify all three staged members  →  hand ownership over  →  rename them
#   into place, with the EVIDENCE LAST.
#
# The evidence is the member that names the other two, so until it lands
# there is no document claiming a complete set. A crash between renames
# leaves an image and a manifest that nothing binds — which is precisely what
# they are at that moment, and which the qualifier already reports as
# unbound rather than crediting.
#
# Nothing here claims atomicity across three files. What it guarantees is
# that no reader ever sees a set whose members contradict each other.
publish_artifact_set() {
  local staging_real; staging_real="$(readlink -f "$STAGE_DIR")"
  local output_dir_real; output_dir_real="$(readlink -f "$OUTPUT_DIR")"
  local -a staged=("$STAGED_INPUTS" "$STAGED_OUTPUT" "$STAGED_EVIDENCE")
  local -a final=("$INPUTS_PATH" "$OUTPUT_PATH" "$EVIDENCE_PATH")
  local i path real

  # Every member is verified BEFORE any of them moves. A set that is going to
  # be refused must be refused while nothing has been published.
  for (( i=0; i<3; i++ )); do
    path="${staged[i]}"
    real="$(readlink -f "$path" 2>/dev/null || true)"
    [ -n "$real" ] && [ -f "$real" ] && [ ! -L "$path" ] || app_fail \
      "Refusing to publish a non-regular artifact-set member" "$path" ""
    [ -s "$real" ] || app_fail "Refusing to publish an empty artifact-set member" "$path" ""
    [ "$(dirname "$real")" = "$staging_real" ] || app_fail \
      "Refusing to publish an artifact-set member from outside this build's staging directory" \
      "staging directory: ${staging_real}
  member:            ${real}" ""
    [ "$(readlink -f "$(dirname "${final[i]}")")" = "$output_dir_real" ] || app_fail \
      "Refusing to publish outside the resolved output directory" \
      "output directory: ${output_dir_real}
  destination:      ${final[i]}" ""
  done

  # The image's digest was measured on the staged bytes; it must still be
  # those bytes. This is the last moment at which a substitution is cheap to
  # find, and it costs one hash of a file that is about to be handed over.
  local moved_sha256
  moved_sha256="$(sha256sum "$STAGED_OUTPUT" | cut -d' ' -f1)"
  [ "$moved_sha256" = "$OUTPUT_SHA256" ] || app_fail \
    "The staged artifact changed between compression and publication" \
    "Measured: ${OUTPUT_SHA256}
  Now:      ${moved_sha256}" \
    "This is a builder bug — report it."

  chown -- "${OUTPUT_UID}:${OUTPUT_GID}" "${staged[@]}"

  # Replacing a set: the OLD evidence goes first. It is the document that
  # binds the other two by digest, so removing it makes the outgoing set
  # self-evidently incomplete rather than briefly self-contradictory — a
  # reader between here and the last rename sees an image and a manifest that
  # nothing binds, which is exactly what they then are.
  if [ -e "$EVIDENCE_PATH" ]; then
    rm -f -- "$EVIDENCE_PATH" || app_fail \
      "Could not remove the previous build evidence" "$EVIDENCE_PATH" ""
  fi

  # Ordered publication. Same filesystem by construction — the staging
  # directory is inside the output directory — so each rename is atomic.
  for (( i=0; i<3; i++ )); do
    mv -f -- "${staged[i]}" "${final[i]}" || app_fail \
      "Could not publish $(basename "${final[i]}")" \
      "$(( i )) of 3 members were already published; the set is incomplete." \
      "Remove the partial set from ${OUTPUT_DIR} and re-run."
  done

  appliance_ws_rm_staging "$STAGE_DIR" || app_warn "Could not remove ${STAGE_DIR}"
  STAGE_DIR=""
  app_ok "Artifact set published to ${OUTPUT_DIR} (UID:GID ${OUTPUT_UID}:${OUTPUT_GID})"
}

# ── Main ───────────────────────────────────────────────────────
main() {
  echo
  local stage_label="D3.2"
  [ -n "$PAYLOAD_SRC" ] && stage_label="D3.3"
  [ "$FIRSTBOOT" -eq 1 ] && stage_label="D3.4"
  [ "$HYGIENE" -eq 1 ] && stage_label="D3.5"
  echo "NodeGarden Appliance image builder — ${stage_label}"
  echo "  target:   ${TARGET}"
  echo "  upstream: ${BASE_OS_NAME} ${BASE_OS_RELEASE} (Debian ${BASE_DEBIAN_VERSION}/${BASE_DEBIAN_CODENAME}, ${BASE_ARCH})"
  echo "  source:   ${SOURCE_SHORT}$([ "$SOURCE_DIRTY" = "true" ] && echo ' (dirty)') — NodeGarden ${SOURCE_VERSION}"
  if [ -n "$PAYLOAD_SRC" ]; then
    echo "  payload:  ${PAYLOAD_CANDIDATE_ID} ($(appliance_human "$PAYLOAD_SRC_BYTES")) — selected by ${PAYLOAD_SELECTION}"
  else
    echo "  payload:  none (D3.2 prepared-only mode)"
  fi
  echo "  output:   ${OUTPUT_PATH}"
  if [ "$HYGIENE" -eq 1 ]; then
    echo "  NOTE:     this layers final golden-image sanitation on the unchanged D3.4"
    echo "            payload and first-boot machinery. No runtime installation runs."
  elif [ "$FIRSTBOOT" -eq 1 ]; then
    echo "  NOTE:     this embeds the qualified D3.3 payload and installs only static"
    echo "            first-boot machinery. Runtime boot performs all installation."
  elif [ -n "$PAYLOAD_SRC" ]; then
    echo "  NOTE:     this EMBEDS the product payload. It does not install NodeGarden,"
    echo "            and it does not load anything into Docker. D3.4 does both."
  else
    echo "  NOTE:     this produces a PREPARED OS, not an installed NodeGarden."
  fi

  # Answers "what will this produce, and where" without downloading half a
  # gigabyte or asking for privileges to find out.
  if [ "$DRY_RUN" -eq 1 ]; then
    echo
    app_info "cache:     ${CACHE_DIR}/${BASE_IMAGE_FILE}"
    app_info "run scratch: a fresh directory under ${APPLIANCE_WS_RUNS}"
    app_info "artifact:  ${OUTPUT_PATH}"
    app_info "           ${INPUTS_PATH##*/}"
    app_info "           ${EVIDENCE_PATH##*/}"
    app_info "upstream SHA256: ${BASE_SHA256}"
    if [ -n "$PAYLOAD_SRC" ]; then
      app_info "payload:   ${PAYLOAD_SRC}"
      app_info "candidate: ${PAYLOAD_CANDIDATE_ID}"
      app_info "target free: ${APPLIANCE_TARGET_FREE_MB} MB"
    fi
    app_info "run mode:  $([ "$(id -u)" -eq 0 ] && echo native || echo "privileged container runner")"
    echo
    exit 0
  fi

  check_output_policy
  check_disk_space

  # This invocation's lock and its own workspace, taken before anything is
  # verified and before the container is started. Traps first, so that a
  # failure between here and the end of the build releases the scratch it has
  # already created.
  appliance_install_traps
  appliance_begin_run
  app_ok "Run workspace: ${RUN_DIR}"

  if [ "$RUN_MODE" = "runner" ] || { [ "$RUN_MODE" = "auto" ] && [ "$(id -u)" -ne 0 ]; }; then
    dispatch_to_runner "$@"
  fi

  preflight_native

  local build_start; build_start="$(date +%s)"
  stage_cache_upstream
  # THE LAST POINT AT WHICH NOTHING HAS BEEN MUTATED. Every input is verified
  # here and the canonical input manifest is frozen from what those
  # verifications measured. stage_prepare_workspace is the first thing that
  # writes anything but a content-addressed cache entry, and it runs only if
  # this returned.
  stage_admit_inputs
  stage_prepare_workspace
  stage_inspect_layout
  stage_expand_rootfs
  stage_mount_image
  stage_record_upstream_state
  stage_arm64_gate
  stage_chroot_prep
  stage_compat_gate
  stage_dependency_lock
  stage_install_docker
  stage_install_host_prereqs
  stage_verify_final_packages
  stage_record_packages
  stage_verify_pi_boot
  stage_preserve_first_boot
  stage_stage_payload
  stage_install_firstboot
  stage_assert_prepared_not_installed
  [ "$HYGIENE" -eq 0 ] || stage_chroot_teardown
  stage_final_hygiene
  stage_finalize
  BUILD_SECONDS=$(( $(date +%s) - build_start ))
  stage_write_evidence
  publish_artifact_set
  appliance_finish_run 0

  app_step "Done"
  app_ok "$([ "$HYGIENE" -eq 1 ] && echo "Hygiene image:  " || { [ "$FIRSTBOOT" -eq 1 ] && echo "First-boot image:" || { [ -n "$PAYLOAD_SRC" ] && echo "Payload image:  " || echo "Prepared image: "; }; }) ${OUTPUT_PATH}"
  app_ok "SHA256:          ${OUTPUT_SHA256}"
  app_ok "Build duration:  ${BUILD_SECONDS}s"
  app_ok "Peak workspace:  $(appliance_human "$PEAK_WORKSPACE_BYTES")"
  app_ok "Input manifest:  ${INPUTS_PATH}"
  app_ok "Build evidence:  ${EVIDENCE_PATH}"
  if [ "$HYGIENE" -eq 1 ]; then
    app_ok "Payload:         ${PAYLOAD_CANDIDATE_ID} at ${PAYLOAD_IMAGE_ROOT}"
    app_info "This is an INTERNAL D3.5 qualification artifact. It preserves the"
    app_info "unchanged D3.4 contract and adds only final golden-image hygiene."
  elif [ "$FIRSTBOOT" -eq 1 ]; then
    app_ok "Payload:         ${PAYLOAD_CANDIDATE_ID} at ${PAYLOAD_IMAGE_ROOT}"
    app_info "This is an INTERNAL D3.4 qualification artifact. It carries the unchanged"
    app_info "D3.3 payload and static first-boot machinery, with no runtime installation."
  elif [ -n "$PAYLOAD_SRC" ]; then
    app_ok "Payload:         ${PAYLOAD_CANDIDATE_ID} at ${PAYLOAD_IMAGE_ROOT}"
    app_info "This is an INTERNAL D3.3 qualification artifact. It carries the product"
    app_info "payload and contains NO NodeGarden installation: no /opt/nodegarden, no"
    app_info "runtime account, no credentials, and an unpopulated Docker store."
  else
    app_info "This is an INTERNAL D3.2 qualification artifact. It contains no NodeGarden installation."
  fi
  local expectation="prepared"
  [ -n "$PAYLOAD_SRC" ] && expectation="payload"
  [ "$FIRSTBOOT" -eq 1 ] && expectation="firstboot"
  [ "$HYGIENE" -eq 1 ] && expectation="hygiene"
  app_info "Qualify it with: scripts/appliance/qualify-appliance-image.sh --expect=${expectation} ${OUTPUT_PATH}"
  echo
}

main "$@"
