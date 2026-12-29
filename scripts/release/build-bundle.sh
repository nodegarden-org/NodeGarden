#!/usr/bin/env bash
#
# build-bundle.sh — assemble the Existing-Linux release bundle.
#
#   scripts/release/build-bundle.sh [--release-manifest PATH]
#
# Produces dist/nodegarden-${VERSION}.tar.gz, extracting to
# nodegarden-${VERSION}/, containing exactly what bundle.manifest lists.
#
# The bundle is architecture-neutral. There is no amd64 bundle and no arm64
# bundle: the installer pins one multi-platform image tag and Docker resolves
# the right manifest on the user's machine. A user is never asked which CPU
# they have.
#
# A RELEASE.json must already exist (generate-release-manifest.py writes it).
# Passing one in rather than generating it here keeps a single generator for
# both the bundle copy and the standalone dist/ copy, so they cannot differ.

set -euo pipefail
# shellcheck source=scripts/release/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

MANIFEST="${RELEASE_LIB_DIR}/bundle.manifest"
RELEASE_JSON=""

while [ $# -gt 0 ]; do
  case "$1" in
    --release-manifest) RELEASE_JSON="${2:?--release-manifest needs a path}"; shift 2 ;;
    -h|--help) sed -n '2,20p' "$0" | sed 's/^#\{0,1\} \{0,1\}//'; exit 0 ;;
    *) rel_die "unknown option: $1" ;;
  esac
done

VERSION="$(read_version)"
validate_version "$VERSION"

[ -n "$RELEASE_JSON" ] || RELEASE_JSON="${DIST_DIR}/RELEASE.json"
[ -f "$RELEASE_JSON" ] || rel_die \
  "no release manifest at ${RELEASE_JSON}.
    Run scripts/release/generate-release-manifest.py first — the bundle
    carries the manifest, so it cannot be built before one exists."

ensure_dist
PREFIX="$(bundle_prefix "$VERSION")"
ARCHIVE="${DIST_DIR}/$(bundle_name "$VERSION")"

STAGE="$(mktemp -d -t nodegarden-bundle.XXXXXX)"
trap 'rm -rf "$STAGE"' EXIT
ROOT="${STAGE}/${PREFIX}"
mkdir -p "$ROOT"

rel_step "Bundle ${PREFIX}"

# ── Copy exactly what the allow-list names ────────────────────
# Reading the manifest rather than globbing is the whole design: a file
# nobody listed cannot travel to a user's machine by accident.
copied=0
while read -r origin mode source dest; do
  case "${origin:-}" in ""|\#*) continue ;; esac
  [ -n "${dest:-}" ] || rel_die "malformed manifest line: ${origin} ${mode} ${source}"

  target="${ROOT}/${dest}"
  mkdir -p "$(dirname "$target")"

  case "$origin" in
    repo)
      src="${REPO_ROOT}/${source}"
      [ -f "$src" ] || rel_die \
        "bundle.manifest lists ${source}, which does not exist in the checkout"
      cp "$src" "$target"
      ;;
    generated)
      case "$dest" in
        README-INSTALL.md)
          bash "${RELEASE_LIB_DIR}/render-install-readme.sh" "$VERSION" > "$target" ;;
        RELEASE.json)
          cp "$RELEASE_JSON" "$target" ;;
        *)
          rel_die "bundle.manifest asks for generated file '${dest}', which
    build-bundle.sh does not know how to produce. Teach it here, or the
    bundle would silently ship without it." ;;
      esac
      ;;
    *)
      rel_die "unknown origin '${origin}' in bundle.manifest" ;;
  esac

  chmod "$mode" "$target"
  copied=$((copied + 1))
done < "$MANIFEST"

rel_info "${copied} files staged"

# ── The bundle must know its own version ──────────────────────
# A bundle named 0.1.0-alpha.1 that carries a different VERSION would pin the
# wrong images on a user's machine. Cheap to check, catastrophic to miss.
staged_version="$(tr -d '[:space:]' < "${ROOT}/VERSION")"
[ "$staged_version" = "$VERSION" ] || rel_die \
  "staged VERSION is '${staged_version}' but the bundle is '${VERSION}'"

manifest_version="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "${ROOT}/RELEASE.json")"
[ "$manifest_version" = "$VERSION" ] || rel_die \
  "staged RELEASE.json says '${manifest_version}' but the bundle is '${VERSION}'"

# ── Archive ───────────────────────────────────────────────────
# --sort=name and a fixed mtime make the archive's *structure* deterministic:
# the same content selection produces the same layout and ordering rather
# than whatever order the filesystem happened to return. gzip -n drops the
# name/timestamp header for the same reason. This is determinism of content
# selection, not a bit-for-bit reproducibility claim.
epoch="$(source_date_epoch)"
tar --create \
    --directory "$STAGE" \
    --sort=name \
    --owner=0 --group=0 --numeric-owner \
    --mtime="@${epoch}" \
    --format=gnu \
    --file - \
    "$PREFIX" \
  | gzip -9 -n > "$ARCHIVE"

rel_ok "$(basename "$ARCHIVE") ($(du -h "$ARCHIVE" | cut -f1))"
printf '%s\n' "$ARCHIVE"
