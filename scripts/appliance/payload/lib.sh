#!/usr/bin/env bash
#
# lib.sh — the facts the NodeGarden Appliance payload tooling agrees on.
#
# The payload is the product half of an Appliance image: the installer bundle
# and the four container archives that let a Pi install NodeGarden with no
# registry and no Internet. This file owns three things and nothing else:
#
#   * reading the committed image pins (images.pin) as DATA;
#   * reading and writing the payload manifest (APPLIANCE_PAYLOAD);
#   * the one definition of where the payload lives inside an image.
#
# Sourced, never executed. It deliberately knows nothing about loop devices,
# mounts or chroots: payload acquisition happens OUTSIDE the image rootfs,
# and the privileged image-builder stage only ever copies an already-verified
# directory. That separation is why the builder needs no registry credentials.

PAYLOAD_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC2034  # read by the scripts that source this file
PAYLOAD_DIR="${PAYLOAD_LIB_DIR}"
# shellcheck disable=SC2034
PAYLOAD_PIN_FILE="${PAYLOAD_LIB_DIR}/images.pin"

# ── Where a payload lives inside an Appliance image ────────────
# An OS-owned path, because the image builder owns it and the installed
# NodeGarden instance does not. Deliberately NOT /opt/nodegarden: that path
# belongs to the instance install.sh creates, and stage 90 of the image
# builder fails the build if anything appears there. The payload is an
# immutable input to installation, not a part of the installation.
# shellcheck disable=SC2034
PAYLOAD_IMAGE_ROOT="/usr/lib/nodegarden-appliance/payload"

# The manifest, the integrity file, and the two subtrees. One definition each.
# shellcheck disable=SC2034
PAYLOAD_MANIFEST_NAME="APPLIANCE_PAYLOAD"
# shellcheck disable=SC2034
PAYLOAD_SUMS_NAME="SHA256SUMS"
# shellcheck disable=SC2034
PAYLOAD_BUNDLE_DIR="bundle"
# shellcheck disable=SC2034
PAYLOAD_IMAGES_DIR="images"

# The manifest schema. Bumped when D3.4's reader would have to change.
# shellcheck disable=SC2034
PAYLOAD_SCHEMA="nodegarden-appliance-payload/1"

# ── Output helpers ─────────────────────────────────────────────
# Same visual language as scripts/appliance/lib.sh and scripts/release/lib.sh.
P_OK="\033[0;32m"; P_WARN="\033[0;33m"; P_ERR="\033[0;31m"; P_DIM="\033[0;90m"; P_OFF="\033[0m"
pay_info() { echo "  $*"; }
pay_step() { echo; echo "── $*"; }
pay_ok()   { echo -e "  ${P_OK}✓${P_OFF} $*"; }
pay_warn() { echo -e "  ${P_WARN}!${P_OFF} $*" >&2; }
pay_dim()  { echo -e "  ${P_DIM}$*${P_OFF}"; }

pay_fail() {
  local what="$1" why="${2:-}" fix="${3:-}"
  echo >&2
  echo -e "${P_ERR}✗ ${what}${P_OFF}" >&2
  [ -n "$why" ] && { echo >&2; echo "  ${why}" >&2; }
  [ -n "$fix" ] && { echo >&2; echo "  ${fix}" >&2; }
  echo >&2
  exit 1
}

# ── Flat KEY=VALUE readers ─────────────────────────────────────
# Both images.pin and APPLIANCE_PAYLOAD are flat KEY=VALUE files, read with an
# explicit allow-list rather than `source`. Two reasons, and the second is the
# one that matters:
#
#   A definition file is data. It must not be able to run a command just
#   because it is on disk.
#
#   An unknown key is refused rather than ignored, so a misspelled
#   IMAGE_HUB_MANIFEST_DIGEST cannot silently disable a digest check. Every
#   pin in this system fails closed or it is not a pin.
#
# The manifest is also read by D3.4 from inside the Appliance, where there is
# no Python and no jq — `while IFS= read -r` and `grep` are the whole
# dependency list. That is why the format is flat.

