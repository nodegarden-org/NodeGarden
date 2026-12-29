#!/usr/bin/env bash
#
# lib.sh — the facts every NodeGarden release step agrees on.
#
# Sourced by every script under scripts/release/ and by the GitHub Actions
# release workflow, so that "what version is this", "is the tree clean" and
# "what is this image called" have exactly one answer whether a release is
# assembled on a maintainer's laptop or in CI. The workflow calls these
# scripts; it does not restate their logic in YAML.
#
# Nothing here mutates the repository. Release output lands in dist/ only.

set -euo pipefail

# ── Repository location ────────────────────────────────────────
# Resolved from this file, never from $PWD, so a script can be invoked from
# anywhere. Release tooling always runs inside the source checkout — it is
# the thing that *produces* the distributable, so unlike install.sh it may
# depend on the repository being present.
RELEASE_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${RELEASE_LIB_DIR}/../.." && pwd)"
DIST_DIR="${NODEGARDEN_DIST_DIR:-${REPO_ROOT}/dist}"

# ── Canonical product identity ─────────────────────────────────
# One place. A typo here is caught by hub/tests/test_release_manifest.py
# rather than discovered after something has been pushed.
#
# The SC2034 directives say these are read by the scripts that SOURCE this
# file — build-images.sh stamps them into OCI labels — not that they are
# unused.
GHCR_NAMESPACE="ghcr.io/nodegarden-org"
# shellcheck disable=SC2034
PRODUCT_NAME="NodeGarden"
# shellcheck disable=SC2034
SOURCE_URL="https://github.com/nodegarden-org/NodeGarden"
# shellcheck disable=SC2034
WEBSITE_URL="https://nodegarden.org"
# shellcheck disable=SC2034
LICENSE_ID="AGPL-3.0-only"

HUB_IMAGE_NAME="${GHCR_NAMESPACE}/hub"
FRONTEND_IMAGE_NAME="${GHCR_NAMESPACE}/frontend"

# The namespace the QUALIFIED images carry on this machine. Deliberately not
# the GHCR namespace: qualification runs entirely locally, and a local image
# named after a registry is one `docker run` away from being satisfied by a
# pull instead of by the bytes this release built. The registry namespace is
# used in exactly one place — promotion — and nowhere before it.
# shellcheck disable=SC2034
LOCAL_IMAGE_NAMESPACE="nodegarden"

# The platforms a release image must exist for. ARM64 is not optional: the
# Appliance work depends on it, and an image that only exists for amd64 is
# not a NodeGarden release.
# shellcheck disable=SC2034
RELEASE_PLATFORMS="linux/amd64,linux/arm64"

# ── Output helpers ─────────────────────────────────────────────
C_OK="\033[0;32m"; C_WARN="\033[0;33m"; C_ERR="\033[0;31m"; C_OFF="\033[0m"
rel_info(){ echo "  $*"; }
rel_ok(){   echo -e "${C_OK}✓${C_OFF} $*"; }
rel_warn(){ echo -e "${C_WARN}!${C_OFF} $*" >&2; }
rel_step(){ echo; echo "── $* ──"; }
rel_die(){  echo -e "${C_ERR}✗ $*${C_OFF}" >&2; exit 1; }

# ── VERSION ────────────────────────────────────────────────────
# The root VERSION file is the release source of truth, exactly as D1 froze
# it. Release tooling reads it; it never writes it. Changing the version is
# an intentional source change a human makes and signs off.
#
# The accepted shape is deliberately narrow rather than full SemVer: this is
# the Closed Alpha channel, and the only versions it can produce are
# MAJOR.MINOR.PATCH-alpha.N. A general version grammar here would accept
# strings no part of the pipeline is prepared to release.
VERSION_PATTERN='^[0-9]+\.[0-9]+\.[0-9]+-alpha\.[0-9]+$'

read_version() {
  local path="${REPO_ROOT}/VERSION" value
  [ -f "$path" ] || rel_die "no VERSION file at ${path}"
  value="$(tr -d '[:space:]' < "$path")"
  [ -n "$value" ] || rel_die "VERSION is empty"
  printf '%s\n' "$value"
}

validate_version() {
  local version="$1"
  [[ "$version" =~ $VERSION_PATTERN ]] || rel_die \
    "VERSION '${version}' is not a Closed Alpha release version.
    Expected MAJOR.MINOR.PATCH-alpha.N, for example 0.1.0-alpha.1."
  # Belt and braces: the pattern above already excludes every floating name,
  # but the prohibition is what matters, so it is stated rather than implied.
  case "$version" in
    latest|main|master|edge|nightly|dev)
      rel_die "'${version}' is a floating tag, not a release version" ;;
  esac
}

# The git tag a published release must carry. One derivation, so the workflow
# and a maintainer's local check cannot disagree about the leading 'v'.
version_tag() { printf 'v%s\n' "$1"; }

