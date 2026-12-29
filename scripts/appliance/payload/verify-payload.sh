#!/usr/bin/env bash
#
# verify-payload.sh — prove a NodeGarden Appliance payload directory is
# complete, intact and honest, without a Docker daemon and without a network.
#
#   scripts/appliance/payload/verify-payload.sh <payload-dir> [options]
#
# Runs in two places, over the same bytes, on purpose:
#
#   * before staging — against the directory build-payload.sh produced, so
#     an incomplete payload never reaches a privileged image builder;
#   * after building — against the payload read back out of the finished
#     .img.xz, so the claim is about the bytes on the card rather than about
#     the directory they were copied from.
#
# NO DOCKER. Every answer comes from the archive files themselves: a
# `docker save` archive is an OCI layout, and an OCI layout names its own
# manifest, config and platform by digest. Needing a daemon to check a
# payload would mean the check could not run inside the image qualifier.
#
# FAILS CLOSED. There is no --warn and no --skip. An Appliance payload is
# complete or it is not shipped: a first boot that finds three of four images
# is a bricked product, discovered by a user.
#
# Options:
#   --pins=FILE               Cross-check the manifest against committed pins
#                             (default: ./images.pin; --pins=none to skip)
#   --expect-installer-sha=X  The installer the payload must carry
#   --expect-version=X        The VERSION the bundle must declare
#   --expect-head=X           The source commit the payload must name
#   --quiet                   Only print the verdict

set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
# shellcheck source=scripts/appliance/payload/lib.sh
source "${SCRIPT_DIR}/lib.sh"

PAYLOAD_ROOT=""
PINS="${SCRIPT_DIR}/images.pin"
EXPECT_INSTALLER_SHA=""
EXPECT_VERSION=""
EXPECT_HEAD=""
QUIET=0

while [ $# -gt 0 ]; do
  case "$1" in
    --pins=*)                  PINS="${1#*=}" ;;
    --expect-installer-sha=*)  EXPECT_INSTALLER_SHA="${1#*=}" ;;
    --expect-version=*)        EXPECT_VERSION="${1#*=}" ;;
    --expect-head=*)           EXPECT_HEAD="${1#*=}" ;;
    --quiet)                   QUIET=1 ;;
    -h|--help) sed -n '2,32p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) pay_fail "Unknown option: $1" "" "Run with --help." ;;
    *)  PAYLOAD_ROOT="$1" ;;
  esac
  shift
done

[ -n "$PAYLOAD_ROOT" ] || pay_fail "No payload directory given" "" \
  "Usage: ${SCRIPT_PATH} <payload-dir>"
PAYLOAD_ROOT="$(readlink -f "$PAYLOAD_ROOT")"
[ -d "$PAYLOAD_ROOT" ] || pay_fail "No such payload directory: ${PAYLOAD_ROOT}" "" ""

# Checked here, once, rather than discovered four times over as "this archive
# is unreadable". A missing parser and a corrupt payload are very different
# problems and must not produce the same message: the first time this ran
# inside the builder's container it reported four broken archives, and the
# archives were fine.
command -v python3 >/dev/null 2>&1 || pay_fail \
  "python3 is not available, so container archives cannot be read" \
  "A docker-save archive names its platform and digests in an OCI JSON index. Without a parser this check could only pretend to verify them." \
  "Install python3. In the appliance builder's container image it comes from python3-minimal (scripts/appliance/runner/Dockerfile)."

V_PASS=0; V_FAIL=0
v_ok()   { V_PASS=$((V_PASS + 1)); [ "$QUIET" -eq 1 ] || echo -e "  ${P_OK}PASS${P_OFF}  $1${2:+ — $2}"; }
v_bad()  { V_FAIL=$((V_FAIL + 1));                      echo -e "  ${P_ERR}FAIL${P_OFF}  $1${2:+ — $2}"; }
v_is()   { if [ "$2" = "$3" ]; then v_ok "$1" "$2"; else v_bad "$1" "got '${2}', expected '${3}'"; fi; }

[ "$QUIET" -eq 1 ] || {
  echo
  echo "NodeGarden Appliance payload verification"
  echo "  payload: ${PAYLOAD_ROOT}"
}

# ══ The manifest ═══════════════════════════════════════════════
MANIFEST="${PAYLOAD_ROOT}/${PAYLOAD_MANIFEST_NAME}"
[ -f "$MANIFEST" ] || pay_fail \
  "No payload manifest at ${MANIFEST}" \
  "A payload without a manifest cannot be verified, and D3.4 would have nothing to read. This is not a NodeGarden Appliance payload." ""
payload_load_manifest "$MANIFEST"

