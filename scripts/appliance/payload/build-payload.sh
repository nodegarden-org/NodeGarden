#!/usr/bin/env bash
#
# build-payload.sh — assemble the NodeGarden Appliance embedded payload.
#
#   scripts/appliance/payload/build-payload.sh
#
# Produces the directory an Appliance image carries: the current installer
# bundle plus one offline-loadable ARM64 archive per Compose-required image,
# with a manifest and per-file integrity metadata.
#
#   payload/
#     APPLIANCE_PAYLOAD          what this is, and what it contains
#     SHA256SUMS                 every file, hashed
#     bundle/                    the installer bundle, extracted
#     images/                    four docker-load archives, linux/arm64
#
# THIS IS NOT AN INSTALLATION, AND IT IS NOT A RELEASE.
#
# Nothing here installs NodeGarden, generates a credential, or publishes
# anything. The payload is an immutable INPUT that D3.4 consumes on first
# boot. VERSION still reads 0.1.0-alpha.2 because VERSION has not been
# bumped, but the manifest says plainly that this is an internal development
# candidate built from a source tree newer than v0.1.0-alpha.2 — see
# CANDIDATE_ID, CLASSIFICATION and OFFICIAL_RELEASE in the manifest.
#
# WHY THIS RUNS OUTSIDE THE IMAGE
#
# Acquisition needs a Docker daemon and, for third-party images, a network.
# The image builder runs as root with the future Appliance rootfs mounted.
# Doing acquisition there would mean authenticating from inside the thing
# being shipped. So the split is absolute:
#
#   build-payload.sh   acquires and verifies, outside any image rootfs
#   the image builder  copies an already-verified directory, and nothing else
#
# NO REGISTRY CREDENTIALS ARE USED OR PRODUCED. Hub and Frontend come from
# a local OCI layout in dist/oci/ holding the published alpha.2 release
# objects, proven against their pinned index before anything is loaded; the
# two third-party images are public. Nothing reads ~/.docker/config.json and
# nothing writes a credential into the payload.
#
# Options:
#   --output=DIR      Where to assemble
#                     (default: <builder-root>/payloads/<candidate-id>)
#   --pins=FILE       Image pins (default: ./images.pin)
#   --force           Replace an existing payload directory
#   --allow-dirty     Assemble from a tree with uncommitted tracked changes
#   --skip-load-proof Skip the disposable-daemon load proof (NOT for staging)

set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
# shellcheck source=scripts/appliance/payload/lib.sh
source "${SCRIPT_DIR}/lib.sh"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../../.." && pwd)"

OUTPUT_DIR=""
PINS="${SCRIPT_DIR}/images.pin"
FORCE=0
ALLOW_DIRTY=0
SKIP_LOAD_PROOF=0

while [ $# -gt 0 ]; do
  case "$1" in
    --output=*)        OUTPUT_DIR="${1#*=}" ;;
    --pins=*)          PINS="${1#*=}" ;;
    --force)           FORCE=1 ;;
    --allow-dirty)     ALLOW_DIRTY=1 ;;
    --skip-load-proof) SKIP_LOAD_PROOF=1 ;;
    -h|--help) sed -n '2,42p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) pay_fail "Unknown option: $1" "" "Run with --help." ;;
  esac
  shift
done

BUILDER_ROOT="${NODEGARDEN_APPLIANCE_DIR:-${HOME}/.cache/nodegarden/appliance}"
# OUTPUT_DIR is settled below, once this payload knows its own candidate id.
# It used to default to <builder-root>/payload — one fixed, mutable directory
# whose name said nothing about what was in it, so "the payload" meant
# "whichever composition was assembled there last". On this developer's disk
# that directory held a dirty candidate for weeks while every qualified image
# was built from a hand-made sibling. The default is now named after the
# composition, and the image builder selects by identity rather than by path.
WORK_DIR="${BUILDER_ROOT}/payload-work"

# ══ Source identity ════════════════════════════════════════════
pay_step "Source"
command -v git >/dev/null 2>&1 || pay_fail "git is not available" \
  "A payload records the commit it was assembled from." ""
SOURCE_HEAD="$(git -C "$REPO_ROOT" rev-parse HEAD)"
SOURCE_SHORT="$(git -C "$REPO_ROOT" rev-parse --short HEAD)"
SOURCE_VERSION="$(tr -d '[:space:]' < "${REPO_ROOT}/VERSION")"

