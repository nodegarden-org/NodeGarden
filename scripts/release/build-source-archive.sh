#!/usr/bin/env bash
#
# build-source-archive.sh — the source corresponding to a release.
#
#   scripts/release/build-source-archive.sh [--rev REV]
#
# Produces dist/nodegarden-${VERSION}-source.tar.gz, extracting to
# nodegarden-${VERSION}-source/.
#
# WHY `git archive`
# -----------------
# NodeGarden Core is AGPL-3.0-only, so a release is accompanied by the source
# it was built from. "The source it was built from" has to mean a specific
# revision anybody can check out, not "whatever was in a directory". git
# archive can only emit tracked content at a named revision, which makes the
# guarantee structural: untracked probe documents, local .env files, build
# caches, runtime databases and secrets are not merely filtered out — they
# were never candidates.
#
# This is the project's distribution practice. It is not legal advice.

set -euo pipefail
# shellcheck source=scripts/release/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

REV="HEAD"
while [ $# -gt 0 ]; do
  case "$1" in
    --rev) REV="${2:?--rev needs a revision}"; shift 2 ;;
    -h|--help) sed -n '2,20p' "$0" | sed 's/^#\{0,1\} \{0,1\}//'; exit 0 ;;
    *) rel_die "unknown option: $1" ;;
  esac
done

VERSION="$(read_version)"
validate_version "$VERSION"

ensure_dist
PREFIX="$(source_prefix "$VERSION")"
ARCHIVE="${DIST_DIR}/$(source_archive_name "$VERSION")"

rel_step "Source archive ${PREFIX}"

resolved="$(git -C "$REPO_ROOT" rev-parse "$REV")"
rel_info "revision ${resolved}"

# The VERSION recorded *at that revision* must be the version being released.
# Building a "0.1.0-alpha.1 source archive" out of a commit whose VERSION says
# something else would misdescribe the release, which is the one thing this
# archive exists not to do.
rev_version="$(git -C "$REPO_ROOT" show "${resolved}:VERSION" | tr -d '[:space:]')"
[ "$rev_version" = "$VERSION" ] || rel_die \
  "revision ${resolved} carries VERSION '${rev_version}', not '${VERSION}'.
    The source archive must describe the release it is named after."

# git archive writes tracked content only. .gitattributes export-ignore would
# be honoured here if the project ever adds one; today it has none, so the
# archive is the complete tracked tree — Hub, frontend, firmware, build files,
# LICENSE, DCO, CONTRIBUTING.md, TRADEMARK.md and the plugin policy included.
epoch="$(git -C "$REPO_ROOT" show -s --format=%at "$resolved")"
git -C "$REPO_ROOT" archive \
    --format=tar \
    --prefix="${PREFIX}/" \
    "$resolved" \
  | gzip -9 -n > "$ARCHIVE"

# Prove the load-bearing legal and build material actually arrived, rather
# than assuming git archive did what it says. A source archive missing its
# LICENSE is not a source archive.
# Listed once. `tar | grep -q` would exit on the first match, SIGPIPE the
# tar, and — under `set -o pipefail` — report that as a failure of the check.
LISTING="$(mktemp)"
trap 'rm -f "$LISTING"' EXIT
tar -tzf "$ARCHIVE" > "$LISTING"

for required in LICENSE DCO CONTRIBUTING.md TRADEMARK.md VERSION \
                docs/PLUGIN_POLICY.md hub/Dockerfile frontend/Dockerfile \
                firmware/platformio.ini docker-compose.yml install.sh; do
  grep -qx "${PREFIX}/${required}" "$LISTING" || rel_die \
    "source archive is missing ${required}"
done

# And prove the things that must never travel did not.
while read -r forbidden; do
  if grep -q "$forbidden" "$LISTING"; then
    rel_die "source archive contains forbidden path matching '${forbidden}'"
  fi
done <<'FORBIDDEN'
/\.git/
/\.env$
/node_modules/
/\.pio/
/data/
dev_secrets\.h$
password_file$
FORBIDDEN

rel_ok "$(basename "$ARCHIVE") ($(du -h "$ARCHIVE" | cut -f1)), epoch ${epoch}"
printf '%s\n' "$ARCHIVE"