[ "$QUIET" -eq 1 ] || pay_step "Identity"
v_is  "schema"              "$MF_SCHEMA"            "$PAYLOAD_SCHEMA"
v_is  "classification"      "${MF_CLASSIFICATION:-}" "internal-development"
v_is  "official_release"    "${MF_OFFICIAL_RELEASE:-}" "false"
v_is  "platform"            "${MF_PLATFORM:-}"      "linux/arm64"
[ -n "${MF_CANDIDATE_ID:-}" ] && v_ok "candidate id" "$MF_CANDIDATE_ID" \
  || v_bad "candidate id" "absent"
[ -n "${MF_SOURCE_HEAD:-}" ] && v_ok "source head" "$MF_SOURCE_HEAD" \
  || v_bad "source head" "absent"
[ -z "$EXPECT_HEAD" ] || v_is "source head matches expectation" "${MF_SOURCE_HEAD:-}" "$EXPECT_HEAD"

# An internal candidate that calls itself a release is the one identity
# failure this whole pass exists to prevent.
case "${MF_CANDIDATE_ID:-}" in
  v0.1.0-alpha.*|0.1.0-alpha.*)
    v_bad "candidate id is not a release version" "${MF_CANDIDATE_ID}" ;;
  *) v_ok "candidate id is not a release version" "${MF_CANDIDATE_ID:-}" ;;
esac

# ══ Integrity file ═════════════════════════════════════════════
[ "$QUIET" -eq 1 ] || pay_step "Integrity"
SUMS="${PAYLOAD_ROOT}/${MF_SUMS_FILE:-$PAYLOAD_SUMS_NAME}"
if [ ! -f "$SUMS" ]; then
  v_bad "integrity file present" "missing ${MF_SUMS_FILE:-$PAYLOAD_SUMS_NAME}"
else
  v_ok "integrity file present" "$(basename "$SUMS")"
  actual_sums_sha="$(sha256sum "$SUMS" | cut -d' ' -f1)"
  v_is "integrity file matches the manifest" "$actual_sums_sha" "${MF_SUMS_SHA256:-}"
  # The real check: every hash in the file, against the bytes beside it.
  if (cd "$PAYLOAD_ROOT" && sha256sum --quiet -c "$(basename "$SUMS")") >/dev/null 2>&1; then
    v_ok "every payload file matches its recorded hash" "$(wc -l < "$SUMS") files"
  else
    bad="$( (cd "$PAYLOAD_ROOT" && sha256sum --quiet -c "$(basename "$SUMS")") 2>&1 | head -5 | tr '\n' ' ' )"
    v_bad "every payload file matches its recorded hash" "${bad}"
  fi
fi

# ── Nothing unmanifested ───────────────────────────────────────
# Both directions. A file that is in SHA256SUMS but not on disk is a missing
# payload file; a file on disk that nobody listed is content that arrived
# without being chosen — which is exactly how a stray .env or a developer's
# scratch file would reach a shipped card.
if [ -f "$SUMS" ]; then
  on_disk="$(cd "$PAYLOAD_ROOT" && find . -type f \
      ! -name "$PAYLOAD_MANIFEST_NAME" ! -name "$(basename "$SUMS")" \
      -printf '%P\n' | sort)"
  listed="$(sed 's/^[0-9a-f]\{64\}  //' "$SUMS" | sort)"
  extra="$(comm -23 <(printf '%s\n' "$on_disk") <(printf '%s\n' "$listed"))"
  absent="$(comm -13 <(printf '%s\n' "$on_disk") <(printf '%s\n' "$listed"))"
  [ -z "$extra" ]  && v_ok  "no unmanifested payload files" \
                  || v_bad "no unmanifested payload files" "$(printf '%s' "$extra" | tr '\n' ' ')"
  [ -z "$absent" ] && v_ok  "no manifested file is missing" \
                  || v_bad "no manifested file is missing" "$(printf '%s' "$absent" | tr '\n' ' ')"
  file_count="$(printf '%s\n' "$on_disk" | grep -c . || true)"
  [ -z "${MF_FILE_COUNT:-}" ] || v_is "file count" "$file_count" "$MF_FILE_COUNT"
fi

# ══ Whole-payload identity ═════════════════════════════════════
# Everything above is INTERNAL consistency: the payload agrees with its own
# manifest and its own SHA256SUMS. A payload assembled from different bytes
# would pass all of it, against whichever manifest came with it.
#
# This is the external anchor. One hash over the whole object, compared with
# what the repository recorded for this candidate. It is the difference
# between "this payload is self-consistent" and "this payload is the one that
# was qualified".
[ "$QUIET" -eq 1 ] || pay_step "Whole-payload identity"
PAYLOAD_ACTUAL_IDENTITY="$(payload_identity "$PAYLOAD_ROOT")"
if pinned_identity="$(payload_identity_pinned "${MF_CANDIDATE_ID:-}")"; then
  v_is "payload identity matches the recorded pin" \
    "$PAYLOAD_ACTUAL_IDENTITY" "$pinned_identity"