PAYLOAD_PIN_GLOBAL_KEYS=(PLATFORM IMAGES)
PAYLOAD_PIN_IMAGE_KEYS=(
  COMPOSE_REF SOURCE SOURCE_PATH
  INDEX_DIGEST MANIFEST_DIGEST CONFIG_DIGEST PROVENANCE
)
PAYLOAD_PIN_IMAGE_REQUIRED=(COMPOSE_REF SOURCE MANIFEST_DIGEST CONFIG_DIGEST)

payload_pin_key_allowed() {
  local key="$1" images="$2" known name
  for known in "${PAYLOAD_PIN_GLOBAL_KEYS[@]}"; do
    [ "$key" = "$known" ] && return 0
  done
  for name in $images; do
    local upper; upper="$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')"
    for known in "${PAYLOAD_PIN_IMAGE_KEYS[@]}"; do
      [ "$key" = "IMAGE_${upper}_${known}" ] && return 0
    done
  done
  return 1
}

# Populates PIN_<KEY> variables. IMAGES= must be declared before any
# per-image key, so the allow-list can know which image names exist: a pin
# for an image nobody listed is a typo, and a typo that is ignored is a pin
# that verifies nothing.
payload_load_pins() {
  local file="$1" line key value lineno=0 images="" required name upper
  [ -r "$file" ] || pay_fail \
    "Image pin file not readable: ${file}" \
    "The payload tooling has no other record of which container content an Appliance carries." \
    "Check scripts/appliance/payload/images.pin."

  while IFS= read -r line || [ -n "$line" ]; do
    lineno=$((lineno + 1))
    line="${line%%$'\r'}"
    case "$line" in ''|'#'*) continue ;; esac
    if [[ ! "$line" =~ ^([A-Z][A-Z0-9_]*)=(.*)$ ]]; then
      pay_fail "Malformed pin at ${file}:${lineno}" \
        "Expected KEY=VALUE. Read: ${line}" "Fix the pin file."
    fi
    key="${BASH_REMATCH[1]}"; value="${BASH_REMATCH[2]}"
    [ "$key" = "IMAGES" ] && images="$value"
    payload_pin_key_allowed "$key" "$images" || pay_fail \
      "Unknown key '${key}' in ${file}:${lineno}" \
      "Unknown keys are refused rather than ignored, so a misspelled digest key cannot silently disable a pin. If this is a new image, add it to IMAGES= first — IMAGES must be declared before the keys that use it." \
      "Fix the key, or extend PAYLOAD_PIN_IMAGE_KEYS in scripts/appliance/payload/lib.sh."
    printf -v "PIN_${key}" '%s' "$value"
  done < "$file"

  [ -n "${PIN_IMAGES:-}" ] || pay_fail "${file} declares no IMAGES=" "" ""
  [ -n "${PIN_PLATFORM:-}" ] || pay_fail "${file} declares no PLATFORM=" "" ""

  for name in $PIN_IMAGES; do
    upper="$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')"
    for required in "${PAYLOAD_PIN_IMAGE_REQUIRED[@]}"; do
      local -n ref="PIN_IMAGE_${upper}_${required}"
      [ -n "${ref:-}" ] || pay_fail \
        "Pin for '${name}' is missing IMAGE_${upper}_${required}" \
        "The payload tooling refuses to guess any part of an image's identity." \
        "Add it to ${file}."
    done
    payload_assert_digest "$(payload_pin "$name" MANIFEST_DIGEST)" \
      "IMAGE_${upper}_MANIFEST_DIGEST"
    payload_assert_digest "$(payload_pin "$name" CONFIG_DIGEST)" \
      "IMAGE_${upper}_CONFIG_DIGEST"
    local idx; idx="$(payload_pin "$name" INDEX_DIGEST)"
    # A canonical OCI layout is pinned by its image index, and that pin is
    # what APPLIANCE_PAYLOAD later reports as the payload's identity. A
    # layout with no index pin would be loaded on its arm64 manifest alone.
    if [ "$(payload_pin "$name" SOURCE)" = "oci-layout" ] && [ -z "$idx" ]; then
      pay_fail "Pin for '${name}' is missing IMAGE_${upper}_INDEX_DIGEST" \
        "An oci-layout source is the multi-platform release object, identified by its image index. Without the index pin nothing would prove which object was loaded." \
        "Add the canonical index digest to ${file}."
    fi
    [ -z "$idx" ] || payload_assert_digest "$idx" "IMAGE_${upper}_INDEX_DIGEST"
  done
}