# ── Is the payload reproducible from a commit? ─────────────────
# The blanket question "is the tree dirty" is the wrong one. This pass edits
# builder tooling, and tooling is not payload: what must match a commit is
# every file that actually TRAVELS to a user's card, because the manifest
# records install.sh's hash as "the current installer" and an Appliance
# nobody can rebuild is not evidence of anything.
#
# So the check is exactly the files scripts/release/bundle.manifest copies
# from the checkout. A modified one is a hard failure. A dirty tree that
# leaves all of them alone is recorded honestly and allowed: the payload's
# bytes are still reproducible from HEAD plus the pins.
SOURCE_DIRTY=false
git -C "$REPO_ROOT" diff --quiet HEAD -- 2>/dev/null || SOURCE_DIRTY=true

BUNDLE_INPUTS=()
while read -r origin _mode source _dest; do
  case "${origin:-}" in ""|\#*) continue ;; esac
  [ "$origin" = "repo" ] && BUNDLE_INPUTS+=("$source")
done < "${REPO_ROOT}/scripts/release/bundle.manifest"
[ "${#BUNDLE_INPUTS[@]}" -gt 0 ] || pay_fail \
  "scripts/release/bundle.manifest lists no files to copy from the checkout" \
  "That file IS the bundle; an empty allow-list means the payload tooling is reading the wrong thing." ""

if ! git -C "$REPO_ROOT" diff --quiet HEAD -- "${BUNDLE_INPUTS[@]}" 2>/dev/null; then
  changed="$(git -C "$REPO_ROOT" diff --name-only HEAD -- "${BUNDLE_INPUTS[@]}" | tr '\n' ' ')"
  [ "$ALLOW_DIRTY" -eq 1 ] || pay_fail \
    "Files that travel inside the payload have uncommitted changes" \
    "Modified: ${changed}
  The payload is copied from the working tree and its install.sh hash is recorded as the current installer. Assembled from these bytes, that claim names content no commit contains, and nobody could rebuild this payload from source." \
    "Commit them first, or accept an unreproducible candidate deliberately:
      ${SCRIPT_PATH} --allow-dirty"
  pay_warn "Payload content differs from HEAD: ${changed}"
fi

pay_ok "HEAD ${SOURCE_SHORT} — NodeGarden ${SOURCE_VERSION}"
if [ "$SOURCE_DIRTY" = "true" ]; then
  pay_warn "The working tree has uncommitted changes to tracked files"
  pay_dim "None of them are files the payload carries — every bundled file matches HEAD."
  pay_dim "Recorded as SOURCE_DIRTY=true, and the candidate id says so."
fi

# ── The candidate's own identity ───────────────────────────────
# Not a version, and deliberately not shaped like one. An artifact named
# 0.1.0-alpha.2 would be indistinguishable from the immutable official
# release, whose install.sh predates the entire D3.1 Appliance contract.
CANDIDATE_ID="d3.3-${SOURCE_SHORT}"
[ "$SOURCE_DIRTY" = "true" ] && CANDIDATE_ID="${CANDIDATE_ID}-dirty"
pay_ok "Candidate: ${CANDIDATE_ID} (internal development — not a release)"

# One composition, one directory, named after the composition. Two payloads
# assembled from different sources can no longer land on the same path, and
# the existing --force check below still stops one from silently replacing
# another that shares a candidate id.
[ -n "$OUTPUT_DIR" ] || OUTPUT_DIR="${BUILDER_ROOT}/payloads/${CANDIDATE_ID}"

payload_load_pins "$PINS"
pay_ok "Pins: $(basename "$PINS") — ${PIN_IMAGES}"
[ "$PIN_PLATFORM" = "linux/arm64" ] || pay_fail \
  "The pins declare PLATFORM=${PIN_PLATFORM}" \
  "D3.3 assembles a Raspberry Pi 4 payload; another platform is a different product." ""

# ══ Output policy ══════════════════════════════════════════════
if [ -e "$OUTPUT_DIR" ] && [ "$FORCE" -ne 1 ]; then
  pay_fail "A payload already exists at ${OUTPUT_DIR}" \
    "It is not silently replaced: an image may have been built from it, and a payload that changes underneath its own manifest is not evidence of anything." \
    "Inspect it, or replace it deliberately:
      ${SCRIPT_PATH} --force"
fi

rm -rf "$WORK_DIR"
mkdir -p "${WORK_DIR}/stage/${PAYLOAD_BUNDLE_DIR}" "${WORK_DIR}/stage/${PAYLOAD_IMAGES_DIR}" "${WORK_DIR}/dist"
STAGE="${WORK_DIR}/stage"

