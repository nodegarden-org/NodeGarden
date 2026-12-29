#!/usr/bin/env bash
#
# smoke-images.sh — is each release image actually a NodeGarden image?
#
#   scripts/release/smoke-images.sh                       # this host's platform
#   scripts/release/smoke-images.sh --platform linux/amd64
#   scripts/release/smoke-images.sh --platform linux/arm64
#
# Bounded on purpose. The Hub's behaviour is covered by hub/tests, and running
# that suite again inside each architecture image would prove nothing new
# while taking ten minutes under emulation. What these checks answer is the
# question only the built image can answer:
#
#   did the right files end up inside it, for the right architecture,
#   with the right identity on the outside?
#
# The foreign-architecture run needs QEMU binfmt registered on the host
# (docker/setup-qemu-action in CI, `docker run --privileged tonistiigi/binfmt`
# locally). Without it, the arm64 image cannot be started here and the run
# says so rather than passing quietly.
#
# NOTHING HERE MAY COME FROM A REGISTRY
# -------------------------------------
# The point of a smoke test is to execute the bytes this release just built.
# Checking `docker image inspect <ref>` was not enough to guarantee that: on
# a host whose store held the amd64 variant of a ref, `docker run --platform
# linux/arm64 <same ref>` would happily go and PULL the arm64 variant from
# the registry and test that instead — the one image in the world that had
# not been qualified here.
#
# Two independent protections, because this is the claim the release rests on:
#
#   --pull=never       on every container this script starts, so no run can
#                      be satisfied by a registry under any circumstances
#   require_platform   the requested platform must already be in the local
#                      store, proved before the first container starts
#
# The images are addressed in a local-only namespace (nodegarden/…), never
# the GHCR one, so there is no registry coordinate to fall back to either.

set -euo pipefail
# shellcheck source=scripts/release/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

PLATFORM=""
# Which local images to smoke. The qualified objects are loaded from
# dist/oci/<name>/ under the local namespace, and that is what is tested —
# one multi-platform image per product, holding every platform this release
# claims, so both architectures are selected out of the same qualified bytes.
NAMESPACE="$LOCAL_IMAGE_NAMESPACE"
while [ $# -gt 0 ]; do
  case "$1" in
    --platform) PLATFORM="${2:?--platform needs a value}"; shift 2 ;;
    --namespace) NAMESPACE="${2:?--namespace needs a value}"; shift 2 ;;
    -h|--help) sed -n '2,38p' "$0" | sed 's/^#\{0,1\} \{0,1\}//'; exit 0 ;;
    *) rel_die "unknown option: $1" ;;
  esac
done

VERSION="$(read_version)"
validate_version "$VERSION"

# The platform under test is always explicit, even when it is this machine's
# own. "native" used to mean "whatever this host happens to be", which on an
# arm64 host silently smoke tested arm64 twice and amd64 never.
NATIVE_PLATFORM="linux/$(docker version --format '{{.Server.Arch}}' 2>/dev/null || echo amd64)"
PLATFORM="${PLATFORM:-$NATIVE_PLATFORM}"
LABEL="$PLATFORM"

# Every container this script starts, without exception. --pull=never turns
# "Docker might fetch this from a registry" from a judgement call into an
# impossibility.
RUN_ARGS=(--pull=never --platform "$PLATFORM")

failures=0
check() {
  local what="$1"; shift
  local output
  if output="$("$@" 2>&1)"; then
    rel_ok "${what}${output:+ — ${output}}"
  else
    rel_warn "FAILED: ${what}"
    printf '%s\n' "$output" | sed 's/^/      /' >&2
    failures=$((failures + 1))
  fi
}

run() {  # run <image> <shell command>
  docker run --rm "${RUN_ARGS[@]}" --entrypoint sh "$1" -c "$2"
}

