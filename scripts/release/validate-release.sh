#!/usr/bin/env bash
#
# validate-release.sh — check a built release before anyone can install it.
#
#   scripts/release/validate-release.sh [--state candidate|published]
#
# Runs against dist/ after the artifacts exist. Everything here is a property
# a NodeGarden release must have; a failure means the release is wrong, not
# that a check is fussy.
#
# It is a separate script from the ones that build, so it can be run again on
# its own against a dist/ that already exists.
#
# WHAT IT IS AUTHORITATIVE ABOUT
# -----------------------------
# Output produced HERE, on this machine, by this checkout. Two checks say so
# rather than leaving it implied:
#
#   RELEASE.json's git_sha must be this repository's HEAD.
#   The two qualified release images must be in this machine's image store,
#   because the scan covers them and a scan that skips its inputs is not a
#   scan.
#
# Both are requirements, not preferences: a release nobody can point at the
# images for has not been validated, however tidy its tarballs are. This is
# also why validate-release-manifest.py stays checkout-independent — that
# script answers "is this a well-formed release manifest?" for a manifest
# from anywhere, including one downloaded back off the internet.

set -euo pipefail
# shellcheck source=scripts/release/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

STATE="candidate"
while [ $# -gt 0 ]; do
  case "$1" in
    --state) STATE="${2:?--state needs candidate|published}"; shift 2 ;;
    -h|--help) sed -n '2,28p' "$0" | sed 's/^#\{0,1\} \{0,1\}//'; exit 0 ;;
    *) rel_die "unknown option: $1" ;;
  esac
done

# A release manifest is 'candidate' or 'published'. Nothing else is a state,
# and this script used to accept anything and carry it deep enough to become
# an argparse error inside validate-release-manifest.py — counted as one
# ordinary validation failure among others, rather than as the caller being
# wrong about its own vocabulary. `--state publish` in particular is an
# operational MODE, and every publish run passed it.
case "$STATE" in
  candidate|published) ;;
  *) rel_die "--state '${STATE}' is not a release manifest state.
    Valid states are 'candidate' and 'published'. Note that 'publish' is an
    operation, not a state: release.sh translates its MODE into one of these
    two before calling here." ;;
esac

VERSION="$(read_version)"
validate_version "$VERSION"

BUNDLE="${DIST_DIR}/$(bundle_name "$VERSION")"
SOURCE_ARCHIVE="${DIST_DIR}/$(source_archive_name "$VERSION")"
RELEASE_JSON="${DIST_DIR}/RELEASE.json"
SUMS="${DIST_DIR}/SHA256SUMS"
PREFIX="$(bundle_prefix "$VERSION")"

failures=0
check() {
  local label="$1"; shift
  if "$@"; then rel_ok "$label"; else rel_warn "FAILED: ${label}"; failures=$((failures + 1)); fi
}

rel_step "Artifacts present"
for artifact in "$BUNDLE" "$SOURCE_ARCHIVE" "$RELEASE_JSON" "$SUMS"; do
  check "$(basename "$artifact")" test -f "$artifact"
done
[ "$failures" -eq 0 ] || rel_die "release artifacts are missing; nothing further can be validated"

# ── Checksums ─────────────────────────────────────────────────
rel_step "Checksums"
check "sha256sum -c SHA256SUMS" bash -c "cd '${DIST_DIR}' && sha256sum -c SHA256SUMS >/dev/null"

# ── Bundle contents match the allow-list ──────────────────────
# In both directions. A missing file breaks an install; an extra file is how
# a developer's .env reaches a stranger's machine.
rel_step "Bundle contents"
expected="$(mktemp)"; actual="$(mktemp)"
trap 'rm -f "$expected" "$actual"' EXIT

awk '!/^[[:space:]]*#/ && NF >= 4 { print $4 }' "${RELEASE_LIB_DIR}/bundle.manifest" \
  | sed "s|^|${PREFIX}/|" | sort > "$expected"
tar -tzf "$BUNDLE" | grep -v '/$' | sort > "$actual"

if diff -u "$expected" "$actual" > /dev/null; then
  rel_ok "bundle matches bundle.manifest exactly ($(wc -l < "$actual") files)"
else
  rel_warn "FAILED: bundle does not match bundle.manifest"
  diff -u "$expected" "$actual" | sed 's/^/    /' >&2
  failures=$((failures + 1))
fi

check "bundle extracts to ${PREFIX}/" bash -c \
  "tar -tzf '${BUNDLE}' | cut -d/ -f1 | sort -u | grep -qx '${PREFIX}'"

# ── The bundle knows its own version ──────────────────────────
rel_step "Version consistency"
bundle_version="$(tar -xzOf "$BUNDLE" "${PREFIX}/VERSION" | tr -d '[:space:]')"
check "bundle VERSION is ${VERSION}" test "$bundle_version" = "$VERSION"

bundle_manifest_version="$(tar -xzOf "$BUNDLE" "${PREFIX}/RELEASE.json" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])')"
check "bundle RELEASE.json is ${VERSION}" test "$bundle_manifest_version" = "$VERSION"

dist_manifest_version="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "$RELEASE_JSON")"
check "dist RELEASE.json is ${VERSION}" test "$dist_manifest_version" = "$VERSION"

check "source archive extracts to $(source_prefix "$VERSION")/" bash -c \
  "tar -tzf '${SOURCE_ARCHIVE}' | cut -d/ -f1 | sort -u | grep -qx '$(source_prefix "$VERSION")'"