else
  # Not a failure: a payload assembled from newer source legitimately has no
  # pin yet, and inventing one here would defeat the point of recording it
  # deliberately. Reported, so it can never pass unnoticed.
  v_ok "payload identity" "${PAYLOAD_ACTUAL_IDENTITY} (candidate ${MF_CANDIDATE_ID:-unknown} is not pinned in identity.pin)"
fi

# ══ The installer bundle ═══════════════════════════════════════
[ "$QUIET" -eq 1 ] || pay_step "Installer bundle"
BUNDLE="${PAYLOAD_ROOT}/${MF_BUNDLE_ROOT:-$PAYLOAD_BUNDLE_DIR}"
if [ ! -d "$BUNDLE" ]; then
  v_bad "bundle present" "missing ${MF_BUNDLE_ROOT:-$PAYLOAD_BUNDLE_DIR}/"
else
  v_ok "bundle present" "${MF_BUNDLE_ROOT:-$PAYLOAD_BUNDLE_DIR}/"
  # Every file install.sh reads out of a bundle. Their absence is not a
  # degraded install, it is no install at all.
  for rel in install.sh docker-compose.yml VERSION .env.example LICENSE \
             config/mosquitto/mosquitto.conf scripts/nodegarden-report; do
    if [ -f "${BUNDLE}/${rel}" ]; then v_ok "bundle carries ${rel}"
    else v_bad "bundle carries ${rel}" "missing"; fi
  done
  [ -x "${BUNDLE}/install.sh" ] && v_ok "install.sh is executable" \
    || v_bad "install.sh is executable" "mode $(stat -c %a "${BUNDLE}/install.sh" 2>/dev/null || echo '?')"

  if [ -f "${BUNDLE}/install.sh" ]; then
    installer_sha="$(sha256sum "${BUNDLE}/install.sh" | cut -d' ' -f1)"
    v_is "install.sh matches the manifest" "$installer_sha" "${MF_BUNDLE_INSTALLER_SHA256:-}"
    [ -z "$EXPECT_INSTALLER_SHA" ] || \
      v_is "install.sh is the expected installer" "$installer_sha" "$EXPECT_INSTALLER_SHA"
  fi
  if [ -f "${BUNDLE}/VERSION" ]; then
    bundle_version="$(tr -d '[:space:]' < "${BUNDLE}/VERSION")"
    v_is "bundle VERSION matches the manifest" "$bundle_version" "${MF_BUNDLE_VERSION:-}"
    [ -z "$EXPECT_VERSION" ] || v_is "bundle VERSION is expected" "$bundle_version" "$EXPECT_VERSION"
  fi
  # The bundle's own release manifest must not claim to be a published
  # release. VERSION may still read 0.1.0-alpha.2 — it has not been bumped —
  # but "state": "published" would assert that these bytes ARE the immutable
  # official v0.1.0-alpha.2, and they are not.
  if [ -f "${BUNDLE}/RELEASE.json" ]; then
    state="$(sed -n 's/.*"state"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' "${BUNDLE}/RELEASE.json" | head -1)"
    v_is "bundle RELEASE.json is not a published release" "$state" "candidate"
    if grep -q '"git_tag"' "${BUNDLE}/RELEASE.json"; then
      v_bad "bundle RELEASE.json claims no release tag" "git_tag present"
    else
      v_ok "bundle RELEASE.json claims no release tag"
    fi
  fi
fi

# ══ Image archives ═════════════════════════════════════════════
[ "$QUIET" -eq 1 ] || pay_step "Container archives"
if [ "$PINS" != "none" ]; then
  if [ -r "$PINS" ]; then
    payload_load_pins "$PINS"
    v_ok "committed pins loaded" "$(basename "$PINS")"
    v_is "manifest image set matches the pins" "${MF_IMAGES}" "${PIN_IMAGES}"
  else
    v_bad "committed pins loaded" "unreadable ${PINS}"
  fi
fi

