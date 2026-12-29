#!/usr/bin/env bash
#
# prove-offline-install.sh — perform the frozen package transaction against
# the pinned base image with no public package network, and prove the result
# is exactly what the lock says it must be.
#
#   ./scripts/appliance/deps/prove-offline-install.sh
#   ./scripts/appliance/deps/prove-offline-install.sh --no-network
#
# WHY THIS EXISTS SEPARATELY FROM THE IMAGE BUILDER
#
# A full Appliance image build takes about a quarter of an hour and spends
# most of it on things that have nothing to do with dependencies: payload
# staging, first-boot machinery, hygiene, xz compression. The question this
# pass has to answer — "does the frozen transaction install, offline, to
# exactly the expected package state?" — is settled long before any of that.
#
# So this runs the REAL builder stages, in the real order, up to and including
# the final package-state check, and then stops. It sources stages.sh rather
# than reimplementing it: a proof that exercises a copy of the build proves
# something about the copy.
#
# WITH --no-network THE WHOLE PROCESS IS SEALED
#
# The package transaction always runs in a network namespace with no
# interface but loopback. --no-network additionally re-executes this script
# inside a container with no network at all, so that not even the base-image
# cache check could reach out. It requires the base image to be cached
# already, which is the point: nothing in the target dependency path may need
# the Internet.

set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
APPLIANCE_SRC="$(dirname "$(dirname "$SCRIPT_PATH")")"
# shellcheck source=scripts/appliance/lib.sh
source "${APPLIANCE_SRC}/lib.sh"
# shellcheck source=scripts/appliance/workspace.sh
source "${APPLIANCE_SRC}/workspace.sh"
# shellcheck source=scripts/appliance/stages.sh
source "${APPLIANCE_SRC}/stages.sh"
# shellcheck source=scripts/appliance/builder/lib.sh
source "${APPLIANCE_SRC}/builder/lib.sh"
# shellcheck source=scripts/appliance/builder/host.sh
source "${APPLIANCE_SRC}/builder/host.sh"
TARGET="rpi4-arm64"
NO_NETWORK=0
KEEP=0

while [ $# -gt 0 ]; do
  case "$1" in
    --target=*)    TARGET="${1#*=}" ;;
    --no-network)  NO_NETWORK=1 ;;
    --keep)        KEEP=1 ;;
    --help|-h)     sed -n '2,32p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) app_fail "Unknown option: $1" "" "" ;;
  esac
  shift
done

appliance_load_base "${BASE_IMAGE_DIR}/${TARGET}.conf"

appliance_ws_init
APPLIANCE_ROOT="$APPLIANCE_WS_ROOT"
CACHE_DIR="$APPLIANCE_WS_CACHE"

# ── This proof's own workspace (D3.6.4) ────────────────────────
# The proof runs the REAL builder stages against a real 5 GB image, so it is
# run scratch like any other and lives under the same lifecycle. --keep is
# the same debug affordance --keep-work is for a build: the directory stays,
# is printed, and is never inherited by a later run.
RUN_DIR=""
WORK_DIR=""
PROVE_DISPOSED=0
prove_finish_run() {
  [ "$PROVE_DISPOSED" -eq 1 ] && return 0
  PROVE_DISPOSED=1
  [ -n "$RUN_DIR" ] || return 0
  [ "$KEEP" -eq 1 ] && return 0
  appliance_ws_rm_run "$RUN_DIR" || app_warn "Could not remove ${RUN_DIR}"
  return 0
}
appliance_add_cleanup_hook prove_finish_run