# ══ The installer bundle ═══════════════════════════════════════
# Assembled by the EXISTING release tooling, not by a second implementation.
# scripts/release/bundle.manifest is the allow-list that decides what may
# reach a user's machine; a payload that built its own bundle would be a
# second answer to that question, free to drift from the first.
#
# NODEGARDEN_DIST_DIR redirects the release tooling's output into this
# builder's workspace, so assembling a candidate cannot overwrite the
# retained v0.1.0-alpha.2 release artifacts in dist/.
pay_step "Installer bundle"
export NODEGARDEN_DIST_DIR="${WORK_DIR}/dist"

# A candidate manifest, deliberately with no image digests. The generator
# would happily record dist/images.json here, but those digests belong to
# images built at b6f2525 while this manifest records HEAD — writing them
# under this git_sha would imply they were built from it. The exact image
# provenance lives in the outer payload manifest, where it can be stated in
# full, with the commit the images really came from.
python3 "${REPO_ROOT}/scripts/release/generate-release-manifest.py" \
    --state candidate --output "${NODEGARDEN_DIST_DIR}/RELEASE.json" >/dev/null || pay_fail \
  "Could not generate a candidate release manifest" \
  "The bundle carries RELEASE.json, so it cannot be built before one exists." ""

BUNDLE_TARBALL="$(bash "${REPO_ROOT}/scripts/release/build-bundle.sh" | tail -1)"
[ -f "$BUNDLE_TARBALL" ] || pay_fail "build-bundle.sh produced no archive" "" ""
pay_ok "$(basename "$BUNDLE_TARBALL") ($(du -h "$BUNDLE_TARBALL" | cut -f1))"

# Extracted rather than carried as a tarball. Every file is then covered
# individually by SHA256SUMS, and the image qualifier can read install.sh's
# hash straight out of the mounted image instead of unpacking an archive
# inside it.
tar -xzf "$BUNDLE_TARBALL" -C "${WORK_DIR}" || pay_fail "Could not extract the bundle" "" ""
BUNDLE_SRC="${WORK_DIR}/nodegarden-${SOURCE_VERSION}"
[ -d "$BUNDLE_SRC" ] || pay_fail \
  "The bundle did not extract to nodegarden-${SOURCE_VERSION}/" "" ""
cp -a "${BUNDLE_SRC}/." "${STAGE}/${PAYLOAD_BUNDLE_DIR}/"

# ── The installer must be THIS installer ───────────────────────
# The one substitution this whole pass exists to prevent. The official
# v0.1.0-alpha.2 bundle carries an install.sh from before D3.1: no
# networkless waiting, no no-console appliance addressing, no real Avahi
# verification, no all-images-local semantics. Embedding it would produce an
# Appliance that cannot complete a first boot.
BUNDLE_INSTALLER_SHA="$(sha256sum "${STAGE}/${PAYLOAD_BUNDLE_DIR}/install.sh" | cut -d' ' -f1)"
HEAD_INSTALLER_SHA="$(sha256sum "${REPO_ROOT}/install.sh" | cut -d' ' -f1)"
[ "$BUNDLE_INSTALLER_SHA" = "$HEAD_INSTALLER_SHA" ] || pay_fail \
  "The bundled install.sh is not the current installer" \
  "bundled: ${BUNDLE_INSTALLER_SHA}
  current: ${HEAD_INSTALLER_SHA}
  An Appliance payload must carry the D3.1-qualified installer. A stale one produces an image that cannot finish its own first boot." ""
pay_ok "install.sh is current HEAD's (${BUNDLE_INSTALLER_SHA:0:16}…)"

BUNDLE_VERSION="$(tr -d '[:space:]' < "${STAGE}/${PAYLOAD_BUNDLE_DIR}/VERSION")"
[ "$BUNDLE_VERSION" = "$SOURCE_VERSION" ] || pay_fail \
  "The bundle declares VERSION ${BUNDLE_VERSION}, the source says ${SOURCE_VERSION}" "" ""
BUNDLE_RELEASE_STATE="$(sed -n 's/.*"state"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' \
  "${STAGE}/${PAYLOAD_BUNDLE_DIR}/RELEASE.json" | head -1)"
[ "$BUNDLE_RELEASE_STATE" = "candidate" ] || pay_fail \
  "The bundle's RELEASE.json says state='${BUNDLE_RELEASE_STATE}'" \
  "An internal candidate must not carry a manifest asserting it is the published v${SOURCE_VERSION}." ""
pay_ok "RELEASE.json: candidate, VERSION ${BUNDLE_VERSION}, git_sha ${SOURCE_SHORT}"

# ══ Container archives ═════════════════════════════════════════
pay_step "Container archives"
command -v docker >/dev/null 2>&1 || pay_fail "Docker is not available" \
  "Acquiring exact image content needs a Docker daemon." ""
