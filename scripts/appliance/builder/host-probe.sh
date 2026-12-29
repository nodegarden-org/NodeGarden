#!/usr/bin/env bash
#
# host-probe.sh — the half of the host contract that cannot be read off a
# configuration string.
#
#   bash host-probe.sh <probe-dir> <readonly-dir> <owner-uid> <owner-gid> <checks>
#
# Runs INSIDE the pinned A1 builder, privileged, with two pass-owned
# directories bind-mounted at their own paths. It is started by
# builder/host.py and by nothing else.
#
# WHY A PROBE AT ALL
#
# "Docker says it is not rootless" and "this machine can attach a loop device
# and mount an ext4 filesystem through it" are different claims, and only the
# second is the one an Appliance build depends on. Kernel configuration,
# seccomp profiles, AppArmor policy, a container runtime with a narrower
# device cgroup, a filesystem module that was never built — every one of
# those can make the first true and the second false. So the properties that
# a build would otherwise discover halfway through a mounted image are
# performed here, for real, on objects this pass created.
#
# WHAT IT IS ALLOWED TO TOUCH
#
# A sparse image file inside <probe-dir>, the loop device it attaches to that
# file, mounts of that device's own partitions, and files inside <probe-dir>.
# Nothing else. It writes no host path outside the two directories it was
# handed, installs nothing, registers nothing, and pulls nothing.
#
# OUTPUT
#
# One line per check, on stdout:
#
#   PROBE <id> ok
#   PROBE <id> fail <detail>
#
# A check that produces no line at all is a FAILURE — see host.py. That rule
# is what makes a probe which dies mid-way honest: the checks it never
# reached are refused rather than assumed.
#
# CLEANUP
#
# Through lib.sh's own registry, which releases only what this pass created,
# on success and on failure alike. There is no `losetup -D` and no `umount
# -a` here for the same reason there is none in the builder.

set -uo pipefail

PROBE_SCRIPT="$(readlink -f "${BASH_SOURCE[0]}")"
APPLIANCE_SRC="$(dirname "$(dirname "$PROBE_SCRIPT")")"
# shellcheck source=scripts/appliance/lib.sh
source "${APPLIANCE_SRC}/lib.sh"

PROBE_DIR="${1:?probe directory}"
RO_DIR="${2:?read-only directory}"
OWNER_UID="${3:?owner uid}"
OWNER_GID="${4:?owner gid}"
CHECKS=",${5:?checks},"

MARKER="nodegarden-appliance-host-contract"

probe_ok()   { printf 'PROBE %s ok\n' "$1"; }
probe_fail() { printf 'PROBE %s fail %s\n' "$1" "$2"; }
wanted()     { case "$CHECKS" in *",$1,"*) return 0 ;; *) return 1 ;; esac; }

# lib.sh's cleanup registry, so an interrupted probe releases its own loop
# device and its own mounts and nothing else.
appliance_install_traps

# ── privileged execution ───────────────────────────────────────
# Not "does the container claim to be privileged" but "does it hold the three
# capabilities the builder actually spends": CAP_SYS_ADMIN for mount and
# losetup, CAP_MKNOD for the partition nodes lib.sh creates where there is no
# udev, CAP_SYS_CHROOT for the ARM64 transaction.
CAP_SYS_CHROOT=18
CAP_SYS_ADMIN=21
CAP_MKNOD=27

probe_privileged() {
  local hex caps missing=""
  hex="$(awk '/^CapEff:/ {print $2}' /proc/self/status)"
  [ -n "$hex" ] || { probe_fail privileged "/proc/self/status has no CapEff"; return 1; }
  # Only the low 48 bits are read. Every capability bit the kernel defines
  # lives well inside them, and the full 64-bit value would overflow bash's
  # signed arithmetic on a kernel that ever filled the top bit.
  caps=$(( 16#${hex: -12} ))
  local bit name
  for bit in "$CAP_SYS_ADMIN" "$CAP_MKNOD" "$CAP_SYS_CHROOT"; do
    case "$bit" in
      "$CAP_SYS_ADMIN")  name=CAP_SYS_ADMIN ;;
      "$CAP_MKNOD")      name=CAP_MKNOD ;;
      *)                 name=CAP_SYS_CHROOT ;;
    esac
    (( (caps >> bit) & 1 )) || missing="${missing}${name} "
  done
  [ -z "$missing" ] || {
    probe_fail privileged "CapEff ${hex} is missing ${missing% }"; return 1; }
  printf 'PROBE %s ok CapEff %s\n' privileged "$hex"
}

