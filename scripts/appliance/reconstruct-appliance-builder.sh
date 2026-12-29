#!/usr/bin/env bash
#
# reconstruct-appliance-builder.sh — rebuild the approved Appliance builder
# from frozen provenance, and measure the result against the approved one.
#
#   ./scripts/appliance/reconstruct-appliance-builder.sh
#   ./scripts/appliance/reconstruct-appliance-builder.sh --tag=REF
#   ./scripts/appliance/reconstruct-appliance-builder.sh --report=PATH
#   ./scripts/appliance/reconstruct-appliance-builder.sh --dockerfile
#   ./scripts/appliance/reconstruct-appliance-builder.sh --keep
#
#   --tag=REF     build under this pass-owned reference instead of a
#                 timestamped default. The authority tag is refused.
#   --report=P    write the full comparison JSON to P.
#   --cross-check=REF
#                 ALSO diff the candidate against a live reference image,
#                 path by path. Optional; never required, never
#                 load-bearing for the verdict.
#   --dockerfile  print the generated reconstruction Dockerfile and exit.
#                 Builds nothing, touches no network.
#   --keep        leave the reconstructed candidate in Docker's image store.
#
# WHY THIS IS A SEPARATE COMMAND, AND WHY NOTHING CALLS IT
#
# D3.6.2A1 made the builder a frozen input: every Appliance entry point
# verifies and consumes one preserved OCI object, and not one of them contains
# a `docker build`. That is the release path and this script is not part of it.
#
# This answers a different question — if the preserved object were LOST, could
# the approved builder be reconstructed and independently checked? — and it
# answers it out of band, on an operator's explicit say-so. A recovery routine
# that a build could reach for on its own would quietly become the thing A1
# removed: a release constructing its own toolchain.
#
# So: no entry point invokes this, and the tests assert that they cannot.
#
# THE NETWORK, WHICH IS THE INTERESTING PART
#
# Reconstruction needs Debian packages, and it must get the SAME ones the
# approved builder was assembled from — not today's. So it resolves against a
# frozen historical snapshot coordinate, recorded in
# builder/appliance-builder.reconstruct.json and attested by the base image's
# own build command:
#
#     snapshot.debian.org @ 20260824T000000Z
#
# The generated Dockerfile replaces the base image's sources file with those
# snapshot URLs before the first `apt-get update`. There is no live
# deb.debian.org resolution at any point, and `--dockerfile` will show you
# exactly that without building anything.
#
# The base image is NOT fetched here. It must already be in the local store,
# by digest, for the same reason acquiring a builder is its own command:
# inputs arrive because someone decided they should.
#
# WHAT IT WILL AND WILL NOT TOUCH
#
# The candidate is built under a pass-owned tag and removed again unless
# --keep. It is never written to nodegarden/appliance-builder:1, and the
# preserved archive in ~/.cache is never opened for writing. A reconstruction
# is EVIDENCE ABOUT the approved builder; it is not a replacement for it, and
# a tool that could overwrite the authority while trying to corroborate it
# would be worse than no tool.
#
# TWO IDENTITIES, AND WHY THEY MUST NOT BE CONFLATED
#
# EXACT OBJECT IDENTITY   builder/appliance-builder.pin.json
#
#   The config digest and ordered diff_ids of the one approved Builder OCI
#   object. This is what every normal Appliance release path requires, and
#   this pass does not relax it by a hair.
#
# RECONSTRUCTION EQUIVALENCE   builder/appliance-builder.reconstruct.json
#
#   The package state, canonical rootfs fingerprint and canonical runtime
#   config fingerprint that a rebuilt candidate must reproduce.
#
# A candidate that satisfies the second is a validated RECOVERY CANDIDATE. It
# is not the approved object, and it is not eligible for a release. The
# approved config digest embeds the wall-clock instant its build finished, so
# no later build can reproduce it — which is a fact about that object, not a
# shortcoming to be normalized away.
#
# RECOVERY AND PROMOTION POLICY
#
#   While the preserved exact A1 object survives:
#       normal releases keep using it. Reconstruction is never in the loop.
#
#   If the exact A1 object is ever actually lost:
#       reconstruct from this authority
#         -> prove semantic equivalence (this command)
#         -> DO NOT silently substitute the candidate
#         -> qualify it explicitly, as a new Builder generation
#         -> pin it as a new exact object
#
# There is deliberately no promotion path in this script. Promotion is a
# decision, and D3.6.5/D3.6.6 are where automating its qualification belongs.

set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
# shellcheck source=scripts/appliance/lib.sh
source "${SCRIPT_DIR}/lib.sh"
# shellcheck source=scripts/appliance/builder/lib.sh
source "${SCRIPT_DIR}/builder/lib.sh"

RECONSTRUCT_PY="${SCRIPT_DIR}/builder/reconstruct.py"