docker info >/dev/null 2>&1 || pay_fail "The Docker daemon is not responding" "" ""

DIND_IMAGE="docker:29.7.2-dind"
STAGING_NAME="ng-payload-staging-$$"

# Ordered: the daemon dies before its workspace does. WORK_DIR holds the
# bind-mounted /out the staging daemon writes archives into, and pulling that
# directory out from under a live dockerd is how a teardown turns into a
# second failure.
cleanup_staging() {
  local rc=$?
  # docker:dind declares VOLUME /var/lib/docker, so this container owns an
  # ANONYMOUS volume holding every layer it acquired — hundreds of megabytes.
  # `docker rm -f` deletes the container and leaves that volume dangling in
  # the developer's Docker, which is precisely the state this script promises
  # never to create. `-v` takes it along.
  #
  # Scoped, deliberately: -v removes only the anonymous volumes of THIS
  # container. It never touches a named volume, never the read-only bind
  # mounts above, and no prune of any kind runs anywhere in this builder.
  docker rm -f -v "$STAGING_NAME" >/dev/null 2>&1 || true
  # The disposable workspace, which until now survived a failed build until
  # the next one overwrote it. Nothing in it is evidence: on success the
  # payload is promoted out of it, and a half-assembled one is worth nothing
  # to anybody. OUTPUT_DIR, the payload cache and previously qualified
  # payloads all live outside it and are never touched here.
  if [ -n "${WORK_DIR:-}" ] && [ "$WORK_DIR" != "/" ]; then
    case "${OUTPUT_DIR}/" in
      "${WORK_DIR}/"*) : ;;   # a --output pointed inside the workspace
      *) rm -rf "$WORK_DIR" ;;
    esac
  fi
  return $rc
}
# An interrupt must terminate preparation. Merely invoking cleanup from an
# INT/TERM trap can return to the interrupted command stream, potentially
# starting more Docker work after we have destroyed the staging daemon.
# EXIT performs the scoped cleanup once on both normal and signal exits.
trap cleanup_staging EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

docker image inspect "$DIND_IMAGE" >/dev/null 2>&1 || {
  pay_info "Fetching ${DIND_IMAGE}"
  docker pull -q "$DIND_IMAGE" >/dev/null || pay_fail "Could not fetch ${DIND_IMAGE}" "" ""
}

# A disposable daemon with its own storage. Acquisition never touches the
# developer's image store: no load into it, no tag in it, and above all no
# prune of it. The containerd snapshotter is enabled because the canonical
# release object is a multi-platform OCI layout, and only that store can hold
# one whole.
pay_info "Starting a disposable acquisition daemon"
docker run -d --name "$STAGING_NAME" --privileged \
  -e DOCKER_TLS_CERTDIR= \
  -v "${REPO_ROOT}/dist/oci:/src/oci:ro" \
  -v "${STAGE}/${PAYLOAD_IMAGES_DIR}:/out" \
  "$DIND_IMAGE" --feature containerd-snapshotter=true >/dev/null || pay_fail \
  "Could not start the acquisition daemon" "" ""

i=0
while [ "$i" -lt 60 ]; do
  docker exec "$STAGING_NAME" docker info >/dev/null 2>&1 && break
  i=$((i + 1)); sleep 1
done
docker exec "$STAGING_NAME" docker info >/dev/null 2>&1 || pay_fail \
  "The acquisition daemon did not come up" "" ""
pay_ok "Acquisition daemon ready (isolated store, $(docker exec "$STAGING_NAME" docker image ls -q | wc -l) images)"

dstage() { docker exec "$STAGING_NAME" "$@"; }

ARCHIVE_NAMES=(); ARCHIVE_SHAS=(); ARCHIVE_BYTES=()
# The index digest each image was PROVEN to come from, recorded in
# APPLIANCE_PAYLOAD. Never copied from the pin: an index nothing compared is
# an empty field, not a claim.
ARCHIVE_INDEXES=()

