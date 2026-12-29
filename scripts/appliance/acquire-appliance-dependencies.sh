#!/usr/bin/env bash
#
# acquire-appliance-dependencies.sh — freeze the Appliance's target package
# dependencies into an immutable, content-verified set.
#
#   ./scripts/appliance/acquire-appliance-dependencies.sh
#   ./scripts/appliance/acquire-appliance-dependencies.sh --pin containerd.io=2.3.3-1~debian.13~trixie
#   ./scripts/appliance/acquire-appliance-dependencies.sh --refresh
#
# THIS IS NOT PART OF A BUILD.
#
# It is the one operation in the Appliance pipeline that is ALLOWED to talk to
# public package repositories, and it is a deliberate maintainer action. A
# release build never runs it, never falls back to it, and cannot reach the
# network for packages at all: a missing dependency fails the build instead.
#
#   ACQUISITION (here)          BUILD (build-appliance-image.sh)
#   ─────────────────           ────────────────────────────────
#   network allowed             no public target APT network
#   validates signed repos      verifies frozen SHA256s
#   proposes a new lock         consumes an existing lock
#   maintainer-controlled       cannot resolve anything newer
#
# WHAT IT DOES
#
#   1. verifies the SHA256-pinned base image and mounts it
#   2. records the base's own package state — the 632 packages the pin
#      already fixed, which are therefore NOT downloaded again
#   3. installs the REVIEWED Docker signing key from this repository, never
#      a key fetched live at build time
#   4. lets APT validate every repository's signed Release metadata
#   5. resolves the intended transaction against that exact base state
#   6. downloads every required .deb, checks APT's own checksums, then
#      re-hashes the bytes independently
#   7. promotes them into a content-addressed store outside Git
#   8. writes the deterministic lock
#
# The .deb objects and the preserved repository metadata live under the
# builder root, NOT in this repository: a few hundred megabytes of immutable
# third-party binaries are not something to carry in Git history.

set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
# shellcheck source=scripts/appliance/lib.sh
source "${SCRIPT_DIR}/lib.sh"
# shellcheck source=scripts/appliance/workspace.sh
source "${SCRIPT_DIR}/workspace.sh"
# shellcheck source=scripts/appliance/deps/lib.sh
source "${SCRIPT_DIR}/deps/lib.sh"
# shellcheck source=scripts/appliance/builder/lib.sh
source "${SCRIPT_DIR}/builder/lib.sh"
# shellcheck source=scripts/appliance/builder/host.sh
source "${SCRIPT_DIR}/builder/host.sh"

TARGET="rpi4-arm64"
REFRESH=0
RUN_MODE="auto"
DRY_RUN=0
ACQUIRE_BASE_ONLY=0
PINS=()

usage() {
  sed -n '2,40p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'
  cat <<'USAGE'

Options:
  --target=NAME       Platform definition under base-images/ (default: rpi4-arm64)
  --pin NAME=VERSION  Hold a package at an exact version (repeatable). Recorded
                      in the lock, so the reason a version was held is reviewable.
  --refresh           Resolve freely against current repositories instead of
                      reproducing the existing lock's versions. This is how a
                      dependency update is proposed, and it is never implicit.
  --acquire-base      Acquire ONLY the pinned Raspberry Pi OS base image into
                      the cache, then stop. This is the explicit acquisition
                      the image builder names when the cache is missing or
                      does not match the pin. Needs no root and no Docker.
  --dry-run           Report what would be resolved, then stop
  --native            Run directly; requires root
  --runner            Force the privileged-container runner
  --help              This text

Environment:
  NODEGARDEN_APPLIANCE_DIR   Builder root (default: ~/.cache/nodegarden/appliance)
USAGE
}

while [ $# -gt 0 ]; do
  case "$1" in
    --target=*) TARGET="${1#*=}" ;;
    --pin)      shift; [ $# -gt 0 ] || app_fail "--pin needs NAME=VERSION" "" ""; PINS+=("$1") ;;
    --pin=*)    PINS+=("${1#*=}") ;;
    --refresh)  REFRESH=1 ;;
    --acquire-base) ACQUIRE_BASE_ONLY=1 ;;
    --dry-run)  DRY_RUN=1 ;;
    --native)   RUN_MODE="native" ;;
    --runner)   RUN_MODE="runner" ;;
    --help|-h)  usage; exit 0 ;;
    *) app_fail "Unknown option: $1" "" "Run with --help." ;;
  esac
  shift