TAG=""
REPORT=""
CROSS_CHECK=""
KEEP=0
DOCKERFILE_ONLY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --tag=*)      TAG="${1#*=}" ;;
    --report=*)   REPORT="${1#*=}" ;;
    --cross-check=*) CROSS_CHECK="${1#*=}" ;;
    --dockerfile) DOCKERFILE_ONLY=1 ;;
    --keep)       KEEP=1 ;;
    -h|--help)    sed -n '2,98p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)            app_fail "Unknown option: $1" "" "Run with --help." ;;
  esac
  shift
done

# `--dockerfile` is pure inspection: it reads the lock and prints. Deliberately
# before every check below, so an auditor with no Docker at all can still read
# exactly what a reconstruction would run.
if [ "$DOCKERFILE_ONLY" -eq 1 ]; then
  exec python3 "$RECONSTRUCT_PY" dockerfile
fi

# A pass-owned default. Timestamped so two reconstructions on one machine
# cannot land on each other, and named 'candidate' because that is what it is.
[ -n "$TAG" ] || TAG="nodegarden/appliance-builder-candidate:$(date -u +%Y%m%dT%H%M%SZ)"

# Refused in production code, not here, so that the rule is tested where it
# lives: the authority tag is not a legal build target.
python3 "$RECONSTRUCT_PY" assert-writable --tag="$TAG" >/dev/null || exit 1

command -v docker >/dev/null 2>&1 || app_fail \
  "Docker is not available" \
  "Reconstructing the builder means building a container image and measuring it." \
  "Install Docker and re-run."

