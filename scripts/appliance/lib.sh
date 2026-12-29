#!/usr/bin/env bash
#
# lib.sh — the facts and the safety rules the NodeGarden Appliance image
# builder agrees on.
#
# This builder is the highest-risk tooling in the repository: it runs as root
# and it drives losetup, mount, sfdisk and resize2fs. Everything that keeps
# it from touching the developer's own disks lives here, in one place, so
# that a stage script cannot accidentally invent a weaker rule.
#
# Sourced, never executed.

# ── Repository / builder location ──────────────────────────────
APPLIANCE_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC2034  # read by the scripts that source this file
APPLIANCE_DIR="${APPLIANCE_LIB_DIR}"
# shellcheck disable=SC2034  # read by build-appliance-image.sh and qualify-appliance-image.sh
REPO_ROOT="$(cd "${APPLIANCE_LIB_DIR}/../.." && pwd)"
# shellcheck disable=SC2034
BASE_IMAGE_DIR="${APPLIANCE_LIB_DIR}/base-images"
# D3.6.2D — the build-evidence toolchain model. Read by the entry points that
# capture what they verified, and by stages.sh when it writes the sidecar.
# shellcheck disable=SC2034  # read by the scripts that source this file
APPLIANCE_EVIDENCE_PY="${APPLIANCE_LIB_DIR}/builder/evidence.py"
# D3.6.3 — the canonical input-manifest model. Read by the admission stage,
# which freezes one manifest per invocation BEFORE anything is mutated, and by
# the qualifier, which holds an artifact set to it.
# shellcheck disable=SC2034  # read by the scripts that source this file
APPLIANCE_MANIFEST_PY="${APPLIANCE_LIB_DIR}/builder/manifest.py"

# ── Output helpers ─────────────────────────────────────────────
# Same visual language as scripts/release/, so a developer moving between the
# release factory and the image builder reads the same output.
A_OK="\033[0;32m"; A_WARN="\033[0;33m"; A_ERR="\033[0;31m"; A_DIM="\033[0;90m"; A_OFF="\033[0m"
app_info() { echo "  $*"; }
app_step() { echo; echo "── $*"; }
app_ok()   { echo -e "  ${A_OK}✓${A_OFF} $*"; }
app_warn() { echo -e "  ${A_WARN}!${A_OFF} $*" >&2; }
app_dim()  { echo -e "  ${A_DIM}$*${A_OFF}"; }

# A builder failure is a developer-facing event: say what happened, why it
# matters, and what to do. Never a bare `set -e` abort halfway through a
# mounted image.
app_fail() {
  local what="$1" why="${2:-}" fix="${3:-}"
  echo >&2
  echo -e "${A_ERR}✗ ${what}${A_OFF}" >&2
  [ -n "$why" ] && { echo >&2; echo "  ${why}" >&2; }
  [ -n "$fix" ] && { echo >&2; echo "  ${fix}" >&2; }
  echo >&2
  exit 1
}

# ── Base-image definition ──────────────────────────────────────
# Read with an explicit allow-list rather than `source`. A definition file is
# data: it must not be able to run a command just because it is on disk.
APPLIANCE_BASE_KEYS=(
  TARGET OS_NAME OS_VARIANT OS_RELEASE OS_RELEASE_DIR
  DEBIAN_VERSION DEBIAN_CODENAME ARCH
  IMAGE_FILE URL SHA256 SIZE_BYTES PIGEN_REF PIGEN_STAGE
)

# Keys without which the builder cannot safely proceed at all.
APPLIANCE_BASE_REQUIRED=(TARGET OS_NAME DEBIAN_VERSION DEBIAN_CODENAME ARCH IMAGE_FILE URL SHA256)

appliance_base_key_allowed() {
  local key="$1" known
  for known in "${APPLIANCE_BASE_KEYS[@]}"; do
    [ "$key" = "$known" ] && return 0
  done
  return 1
}