# The image under test must already be on this machine, FOR THE PLATFORM
# under test. The distinction is the whole point: a ref can be present while
# the platform being asked for is not, and that is exactly the case where a
# registry pull used to step in and satisfy the run with unqualified bytes.
#
# `docker image inspect --platform` answers the precise question — is this
# platform of this ref in the local store — and never contacts a registry.
require_platform() {
  local ref="$1"
  docker image inspect --platform "$PLATFORM" "$ref" >/dev/null 2>&1 || rel_die \
    "${ref} has no ${PLATFORM} variant in this machine's image store.
    Smoke tests never pull: they execute the exact object this release built
    and loaded from dist/oci/. A missing platform means the qualified
    multi-platform object was not loaded — which needs the containerd image
    store — not that the image should be fetched from somewhere.
    Run scripts/release/build-images.sh first."
}

expected_arch() {
  case "$PLATFORM" in
    linux/arm64) printf 'aarch64\n' ;;
    linux/amd64) printf 'x86_64\n' ;;
    *) rel_die "no expected uname -m known for platform '${PLATFORM}'" ;;
  esac
}

ARCH="$(expected_arch)"

# ── Hub ───────────────────────────────────────────────────────
HUB="${NAMESPACE}/hub:${VERSION}"
rel_step "Hub — ${HUB} (${LABEL})"
require_platform "$HUB"

check "runs and reports ${ARCH}" \
  bash -c "test \"\$(docker run --rm ${RUN_ARGS[*]} --entrypoint uname '${HUB}' -m)\" = '${ARCH}'"

check "the application imports" \
  docker run --rm "${RUN_ARGS[@]}" --entrypoint python "$HUB" \
    -c 'import nodegarden.main; import nodegarden.init; print("nodegarden imports")'

# The version has to be observable from inside the image, not only from the
# tag on the outside — /api/health is what an installer and a support request
# both read.
check "reports version ${VERSION}" \
  docker run --rm "${RUN_ARGS[@]}" --entrypoint python "$HUB" \
    -c "from nodegarden.version import hub_version; v = hub_version(); assert v == '${VERSION}', v; print(v)"

# esptool is what flashes a node. A missing or wrong-architecture binary here
# means a Hub that installs fine and cannot do the one thing a new user does
# first.
check "esptool is present and runs" \
  run "$HUB" 'python -m esptool version 2>&1 | head -1'

check "the firmware seed is present" \
  run "$HUB" 'test -f /app/firmware_targets/esp32/release/firmware.bin && \
              sha256sum /app/firmware_targets/esp32/release/firmware.bin | cut -c1-16'

check "the firmware seed matches the source tree" \
  bash -c "test \"\$(docker run --rm ${RUN_ARGS[*]} --entrypoint sha256sum '${HUB}' \
      /app/firmware_targets/esp32/release/firmware.bin | cut -d' ' -f1)\" \
    = \"\$(sha256sum '${REPO_ROOT}/hub/firmware_targets/esp32/release/firmware.bin' | cut -d' ' -f1)\""

check "carries the NodeGarden license" \
  run "$HUB" 'head -1 /app/LICENSE'

check "the license is the project's, byte for byte" \
  bash -c "docker run --rm ${RUN_ARGS[*]} --entrypoint cat '${HUB}' /app/LICENSE \
    | cmp -s - '${REPO_ROOT}/LICENSE'"

check "carries no source tree or tests" \
  run "$HUB" '! test -d /app/tests && ! test -d /app/hub && echo "no tests, no source"'

# ── Frontend ──────────────────────────────────────────────────
FRONTEND="${NAMESPACE}/frontend:${VERSION}"
rel_step "Frontend — ${FRONTEND} (${LABEL})"
require_platform "$FRONTEND"

check "runs and reports ${ARCH}" \
  bash -c "test \"\$(docker run --rm ${RUN_ARGS[*]} --entrypoint uname '${FRONTEND}' -m)\" = '${ARCH}'"

check "nginx is present" \
  run "$FRONTEND" 'nginx -v 2>&1'