# ── Canonical OCI layout identity ──────────────────────────────
# Proves that LAYOUT is exactly the image the pins name, before anything
# loads it: index.json names the pinned image index, that index and every
# blob it reaches hash to their descriptors, and the pinned platform resolves
# to the pinned manifest and config (verify-oci-layout.py). Prints the
# verifier's KEY=VALUE lines; refuses through pay_fail.
#
#   payload_verify_oci_layout dist/oci/hub hub
payload_verify_oci_layout() {
  local layout="$1" name="$2" out
  out="$(python3 -B "${PAYLOAD_LIB_DIR}/verify-oci-layout.py" "$layout" \
          --index="$(payload_pin "$name" INDEX_DIGEST)" \
          --platform="${PIN_PLATFORM}" \
          --manifest="$(payload_pin "$name" MANIFEST_DIGEST)" \
          --config="$(payload_pin "$name" CONFIG_DIGEST)" 2>&1)" || pay_fail \
    "The canonical OCI layout for ${name} is not the pinned image" \
    "${out}
  Nothing was loaded. The pins name one exact multi-platform release object, and a layout that is not it is not used, whatever its arm64 content." \
    "Restore the exact layout for $(payload_pin "$name" INDEX_DIGEST), or STOP and report an exact-image acquisition blocker."
  printf '%s\n' "$out"
}

# Reads one per-image pin: payload_pin hub MANIFEST_DIGEST
payload_pin() {
  local name="$1" key="$2" upper
  upper="$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')"
  local -n ref="PIN_IMAGE_${upper}_${key}"
  printf '%s' "${ref:-}"
}

payload_assert_digest() {
  local value="$1" label="$2"
  [[ "$value" =~ ^sha256:[0-9a-f]{64}$ ]] || pay_fail \
    "${label} is not a sha256 digest" \
    "Read: '${value}'. A pin that cannot be a digest would verify nothing." \
    "Copy the digest from the image's own manifest."
}

payload_assert_sha256() {
  local value="$1" label="$2"
  [[ "$value" =~ ^[0-9a-f]{64}$ ]] || pay_fail \
    "${label} is not a 64-character lowercase sha256" "Read: '${value}'" ""
}

# ── Manifest reader ────────────────────────────────────────────
# The same discipline, for the file D3.4 will read out of the image. Values
# land in MF_<KEY>. Unknown keys are refused here too: a payload manifest
# carrying a field this tooling does not understand is a payload built by
# something else, and it is not going to be guessed at.
PAYLOAD_MANIFEST_GLOBAL_KEYS=(
  SCHEMA STAGE CANDIDATE_ID CLASSIFICATION OFFICIAL_RELEASE
  TARGET PLATFORM
  SOURCE_HEAD SOURCE_SHORT SOURCE_DIRTY SOURCE_VERSION CREATED_UTC
  BUNDLE_ROOT BUNDLE_VERSION BUNDLE_INSTALLER BUNDLE_INSTALLER_SHA256
  BUNDLE_RELEASE_STATE BUNDLE_FILES
  IMAGES SUMS_FILE SUMS_SHA256 FILE_COUNT PAYLOAD_BYTES
  LOAD_BYTES LOAD_BYTES_MEASURED_ON
)
PAYLOAD_MANIFEST_IMAGE_KEYS=(
  COMPOSE_REF ARCHIVE ARCHIVE_SHA256 ARCHIVE_BYTES PLATFORM
  INDEX_DIGEST MANIFEST_DIGEST CONFIG_DIGEST SOURCE PROVENANCE
)