# Populates BASE_<KEY> variables. Fails closed on an unknown key, a malformed
# line, a missing required key, or a SHA256 that is not a SHA256 — a typo in
# the pin must not become a build that quietly verifies nothing.
appliance_load_base() {
  local file="$1" line key value lineno=0 required
  [ -r "$file" ] || app_fail \
    "Base-image definition not readable: ${file}" \
    "The builder has no other record of which upstream image an Appliance is built from." \
    "Check scripts/appliance/base-images/ for the target you asked for."

  local known
  for known in "${APPLIANCE_BASE_KEYS[@]}"; do unset "BASE_${known}"; done

  while IFS= read -r line || [ -n "$line" ]; do
    lineno=$((lineno + 1))
    line="${line%%$'\r'}"
    case "$line" in
      ''|'#'*) continue ;;
    esac
    if [[ ! "$line" =~ ^([A-Z][A-Z0-9_]*)=(.*)$ ]]; then
      app_fail "Malformed base-image definition at ${file}:${lineno}" \
        "Expected KEY=VALUE. Read: ${line}" \
        "Fix the definition file."
    fi
    key="${BASH_REMATCH[1]}"
    value="${BASH_REMATCH[2]}"
    appliance_base_key_allowed "$key" || app_fail \
      "Unknown key '${key}' in base-image definition (${file}:${lineno})" \
      "Unknown keys are refused rather than ignored, so a misspelled SHA256= cannot silently disable the pin." \
      "Remove it, or add it to APPLIANCE_BASE_KEYS in scripts/appliance/lib.sh."
    printf -v "BASE_${key}" '%s' "$value"
  done < "$file"

  for required in "${APPLIANCE_BASE_REQUIRED[@]}"; do
    local -n ref="BASE_${required}"
    [ -n "${ref:-}" ] || app_fail \
      "Base-image definition is missing ${required} (${file})" \
      "The builder refuses to guess any part of the upstream identity." \
      "Add ${required}= to the definition."
  done

  [[ "${BASE_SHA256}" =~ ^[0-9a-f]{64}$ ]] || app_fail \
    "SHA256 in ${file} is not a 64-character lowercase hex digest" \
    "Read: '${BASE_SHA256}'. A pin that cannot be a digest would verify nothing." \
    "Copy the digest from the artifact's official .sha256 sidecar."

  case "${BASE_URL}" in
    https://*) ;;
    *) app_fail "Base image URL is not https (${BASE_URL})" \
         "The upstream artifact is fetched over the public Internet; plain http gives an attacker the first move even though the checksum still gates trust." \
         "Use the official https:// download URL." ;;
  esac
}

# ── Builder root ───────────────────────────────────────────────
# Everything the Appliance factory keeps on disk hangs off this one
# directory. What lives under it, and who is allowed to delete each thing,
# is D3.6.4's subject and is defined in workspace.sh — one lifecycle class
# per object, and no object without one.
#
# Default is outside the repository entirely (multi-gigabyte build products
# are not the repository's business, and /tmp is not durable enough for a
# build that takes many minutes).
appliance_root_dir() {
  printf '%s\n' "${NODEGARDEN_APPLIANCE_DIR:-${HOME}/.cache/nodegarden/appliance}"
}

# ── Resource registry + cleanup ────────────────────────────────
# Only what THIS invocation created is ever released. There is deliberately
# no `losetup -D`, no `umount -a` and no `killall` anywhere in this builder:
# broad cleanup on a developer machine is how an unrelated mounted volume
# gets torn out from under somebody's editor.
APPLIANCE_MOUNTS=()
APPLIANCE_LOOPS=()
APPLIANCE_TMPFILES=()
APPLIANCE_CLEANUP_DONE=0
# D3.6.4 — what an entry point wants released that is not a mount, a loop or
# a temporary file: this invocation's run scratch, its artifact staging
# directory. Registered by name, called last, after the kernel resources are
# free, because a directory must not be unlinked while a loop device is still
# writing into a file inside it.
APPLIANCE_CLEANUP_HOOKS=()
appliance_add_cleanup_hook() { APPLIANCE_CLEANUP_HOOKS+=("$1"); }

