#!/usr/bin/env bash
#
# prove-offline-load.sh — prove the embedded container archives can actually
# be loaded by the Docker Engine an Appliance runs, with no registry.
#
#   scripts/appliance/payload/prove-offline-load.sh <payload-dir>
#
# "docker save produced it, so docker load will accept it" is an assumption,
# and the first machine to test it would be a user's Pi on its first boot.
# This runs the real thing instead:
#
#   * a DISPOSABLE Docker daemon, in its own container, with its own storage;
#   * NO NETWORK AT ALL (--network none), so a load that silently fell back
#     to pulling from a registry cannot pass;
#   * the same Docker version the D3.2 image installs, so the answer is about
#     the appliance rather than about this laptop.
#
# It then asks the only question that matters: are the four Compose-required
# refs now present, at the right architecture, from the archives alone.
#
# NOTHING IS STARTED. D3.4 owns first-boot loading and install.sh owns
# starting the stack. This proves loadability and measures the disk a load
# costs — that measurement is what the image builder sizes the rootfs from.
#
# The daemon is created here and destroyed here. It never touches the
# developer's own Docker state: no prune, no image removal, no shared socket.
#
# Options:
#   --docker-version=X   dind image tag to prove against (default: 29.7.2)
#   --keep               Leave the disposable daemon running for inspection
#   --json=PATH          Write the measurements to PATH

set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
# shellcheck source=scripts/appliance/payload/lib.sh
source "${SCRIPT_DIR}/lib.sh"

PAYLOAD_ROOT=""
DOCKER_VERSION="29.7.2"
KEEP=0
JSON_OUT=""

while [ $# -gt 0 ]; do
  case "$1" in
    --docker-version=*) DOCKER_VERSION="${1#*=}" ;;
    --keep)             KEEP=1 ;;
    --json=*)           JSON_OUT="${1#*=}" ;;
    -h|--help) sed -n '2,30p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) pay_fail "Unknown option: $1" "" "Run with --help." ;;
    *)  PAYLOAD_ROOT="$1" ;;
  esac
  shift
done

[ -n "$PAYLOAD_ROOT" ] || pay_fail "No payload directory given" "" \
  "Usage: ${SCRIPT_PATH} <payload-dir>"
PAYLOAD_ROOT="$(readlink -f "$PAYLOAD_ROOT")"
[ -d "$PAYLOAD_ROOT" ] || pay_fail "No such payload directory: ${PAYLOAD_ROOT}" "" ""

command -v docker >/dev/null 2>&1 || pay_fail \
  "Docker is not available on this machine" \
  "The offline load proof runs a disposable Docker daemon inside a container." ""
docker info >/dev/null 2>&1 || pay_fail "The Docker daemon is not responding" "" ""

payload_load_manifest "${PAYLOAD_ROOT}/${PAYLOAD_MANIFEST_NAME}"

DIND_IMAGE="docker:${DOCKER_VERSION}-dind"
# Two daemons, because the two image stores behave differently and an
# Appliance must work on either. The containerd snapshotter (Docker 29's
# default) keeps the compressed blobs; the classic overlay2 graphdriver
# unpacks every layer at load time and costs roughly 2.6x the disk. The
# larger number is the one D3.4 must have room for.
CONTAINERS=()

cleanup_proof() {
  local rc=$? name
  [ "$KEEP" -eq 1 ] && return $rc
  for name in ${CONTAINERS+"${CONTAINERS[@]}"}; do
    # -v removes the anonymous volume dind creates for /var/lib/docker along
    # with the container. Without it an interrupted or failed proof leaves a
    # multi-hundred-MB dangling volume in the developer's Docker, which is
    # exactly the state this script promises above never to touch. It is
    # scoped: -v removes only anonymous volumes of THIS container, never a
    # named volume and never the read-only payload bind mount.
    docker rm -f -v "$name" >/dev/null 2>&1 || true
  done
  return $rc
}
# A signal must ABORT the proof, not merely run cleanup and then resume its
# next docker command. Bash may defer signal traps while waiting for a child;
# a returning INT/TERM trap can otherwise continue into the next load proof.
# The EXIT trap is the single owner of scoped daemon/volume cleanup.
trap cleanup_proof EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo
echo "NodeGarden Appliance payload — offline load proof"
echo "  payload:  ${PAYLOAD_ROOT}"
echo "  candidate: ${MF_CANDIDATE_ID}"
echo "  engine:   ${DIND_IMAGE} (D3.2 installs docker-ce ${DOCKER_VERSION})"

docker image inspect "$DIND_IMAGE" >/dev/null 2>&1 || {
  pay_info "Fetching ${DIND_IMAGE}"
  docker pull -q "$DIND_IMAGE" >/dev/null || pay_fail \
    "Could not fetch ${DIND_IMAGE}" \
    "The proof runs against the Docker version the Appliance actually installs, so a different one is not substituted." ""
}

PROOF_FAIL=0
LOAD_BYTES_DEFAULT=0
LOAD_BYTES_GRAPHDRIVER=0

