#!/usr/bin/env bash
#
# promote-images.sh — publish the exact bytes that were already qualified.
#
#   scripts/release/promote-images.sh
#
# THE LAST STEP, AND THE ONLY PUBLIC ONE
# --------------------------------------
# Everything before this is local and reversible. This is where a versioned
# GHCR reference first exists, and from that moment it is immutable and
# somebody may install it.
#
# It runs only after the release has been built, loaded, executed on both
# architectures, scanned and fully validated. That order is the whole point
# of this script existing separately from build-images.sh: the build used to
# push, so the public reference appeared before any of those checks had run,
# and a failure afterwards was a failure that came too late to matter.
#
# NOTHING IS REBUILT HERE
# -----------------------
# The images are not built, not re-tagged from a local image, and not
# exported again. `docker buildx imagetools create` copies the qualified
# object out of its OCI layout, selected BY DIGEST:
#
#   oci-layout://<absolute layout path>@<index digest>
#
# so the index digest, the amd64 manifest digest and the arm64 manifest
# digest that reach the registry are the ones dist/images.json recorded
# before any of this. A rebuild would produce different bytes with an equally
# valid claim to the version; a digest-addressed copy cannot.
#
# WHAT THIS DOES NOT CLAIM
# ------------------------
# Two images are two registry writes, and there is no transaction across
# them. If the Hub is promoted and the Frontend then fails, the Hub is
# published and the release is incomplete. That is stated rather than
# papered over — see the resume rules below, which exist precisely for it.

set -euo pipefail
# shellcheck source=scripts/release/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

while [ $# -gt 0 ]; do
  case "$1" in
    -h|--help) sed -n '2,37p' "$0" | sed 's/^#\{0,1\} \{0,1\}//'; exit 0 ;;
    *) rel_die "unknown option: $1" ;;
  esac
done

command -v docker >/dev/null 2>&1 || rel_die "docker is not installed"

VERSION="$(read_version)"
validate_version "$VERSION"

# Promotion publishes a release, so it holds the release preconditions too.
# Cheap, and the alternative is trusting that whoever called this script
# already checked.
require_clean_tree
require_version_tag "$VERSION"

IMAGES_JSON="${DIST_DIR}/images.json"
[ -f "$IMAGES_JSON" ] || rel_die \
  "no ${IMAGES_JSON}. Promotion publishes the digests recorded when the
    qualified object was built; without that record there is nothing to
    prove the registry received the right bytes. Run release.sh --publish."

# ── What was qualified ────────────────────────────────────────
# Read once, from the file build-images.sh wrote off the OCI layout. Every
# decision below — what to promote, whether an existing ref may be resumed,
# whether the registry got it right — is made against these values.
qualified() {  # qualified <image> <index|linux/amd64|linux/arm64>
  python3 -c '
import json, sys
images, name, key = sys.argv[1:4]
entry = json.load(open(images))[name]
print(entry["index_digest"] if key == "index" else entry["platforms"][key])
' "$IMAGES_JSON" "$1" "$2"
}

registry_index_digest() {
  docker buildx imagetools inspect "$1" --format '{{json .Manifest.Digest}}' 2>/dev/null \
    | tr -d '"' || true
}

rel_step "Promoting NodeGarden ${VERSION} to ${GHCR_NAMESPACE}"
rel_info "these images have already been built, loaded, executed on both"
rel_info "architectures, scanned and validated. Nothing is rebuilt here."