done

[[ "$TARGET" =~ ^[a-z0-9][a-z0-9._-]*$ ]] || app_fail "Invalid --target '${TARGET}'" "" ""
for pin in ${PINS[@]+"${PINS[@]}"}; do
  [[ "$pin" =~ ^[a-z0-9][a-z0-9+.-]+=[0-9][A-Za-z0-9.+:~-]*$ ]] || app_fail \
    "Invalid --pin '${pin}'" "Expected NAME=VERSION." ""
done

BASE_CONF="${BASE_IMAGE_DIR}/${TARGET}.conf"
appliance_load_base "$BASE_CONF"

appliance_ws_init
APPLIANCE_ROOT="$APPLIANCE_WS_ROOT"
CACHE_DIR="$APPLIANCE_WS_CACHE"
deps_set_roots "$APPLIANCE_ROOT"

# ── This acquisition's own workspace (D3.6.4) ──────────────────
# Acquisition mounts the pinned base image and resolves packages inside it.
# It used to do so in a fixed acquire/<target>, which two acquisitions could
# share. It takes the ACQUIRE lock rather than the build lock: what it
# mutates is the dependency store, and a build that is reading that store
# must not find it half-rewritten.
RUN_DIR=""
WORK_DIR=""
ACQUIRE_DISPOSED=0
acquire_finish_run() {
  [ "$ACQUIRE_DISPOSED" -eq 1 ] && return 0
  ACQUIRE_DISPOSED=1
  [ -n "$RUN_DIR" ] || return 0
  appliance_ws_rm_run "$RUN_DIR" || app_warn "Could not remove ${RUN_DIR}"
  return 0
}
appliance_add_cleanup_hook acquire_finish_run

acquire_begin_run() {
  if [ "${NG_APPLIANCE_IN_RUNNER:-0}" = "1" ]; then
    RUN_DIR="${NG_APPLIANCE_RUN_DIR:-}"
    [ -n "$RUN_DIR" ] && [ -d "$RUN_DIR" ] || app_fail \
      "This runner was started without the workspace its acquisition must use" \
      "The workspace is created on the host, under the acquire lock." \
      "Run it through its own entry point."
  else
    appliance_ws_lock "acquire-${TARGET}" "Acquiring ${TARGET} dependencies"
    appliance_ws_reap_stale_runs
    RUN_DIR="$(appliance_ws_new_run acquire "$TARGET")"
  fi
  WORK_DIR="${RUN_DIR}/work"
  mkdir -p "$WORK_DIR"
}

LOCK_FILE="$(deps_lock_path "$SCRIPT_DIR" "$TARGET")"
BASE_MANIFEST_FILE="$(deps_base_manifest_path "$SCRIPT_DIR" "$TARGET")"
FINAL_MANIFEST_FILE="$(deps_final_manifest_path "$SCRIPT_DIR" "$TARGET")"

# ── The transaction this Appliance asks for ────────────────────
# The single source of truth for "which packages does a NodeGarden Appliance
# explicitly request", in the two stages the image builder installs them in.
# Both stages are frozen together because they share one dependency closure;
# they are kept separate because the builder's own semantics are two apt
# transactions, and a lock that models one would be a lock for a build that
# does not exist.
deps_request_stages