payload_manifest_key_allowed() {
  local key="$1" images="$2" known name upper
  for known in "${PAYLOAD_MANIFEST_GLOBAL_KEYS[@]}"; do
    [ "$key" = "$known" ] && return 0
  done
  for name in $images; do
    upper="$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')"
    for known in "${PAYLOAD_MANIFEST_IMAGE_KEYS[@]}"; do
      [ "$key" = "IMAGE_${upper}_${known}" ] && return 0
    done
  done
  return 1
}

payload_load_manifest() {
  local file="$1" line key value lineno=0 images=""
  [ -r "$file" ] || pay_fail \
    "Payload manifest not readable: ${file}" \
    "Without it nothing can tell what this payload claims to be." ""
  while IFS= read -r line || [ -n "$line" ]; do
    lineno=$((lineno + 1))
    line="${line%%$'\r'}"
    case "$line" in ''|'#'*) continue ;; esac
    if [[ ! "$line" =~ ^([A-Z][A-Z0-9_]*)=(.*)$ ]]; then
      pay_fail "Malformed manifest line at ${file}:${lineno}" \
        "Expected KEY=VALUE. Read: ${line}" ""
    fi
    key="${BASH_REMATCH[1]}"; value="${BASH_REMATCH[2]}"
    [ "$key" = "IMAGES" ] && images="$value"
    payload_manifest_key_allowed "$key" "$images" || pay_fail \
      "Unknown key '${key}' in payload manifest (${file}:${lineno})" \
      "This payload was written by tooling this checkout does not understand." ""
    printf -v "MF_${key}" '%s' "$value"
  done < "$file"
  [ -n "${MF_SCHEMA:-}" ] || pay_fail "${file} declares no SCHEMA=" "" ""
  [ "${MF_SCHEMA}" = "${PAYLOAD_SCHEMA}" ] || pay_fail \
    "Payload manifest schema is '${MF_SCHEMA}', not '${PAYLOAD_SCHEMA}'" \
    "A payload whose schema this tooling does not know is not verified by guessing at it." ""
  [ -n "${MF_IMAGES:-}" ] || pay_fail "${file} declares no IMAGES=" "" ""
}

payload_mf() {
  local name="$1" key="$2" upper
  upper="$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')"
  local -n ref="MF_IMAGE_${upper}_${key}"
  printf '%s' "${ref:-}"
}

# ── Archive content identity ───────────────────────────────────
# `docker save` writes an OCI-layout tar: oci-layout, index.json, a legacy
# manifest.json for compatibility, and the content-addressed blobs. The
# index names the platform manifest by digest, which is what makes an archive
# checkable WITHOUT a Docker daemon — the archive either contains the exact
# qualified manifest digest or it is not the qualified image.
#
# Prints three fields: <manifest-digest> <image-name> <architecture>/<os>
#
# A `docker save` archive is not always a single manifest. Docker Official
# Images carry an ATTESTATION manifest alongside the image — provenance and
# SBOM metadata, referring to the image by `io.containerd.manifest.subject`,
# with no platform of its own. Rejecting an archive for holding one would
# reject every upstream image on Docker Hub. What must be single is the set
# of real PLATFORM manifests: an Appliance archive carries one image, for one
# architecture, and two would mean the platform selection did not happen.
payload_archive_identity() {
  local archive="$1"
  tar -xOf "$archive" index.json 2>/dev/null | python3 -c '
import json, sys

try:
    index = json.load(sys.stdin)
except Exception:
    sys.exit("unreadable index.json")


def is_attestation(entry):
    annotations = entry.get("annotations") or {}
    if "io.containerd.manifest.subject" in annotations:
        return True
    if annotations.get("vnd.docker.reference.type") == "attestation-manifest":
        return True
    platform = entry.get("platform") or {}
    return platform.get("architecture") in (None, "unknown")


images = [m for m in (index.get("manifests") or []) if not is_attestation(m)]
if len(images) != 1:
    sys.exit("archive holds %d platform manifests; an Appliance archive carries "
             "exactly one" % len(images))

entry = images[0]
platform = entry.get("platform") or {}
name = (entry.get("annotations") or {}).get("io.containerd.image.name", "")
print(entry.get("digest", ""), name,
      "%s/%s" % (platform.get("architecture", "?"), platform.get("os", "?")))
'
}

