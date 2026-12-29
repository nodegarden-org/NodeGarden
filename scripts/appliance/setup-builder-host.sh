#!/usr/bin/env bash
#
# setup-builder-host.sh — prepare this host's ARM64 emulation, explicitly.
#
#   ./scripts/appliance/setup-builder-host.sh
#   ./scripts/appliance/setup-builder-host.sh --status
#   ./scripts/appliance/setup-builder-host.sh --replace-arm64
#   ./scripts/appliance/setup-builder-host.sh --preserve
#   ./scripts/appliance/setup-builder-host.sh --restore
#
#   --status         report what is registered and what is recorded. Changes
#                    nothing, and never touches the kernel.
#   --replace-arm64  unregister the existing aarch64 handler and set it up
#                    again from the approved object. Required whenever a
#                    handler is already present that this tool cannot vouch
#                    for. Touches that ONE handler and no other.
#   --preserve       export the approved binfmt object and emulator to the
#                    object store. Implied by a normal setup.
#   --restore        load the approved object back into Docker from the
#                    preserved archive. Never pulls.
#
# WHY THIS IS A SEPARATE COMMAND
#
# Because an Appliance build must not be able to change the machine it is
# measuring. Registering a binfmt handler mutates the running kernel and
# affects every process on the host, including ones that have nothing to do
# with NodeGarden; a build that quietly does that on its way past cannot
# honestly report what it ran on, and a build that quietly REPAIRS it can
# turn "the substrate is wrong" into "the substrate is now silently
# something else".
#
# So this is the only file in the repository that registers anything. The
# build reads the result and refuses if it is not right. It has no path that
# installs, repairs, replaces or pulls — and there are tests that fail if one
# is ever added.
#
# WHAT "PREPARED" MEANS, AND WHAT IT CANNOT MEAN
#
# The approved registration carries binfmt_misc flag F, under which the
# kernel opens the interpreter at registration time and holds that inode.
# The emulator it holds lives inside the binfmt container, which exits
# immediately afterwards; it was never a file on this host. So:
#
#   * /usr/bin/qemu-aarch64 is ABSENT here afterwards, and that is correct.
#   * The bytes the kernel holds cannot be re-hashed later through the
#     pathname the handler reports.
#
# The identity proof therefore happens at the only moment it can be honest —
# BEFORE registration — and is then bound to this boot:
#
#   1. read qemu-aarch64 out of the approved OCI object and check its exact
#      size and sha256 against the checked-in pin;
#   2. register that same verified object, and nothing else;
#   3. re-read the resulting handler and require enabled, F, exact magic,
#      exact mask;
#   4. execute a real ARM64 binary through it;
#   5. record the kernel's boot_id with what was verified and what resulted.
#
# A build then re-checks all of that and refuses if the boot has changed.
# See scripts/appliance/builder/binfmt.py for the full statement of what is
# and is not proven.
#
# ROOT
#
# Not needed. Registration happens inside a privileged container, which is
# also why the emulator that ends up registered is the one in the pinned
# object rather than whatever the host distribution ships.

set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
# shellcheck source=scripts/appliance/lib.sh
source "${SCRIPT_DIR}/lib.sh"

BINFMT_PY="${SCRIPT_DIR}/builder/binfmt.py"
# Derived from the pin, which is the only place an approved object is named.
BINFMT_IMAGE="$(python3 "$BINFMT_PY" reference)" || exit 1

MODE="setup"
while [ $# -gt 0 ]; do
  case "$1" in
    --status)         MODE="status" ;;
    --replace-arm64)  MODE="replace" ;;
    --preserve)       MODE="preserve" ;;
    --restore)        MODE="restore" ;;
    -h|--help)        sed -n '2,70p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)                app_fail "Unknown option: $1" "" "Run with --help." ;;
  esac
  shift
done

command -v docker >/dev/null 2>&1 || app_fail \
  "Docker is not available" \
  "The approved ARM64 emulator ships as a container image, and registering it needs a privileged container." \
  "Install Docker and re-run."

# ── A real ARM64 binary, 132 bytes of it ───────────────────────
# The functional proof needs an ARM64 executable, and at setup time there is
# no image mounted to borrow one from. This is a complete static aarch64
# ELF — `mov x8,#93; mov x0,#42; svc #0`, which is exit(42) — so the proof is
# end to end: the kernel matches the magic, hands the file to the interpreter
# it is holding, and that interpreter emulates aarch64 well enough to run a
# syscall. Nothing is downloaded and no cross-toolchain is needed.
ARM64_PROBE_B64='f0VMRgIBAQAAAAAAAAAAAAIAtwABAAAAeABAAAAAAABAAAAAAAAAAAAAAAAAAAAAAAAAAEAAOAABAEAAAAAAAAEAAAAFAAAAAAAAAAAAAAAAAEAAAAAAAAAAQAAAAAAAhAAAAAAAAACEAAAAAAAAAAAAAQAAAAAAqAuA0kAFgNIBAADU'
ARM64_PROBE_EXIT=42