# ── The privileged-container runner ────────────────────────────
dispatch_to_runner() {
  command -v docker >/dev/null 2>&1 || app_fail \
    "Dependency acquisition needs root, and Docker is not available to run it in a container instead" \
    "It mounts the pinned base image and resolves packages inside it." \
    "Either install Docker, or re-run as root:
      sudo ${SCRIPT_PATH} $*"
  docker info >/dev/null 2>&1 || app_fail \
    "The Docker daemon is not responding, so the container runner cannot start" "" ""

  # Acquisition resolves packages against the live network, so it is the one
  # path where a freshly built runner would look harmless. It is not: the
  # lock this writes is supposed to describe a transaction performed by a
  # known toolchain, and a toolchain assembled moments earlier is not one.
  local runner_handle
  runner_handle="$(appliance_builder_prepare)" || exit 1

  # The acquire profile: no VFAT, because only the ext4 root of the pinned
  # base image is ever mounted here, and no network namespace, because this
  # is the one path that resolves packages against the live network.
  app_step "Builder host contract"
  appliance_host_preflight acquire "$runner_handle"

  mkdir -p "$APPLIANCE_ROOT"
  local -a args=("--target=${TARGET}" --native)
  [ "$REFRESH" -eq 1 ] && args+=(--refresh)
  [ "$DRY_RUN" -eq 1 ] && args+=(--dry-run)
  local pin
  for pin in ${PINS[@]+"${PINS[@]}"}; do args+=("--pin=${pin}"); done

  # The repository is mounted READ-WRITE here, unlike the image builder: the
  # lock is this tool's output and it belongs in Git. Nothing else is.
  appliance_binfmt_prepare_runner_args
  appliance_install_traps
  acquire_begin_run
  exec docker run --rm --privileged --pull=never \
    -v "${REPO_ROOT}:${REPO_ROOT}" \
    -v "${APPLIANCE_ROOT}:${APPLIANCE_ROOT}" \
    "${APPLIANCE_BINFMT_RUNNER_ARGS[@]+"${APPLIANCE_BINFMT_RUNNER_ARGS[@]}"}" \
    -e NG_APPLIANCE_IN_RUNNER=1 \
    -e "NG_APPLIANCE_RUN_DIR=${RUN_DIR}" \
    -e "NODEGARDEN_APPLIANCE_DIR=${APPLIANCE_ROOT}" \
    -e "NG_OUTPUT_UID=$(id -u)" -e "NG_OUTPUT_GID=$(id -g)" \
    -w "$REPO_ROOT" "$runner_handle" "$SCRIPT_PATH" "${args[@]}"
}

# ── Stages ─────────────────────────────────────────────────────

# ── THE base-image acquisition mechanism ───────────────────────
# The only place in this repository that fetches Raspberry Pi OS. The image
# builder used to have a second copy and reached it whenever its cache was
# missing or failed the pin, which made a release build capable of acquiring
# its own frozen input from the network. That copy is gone; this is what its
# error message now names.
#
#   temporary sibling → download → verify the exact pin → atomic publish
#   → read-only object
#
# A partial or wrong download never becomes the cache entry: nothing is
# visible under the entry's name until the rename, and the rename happens
# only after the bytes on disk hash to the pin.
#
# An existing entry that fails the pin is quarantined HERE, under a name that
# says what it is, because replacing persistent content is acquisition's job.
acq_publish_base() {
  UPSTREAM_CACHED="${CACHE_DIR}/${BASE_IMAGE_FILE}"
  mkdir -p "$CACHE_DIR"

  if [ -f "$UPSTREAM_CACHED" ]; then
    local present; present="$(sha256sum "$UPSTREAM_CACHED" | cut -d' ' -f1)"
    if [ "$present" = "$BASE_SHA256" ]; then
      app_ok "Already cached and matching the pin"
      app_dim "  ${UPSTREAM_CACHED}"
      return 0
    fi
    local quarantine
    quarantine="${UPSTREAM_CACHED}.corrupt-$(date -u +%Y%m%dT%H%M%SZ)"
    mv "$UPSTREAM_CACHED" "$quarantine"
    app_warn "Cached base image FAILED the pin — quarantined as $(basename "$quarantine")"
    app_warn "  it hashes to ${present}"
  fi

  app_info "Downloading ${BASE_IMAGE_FILE}"
  app_dim "  ${BASE_URL}"
  local tmp="${CACHE_DIR}/.download.$$.tmp"
  appliance_track_tmpfile "$tmp"
  curl -fL --retry 3 --retry-delay 2 --connect-timeout 30 --progress-bar \
    -o "$tmp" "$BASE_URL" || app_fail \
    "Could not download the pinned base image" \
    "This tool will not substitute another image for the one it is pinned to." \
    "Check network access to ${BASE_URL} and re-run."

  local actual; actual="$(sha256sum "$tmp" | cut -d' ' -f1)"
  [ "$actual" = "$BASE_SHA256" ] || {
    rm -f "$tmp"
    app_fail \
      "The downloaded base image does not match the pinned SHA256" \
      "Expected: ${BASE_SHA256}
  Actual:   ${actual}
  Nothing was published to the cache. Upstream may have republished the
  artifact, or the transfer was tampered with." \
      "Re-verify the official checksum at ${BASE_URL}.sha256 and update
  scripts/appliance/base-images/${BASE_TARGET}.conf deliberately."
  }

  mv "$tmp" "$UPSTREAM_CACHED"
  chmod 0444 "$UPSTREAM_CACHED" 2>/dev/null || true
  app_ok "Published and verified against the pin"
  app_dim "  ${UPSTREAM_CACHED}"
}