# Docker normalises a bare reference to its fully qualified form, so an
# archive built from `influxdb:1.8.10` records `docker.io/library/influxdb`.
# Compose asks for the short form. Same image, two spellings; comparing them
# as strings would report a mismatch that does not exist.
payload_normalize_ref() {
  local ref="$1"
  ref="${ref#docker.io/library/}"
  ref="${ref#docker.io/}"
  printf '%s' "$ref"
}

# The repo tags `docker load` will create, read out of the legacy
# manifest.json. This is the answer to "will Compose find its image after
# D3.4 has loaded this archive".
payload_archive_repo_tags() {
  local archive="$1"
  tar -xOf "$archive" manifest.json 2>/dev/null | python3 -c '
import json, sys
for entry in json.load(sys.stdin):
    for tag in entry.get("RepoTags") or []:
        print(tag)
'
}

# The config digest named by the archive own manifest blob. Proves the
# archive carries the qualified config, not merely an index that mentions it.
payload_archive_config_digest() {
  local archive="$1" manifest_digest="$2"
  tar -xOf "$archive" "blobs/sha256/${manifest_digest#sha256:}" 2>/dev/null | python3 -c '
import json, sys
print(json.load(sys.stdin)["config"]["digest"])
'
}

# ── Whole-payload identity ─────────────────────────────────────
# D3.6.0 found that the embedded payload has strong INTERNAL hashes — every
# file is in SHA256SUMS, every archive's digests are in the manifest — but no
# single externally anchored name for the payload AS ONE OBJECT. "The payload
# verified" and "the payload is the one that was qualified" were different
# questions, and only the first had an answer.
#
# This is that name: one SHA256 over a canonical document that binds the
# candidate, the manifest, SHA256SUMS, the measured LOAD_BYTES and every file
# in the tree.
#
# WHAT THE DOCUMENT CONTAINS, AND WHY
#
#   nodegarden/appliance-payload-identity/v1
#   candidate <CANDIDATE_ID>      what this composition calls itself
#   load-bytes <N>                the measurement the image is sized from
#   manifest <sha256>             the manifest's own bytes
#   sums <sha256>                 the integrity file's own bytes
#   files <N>
#   <sha256>\t<size>\t<x|->\t<relative path>     one line per file, sorted
#
# NO MTIMES, no owners, no inode numbers, no absolute paths: a copy of a
# payload is the same payload, and an identity that changed when a directory
# was copied would be an identity for the filesystem rather than the product.
# The executable bit IS included — install.sh being executable is a property
# of the payload, not of the machine holding it.
#
# Sorting is by relative path under C collation. The document is UTF-8 with
# LF endings and one trailing newline.
PAYLOAD_IDENTITY_SCHEMA="nodegarden/appliance-payload-identity/v1"
# shellcheck disable=SC2034
PAYLOAD_IDENTITY_PIN_FILE="${PAYLOAD_LIB_DIR}/identity.pin"

