#!/usr/bin/env bash
#
# release.sh — build a NodeGarden release, or a candidate for one.
#
#   scripts/release/release.sh --candidate     # build and check, publish nothing
#   scripts/release/release.sh --publish       # qualify everything, then publish
#
# ONE PIPELINE, TWO OUTCOMES
# --------------------------
# A candidate and a real release run the same steps in the same order through
# the same scripts. They differ in exactly two places: whether the qualified
# images are promoted to the registry at the very end, and how much the
# manifest is required to know. That is deliberate — two release systems
# would mean the one that runs rarely is the one nobody has tested.
#
# The GitHub Actions release workflow calls this script. It does not
# reimplement it, so what CI publishes is what a maintainer can reproduce and
# inspect locally.
#
# ORDER — EVERYTHING BEFORE THE LAST STEP IS PRIVATE
# --------------------------------------------------
# The whole release is built and qualified locally, and only then does a
# public reference exist:
#
#   1. version / tag / tree validation       (no side effects)
#   2. firmware seed verification            (no side effects)
#   3. invalidate the previous run's outputs (last step that cannot fail)
#   4. build ONE multi-platform OCI object per image, into dist/oci/
#   5. load those exact objects into this machine's image store
#   6. execute them: linux/amd64 smoke, then linux/arm64 smoke
#   7. RELEASE.json
#   8. bundle + source archive + SHA256SUMS
#   9. full validation, including the artifact scan of the qualified images
#  10. publish only: promote the exact qualified bytes  (FIRST public step)
#
# This order is the point of this pass. It used to be step 4 that pushed to
# GHCR, which meant the immutable versioned reference existed — pullable,
# installable — before a single smoke test, before the scan, and before
# validation. Every check that failed after it failed too late to prevent
# anything. Now a failure at any of steps 1-9 leaves the registry untouched.
#
# A wrong VERSION costs a second, not a half-published registry. So does a
# broken arm64 image, a leaked secret, or a bundle that does not match its
# manifest.
#
# Step 3 is where this run stops being able to be confused with the last one.
# dist/ is a persistent directory, so until the previous run's outputs are
# gone a failure in step 4 leaves them sitting there looking current.

set -euo pipefail
# shellcheck source=scripts/release/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

MODE=""
SKIP_IMAGES=0

while [ $# -gt 0 ]; do
  case "$1" in
    --candidate) MODE="candidate"; shift ;;
    --publish)   MODE="publish"; shift ;;
    # Artifacts-only, for iterating on the bundle without rebuilding images.
    # Never valid for a publish: a release records digests of images this run
    # actually produced.
    --skip-images) SKIP_IMAGES=1; shift ;;
    -h|--help) sed -n '2,45p' "$0" | sed 's/^#\{0,1\} \{0,1\}//'; exit 0 ;;
    *) rel_die "unknown option: $1" ;;
  esac
done

[ -n "$MODE" ] || rel_die "choose --candidate or --publish"
[ "$MODE" = "publish" ] && [ "$SKIP_IMAGES" -eq 1 ] && rel_die \
  "--skip-images cannot be combined with --publish"

# ── MODE is what this run DOES; MANIFEST_STATE is what it WRITES ──
# Two vocabularies, deliberately not merged, and translated in exactly one
# place — here.
#
#   MODE            candidate | publish     an operation
#   MANIFEST_STATE  candidate | published   a property of a release manifest
#
# They overlap on "candidate" and diverge on the other value, which is how
# every --publish run came to pass `--state publish` to two tools that accept
# only `candidate` or `published`. Both rejected it, so no release could be
# published at all — the failure that stopped v0.1.0-alpha.1.
#
# It survived because it was written twice, and because the test doubles for
# those tools accepted any --state at all. The translation is now a single
# derivation used by both call sites, and an unmapped MODE is fatal rather
# than passed through to be somebody else's problem.
case "$MODE" in
  candidate) MANIFEST_STATE="candidate" ;;
  publish)   MANIFEST_STATE="published" ;;
  *) rel_die "no manifest state is defined for mode '${MODE}'.
    A release manifest is written as 'candidate' or 'published'. A new mode
    needs a deliberate decision about which of those it produces; it does not
    get to invent a third." ;;
esac

VERSION="$(read_version)"

