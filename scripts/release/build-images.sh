#!/usr/bin/env bash
#
# build-images.sh — build the NodeGarden release images for every platform.
#
#   scripts/release/build-images.sh --mode candidate
#   scripts/release/build-images.sh --mode publish
#
# ONE SOURCE TREE, TWO PLATFORMS, ONE OBJECT
# ------------------------------------------
# There is no amd64 Dockerfile and no arm64 Dockerfile. Both platforms are
# built from the same Dockerfile and the same source by Buildx, into ONE
# multi-platform OCI object per product, whose index lists both. A user never
# selects an architecture, and a NodeGarden code change is never made twice.
#
# THIS SCRIPT PUBLISHES NOTHING. IN EITHER MODE.
# ----------------------------------------------
# It used to. `--mode publish` pushed the multi-platform index straight to
# GHCR from the build, which meant the versioned reference existed — publicly,
# immutably, pullable — before a single smoke test had run, before the
# artifact scan, and before the release was validated. Anything that failed
# afterwards failed too late.
#
# So the build now stops at the artifact:
#
#   dist/oci/hub/            an OCI DIRECTORY layout
#   dist/oci/frontend/       an OCI DIRECTORY layout
#
# That object is the canonical release image. It is loaded, executed on both
# architectures, scanned and validated here, and only then handed to
# promote-images.sh, which pushes those exact bytes by digest without
# rebuilding them. `--mode publish` differs from `--mode candidate` in
# exactly one way now: it refuses early if the version is already taken in
# the registry, so a release that cannot be published does not cost a
# twenty-minute build first.
#
# A directory rather than a tar because `docker buildx imagetools create`
# accepts `oci-layout://<dir>@<digest>` as a source — that is the mechanism
# that makes promotion a copy of known bytes instead of a second build.
#
# Both modes write dist/images.json for generate-release-manifest.py.
#
# BUILD CONTEXT
# -------------
# The context is the repository root with `-f <dir>/Dockerfile`, not the
# service directory, so both images can carry the root LICENSE without the
# project keeping a second hand-maintained copy of it. The root .dockerignore
# keeps that context small.

set -euo pipefail
# shellcheck source=scripts/release/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

MODE="candidate"
PLATFORMS="$RELEASE_PLATFORMS"
LOAD=1

while [ $# -gt 0 ]; do
  case "$1" in
    --mode) MODE="${2:?--mode needs candidate|publish}"; shift 2 ;;
    --platforms) PLATFORMS="${2:?--platforms needs a list}"; shift 2 ;;
    # Build the layout without loading it. Never used by release.sh: loading
    # the exact object is how a release qualifies it, not a convenience.
    --no-load) LOAD=0; shift ;;
    -h|--help) sed -n '2,45p' "$0" | sed 's/^#\{0,1\} \{0,1\}//'; exit 0 ;;
    *) rel_die "unknown option: $1" ;;
  esac
done

case "$MODE" in candidate|publish) ;; *) rel_die "--mode must be candidate or publish" ;; esac

command -v docker >/dev/null 2>&1 || rel_die "docker is not installed"
docker buildx version >/dev/null 2>&1 || rel_die \
  "docker buildx is not available.
    Release images are multi-platform, which the classic builder cannot do.
    Install the Buildx plugin (docker/buildx) and re-run."

# ── A builder of our own ──────────────────────────────────────
# Named explicitly rather than using whatever builder happens to be selected.
# Two reasons, both learned the hard way:
#
#   A multi-platform build needs the docker-container driver. The default
#   `docker` driver cannot do it, so relying on the current selection makes
#   the release depend on invisible local state.
#
#   And the inverse matters more: making this builder the *default* would
#   quietly route every `docker compose build` in the repository through a
#   container builder, which has to export and re-load each image. A routine
#   `docker compose up -d --build` went from seconds to minutes that way.
#   Release tooling should not change how the development loop behaves.
#
# Created on demand, never selected. `docker buildx create` without --use
# leaves the developer's own default exactly where it was.
BUILDER="${NODEGARDEN_BUILDX_BUILDER:-nodegarden-release}"
if ! docker buildx inspect "$BUILDER" >/dev/null 2>&1; then
  rel_info "creating buildx builder '${BUILDER}' (docker-container driver)"
  docker buildx create --name "$BUILDER" --driver docker-container >/dev/null \
    || rel_die "could not create the '${BUILDER}' buildx builder"
fi

VERSION="$(read_version)"
validate_version "$VERSION"
GIT_SHA="$(git_sha)"

if [ "$MODE" = "publish" ]; then
  require_clean_tree
  require_version_tag "$VERSION"
fi

ensure_dist
OCI_DIR="${DIST_DIR}/oci"
mkdir -p "$OCI_DIR"

# Same wall-clock stamp for both images, taken from the release commit, so a
# rebuild of the same revision does not differ merely because time passed.
export SOURCE_DATE_EPOCH
SOURCE_DATE_EPOCH="$(source_date_epoch)"