payload_identity_document() {
  local dir="$1"
  local manifest="${dir}/${PAYLOAD_MANIFEST_NAME}"
  local sums="${dir}/${PAYLOAD_SUMS_NAME}"
  [ -r "$manifest" ] || pay_fail "No ${PAYLOAD_MANIFEST_NAME} in ${dir}" "" ""
  [ -r "$sums" ] || pay_fail "No ${PAYLOAD_SUMS_NAME} in ${dir}" "" ""

  local candidate load_bytes
  candidate="$(sed -n 's/^CANDIDATE_ID=//p' "$manifest" | head -1)"
  load_bytes="$(sed -n 's/^LOAD_BYTES=//p' "$manifest" | head -1)"
  [ -n "$candidate" ] || pay_fail "${manifest} declares no CANDIDATE_ID" "" ""
  [ -n "$load_bytes" ] || pay_fail "${manifest} declares no LOAD_BYTES" "" ""

  # A payload is regular files in directories, and nothing else. A symlink,
  # a device node or a socket would be skipped by the walk below and would
  # therefore not be covered by the identity at all — an object that is only
  # partly identified is not identified.
  #
  # No pipe here, deliberately. `find … | head` is the trap this repository
  # already knows: under `set -o pipefail` find dies of SIGPIPE once head has
  # enough lines, and the check would abort the run instead of reporting what
  # it found. ../lib.sh has a helper for that, but this library is standalone
  # by design and does not reach into the builder's.
  local irregular
  irregular="$(find "$dir" ! -type f ! -type d -printf '%P\n' 2>/dev/null || true)"
  [ -z "$irregular" ] || pay_fail \
    "The payload tree contains entries that are neither files nor directories" \
    "${irregular}" \
    "A payload identity must cover every byte of the payload. Rebuild it."

  local body count
  body="$(
    cd "$dir" || exit 1
    find . -type f -printf '%P\n' \
      | LC_ALL=C sort \
      | while IFS= read -r rel; do
          [ -n "$rel" ] || continue
          printf '%s\t%s\t%s\t%s\n' \
            "$(sha256sum "$rel" | cut -d' ' -f1)" \
            "$(stat -c %s "$rel")" \
            "$([ -x "$rel" ] && echo x || echo -)" \
            "$rel"
        done
  )"
  count="$(printf '%s\n' "$body" | grep -c . || true)"

  printf '%s\n' "$PAYLOAD_IDENTITY_SCHEMA"
  printf 'candidate\t%s\n' "$candidate"
  printf 'load-bytes\t%s\n' "$load_bytes"
  printf 'manifest\t%s\n' "$(sha256sum "$manifest" | cut -d' ' -f1)"
  printf 'sums\t%s\n' "$(sha256sum "$sums" | cut -d' ' -f1)"
  printf 'files\t%s\n' "$count"
  printf '%s\n' "$body"
}

payload_identity() {
  # `local -` scopes the shell options to this function, so enabling pipefail
  # here cannot leak out to whatever sourced the library.
  #
  # Without pipefail this pipeline REPORTS SUCCESS when the document fails to
  # build: pay_fail exits the left-hand subshell, sha256sum reads what little
  # arrived, and the status of the pipeline is cut's. A malformed payload then
  # produced e3b0c442… — the SHA256 of nothing — and a caller comparing it to
  # a pin would report "a different payload" instead of "not a payload".
  local -
  set -o pipefail
  local digest
  # Captured, not streamed: a failed document must print no hash at all, or a
  # caller that forgot to check the status would read a plausible-looking one.
  digest="$(payload_identity_document "$1" | sha256sum | cut -d' ' -f1)" || return 1
  printf '%s\n' "$digest"
}

# The pin: candidate → identity, one per line, recorded in the repository so
# a payload directory on a developer's disk can be checked against something
# that is not itself on that disk. An unpinned candidate is reported, never
# silently accepted — but it is not an error either, because a payload built
# from newer source legitimately has no pin yet.
payload_identity_pinned() {
  local candidate="$1" file="${2:-$PAYLOAD_IDENTITY_PIN_FILE}" line
  [ -r "$file" ] || return 1
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in ''|'#'*) continue ;; esac
    if [[ "$line" =~ ^([A-Za-z0-9._-]+)[[:space:]]+([0-9a-f]{64})$ ]]; then
      if [ "${BASH_REMATCH[1]}" = "$candidate" ]; then
        printf '%s\n' "${BASH_REMATCH[2]}"
        return 0
      fi
    else
      pay_fail "Malformed payload identity pin: ${line}" \
        "Expected: <candidate-id> <sha256>" ""
    fi
  done < "$file"
  return 1
}