appliance_track_mount()   { APPLIANCE_MOUNTS+=("$1"); }
appliance_track_loop()    { APPLIANCE_LOOPS+=("$1"); }
appliance_track_tmpfile() { APPLIANCE_TMPFILES+=("$1"); }

appliance_untrack_mount() {
  local target="$1" kept=() m
  for m in ${APPLIANCE_MOUNTS+"${APPLIANCE_MOUNTS[@]}"}; do
    [ "$m" = "$target" ] || kept+=("$m")
  done
  APPLIANCE_MOUNTS=(${kept+"${kept[@]}"})
}

appliance_unmount() {
  local target="$1" attempt
  findmnt -n -o TARGET --mountpoint "$target" >/dev/null 2>&1 || return 0
  for attempt in 1 2 3 4 5; do
    if umount "$target" 2>/dev/null; then return 0; fi
    sleep 1
  done
  # Still busy after five tries: report it rather than reaching for `-l` and
  # calling a half-released mount a success.
  app_warn "Could not unmount ${target}"
  return 1
}

# Runs on success, failure, SIGINT and SIGTERM. Idempotent: an interrupted
# build that is interrupted again must not double-detach a loop device that
# some other process has since been given.
appliance_cleanup() {
  local rc=$?
  [ "$APPLIANCE_CLEANUP_DONE" -eq 1 ] && return $rc
  APPLIANCE_CLEANUP_DONE=1
  set +e

  local i m lo f
  # Reverse order: bind mounts inside the rootfs before the rootfs itself.
  for (( i=${#APPLIANCE_MOUNTS[@]}-1 ; i>=0 ; i-- )); do
    m="${APPLIANCE_MOUNTS[i]}"
    appliance_unmount "$m"
  done
  APPLIANCE_MOUNTS=()

  for (( i=${#APPLIANCE_LOOPS[@]}-1 ; i>=0 ; i-- )); do
    lo="${APPLIANCE_LOOPS[i]}"
    if [ -b "$lo" ] && losetup "$lo" >/dev/null 2>&1; then
      losetup -d "$lo" 2>/dev/null || app_warn "Could not detach ${lo}"
    fi
  done
  APPLIANCE_LOOPS=()

  for f in ${APPLIANCE_TMPFILES+"${APPLIANCE_TMPFILES[@]}"}; do
    [ -n "$f" ] && rm -f "$f" 2>/dev/null
  done
  APPLIANCE_TMPFILES=()

  local hook
  for hook in ${APPLIANCE_CLEANUP_HOOKS+"${APPLIANCE_CLEANUP_HOOKS[@]}"}; do
    [ -n "$hook" ] && "$hook" "$rc"
  done
  APPLIANCE_CLEANUP_HOOKS=()

  return $rc
}

appliance_install_traps() {
  trap 'appliance_cleanup; exit 130' INT
  trap 'appliance_cleanup; exit 143' TERM
  trap 'appliance_cleanup' EXIT
}

# ── Disk safety contract ───────────────────────────────────────
# The builder may mutate exactly two kinds of thing: a regular file it
# created inside its own workspace, and a loop device it attached to such a
# file. Everything below exists to make that mechanically checkable rather
# than a comment somebody trusts.

# A path that names real host storage is refused by name, before anything
# else is considered. This is belt-and-braces: the workspace check below is
# the real guarantee. But if a bug ever produced "/dev/sda" where an image
# path belonged, it must die here.
appliance_reject_physical_device() {
  local path="$1"
  case "$path" in
    /dev/sd*|/dev/nvme*|/dev/mmcblk*|/dev/vd*|/dev/hd*|/dev/xvd*|/dev/dm-*|/dev/md*)
      app_fail "Refusing to operate on ${path}" \
        "That is host storage. This builder only ever mutates image files it created inside its own workspace, and loop devices attached to them." \
        "This is a builder bug — report it rather than working around it." ;;
  esac
}

# The image file must be a REGULAR file living inside the builder workspace.
# Not a device, not a symlink out of the workspace, not the user's home.
appliance_assert_owned_image() {
  local img="$1" work="$2" real_img real_work
  appliance_reject_physical_device "$img"
  [ -f "$img" ] || app_fail "Not a regular file: ${img}" \
    "The builder only mutates regular image files it created." \
    "This is a builder bug — report it."
  real_img="$(readlink -f "$img")" || app_fail "Cannot resolve ${img}" "" ""
  real_work="$(readlink -f "$work")" || app_fail "Cannot resolve workspace ${work}" "" ""
  appliance_reject_physical_device "$real_img"
  case "$real_img" in
    "${real_work}"/*) ;;
    *) app_fail "Image ${real_img} is outside the builder workspace" \
         "The workspace is ${real_work}. A build refuses to mutate anything it did not create there." \
         "This is a builder bug — report it." ;;
  esac
}

# Only /dev/loopN. Never a device the builder did not attach.
appliance_assert_loop_device() {
  local dev="$1"
  appliance_reject_physical_device "$dev"
  [[ "$dev" =~ ^/dev/loop[0-9]+$ ]] || app_fail \
    "Not a loop device: ${dev}" \
    "Partition and filesystem operations in this builder run only against loop devices it attached itself." \
    "This is a builder bug — report it."
  [ -b "$dev" ] || app_fail "Loop device ${dev} is not a block device" "" ""
}

# THE check that stands between this builder and somebody's disk. Before any
# destructive partition or filesystem operation, prove mechanically that the
# loop device is backed by exactly the builder's current working image — by
# resolved path AND by inode, because a path string alone can be made to lie.
appliance_assert_loop_backs() {
  local dev="$1" img="$2" name backing real_backing real_img
  appliance_assert_loop_device "$dev"
  name="${dev#/dev/}"
  [ -r "/sys/block/${name}/loop/backing_file" ] || app_fail \
    "${dev} has no backing file" \
    "It is not attached to an image file, so it cannot be the builder's working image." \
    "This is a builder bug — report it."
  backing="$(cat "/sys/block/${name}/loop/backing_file")"
  # A deleted backing file is reported by the kernel with a " (deleted)"
  # suffix. Never accept one: the bytes being written would have no owner.
  case "$backing" in
    *" (deleted)") app_fail "${dev} is backed by a deleted file (${backing})" \
        "The builder will not write through a loop device whose image has been removed underneath it." \
        "Re-run the build." ;;
  esac
  real_backing="$(readlink -f "$backing" 2>/dev/null || true)"
  real_img="$(readlink -f "$img" 2>/dev/null || true)"
  [ -n "$real_backing" ] && [ -n "$real_img" ] || app_fail \
    "Could not resolve the backing file of ${dev}" "" ""
  [ "$real_backing" = "$real_img" ] || app_fail \
    "${dev} is not backed by the builder's working image" \
    "Backing file: ${real_backing}
  Expected:     ${real_img}" \
    "Refusing to touch it. This is a builder bug — report it."
  # Same path can still be a different file if it was replaced mid-build.
  local ino_backing ino_img
  ino_backing="$(stat -c '%d:%i' "$real_backing")"
  ino_img="$(stat -c '%d:%i' "$real_img")"
  [ "$ino_backing" = "$ino_img" ] || app_fail \
    "${dev} is backed by a different file than the builder's working image" \
    "The paths match but the inodes do not (${ino_backing} vs ${ino_img}); the image was replaced during the build." \
    "Re-run the build."
}

# ── Loop attach / detach ───────────────────────────────────────
# Attaches the builder's own image, with partition scanning, and waits for
# the kernel to publish the partition nodes. Inside a container there is no
# udev, so the nodes are created from /sys when they do not appear.
#
# Sets the global LOOP_DEV rather than printing it. Deliberately: a caller
# writing LOOP_DEV="$(appliance_loop_attach ...)" would run the tracking
# inside a subshell, the cleanup registry in the parent would never learn
# about the device, and an interrupted build would leak it.
appliance_loop_attach() {
  local img="$1" work="$2" dev
  appliance_assert_owned_image "$img" "$work"
  dev="$(losetup --show --find --partscan "$img")" || app_fail \
    "Could not attach a loop device to ${img}" \
    "losetup failed. On a machine with no free loop devices this is usually another build that did not clean up." \
    "Check 'losetup -a' and free a device, then re-run."
  # Tracked before it is validated, not after. losetup has already allocated
  # the device by the time it prints a name, so an assertion that then
  # rejects it must still leave cleanup able to detach it. Validating first
  # opens a window in which the builder owns a loop device nothing knows
  # about. The assertions below are unchanged, and appliance_cleanup checks
  # that a tracked name is a real, still-attached loop device before acting
  # on it, so tracking early cannot make cleanup detach something else.
  appliance_track_loop "$dev"
  appliance_assert_loop_device "$dev"
  appliance_assert_loop_backs "$dev" "$img"
  appliance_wait_for_partitions "$dev"
  # shellcheck disable=SC2034  # the caller's global; see the note above
  LOOP_DEV="$dev"
}

# A node is only the right node if it addresses the device the kernel
# CURRENTLY publishes. Re-attaching a loop device whose partition table has
# been rewritten gives its partitions new minor numbers, and a node left over
# from the previous attachment then names a device that no longer exists —
# which every later blkid, e2fsck and mount reads as "no filesystem here"
# rather than as the stale handle it is.
appliance_node_addresses() {
  local node="$1" major="$2" minor="$3" actual
  [ -b "$node" ] || return 1
  actual="$(stat -c '%Hr:%Lr' "$node" 2>/dev/null)" || return 1
  [ "$actual" = "${major}:${minor}" ]
}

# Publishes /dev/loopNpM. Bounded: never spins forever waiting for a node
# that a broken kernel will not create.
appliance_wait_for_partitions() {
  local dev="$1" name part sysdir major minor attempt=0
  name="${dev#/dev/}"
  while [ "$attempt" -lt 20 ]; do
    attempt=$((attempt + 1))
    local missing=0
    for sysdir in "/sys/block/${name}/${name}p"*; do
      [ -d "$sysdir" ] || continue
      part="/dev/$(basename "$sysdir")"
      IFS=: read -r major minor < "${sysdir}/dev"
      appliance_node_addresses "$part" "$major" "$minor" || missing=1
    done
    if [ "$missing" -eq 0 ] && compgen -G "/sys/block/${name}/${name}p*" >/dev/null; then
      return 0
    fi
    # No udev in a container: create the nodes ourselves from what the
    # kernel already published in /sys, replacing any that has gone stale.
    for sysdir in "/sys/block/${name}/${name}p"*; do
      [ -d "$sysdir" ] || continue
      part="/dev/$(basename "$sysdir")"
      IFS=: read -r major minor < "${sysdir}/dev"
      appliance_node_addresses "$part" "$major" "$minor" && continue
      rm -f "$part"
      mknod "$part" b "$major" "$minor" 2>/dev/null || true
    done
    sleep 0.25
  done
  compgen -G "/sys/block/${name}/${name}p*" >/dev/null || app_fail \
    "The kernel published no partitions for ${dev}" \
    "The working image has no readable partition table, or partition scanning is unavailable." \
    "Check that the builder runs with the privileges needed for losetup --partscan."
}

appliance_loop_detach() {
  local dev="$1" kept=() d
  [ -b "$dev" ] || return 0
  appliance_assert_loop_device "$dev"
  losetup -d "$dev" || app_warn "Could not detach ${dev}"
  for d in ${APPLIANCE_LOOPS+"${APPLIANCE_LOOPS[@]}"}; do
    [ "$d" = "$dev" ] || kept+=("$d")
  done
  APPLIANCE_LOOPS=(${kept+"${kept[@]}"})
}

# ── Foreign-architecture execution ─────────────────────────────
# Overridable so the builder's own tests can exercise "no handler",
# "disabled handler" and "handler without flag F" without touching the host
# kernel's binfmt table. The default is the only path a real build uses.
APPLIANCE_BINFMT_DIR="${APPLIANCE_BINFMT_DIR:-/proc/sys/fs/binfmt_misc}"

appliance_binfmt_visible() {
  [ -d "$APPLIANCE_BINFMT_DIR" ] || app_fail \
    "binfmt_misc is not available on this kernel" \
    "Foreign-architecture execution is how an ARM64 image is prepared on an x86-64 developer machine." \
    "Enable CONFIG_BINFMT_MISC, or run the builder on an ARM64 host."
  if [ ! -f "${APPLIANCE_BINFMT_DIR}/status" ] && [ "$APPLIANCE_BINFMT_DIR" = /proc/sys/fs/binfmt_misc ]; then
    mount -t binfmt_misc binfmt_misc "$APPLIANCE_BINFMT_DIR" 2>/dev/null || true
    appliance_track_mount "$APPLIANCE_BINFMT_DIR"
  fi
}

# The ONE answer to "is this host allowed to emulate ARM64", shared by the
# image build, dependency acquisition and the offline transaction proof —
# because three copies of that question are three answers waiting to
# disagree, and the interesting case is the one where two of them say yes.
#
# It is READ-ONLY. It verifies and it refuses; it never registers, repairs,
# replaces or pulls anything. Preparing a host is an explicit operator act
# and lives in scripts/appliance/setup-builder-host.sh alone. A build that
# could fix its own substrate could not honestly describe it afterwards.
#
# What is checked, and why it takes a same-boot record to answer:
#
#   * the aarch64 handler is registered, enabled, and carries flag F;
#   * its magic and mask are exactly the approved ones;
#   * this boot has a NodeGarden setup record, whose boot_id still matches —
#     binfmt registrations do not survive a reboot, so an older record
#     describes a registration this kernel no longer has;
#   * that record names the pinned binfmt object and the pinned qemu-aarch64
#     sha256, verified before it was registered;
#   * the live handler still matches, field for field, what was recorded.
#
# Under flag F the kernel holds the interpreter open and the reported
# pathname does not exist on the host, so re-hashing the running emulator is
# impossible. That limitation is stated where it is implemented; see
# builder/binfmt.py.
#
# Sets, for the caller's evidence:
#   BINFMT_ENTRY BINFMT_FLAGS BINFMT_INTERP BINFMT_QEMU_SHA256 BINFMT_BOOT_ID
#
# D3.6.2D: given a path as $1, the SAME verification writes down what it
# verified, so the build's evidence carries the emulator identity the build
# actually ran through. A record produced by a second verify-host would
# describe a different moment on the same host, which is the one thing
# same-boot provenance exists to rule out.
appliance_binfmt_require_verified_host() {
  appliance_binfmt_visible
  local record="${1:-}" verified
  local -a record_args=()
  [ -n "$record" ] && record_args=("--record=${record}")
  # The verifier has already said, on stderr, exactly which check failed and
  # what was expected. This adds the one thing it cannot know: that the
  # caller is now giving up.
  verified="$(python3 "${APPLIANCE_LIB_DIR}/builder/binfmt.py" verify-host --quiet \
    "${record_args[@]+"${record_args[@]}"}")" || app_fail \
    "This host is not prepared to emulate ARM64" \
    "An ARM64 image is prepared by running the image's own userspace under QEMU, through the host kernel's binfmt handler. This build will not do that through a registration it cannot account for." \
    "Prepare the host once per boot, explicitly:
      ./scripts/appliance/setup-builder-host.sh"
  # shellcheck disable=SC2034  # read by stages.sh, build- and acquire- entry points
  IFS=$'\t' read -r BINFMT_ENTRY BINFMT_FLAGS BINFMT_INTERP \
    BINFMT_QEMU_SHA256 BINFMT_BOOT_ID <<<"$verified"
}

# The runner container cannot see the host-setup record on its own: it lives
# in the operator's cache, which is outside the repository and outside every
# path the runner already mounts. Without it the in-container gate would
# refuse every build on a perfectly well-prepared host.
#
# So the dispatchers mount it, READ-ONLY and at its own path — read-only
# because a build has no business writing host-setup state, and at its own
# path so that one location means one thing on both sides of the container
# boundary. NG_APPLIANCE_TOOLCHAIN_DIR comes along because the container runs
# as root, whose home holds none of this.
#
# The host state is verified HERE too, before the container is started, so a
# build on an unprepared host stops on the developer's terminal rather than
# 20 seconds later inside a privileged container. The in-container gate still
# runs; this is the earlier of two independent checks, not a replacement for
# one.
#
# Sets APPLIANCE_BINFMT_RUNNER_ARGS for the caller to splice into docker run.
# shellcheck disable=SC2034  # spliced into docker run by the dispatchers
APPLIANCE_BINFMT_RUNNER_ARGS=()
appliance_binfmt_prepare_runner_args() {
  appliance_binfmt_require_verified_host "${1:-}"

  local state host_dir toolchain
  state="$(python3 "${APPLIANCE_LIB_DIR}/builder/binfmt.py" state-path)" || app_fail \
    "Could not locate the ARM64 emulation setup record" "" ""
  host_dir="$(dirname "$state")"
  toolchain="$(dirname "$host_dir")"
  # shellcheck disable=SC2034  # spliced into docker run by the dispatchers
  APPLIANCE_BINFMT_RUNNER_ARGS=(
    -v "${host_dir}:${host_dir}:ro"
    -e "NG_APPLIANCE_TOOLCHAIN_DIR=${toolchain}"
  )
}

# ── Mount helpers ──────────────────────────────────────────────
appliance_mount() {
  local src="$1" target="$2"; shift 2
  mkdir -p "$target"
  mount "$@" "$src" "$target" || app_fail \
    "Could not mount ${src} at ${target}" "" ""
  appliance_track_mount "$target"
}

# ── Path existence inside a mounted image ──────────────────────
# `[ -e ]` follows symlinks, and a systemd enablement link inside a mounted
# image points at an absolute path in the IMAGE's filesystem — which does not
# resolve from the builder's own root. Every such link looks dangling, so
# `[ -e ]` answers "no" for a unit that is in fact enabled, and answers
# "absent" for state that is in fact present. Both directions are wrong.
appliance_path_exists() {
  [ -e "$1" ] || [ -L "$1" ]
}

# ── Counting and sampling inside a mounted image ───────────────
# `find X | wc -l` is a trap under `set -o pipefail`: when X does not exist,
# find exits non-zero, the pipeline inherits that failure even though wc
# printed a perfectly good "0", and `set -e` kills the run. An absent
# directory is a legitimate answer of zero, not an error — /var/lib/docker
# does not exist until the daemon first starts, and asking how many
# containers are in it must answer "none", not abort.
appliance_count_matches() {
  { find "$@" 2>/dev/null || true; } | wc -l
}

# The same trap in the other direction: `find | head -N` makes find die of
# SIGPIPE once head has what it needs, which pipefail reports as a failure.
appliance_find_some() {
  local limit="$1"; shift
  { find "$@" 2>/dev/null || true; } | head -n "$limit"
}

# ── Human-readable sizes ───────────────────────────────────────
appliance_mib() { echo $(( ${1:-0} / 1024 / 1024 )); }
appliance_human() { numfmt --to=iec --suffix=B "${1:-0}" 2>/dev/null || echo "${1:-0}B"; }