# ── License in the distributable artifacts ────────────────────
rel_step "License"
check "bundle carries LICENSE" bash -c \
  "tar -tzf '${BUNDLE}' | grep -qx '${PREFIX}/LICENSE'"
check "bundle LICENSE is byte-identical to the repository LICENSE" bash -c \
  "tar -xzOf '${BUNDLE}' '${PREFIX}/LICENSE' | cmp -s - '${REPO_ROOT}/LICENSE'"
check "source archive carries LICENSE" bash -c \
  "tar -tzf '${SOURCE_ARCHIVE}' | grep -qx '$(source_prefix "$VERSION")/LICENSE'"
check "source archive carries the third-party notices" bash -c \
  "tar -tzf '${SOURCE_ARCHIVE}' | grep -qx '$(source_prefix "$VERSION")/frontend/THIRD_PARTY_LICENSES.md'"

# ── Manifest shape ────────────────────────────────────────────
rel_step "RELEASE.json"
if python3 "${RELEASE_LIB_DIR}/validate-release-manifest.py" \
     --manifest "$RELEASE_JSON" --state "$STATE"; then
  rel_ok "RELEASE.json is a valid ${STATE} manifest"
else
  failures=$((failures + 1))
fi

# ── The manifest describes THIS checkout ──────────────────────
# Every check above compares the release against itself, so all of them pass
# for a complete, internally consistent, checksum-clean candidate that was
# built from a DIFFERENT commit and left behind in dist/ by an earlier run.
# That is not a hypothetical: it is the incident this check exists for. This
# is the only check that compares the release against the repository it
# claims to have come from.
#
# It holds for both states. A candidate records the HEAD it was built from,
# and a publish additionally requires HEAD to carry the version tag, so
# "git_sha is HEAD" is one invariant rather than two mode-specific ones.
rel_step "Checkout identity"
head_sha="$(git_sha)"
manifest_sha="$(python3 -c \
  'import json,sys; print(json.load(open(sys.argv[1])).get("git_sha") or "")' \
  "$RELEASE_JSON")"
if [ "$manifest_sha" = "$head_sha" ]; then
  rel_ok "RELEASE.json describes this checkout (${head_sha})"
else
  rel_warn "FAILED: RELEASE.json describes a different revision than this checkout
    RELEASE.json git_sha:  ${manifest_sha:-<absent>}
    current HEAD:          ${head_sha}
    These artifacts are not this checkout's release — they were built from
    another commit. Rebuild with scripts/release/release.sh; do not publish
    or ship what is in ${DIST_DIR}."
  failures=$((failures + 1))
fi

# ── No floating product tags anywhere in the release ──────────
rel_step "No floating tags"
if tar -xzOf "$BUNDLE" "${PREFIX}/docker-compose.yml" \
     | grep -nE 'ghcr\.io/[^:]+:(latest|main|master|edge|nightly)\b'; then
  rel_warn "FAILED: the bundled Compose file names a floating image tag"
  failures=$((failures + 1))
else
  rel_ok "bundled Compose pins no floating tag"
fi

# ── Secret and developer-path scan ────────────────────────────
# The images scanned are the QUALIFIED ones — the exact multi-platform
# objects loaded out of dist/oci/ under the local namespace. Never a registry
# ref: scanning something a registry served would be scanning bytes this run
# did not produce.
#
# Absence is a failure, not a reason to scan less. This loop used to add each
# image only `&&` it happened to be present, so a release whose images were
# missing simply skipped the image half of the scan and validated green — the
# check silently weakened itself in exactly the situation where it mattered.
# A release that cannot show its images to the scanner has not been scanned.
#
# Narrow on purpose: this makes the two REQUIRED release images mandatory
# inputs. It does not turn every SKIP the scanner can emit into a failure,
# because a SKIP elsewhere can be legitimate.
rel_step "Secret / developer-path scan"
scan_images=()
for ref in "$(hub_local_image_ref "$VERSION")" "$(frontend_local_image_ref "$VERSION")"; do
  if docker image inspect "$ref" >/dev/null 2>&1; then
    scan_images+=(--image "$ref")
    rel_ok "${ref} is present and will be scanned"
  else
    rel_warn "FAILED: ${ref} is not in this machine's image store, so the
    release images cannot be scanned for secrets or developer paths. This is
    a required release input: the scan covers the bundle, the source archive,
    the firmware seed AND both qualified images. Build the release with
    scripts/release/release.sh, which loads them from dist/oci/."
    failures=$((failures + 1))
  fi
done
if python3 "${RELEASE_LIB_DIR}/scan-artifacts.py" \
     --bundle "$BUNDLE" \
     --source-archive "$SOURCE_ARCHIVE" \
     --release-json "$RELEASE_JSON" \
     --firmware "${REPO_ROOT}/hub/firmware_targets/esp32/release/firmware.bin" \
     --json "${DIST_DIR}/scan-findings.json" \
     "${scan_images[@]}"; then
  rel_ok "artifact scan clean"
else
  failures=$((failures + 1))
fi

# ── Verdict ───────────────────────────────────────────────────
echo
if [ "$failures" -gt 0 ]; then
  rel_die "${failures} validation failure(s). This release must not be published."
fi
rel_ok "NodeGarden ${VERSION} (${STATE}) passed every release check"