promoted=()
for name in "${RELEASE_IMAGES[@]}"; do
  layout="$(oci_layout_dir "$name")"
  ref="$(image_ref "$name" "$VERSION")"
  index_digest="$(qualified "$name" index)"

  [ -d "$layout" ] || rel_die \
    "no qualified OCI layout at ${layout}.
    dist/images.json describes an object that is not on disk, so the bytes
    it names cannot be the bytes that would be published."

  rel_step "${ref}"
  rel_info "qualified index ${index_digest}"

  # ── Immutability, decided on digests ────────────────────────
  # The default rule is unchanged: a versioned reference that already exists
  # is not overwritten. What is new is that "already exists" is no longer the
  # end of the conversation.
  #
  # Publishing two images is not atomic, so a run can genuinely fail with the
  # Hub published and the Frontend not. Refusing every retry would make that
  # state unrecoverable except by burning a version number; allowing every
  # retry would make a released version mutable. Neither is acceptable, so
  # the digest decides:
  #
  #   same digest   the registry already holds the exact object this run
  #                 qualified. Republishing it would change nothing. A resume
  #                 may continue — but still only when an operator has said
  #                 so explicitly, because "nothing changed" is a claim worth
  #                 making deliberately.
  #
  #   different     someone would be silently given different software under
  #                 a version they may already have installed. This is
  #                 refused unconditionally. NODEGARDEN_ALLOW_REPUBLISH does
  #                 NOT permit it: that override means "resume identical
  #                 content", not "overwrite a release".
  existing="$(registry_index_digest "$ref")"
  if [ -n "$existing" ]; then
    if [ "$existing" != "$index_digest" ]; then
      rel_die "${ref} already exists, and holds DIFFERENT bytes.
    published index  ${existing}
    qualified index  ${index_digest}
    A released version is immutable: anybody who installed ${VERSION} must
    keep getting the software they installed. This is refused whether or not
    NODEGARDEN_ALLOW_REPUBLISH is set — that override exists to resume a
    publish of identical content, not to replace a release.
    Bump VERSION to the next alpha.N in a signed-off commit and tag that."
    fi
    if [ "${NODEGARDEN_ALLOW_REPUBLISH:-0}" != "1" ]; then
      rel_die "${ref} is already published at ${existing}.
    That is the same object this run qualified, so this looks like a resume
    of an interrupted publish. Nothing is done automatically: re-run with
    NODEGARDEN_ALLOW_REPUBLISH=1 to continue, and record why."
    fi
    rel_warn "${ref} already holds this exact object — resuming, nothing to push"
    promoted+=("$ref")
    continue
  fi

  # ── The push ────────────────────────────────────────────────
  # An absolute path: buildx resolves oci-layout:// against its own working
  # directory, not this script's caller's.
  docker buildx imagetools create \
    --tag "$ref" \
    "oci-layout://$(cd "$layout" && pwd)@${index_digest}" \
    || rel_die "could not promote ${layout} to ${ref}"
  rel_ok "${ref} published"
  promoted+=("$ref")
done

# ── Verify the registry received exactly what was qualified ───
# Not optimism: the registry is asked what it now holds, and every digest is
# compared with the one recorded before the push. A registry does not mint
# these digests — they are content addresses, computed from the bytes — so
# equality here means the object in the registry IS the object that was
# smoke tested on both architectures.
rel_step "Verifying published digests"
python3 - "$IMAGES_JSON" "$GHCR_NAMESPACE" "$VERSION" <<'PY'
import json, subprocess, sys

images_path, namespace, version = sys.argv[1:4]
images = json.load(open(images_path))
REQUIRED = ("linux/amd64", "linux/arm64")
problems = []

for name, entry in images.items():
    ref = f"{namespace}/{name}:{version}"
    raw = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", ref, "--raw"],
        capture_output=True, text=True)
    digest = subprocess.run(
        ["docker", "buildx", "imagetools", "inspect", ref,
         "--format", "{{json .Manifest.Digest}}"],
        capture_output=True, text=True)
    if raw.returncode != 0 or digest.returncode != 0:
        problems.append(f"{ref}: published, but the registry cannot be read back")
        continue

    published_index = digest.stdout.strip().strip('"')
    if published_index != entry["index_digest"]:
        problems.append(
            f"{ref}: registry holds index {published_index}, but the qualified "
            f"object is {entry['index_digest']}")

    index = json.loads(raw.stdout)
    published = {}
    for manifest in index.get("manifests", []):
        platform = manifest.get("platform") or {}
        architecture = platform.get("architecture")
        if architecture and architecture != "unknown":
            published[f"{platform.get('os', 'linux')}/{architecture}"] = manifest["digest"]

    for wanted in REQUIRED:
        if wanted not in published:
            problems.append(f"{ref}: the published index has no {wanted}")
        elif published[wanted] != entry["platforms"].get(wanted):
            problems.append(
                f"{ref}: registry holds {wanted} {published[wanted]}, but the "
                f"qualified object is {entry['platforms'].get(wanted)}")

    print(f"  {ref}")
    print(f"    index          {published_index}")
    for platform in REQUIRED:
        print(f"    {platform:14s} {published.get(platform, '<absent>')}")

if problems:
    print("✗ the registry does not hold the qualified object:", file=sys.stderr)
    for problem in problems:
        print(f"    {problem}", file=sys.stderr)
    print("    A published reference now exists that this release cannot "
          "vouch for. Do not announce this version; investigate before "
          "anybody installs it.", file=sys.stderr)
    raise SystemExit(1)
PY

echo
rel_ok "Promoted ${#promoted[@]} image(s), byte for byte:"
for ref in "${promoted[@]}"; do
  rel_info "$ref"
done
rel_info "GHCR package visibility is a separate, manual setting —"
rel_info "see docs/distribution/RELEASING.md."
