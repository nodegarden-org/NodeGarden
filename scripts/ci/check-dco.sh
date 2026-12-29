#!/usr/bin/env bash
#
# check-dco.sh — every commit carries a Developer Certificate of Origin
# sign-off.
#
#   scripts/ci/check-dco.sh                 # HEAD only
#   scripts/ci/check-dco.sh <base>          # <base>..HEAD
#   scripts/ci/check-dco.sh <base> <head>
#
# WHAT THIS CHECKS, AND WHAT IT DOES NOT
# --------------------------------------
# It checks that each commit's message ends with a well-formed
#
#     Signed-off-by: Name <email>
#
# trailer. That is the contributor asserting the DCO 1.1 terms in the DCO
# file at the repository root: that they have the right to submit the
# contribution under the project's license.
#
# It does NOT prove who wrote the commit. A sign-off is an assertion, not a
# signature, and nothing here verifies an identity cryptographically. Saying
# otherwise would be a false claim about what a text trailer can do.
#
# WHAT NODEGARDEN DELIBERATELY DOES NOT REQUIRE
# ---------------------------------------------
#   * no CLA and no copyright assignment — contributors keep their copyright
#   * no legal name — a stable pseudonymous identity is fine, and this script
#     accepts any non-empty name
#   * no match between the sign-off and the commit author, because requiring
#     one would break relaying somebody else's patch, which the DCO's own
#     clause (b) exists to allow
#
# See CONTRIBUTING.md and DCO.

set -euo pipefail

BASE="${1:-}"
HEAD_REF="${2:-HEAD}"

if [ -n "$BASE" ]; then
  RANGE=("${BASE}..${HEAD_REF}")
else
  RANGE=(-1 "${HEAD_REF}")
fi

# A name (anything non-empty that is not itself an address) and an address
# with an @ in it. Intentionally permissive: the project's requirement is a
# reachable identity a contributor chose, not a format.
TRAILER='^Signed-off-by: .+ <[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+>$'

# Keep Git's exit code. A missing revision must never pass as an empty range.
revisions="$(git log --no-merges --format=%H "${RANGE[@]}" --)"

if [ -z "$revisions" ]; then
  echo "✓ No non-merge commits to check in ${RANGE[*]}."
  exit 0
fi
mapfile -t commits <<< "$revisions"

failed=0
for sha in "${commits[@]}"; do
  subject="$(git log -1 --format=%s "$sha")"
  if git log -1 --format=%B "$sha" | grep -E "$TRAILER" >/dev/null; then
    printf '✓ %s %s\n' "${sha:0:8}" "$subject"
  else
    printf '✗ %s %s\n' "${sha:0:8}" "$subject"
    failed=$((failed + 1))
  fi
done

if [ "$failed" -gt 0 ]; then
  cat >&2 <<EOF

${failed} commit(s) have no Developer Certificate of Origin sign-off.

NodeGarden has no CLA. Signing off means you assert the DCO 1.1 terms in the
DCO file at the repository root — that you have the right to submit this
contribution under the project's license. Your name may be a stable
pseudonym.

Add it when you commit:

    git commit -s

To sign off commits you have already made:

    git rebase --signoff ${BASE:-HEAD~${failed}}

then force-push your branch.
EOF
  exit 1
fi

echo
echo "✓ All ${#commits[@]} commit(s) are signed off."