prove_begin_run() {
  if [ -n "${NG_APPLIANCE_RUN_DIR:-}" ]; then
    RUN_DIR="$NG_APPLIANCE_RUN_DIR"
    [ -d "$RUN_DIR" ] || app_fail "The workspace handed to this runner does not exist" "$RUN_DIR" ""
  else
    appliance_ws_lock "prove-${TARGET}" "Proving the ${TARGET} offline transaction"
    appliance_ws_reap_stale_runs
    RUN_DIR="$(appliance_ws_new_run prove "$TARGET")"
  fi
  WORK_DIR="${RUN_DIR}/work"
  mkdir -p "$WORK_DIR"
}
# Only what the package stages actually need. No payload, no first boot.
APPLIANCE_TARGET_FREE_MB=2048
APPLIANCE_MIN_WORKSPACE_MB=8192
PAYLOAD_SRC=""

if [ "$(id -u)" -ne 0 ]; then
  command -v docker >/dev/null 2>&1 || app_fail \
    "This proof needs root, and Docker is not available to run it in a container instead" "" ""
  # This proof runs the REAL builder stages, so it runs them in the REAL
  # pinned builder. A proof performed by a toolchain assembled for the
  # occasion proves something about that toolchain, not about this one.
  RUNNER_HANDLE="$(appliance_builder_prepare)" || exit 1
  # The build profile, because this runs the REAL builder stages: the same
  # loop devices, the same two filesystems and the same `unshare --net` the
  # image build performs.
  app_step "Builder host contract"
  appliance_host_preflight build "$RUNNER_HANDLE"
  net_args=()
  if [ "$NO_NETWORK" -eq 1 ]; then
    [ -f "${CACHE_DIR}/${BASE_IMAGE_FILE}" ] || app_fail \
      "--no-network needs the pinned base image already cached" \
      "Nothing in the frozen dependency path may need the Internet, but the base image still has to have been fetched once." \
      "Run the proof once without --no-network, or acquire dependencies first."
    net_args=(--network none)
  fi
  mkdir -p "$APPLIANCE_ROOT"
  keep_args=()
  [ "$KEEP" -eq 1 ] && keep_args=(--keep)
  appliance_binfmt_prepare_runner_args
  appliance_install_traps
  prove_begin_run
  exec docker run --rm --privileged --pull=never "${net_args[@]+"${net_args[@]}"}" \
    -v "${REPO_ROOT}:${REPO_ROOT}:ro" \
    -v "${APPLIANCE_ROOT}:${APPLIANCE_ROOT}" \
    "${APPLIANCE_BINFMT_RUNNER_ARGS[@]+"${APPLIANCE_BINFMT_RUNNER_ARGS[@]}"}" \
    -e "NODEGARDEN_APPLIANCE_DIR=${APPLIANCE_ROOT}" \
    -e "NG_APPLIANCE_RUN_DIR=${RUN_DIR}" \
    -e "NG_PROVE_NO_NETWORK=${NO_NETWORK}" \
    -w "$REPO_ROOT" "$RUNNER_HANDLE" \
    "$SCRIPT_PATH" "--target=${TARGET}" "${keep_args[@]+"${keep_args[@]}"}"
fi

echo
echo "NodeGarden Appliance — offline package transaction proof"
echo "  target:   ${TARGET}"
echo "  upstream: ${BASE_OS_NAME} ${BASE_OS_RELEASE} (Debian ${BASE_DEBIAN_VERSION}/${BASE_DEBIAN_CODENAME}, ${BASE_ARCH})"
echo "  network:  $([ "${NG_PROVE_NO_NETWORK:-0}" = "1" ] && echo 'NONE — container has no network interface' || echo 'available to the host, unused by the transaction')"
echo

appliance_install_traps
prove_begin_run

# The upstream cache is verified, never re-downloaded here: with
# --no-network there is nothing to download from, which is the proof.
app_step "Upstream base image"
UPSTREAM_CACHED="${CACHE_DIR}/${BASE_IMAGE_FILE}"
[ -f "$UPSTREAM_CACHED" ] || app_fail \
  "The pinned base image is not cached" "" "Run the acquisition tool once first."