check "the site configuration is installed" \
  run "$FRONTEND" 'test -f /etc/nginx/conf.d/default.conf && \
                   grep -c proxy_pass /etc/nginx/conf.d/default.conf'

check "the built SPA is served" \
  run "$FRONTEND" 'test -f /usr/share/nginx/html/index.html && \
                   ls /usr/share/nginx/html/assets/*.js >/dev/null && echo "index.html + assets"'

check "carries the NodeGarden license" \
  run "$FRONTEND" 'head -1 /usr/share/nginx/html/LICENSE.txt'

check "the license is the project's, byte for byte" \
  bash -c "docker run --rm ${RUN_ARGS[*]} --entrypoint cat '${FRONTEND}' \
      /usr/share/nginx/html/LICENSE.txt | cmp -s - '${REPO_ROOT}/LICENSE'"

check "third-party notices are present" \
  run "$FRONTEND" 'test -f /usr/share/nginx/html/THIRD_PARTY_LICENSES.md && \
                   test -f /usr/share/nginx/html/fonts/inter/OFL.txt && \
                   echo "THIRD_PARTY_LICENSES.md + Inter OFL"'

# The one behavioural check worth the seconds: nginx must actually start and
# answer. A config that fails to parse is an image that installs and then
# never serves the UI.
#
# --add-host fastapi:127.0.0.1 is required, and is a real property of this
# image rather than a workaround. nginx resolves `proxy_pass http://fastapi`
# once, at startup, and refuses to start if the name does not exist — so this
# image cannot run outside the Compose network that provides the Hub. Without
# the stub host the container exits with "host not found in upstream", which
# is correct behaviour and would make this a test of Docker's DNS rather than
# of the image. The stub satisfies startup resolution; nothing here proxies.
rel_step "Frontend — serving (${LABEL})"
CONTAINER="$(docker run -d "${RUN_ARGS[@]}" --add-host fastapi:127.0.0.1 \
             -p 127.0.0.1:0:8080 "$FRONTEND")"
serving_cleanup() { docker rm -f "$CONTAINER" >/dev/null 2>&1 || true; }
trap serving_cleanup EXIT

# Reached over the published port from the host, not with `docker exec`: that
# is the path a user's browser takes, and it works the same for an emulated
# foreign-architecture container.
ENDPOINT="http://$(docker port "$CONTAINER" 8080 | head -1)"

deadline=$(( $(date +%s) + 90 ))
serving=0
until curl -fsS -o /dev/null --max-time 3 "${ENDPOINT}/nginx-health" 2>/dev/null; do
  if [ "$(date +%s)" -ge "$deadline" ] \
     || [ "$(docker inspect -f '{{.State.Running}}' "$CONTAINER" 2>/dev/null)" != "true" ]; then
    rel_warn "FAILED: nginx never answered ${ENDPOINT}/nginx-health"
    docker logs "$CONTAINER" 2>&1 | tail -15 | sed 's/^/      /' >&2
    failures=$((failures + 1))
    break
  fi
  sleep 2
  serving=$((serving + 1))
done
if curl -fsS -o /dev/null --max-time 3 "${ENDPOINT}/nginx-health" 2>/dev/null; then
  rel_ok "nginx answers /nginx-health on ${ENDPOINT}"
  check "serves the SPA" \
    bash -c "curl -fsS --max-time 5 '${ENDPOINT}/' | grep -o '<title>[^<]*</title>'"
  check "serves the license over HTTP" \
    bash -c "curl -fsS --max-time 5 '${ENDPOINT}/LICENSE.txt' | head -1"
  check "unknown paths fall back to the SPA" \
    bash -c "curl -fsS --max-time 5 '${ENDPOINT}/garden/anything' | grep -q '<div id=\"root\"'"
fi
serving_cleanup
trap - EXIT

# ── Verdict ───────────────────────────────────────────────────
echo
if [ "$failures" -gt 0 ]; then
  rel_die "${failures} smoke check(s) failed for ${LABEL}"
fi
rel_ok "Both release images passed the smoke tests for ${LABEL}"