PROBE_DIR=""
# Returns 0 unconditionally: this runs from an EXIT trap, and a trap whose
# last command fails would rewrite the script's own exit status.
cleanup_probe() { [ -n "$PROBE_DIR" ] && rm -rf "$PROBE_DIR"; return 0; }
trap cleanup_probe EXIT

arm64_functional_proof() {
  PROBE_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ng-arm64-probe.XXXXXX")"
  local probe="${PROBE_DIR}/arm64-exit42"
  printf '%s' "$ARM64_PROBE_B64" | base64 -d > "$probe"
  chmod +x "$probe"
  local rc=0
  "$probe" || rc=$?
  rm -rf "$PROBE_DIR"; PROBE_DIR=""
  [ "$rc" -eq "$ARM64_PROBE_EXIT" ] || return 1
  return 0
}

# ── Reading the kernel's binfmt table ──────────────────────────
# Snapshotted whole, so that "this touched exactly one handler" is something
# demonstrated afterwards rather than asserted in a comment.
#
# One line per handler, `name<TAB>base64(body)`, because the comparison has
# to be able to remove ONE handler's record completely. An earlier version
# emitted multi-line blocks and filtered by header line, which left the
# aarch64 entry's own body in the diff and reported every successful
# registration as an unauthorised change to something else.
handler_snapshot() {
  local f name
  for f in "$APPLIANCE_BINFMT_DIR"/*; do
    [ -e "$f" ] || continue
    name="$(basename "$f")"
    case "$name" in register|status) continue ;; esac
    [ -r "$f" ] || continue
    printf '%s\t%s\n' "$name" "$(base64 -w0 < "$f")"
  done | sort
}

require_only_aarch64_changed() {
  local before="$1" after="$2" entry="$3"
  local b a
  b="$(grep -v -- "^${entry}	" "$before" || true)"
  a="$(grep -v -- "^${entry}	" "$after" || true)"
  # Every handler except the aarch64 one must be byte-identical, and none may
  # have appeared or vanished.
  [ "$b" = "$a" ]
}

# ── Registration ───────────────────────────────────────────────
# The ONLY mutation in this repository. It runs the verified object by its
# immutable handle with --pull=never: the object whose emulator was measured
# a moment ago is the object that registers it.
register_arm64() {
  local handle="$1"
  docker run --rm --privileged --pull=never --network=none \
    "$handle" --install arm64 >/dev/null
}

unregister_arm64() {
  local handle="$1"
  # --uninstall names the architecture, so the container removes the aarch64
  # registration and leaves every other handler alone. That claim is checked
  # against the snapshot afterwards rather than trusted.
  docker run --rm --privileged --pull=never --network=none \
    "$handle" --uninstall arm64 >/dev/null
}

echo
echo "NodeGarden Appliance — ARM64 emulation host setup"
echo "  pin:      ${SCRIPT_DIR}/builder/appliance-binfmt.pin.json"
echo "  object:   ${BINFMT_IMAGE}"
echo "  binfmt:   ${APPLIANCE_BINFMT_DIR}"
echo "  state:    $(python3 "$BINFMT_PY" state-path)"
echo

appliance_binfmt_visible

STORE_DIR="$(python3 "$BINFMT_PY" store-path)"
ARCHIVE="${STORE_DIR}/binfmt.oci.tar"

# ── --restore ──────────────────────────────────────────────────
if [ "$MODE" = "restore" ]; then
  app_step "Restoring the approved object from the preserved archive"
  [ -f "$ARCHIVE" ] || app_fail \
    "No preserved binfmt archive at ${ARCHIVE}" \
    "The approved emulator object is not in Docker's image store and there is no preserved copy to restore it from. This tool does not pull one: an object fetched today under a mutable tag is a different emulator wearing the same name." \
    "If another machine or a backup holds the archive, put it at that path and re-run."
  HANDLE="$(python3 "$BINFMT_PY" load-archive "$ARCHIVE")" || exit 1
  app_ok "Restored and re-verified"
  app_dim "  ${HANDLE}"
  echo
  exit 0
fi

# ── What is registered right now ───────────────────────────────
CURRENT_HANDLER="$(python3 "$BINFMT_PY" handler 2>/dev/null || true)"
HOST_VERIFIED=0
python3 "$BINFMT_PY" verify-host --quiet >/dev/null 2>&1 && HOST_VERIFIED=1

# ── --status ───────────────────────────────────────────────────
if [ "$MODE" = "status" ]; then
  app_step "Approved object"
  if python3 "$BINFMT_PY" verify --quiet >/dev/null 2>&1; then
    app_ok "Present in Docker's image store and verified"
  else
    app_warn "Not present, or not the approved object"
    python3 "$BINFMT_PY" verify >/dev/null || true
  fi

  app_step "Preserved object"
  if [ -f "$ARCHIVE" ]; then
    python3 "$BINFMT_PY" verify-archive "$ARCHIVE" >/dev/null 2>&1 \
      && app_ok "Preserved archive verified — $(appliance_human "$(stat -c%s "$ARCHIVE")")" \
      || app_warn "Preserved archive does NOT match the pin"
  else
    app_warn "No preserved archive at ${ARCHIVE}"
  fi

  app_step "Kernel registration"
  if [ -n "$CURRENT_HANDLER" ]; then
    echo "$CURRENT_HANDLER" | sed 's/^/  /'
  else
    app_warn "No aarch64 handler is registered on this kernel"
  fi

  app_step "Same-boot setup record"
  if [ "$HOST_VERIFIED" -eq 1 ]; then
    app_ok "Valid for this boot — an Appliance build would be allowed to run"
  else
    app_warn "Not valid for this boot — an Appliance build would refuse"
    python3 "$BINFMT_PY" verify-host >/dev/null || true
  fi
  echo
  exit 0
fi

# ── Verify the approved object BEFORE anything is registered ───
# This is the identity proof, and it is the whole reason the order of this
# script matters. Under flag F the emulator can only be identified before it
# reaches the kernel, so it is measured here, every time, and nothing below
# runs if it does not match. A wrong emulator is never registered and then
# discovered.
app_step "Approved emulator identity"
app_info "Read out of the pinned OCI object. Nothing is pulled and nothing is built."
PRESERVED="$(python3 "$BINFMT_PY" preserve --image="$BINFMT_IMAGE")" || app_fail \
  "The approved ARM64 emulator is not available on this host" \
  "Host setup consumes an already-approved object; it does not fetch one." \
  "Restore the preserved object:
      ${SCRIPT_PATH} --restore"
QEMU_SHA="$(printf '%s' "$PRESERVED" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["qemu_sha256"])')"
app_ok "qemu-aarch64 verified before registration"
app_dim "  ${QEMU_SHA}"
app_ok "Preserved outside Docker"
echo "$PRESERVED" | sed 's/^/  /'
QEMU_VERSION="$("${STORE_DIR}/qemu-aarch64" --version 2>/dev/null | head -1 || true)"
[ -n "$QEMU_VERSION" ] && app_dim "  ${QEMU_VERSION}"

if [ "$MODE" = "preserve" ]; then
  echo
  exit 0
fi

# ── Existing-handler policy ────────────────────────────────────
# Three cases, and the third is the one that matters: a handler nobody can
# vouch for is not accepted because it looks plausible. "Plausible" is how a
# build ends up running on an emulator of unknown version from an unknown
# source while reporting that its substrate was verified.
app_step "Existing registration"
if [ -z "$CURRENT_HANDLER" ]; then
  app_info "No aarch64 handler registered — installing the approved one."
elif [ "$HOST_VERIFIED" -eq 1 ] && [ "$MODE" != "replace" ]; then
  app_ok "Already set up by NodeGarden during this boot, and still intact"
  python3 "$BINFMT_PY" verify-host >/dev/null
  app_info "Nothing to do."
  echo
  exit 0
elif [ "$MODE" != "replace" ]; then
  app_warn "An aarch64 handler is registered that this host has no valid record for:"
  echo "$CURRENT_HANDLER" | sed 's/^/    /' >&2
  app_fail \
    "Refusing to overwrite an ARM64 handler of unknown provenance" \
    "Something registered this handler and it was not this tool during this boot. It may be the distribution's qemu-user-static, a different QEMU version, or a leftover from a previous boot's tooling — and replacing it silently would mean a build could never say which emulator it actually ran on.

  Replacing it is a decision, so it is spelled out as one. The replacement unregisters ONLY the aarch64 handler and leaves every other binfmt entry untouched." \
    "If you are happy to take this handler over:
      ${SCRIPT_PATH} --replace-arm64"
else
  app_info "Replacing the existing aarch64 handler, and only that one."
  echo "$CURRENT_HANDLER" | sed 's/^/    /'
fi

# The immutable handle of the object whose emulator was just measured. Only
# resolved on a path that actually registers, and it is THIS handle that is
# run — re-resolving the reference afterwards would reopen exactly the window
# the verification above closed.
HANDLE="$(python3 "$BINFMT_PY" verify --quiet --image="$BINFMT_IMAGE")" || exit 1
app_dim "  ${HANDLE}"

# ── Register ───────────────────────────────────────────────────
BEFORE="$(mktemp)"; AFTER="$(mktemp)"
trap 'cleanup_probe; rm -f "$BEFORE" "$AFTER"' EXIT
handler_snapshot > "$BEFORE"

app_step "Registration"
if [ -n "$CURRENT_HANDLER" ]; then
  ENTRY_NAME="$(echo "$CURRENT_HANDLER" | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')"
  app_info "Unregistering ${ENTRY_NAME}"
  unregister_arm64 "$HANDLE" || app_fail \
    "Could not unregister the existing aarch64 handler" "" ""
fi
register_arm64 "$HANDLE" || app_fail \
  "Could not register the approved ARM64 handler" \
  "The privileged container that performs the registration failed." \
  "Check that the Docker daemon allows privileged containers, and re-run."
handler_snapshot > "$AFTER"
app_ok "Registered from the verified object"

# ── Re-read and constrain the result ───────────────────────────
app_step "Resulting handler"
NEW_HANDLER="$(python3 "$BINFMT_PY" handler)" || app_fail \
  "No aarch64 handler is registered even after registration" \
  "The privileged container reported success but the kernel has no matching entry." ""
echo "$NEW_HANDLER" | sed 's/^/  /'
ENTRY_NAME="$(echo "$NEW_HANDLER" | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')"

require_only_aarch64_changed "$BEFORE" "$AFTER" "$ENTRY_NAME" || app_fail \
  "Registration changed a binfmt handler other than the aarch64 one" \
  "This tool owns exactly one entry in the kernel's binfmt table. Something else was added, removed or altered, which is not a change it is allowed to make." \
  "Inspect ${APPLIANCE_BINFMT_DIR} and restore what was changed."
app_ok "No other binfmt handler was touched"

# Under F the interpreter is a kernel-held inode with no host file behind it.
# Say so out loud, because an operator who greps for that path and finds
# nothing should read an explanation here rather than file a bug.
INTERP="$(echo "$NEW_HANDLER" | python3 -c 'import json,sys; print(json.load(sys.stdin)["interpreter"])')"
if [ ! -e "$INTERP" ]; then
  app_info "interpreter ${INTERP} does not exist on this host — expected under flag F:"
  app_dim "  the kernel holds the emulator inside the binfmt container open, and that"
  app_dim "  container is already gone. Nothing needs to be installed on the host."
fi

# ── Functional proof ───────────────────────────────────────────
app_step "ARM64 execution proof"
arm64_functional_proof || app_fail \
  "ARM64 binaries do not execute through the new registration" \
  "A 132-byte static aarch64 executable was run and did not exit the way it should have. The handler is registered but not functional, so no ARM64 package could be installed through it." \
  "Re-run with --replace-arm64, and check that the kernel has binfmt_misc support."
PROOF="static aarch64 exit(${ARM64_PROBE_EXIT}) executed through ${ENTRY_NAME}"
app_ok "ARM64 userspace executes on this host (${PROOF})"

# ── Record it against this boot ────────────────────────────────
app_step "Same-boot setup record"
SOURCE_COMMIT="$(git -C "$SCRIPT_DIR" rev-parse --short HEAD 2>/dev/null || echo unknown)"
STATE_FILE="$(python3 "$BINFMT_PY" record --image="$BINFMT_IMAGE" \
  --proof="$PROOF" --source-commit="$SOURCE_COMMIT" --qemu-version="$QEMU_VERSION")" || exit 1
app_ok "Recorded"
app_dim "  ${STATE_FILE}"
app_info "boot_id $(python3 "$BINFMT_PY" boot-id)"

app_step "Verifying exactly what a build will verify"
python3 "$BINFMT_PY" verify-host >/dev/null || app_fail \
  "Setup completed but the build-time gate still refuses" "" ""
app_ok "This host is prepared for ARM64 Appliance builds, for this boot"
app_info "A reboot clears the kernel's binfmt table. Run this again afterwards."
echo