appliance_verify_sha256 "$UPSTREAM_CACHED" "$BASE_SHA256" || app_fail \
  "The cached base image does not match the pin" "" ""
app_ok "Cached upstream image matches the pin"
UPSTREAM_CACHE_STATE="hit-verified"

PROVE_START="$(date +%s)"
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
PROVE_SECONDS=$(( $(date +%s) - PROVE_START ))

# ── Positive proof that nothing could have been downloaded ─────
# Not "apt printed no Get: lines". Two independent checks on the namespace
# the transaction actually ran in.
#
# NOTE ON /sys: reading /sys/class/net here would be WRONG and would report
# the host's interfaces. sysfs is bound into the chroot during chroot
# preparation, before any namespace exists, and a sysfs mount stays attached
# to the network namespace it was mounted in. /proc/net is a symlink to
# /proc/self/net and is resolved per reading process, so it does reflect the
# namespace — which is why the interface list is read from there.
app_step "Network isolation"
OFFLINE_IFACES="$(appliance_chroot_offline /bin/sh -c \
  "awk -F: 'NR>2 {gsub(/ /,\"\",\$1); print \$1}' /proc/net/dev" 2>/dev/null | tr '\n' ' ' || true)"
app_ok "Interfaces in the transaction namespace: ${OFFLINE_IFACES:-none}"
case "$OFFLINE_IFACES" in
  *eth*|*ens*|*enp*|*wl*|*docker*) app_fail \
    "The package transaction namespace had a real network interface" \
    "Interfaces: ${OFFLINE_IFACES}" \
    "This is a builder bug — the transaction must run under 'unshare --net'." ;;
esac

# The authoritative check: try to reach the mirror the base image is
# configured for, and require the attempt to fail.
if appliance_chroot_offline /usr/bin/curl -fsS --connect-timeout 5 \
     -o /dev/null http://deb.debian.org/debian/dists/trixie/InRelease 2>/dev/null; then
  app_fail "A public Debian mirror was reachable from inside the transaction namespace" \
    "The offline guarantee is not a guarantee." ""
fi
app_ok "deb.debian.org is unreachable from inside the transaction namespace"

# And the control: the same request from OUTSIDE the namespace, to show the
# failure above is isolation rather than a machine that simply has no
# Internet. Skipped when the whole container was started with --network none,
# where an unreachable mirror is the point rather than a confound.
if [ "${NG_PROVE_NO_NETWORK:-0}" = "1" ]; then
  app_ok "Control skipped: this container has no network at all (--no-network)"
elif appliance_chroot /usr/bin/curl -fsS --connect-timeout 5 \
       -o /dev/null http://deb.debian.org/debian/dists/trixie/InRelease 2>/dev/null; then
  app_ok "Control: the same request SUCCEEDS outside the namespace — the block is isolation, not a dead network"
else
  app_warn "Control inconclusive: the mirror is unreachable outside the namespace too"
fi

app_step "Result"
app_ok "Base package state:  ${BASE_PACKAGE_COUNT} packages, ${BASE_PACKAGE_STATE_SHA256}"
app_ok "Frozen objects:      ${DEPS_OBJECT_COUNT} ($(appliance_human "$DEPS_OBJECT_BYTES"))"
app_ok "Lock digest:         ${DEPS_LOCK_DIGEST}"
app_ok "Final package state: ${FINAL_PACKAGE_COUNT} packages, ${FINAL_PACKAGE_STATE_SHA256}"
app_ok "Docker:              ${DOCKER_VERSION}"
app_ok "Compose:             ${COMPOSE_VERSION}"
app_ok "Duration:            ${PROVE_SECONDS}s"
echo
if [ "$KEEP" -eq 1 ]; then
  app_info "Workspace kept at ${WORK_DIR}"
else
  app_info "This proves TARGET DEPENDENCY R2 for ${TARGET}: the frozen"
  app_info "transaction installs offline to exactly the expected package state."
fi
echo
