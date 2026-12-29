#!/usr/bin/env bash
#
# preflight-builder-host.sh — is this machine allowed to build an Appliance?
#
#   ./scripts/appliance/preflight-builder-host.sh
#   ./scripts/appliance/preflight-builder-host.sh --profile=qualify
#   ./scripts/appliance/preflight-builder-host.sh --json
#   ./scripts/appliance/preflight-builder-host.sh --contract
#
#   --profile=NAME   which operation to check for: build (default), qualify
#                    or acquire. Every Appliance entry point runs the profile
#                    its own work needs, so this is the same question the
#                    build will ask, asked early.
#   --json           the structured result, for tooling
#   --contract       print the contract itself and stop
#   --quiet          omit the observed-evidence block
#   --keep-probe     leave the probe directories behind for inspection
#
# WHAT IT ANSWERS
#
# "What must a machine PROVE before NodeGarden permits it to perform the
# Appliance transformation?" — and it answers by capability rather than by
# version wherever a capability can be demonstrated. Not "is the kernel new
# enough" but "can this machine attach a loop device, see its partitions, and
# mount ext4 and VFAT through them". Not "which Docker is installed" but
# "does this daemon grant a privileged container the capabilities the builder
# spends, and do bind mounts round-trip with the ownership the build hands
# its artifact over with".
#
# The contract it holds the host to is checked in, and it describes
# requirements rather than this laptop:
#
#   scripts/appliance/builder/appliance-host-contract.json
#
# WHAT IT WILL NOT DO
#
# Repair anything. It installs no package, edits no daemon configuration,
# loads no kernel module, registers no binfmt handler, pulls no image and
# builds none. A preflight that could fix the machine it is measuring could
# not honestly describe it afterwards, which is the same rule the build
# itself follows.
#
# It does create temporary, pass-owned things — two directories, one
# privileged container, one sparse image, one loop device and its mounts —
# because some properties cannot be read off a configuration string. All of
# them are released, on success and on failure alike.
#
# ARM64 EMULATION IS D3.6.2B'S ANSWER, NOT A SECOND OPINION
#
# The contract asks whether this boot has a valid NodeGarden ARM64 setup and
# reports what setup-builder-host.sh's own verifier says. If it does not, the
# remedy is that command, run deliberately by an operator:
#
#   ./scripts/appliance/setup-builder-host.sh
#
# This script will never run it for you.

set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
# shellcheck source=scripts/appliance/lib.sh
source "${SCRIPT_DIR}/lib.sh"
# shellcheck source=scripts/appliance/builder/host.sh
source "${SCRIPT_DIR}/builder/host.sh"

PROFILE="build"
MODE="check"
declare -a EXTRA=()

while [ $# -gt 0 ]; do
  case "$1" in
    --profile=*)  PROFILE="${1#*=}" ;;
    --json)       EXTRA+=(--json) ;;
    --quiet)      EXTRA+=(--quiet) ;;
    --keep-probe) EXTRA+=(--keep-probe) ;;
    --contract)   MODE="contract" ;;
    --profiles)   MODE="profiles" ;;
    -h|--help)    sed -n '2,60p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)            app_fail "Unknown option: $1" "" "Run with --help." ;;
  esac
  shift
done

case "$MODE" in
  contract|profiles) exec python3 "$APPLIANCE_HOST_PY" "$MODE" ;;
esac

exec python3 "$APPLIANCE_HOST_PY" check "--profile=${PROFILE}" \
  "${EXTRA[@]+"${EXTRA[@]}"}"