acq_verify_base() {
  app_step "Pinned base image"
  acq_publish_base
  local actual; actual="$(sha256sum "$UPSTREAM_CACHED" | cut -d' ' -f1)"
  [ "$actual" = "$BASE_SHA256" ] || app_fail \
    "The cached base image does not match the pin" \
    "Expected: ${BASE_SHA256}
  Actual:   ${actual}" \
    "Re-acquire it: ${SCRIPT_PATH} --acquire-base"
  app_ok "Compressed SHA256 matches the pin"

  app_step "Base workspace"
  BASE_IMG="${WORK_DIR}/base.img"
  ROOT_MNT="${WORK_DIR}/mnt"
  mkdir -p "$ROOT_MNT"
  app_info "Decompressing the pinned image"
  xz --decompress --stdout "$UPSTREAM_CACHED" > "$BASE_IMG" || app_fail \
    "Could not decompress the pinned base image" "" ""
  # Hashed BEFORE anything is grown or mounted: this is the identity the
  # lock binds to, and it has to be the pristine image's, not a workspace's.
  BASE_DECOMPRESSED_SHA256="$(sha256sum "$BASE_IMG" | cut -d' ' -f1)"
  app_ok "Decompressed SHA256: ${BASE_DECOMPRESSED_SHA256}"
}

# Raspberry Pi OS Lite ships a root filesystem with a few hundred megabytes
# free — less than the transaction being resolved actually installs. The
# image builder grows its working copy before installing for the same reason;
# acquisition has to do it too, or it would resolve a transaction it cannot
# carry out and record a final package state that was never reached.
#
# This grows a DISPOSABLE COPY. The cached upstream object is untouched, and
# the identity above was taken before this ran.
ACQ_EXPAND_MB=2048

acq_expand_base() {
  app_step "Acquisition workspace capacity"
  truncate -s "+${ACQ_EXPAND_MB}M" "$BASE_IMG"
  appliance_loop_attach "$BASE_IMG" "$WORK_DIR"
  local part num=""
  while read -r part; do
    [ -n "$part" ] || continue
    case "$(blkid -o value -s TYPE "$part" 2>/dev/null || true)" in
      ext2|ext3|ext4) num="${part##*p}" ;;
    esac
  done < <(lsblk -nlpo NAME "$LOOP_DEV" | tail -n +2)
  [ -n "$num" ] || app_fail "No ext root partition in the pinned base image" "" ""
  echo ',+' | sfdisk --quiet --no-reread --force -N "$num" "$LOOP_DEV" >/dev/null || app_fail \
    "Could not extend the acquisition workspace root partition" "" ""
  appliance_loop_detach "$LOOP_DEV"
  appliance_loop_attach "$BASE_IMG" "$WORK_DIR"
  local rootpart="${LOOP_DEV}p${num}"
  e2fsck -f -p "$rootpart" >/dev/null 2>&1 || [ "$?" -le 1 ] || app_fail \
    "e2fsck failed on the acquisition workspace" "" ""
  resize2fs "$rootpart" >/dev/null 2>&1 || app_fail \
    "Could not resize the acquisition workspace root filesystem" "" ""
  appliance_loop_detach "$LOOP_DEV"; LOOP_DEV=""
  app_ok "Workspace root filesystem grown by ${ACQ_EXPAND_MB} MB for the transaction"
}