# $1 label   $2 extra dockerd args   $3 name of the variable to store bytes in
run_proof() {
  local label="$1" extra="$2" outvar="$3"
  local name="ng-payload-proof-$$-${label}"
  pay_step "Load proof — ${label}"

  # Claimed BEFORE it is created. `docker run -d` can create a container and
  # still exit non-zero — a daemon that starts and immediately dies, a hiccup
  # after the container record exists — and a name registered only on success
  # would leave that container, and its anonymous volume, owned by nobody.
  # Registering first can at worst make cleanup ask about a name that was
  # never created, which it already tolerates.
  CONTAINERS+=("$name")

  # --network none is the whole point: a daemon with no route to any registry
  # cannot quietly turn a broken archive into a successful pull.
  # shellcheck disable=SC2086
  docker run -d --name "$name" --privileged --network none \
    -e DOCKER_TLS_CERTDIR= \
    -v "${PAYLOAD_ROOT}:/payload:ro" \
    "$DIND_IMAGE" $extra >/dev/null || pay_fail \
    "Could not start the disposable ${label} daemon" "" ""

  local i=0
  while [ "$i" -lt 60 ]; do
    docker exec "$name" docker info >/dev/null 2>&1 && break
    i=$((i + 1)); sleep 1
  done
  docker exec "$name" docker info >/dev/null 2>&1 || pay_fail \
    "The disposable ${label} daemon did not come up" "" ""

  local driver
  driver="$(docker exec "$name" docker info --format '{{.Driver}}' 2>/dev/null)"
  pay_info "store: ${driver}"

  # Prove the isolation rather than asserting it in a comment.
  if docker exec "$name" sh -c 'timeout 5 getent hosts registry-1.docker.io' >/dev/null 2>&1; then
    pay_warn "the proof daemon can resolve a registry — isolation is not what it claims"
    PROOF_FAIL=$((PROOF_FAIL + 1))
  else
    pay_ok "no registry is reachable from the proof daemon"
  fi

  local before after image_count
  before="$(docker exec "$name" sh -c 'du -sb /var/lib/docker 2>/dev/null | cut -f1')"

  local logical
  for logical in ${MF_IMAGES}; do
    local archive; archive="$(payload_mf "$logical" ARCHIVE)"
    if docker exec "$name" docker load -q -i "/payload/${archive}" >/dev/null 2>&1; then
      pay_ok "loaded ${logical}"
    else
      pay_warn "FAILED to load ${logical} (${archive})"
      PROOF_FAIL=$((PROOF_FAIL + 1))
    fi
  done

  # The refs Compose will look for, present at the right architecture.
  for logical in ${MF_IMAGES}; do
    local ref arch
    ref="$(payload_mf "$logical" COMPOSE_REF)"
    arch="$(docker exec "$name" docker image inspect "$ref" \
              --format '{{.Architecture}}/{{.Os}}' 2>/dev/null || true)"
    if [ "$arch" = "arm64/linux" ]; then
      pay_ok "$(printf '%-46s %s' "$ref" "$arch")"
    else
      pay_warn "${ref} is ${arch:-ABSENT after load}, expected arm64/linux"
      PROOF_FAIL=$((PROOF_FAIL + 1))
    fi
  done

  image_count="$(docker exec "$name" docker image ls -q | wc -l)"
  [ "$image_count" -eq "$(printf '%s\n' ${MF_IMAGES} | wc -l)" ] || {
    pay_warn "the store holds ${image_count} images, expected $(printf '%s\n' ${MF_IMAGES} | wc -l)"
    PROOF_FAIL=$((PROOF_FAIL + 1))
  }

  # Nothing was started. Stated as a check, because "do not start containers"
  # is a D3.3 boundary and boundaries are asserted, not remembered.
  local running
  running="$(docker exec "$name" docker ps -aq | wc -l)"
  [ "$running" -eq 0 ] && pay_ok "no containers were created" \
    || { pay_warn "${running} container(s) exist in the proof daemon"; PROOF_FAIL=$((PROOF_FAIL + 1)); }

  after="$(docker exec "$name" sh -c 'du -sb /var/lib/docker 2>/dev/null | cut -f1')"
  printf -v "$outvar" '%s' "$(( after - before ))"
  pay_info "load cost: $(numfmt --to=iec --suffix=B "$(( after - before ))")"

  # -v: take the /var/lib/docker anonymous volume with the container. The
  # measurement above is already read out of the running daemon, so nothing
  # downstream depends on that volume surviving removal.
  [ "$KEEP" -eq 1 ] || { docker rm -f -v "$name" >/dev/null 2>&1 || true; }
}

run_proof "default"     ""                                                            LOAD_BYTES_DEFAULT
run_proof "graphdriver" "--feature containerd-snapshotter=false --storage-driver overlay2" LOAD_BYTES_GRAPHDRIVER

WORST=$LOAD_BYTES_DEFAULT
[ "$LOAD_BYTES_GRAPHDRIVER" -gt "$WORST" ] && WORST=$LOAD_BYTES_GRAPHDRIVER

if [ -n "$JSON_OUT" ]; then
  mkdir -p "$(dirname "$JSON_OUT")"
  cat > "$JSON_OUT" <<JSON
{
  "docker_version": "${DOCKER_VERSION}",
  "network": "none",
  "registry_used": false,
  "load_bytes_default_store": ${LOAD_BYTES_DEFAULT},
  "load_bytes_graphdriver": ${LOAD_BYTES_GRAPHDRIVER},
  "load_bytes_worst_case": ${WORST},
  "failures": ${PROOF_FAIL}
}
JSON
  pay_info "measurements: ${JSON_OUT}"
fi

echo
if [ "$PROOF_FAIL" -eq 0 ]; then
  echo -e "${P_OK}OFFLINE LOAD PROVED${P_OFF} — all $(printf '%s\n' ${MF_IMAGES} | wc -l) archives load with no registry"
  echo "  worst-case load cost: $(numfmt --to=iec --suffix=B "$WORST") (classic overlay2 graphdriver)"
  echo "  default-store cost:   $(numfmt --to=iec --suffix=B "$LOAD_BYTES_DEFAULT") (containerd snapshotter)"
  echo
  exit 0
fi
echo -e "${P_ERR}OFFLINE LOAD PROOF FAILED${P_OFF} — ${PROOF_FAIL} problem(s)"
echo
exit 1