# ── bind semantics ─────────────────────────────────────────────
# Three separate claims, because production relies on all three: the runner
# reads a repository and a payload the host wrote, writes an artifact the
# host then owns, and must not be able to modify the verified payload it was
# handed read-only.
#
# The host half — that the file below really appears outside the container,
# with the ownership set here — is checked by host.py after the container
# exits. Neither half alone is the property.
probe_bind() {
  local from_host="${PROBE_DIR}/from-host"
  [ -r "$from_host" ] || { probe_fail bind_mount "the host's file is not visible at ${from_host}"; return 1; }
  [ "$(cat "$from_host")" = "$MARKER" ] || {
    probe_fail bind_mount "the host's file has different content inside the container"; return 1; }

  printf '%s\n' "$MARKER" > "${PROBE_DIR}/from-container" 2>/dev/null || {
    probe_fail bind_mount "the read-write bind mount is not writable"; return 1; }
  chown "${OWNER_UID}:${OWNER_GID}" "${PROBE_DIR}/from-container" 2>/dev/null || {
    probe_fail bind_mount "cannot chown a bind-mounted file to ${OWNER_UID}:${OWNER_GID}"; return 1; }

  [ -r "${RO_DIR}/readonly-marker" ] || {
    probe_fail bind_mount "the read-only bind mount is not readable"; return 1; }
  if { : > "${RO_DIR}/written-through-readonly"; } 2>/dev/null; then
    rm -f "${RO_DIR}/written-through-readonly"
    probe_fail bind_mount "a :ro bind mount accepted a write"
    return 1
  fi
  probe_ok bind_mount
}

# ── loop devices and partition scanning ────────────────────────
# The builder's whole working surface is a regular file it created, a loop
# device attached to it with partition scanning, and the partitions the
# kernel then publishes. A 48 MiB sparse image is enough to prove all of it.
PROBE_IMG="${PROBE_DIR}/probe.img"
BOOT_PART=""
ROOT_PART=""

probe_loop() {
  truncate -s 48M "$PROBE_IMG" 2>/dev/null || {
    probe_fail loop_devices "cannot create a sparse image in the probe workspace"; return 1; }
  # A DOS table with the two partition kinds a Raspberry Pi image has: a
  # VFAT boot partition and a Linux root partition.
  if ! sfdisk --quiet "$PROBE_IMG" >/dev/null 2>&1 <<'TABLE'
label: dos
unit: sectors
start=2048, size=32768, type=c
start=34816, size=63488, type=83
TABLE
  then
    probe_fail loop_devices "sfdisk could not write a partition table"
    return 1
  fi

  [ -c /dev/loop-control ] || {
    probe_fail loop_devices "/dev/loop-control is not available in this container"; return 1; }

  # The same invocation the builder makes, with the same flags. The safety
  # assertions that follow it are lib.sh's own, so the probe is held to the
  # rule the builder is held to: only a loop device backed by exactly this
  # pass's image file is ever touched.
  local dev
  dev="$(losetup --show --find --partscan "$PROBE_IMG" 2>&1)" || {
    probe_fail loop_devices "losetup --find --partscan failed: ${dev}"; return 1; }
  appliance_track_loop "$dev"
  appliance_assert_loop_device "$dev"
  appliance_assert_loop_backs "$dev" "$PROBE_IMG"
  printf 'PROBE %s ok attached %s\n' loop_devices "$dev"

  # Partition visibility is a separate capability from attachment: a host can
  # attach a loop device and still publish no partitions, and that is exactly
  # the failure that would otherwise surface as "the working image has no
  # readable partition table" a quarter of an hour into a build.
  appliance_wait_for_partitions "$dev"
  BOOT_PART="${dev}p1"
  ROOT_PART="${dev}p2"
  local part
  for part in "$BOOT_PART" "$ROOT_PART"; do
    [ -b "$part" ] || { probe_fail partition_scan "the kernel published no ${part}"; return 1; }
  done
  printf 'PROBE %s ok %s\n' partition_scan "${BOOT_PART} ${ROOT_PART}"
}