for name in $PIN_IMAGES; do
  compose_ref="$(payload_pin "$name" COMPOSE_REF)"
  source_kind="$(payload_pin "$name" SOURCE)"
  source_path="$(payload_pin "$name" SOURCE_PATH)"
  want_manifest="$(payload_pin "$name" MANIFEST_DIGEST)"
  want_config="$(payload_pin "$name" CONFIG_DIGEST)"
  want_index="$(payload_pin "$name" INDEX_DIGEST)"
  archive_rel="${PAYLOAD_IMAGES_DIR}/${name}-linux-arm64.tar"
  proven_index=""

  pay_dim "${name} — ${compose_ref}"

  case "$source_kind" in
    oci-layout)
      # The published alpha.2 release object, as an OCI layout on disk.
      # Preferred over any registry: the release pass smoke tested and
      # scanned exactly these bytes, they are proven against the pinned index
      # below, and no network can substitute anything for them. D3.3 never
      # rebuilds an application image.
      [ -d "${REPO_ROOT}/${source_path}" ] || pay_fail \
        "The canonical OCI layout ${source_path} is not present" \
        "Hub and Frontend are reused from the exact published v0.1.0-alpha.2 release images. Without a layout of the pinned index that content is not here — and it must not be recreated by rebuilding, which would produce different bytes under the same version." \
        "Restore ${source_path}, or STOP and report an exact-image acquisition blocker."
      # The directory proven below is the directory loaded: the acquisition
      # daemon sees dist/oci as /src/oci, so any other SOURCE_PATH would
      # verify one layout and load another.
      [ "$source_path" = "dist/oci/${name}" ] || pay_fail \
        "IMAGE_$(printf '%s' "$name" | tr '[:lower:]' '[:upper:]')_SOURCE_PATH is ${source_path}, not dist/oci/${name}" \
        "The acquisition daemon loads ${name} from dist/oci/${name}. A pin naming another directory would have that one verified and this one loaded." \
        "Fix ${PINS}."
      # Proven before it is loaded: the pinned image index, every blob it
      # reaches, and the arm64 manifest and config it resolves to. Loading
      # first and asking the daemon afterwards would accept any layout whose
      # arm64 child happens to match, and record an index nobody compared.
      verified="$(payload_verify_oci_layout "${REPO_ROOT}/${source_path}" "$name")" || exit 1
      proven_index="$(sed -n 's/^INDEX_DIGEST=//p' <<<"$verified")"
      pay_ok "canonical index ${proven_index:0:23}… verified ($(sed -n 's/^BLOBS=//p' <<<"$verified") blobs, $(sed -n 's/^PLATFORMS=//p' <<<"$verified"))"
      dstage sh -c "tar -cf - -C /src/oci/${name} . | docker load" >/dev/null 2>&1 || pay_fail \
        "Could not load the canonical OCI layout for ${name}" "" ""
      # Whatever name the layout carries locally is not the name Compose
      # wants: qualification runs under nodegarden/*, publication under
      # ghcr.io/*. Retagging renames a reference; it cannot change content,
      # and the digest checks below prove that.
      loaded_ref="$(dstage docker image ls --format '{{.Repository}}:{{.Tag}}' | grep "/${name}:" | head -1)"
      [ -n "$loaded_ref" ] || pay_fail "The ${name} layout loaded under no recognisable ref" "" ""
      dstage docker tag "$loaded_ref" "$compose_ref"
      ;;
    registry)
      # Public upstream. Pulled by tag so the archive carries the tag Compose
      # asks for, then held to the pinned digest: the tag chooses the object,
      # the pin decides whether it is acceptable.
      dstage docker pull -q --platform linux/arm64 "$source_path" >/dev/null 2>&1 || pay_fail \
        "Could not pull ${source_path} for linux/arm64" \
        "The third-party image content an Appliance embeds is fetched once, verified against its pin, and never re-resolved by tag afterwards." \
        "Check network access to the registry and re-run."
      [ "$source_path" = "$compose_ref" ] || dstage docker tag "$source_path" "$compose_ref"
      if [ -n "$want_index" ]; then
        got_index="$(dstage docker image inspect "$source_path" \
          --format '{{range .RepoDigests}}{{.}} {{end}}' | tr ' ' '\n' | sed -n 's/.*@//p' | head -1)"
        [ "$got_index" = "$want_index" ] || pay_fail \
          "${compose_ref} no longer resolves to its pinned index digest" \
          "pinned:   ${want_index}
  resolved: ${got_index}
  The upstream tag now points at different content. An Appliance's bytes do not change because somebody republished a tag." \
          "Re-qualify the new content deliberately and update ${PINS}."
        pay_ok "index digest matches the pin"
        proven_index="$got_index"
      fi
      ;;
    *) pay_fail "Unknown SOURCE '${source_kind}' for ${name}" "" "" ;;
  esac

  # The pinned platform manifest, read back out of the store that holds it.
  got_manifest="$(dstage docker image inspect --platform linux/arm64 "$compose_ref" \
                    --format '{{.Id}}' 2>/dev/null || true)"
  [ "$got_manifest" = "$want_manifest" ] || pay_fail \
    "${compose_ref} is not the pinned linux/arm64 content" \
    "pinned:   ${want_manifest}
  acquired: ${got_manifest:-nothing}" \
    "Re-check the pin in ${PINS}. Nothing is embedded that was not pinned."
  got_arch="$(dstage docker image inspect --platform linux/arm64 "$compose_ref" \
                --format '{{.Architecture}}/{{.Os}}')"
  [ "$got_arch" = "arm64/linux" ] || pay_fail \
    "${compose_ref} acquired as ${got_arch}, not arm64/linux" "" ""

  # One archive, one platform, in the format docker load consumes with no
  # extra tool installed on the Appliance. Uncompressed on purpose: the layer
  # blobs inside are already gzip, so an outer gzip buys 1-3% and costs a Pi
  # a decompression pass on first boot. The whole image is xz'd for
  # distribution anyway.
  dstage docker save --platform linux/arm64 -o "/out/$(basename "$archive_rel")" "$compose_ref" \
    || pay_fail "Could not save ${compose_ref}" "" ""

  archive="${STAGE}/${archive_rel}"
  # dockerd writes as root; the payload is root-owned in the image anyway,
  # but it has to be readable here to be hashed and copied.
  docker run --rm -v "${STAGE}/${PAYLOAD_IMAGES_DIR}:/out" "$DIND_IMAGE" \
    sh -c "chown $(id -u):$(id -g) /out/$(basename "$archive_rel") && chmod 644 /out/$(basename "$archive_rel")" \
    >/dev/null 2>&1 || pay_fail "Could not take ownership of $(basename "$archive_rel")" "" ""

  # Verified from the archive file, with no daemon: this is the same check
  # the image qualifier will run against the bytes on the card.
  identity="$(payload_archive_identity "$archive")"
  read -r arc_manifest arc_name arc_platform <<<"$identity"
  [ "$arc_manifest" = "$want_manifest" ] || pay_fail \
    "The ${name} archive holds ${arc_manifest}, not the pinned ${want_manifest}" "" ""
  [ "$arc_platform" = "arm64/linux" ] || pay_fail \
    "The ${name} archive is ${arc_platform}" "" ""
  [ "$(payload_normalize_ref "$arc_name")" = "$(payload_normalize_ref "$compose_ref")" ] || pay_fail \
    "The ${name} archive names ${arc_name}, not ${compose_ref}" \
    "Compose looks the image up by that exact reference; an archive that loads under another name is an image the stack will never find." ""
  # What docker load will actually call it — the legacy manifest.json is the
  # part of the archive the loader reads for tags, so it is the authority on
  # whether Compose will find this image.
  arc_tags="$(payload_archive_repo_tags "$archive")"
  [ "$arc_tags" = "$compose_ref" ] || pay_fail \
    "The ${name} archive would load as '$(printf '%s' "$arc_tags" | tr '\n' ' ')', not ${compose_ref}" "" ""
  arc_config="$(payload_archive_config_digest "$archive" "$arc_manifest")"
  [ "$arc_config" = "$want_config" ] || pay_fail \
    "The ${name} archive's config is ${arc_config}, not the pinned ${want_config}" "" ""

  sha="$(sha256sum "$archive" | cut -d' ' -f1)"
  bytes="$(stat -c %s "$archive")"
  ARCHIVE_NAMES+=("$name"); ARCHIVE_SHAS+=("$sha"); ARCHIVE_BYTES+=("$bytes")
  ARCHIVE_INDEXES+=("$proven_index")
  pay_ok "$(printf '%-10s %s  %s' "$name" "$(numfmt --to=iec --suffix=B "$bytes")" "${arc_manifest:0:23}…")"