acq_mount_base() {
  appliance_loop_attach "$BASE_IMG" "$WORK_DIR"
  local part ROOT_PART=""
  while read -r part; do
    [ -n "$part" ] || continue
    case "$(blkid -o value -s TYPE "$part" 2>/dev/null || true)" in
      ext2|ext3|ext4) ROOT_PART="$part"; break ;;
    esac
  done < <(lsblk -nlpo NAME "$LOOP_DEV" | tail -n +2)
  [ -n "$ROOT_PART" ] || app_fail "No ext root partition in the pinned base image" "" ""
  appliance_mount "$ROOT_PART" "$ROOT_MNT"
  appliance_mount none "${ROOT_MNT}/proc" -t proc
  appliance_mount none "${ROOT_MNT}/sys"  -t sysfs
  appliance_mount /dev "${ROOT_MNT}/dev"  --bind
  appliance_mount none "${ROOT_MNT}/dev/pts" -t devpts
  # Downloads land OUTSIDE the image: the base rootfs has no room for them,
  # and nothing that is about to be hashed should live inside a filesystem
  # this tool is also modifying.
  ARCHIVES_DIR="${WORK_DIR}/archives"
  mkdir -p "$ARCHIVES_DIR"
  appliance_mount "$ARCHIVES_DIR" "${ROOT_MNT}/var/cache/apt/archives" --bind
  printf 'nameserver 1.1.1.1\nnameserver 9.9.9.9\n' > "${ROOT_MNT}/etc/resolv.conf"
  cat > "${ROOT_MNT}/usr/sbin/policy-rc.d" <<'POLICY'
#!/bin/sh
exit 101
POLICY
  chmod +x "${ROOT_MNT}/usr/sbin/policy-rc.d"
  app_ok "Base image mounted at ${ROOT_MNT}"
}

# The same gate the image builder runs, for the same reason: packages are
# resolved by the image's OWN ARM64 apt, so a handler that is registered but
# not functional has to fail here rather than three stages later. Same helper
# too — the host-substrate rules are not restated here, they are imported,
# so acquisition can never end up with a laxer answer than the build.
#
# There is no non-F path here either. Acquisition used to stage the named
# interpreter into the workspace copy when the handler lacked F; that stages
# the runner's own qemu-user-static, which is a different emulator than the
# one the host was set up with, and a dependency closure resolved through an
# unrecorded emulator is not a closure anyone can vouch for.
acq_arm64_gate() {
  app_step "ARM64 execution gate"
  appliance_binfmt_require_verified_host
  app_ok "binfmt handler '${BINFMT_ENTRY}' verified: flags ${BINFMT_FLAGS}, registered this boot"
  app_dim "  qemu-aarch64 ${BINFMT_QEMU_SHA256}"
  local arch
  arch="$(acq_chroot /usr/bin/dpkg --print-architecture 2>/dev/null || true)"
  [ "$arch" = "${BASE_ARCH}" ] || app_fail \
    "ARM64 execution through the chroot does not work" \
    "Ran 'dpkg --print-architecture' inside the pinned image and got '${arch:-nothing}' instead of '${BASE_ARCH}'." \
    "Re-prepare the host and re-run:
      ./scripts/appliance/setup-builder-host.sh --replace-arm64"
  app_ok "ARM64 userspace executes inside the pinned image (dpkg → ${arch})"
}

acq_chroot() {
  chroot "$ROOT_MNT" /usr/bin/env -i \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    HOME=/root LC_ALL=C DEBIAN_FRONTEND=noninteractive "$@"
}

acq_record_base_state() {
  app_step "Base package state"
  BASE_ARCH_DPKG="$(acq_chroot /usr/bin/dpkg --print-architecture)"
  [ "$BASE_ARCH_DPKG" = "$BASE_ARCH" ] || app_fail \
    "The base image reports dpkg architecture '${BASE_ARCH_DPKG}', not '${BASE_ARCH}'" "" ""
  BASE_CODENAME_IMG="$(sed -n 's/^VERSION_CODENAME=//p' "${ROOT_MNT}/etc/os-release" | tr -d '"')"
  [ "$BASE_CODENAME_IMG" = "$BASE_DEBIAN_CODENAME" ] || app_fail \
    "The base image is '${BASE_CODENAME_IMG}', not '${BASE_DEBIAN_CODENAME}'" "" ""

  BASE_MANIFEST="${WORK_DIR}/base-packages.txt"
  deps_dpkg_manifest acq_chroot > "$BASE_MANIFEST"
  BASE_PACKAGE_COUNT="$(wc -l < "$BASE_MANIFEST")"
  BASE_STATE_SHA256="$(sha256sum "$BASE_MANIFEST" | cut -d' ' -f1)"
  app_ok "${BASE_PACKAGE_COUNT} packages already installed by the pin"
  app_ok "Base package-state SHA256: ${BASE_STATE_SHA256}"
}