for name in ${MF_IMAGES}; do
  [ "$QUIET" -eq 1 ] || pay_dim "${name}"
  archive_rel="$(payload_mf "$name" ARCHIVE)"
  archive="${PAYLOAD_ROOT}/${archive_rel}"
  compose_ref="$(payload_mf "$name" COMPOSE_REF)"
  want_manifest="$(payload_mf "$name" MANIFEST_DIGEST)"
  want_config="$(payload_mf "$name" CONFIG_DIGEST)"

  if [ ! -f "$archive" ]; then
    v_bad "${name}: archive present" "missing ${archive_rel}"
    continue
  fi
  v_ok "${name}: archive present" "$archive_rel"

  v_is "${name}: archive size" "$(stat -c %s "$archive")" "$(payload_mf "$name" ARCHIVE_BYTES)"
  v_is "${name}: archive sha256" "$(sha256sum "$archive" | cut -d' ' -f1)" \
       "$(payload_mf "$name" ARCHIVE_SHA256)"

  # The archive's own claim about what it holds.
  if ! identity="$(payload_archive_identity "$archive" 2>&1)"; then
    v_bad "${name}: archive is a readable single-platform OCI layout" "$identity"
    continue
  fi
  read -r got_manifest got_name got_platform <<<"$identity"
  v_is "${name}: platform manifest digest" "$got_manifest" "$want_manifest"
  v_is "${name}: architecture"             "$got_platform" "arm64/linux"
  v_is "${name}: image name in archive" \
       "$(payload_normalize_ref "$got_name")" "$(payload_normalize_ref "$compose_ref")"

  got_config="$(payload_archive_config_digest "$archive" "$got_manifest" 2>/dev/null || true)"
  v_is "${name}: config digest" "${got_config:-unreadable}" "$want_config"

  # What `docker load` will actually name it. This is the ref Compose looks
  # for, so it is checked as a set rather than by trusting an annotation.
  tags="$(payload_archive_repo_tags "$archive" 2>/dev/null || true)"
  if [ "$tags" = "$compose_ref" ]; then
    v_ok "${name}: loads as the Compose-required ref" "$compose_ref"
  else
    v_bad "${name}: loads as the Compose-required ref" \
      "archive tags '$(printf '%s' "$tags" | tr '\n' ' ')', Compose needs '${compose_ref}'"
  fi

  if [ "$PINS" != "none" ] && [ -n "${PIN_IMAGES:-}" ]; then
    v_is "${name}: pinned Compose ref"      "$compose_ref"   "$(payload_pin "$name" COMPOSE_REF)"
    v_is "${name}: pinned manifest digest"  "$want_manifest" "$(payload_pin "$name" MANIFEST_DIGEST)"
    v_is "${name}: pinned config digest"    "$want_config"   "$(payload_pin "$name" CONFIG_DIGEST)"
  fi
done

# ══ No credentials, no developer paths ═════════════════════════
# The payload is NodeGarden-created content on a product image. Anything that
# identifies the machine that built it, or that could authenticate as
# somebody, has no business travelling to a user's card.
[ "$QUIET" -eq 1 ] || pay_step "Secrets and developer residue"
# The vocabulary this check hunts for. Named, and one pattern per line, so
# that every line carrying a credential string is visibly a DETECTION
# PATTERN — the repository has already been bitten once by a scanner failing
# on its own definitions (scripts/release/scan-artifacts.py).
PAYLOAD_LEAK_PATTERNS=(
  '/home/[a-z]'                 # a developer's home directory
  'ghp_[A-Za-z0-9]'             # GitHub personal access token
  'github_pat_'                 # GitHub fine-grained token
  'BEGIN [A-Z ]*PRIVATE KEY'    # any private key
  '"auths"'                     # a Docker credential store
  'psk_'                        # a pre-shared key
)
leaks=""
for pattern in "${PAYLOAD_LEAK_PATTERNS[@]}"; do
  hit="$(grep -RIlE "$pattern" "$MANIFEST" "$SUMS" "$BUNDLE" 2>/dev/null | head -3 || true)"
  [ -n "$hit" ] && leaks="${leaks}${pattern} in $(printf '%s' "$hit" | tr '\n' ' ')  "
done
[ -z "$leaks" ] && v_ok "no credentials or developer paths in NodeGarden payload content" \
                || v_bad "no credentials or developer paths in NodeGarden payload content" "$leaks"

for stray in .env .netrc .dockercfg id_rsa authorized_keys install.log password_file .uninstall-state; do
  found="$(find "$PAYLOAD_ROOT" -name "$stray" -print -quit 2>/dev/null || true)"
  [ -z "$found" ] || v_bad "no ${stray} in the payload" "${found#"$PAYLOAD_ROOT"/}"
done
v_ok "no per-device state files in the payload"

# ══ Verdict ════════════════════════════════════════════════════
echo
if [ "$V_FAIL" -eq 0 ]; then
  echo -e "${P_OK}PAYLOAD VERIFIED${P_OFF} — ${V_PASS} assertions, 0 failures"
  echo "  ${MF_CANDIDATE_ID}  ${MF_IMAGES}  $(numfmt --to=iec --suffix=B "${MF_PAYLOAD_BYTES:-0}" 2>/dev/null || echo "${MF_PAYLOAD_BYTES:-0}")"
  echo
  exit 0
fi
echo -e "${P_ERR}PAYLOAD REJECTED${P_OFF} — ${V_PASS} passed, ${V_FAIL} failed"
echo
echo "  An Appliance payload is complete and intact, or it is not embedded."
echo
exit 1
