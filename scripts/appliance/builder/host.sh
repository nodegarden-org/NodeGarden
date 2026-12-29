#!/usr/bin/env bash
#
# builder/host.sh — how an Appliance entry point asks whether this machine is
# allowed to perform the transformation at all.
#
# Sourced by every entry point that dispatches work into the privileged
# runner:
#
#   build-appliance-image.sh          builds the image        (profile: build)
#   deps/prove-offline-install.sh     proves the transaction  (profile: build)
#   qualify-appliance-image.sh        qualifies one           (profile: qualify)
#   acquire-appliance-dependencies.sh writes the lock         (profile: acquire)
#
# It is one file for the same reason builder/lib.sh is: "which machines may
# build a NodeGarden Appliance" must have exactly one answer, and an answer
# living in four scripts is an answer that can disagree with itself.
#
# WHY THE PROFILE IS NOT ALWAYS THE SAME
#
# Because the operations are not. Audited from what each entry point actually
# performs on the host:
#
#   * build and the offline-transaction proof run the package transaction
#     under `unshare --net` and mount both the ext4 root and the VFAT boot
#     partition;
#   * qualification mounts both partitions and runs the image's own ARM64
#     userspace — its Level 2 assertions are dpkg, docker and systemctl from
#     inside the image — but it starts nothing, so it needs no network
#     namespace;
#   * dependency acquisition mounts only the ext4 root of the pinned base
#     image and resolves packages against the live network, so it needs
#     neither VFAT nor namespace isolation.
#
# Requiring a capability an operation never uses would refuse hosts that can
# perfectly well perform it, which is a different failure from the one this
# boundary exists to prevent but a failure all the same.
#
# WHAT IT NEVER DOES
#
# Repair. Not the daemon, not the kernel, not binfmt, not a package. The
# preflight checks, reports and refuses; preparing a host is an explicit
# operator act in setup-builder-host.sh and nowhere else.
#
# Sourced, never executed.

APPLIANCE_HOST_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPLIANCE_HOST_PY="${APPLIANCE_HOST_LIB_DIR}/host.py"

# Run the contract for one operation profile, and refuse the operation if the
# host does not satisfy it.
#
# Used as:
#
#   handle="$(appliance_builder_prepare)" || exit 1
#   appliance_host_preflight build "$handle"
#
# The verified A1 builder handle is passed IN rather than resolved again: the
# probe container must run the exact object the dispatch is about to run, and
# verifying it twice in one invocation would cost five seconds to reach the
# same answer. Passing nothing is allowed — the preflight command does that —
# and the contract resolves it through the same A1 gate.
# D3.6.2D adds an optional third argument: where to write this run's
# structured result. The build's evidence must describe the preflight whose
# exit status actually gated it, not a second one run afterwards on a host
# that has had time to change. So there is still exactly ONE preflight per
# invocation, and the record is what it wrote on its way past.
appliance_host_preflight() {
  local profile="$1" handle="${2:-}" record="${3:-}"
  local -a args=(check "--profile=${profile}" --quiet)
  [ -n "$handle" ] && args+=("--builder=${handle}")
  [ -n "$record" ] && args+=("--record=${record}")
  python3 "$APPLIANCE_HOST_PY" "${args[@]}" || app_fail \
    "This host does not satisfy the Appliance builder host contract" \
    "The contract is capability-based: it asks whether the operations this
  build performs actually work here, not which versions are installed. The
  failing property is named above, with what to do about it." \
    "Nothing has been repaired or changed. Re-check the whole contract with:
      ./scripts/appliance/preflight-builder-host.sh --profile=${profile}"
}