done

# -v, for the same reason cleanup_staging gives: the anonymous
# /var/lib/docker volume leaves with the container it belongs to.
#
# The trap stays armed past this point. It is idempotent — removing an
# already-removed container is a no-op it tolerates — and everything still
# ahead (the load proof, verification, promotion) can fail, at which point
# the disposable workspace is exactly what must not be left behind.
docker rm -f -v "$STAGING_NAME" >/dev/null 2>&1 || true
pay_ok "Acquisition daemon destroyed — the developer's Docker state was never touched"

# ══ Integrity metadata ═════════════════════════════════════════
pay_step "Manifest and integrity"
# Written outside the tree being hashed, then moved in. A temporary file
# created inside $STAGE would exist by the time find walked it, and the
# integrity file would list — and then fail on — its own scratch copy.
# The manifest and the sums file are excluded by name rather than by luck of
# ordering: they are the two files that describe the payload, and a file
# cannot record its own hash.
( cd "$STAGE" && find . -type f \
    ! -name "$PAYLOAD_MANIFEST_NAME" ! -name "$PAYLOAD_SUMS_NAME" \
    -printf '%P\n' | LC_ALL=C sort | xargs -r sha256sum ) > "${WORK_DIR}/sums.staged"
mv "${WORK_DIR}/sums.staged" "${STAGE}/${PAYLOAD_SUMS_NAME}"
SUMS_SHA="$(sha256sum "${STAGE}/${PAYLOAD_SUMS_NAME}" | cut -d' ' -f1)"
FILE_COUNT="$(wc -l < "${STAGE}/${PAYLOAD_SUMS_NAME}")"
PAYLOAD_BYTES="$(du -sb "$STAGE" | cut -f1)"
BUNDLE_FILES="$(cd "${STAGE}/${PAYLOAD_BUNDLE_DIR}" && find . -type f | wc -l)"