# ── Registry immutability pre-flight ──────────────────────────
# A released semantic version is one release. 0.1.0-alpha.1 must mean the
# same bytes to everybody who ever installs it, so a tag that already exists
# is not overwritten — the pipeline stops and a human decides.
#
# This is the CHEAP half of that rule, and it is deliberately not the
# authoritative one. It runs here, before the build, so a release that will
# not be allowed to publish costs seconds instead of a full build-and-qualify
# cycle. The authoritative gate lives in promote-images.sh, where the
# qualified local index digest is actually known and can be compared against
# what the registry holds — a comparison that is impossible at this point,
# because the bytes being compared have not been built yet.
#
# NODEGARDEN_ALLOW_REPUBLISH=1 gets past this pre-flight. It does NOT get
# past the digest comparison later: that one refuses different bytes under
# any circumstances.
existing_digest() {
  docker buildx imagetools inspect "$1" --format '{{json .Manifest.Digest}}' 2>/dev/null \
    | tr -d '"' || true
}

if [ "$MODE" = "publish" ]; then
  rel_step "Checking ${VERSION} is not already published"
  conflicts=0
  for name in "${RELEASE_IMAGES[@]}"; do
    ref="$(image_ref "$name" "$VERSION")"
    digest="$(existing_digest "$ref")"
    if [ -n "$digest" ]; then
      conflicts=$((conflicts + 1))
      rel_warn "${ref} already exists at ${digest}"
    else
      rel_info "${ref} is unused"
    fi
  done
  if [ "$conflicts" -gt 0 ] && [ "${NODEGARDEN_ALLOW_REPUBLISH:-0}" != "1" ]; then
    rel_die "NodeGarden ${VERSION} is already published.
    A released version is immutable: whoever installed it must keep getting
    the same software. Release the next version instead — bump VERSION to
    the next alpha.N in a signed-off commit and tag that.
    If this is a resume of an interrupted publish of these exact bytes,
    re-run with NODEGARDEN_ALLOW_REPUBLISH=1. That override permits a resume
    of IDENTICAL content only; promotion still refuses to replace a published
    digest with a different one."
  fi
  [ "$conflicts" -gt 0 ] && rel_warn \
    "NODEGARDEN_ALLOW_REPUBLISH=1 — a resume will be permitted only if the
    qualified digests turn out to match what is already published"
fi

# ── Build one image ───────────────────────────────────────────
oci_labels() {
  local title="$1"
  printf '%s\n' \
    "--label" "org.opencontainers.image.title=${title}" \
    "--label" "org.opencontainers.image.version=${VERSION}" \
    "--label" "org.opencontainers.image.revision=${GIT_SHA}" \
    "--label" "org.opencontainers.image.source=${SOURCE_URL}" \
    "--label" "org.opencontainers.image.url=${WEBSITE_URL}" \
    "--label" "org.opencontainers.image.licenses=${LICENSE_ID}" \
    "--label" "org.opencontainers.image.vendor=${PRODUCT_NAME}"
}

# $1 image short name (hub|frontend)   $2 Dockerfile path   $3 OCI title
build_image() {
  local name="$1" dockerfile="$2" title="$3"
  local layout local_ref
  layout="$(oci_layout_dir "$name")"
  local_ref="$(local_image_ref "$name" "$VERSION")"

  rel_step "${title} — ${PLATFORMS}"

  local -a labels=()
  mapfile -t labels < <(oci_labels "$title")

  # The layout is replaced, not added to. buildx rewrites index.json but
  # leaves earlier blobs behind, and a layout holding two builds' content is
  # one mistake away from promoting the wrong index. Losing a previous
  # layout to a failed build costs a rebuild; promoting last week's bytes
  # costs a release.
  rm -rf "$layout"

  # No GHCR ref anywhere on this object. The name it carries is the local
  # qualification ref, which is also the name `docker load` will give it —
  # an OCI layout named after a registry is one command away from being
  # pushed by somebody who has not run any of the gates below.
  # --provenance/--sbom false: attestations are deferred hardening, not part
  # of the D2 contract, and they add unknown/unknown entries to the index
  # that every consumer would then have to filter. Signing and provenance are
  # a later pass.
  docker buildx build \
    --builder "$BUILDER" \
    --file "${REPO_ROOT}/${dockerfile}" \
    --platform "$PLATFORMS" \
    --build-arg "NODEGARDEN_VERSION=${VERSION}" \
    --build-arg "NODEGARDEN_REVISION=${GIT_SHA}" \
    "${labels[@]}" \
    --provenance=false \
    --sbom=false \
    --output "type=oci,dest=${layout},tar=false,name=${local_ref}" \
    "$REPO_ROOT"

  rel_ok "${title} built to ${layout}"
}

build_image hub      hub/Dockerfile      "NodeGarden Hub"
build_image frontend frontend/Dockerfile "NodeGarden Frontend"