acq_install_reviewed_key() {
  app_step "Repository trust"
  local src="${SCRIPT_DIR}/deps/keys/${DEPS_DOCKER_KEY_FILE}"
  [ -r "$src" ] || app_fail \
    "The reviewed Docker signing key is missing: ${src}" \
    "D3.6.1 removed the live key fetch from the build path. The key is a reviewed input, not something downloaded during a build." ""
  DOCKER_KEY_SHA256="$(sha256sum "$src" | cut -d' ' -f1)"
  [ "$DOCKER_KEY_SHA256" = "$DEPS_DOCKER_KEY_SHA256" ] || app_fail \
    "The reviewed Docker signing key does not match its recorded SHA256" \
    "Expected: ${DEPS_DOCKER_KEY_SHA256}
  Actual:   ${DOCKER_KEY_SHA256}" \
    "A changed key is a deliberate review, not an edit. Update DEPS_DOCKER_KEY_SHA256 in scripts/appliance/deps/lib.sh only after checking the fingerprint."

  DOCKER_KEY_FPR="$(deps_key_fingerprint "$src")"
  [ "$DOCKER_KEY_FPR" = "$DEPS_DOCKER_KEY_FINGERPRINT" ] || app_fail \
    "The Docker signing key's fingerprint is not the reviewed one" \
    "Expected: ${DEPS_DOCKER_KEY_FINGERPRINT}
  Actual:   ${DOCKER_KEY_FPR}" ""
  app_ok "Docker key ${DOCKER_KEY_FPR} (reviewed, from this repository)"

  acq_chroot /bin/mkdir -p /etc/apt/keyrings
  install -m 0644 "$src" "${ROOT_MNT}${DEPS_DOCKER_KEYRING_PATH}"

  cat > "${ROOT_MNT}/etc/apt/sources.list.d/docker.list" <<EOF
# Docker Engine for the NodeGarden Appliance. Added by dependency acquisition.
deb [arch=${BASE_ARCH} signed-by=${DEPS_DOCKER_KEYRING_PATH}] ${DEPS_DOCKER_URI} ${BASE_DEBIAN_CODENAME} stable
EOF

  # The Debian and Raspberry Pi keyrings are not fetched at all: they are
  # already inside the SHA256-pinned base image, so their identity is fixed
  # by the same pin that fixes everything else. Recorded, not acquired.
  local kr
  for kr in "${DEPS_DEBIAN_KEYRING_PATH}" "${DEPS_RASPI_KEYRING_PATH}"; do
    [ -r "${ROOT_MNT}${kr}" ] || app_fail \
      "The pinned base image has no ${kr}" \
      "Its repositories would then be unauthenticated." ""
  done
  DEBIAN_KEYRING_SHA256="$(sha256sum "${ROOT_MNT}${DEPS_DEBIAN_KEYRING_PATH}" | cut -d' ' -f1)"
  RASPI_KEYRING_SHA256="$(sha256sum "${ROOT_MNT}${DEPS_RASPI_KEYRING_PATH}" | cut -d' ' -f1)"
  app_ok "Debian keyring (in the pinned base): ${DEBIAN_KEYRING_SHA256}"
  app_ok "Raspberry Pi keyring (in the pinned base): ${RASPI_KEYRING_SHA256}"
}