# ── The manifest writer ────────────────────────────────────────
# Defined once and called twice: a provisional manifest so the load proof
# knows which archives to load, then the final one carrying what the proof
# measured. Two writers would be two answers to "what does this payload say".
CREATED_UTC="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

write_manifest() {
  local load_bytes="$1" measured_on="$2" out="${STAGE}/${PAYLOAD_MANIFEST_NAME}"
  {
    cat <<HDR
# NodeGarden Appliance — embedded payload manifest.
#
# WHAT THIS IS
#   An INTERNAL DEVELOPMENT candidate assembled from source newer than
#   v0.1.0-alpha.2. It is NOT the official v${SOURCE_VERSION} release and must
#   never be described as one. VERSION still reads ${SOURCE_VERSION} because
#   VERSION has not been bumped; CANDIDATE_ID below is this composition's own
#   identity, and it is deliberately not shaped like a version number.
#
# WHAT D3.4 DOES WITH IT
#   Verifies SHA256SUMS, loads every IMAGE_*_ARCHIVE into Docker, checks that
#   the IMAGE_*_COMPOSE_REF values are then present locally, and runs
#   BUNDLE_ROOT/install.sh --mode=appliance. Nothing here is installed yet:
#   at the moment this file is written there is no /opt/nodegarden, no
#   runtime account, no .env and no credential anywhere on the image.
#
# LOAD_BYTES is the disk a load of all four archives really costs, measured
# on a disposable daemon rather than estimated. The image builder sizes the
# root filesystem from it.
#
# Flat KEY=VALUE so a first-boot shell can read it with no jq and no Python.

SCHEMA=${PAYLOAD_SCHEMA}
STAGE=D3.3
CANDIDATE_ID=${CANDIDATE_ID}
CLASSIFICATION=internal-development
OFFICIAL_RELEASE=false
TARGET=rpi4-arm64
PLATFORM=${PIN_PLATFORM}

SOURCE_HEAD=${SOURCE_HEAD}
SOURCE_SHORT=${SOURCE_SHORT}
SOURCE_DIRTY=${SOURCE_DIRTY}
SOURCE_VERSION=${SOURCE_VERSION}
CREATED_UTC=${CREATED_UTC}

BUNDLE_ROOT=${PAYLOAD_BUNDLE_DIR}
BUNDLE_VERSION=${BUNDLE_VERSION}
BUNDLE_INSTALLER=${PAYLOAD_BUNDLE_DIR}/install.sh
BUNDLE_INSTALLER_SHA256=${BUNDLE_INSTALLER_SHA}
BUNDLE_RELEASE_STATE=${BUNDLE_RELEASE_STATE}
BUNDLE_FILES=${BUNDLE_FILES}

SUMS_FILE=${PAYLOAD_SUMS_NAME}
SUMS_SHA256=${SUMS_SHA}
FILE_COUNT=${FILE_COUNT}
PAYLOAD_BYTES=${PAYLOAD_BYTES}
LOAD_BYTES=${load_bytes}
LOAD_BYTES_MEASURED_ON=${measured_on}

IMAGES=${PIN_IMAGES}
HDR
    local i=0 n upper
    for n in "${ARCHIVE_NAMES[@]}"; do
      upper="$(printf '%s' "$n" | tr '[:lower:]' '[:upper:]')"
      printf '\n'
      printf 'IMAGE_%s_COMPOSE_REF=%s\n'      "$upper" "$(payload_pin "$n" COMPOSE_REF)"
      printf 'IMAGE_%s_ARCHIVE=%s/%s-linux-arm64.tar\n' "$upper" "$PAYLOAD_IMAGES_DIR" "$n"
      printf 'IMAGE_%s_ARCHIVE_SHA256=%s\n'   "$upper" "${ARCHIVE_SHAS[$i]}"
      printf 'IMAGE_%s_ARCHIVE_BYTES=%s\n'    "$upper" "${ARCHIVE_BYTES[$i]}"
      printf 'IMAGE_%s_PLATFORM=%s\n'         "$upper" "linux/arm64"
      printf 'IMAGE_%s_INDEX_DIGEST=%s\n'     "$upper" "${ARCHIVE_INDEXES[$i]}"
      printf 'IMAGE_%s_MANIFEST_DIGEST=%s\n'  "$upper" "$(payload_pin "$n" MANIFEST_DIGEST)"
      printf 'IMAGE_%s_CONFIG_DIGEST=%s\n'    "$upper" "$(payload_pin "$n" CONFIG_DIGEST)"
      printf 'IMAGE_%s_SOURCE=%s\n'           "$upper" "$(payload_pin "$n" SOURCE)"
      printf 'IMAGE_%s_PROVENANCE=%s\n'       "$upper" "$(payload_pin "$n" PROVENANCE)"
      i=$((i + 1))
    done
  } > "$out"
}