# ── Collect digests from the object that was just built ───────
# Off the layout, always. There is no registry to ask any more, and that is
# the point: these digests are CONTENT digests, computed from the bytes in
# dist/oci/. A registry does not create them — it stores them and reports
# them back. Recording them here, before publication, is what lets the
# promotion step afterwards prove the registry received exactly this object.
for name in "${RELEASE_IMAGES[@]}"; do
  python3 "${RELEASE_LIB_DIR}/read-oci-digests.py" "$(oci_layout_dir "$name")" \
    > "${OCI_DIR}/${name}.digests.json"
done

python3 - "$OCI_DIR" "${DIST_DIR}/images.json" <<'PY'
import json, sys

oci_dir, out_path = sys.argv[1:3]
REQUIRED = {"linux/amd64", "linux/arm64"}

result = {}
for name in ("hub", "frontend"):
    data = json.load(open(f"{oci_dir}/{name}.digests.json"))
    index_digest = data.get("index_digest")
    if not index_digest:
        raise SystemExit(
            f"✗ {name}: the OCI layout records no index digest. The canonical "
            "release object is identified by that digest — without it nothing "
            "can be promoted or verified.")
    platforms = data.get("platforms", {})
    missing = REQUIRED - set(platforms)
    if missing:
        raise SystemExit(
            f"✗ {name}: the build produced {sorted(platforms) or 'no platforms'}, "
            f"missing {sorted(missing)}. One tag must carry both platforms.")
    result[name] = {"index_digest": index_digest, "platforms": platforms}

json.dump(result, open(out_path, "w"), indent=2)
print(f"✓ {out_path}")
for name, entry in result.items():
    print(f"  {name} {entry['index_digest']}")
    for platform, digest in sorted(entry["platforms"].items()):
        print(f"    {platform:14s} {digest}")
PY

# ── Load the exact object, and prove it is the exact object ───
# This replaces a second, native-only `--load` build. That build was a
# DIFFERENT set of bytes from the multi-platform object a release published:
# same source, same Dockerfile, but nothing tied the thing that was smoke
# tested to the thing that shipped. Now the one object is loaded whole.
#
# `docker load` of a multi-platform OCI layout requires the containerd image
# store. Where that is absent the load fails, and so does the release — there
# is deliberately no fallback to "pull it from the registry instead", because
# a registry pull would qualify whatever the registry holds rather than what
# this run built.
if [ "$LOAD" -eq 1 ]; then
  rel_step "Loading the qualified objects into the local image store"
  for name in "${RELEASE_IMAGES[@]}"; do
    layout="$(oci_layout_dir "$name")"
    local_ref="$(local_image_ref "$name" "$VERSION")"
    tar -cf - -C "$layout" . | docker load >/dev/null 2>&1 || rel_die \
      "could not load ${layout} as a multi-platform image.
    A NodeGarden release is qualified by executing the exact bytes it will
    publish, on both architectures, from this machine's own image store. A
    single-platform store cannot hold that object, so the qualification
    cannot happen and the release must not continue.
    Enable the containerd image store and re-run:
      Docker Desktop  Settings → General → 'Use containerd for pulling and storing images'
      dockerd         /etc/docker/daemon.json  {\"features\":{\"containerd-snapshotter\":true}}
      GitHub Actions  docker/setup-docker-action with that daemon-config"
    rel_ok "loaded ${local_ref}"
  done

  # The load is only worth anything if what landed is what was built. Each
  # platform's manifest digest is read back out of the local image store and
  # compared with the digest recorded from the layout. Equal digests mean the
  # bytes the smoke tests are about to execute are the bytes that will be
  # promoted — which is the entire claim this pass exists to make good.
  rel_step "Loaded bytes match the qualified layout"
  python3 - "${DIST_DIR}/images.json" "$LOCAL_IMAGE_NAMESPACE" "$VERSION" <<'PY'
import json, subprocess, sys

images_path, namespace, version = sys.argv[1:4]
images = json.load(open(images_path))
problems = []
for name, entry in images.items():
    ref = f"{namespace}/{name}:{version}"
    for platform, expected in sorted(entry["platforms"].items()):
        proc = subprocess.run(
            ["docker", "image", "inspect", "--platform", platform, ref,
             "--format", "{{.Id}}"],
            capture_output=True, text=True)
        if proc.returncode != 0:
            problems.append(
                f"{ref}: {platform} is not present in the local image store "
                f"after loading the layout that contains it")
            continue
        actual = proc.stdout.strip()
        if actual != expected:
            problems.append(
                f"{ref}: {platform} loaded as {actual}, but the qualified "
                f"layout records {expected}. The image that would be smoke "
                f"tested is not the image that would be published.")
        else:
            print(f"  {name} {platform:14s} {actual}")

if problems:
    print("✗ the loaded images are not the qualified objects:", file=sys.stderr)
    for problem in problems:
        print(f"    {problem}", file=sys.stderr)
    raise SystemExit(1)
PY
  rel_ok "both platforms of both images load at their qualified digests"
fi

rel_ok "Images ready (${MODE}) — nothing has been published"