acq_update() {
  app_step "Signed repository metadata"
  # APT validates every Release signature against the keyrings above. This is
  # the trust step: everything downloaded afterwards is authorized by
  # metadata that was verified here, not by a hash somebody computed after
  # the fact over whatever arrived.
  acq_chroot /usr/bin/apt-get update -o Acquire::Retries=3 2>&1 | sed 's/^/    /' || app_fail \
    "apt-get update failed inside the pinned base image" \
    "Dependency acquisition cannot proceed without validated repository metadata." ""

  # A repository APT could not authenticate must never reach the lock.
  local unauth
  unauth="$(acq_chroot /usr/bin/apt-get update --print-uris 2>&1 | grep -i 'NO_PUBKEY\|not signed\|InRelease.*expired' || true)"
  [ -z "$unauth" ] || app_fail \
    "APT reported unauthenticated repository metadata" "$unauth" ""
  app_ok "All repository metadata validated by APT against its keyrings"
}

acq_resolve() {
  app_step "Transaction resolution"
  local -a pinned_args=()
  local stage names name

  # Reproduce the existing closure unless a refresh was explicitly asked for.
  # This is the difference between "re-acquire the bytes I already reviewed"
  # and "propose a dependency update".
  DEPS_PIN_SOURCE="none"
  if [ "${#PINS[@]}" -gt 0 ]; then
    DEPS_PIN_SOURCE="command-line"
  elif [ "$REFRESH" -eq 0 ] && [ -r "$LOCK_FILE" ]; then
    DEPS_PIN_SOURCE="existing-lock"
    mapfile -t PINS < <(deps_lock_pins "$LOCK_FILE")
    app_info "Reproducing the existing lock's ${#PINS[@]} package versions (use --refresh to resolve freely)"
  fi

  local -A pin_of=()
  local pin
  for pin in ${PINS[@]+"${PINS[@]}"}; do pin_of["${pin%%=*}"]="${pin#*=}"; done
  [ "${#PINS[@]}" -eq 0 ] || app_ok "Version pins in effect: ${#PINS[@]} (${DEPS_PIN_SOURCE})"

  RESOLVED_SIM="${WORK_DIR}/resolution.txt"
  : > "$RESOLVED_SIM"

  # Resolve the two request stages exactly as the builder installs them: one
  # apt transaction each, the second seeing the first's results. Simulating a
  # single merged transaction would resolve a build that does not exist.
  # Which requested packages the base already satisfies is worked out by the
  # lock assembler from the base manifest, not guessed at here.
  for stage in "${DEPS_REQUEST_ORDER[@]}"; do
    names="${DEPS_REQUEST_PACKAGES[$stage]}"
    pinned_args=()
    for name in $names; do
      if [ -n "${pin_of[$name]:-}" ]; then
        pinned_args+=("${name}=${pin_of[$name]}")
      else
        pinned_args+=("$name")
      fi
    done
    app_info "Stage ${stage}: ${names}"
    acq_chroot /usr/bin/apt-get install -s -y --no-install-recommends \
      "${pinned_args[@]}" >> "$RESOLVED_SIM" 2>&1 || {
        sed 's/^/    /' "$RESOLVED_SIM" >&2
        app_fail "APT could not resolve stage ${stage}" \
          "The requested packages, at the requested versions, have no solution against this exact base image." \
          "If a pinned version has left the repository, re-run with --refresh and review the proposed change."
      }
    # Simulation does not change the chroot, so the second stage must be
    # resolved against the first stage's outcome. Apply stage 1 for real.
    acq_chroot /usr/bin/apt-get install -y --no-install-recommends \
      -o Debug::NoLocking=0 "${pinned_args[@]}" >> "${WORK_DIR}/install.log" 2>&1 || {
        tail -40 "${WORK_DIR}/install.log" >&2
        app_fail "APT could not install stage ${stage} during acquisition" "" ""
      }
  done

  grep -E '^(Inst|Remv)' "$RESOLVED_SIM" > "${WORK_DIR}/plan.txt" || true
  app_ok "$(grep -c '^Inst' "${WORK_DIR}/plan.txt" || true) package objects, $(grep -c '^Remv' "${WORK_DIR}/plan.txt" || true) removal(s)"
}