# ── Git state ──────────────────────────────────────────────────
git_sha() {
  git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null \
    || rel_die "not a git checkout — a release must be traceable to a commit"
}

git_short_sha() { git -C "$REPO_ROOT" rev-parse --short HEAD; }

# "Clean" ignores untracked files on purpose: an untracked probe document in
# somebody's working copy is not part of the release, and the source archive
# is built with `git archive`, which cannot include it either. What must be
# clean is every *tracked* file, because those are the bytes the release
# claims to be built from.
git_tree_dirty() {
  ! git -C "$REPO_ROOT" diff --quiet HEAD -- 2>/dev/null
}

require_clean_tree() {
  if git_tree_dirty; then
    rel_die "the working tree has uncommitted changes to tracked files.
    A published release records a git SHA that anybody can check out and
    rebuild, so it must be built from committed source. Commit first, or
    build a release candidate instead (--candidate)."
  fi
}

# A published release must sit exactly on its own tag. This is what stops
# 'v0.1.0-alpha.2' being pushed while VERSION still says '0.1.0-alpha.1'.
require_version_tag() {
  local version="$1" tag actual
  tag="$(version_tag "$version")"
  if ! git -C "$REPO_ROOT" rev-parse -q --verify "refs/tags/${tag}" >/dev/null; then
    rel_die "no git tag ${tag}.
    A published release is identified by its tag. Create it with:
      git tag -a ${tag} -m 'NodeGarden ${version}'"
  fi
  actual="$(git -C "$REPO_ROOT" rev-list -n1 "refs/tags/${tag}")"
  if [ "$actual" != "$(git_sha)" ]; then
    rel_die "tag ${tag} points at ${actual}, but HEAD is $(git_sha).
    Check out the tagged revision before publishing."
  fi
}

# Given a tag ref (as CI receives it), prove it matches VERSION. Called
# before anything is built, so a mismatched tag costs seconds, not a
# half-published registry.
require_tag_matches_version() {
  local ref="$1" version="$2" expected
  expected="$(version_tag "$version")"
  ref="${ref#refs/tags/}"
  [ "$ref" = "$expected" ] || rel_die \
    "release tag '${ref}' does not match VERSION '${version}' (expected '${expected}').
    VERSION is the source of truth. Either tag the release ${expected}, or
    change VERSION in a signed-off commit first — the pipeline will not
    rewrite VERSION for you."
}

# ── Image references ───────────────────────────────────────────
# The registry refs a release is eventually published under. Nothing but the
# promotion step may use these; every qualification step uses the local refs.
image_ref()          { printf '%s/%s:%s\n' "$GHCR_NAMESPACE" "$1" "$2"; }
hub_image_ref()      { printf '%s:%s\n' "$HUB_IMAGE_NAME" "$1"; }
frontend_image_ref() { printf '%s:%s\n' "$FRONTEND_IMAGE_NAME" "$1"; }

# The local refs the exact qualified multi-platform object is loaded under,
# and the only refs smoke tests and the artifact scan ever look at.
local_image_ref()          { printf '%s/%s:%s\n' "$LOCAL_IMAGE_NAMESPACE" "$1" "$2"; }
hub_local_image_ref()      { local_image_ref hub "$1"; }
frontend_local_image_ref() { local_image_ref frontend "$1"; }

# ── The canonical release image object ─────────────────────────
# An OCI *directory* layout, one per product, under dist/oci/. This is the
# thing that is built once, loaded, smoked on both architectures, scanned,
# validated, and finally promoted to the registry byte for byte. There is no
# other image artifact in the pipeline.
oci_layout_dir() { printf '%s/oci/%s\n' "$DIST_DIR" "$1"; }

# The release images, by short name. One list, so "both images" cannot come
# to mean different things in different steps.
# shellcheck disable=SC2034
RELEASE_IMAGES=(hub frontend)

# ── Artifact names ─────────────────────────────────────────────
bundle_name()         { printf 'nodegarden-%s.tar.gz\n' "$1"; }
source_archive_name() { printf 'nodegarden-%s-source.tar.gz\n' "$1"; }
bundle_prefix()       { printf 'nodegarden-%s\n' "$1"; }
source_prefix()       { printf 'nodegarden-%s-source\n' "$1"; }

ensure_dist() { mkdir -p "$DIST_DIR"; }

# ── Reproducible archive timestamps ────────────────────────────
# Both archives are stamped with the release commit's own author date, so
# rebuilding the same revision does not produce a different tarball merely
# because the clock moved. This is a determinism aid, not a bit-for-bit
# reproducibility claim — see docs/distribution/RELEASES.md.
source_date_epoch() {
  git -C "$REPO_ROOT" show -s --format=%at HEAD 2>/dev/null || date +%s
}