rel_step "NodeGarden release — ${MODE}"
rel_info "version    ${VERSION}"
rel_info "manifest   ${MANIFEST_STATE}"

# ── 1. Validation that costs nothing ──────────────────────────
validate_version "$VERSION"
rel_ok "VERSION ${VERSION} is a valid Closed Alpha release version"

rel_info "revision   $(git_sha)"
if [ "$MODE" = "publish" ]; then
  require_clean_tree
  rel_ok "working tree is clean"
  require_version_tag "$VERSION"
  rel_ok "tag $(version_tag "$VERSION") points at HEAD"
else
  git_tree_dirty && rel_warn \
    "working tree has uncommitted changes — fine for a candidate, and the
    reason a candidate is not publishable."
fi

# ── 2. Firmware seed ──────────────────────────────────────────
# Verified by generate-release-manifest.py, which refuses to describe a seed
# whose bytes and manifest disagree, whose credentials did not come from the
# example header, or which was exported from a dirty tree.

# ── 3. Invalidate the previous run's final outputs ────────────
# dist/ is a persistent generated-output namespace, and every run before this
# one wrote to it. A release run that dies part-way through therefore used to
# leave the PREVIOUS run's complete output set in place: a RELEASE.json,
# bundle, source archive and SHA256SUMS that agree with one another, verify
# clean under `sha256sum -c`, and describe a commit that is no longer HEAD.
# Nothing downstream could tell that set apart from a current one, because
# every check compared the release against itself.
#
# So the previous run's final outputs stop existing here — before the
# expensive, failure-prone image work, not after it. Whatever step 4 does to
# this run, it cannot leave an old candidate behind looking like a new one.
#
# Deliberately narrow, and deliberately not a `rm -rf dist`: images.json and
# oci/ are image BUILD products rather than final release outputs, and
# --skip-images exists precisely to reuse them. They are kept.
#
# This is a fail-safe, not a transaction. A run that fails midway can still
# leave partial files of its own behind; what it can no longer do is leave a
# complete stale candidate that validates green.
rel_step "Previous release outputs"
stale_outputs=(
  "${DIST_DIR}/RELEASE.json"
  "${DIST_DIR}/SHA256SUMS"
  "${DIST_DIR}/scan-findings.json"
  "${DIST_DIR}/$(bundle_name "$VERSION")"
  "${DIST_DIR}/$(source_archive_name "$VERSION")"
)
invalidated=0
for stale in "${stale_outputs[@]}"; do
  [ -e "$stale" ] || continue
  rm -f "$stale"
  rel_info "removed $(basename "$stale")"
  invalidated=$((invalidated + 1))
done
if [ "$invalidated" -eq 0 ]; then
  rel_ok "no previous release output to invalidate"
else
  rel_ok "${invalidated} previous release output(s) invalidated"
fi
rel_info "kept images.json and oci/ — reusable by --skip-images"

# ── 4. Images ─────────────────────────────────────────────────
# Which platform this host can run without emulation. Only used to decide
# whether a platform needs a QEMU handler before it is smoked; every platform
# is smoked either way.
NATIVE_PLATFORM="linux/$(docker version --format '{{.Server.Arch}}' 2>/dev/null || echo amd64)"
IMAGES_JSON="${DIST_DIR}/images.json"
if [ "$SKIP_IMAGES" -eq 1 ]; then
  rel_warn "--skip-images: reusing ${IMAGES_JSON} if present"