acq_collect_objects() {
  app_step "Package objects"
  # Every .deb the transaction needed is now in the bind-mounted archives
  # directory, checked by APT against the signed index on the way in. It is
  # re-hashed here independently: APT's verification and this repository's
  # record are two separate claims and both have to hold.
  DEB_COUNT="$(appliance_count_matches "$ARCHIVES_DIR" -maxdepth 1 -name '*.deb')"
  [ "$DEB_COUNT" -gt 0 ] || app_fail \
    "The transaction downloaded no package objects" \
    "Either everything was already installed, or the archives bind mount is wrong." ""
  app_ok "${DEB_COUNT} .deb objects downloaded"
}

acq_write_lock() {
  app_step "Dependency lock"
  deps_build_lock "$SCRIPT_DIR"
}

main() {
  # ── Base image only ──────────────────────────────────────────
  # Deliberately BEFORE everything else: acquiring the base image needs no
  # root, no Docker, no privileged runner and no ARM64 emulation. It fetches
  # bytes and checks a hash. Making an operator prepare a release host in
  # order to satisfy a build's "your cache is missing" message would be a
  # remediation nobody can perform on the machine that reported it.
  if [ "$ACQUIRE_BASE_ONLY" -eq 1 ]; then
    echo
    echo "NodeGarden Appliance base-image acquisition"
    echo "  target:   ${TARGET}"
    echo "  upstream: ${BASE_OS_NAME} ${BASE_OS_RELEASE} (${BASE_ARCH})"
    echo "  pin:      ${BASE_SHA256}"
    # The traps this path's own temporary file depends on. Interrupting a
    # 500 MB download must not leave a partial .download.<pid>.tmp behind —
    # it could never be mistaken for the cache entry, but litter in a
    # directory this repository calls immutable is still litter.
    appliance_install_traps
    app_step "Pinned base image"
    acq_publish_base
    echo
    app_info "The image builder consumes this object and never fetches one."
    echo
    exit 0
  fi

  echo
  echo "NodeGarden Appliance dependency acquisition"
  echo "  target:   ${TARGET}"
  echo "  upstream: ${BASE_OS_NAME} ${BASE_OS_RELEASE} (Debian ${BASE_DEBIAN_VERSION}/${BASE_DEBIAN_CODENAME}, ${BASE_ARCH})"
  echo "  lock:     ${LOCK_FILE}"
  echo "  objects:  ${DEPS_OBJECT_DIR}"
  echo "  mode:     $([ "$REFRESH" -eq 1 ] && echo 'REFRESH — resolving freely against current repositories' || echo 'reproduce the existing lock')"
  echo

  if [ "$DRY_RUN" -eq 1 ]; then
    app_info "Would resolve, download and freeze the target APT transaction."
    app_info "Nothing has been fetched."
    exit 0
  fi

  if [ "$RUN_MODE" = "runner" ] || { [ "$RUN_MODE" = "auto" ] && [ "$(id -u)" -ne 0 ]; }; then
    dispatch_to_runner "$@"
  fi
  [ "$(id -u)" -eq 0 ] || app_fail "Dependency acquisition must run as root" "" \
    "Drop --native to use the privileged-container runner."

  appliance_install_traps
  acquire_begin_run
  acq_verify_base
  acq_expand_base
  acq_mount_base
  acq_arm64_gate
  acq_record_base_state
  acq_install_reviewed_key
  acq_update
  acq_resolve
  acq_collect_objects
  acq_write_lock

  # The lock belongs to whoever invoked this, not to the runner's root.
  if [ -n "${NG_OUTPUT_UID:-}" ] && [ -n "${NG_OUTPUT_GID:-}" ]; then
    chown -- "${NG_OUTPUT_UID}:${NG_OUTPUT_GID}" \
      "$LOCK_FILE" "$BASE_MANIFEST_FILE" "$FINAL_MANIFEST_FILE" 2>/dev/null || true
  fi

  app_step "Done"
  app_ok "Lock:           ${LOCK_FILE}"
  app_ok "Base manifest:  ${BASE_MANIFEST_FILE}"
  app_ok "Final manifest: ${FINAL_MANIFEST_FILE}"
  app_ok "Object store:   ${DEPS_OBJECT_DIR}"
  echo
  app_info "Review the lock, then build with it. The build will refuse to run"
  app_info "if the objects, the base image or the final package state disagree."
  echo
}

main "$@"