LOCK_JSON="$(python3 "$RECONSTRUCT_PY" lock)" || exit 1
read -r BASE_REF BASE_DIGEST SNAP_SERVICE SNAP_STAMP <<EOF
$(printf '%s' "$LOCK_JSON" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print(d["base"]["reference"], d["base"]["digest"],
      d["snapshot"]["service"], d["snapshot"]["timestamp"])
')
EOF

echo
echo "NodeGarden Appliance — builder reconstruction"
echo "  lock:      ${SCRIPT_DIR}/builder/appliance-builder.reconstruct.json"
echo "  base:      ${BASE_REF}@${BASE_DIGEST}"
echo "  snapshot:  ${SNAP_SERVICE} @ ${SNAP_STAMP}"
echo "  candidate: ${TAG}"
echo "  authority: ${APPLIANCE_BUILDER_IMAGE}"
echo

# ── The approved builder is reported on, never required ────────
# Deliberately not a gate. A recovery tool that refused to run without the
# object it exists to recover would be useless in the one situation it is for,
# and both authorities it measures against — the pin and the reconstruction
# lock — are files in the repository.
app_step "Approved builder"
if AUTHORITY_HANDLE="$(appliance_builder_runtime_handle 2>/dev/null)"; then
  app_ok "Present and verified — available for an optional --cross-check"
  app_dim "  ${AUTHORITY_HANDLE}"
else
  app_info "Not present. That is fine: this validates against the checked-in"
  app_info "pin and reconstruction lock, not against the approved image."
fi

# A cross-check names its own reference, which may or may not be the approved
# builder. If one was asked for, it has to actually be here.
if [ -n "$CROSS_CHECK" ] && ! docker image inspect "$CROSS_CHECK" >/dev/null 2>&1; then
  app_fail \
    "--cross-check=${CROSS_CHECK} was requested but that image is not present" \
    "A cross-check is an optional per-path diff against a live reference. The verdict never depends on one." \
    "Re-run without --cross-check, or make that image available."
fi

# ── The base is an input, not something this fetches ───────────
app_step "Pinned base image"
if ! docker image inspect "${BASE_REF}@${BASE_DIGEST}" >/dev/null 2>&1; then
  app_fail \
    "The pinned base image is not in the local Docker store" \
    "Reconstruction starts from an exact base OCI digest. This script does not fetch it: an input arrives because someone decided it should." \
    "Fetch exactly that digest, then re-run:
      docker pull ${BASE_REF}@${BASE_DIGEST}"
fi
app_ok "Present locally"
app_dim "  ${BASE_REF}@${BASE_DIGEST}"

# ── Build ──────────────────────────────────────────────────────
CONTEXT="$(mktemp -d)"
CLEANUP_IMAGE=""
cleanup() {
  rm -rf "$CONTEXT"
  # Pass-owned only. The authority image and the preserved archive are never
  # candidates for removal here.
  if [ -n "$CLEANUP_IMAGE" ] && [ "$KEEP" -eq 0 ]; then
    docker image rm -f "$CLEANUP_IMAGE" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

python3 "$RECONSTRUCT_PY" dockerfile > "${CONTEXT}/Dockerfile" || exit 1

app_step "Reconstructing from frozen provenance"
app_info "Network: ${SNAP_SERVICE} only. No live deb.debian.org resolution."
app_info "This fetches ~46 packages from a historical snapshot and may be slow."

BUILD_START="$(date +%s)"
# --pull=false so the digest-pinned FROM is never re-resolved against a
# registry; --no-cache so a previous reconstruction's layer cannot stand in
# for the fetch this command exists to perform.
if docker build --pull=false --no-cache -t "$TAG" -f "${CONTEXT}/Dockerfile" "$CONTEXT"; then
  BUILD_EXIT=0
  CLEANUP_IMAGE="$TAG"
else
  BUILD_EXIT=$?
fi
BUILD_SECONDS=$(( $(date +%s) - BUILD_START ))

if [ "$BUILD_EXIT" -ne 0 ]; then
  app_fail \
    "The reconstruction build failed (exit ${BUILD_EXIT}, ${BUILD_SECONDS}s)" \
    "The frozen inputs did not produce a builder at all. That is a provenance failure, not a comparison result." \
    "Read the build output above. If a package version is unobtainable from the snapshot, the lock and the snapshot coordinate disagree and must be reconciled deliberately."
fi
app_ok "Built in ${BUILD_SECONDS}s"
app_dim "  ${TAG}"

# ── Measure ──────────────────────────────────────────────────
# Against the CHECKED-IN authorities, not against the approved image. That is
# what makes this a recovery mechanism: it still works when the approved
# object is exactly what you no longer have.
app_step "Validating against the checked-in reconstruction authority"
COMPARE_ARGS=(compare --candidate="$TAG")
[ -n "$REPORT" ] && COMPARE_ARGS+=(--report="$REPORT")
[ -n "$CROSS_CHECK" ] && COMPARE_ARGS+=(--cross-check="$CROSS_CHECK")

set +e
python3 "$RECONSTRUCT_PY" "${COMPARE_ARGS[@]}" > "${CONTEXT}/report.json"
COMPARE_EXIT=$?
set -e

OUTCOME="$(python3 -c '
import json, sys
print(json.load(open(sys.argv[1])).get("outcome", "UNKNOWN"))
' "${CONTEXT}/report.json" 2>/dev/null || echo UNKNOWN)"

python3 - "${CONTEXT}/report.json" <<'PY'
import json, sys
r = json.load(open(sys.argv[1]))
sem, ex = r["semantic_reconstruction"], r["exact_object_identity"]
print("  semantic reconstruction   authority: %s" % sem["authority_source"])
for name, axis in sem["axes"].items():
    mark = "ok  " if axis["matches"] else "FAIL"
    want, have = str(axis["expected"]), str(axis["actual"])
    shown = want if len(want) < 20 else want[:16] + "..."
    print(f"    {mark}  {name:<16} {shown}")
    if not axis["matches"]:
        print(f"          expected {want}")
        print(f"          actual   {have}")
print(f"    => semantic_reconstruction_match: {r['semantic_reconstruction_match']}")
print()
print("  exact object identity     authority: %s" % ex["authority_source"])
print(f"    config digest matches: {ex['config_digest_matches']}")
print(f"    diff_ids match:        {ex['diff_ids_match']}  shared: {ex['shared_diff_id_indexes']}")
print(f"    => exact_object_identity_match: {r['exact_object_identity_match']}")
cross = r.get("cross_check")
if cross:
    print()
    print(f"  cross-check against {cross['reference']}")
    print(f"    only in reference: {len(cross['only_in_reference'])}"
          f"   only in candidate: {len(cross['only_in_candidate'])}")
    print(f"    semantic differences: {len(cross['semantic_differences'])}")
    print(f"    tolerated generated-content differences: "
          f"{len(cross['generated_content_differences'])}")
    print(f"    mtime-only differences: {cross['mtime_only_differences']}")
PY

echo
case "$OUTCOME" in
  EXACT_OBJECT)
    app_ok "EXACT_OBJECT — this candidate IS the approved builder object"
    ;;
  SEMANTICALLY_EQUIVALENT)
    app_ok "SEMANTICALLY_EQUIVALENT — recovery candidate validated"
    echo
    app_warn "This is NOT the exact approved Builder OCI object."
    app_warn "It does NOT satisfy the A1 exact-object pin: its config digest and"
    app_warn "second-layer diffID differ, and the A1 verifier will refuse it."
    app_warn "It MUST NOT be used by normal Appliance release paths."
    app_warn "Promotion requires an explicit new Builder generation and"
    app_warn "qualification. Nothing here promotes anything."
    ;;
  *)
    app_warn "DRIFT — the candidate does not satisfy the reconstruction contract"
    app_info "The failing axis is named above. This is not a recovery candidate."
    ;;
esac
[ -n "$REPORT" ] && app_dim "  report: ${REPORT}"

if [ "$KEEP" -eq 1 ]; then
  app_info "Candidate kept: ${TAG}"
else
  app_info "Candidate removed. Re-run with --keep to inspect it."
fi
echo

exit "$COMPARE_EXIT"