else
  # Builds ONE multi-platform OCI object per image into dist/oci/<name>/,
  # loads those exact objects into this machine's image store, and proves
  # each platform loaded at the digest the layout recorded. It publishes
  # nothing, in either mode.
  bash "${RELEASE_LIB_DIR}/build-images.sh" --mode "$MODE"

  # ── 5-6. Execute the exact bytes, on every platform ─────────
  # Both architectures are named explicitly. "Native, then arm64" looked
  # equivalent and was not: on an arm64 host it smoke tested arm64 twice and
  # linux/amd64 never, so the amd64 image a release published could be one
  # nothing had ever started.
  #
  # The arm64 run is required rather than best-effort. D2 qualifies an arm64
  # release image as one that was built AND executed under emulation, so a
  # run that cannot execute it has not qualified the release and must not
  # claim to have. QEMU binfmt is a host setting, which makes it a release
  # prerequisite — already documented as one in docs/distribution/RELEASING.md
  # — not an optional extra.
  #
  # The probe below runs the qualified image itself with --pull=never, rather
  # than some public helper image. It used to try `alpine:latest`, which
  # tested Docker Hub's reachability, and then fall back to running the GHCR
  # ref, which in publish mode meant pulling the image that had just been
  # pushed. Neither answered the actual question: can this machine execute
  # the arm64 bytes THIS release built?
  for platform in linux/amd64 linux/arm64; do
    if [ "$platform" != "$NATIVE_PLATFORM" ] \
       && ! docker run --rm --pull=never --platform "$platform" \
              --entrypoint uname "$(hub_local_image_ref "$VERSION")" -m \
              >/dev/null 2>&1; then
      rel_die "${platform} images were BUILT and loaded, but they cannot be RUN here,
    so the required ${platform} runtime smoke test did not execute. A NodeGarden
    release qualifies a platform by building it and running it, and this
    release cannot make that claim. Either no QEMU binfmt handler is
    registered, or the local image store cannot hold a multi-platform image.
    Register a handler and re-run:
      docker run --privileged --rm tonistiigi/binfmt --install arm64

    On a machine that ALSO builds Appliance images, register the Appliance
    factory's pinned handler instead — it satisfies this requirement too, and
    the line above would displace it:
      ./scripts/appliance/setup-builder-host.sh"
    fi
    bash "${RELEASE_LIB_DIR}/smoke-images.sh" --platform "$platform"
  done
fi

# ── 7. RELEASE.json ───────────────────────────────────────────
# The image digests recorded here were read off the local OCI layout, before
# anything was published, and that is not a compromise — it is the correct
# source. An index digest is a CONTENT address: it is computed from the bytes
# of the index, so it is fully determined the moment the object exists on
# disk. A registry does not mint it; a registry stores the object and reports
# the same digest back. Recording it now is what makes it possible to prove,
# after promotion, that the registry received exactly this object.
ensure_dist
manifest_args=(--state "$MANIFEST_STATE" --output "${DIST_DIR}/RELEASE.json")
[ -f "$IMAGES_JSON" ] && manifest_args+=(--images "$IMAGES_JSON")
[ "$MODE" = "publish" ] && manifest_args+=(--tag "$(version_tag "$VERSION")")
python3 "${RELEASE_LIB_DIR}/generate-release-manifest.py" "${manifest_args[@]}"

# ── 8. Distributable artifacts ────────────────────────────────
bash "${RELEASE_LIB_DIR}/build-bundle.sh" >/dev/null
bash "${RELEASE_LIB_DIR}/build-source-archive.sh" >/dev/null

rel_step "Checksums"
(
  cd "$DIST_DIR"
  sha256sum \
    "$(bundle_name "$VERSION")" \
    "$(source_archive_name "$VERSION")" \
    RELEASE.json > SHA256SUMS
)
rel_ok "SHA256SUMS written"
sed 's/^/    /' "${DIST_DIR}/SHA256SUMS"

# ── 9. Validation ─────────────────────────────────────────────
# The last gate before anything becomes public, and in publish mode that is
# now literally true. It re-reads every artifact and scans the exact
# qualified images, and a failure here means nothing is promoted.
bash "${RELEASE_LIB_DIR}/validate-release.sh" --state "$MANIFEST_STATE"

# ── 10. Promotion — the first and only public step ────────────
# Reached only when everything above succeeded. The images have been built
# once, loaded, executed on linux/amd64 and linux/arm64, scanned, and
# validated; promote-images.sh copies those exact bytes to GHCR by digest
# without rebuilding them, and then asks the registry to confirm it holds
# them.
if [ "$MODE" = "publish" ]; then
  bash "${RELEASE_LIB_DIR}/promote-images.sh"
fi

echo
if [ "$MODE" = "publish" ]; then
  rel_ok "NodeGarden ${VERSION} published"
  rel_info "Images are live, and they are the exact bytes qualified above."
  rel_info "Attach dist/ to the release and verify GHCR package visibility —"
  rel_info "see docs/distribution/RELEASING.md."
else
  rel_ok "NodeGarden ${VERSION} release candidate built — nothing was published"
fi