# ── filesystems ────────────────────────────────────────────────
# Created, mounted, written, read back and unmounted. /proc/filesystems would
# answer a weaker question — a module that is listed but cannot be mounted
# under this container's policy is the case worth catching.
probe_filesystem() {
  # Two statements rather than one `local`: the words of a `local` are
  # expanded before the builtin assigns anything, so a third assignment
  # referring to the first would read the caller's scope under `set -u`.
  local id="$1" part="$2"
  local mnt="${PROBE_DIR}/mnt-${id}"
  shift 2
  "$@" "$part" >/dev/null 2>&1 || { probe_fail "$id" "could not create the filesystem"; return 1; }
  mkdir -p "$mnt"
  mount "$part" "$mnt" 2>/dev/null || { probe_fail "$id" "could not mount ${part}"; return 1; }
  appliance_track_mount "$mnt"
  printf '%s\n' "$MARKER" > "${mnt}/marker" 2>/dev/null || {
    probe_fail "$id" "the mounted filesystem is not writable"; return 1; }
  sync
  [ "$(cat "${mnt}/marker" 2>/dev/null)" = "$MARKER" ] || {
    probe_fail "$id" "the marker did not read back"; return 1; }
  appliance_unmount "$mnt" || { probe_fail "$id" "could not unmount ${mnt}"; return 1; }
  appliance_untrack_mount "$mnt"
  printf 'PROBE %s ok created, mounted and round-tripped on %s\n' "$id" "$part"
}

# ── network namespaces ─────────────────────────────────────────
# The exact operation stage_install_docker performs, asserted the exact way
# prove-offline-install.sh asserts it: read the interface list from /proc/net,
# which is resolved per reading process and so reflects the namespace, and
# require loopback to be the only thing in it. No public network is involved,
# in either direction.
NETNS_AWK='NR>2 {gsub(/ /,"",$1); print $1}'

probe_netns() {
  local outside inside
  # Read by a process that lives in the namespace under test. /proc/net is a
  # symlink to /proc/self/net and is resolved per reading process, so awk
  # sees its own namespace — where reading /sys would report the interfaces
  # of whichever namespace that sysfs mount was made in.
  outside="$(awk -F: "$NETNS_AWK" /proc/net/dev 2>/dev/null | sort | tr '\n' ' ')"
  inside="$(unshare --net -- awk -F: "$NETNS_AWK" /proc/net/dev 2>&1 | tr '\n' ' ')" || {
    probe_fail network_namespace "unshare --net failed: ${inside}"; return 1; }
  outside="${outside% }"; inside="${inside% }"
  [ "$inside" = "lo" ] || {
    probe_fail network_namespace "the namespace was not isolated (interfaces: ${inside:-none})"; return 1; }
  # The control is reported, not required: on a host where the probe
  # container itself has only loopback there is nothing for the namespace to
  # be isolated FROM, which is a fact about this machine's Docker networking
  # rather than a failure of unshare.
  if [ "$outside" = "lo" ]; then
    probe_ok network_namespace
  else
    printf 'PROBE %s ok isolated from: %s\n' network_namespace "$outside"
  fi
}

# ── Run what was asked for ─────────────────────────────────────
# Ordered by dependency: the filesystem checks need the partitions, which
# need the loop device. A profile that wants a filesystem always wants the
# loop and scan checks too — the contract's profiles are built that way — so
# there is no path here that mounts a partition nobody proved exists.
wanted privileged && { probe_privileged || exit 1; }
wanted bind_mount && { probe_bind || exit 1; }

if wanted loop_devices || wanted ext4 || wanted vfat; then
  probe_loop || exit 1
fi
wanted vfat && { probe_filesystem vfat "$BOOT_PART" mkfs.vfat -F 16 || exit 1; }
wanted ext4 && { probe_filesystem ext4 "$ROOT_PART" mkfs.ext4 -q -F || exit 1; }

wanted network_namespace && { probe_netns || exit 1; }

exit 0