# ── Load headroom, measured rather than guessed ────────────────
# The image builder sizes the root filesystem from this number, so it is a
# measurement of a real load into a real daemon, not an estimate from archive
# sizes. The classic overlay2 graphdriver unpacks every layer at load time
# and costs far more than the archives do; that larger figure is the one
# D3.4 must have room for.
LOAD_BYTES=0
LOAD_MEASURED_ON="not-measured"
write_manifest 0 "pending"

if [ "$SKIP_LOAD_PROOF" -eq 1 ]; then
  pay_warn "Load proof skipped — this payload must not be staged into an image"
else
  PROOF_JSON="${WORK_DIR}/load-proof.json"
  bash "${SCRIPT_DIR}/prove-offline-load.sh" "$STAGE" --json="$PROOF_JSON" || pay_fail \
    "The payload archives could not be loaded offline" \
    "An Appliance that cannot load its own embedded images has no way to install NodeGarden without a registry, which is the entire point of embedding them." \
    "Fix acquisition before staging anything into an image."
  LOAD_BYTES="$(sed -n 's/.*"load_bytes_worst_case": *\([0-9]*\).*/\1/p' "$PROOF_JSON")"
  LOAD_MEASURED_ON="docker-$(sed -n 's/.*"docker_version": *"\([^"]*\)".*/\1/p' "$PROOF_JSON")-overlay2-graphdriver"
fi

write_manifest "$LOAD_BYTES" "$LOAD_MEASURED_ON"
pay_ok "Manifest written (${FILE_COUNT} files, $(numfmt --to=iec --suffix=B "$PAYLOAD_BYTES"))"

# ══ Verify before publishing the directory ═════════════════════
pay_step "Verification"
bash "${SCRIPT_DIR}/verify-payload.sh" "$STAGE" \
  --pins="$PINS" \
  --expect-installer-sha="$HEAD_INSTALLER_SHA" \
  --expect-version="$SOURCE_VERSION" \
  --expect-head="$SOURCE_HEAD" || pay_fail \
  "The assembled payload did not verify" \
  "Nothing is published from this workspace until it does." ""

# ── Atomic promotion ───────────────────────────────────────────
rm -rf "${OUTPUT_DIR}.replacing"
[ -e "$OUTPUT_DIR" ] && mv "$OUTPUT_DIR" "${OUTPUT_DIR}.replacing"
mkdir -p "$(dirname "$OUTPUT_DIR")"
mv "$STAGE" "$OUTPUT_DIR"
rm -rf "${OUTPUT_DIR}.replacing"
rm -rf "$WORK_DIR"

echo
pay_ok "Payload:      ${OUTPUT_DIR}"
pay_ok "Candidate:    ${CANDIDATE_ID} (internal development — NOT a release)"
pay_ok "Bundle:       NodeGarden ${BUNDLE_VERSION}, install.sh ${BUNDLE_INSTALLER_SHA:0:16}…"
pay_ok "Images:       ${PIN_IMAGES} (linux/arm64)"
pay_ok "Payload size: $(numfmt --to=iec --suffix=B "$PAYLOAD_BYTES")"
pay_ok "Load cost:    $(numfmt --to=iec --suffix=B "$LOAD_BYTES") (measured, ${LOAD_MEASURED_ON})"
echo
pay_info "Stage it into an image with:"
# Selection is by identity. Naming the directory still works and is what a
# freshly assembled, not-yet-pinned candidate needs; --payload-id is what a
# qualified one is built from once identity.pin names it.
pay_info "  scripts/appliance/manage-storage.sh adopt-payload ${OUTPUT_DIR}"
pay_info "  scripts/appliance/build-appliance-image.sh --payload-id=${CANDIDATE_ID}"
echo
