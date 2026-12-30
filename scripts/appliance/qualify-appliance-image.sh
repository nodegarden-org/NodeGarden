#!/usr/bin/env bash
#
# qualify-appliance-image.sh — qualify a finished appliance image.
#
#   ./scripts/appliance/qualify-appliance-image.sh <artifact.img.xz>
#
# Runs against the EXACT bytes the builder produced, not against the
# workspace it produced them in. Two levels:
#
#   Level 1  static — integrity, partition table, filesystems, Pi 4 boot
#            structure, OS identity, the payload contract, and the absence
#            of any NodeGarden installation.
#   Level 2  mounted/chroot — the ARM64 userspace itself: Docker, Compose,
#            Avahi, Chrony, the Docker state boundary, and the embedded
#            payload read straight out of the mounted filesystem.
#
# TWO CONTRACTS, ONE QUALIFIER
#
#   D3.2  prepared image  — no payload, and the payload root must be ABSENT
#   D3.3  payload image   — the verified payload, and STILL no installation
#   D3.4  firstboot image — payload plus static asynchronous convergence, and
#                           (D4.1b) the bootstrap status service with its
#                           runtime-only early identity unit, plus D4.2's
#                           convergence-owned status writer library,
#                           (D4.3.1) the static local retry-convergence unit
#                           and (D4.4.2.1) the enabled, unprivileged retry
#                           bridge with its account and single polkit rule
#   D3.5  hygiene image   — D3.4 plus clone-safe golden-image sanitation
#
# Which one is expected is settled before anything is checked (--expect), so
# a D3.3 build whose payload silently failed to stage cannot pass by being
# graded as a D3.2 image. That is the failure mode auto-detection alone would
# have.
#
# Nothing is started. No Docker daemon runs, no container is created, and no
# archive is loaded. Every answer comes from the image at rest.
#
# Options:
#   --expect=auto|prepared|payload|firstboot|hygiene
#                                    Which contract to hold the image to
#                                    (default: auto — detect and report)
#   --keep-work                      Keep this run's scratch for debugging.
#                                    Never reused by a later operation.
#   --payload-pins=FILE              Image pins the embedded payload must
#                                    verify against, and which the image must
#                                    carry as its runtime pins (default:
#                                    scripts/appliance/payload/images.pin)
#   --payload-identity=SHA           Whole-payload identity the embedded payload
#                                    must measure to (Closed Alpha Factory)
#
# Like the builder, this needs root, and dispatches itself into a privileged
# container when it does not have it.

set -euo pipefail

SCRIPT_PATH="$(readlink -f "${BASH_SOURCE[0]}")"
SCRIPT_DIR="$(dirname "$SCRIPT_PATH")"
# shellcheck source=scripts/appliance/lib.sh
source "${SCRIPT_DIR}/lib.sh"
# shellcheck source=scripts/appliance/workspace.sh
source "${SCRIPT_DIR}/workspace.sh"

# shellcheck source=scripts/appliance/payload/lib.sh
source "${SCRIPT_DIR}/payload/lib.sh"
# shellcheck source=scripts/appliance/hygiene.sh
source "${SCRIPT_DIR}/hygiene.sh"
# The dependency library, for DEPS_LOCAL_REPO_PATH. The qualifier asserts that
# the build's offline-repository staging is GONE from the finished image, and
# it must ask about the same path the build mounted — not a second copy of it
# that could drift.
# shellcheck source=scripts/appliance/deps/lib.sh
source "${SCRIPT_DIR}/deps/lib.sh"
# shellcheck source=scripts/appliance/builder/lib.sh
source "${SCRIPT_DIR}/builder/lib.sh"
# shellcheck source=scripts/appliance/builder/host.sh
source "${SCRIPT_DIR}/builder/host.sh"

TARGET="rpi4-arm64"
ARTIFACT=""
EXPECT="auto"
KEEP_WORK=0
Q_PAYLOAD_PINS=""
Q_EXPECTED_IDENTITY=""

while [ $# -gt 0 ]; do
  case "$1" in
    --target=*)  TARGET="${1#*=}" ;;
    --expect=*)  EXPECT="${1#*=}" ;;
    --keep-work) KEEP_WORK=1 ;;
    --payload-pins=*)     Q_PAYLOAD_PINS="${1#*=}" ;;
    --payload-identity=*) Q_EXPECTED_IDENTITY="${1#*=}" ;;
    --native)   : ;;
    -h|--help)  sed -n '2,36p' "$SCRIPT_PATH" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *)          ARTIFACT="$1" ;;
  esac
  shift
done

case "$EXPECT" in
  auto|prepared|payload|firstboot|hygiene) ;;
  *) app_fail "--expect must be auto, prepared, payload, firstboot or hygiene (got '${EXPECT}')" "" "" ;;
esac

if [ -n "$Q_PAYLOAD_PINS" ]; then
  Q_PAYLOAD_PINS="$(readlink -f "$Q_PAYLOAD_PINS")"
  [ -f "$Q_PAYLOAD_PINS" ] && [ -r "$Q_PAYLOAD_PINS" ] || app_fail \
    "--payload-pins is not a readable regular file" "$Q_PAYLOAD_PINS" ""
fi
[ -z "$Q_EXPECTED_IDENTITY" ] || [[ "$Q_EXPECTED_IDENTITY" =~ ^[0-9a-f]{64}$ ]] || app_fail \
  "--payload-identity must be a lowercase SHA-256" "" ""
Q_PINS_FILE="${Q_PAYLOAD_PINS:-${SCRIPT_DIR}/payload/images.pin}"

[ -n "$ARTIFACT" ] || app_fail "No artifact given" "" "Usage: ${SCRIPT_PATH} <artifact.img.xz>"
ARTIFACT="$(readlink -f "$ARTIFACT")"
[ -f "$ARTIFACT" ] || app_fail "No such artifact: ${ARTIFACT}" "" ""

appliance_load_base "${BASE_IMAGE_DIR}/${TARGET}.conf"

appliance_ws_init
APPLIANCE_ROOT="$APPLIANCE_WS_ROOT"

# ── This qualification's own workspace (D3.6.4) ────────────────
# Qualification decompresses a 5 GB image, attaches a loop device to it and
# mounts two filesystems. It used to do all of that in one fixed directory,
# qualify/<target>, which meant two qualifications — or a qualification and
# the build of the next image — could occupy the same path.
#
# Now: one lock, one fresh directory, released on the way out. The lock is
# separate from the build's, because qualification mutates nothing a build
# reads and there is no reason to make an operator choose between them.
RUN_DIR=""
WORK_DIR=""
APPLIANCE_QUALIFY_DISPOSED=0

qualify_finish_run() {
  local rc="${1:-0}"
  [ "$APPLIANCE_QUALIFY_DISPOSED" -eq 1 ] && return 0
  APPLIANCE_QUALIFY_DISPOSED=1
  [ -n "$RUN_DIR" ] || return 0
  if [ "$KEEP_WORK" -eq 1 ]; then
    appliance_ws_keep_run "$RUN_DIR"
    app_warn "Qualification scratch kept at ${RUN_DIR}"
    return 0
  fi
  appliance_ws_rm_run "$RUN_DIR" || app_warn "Could not remove ${RUN_DIR}"
  return 0
}
appliance_add_cleanup_hook qualify_finish_run

qualify_begin_run() {
  if [ "${NG_APPLIANCE_IN_RUNNER:-0}" = "1" ]; then
    RUN_DIR="${NG_APPLIANCE_RUN_DIR:-}"
    [ -n "$RUN_DIR" ] && [ -d "$RUN_DIR" ] || app_fail \
      "This runner was started without the workspace its qualification must use" \
      "The workspace is created on the host, under the qualification lock." \
      "Run it through its own entry point:
      ./scripts/appliance/qualify-appliance-image.sh <artifact>"
  else
    appliance_ws_lock "qualify-${TARGET}" "Qualifying a ${TARGET} artifact"
    appliance_ws_reap_stale_runs
    RUN_DIR="$(appliance_ws_new_run qualify "$TARGET")"
  fi
  WORK_DIR="${RUN_DIR}/work"
  mkdir -p "$WORK_DIR"
}

# ── The artifact set is the subject ────────────────────────────
# D3.6.3 hands over three files that are bound to each other by digest. A
# qualifier that accepted an image whose manifest had been left behind would
# be qualifying half a set and reporting a whole one.
#
# An image ALONE is still qualifiable — it is a legitimate thing to be handed,
# and the evidence checks report themselves as skipped. What is refused is a
# set that is INCOMPLETE: evidence naming a manifest that is not there, or a
# manifest with no evidence to bind it. Those are the shapes an interrupted
# publication leaves behind, and neither is a candidate.
EVIDENCE_SIDECAR="${ARTIFACT%.img.xz}.build.json"
INPUTS_MANIFEST="${ARTIFACT%.img.xz}.inputs.json"
if [ ! -f "$EVIDENCE_SIDECAR" ] && [ -f "$INPUTS_MANIFEST" ]; then
  app_fail \
    "This artifact set is incomplete" \
    "$(basename "$INPUTS_MANIFEST") is beside the image, but $(basename "$EVIDENCE_SIDECAR") is not.
  The evidence is the document that binds an image to its input manifest, and
  it is published last. A set missing exactly that member is what an
  interrupted publication leaves behind — not a candidate for qualification." \
    "Re-run the build that produced it, or qualify the image on its own by
  moving the orphaned manifest aside."
fi

# ── Container dispatch ─────────────────────────────────────────
if [ "$(id -u)" -ne 0 ]; then
  command -v docker >/dev/null 2>&1 || app_fail \
    "Qualification needs root, and Docker is not available to provide it in a container" "" \
    "sudo ${SCRIPT_PATH} ${ARTIFACT}"
  # The qualifier runs in the same frozen builder the image was built in,
  # and it no more constructs one than the builder does.
  RUNNER_HANDLE="$(appliance_builder_prepare)" || exit 1
  # The qualify profile: everything the build profile requires except a
  # network namespace, because qualification starts nothing and runs no
  # package transaction. It DOES require ARM64 emulation — Level 2 answers
  # its dpkg, docker, compose and systemctl questions by running the image's
  # own ARM64 userspace, so a host that cannot emulate ARM64 does not fail to
  # qualify the image, it fails to ask.
  app_step "Builder host contract"
  appliance_host_preflight qualify "$RUNNER_HANDLE"
  appliance_install_traps
  qualify_begin_run
  mkdir -p "$APPLIANCE_ROOT"
  qualify_args=("--target=${TARGET}" "--expect=${EXPECT}" --native)
  [ "$KEEP_WORK" -eq 1 ] && qualify_args+=(--keep-work)
  pins_mount=()
  if [ -n "$Q_PAYLOAD_PINS" ]; then
    qualify_args+=("--payload-pins=${Q_PAYLOAD_PINS}")
    pins_mount=(-v "${Q_PAYLOAD_PINS}:${Q_PAYLOAD_PINS}:ro")
  fi
  [ -z "$Q_EXPECTED_IDENTITY" ] || qualify_args+=("--payload-identity=${Q_EXPECTED_IDENTITY}")
  network_args=()
  case "${NG_APPLIANCE_RUNNER_NETWORK:-default}" in
    default) ;;
    none) network_args=(--network=none) ;;
    *) app_fail "Invalid NG_APPLIANCE_RUNNER_NETWORK" \
         "Expected 'none' or an unset variable; found '${NG_APPLIANCE_RUNNER_NETWORK}'." "" ;;
  esac
  exec docker run --rm --privileged --pull=never \
    "${network_args[@]+"${network_args[@]}"}" \
    -v "${REPO_ROOT}:${REPO_ROOT}:ro" \
    -v "${APPLIANCE_ROOT}:${APPLIANCE_ROOT}" \
    -v "$(dirname "$ARTIFACT"):$(dirname "$ARTIFACT")" \
    "${pins_mount[@]+"${pins_mount[@]}"}" \
    -e "NODEGARDEN_APPLIANCE_DIR=${APPLIANCE_ROOT}" \
    -e NG_APPLIANCE_IN_RUNNER=1 \
    -e "NG_APPLIANCE_RUN_DIR=${RUN_DIR}" \
    -w "$REPO_ROOT" "$RUNNER_HANDLE" \
    "$SCRIPT_PATH" "${qualify_args[@]}" "$ARTIFACT"
fi

# ── Result bookkeeping ─────────────────────────────────────────
Q_PASS=0; Q_FAIL=0
q_result() {
  local status="$1" label="$2" detail="${3:-}"
  if [ "$status" = "PASS" ]; then
    Q_PASS=$((Q_PASS + 1)); echo -e "  ${A_OK}PASS${A_OFF}  ${label}${detail:+ — ${detail}}"
  else
    Q_FAIL=$((Q_FAIL + 1)); echo -e "  ${A_ERR}FAIL${A_OFF}  ${label}${detail:+ — ${detail}}"
  fi
}
q_expect() {  # label, actual, expected
  if [ "$2" = "$3" ]; then q_result PASS "$1" "$2"; else q_result FAIL "$1" "got '${2}', expected '${3}'"; fi
}
q_true() {    # label, detail, condition already evaluated by caller
  if [ "$3" = "0" ]; then q_result PASS "$1" "$2"; else q_result FAIL "$1" "$2"; fi
}
q_absent() {  # label, path (relative to rootfs)
  if appliance_path_exists "${ROOT_MNT}$2"; then q_result FAIL "$1 absent" "found ${2}"; else q_result PASS "$1 absent" "$2"; fi
}
q_present() { # label, path (relative to rootfs)
  if appliance_path_exists "${ROOT_MNT}$2"; then q_result PASS "$1" "$2"; else q_result FAIL "$1" "missing ${2}"; fi
}

# A status writer library is inert image content. Systemd execution authority
# is different: no service or timer outside convergence may source the library
# or call its publication entry points, regardless of the unit's filename.
d42_find_independent_status_writer_units() {
  local root="$1" unit unit_file link_target rel timer_name target lib_alias=
  local -a units=() unit_dirs=()
  local -A writer_services=()
  # Follow a unit's symlink chain as the image would, setting unit_file: an
  # absolute target is an image path, '..' never climbs above the image root,
  # and /lib is read as /usr/lib. Every hop is resolved here, so an absolute
  # /lib -> /usr/lib link cannot carry any read into the host's /usr/lib.
  d42_image_unit_file() {  # root, unit
    local path="${2#"$1"}" link part rest hops=0
    local -a parts=()
    while [ -L "$1${path}" ]; do
      hops=$((hops + 1))
      link="$(readlink -- "$1${path}" 2>/dev/null || true)"
      [ "$hops" -le 40 ] && [ -n "$link" ] || { unit_file=; return 0; }
      case "$link" in
        /*) rest="${link}/" ;;
        *) rest="${path%/*}/${link}/" ;;
      esac
      parts=()
      while [ -n "$rest" ]; do
        part="${rest%%/*}"; rest="${rest#*/}"
        case "$part" in
          ''|.) ;;
          ..) [ "${#parts[@]}" -eq 0 ] || unset 'parts[-1]' ;;
          *) parts+=("$part") ;;
        esac
      done
      path=
      for part in "${parts[@]+"${parts[@]}"}"; do path+="/${part}"; done
      case "$path" in /lib|/lib/*) path="/usr${path}" ;; esac
    done
    unit_file="$1${path}"
  }
  unit_dirs=("${root}/etc/systemd/system" "${root}/usr/lib/systemd/system"
    "${root}/usr/local/lib/systemd/system")
  # Merged /usr: /lib is a symlink to usr/lib, so /lib/systemd/system IS the
  # /usr/lib/systemd/system scanned above. Scanning it again reports every
  # canonical unit a second time under its /lib alias, and an absolute target
  # would be resolved against the host rather than the image. Only the two
  # exact merged-/usr targets are an alias; a real /lib directory, or a link
  # anywhere else, is still scanned. Under the alias a unit's link chain is
  # followed by d42_image_unit_file, never by the host kernel.
  if [ -L "${root}/lib" ]; then
    case "$(readlink -- "${root}/lib" 2>/dev/null || true)" in
      usr/lib|/usr/lib) lib_alias=1 ;;
      *) unit_dirs+=("${root}/lib/systemd/system") ;;
    esac
  else
    unit_dirs+=("${root}/lib/systemd/system")
  fi
  mapfile -d '' -t units < <(
    find "${unit_dirs[@]}" \
      -maxdepth 1 \( -type f -o -type l \) \
      \( -name '*.service' -o -name '*.timer' \) -print0 2>/dev/null \
      || true
  )
  for unit in "${units[@]+"${units[@]}"}"; do
    unit_file="$unit"
    if [ -L "$unit" ]; then
      link_target="$(readlink -- "$unit" 2>/dev/null || true)"
      case "$link_target" in
        /*) unit_file="${root}${link_target}" ;;
        '') unit_file= ;;
        *) unit_file="$(dirname -- "$unit")/${link_target}" ;;
      esac
      [ -z "$lib_alias" ] || d42_image_unit_file "$root" "$unit"
    fi
    [ -n "$unit_file" ] && [ -f "$unit_file" ] || continue
    rel="${unit#"${root}"}"
    if grep -Eq '(/usr/lib/nodegarden-appliance/status/lib\.sh|ng_status_(publish|write))' "$unit_file"; then
      case "$unit" in *.service) writer_services["${unit##*/}"]=1 ;; esac
      printf '%s\n' "$rel"
    elif grep -Eq '/usr/lib/nodegarden-appliance/runtime/nodegarden-appliance-converge' "$unit_file"; then
      case "$unit" in *.service) writer_services["${unit##*/}"]=1 ;; esac
      [ "$rel" = /usr/lib/systemd/system/nodegarden-appliance-converge.service ] \
        || printf '%s\n' "$rel"
    fi
  done
  for unit in "${units[@]+"${units[@]}"}"; do
    case "$unit" in *.timer) ;; *) continue ;; esac
    unit_file="$unit"
    if [ -L "$unit" ]; then
      link_target="$(readlink -- "$unit" 2>/dev/null || true)"
      case "$link_target" in
        /*) unit_file="${root}${link_target}" ;;
        '') unit_file= ;;
        *) unit_file="$(dirname -- "$unit")/${link_target}" ;;
      esac
      [ -z "$lib_alias" ] || d42_image_unit_file "$root" "$unit"
    fi
    [ -n "$unit_file" ] && [ -f "$unit_file" ] || continue
    target="$(sed -n 's/^[[:space:]]*Unit[[:space:]]*=[[:space:]]*\([^[:space:]#;]*\.service\).*/\1/p' "$unit_file" | tail -n 1)"
    if [ -z "$target" ]; then
      timer_name="${unit##*/}"
      target="${timer_name%.timer}.service"
    fi
    [[ "$target" =~ ^[A-Za-z0-9_.@:-]+\.service$ ]] || continue
    [ "${writer_services[$target]:-}" = 1 ] || continue
    rel="${unit#"${root}"}"
    [ "$rel" = /usr/lib/systemd/system/nodegarden-appliance-converge.timer ] \
      && [ "$target" = nodegarden-appliance-converge.service ] \
      || printf '%s\n' "$rel"
  done
}

in_chroot() {
  chroot "$ROOT_MNT" /usr/bin/env -i \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    HOME=/root LC_ALL=C "$@"
}

appliance_install_traps
qualify_begin_run

echo
echo "NodeGarden Appliance image qualification"
echo "  artifact: ${ARTIFACT}"
echo "  expect:   ${EXPECT}"

# ══ Level 1 — static ═══════════════════════════════════════════
app_step "Level 1 — static qualification"

ARTIFACT_SHA="$(sha256sum "$ARTIFACT" | cut -d' ' -f1)"
ARTIFACT_BYTES="$(stat -c %s "$ARTIFACT")"
echo "  SHA256: ${ARTIFACT_SHA}"
echo "  Size:   $(appliance_human "$ARTIFACT_BYTES")"

rc=0; xz -t "$ARTIFACT" >/dev/null 2>&1 || rc=$?
q_true "xz integrity (xz -t)" "exit ${rc}" "$rc"
[ "$rc" -eq 0 ] || app_fail "The artifact is not a valid xz stream" "" ""

# ── The evidence that travels with the artifact ────────────────
# An image and its sidecar are handed over together, so the sidecar is part
# of what qualification is asked about. Its rule is not the image's rule:
#
#   BUILD EVIDENCE MUST IDENTIFY CONTENT,
#   NOT THE BUILD HOST'S FILESYSTEM LAYOUT.
#
# A candidate whose evidence names the machine that built it does not
# qualify, even when the image itself is spotless — that is precisely the
# case that got past every check here once already.
#
# Delegated to the release artifact scanner rather than reimplemented. There
# is one definition in this repository of what a developer path is, and a
# second one would drift from it. Absent evidence is reported rather than
# failed: qualification's subject is the artifact, and an image copied away
# from its sidecar is still qualifiable.
if [ -f "$EVIDENCE_SIDECAR" ]; then
  # Both generated documents, held to the same rule. The input manifest is
  # NodeGarden's output end to end exactly as the sidecar is, and it may
  # travel exactly as far, so it gets the same strict scan rather than a
  # weaker one of its own.
  scan_targets=(--evidence "$EVIDENCE_SIDECAR")
  scan_names="$(basename "$EVIDENCE_SIDECAR")"
  if [ -f "$INPUTS_MANIFEST" ]; then
    scan_targets+=(--evidence "$INPUTS_MANIFEST")
    scan_names="${scan_names}, $(basename "$INPUTS_MANIFEST")"
  fi
  if scan_out="$(python3 "${REPO_ROOT}/scripts/release/scan-artifacts.py" \
        "${scan_targets[@]}" 2>&1)"; then
    q_result PASS "generated documents name no build-host path" "$scan_names"
  else
    q_result FAIL "generated documents name no build-host path" \
      "$(printf '%s' "$scan_out" | sed -n 's/^ *FAIL *//p' | paste -sd'; ' -)"
  fi

  # ── D3.6.2D — the toolchain passport ─────────────────────────
  # What is asked here is STRUCTURAL: is the evidence complete, internally
  # consistent, and bound to this artifact's own sidecar.
  #
  # What is deliberately NOT asked is whether the machine that built this
  # image still exists, still runs that kernel, or still holds that binfmt
  # registration. Qualification's subject is an artifact, and an artifact does
  # not become unqualifiable because its build host rebooted. This qualifier
  # runs its own `qualify` host profile for the operations IT performs; that
  # is a separate question from what the build proved, and the evidence keeps
  # the two apart by naming the profile each result came from.
  #
  # A sidecar with no schema at all is every sidecar written before D3.6.2D.
  # It is reported as historical, not failed: evidence that was never recorded
  # is missing, not corrupt.
  while IFS=$'\t' read -r ev_status ev_label ev_detail; do
    [ -n "$ev_status" ] || continue
    if [ "$ev_status" = "INFO" ]; then
      app_info "${ev_label}: ${ev_detail}"
    else
      q_result "$ev_status" "$ev_label" "$ev_detail"
    fi
  done < <(python3 "${SCRIPT_DIR}/builder/evidence.py" qualify \
             --evidence="$EVIDENCE_SIDECAR" --profile=build \
             --artifact-sha256="$ARTIFACT_SHA" \
           || printf 'FAIL\ttoolchain evidence is readable\tthe evidence model refused this sidecar\n')

  # Which manifest the sidecar says it is bound to. Empty for a legacy
  # sidecar, which names none and is not thereby corrupt.
  EVIDENCE_INPUTS_SHA256="$(python3 "${SCRIPT_DIR}/builder/evidence.py" \
    inputs-sha256 --evidence="$EVIDENCE_SIDECAR" || true)"

  # ── D3.6.3 — the canonical input manifest ────────────────────
  # An image, the manifest saying what went into it and the evidence binding
  # the two are ONE artifact set. What makes them one is not that they share a
  # basename — a basename is a filing convention and copying a file preserves
  # it. It is that the sidecar records the image's bytes AND the manifest's
  # bytes, so any substitution breaks arithmetic rather than merely looking
  # odd.
  #
  # What is asked is STRUCTURAL, and deliberately answerable by somebody
  # holding three files and this repository: is the manifest canonical, is it
  # complete, and is it the exact document the evidence names. Whether the
  # original Pi OS download, the thirteen .deb objects and the payload are
  # still on this disk is a different question, and qualification must not
  # depend on a developer having a historical multi-gigabyte input cache.
  if [ -n "$EVIDENCE_INPUTS_SHA256" ]; then
    if [ -f "$INPUTS_MANIFEST" ]; then
      while IFS=$'\t' read -r in_status in_label in_detail; do
        [ -n "$in_status" ] || continue
        if [ "$in_status" = "INFO" ]; then
          app_info "${in_label}: ${in_detail}"
        else
          q_result "$in_status" "$in_label" "$in_detail"
        fi
      done < <(python3 "${SCRIPT_DIR}/builder/manifest.py" qualify \
                 --manifest="$INPUTS_MANIFEST" \
                 --recorded-sha256="$EVIDENCE_INPUTS_SHA256" \
                 --repo="$REPO_ROOT" \
               || printf 'FAIL\tinput manifest is readable\tthe manifest model refused this document\n')
    else
      q_result FAIL "input manifest travels with the artifact" \
        "the evidence names ${INPUTS_MANIFEST##*/} and it is not beside the image"
    fi
  elif [ -f "$INPUTS_MANIFEST" ]; then
    # A manifest with no evidence naming it is unbound: nothing says it
    # describes THIS build, so it is reported and not credited.
    app_info "input manifest: ${INPUTS_MANIFEST##*/} is present and the build evidence names no manifest — not checked"
  fi
else
  app_info "build evidence: no ${EVIDENCE_SIDECAR##*/} beside the artifact — not checked"
fi

QIMG="${WORK_DIR}/qualify.img"
xz --decompress --stdout "$ARTIFACT" > "$QIMG"
q_result PASS "decompression" "$(appliance_human "$(stat -c %s "$QIMG")") logical"

appliance_loop_attach "$QIMG" "$WORK_DIR"
PART_LABEL="$(sfdisk --json "$LOOP_DEV" | sed -n 's/.*"label": *"\([^"]*\)".*/\1/p' | head -1)"
q_true "partition table readable" "${PART_LABEL}" "$([ -n "$PART_LABEL" ] && echo 0 || echo 1)"

BOOT_PART=""; ROOT_PART=""
while read -r part; do
  [ -n "$part" ] || continue
  case "$(blkid -o value -s TYPE "$part" 2>/dev/null)" in
    vfat)           [ -n "$BOOT_PART" ] || BOOT_PART="$part" ;;
    ext2|ext3|ext4) [ -n "$ROOT_PART" ] || ROOT_PART="$part" ;;
  esac
done < <(lsblk -nlpo NAME "$LOOP_DEV" | tail -n +2)
q_true "boot filesystem present (vfat)" "${BOOT_PART:-none}" "$([ -n "$BOOT_PART" ] && echo 0 || echo 1)"
q_true "root filesystem present (ext4)" "${ROOT_PART:-none}" "$([ -n "$ROOT_PART" ] && echo 0 || echo 1)"
[ -n "$BOOT_PART" ] && [ -n "$ROOT_PART" ] || app_fail "The artifact has no usable partitions" "" ""

rc=0; e2fsck -f -n "$ROOT_PART" >/dev/null 2>&1 || rc=$?
q_true "root filesystem health (e2fsck -n)" "exit ${rc}" "$([ "$rc" -le 1 ] && echo 0 || echo 1)"
rc=0; fsck.vfat -n "$BOOT_PART" >/dev/null 2>&1 || rc=$?
q_true "boot filesystem health (fsck.vfat -n)" "exit ${rc}" "$([ "$rc" -le 1 ] && echo 0 || echo 1)"

ROOT_MNT="${WORK_DIR}/mnt/root"
appliance_mount "$ROOT_PART" "$ROOT_MNT" -o ro
BOOT_REL="$(awk '$3=="vfat" {print $2}' "${ROOT_MNT}/etc/fstab" | head -1)"
BOOT_MNT="${ROOT_MNT}${BOOT_REL}"
appliance_unmount "$ROOT_MNT"; appliance_untrack_mount "$ROOT_MNT"
appliance_mount "$ROOT_PART" "$ROOT_MNT"
appliance_mount "$BOOT_PART" "$BOOT_MNT"
q_result PASS "boot mount point read from the image" "$BOOT_REL"

# ── The build host must not be readable in the filesystem ──────
# ext4 keeps the directory a filesystem was last mounted on, in its
# superblock, and the kernel fills it in the first time a file is opened
# through that mount. So a released image can carry the build host's
# workspace path — /home/<developer>/... — inside the shipped filesystem,
# where no scan of the evidence documents would ever look.
#
# It was empty in every artifact this repository has produced, and only by
# luck: the kernel builds the string in a 64-byte buffer and gives up if it
# does not fit, and the old fixed workspace mount point happened to be
# exactly 64 characters long. A shorter home directory would have shipped it.
# The build now clears the field explicitly; this is where that is checked,
# on the artifact rather than on the builder's intentions.
if ! command -v dumpe2fs >/dev/null 2>&1; then
  # Never a silent pass. A check that cannot be performed is reported as one
  # that was not performed, because the alternative — an empty answer read as
  # a clean one — is how this field went unexamined in the first place.
  q_result FAIL "root filesystem names no build-host path" \
    "dumpe2fs is unavailable, so the last-mounted field could not be read"
else
  LAST_MOUNTED="$(dumpe2fs -h "$ROOT_PART" 2>/dev/null \
    | sed -n 's/^Last mounted on: *//p' | head -1)"
  case "${LAST_MOUNTED:-}" in
    ""|"<not available>")
      q_result PASS "root filesystem names no build-host path" "last-mounted field is empty" ;;
    *)
      q_result FAIL "root filesystem names no build-host path" \
        "ext4 last mounted on '${LAST_MOUNTED}'" ;;
  esac
fi

# ── OS identity ────────────────────────────────────────────────
OS_ID="$(sed -n 's/^ID=//p' "${ROOT_MNT}/etc/os-release" | tr -d '"')"
OS_VER="$(sed -n 's/^VERSION_ID=//p' "${ROOT_MNT}/etc/os-release" | tr -d '"')"
OS_CODE="$(sed -n 's/^VERSION_CODENAME=//p' "${ROOT_MNT}/etc/os-release" | tr -d '"')"
q_expect "Debian family" "$OS_ID" "debian"
q_expect "Debian version" "$OS_VER" "${BASE_DEBIAN_VERSION}"
q_expect "Debian codename" "$OS_CODE" "${BASE_DEBIAN_CODENAME}"
q_true "Raspberry Pi OS identity" "raspberrypi-sys-mods present" \
  "$([ -d "${ROOT_MNT}/usr/lib/raspberrypi-sys-mods" ] && echo 0 || echo 1)"

# ── Pi 4 boot structure ────────────────────────────────────────
q_true "Pi 4 device tree (bcm2711-rpi-4-b.dtb)" "" \
  "$([ -f "${BOOT_MNT}/bcm2711-rpi-4-b.dtb" ] && echo 0 || echo 1)"
q_true "Pi 4 GPU firmware (start4.elf)" "" \
  "$([ -f "${BOOT_MNT}/start4.elf" ] && echo 0 || echo 1)"
q_true "kernel image present" "$(find "$BOOT_MNT" -maxdepth 1 -name 'kernel*.img' -printf '%f ' 2>/dev/null)" \
  "$(compgen -G "${BOOT_MNT}/kernel*.img" >/dev/null && echo 0 || echo 1)"
q_true "config.txt present" "" "$([ -f "${BOOT_MNT}/config.txt" ] && echo 0 || echo 1)"
CMDLINE="$(tr -d '\n' < "${BOOT_MNT}/cmdline.txt" 2>/dev/null || true)"
ROOT_PARTUUID="$(blkid -o value -s PARTUUID "$ROOT_PART")"
case "$CMDLINE" in
  *"root=PARTUUID=${ROOT_PARTUUID}"*) q_result PASS "cmdline.txt names this image's root" "PARTUUID=${ROOT_PARTUUID}" ;;
  *) q_result FAIL "cmdline.txt names this image's root" "cmdline: ${CMDLINE}" ;;
esac
PC_ARTEFACTS="$(appliance_find_some 3 "$BOOT_MNT" -maxdepth 2 \( -iname 'grub*' -o -iname '*.efi' -o -name EFI \))"
q_true "no GRUB/UEFI/PC bootloader artefacts" "${PC_ARTEFACTS:-none}" "$([ -z "$PC_ARTEFACTS" ] && echo 0 || echo 1)"

# ── Upstream first-boot root expansion ─────────────────────────
# Trixie: the Pi initramfs acts on the cmdline `resize` token to grow the
# root PARTITION, systemd-growfs-root grows the FILESYSTEM, and
# rpi-resize.service pulls both in under ConditionFirstBoot=yes. Older
# releases used an init= hook or /etc/init.d/resize2fs_once. All three are
# accepted; finding none is a failure.
EXPANSION_FOUND=""
RESIZE_WANTS="$(appliance_find_some 1 "${ROOT_MNT}/etc/systemd/system" -name 'rpi-resize.service')"
INIT_TARGET="$(printf '%s\n' "$CMDLINE" | tr ' ' '\n' | sed -n 's/^init=//p' | head -1)"
if [ -n "$RESIZE_WANTS" ]; then
  EXPANSION_FOUND="rpi-resize.service enabled (${RESIZE_WANTS#"$ROOT_MNT"})"
  q_true "systemd-growfs-root.service present" "" \
    "$([ -f "${ROOT_MNT}/usr/lib/systemd/system/systemd-growfs-root.service" ] && echo 0 || echo 1)"
  case "$CMDLINE" in
    *resize*) q_result PASS "cmdline carries the 'resize' token" "" ;;
    *)        q_result FAIL "cmdline carries the 'resize' token" "cmdline: ${CMDLINE}" ;;
  esac
elif [ -n "$INIT_TARGET" ] && [ -e "${ROOT_MNT}${INIT_TARGET}" ]; then
  EXPANSION_FOUND="cmdline init=${INIT_TARGET}"
elif [ -x "${ROOT_MNT}/etc/init.d/resize2fs_once" ]; then
  EXPANSION_FOUND="/etc/init.d/resize2fs_once"
fi
q_true "upstream root expansion preserved" "${EXPANSION_FOUND:-no mechanism found (cmdline: ${CMDLINE})}" \
  "$([ -n "$EXPANSION_FOUND" ] && echo 0 || echo 1)"

# The one-shot marker, which on Trixie is what arms ConditionFirstBoot. An
# image carrying a real machine-id has already "had its first boot": root
# expansion would never run, and every appliance flashed from it would share
# one identity. This is a gate, not an observation.
MACHINE_ID="$( [ -f "${ROOT_MNT}/etc/machine-id" ] && tr -d '\n' < "${ROOT_MNT}/etc/machine-id" || echo '(absent)')"
case "$MACHINE_ID" in
  uninitialized|""|"(absent)")
    q_result PASS "first-boot marker still armed" "machine-id='${MACHINE_ID}'" ;;
  *)
    q_result FAIL "first-boot marker still armed" \
      "machine-id='${MACHINE_ID}' — ConditionFirstBoot=no, so rpi-resize.service will never run" ;;
esac
q_true "no dbus machine-id baked in" "" \
  "$(appliance_path_exists "${ROOT_MNT}/var/lib/dbus/machine-id" && echo 1 || echo 0)"

# ── Which contract is this image held to? ──────────────────────
# Settled here, once, before any payload assertion runs. In `auto` the image
# is asked what it is; with an explicit --expect the image is told, and a
# disagreement is a failure rather than a reclassification. A D3.3 build
# whose payload never staged must not quietly pass as a good D3.2 image.
IMAGE_PAYLOAD_ROOT="${ROOT_MNT}${PAYLOAD_IMAGE_ROOT}"
if [ "$(cat "${ROOT_MNT}${APPLIANCE_HYGIENE_PROFILE_PATH}" 2>/dev/null || true)" \
     = "$APPLIANCE_HYGIENE_PROFILE_VALUE" ]; then
  DETECTED="hygiene"
elif appliance_path_exists "${ROOT_MNT}/usr/lib/systemd/system/nodegarden-appliance-converge.service"; then
  DETECTED="firstboot"
elif appliance_path_exists "${IMAGE_PAYLOAD_ROOT}/${PAYLOAD_MANIFEST_NAME}"; then
  DETECTED="payload"
else
  DETECTED="prepared"
fi
case "$EXPECT" in
  auto)     CONTRACT="$DETECTED"; q_result PASS "image contract detected" "$DETECTED" ;;
  "$DETECTED") CONTRACT="$DETECTED"; q_result PASS "image contract is as expected" "$DETECTED" ;;
  *)        CONTRACT="$EXPECT"
            q_result FAIL "image contract is as expected" \
              "expected ${EXPECT}, found ${DETECTED}" ;;
esac
case "$CONTRACT" in
  prepared)  CONTRACT_LABEL="D3.2 prepared" ;;
  payload)   CONTRACT_LABEL="D3.3 payload-bearing" ;;
  firstboot) CONTRACT_LABEL="D3.4 first-boot" ;;
  hygiene)   CONTRACT_LABEL="D3.5 golden-image hygiene" ;;
esac
echo "  contract: ${CONTRACT} (${CONTRACT_LABEL})"

# ── Prepared, not installed ────────────────────────────────────
# Every one of these holds in BOTH contracts. A payload-bearing image carries
# the product; it still contains no installation of it.
app_step "Level 1 — prepared-not-installed"
q_absent "/opt/nodegarden"                /opt/nodegarden
q_absent "NodeGarden .env"                /opt/nodegarden/.env
q_absent "NodeGarden .uninstall-state"    /opt/nodegarden/.uninstall-state
q_absent "NodeGarden install.log"         /opt/nodegarden/install.log
q_absent "MQTT password file"             /opt/nodegarden/config/mosquitto/password_file
q_absent "staged release bundle"          /opt/nodegarden/release
q_absent "staged container payload"       /var/lib/nodegarden
q_absent "NodeGarden Avahi configuration" /etc/avahi/services/nodegarden.service
q_absent "NodeGarden Chrony drop-in"      /etc/chrony/conf.d/nodegarden.conf
q_absent "Docker registry credentials"    /root/.docker/config.json

# ── Build-only dependency staging ──────────────────────────────
# D3.6.1 installs from a frozen local APT repository bind-mounted into the
# image while the build runs. None of it belongs to the product: it is
# scaffolding, and a distributable image that still carried it would ship a
# file:// package source and sixty megabytes of .deb objects to every Pi.
#
# The build already unmounts and removes all of it. This is the standing
# proof that it did — an assertion, not an assumption.
#
# The set comes from deps/lib.sh, beside the constants that create these
# paths, so the build and the qualifier cannot disagree about what staging is.
for _staged in "${DEPS_BUILD_ONLY_PATHS[@]}"; do
  q_absent "${_staged#*|}" "${_staged%%|*}"
done
unset _staged

DEPS_RESIDUE="$(appliance_find_some 5 "$ROOT_MNT" -maxdepth 5 \
  \( -name 'nodegarden-deps*' -o -name 'nodegarden-apt*' -o -name 'nodegarden-frozen*' \))"
q_true "no dependency-staging residue anywhere" "${DEPS_RESIDUE:-none}" \
  "$([ -z "$DEPS_RESIDUE" ] && echo 0 || echo 1)"

DEPS_DEBS="$(appliance_count_matches "$ROOT_MNT" -type f -name '*.deb')"
q_expect "no .deb objects left in the image" "$DEPS_DEBS" "0"

NG_UNITS="$(appliance_find_some 5 "${ROOT_MNT}/etc/systemd" "${ROOT_MNT}/usr/lib/systemd" -iname '*nodegarden*')"
if [ "$CONTRACT" = firstboot ] || [ "$CONTRACT" = hygiene ]; then
  q_present "NodeGarden convergence service" /usr/lib/systemd/system/nodegarden-appliance-converge.service
  q_present "NodeGarden convergence timer" /usr/lib/systemd/system/nodegarden-appliance-converge.timer
  q_present "NodeGarden runtime convergence script" /usr/lib/nodegarden-appliance/runtime/nodegarden-appliance-converge
  q_present "NodeGarden early identity service" /usr/lib/systemd/system/nodegarden-appliance-identity.service
  q_present "NodeGarden bootstrap status service" /usr/lib/systemd/system/nodegarden-appliance-bootstrap.service
  q_present "NodeGarden bootstrap sysusers configuration" /usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf
  q_present "NodeGarden retry-convergence unit" /usr/lib/systemd/system/nodegarden-appliance-retry-convergence.service
  q_present "NodeGarden retry bridge unit" /usr/lib/systemd/system/nodegarden-appliance-retry-bridge.service
  q_present "NodeGarden retry bridge sysusers configuration" /usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf
  q_present "NodeGarden retry bridge polkit rule" /usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules
  q_present "NodeGarden Wi-Fi importer unit" /usr/lib/systemd/system/nodegarden-wifi-import.service
  q_present "NodeGarden Wi-Fi radio unit" /usr/lib/systemd/system/nodegarden-wifi-radio.service
  q_present "NodeGarden systemd-rfkill drop-in" /usr/lib/systemd/system/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf
else
  q_true "no NodeGarden systemd unit" "${NG_UNITS:-none}" "$([ -z "$NG_UNITS" ] && echo 0 || echo 1)"
  # The D4.1b bootstrap surface belongs to the first-boot contracts only.
  q_absent "D4.1b bootstrap runtime" /usr/lib/nodegarden-appliance/bootstrap
  q_absent "D4.1b D4.0 status reader" /usr/lib/nodegarden-appliance/status
  q_absent "D4.1b bootstrap sysusers configuration" /usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf
  q_absent "D4.3.1 retry-convergence helper" /usr/lib/nodegarden-appliance/recovery
  q_absent "D4.4.2.1 retry bridge" /usr/lib/nodegarden-appliance/bridge
  q_absent "D4.4.2.1 retry bridge sysusers configuration" /usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf
  q_absent "D4.4.2.1 retry bridge polkit rule" /usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules
  q_absent "D4.5.2a-3 Wi-Fi owner" /usr/lib/nodegarden-appliance/wifi
  q_absent "D4.5.2a-3 Wi-Fi provisioning codec" /usr/lib/nodegarden-appliance/provisioning
  q_absent "D4.5.2a-3 NetworkManager start gate" /usr/lib/systemd/system/NetworkManager.service.d/nodegarden-wifi-gate.conf
  q_absent "D4.5.2 systemd-rfkill drop-in" /usr/lib/systemd/system/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf
  q_absent "D4.5.2a-4 boot-FAT capability marker" "${BOOT_REL}/nodegarden-boot.id"
  D41B_EARLY_PASSWD="$(awk -F: '$1=="nodegarden-bootstrap" {n++} END {print n+0}' "${ROOT_MNT}/etc/passwd")"
  D41B_EARLY_GROUP="$(awk -F: '$1=="nodegarden-bootstrap" {n++} END {print n+0}' "${ROOT_MNT}/etc/group")"
  q_expect "no D4.1b bootstrap account" "$D41B_EARLY_PASSWD" "0"
  q_expect "no D4.1b bootstrap group" "$D41B_EARLY_GROUP" "0"
  D442_EARLY_ACCOUNTS="$(awk -F: '$1=="nodegarden-retry-bridge" {n++} END {print n+0}' "${ROOT_MNT}/etc/passwd" "${ROOT_MNT}/etc/group")"
  q_expect "no D4.4.2.1 retry bridge account or group" "$D442_EARLY_ACCOUNTS" "0"
fi
NG_ACCOUNT="$(grep -ci '^nodegarden:' "${ROOT_MNT}/etc/passwd" || true)"
q_expect "no NodeGarden runtime account" "$NG_ACCOUNT" "0"
IMG_HOSTNAME="$(tr -d '\n' < "${ROOT_MNT}/etc/hostname")"
if [ "$IMG_HOSTNAME" = "nodegarden" ]; then
  q_result FAIL "hostname not preset to 'nodegarden'" "$IMG_HOSTNAME"
else
  q_result PASS "hostname not preset to 'nodegarden'" "$IMG_HOSTNAME"
fi

# ── The payload contract, both directions ──────────────────────
app_step "Level 1 — payload contract (${CONTRACT})"
if [ "$CONTRACT" = "prepared" ]; then
  # The D3.2 regression, made executable. Without this, "the no-payload mode
  # still produces zero NodeGarden payload" would be a claim nobody checks.
  q_absent "Appliance payload root"   "${PAYLOAD_IMAGE_ROOT}"
  q_absent "Appliance payload parent" /usr/lib/nodegarden-appliance
  NG_TARS="$(appliance_find_some 3 "$ROOT_MNT" -type f \
      \( -name 'hub*.tar' -o -name 'frontend*.tar' -o -name 'influxdb*.tar' \
         -o -name 'mosquitto*.tar' -o -name 'nodegarden-*.tar*' \))"
  q_true "no container archive anywhere in the image" "${NG_TARS:-none}" \
    "$([ -z "$NG_TARS" ] && echo 0 || echo 1)"
  NG_BUNDLE="$(appliance_find_some 3 "$ROOT_MNT" -type f -name 'install.sh' \
      -not -path "${ROOT_MNT}/usr/share/doc/*")"
  q_true "no installer bundle in the image" "${NG_BUNDLE:-none}" \
    "$([ -z "$NG_BUNDLE" ] && echo 0 || echo 1)"
else
  q_present "payload root"          "${PAYLOAD_IMAGE_ROOT}"
  q_present "payload manifest"      "${PAYLOAD_IMAGE_ROOT}/${PAYLOAD_MANIFEST_NAME}"
  q_present "payload integrity file" "${PAYLOAD_IMAGE_ROOT}/${PAYLOAD_SUMS_NAME}"
  q_present "installer bundle"      "${PAYLOAD_IMAGE_ROOT}/${PAYLOAD_BUNDLE_DIR}/install.sh"

  payload_load_manifest "${IMAGE_PAYLOAD_ROOT}/${PAYLOAD_MANIFEST_NAME}"
  for logical in ${MF_IMAGES}; do
    q_present "${logical} archive" "${PAYLOAD_IMAGE_ROOT}/$(payload_mf "$logical" ARCHIVE)"
  done

  # Ownership and modes, on the bytes in the image. A payload the dormant
  # `pi` account could rewrite is a payload whose hashes prove nothing about
  # what first boot will actually load.
  NON_ROOT="$(appliance_count_matches "$IMAGE_PAYLOAD_ROOT" ! -user 0)"
  GRP_WRITE="$(appliance_count_matches "$IMAGE_PAYLOAD_ROOT" -perm /go+w)"
  q_expect "payload is entirely root-owned"        "$NON_ROOT"  "0"
  q_expect "payload is not writable by group/other" "$GRP_WRITE" "0"
  q_true "install.sh is executable" "" \
    "$([ -x "${IMAGE_PAYLOAD_ROOT}/${PAYLOAD_BUNDLE_DIR}/install.sh" ] && echo 0 || echo 1)"

  # And no container archive OUTSIDE the payload root: the payload is the
  # only route by which product bytes may reach the image.
  STRAY="$(appliance_find_some 3 "$ROOT_MNT" -path "$IMAGE_PAYLOAD_ROOT" -prune -o \
      -type f \( -name 'hub*.tar' -o -name 'frontend*.tar' -o -name 'influxdb*.tar' \
                 -o -name 'mosquitto*.tar' \) -print)"
  q_true "no container archive outside the payload root" "${STRAY:-none}" \
    "$([ -z "$STRAY" ] && echo 0 || echo 1)"
fi

# ══ Level 2 — mounted / chroot ═════════════════════════════════
app_step "Level 2 — chroot qualification"
appliance_mount none "${ROOT_MNT}/proc"    -t proc
appliance_mount none "${ROOT_MNT}/sys"     -t sysfs
appliance_mount /dev  "${ROOT_MNT}/dev"    --bind

DPKG_ARCH="$(in_chroot /usr/bin/dpkg --print-architecture 2>/dev/null || echo FAILED)"
q_expect "dpkg --print-architecture" "$DPKG_ARCH" "${BASE_ARCH}"

DOCKER_V="$(in_chroot /usr/bin/docker --version 2>/dev/null || true)"
q_true "docker --version" "${DOCKER_V:-produced nothing}" "$([ -n "$DOCKER_V" ] && echo 0 || echo 1)"
COMPOSE_V="$(in_chroot /usr/bin/docker compose version 2>/dev/null || true)"
q_true "docker compose version" "${COMPOSE_V:-produced nothing}" "$([ -n "$COMPOSE_V" ] && echo 0 || echo 1)"

q_present "docker.service installed"    /usr/lib/systemd/system/docker.service
q_true "docker.service enabled for boot" "multi-user.target.wants" \
  "$(appliance_path_exists "${ROOT_MNT}/etc/systemd/system/multi-user.target.wants/docker.service" && echo 0 || echo 1)"
q_true "containerd.service enabled for boot" "multi-user.target.wants" \
  "$(appliance_path_exists "${ROOT_MNT}/etc/systemd/system/multi-user.target.wants/containerd.service" && echo 0 || echo 1)"

for pkg in avahi-daemon avahi-utils chrony; do
  rc=0; in_chroot /usr/bin/dpkg -s "$pkg" >/dev/null 2>&1 || rc=1
  q_true "${pkg} installed" "" "$rc"
done
q_true "avahi-resolve-host-name present" "/usr/bin/avahi-resolve-host-name" \
  "$([ -x "${ROOT_MNT}/usr/bin/avahi-resolve-host-name" ] && echo 0 || echo 1)"
q_true "chronyd present" "/usr/sbin/chronyd" \
  "$([ -x "${ROOT_MNT}/usr/sbin/chronyd" ] && echo 0 || echo 1)"
q_true "systemd present" "$(in_chroot /usr/bin/systemctl --version 2>/dev/null | head -1)" \
  "$([ -d "${ROOT_MNT}/usr/lib/systemd" ] && echo 0 || echo 1)"

# The tools install.sh --mode=appliance reaches for.
MISSING_TOOLS=""
for tool in systemctl hostnamectl useradd getent timeout ip ss python3 tar sha256sum numfmt readlink; do
  in_chroot /bin/sh -c "command -v ${tool}" >/dev/null 2>&1 || MISSING_TOOLS="${MISSING_TOOLS}${tool} "
done
q_true "installer/runtime tooling present" "${MISSING_TOOLS:+missing: }${MISSING_TOOLS:-systemctl hostnamectl useradd getent timeout ip ss python3 tar sha256sum numfmt readlink}" \
  "$([ -z "$MISSING_TOOLS" ] && echo 0 || echo 1)"

# ── Docker state boundary ──────────────────────────────────────
app_step "Level 2 — Docker state boundary"
DK_CONTAINERS="$(appliance_count_matches "${ROOT_MNT}/var/lib/docker/containers" -mindepth 1 -maxdepth 1)"
DK_IMAGE_META="$(appliance_count_matches "${ROOT_MNT}/var/lib/docker/image" -name 'repositories.json' -size +2c)"
DK_OVERLAY="$(appliance_count_matches "${ROOT_MNT}/var/lib/docker/overlay2" -mindepth 1 -maxdepth 1)"
q_expect "no Docker containers"          "$DK_CONTAINERS" "0"
q_expect "no Docker image metadata"      "$DK_IMAGE_META" "0"
q_expect "no Docker layer store"         "$DK_OVERLAY"    "0"
q_absent "no registry credentials"       /root/.docker/config.json

# THE D3.3 distinction, stated as two checks rather than one. Archives on
# disk are EMBEDDED; images in the Docker store are LOADED. D3.3 does the
# first and must not have done the second — the store above is empty, and the
# archives below are files nothing has opened.
if [ "$CONTRACT" != "prepared" ]; then
  q_result PASS "container archives are embedded, not loaded" \
    "$(appliance_count_matches "$IMAGE_PAYLOAD_ROOT/${PAYLOAD_IMAGES_DIR}" -name '*.tar') archives on disk, 0 images in the Docker store"
fi

# ── Level 2 — the payload, read out of the mounted image ───────
# The same fail-closed verifier that gated staging, pointed at the bytes on
# the card instead of at the directory they were copied from. Reusing it is
# the point: a second implementation here could disagree with the first, and
# then neither would mean anything.
if [ "$CONTRACT" != "prepared" ]; then
  app_step "Level 2 — embedded payload"

  # The expectations come from the source tree, so this answers the question
  # that matters: is the installer on this card the CURRENT qualified one,
  # and not the historical alpha.2 installer that predates D3.1.
  EXPECT_INSTALLER_SHA="$(sha256sum "${REPO_ROOT}/install.sh" | cut -d' ' -f1)"
  EXPECT_VERSION="$(tr -d '[:space:]' < "${REPO_ROOT}/VERSION")"
  if bash "${SCRIPT_DIR}/payload/verify-payload.sh" "$IMAGE_PAYLOAD_ROOT" \
       --pins="$Q_PINS_FILE" \
       --expect-installer-sha="$EXPECT_INSTALLER_SHA" \
       --expect-version="$EXPECT_VERSION" --quiet >/dev/null 2>&1; then
    q_result PASS "payload verifies in place (hashes, digests, refs, pins)"
  else
    q_result FAIL "payload verifies in place" \
      "$(bash "${SCRIPT_DIR}/payload/verify-payload.sh" "$IMAGE_PAYLOAD_ROOT" \
           --pins="$Q_PINS_FILE" \
           --expect-installer-sha="$EXPECT_INSTALLER_SHA" \
           --expect-version="$EXPECT_VERSION" 2>&1 | grep FAIL | head -5 | tr '\n' ' ')"
  fi
  if [ -n "$Q_EXPECTED_IDENTITY" ]; then
    q_expect "payload identity is the factory-verified candidate" \
      "$(payload_identity "$IMAGE_PAYLOAD_ROOT" 2>/dev/null || echo unreadable)" \
      "$Q_EXPECTED_IDENTITY"
  fi

  q_expect "install.sh is current HEAD's, not alpha.2's" \
    "$(sha256sum "${IMAGE_PAYLOAD_ROOT}/${PAYLOAD_BUNDLE_DIR}/install.sh" | cut -d' ' -f1)" \
    "$EXPECT_INSTALLER_SHA"
  q_expect "bundle VERSION matches source" \
    "$(tr -d '[:space:]' < "${IMAGE_PAYLOAD_ROOT}/${PAYLOAD_BUNDLE_DIR}/VERSION")" "$EXPECT_VERSION"

  # Identity. VERSION reads 0.1.0-alpha.2 and that is fine — it has not been
  # bumped. What must never be true is the image CLAIMING to be the immutable
  # official release.
  q_expect "payload classification"  "${MF_CLASSIFICATION}"   "internal-development"
  q_expect "payload official_release" "${MF_OFFICIAL_RELEASE}" "false"
  q_expect "payload stage"           "${MF_STAGE}"            "D3.3"
  # SOURCE_HEAD is the commit the payload was ASSEMBLED from, not the commit
  # this image is built from. A pinned payload is reused across image builds
  # by design (D4.4.2 builds from a6c5535 and carries d4.4.1-f2425757,
  # assembled at 9a981b3), so today's HEAD is not its provenance. The
  # manifest stating SOURCE_HEAD is itself covered by the whole-payload
  # identity, so for a pinned candidate identity.pin is what authenticates
  # it: the embedded bytes must be the pinned ones, and SOURCE_HEAD must be a
  # full commit id. An unpinned development payload has no such anchor and
  # stays held to the tree that is building it. One row on every path.
  Q_PAYLOAD_PIN="$(payload_identity_pinned "${MF_CANDIDATE_ID:-}" 2>/dev/null || true)"
  if ! [[ "${MF_SOURCE_HEAD:-}" =~ ^[0-9a-f]{40}$ ]] \
     || [ "${MF_SOURCE_HEAD}" = 0000000000000000000000000000000000000000 ]; then
    q_result FAIL "payload source commit" "'${MF_SOURCE_HEAD:-}' is not a full commit id"
  elif [ -n "$Q_PAYLOAD_PIN" ]; then
    Q_PAYLOAD_IDENTITY="$(payload_identity "$IMAGE_PAYLOAD_ROOT" 2>/dev/null || echo unreadable)"
    if [ "$Q_PAYLOAD_IDENTITY" = "$Q_PAYLOAD_PIN" ]; then
      q_result PASS "payload source commit" "${MF_SOURCE_HEAD}"
    else
      q_result FAIL "payload source commit" \
        "${MF_SOURCE_HEAD} is unanchored: payload identity ${Q_PAYLOAD_IDENTITY}, ${MF_CANDIDATE_ID} is pinned at ${Q_PAYLOAD_PIN}"
    fi
  else
    q_expect "payload source commit" "${MF_SOURCE_HEAD}" \
      "$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo "${MF_SOURCE_HEAD}")"
  fi
  unset Q_PAYLOAD_PIN Q_PAYLOAD_IDENTITY
  case "${MF_CANDIDATE_ID}" in
    *alpha*) q_result FAIL "candidate id is not a release version" "${MF_CANDIDATE_ID}" ;;
    *)       q_result PASS "candidate id is not a release version" "${MF_CANDIDATE_ID}" ;;
  esac
  BUNDLE_STATE="$(sed -n 's/.*"state"[[:space:]]*:[[:space:]]*"\([a-z]*\)".*/\1/p' \
    "${IMAGE_PAYLOAD_ROOT}/${PAYLOAD_BUNDLE_DIR}/RELEASE.json" | head -1)"
  q_expect "bundle RELEASE.json is a candidate, not a published release" "$BUNDLE_STATE" "candidate"

  # Every Compose-required reference is represented, at the right
  # architecture, proven from the archive's own OCI index — no daemon.
  for logical in ${MF_IMAGES}; do
    arc="${IMAGE_PAYLOAD_ROOT}/$(payload_mf "$logical" ARCHIVE)"
    ref="$(payload_mf "$logical" COMPOSE_REF)"
    if identity="$(payload_archive_identity "$arc" 2>&1)"; then
      read -r arc_digest _arc_name arc_platform <<<"$identity"
      q_expect "${logical}: ${ref} — architecture" "$arc_platform" "arm64/linux"
      q_expect "${logical}: platform manifest digest" "$arc_digest" \
        "$(payload_mf "$logical" MANIFEST_DIGEST)"
      q_expect "${logical}: loads as the Compose ref" \
        "$(payload_archive_repo_tags "$arc")" "$ref"
    else
      q_result FAIL "${logical}: archive is readable" "$identity"
    fi
  done

  app_info "provenance:"
  for logical in ${MF_IMAGES}; do
    app_dim "  $(printf '%-10s %s' "$logical" "$(payload_mf "$logical" PROVENANCE)")"
  done
fi

if [ "$CONTRACT" = "firstboot" ] || [ "$CONTRACT" = hygiene ]; then
  app_step "Level 2 — D3.4 first-boot policy"
  RUNTIME_ROOT=/usr/lib/nodegarden-appliance/runtime
  SERVICE_UNIT=/usr/lib/systemd/system/nodegarden-appliance-converge.service
  TIMER_UNIT=/usr/lib/systemd/system/nodegarden-appliance-converge.timer

  q_present "runtime payload verifier" "${RUNTIME_ROOT}/verify-payload.sh"
  q_present "runtime manifest parser" "${RUNTIME_ROOT}/lib.sh"
  q_present "runtime image pins" "${RUNTIME_ROOT}/images.pin"
  # First boot re-verifies the payload against these, so they must be exactly
  # the pins the payload was qualified against above.
  q_expect "runtime image pins are the payload's qualified pins" \
    "$(sha256sum "${ROOT_MNT}${RUNTIME_ROOT}/images.pin" 2>/dev/null | cut -d' ' -f1)" \
    "$(sha256sum "$Q_PINS_FILE" | cut -d' ' -f1)"
  q_true "convergence script is root-owned mode 0755" \
    "$(stat -c '%U:%G %a' "${ROOT_MNT}${RUNTIME_ROOT}/nodegarden-appliance-converge" 2>/dev/null || echo missing)" \
    "$([ "$(stat -c '%u:%g:%a' "${ROOT_MNT}${RUNTIME_ROOT}/nodegarden-appliance-converge" 2>/dev/null || true)" = 0:0:755 ] && echo 0 || echo 1)"
  q_expect "convergence script matches the corrected source" \
    "$(sha256sum "${ROOT_MNT}${RUNTIME_ROOT}/nodegarden-appliance-converge" | cut -d' ' -f1)" \
    "$(sha256sum "${SCRIPT_DIR}/firstboot/nodegarden-appliance-converge" | cut -d' ' -f1)"
  TIMER_STATE="$(in_chroot /usr/bin/systemctl is-enabled nodegarden-appliance-converge.timer 2>&1 || true)"
  q_true "convergence timer enabled under timers.target" "$TIMER_STATE" \
    "$([ "$TIMER_STATE" = enabled ] && [ -L "${ROOT_MNT}/etc/systemd/system/timers.target.wants/nodegarden-appliance-converge.timer" ] && echo 0 || echo 1)"
  q_true "convergence service is not in multi-user.target wants" "asynchronous timer activation" \
    "$([ ! -e "${ROOT_MNT}/etc/systemd/system/multi-user.target.wants/nodegarden-appliance-converge.service" ] && [ ! -L "${ROOT_MNT}/etc/systemd/system/multi-user.target.wants/nodegarden-appliance-converge.service" ] && echo 0 || echo 1)"
  q_true "convergence units do not order on network-online.target" "NodeGarden owns its network wait" \
    "$(! grep -q 'network-online.target' "${ROOT_MNT}${SERVICE_UNIT}" "${ROOT_MNT}${TIMER_UNIT}" && echo 0 || echo 1)"

  # One static verification of the whole NodeGarden unit graph: the bootstrap
  # unit Wants= the identity unit and orders before the converge service, so
  # they are loaded together. A static gate only — not proof of runtime.
  rc=0
  in_chroot /usr/bin/systemd-analyze verify \
    nodegarden-appliance-identity.service nodegarden-appliance-bootstrap.service \
    nodegarden-appliance-converge.service nodegarden-appliance-converge.timer \
    nodegarden-appliance-retry-convergence.service nodegarden-appliance-retry-bridge.service \
    nodegarden-wifi-import.service nodegarden-wifi-radio.service \
    systemd-rfkill.service \
    >/dev/null 2>&1 || rc=$?
  q_true "D3.4/D4.1b/D4.3.1/D4.4.2.1/D4.5.2a-3/D4.5.2 systemd units verify cleanly (static)" "systemd-analyze verify exit ${rc}" "$rc"

  USERCONFIG_STATE="$(in_chroot /usr/bin/systemctl is-enabled userconfig.service 2>&1 || true)"
  q_true "userconfig.service is masked" "$USERCONFIG_STATE" \
    "$([ "$USERCONFIG_STATE" = masked ] && [ "$(readlink "${ROOT_MNT}/etc/systemd/system/userconfig.service" 2>/dev/null || true)" = /dev/null ] && echo 0 || echo 1)"
  q_absent "boot userconf" "${BOOT_REL}/userconf"
  q_absent "boot userconf.txt" "${BOOT_REL}/userconf.txt"

  q_present "cloud-init disabled marker" /etc/cloud/cloud-init.disabled
  CLOUD_UNITS=(
    cloud-init.target cloud-config.target
    cloud-init-main.service cloud-init-local.service cloud-init-network.service
    cloud-config.service cloud-final.service
    cloud-init-hotplugd.service cloud-init-hotplugd.socket
  )
  for unit in "${CLOUD_UNITS[@]}"; do
    CLOUD_STATE="$(in_chroot /usr/bin/systemctl is-enabled "$unit" 2>&1 || true)"
    q_true "${unit} masked" "$CLOUD_STATE" \
      "$([ "$CLOUD_STATE" = masked ] && [ "$(readlink "${ROOT_MNT}/etc/systemd/system/${unit}" 2>/dev/null || true)" = /dev/null ] && echo 0 || echo 1)"
  done
  CLOUD_SEED="$(appliance_find_some 3 "${ROOT_MNT}/var/lib/cloud/seed" -type f)"
  q_true "no baked cloud-init seed" "${CLOUD_SEED:-none}" "$([ -z "$CLOUD_SEED" ] && echo 0 || echo 1)"
  q_absent "boot cloud-init user-data" "${BOOT_REL}/user-data"
  q_absent "boot cloud-init meta-data" "${BOOT_REL}/meta-data"
  q_absent "boot cloud-init network-config" "${BOOT_REL}/network-config"
  q_true "NodeGarden payload has no cloud-init dependency" "bundle contains no cloud-init reference" \
    "$(! grep -Rqi 'cloud-init' "${IMAGE_PAYLOAD_ROOT}/${PAYLOAD_BUNDLE_DIR}" && echo 0 || echo 1)"

  PI_PASSWD="$(awk -F: '$1=="pi" {print $2}' "${ROOT_MNT}/etc/shadow")"
  PI_SHELL="$(awk -F: '$1=="pi" {print $7}' "${ROOT_MNT}/etc/passwd")"
  DEFAULT_USERS="$(awk -F: '$3>=1000 && $3<65534 {print $1}' "${ROOT_MNT}/etc/passwd" | paste -sd' ' -)"
  q_expect "no universal administrator account added" "$DEFAULT_USERS" "pi"
  q_expect "dormant pi password remains locked" "$PI_PASSWD" "!"
  q_expect "dormant pi shell remains nologin" "$PI_SHELL" "/usr/sbin/nologin"
  q_expect "no SSH host keys baked" \
    "$(appliance_count_matches "${ROOT_MNT}/etc/ssh" -maxdepth 1 -name 'ssh_host_*_key')" "0"
  q_expect "no authorized_keys baked" \
    "$(appliance_count_matches "${ROOT_MNT}/root" "${ROOT_MNT}/home" -name authorized_keys)" "0"
  q_absent "Appliance completion marker" /var/lib/nodegarden-appliance/bootstrap-complete
fi

# ── D4.1b — bootstrap status service and early identity ────────
# Content, not names. Every installed runtime file and unit is held to the
# SHA-256 of its canonical source in this repository, so a stale or edited
# copy cannot pass by sitting at the right path. Everything here is STATIC:
# whether the hostname really changes, Avahi really publishes nodegarden.local
# and port 8090 really answers are real-systemd questions this qualifier does
# not ask, and a pass here must not be read as answering them.
if [ "$CONTRACT" = "firstboot" ] || [ "$CONTRACT" = hygiene ]; then
  app_step "Level 2 — D4.1b bootstrap status and early identity"
  D41B_LIB=/usr/lib/nodegarden-appliance
  D41B_UNITS=/usr/lib/systemd/system
  D41B_WANTS=/etc/systemd/system/multi-user.target.wants
  D41B_SYSUSERS=/usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf
  IDENTITY_UNIT="${D41B_UNITS}/nodegarden-appliance-identity.service"
  BOOTSTRAP_UNIT="${D41B_UNITS}/nodegarden-appliance-bootstrap.service"

  for d41b_dir in "${D41B_LIB}/bootstrap" "${D41B_LIB}/status"; do
    q_true "${d41b_dir} is a root-owned 0755 directory" \
      "$(stat -c '%U:%G %a' "${ROOT_MNT}${d41b_dir}" 2>/dev/null || echo missing)" \
      "$([ -d "${ROOT_MNT}${d41b_dir}" ] && [ ! -L "${ROOT_MNT}${d41b_dir}" ] \
         && [ "$(stat -c '%u:%g:%a' "${ROOT_MNT}${d41b_dir}")" = 0:0:755 ] && echo 0 || echo 1)"
  done
  # Exactly the D4.0 reader and writer. D4.2 installs the writer as a library
  # consumed only by convergence; it gains no independent service or timer.
  q_expect "bootstrap runtime holds exactly its resolver, presentation modules and growth artwork" \
    "$(appliance_find_some 16 "${ROOT_MNT}${D41B_LIB}/bootstrap" -mindepth 1 -printf '%f\n' | sort | paste -sd' ' -)" \
    "evidence.py growth.css network.py retry_action.py service.py"
  q_expect "status directory holds the canonical D4.0 reader and writer" \
    "$(appliance_find_some 16 "${ROOT_MNT}${D41B_LIB}/status" -mindepth 1 -printf '%f\n' | sort | paste -sd' ' -)" \
    "lib.sh status.py"

  D41B_FILES=(
    "${D41B_LIB}/bootstrap/service.py|${SCRIPT_DIR}/bootstrap/service.py"
    "${D41B_LIB}/bootstrap/evidence.py|${SCRIPT_DIR}/bootstrap/evidence.py"
    "${D41B_LIB}/bootstrap/network.py|${SCRIPT_DIR}/bootstrap/network.py"
    "${D41B_LIB}/bootstrap/retry_action.py|${SCRIPT_DIR}/bootstrap/retry_action.py"
    "${D41B_LIB}/bootstrap/growth.css|${SCRIPT_DIR}/bootstrap/growth.css"
    "${D41B_LIB}/status/status.py|${SCRIPT_DIR}/status/status.py"
    "${D41B_LIB}/status/lib.sh|${SCRIPT_DIR}/status/lib.sh"
    "${IDENTITY_UNIT}|${SCRIPT_DIR}/bootstrap/nodegarden-appliance-identity.service"
    "${BOOTSTRAP_UNIT}|${SCRIPT_DIR}/bootstrap/nodegarden-appliance-bootstrap.service"
    "${D41B_SYSUSERS}|${SCRIPT_DIR}/bootstrap/nodegarden-appliance-bootstrap.sysusers"
  )
  for d41b_pair in "${D41B_FILES[@]}"; do
    d41b_installed="${d41b_pair%%|*}"
    d41b_source="${d41b_pair#*|}"
    q_true "${d41b_installed} is a root-owned 0644 regular file" \
      "$(stat -c '%U:%G %a' "${ROOT_MNT}${d41b_installed}" 2>/dev/null || echo missing)" \
      "$([ -f "${ROOT_MNT}${d41b_installed}" ] && [ ! -L "${ROOT_MNT}${d41b_installed}" ] \
         && [ "$(stat -c '%u:%g:%a' "${ROOT_MNT}${d41b_installed}")" = 0:0:644 ] && echo 0 || echo 1)"
    q_expect "${d41b_installed} matches its canonical source" \
      "$(sha256sum "${ROOT_MNT}${d41b_installed}" 2>/dev/null | cut -d' ' -f1 || echo missing)" \
      "$(sha256sum "$d41b_source" | cut -d' ' -f1)"
  done
  unset d41b_dir d41b_pair d41b_installed d41b_source

  D42_WRITER_UNITS="$(d42_find_independent_status_writer_units "$ROOT_MNT")"
  q_true "no independent appliance status writer service or timer" \
    "${D42_WRITER_UNITS:-none}" "$([ -z "$D42_WRITER_UNITS" ] && echo 0 || echo 1)"
  unset D42_WRITER_UNITS

  # The account is image content, not first-boot state. Hold the files-backed
  # identity to the Debian/systemd semantics proven by runtime forensics,
  # without pinning the allocator's numeric UID or GID.
  D41B_PASSWD_COUNT="$(awk -F: '$1=="nodegarden-bootstrap" {n++} END {print n+0}' "${ROOT_MNT}/etc/passwd")"
  D41B_GROUP_COUNT="$(awk -F: '$1=="nodegarden-bootstrap" {n++} END {print n+0}' "${ROOT_MNT}/etc/group")"
  D41B_PASSWD="$(awk -F: '$1=="nodegarden-bootstrap" {print; exit}' "${ROOT_MNT}/etc/passwd")"
  D41B_GROUP="$(awk -F: '$1=="nodegarden-bootstrap" {print; exit}' "${ROOT_MNT}/etc/group")"
  D41B_SHADOW="$(awk -F: '$1=="nodegarden-bootstrap" {print; exit}' "${ROOT_MNT}/etc/shadow")"
  D41B_GSHADOW="$(awk -F: '$1=="nodegarden-bootstrap" {print; exit}' "${ROOT_MNT}/etc/gshadow")"
  D41B_UID="$(awk -F: '{print $3}' <<<"$D41B_PASSWD")"
  D41B_GID="$(awk -F: '{print $4}' <<<"$D41B_PASSWD")"
  D41B_UID_MIN="$(awk '$1=="UID_MIN" {print $2; exit}' "${ROOT_MNT}/etc/login.defs")"
  D41B_SYS_UID_MAX="$(awk '$1=="SYS_UID_MAX" {print $2; exit}' "${ROOT_MNT}/etc/login.defs")"
  D41B_GID_MIN="$(awk '$1=="GID_MIN" {print $2; exit}' "${ROOT_MNT}/etc/login.defs")"
  D41B_SYS_GID_MAX="$(awk '$1=="SYS_GID_MAX" {print $2; exit}' "${ROOT_MNT}/etc/login.defs")"
  D41B_UID_MIN="${D41B_UID_MIN:-1000}"
  D41B_SYS_UID_MAX="${D41B_SYS_UID_MAX:-999}"
  D41B_GID_MIN="${D41B_GID_MIN:-1000}"
  D41B_SYS_GID_MAX="${D41B_SYS_GID_MAX:-999}"
  q_expect "bootstrap passwd identity is unique" "$D41B_PASSWD_COUNT" "1"
  q_expect "bootstrap group identity is unique" "$D41B_GROUP_COUNT" "1"
  q_true "bootstrap UID is allocated, non-root and in the image system range" \
    "${D41B_UID:-missing} (system range 1-${D41B_SYS_UID_MAX}, UID_MIN ${D41B_UID_MIN})" \
    "$([ "$D41B_UID" -gt 0 ] 2>/dev/null && [ "$D41B_UID" -le "$D41B_SYS_UID_MAX" ] 2>/dev/null \
       && [ "$D41B_UID" -lt "$D41B_UID_MIN" ] 2>/dev/null && echo 0 || echo 1)"
  q_true "bootstrap primary GID is allocated in the image system range and names its dedicated group" \
    "${D41B_GID:-missing} (system range 1-${D41B_SYS_GID_MAX}, GID_MIN ${D41B_GID_MIN})" \
    "$([ "$D41B_GID" -gt 0 ] 2>/dev/null \
       && [ "$D41B_GID" -le "$D41B_SYS_GID_MAX" ] 2>/dev/null \
       && [ "$D41B_GID" -lt "$D41B_GID_MIN" ] 2>/dev/null \
       && [ "$(awk -F: '{print $3}' <<<"$D41B_GROUP")" = "$D41B_GID" ] \
       && [ "$(awk -F: '{print $1}' <<<"$D41B_GROUP")" = nodegarden-bootstrap ] \
       && echo 0 || echo 1)"
  q_true "bootstrap account has no dedicated home, login shell or usable password" \
    "home=$(awk -F: '{print $6}' <<<"$D41B_PASSWD"), shell=$(awk -F: '{print $7}' <<<"$D41B_PASSWD")" \
    "$([ "$(awk -F: '{print $2":"$5":"$6":"$7}' <<<"$D41B_PASSWD")" \
          = 'x:NodeGarden appliance bootstrap status service:/:/usr/sbin/nologin' ] \
       && [ "$(awk -F: '{print $2}' <<<"$D41B_SHADOW")" = '!*' ] \
       && [ ! -e "${ROOT_MNT}/home/nodegarden-bootstrap" ] \
       && echo 0 || echo 1)"
  D41B_SUPPLEMENTARY="$(awk -F: '$1!="nodegarden-bootstrap" && ("," $4 ",") ~ /,nodegarden-bootstrap,/ {print $1}' "${ROOT_MNT}/etc/group" | paste -sd' ' -)"
  q_true "bootstrap account has no supplementary or privileged group assignment" \
    "${D41B_SUPPLEMENTARY:-none}" \
    "$([ -z "$D41B_SUPPLEMENTARY" ] \
       && [ -z "$(awk -F: '{print $4}' <<<"$D41B_GROUP")" ] \
       && [ "$(awk -F: '{print $2":"$3":"$4}' <<<"$D41B_GSHADOW")" = '!*::' ] \
       && echo 0 || echo 1)"

  # Enabled offline, the way the convergence timer is: an exact wants-link to
  # the vendor unit, and the target's own systemctl agreeing.
  for d41b_unit in nodegarden-appliance-identity.service nodegarden-appliance-bootstrap.service; do
    d41b_link="${ROOT_MNT}${D41B_WANTS}/${d41b_unit}"
    q_true "${d41b_unit} wants-link is exact" \
      "$(readlink "$d41b_link" 2>/dev/null || echo missing)" \
      "$([ -L "$d41b_link" ] && [ "$(readlink "$d41b_link")" = "${D41B_UNITS}/${d41b_unit}" ] \
         && [ -f "${ROOT_MNT}${D41B_UNITS}/${d41b_unit}" ] && echo 0 || echo 1)"
    d41b_state="$(in_chroot /usr/bin/systemctl is-enabled "$d41b_unit" 2>&1 || true)"
    q_expect "${d41b_unit} enabled under offline systemctl" "$d41b_state" enabled
  done
  unset d41b_unit d41b_link d41b_state

  # Discovery is ordinary mDNS host resolution of the system hostname through
  # the packaged daemon: nothing NodeGarden-specific under /etc/avahi.
  AVAHI_STATE="$(in_chroot /usr/bin/systemctl is-enabled avahi-daemon.service 2>&1 || true)"
  q_expect "avahi-daemon enabled for boot" "$AVAHI_STATE" enabled
  D41B_AVAHI_NG="$({ grep -rIli nodegarden "${ROOT_MNT}/etc/avahi" 2>/dev/null || true; } | paste -sd' ' -)"
  q_true "no NodeGarden DNS-SD service or Avahi configuration" "${D41B_AVAHI_NG:-none}" \
    "$([ -z "$D41B_AVAHI_NG" ] && echo 0 || echo 1)"

  # The ordering contract, read from the installed directives (comments
  # excluded). The hashes above already bind these files to source; these
  # say what that source is required to mean.
  d41b_directives() { grep -Ev '^[[:space:]]*([#;]|$)' "${ROOT_MNT}$1" 2>/dev/null || true; }
  d41b_has() { grep -qx -- "$2" <<<"$1"; }
  IDENTITY_DIRECTIVES="$(d41b_directives "$IDENTITY_UNIT")"
  BOOTSTRAP_DIRECTIVES="$(d41b_directives "$BOOTSTRAP_UNIT")"
  q_true "identity unit sets exactly hostname nodegarden" \
    "oneshot, RemainAfterExit=yes, WantedBy=multi-user.target, no ProtectHostname" \
    "$(d41b_has "$IDENTITY_DIRECTIVES" 'ExecStart=/usr/bin/hostnamectl set-hostname nodegarden' \
       && d41b_has "$IDENTITY_DIRECTIVES" 'Type=oneshot' \
       && d41b_has "$IDENTITY_DIRECTIVES" 'RemainAfterExit=yes' \
       && d41b_has "$IDENTITY_DIRECTIVES" 'WantedBy=multi-user.target' \
       && ! grep -q '^ProtectHostname=' <<<"$IDENTITY_DIRECTIVES" && echo 0 || echo 1)"
  q_true "identity unit orders before Avahi and the bootstrap service" \
    "After=local-fs.target dbus.service" \
    "$(d41b_has "$IDENTITY_DIRECTIVES" 'After=local-fs.target dbus.service' \
       && d41b_has "$IDENTITY_DIRECTIVES" 'Before=avahi-daemon.service nodegarden-appliance-bootstrap.service' \
       && echo 0 || echo 1)"
  q_true "bootstrap wants, and never requires, the identity unit" "" \
    "$(d41b_has "$BOOTSTRAP_DIRECTIVES" 'Wants=nodegarden-appliance-identity.service' \
       && d41b_has "$BOOTSTRAP_DIRECTIVES" 'After=network.target nodegarden-appliance-identity.service systemd-sysusers.service' \
       && [ "$(grep -c '^Wants=' <<<"$BOOTSTRAP_DIRECTIVES" || true)" = 1 ] && echo 0 || echo 1)"
  q_true "bootstrap uses the exact static sysuser and forbids DynamicUser" "" \
    "$(d41b_has "$BOOTSTRAP_DIRECTIVES" 'User=nodegarden-bootstrap' \
       && d41b_has "$BOOTSTRAP_DIRECTIVES" 'Group=nodegarden-bootstrap' \
       && ! grep -q '^DynamicUser=' <<<"$BOOTSTRAP_DIRECTIVES" && echo 0 || echo 1)"
  q_true "bootstrap orders before Docker and convergence" \
    "Before=docker.service nodegarden-appliance-converge.service" \
    "$(d41b_has "$BOOTSTRAP_DIRECTIVES" 'Before=docker.service nodegarden-appliance-converge.service' \
       && echo 0 || echo 1)"
  q_true "bootstrap activates, requires and binds no other unit" \
    "no Requires/Requisite/BindsTo/PartOf/Upholds/OnFailure/OnSuccess/Conflicts" \
    "$(! grep -Eq '^(Requires|Requisite|BindsTo|PartOf|Upholds|OnFailure|OnSuccess|PropagatesReloadTo|ReloadPropagatedFrom|Conflicts)=' <<<"$BOOTSTRAP_DIRECTIVES" \
       && echo 0 || echo 1)"
  q_true "bootstrap has no network-online.target or payload dependency" "" \
    "$(! grep -Eq 'network-online|^(Condition|Assert)' <<<"$BOOTSTRAP_DIRECTIVES" && echo 0 || echo 1)"

  D41B_SERVICE="${ROOT_MNT}${D41B_LIB}/bootstrap/service.py"
  q_true "installed service binds 0.0.0.0:8090 (IPv4 only)" "" \
    "$(grep -qx 'BIND_HOST = "0.0.0.0"' "$D41B_SERVICE" 2>/dev/null \
       && grep -qx 'BIND_PORT = 8090' "$D41B_SERVICE" && echo 0 || echo 1)"
  q_true "installed service has the 3-second request timeout and 16-request cap" "" \
    "$(grep -qx 'REQUEST_TIMEOUT_SECONDS = 3' "$D41B_SERVICE" 2>/dev/null \
       && grep -qx 'MAX_CONCURRENT_REQUESTS = 16' "$D41B_SERVICE" && echo 0 || echo 1)"

  # Runtime identity, not build-time identity: the sealed image is still
  # upstream-named and carries no status record for the reader to find.
  q_true "sealed hostname stays upstream's; nodegarden is runtime-only" "${IMG_HOSTNAME:-empty}" \
    "$([ -n "$IMG_HOSTNAME" ] && [ "$IMG_HOSTNAME" != nodegarden ] && echo 0 || echo 1)"
  q_absent "baked volatile D4.0 status tier" /run/nodegarden-appliance
  q_absent "baked persistent D4.0 status or evidence" /var/lib/nodegarden-appliance
fi

# ── D4.3.1 — local retry-convergence control plane ─────────────
# Static only. Content is bound to canonical source, the unit is held to the
# directives that make it a fixed, argument-less, never-enabled oneshot that
# owns its per-boot /run cooldown directory, and nothing links to it. Whether
# the cooldown, the predicate and the start really behave on PID1 is the
# separate D4.3.1 runtime qualification, which this does not replace.
if [ "$CONTRACT" = "firstboot" ] || [ "$CONTRACT" = hygiene ]; then
  app_step "Level 2 — D4.3.1 local retry-convergence control plane"
  D431_LIB=/usr/lib/nodegarden-appliance/recovery
  D431_HELPER="${D431_LIB}/retry_convergence.py"
  D431_UNIT=/usr/lib/systemd/system/nodegarden-appliance-retry-convergence.service

  q_true "${D431_LIB} is a root-owned 0755 directory" \
    "$(stat -c '%U:%G %a' "${ROOT_MNT}${D431_LIB}" 2>/dev/null || echo missing)" \
    "$([ -d "${ROOT_MNT}${D431_LIB}" ] && [ ! -L "${ROOT_MNT}${D431_LIB}" ] \
       && [ "$(stat -c '%u:%g:%a' "${ROOT_MNT}${D431_LIB}")" = 0:0:755 ] && echo 0 || echo 1)"
  q_expect "recovery directory holds exactly the retry helper" \
    "$(appliance_find_some 16 "${ROOT_MNT}${D431_LIB}" -mindepth 1 -printf '%f\n' | sort | paste -sd' ' -)" \
    "retry_convergence.py"
  for d431_pair in \
    "${D431_HELPER}|${SCRIPT_DIR}/recovery/retry_convergence.py" \
    "${D431_UNIT}|${SCRIPT_DIR}/recovery/nodegarden-appliance-retry-convergence.service"; do
    d431_installed="${d431_pair%%|*}"
    d431_source="${d431_pair#*|}"
    q_true "${d431_installed} is a root-owned 0644 regular file" \
      "$(stat -c '%U:%G %a' "${ROOT_MNT}${d431_installed}" 2>/dev/null || echo missing)" \
      "$([ -f "${ROOT_MNT}${d431_installed}" ] && [ ! -L "${ROOT_MNT}${d431_installed}" ] \
         && [ "$(stat -c '%u:%g:%a' "${ROOT_MNT}${d431_installed}")" = 0:0:644 ] && echo 0 || echo 1)"
    q_expect "${d431_installed} matches its canonical source" \
      "$(sha256sum "${ROOT_MNT}${d431_installed}" 2>/dev/null | cut -d' ' -f1 || echo missing)" \
      "$(sha256sum "$d431_source" | cut -d' ' -f1)"
  done
  unset d431_pair d431_installed d431_source

  D431_LINKS="$(appliance_find_some 5 "${ROOT_MNT}/etc/systemd" "${ROOT_MNT}/usr/lib/systemd" \
                 "${ROOT_MNT}/lib/systemd" -type l -name 'nodegarden-appliance-retry-convergence.service')"
  q_true "retry-convergence unit has no wants-link, alias or mask" "${D431_LINKS:-none}" \
    "$([ -z "$D431_LINKS" ] && echo 0 || echo 1)"
  D431_STATE="$(in_chroot /usr/bin/systemctl is-enabled nodegarden-appliance-retry-convergence.service 2>&1 || true)"
  q_expect "retry-convergence unit is static under offline systemctl" "$D431_STATE" static

  D431_DIRECTIVES="$(grep -Ev '^[[:space:]]*([#;]|$)' "${ROOT_MNT}${D431_UNIT}" 2>/dev/null || true)"
  d431_has() { grep -qx -- "$1" <<<"$D431_DIRECTIVES"; }
  q_true "retry unit is a fixed argument-less root oneshot" "" \
    "$(d431_has 'Type=oneshot' \
       && d431_has 'ExecStart=/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/recovery/retry_convergence.py' \
       && [ "$(grep -c '^ExecStart' <<<"$D431_DIRECTIVES")" = 1 ] \
       && ! grep -Eq '^(User|Group|DynamicUser|ExecStartPre|ExecStartPost|ExecStop|ExecStopPost|ExecReload|ExecCondition)=' <<<"$D431_DIRECTIVES" \
       && echo 0 || echo 1)"
  # The manual-action limiter is the helper's own per-boot monotonic cooldown
  # in /run, NOT systemd's start limiter: D4.3.0 proved a successful static
  # oneshot is garbage-collected and loses its start counter on systemd 257.13.
  # The unit turns systemd's limiter off so it cannot refuse a start behind the
  # cooldown's back, and owns the runtime directory the cooldown lives in.
  q_true "retry unit disables the systemd start limiter (cooldown owns it)" "" \
    "$(d431_has 'StartLimitIntervalSec=0' \
       && [ "$(grep -c '^StartLimit' <<<"$D431_DIRECTIVES")" = 1 ] \
       && ! grep -Eq '^StartLimit(Burst|Action)=' <<<"$D431_DIRECTIVES" \
       && echo 0 || echo 1)"
  q_true "retry unit owns the per-boot 0700 limiter runtime directory" "" \
    "$(d431_has 'RuntimeDirectory=nodegarden-appliance-recovery' \
       && d431_has 'RuntimeDirectoryMode=0700' \
       && d431_has 'RuntimeDirectoryPreserve=yes' \
       && [ "$(grep -c '^RuntimeDirectory' <<<"$D431_DIRECTIVES")" = 3 ] \
       && ! grep -Eq '^(State|Cache|Logs|Configuration)Directory=' <<<"$D431_DIRECTIVES" \
       && echo 0 || echo 1)"
  q_true "installed retry helper rate-limits from /run only" "" \
    "$(grep -Fqx 'RUNTIME_DIR = "/run/nodegarden-appliance-recovery"' "${ROOT_MNT}${D431_HELPER}" 2>/dev/null \
       && grep -Fq 'time.monotonic_ns()' "${ROOT_MNT}${D431_HELPER}" \
       && ! grep -Eq '^[A-Z_]+ = "/(var|etc|home|boot)' "${ROOT_MNT}${D431_HELPER}" \
       && echo 0 || echo 1)"
  q_true "retry unit has no [Install], restart loop, write path or capability" "" \
    "$(! grep -qx '\[Install\]' <<<"$D431_DIRECTIVES" \
       && d431_has 'Restart=no' && d431_has 'CapabilityBoundingSet=' \
       && d431_has 'NoNewPrivileges=yes' && d431_has 'ProtectSystem=strict' \
       && d431_has 'PrivateNetwork=yes' \
       && ! grep -Eq '^(ReadWritePaths|BindPaths|AmbientCapabilities=.)' <<<"$D431_DIRECTIVES" \
       && echo 0 || echo 1)"
  q_true "installed retry helper issues only the ratified start" "" \
    "$(grep -Fqx '    "start",' "${ROOT_MNT}${D431_HELPER}" 2>/dev/null \
       && grep -Fqx '    "--job-mode=fail",' "${ROOT_MNT}${D431_HELPER}" \
       && ! grep -Eq '"(restart|reset-failed|stop|kill|reboot|isolate)"' "${ROOT_MNT}${D431_HELPER}" \
       && echo 0 || echo 1)"
  unset -f d431_has
  unset D431_LIB D431_HELPER D431_UNIT D431_LINKS D431_STATE D431_DIRECTIVES
fi

# ── D4.4.2.1 — retry bridge ────────────────────────────────────
# Static only. Content is bound to canonical source; the bridge runs as its
# own non-root account with the exact sandbox its contract names; polkit is
# installed and holds exactly one rule for that account; the unit is enabled
# and depends on nothing in the NodeGarden stack. Whether the bridge answers
# on 8091, whether polkit really grants the one start and refuses the rest,
# and whether real browsers complete the CORS request are runtime and
# physical questions this qualifier does not ask.
if [ "$CONTRACT" = "firstboot" ] || [ "$CONTRACT" = hygiene ]; then
  app_step "Level 2 — D4.4.2.1 retry bridge"
  D442_LIB=/usr/lib/nodegarden-appliance/bridge
  D442_BRIDGE="${D442_LIB}/retry_bridge.py"
  D442_UNIT=/usr/lib/systemd/system/nodegarden-appliance-retry-bridge.service
  D442_SYSUSERS=/usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf
  D442_RULES_DIR=/usr/share/polkit-1/rules.d
  D442_RULE="${D442_RULES_DIR}/60-nodegarden-appliance-retry-bridge.rules"
  D442_LINK="${ROOT_MNT}/etc/systemd/system/multi-user.target.wants/nodegarden-appliance-retry-bridge.service"

  q_true "${D442_LIB} is a root-owned 0755 directory" \
    "$(stat -c '%U:%G %a' "${ROOT_MNT}${D442_LIB}" 2>/dev/null || echo missing)" \
    "$([ -d "${ROOT_MNT}${D442_LIB}" ] && [ ! -L "${ROOT_MNT}${D442_LIB}" ] \
       && [ "$(stat -c '%u:%g:%a' "${ROOT_MNT}${D442_LIB}")" = 0:0:755 ] && echo 0 || echo 1)"
  q_expect "bridge directory holds exactly the retry bridge" \
    "$(appliance_find_some 16 "${ROOT_MNT}${D442_LIB}" -mindepth 1 -printf '%f\n' | sort | paste -sd' ' -)" \
    "retry_bridge.py"
  for d442_pair in \
    "${D442_BRIDGE}|${SCRIPT_DIR}/recovery/retry_bridge.py" \
    "${D442_UNIT}|${SCRIPT_DIR}/recovery/nodegarden-appliance-retry-bridge.service" \
    "${D442_SYSUSERS}|${SCRIPT_DIR}/recovery/nodegarden-appliance-retry-bridge.sysusers" \
    "${D442_RULE}|${SCRIPT_DIR}/recovery/60-nodegarden-appliance-retry-bridge.rules"; do
    d442_installed="${d442_pair%%|*}"
    d442_source="${d442_pair#*|}"
    q_true "${d442_installed} is a root-owned 0644 regular file" \
      "$(stat -c '%U:%G %a' "${ROOT_MNT}${d442_installed}" 2>/dev/null || echo missing)" \
      "$([ -f "${ROOT_MNT}${d442_installed}" ] && [ ! -L "${ROOT_MNT}${d442_installed}" ] \
         && [ "$(stat -c '%u:%g:%a' "${ROOT_MNT}${d442_installed}")" = 0:0:644 ] && echo 0 || echo 1)"
    q_expect "${d442_installed} matches its canonical source" \
      "$(sha256sum "${ROOT_MNT}${d442_installed}" 2>/dev/null | cut -d' ' -f1 || echo missing)" \
      "$(sha256sum "$d442_source" | cut -d' ' -f1)"
  done
  unset d442_pair d442_installed d442_source

  # polkit itself: the package that evaluates the rule, and a rules directory
  # that only root or polkitd can change.
  D442_POLKITD="$(in_chroot /usr/bin/dpkg-query -W -f='${Status}' polkitd 2>/dev/null || true)"
  q_expect "polkitd installed to evaluate the bridge rule" "${D442_POLKITD:-no record}" "install ok installed"
  q_true "${D442_RULES_DIR} is a directory only root or polkitd can change" \
    "$(stat -c '%U:%G %a' "${ROOT_MNT}${D442_RULES_DIR}" 2>/dev/null || echo missing)" \
    "$([ -d "${ROOT_MNT}${D442_RULES_DIR}" ] && [ ! -L "${ROOT_MNT}${D442_RULES_DIR}" ] \
       && [ $(( 0$(stat -c '%a' "${ROOT_MNT}${D442_RULES_DIR}") & 022 )) -eq 0 ] \
       && case "$(stat -c '%U' "${ROOT_MNT}${D442_RULES_DIR}")" in root|polkitd) true ;; *) false ;; esac \
       && echo 0 || echo 1)"
  # No other rule is the expected answer, and grep -v selecting nothing exits
  # 1: under pipefail that alone would abort the qualifier before this row.
  # Only "nothing selected" is normal; a grep error still fails the pipeline.
  D442_OTHER_RULES="$({ grep -lr 'nodegarden-retry-bridge' "${ROOT_MNT}/etc/polkit-1" "${ROOT_MNT}${D442_RULES_DIR}" 2>/dev/null || true; } \
    | sed "s|^${ROOT_MNT}||" | { grep -Fvx "$D442_RULE" || [ "$?" -eq 1 ]; } | paste -sd' ' -)"
  q_true "no other polkit rule names the bridge account" "${D442_OTHER_RULES:-none}" \
    "$([ -z "$D442_OTHER_RULES" ] && echo 0 || echo 1)"

  # The account, held to the bootstrap account's contract and kept distinct
  # from it.
  D442_PASSWD_COUNT="$(awk -F: '$1=="nodegarden-retry-bridge" {n++} END {print n+0}' "${ROOT_MNT}/etc/passwd")"
  D442_GROUP_COUNT="$(awk -F: '$1=="nodegarden-retry-bridge" {n++} END {print n+0}' "${ROOT_MNT}/etc/group")"
  D442_PASSWD="$(awk -F: '$1=="nodegarden-retry-bridge" {print; exit}' "${ROOT_MNT}/etc/passwd")"
  D442_GROUP="$(awk -F: '$1=="nodegarden-retry-bridge" {print; exit}' "${ROOT_MNT}/etc/group")"
  D442_SHADOW="$(awk -F: '$1=="nodegarden-retry-bridge" {print; exit}' "${ROOT_MNT}/etc/shadow")"
  D442_GSHADOW="$(awk -F: '$1=="nodegarden-retry-bridge" {print; exit}' "${ROOT_MNT}/etc/gshadow")"
  D442_UID="$(awk -F: '{print $3}' <<<"$D442_PASSWD")"
  D442_GID="$(awk -F: '{print $4}' <<<"$D442_PASSWD")"
  q_expect "retry bridge passwd identity is unique" "$D442_PASSWD_COUNT" "1"
  q_expect "retry bridge group identity is unique" "$D442_GROUP_COUNT" "1"
  q_true "retry bridge UID/GID are allocated, non-root, in the system range and not the bootstrap's" \
    "${D442_UID:-missing}:${D442_GID:-missing}" \
    "$([ "$D442_UID" -gt 0 ] 2>/dev/null && [ "$D442_UID" -le "${D41B_SYS_UID_MAX:-999}" ] 2>/dev/null \
       && [ "$D442_GID" -gt 0 ] 2>/dev/null && [ "$D442_GID" -le "${D41B_SYS_GID_MAX:-999}" ] 2>/dev/null \
       && [ "$D442_UID" != "${D41B_UID:-}" ] && [ "$D442_GID" != "${D41B_GID:-}" ] \
       && [ "$(awk -F: '{print $1":"$3}' <<<"$D442_GROUP")" = "nodegarden-retry-bridge:${D442_GID}" ] \
       && echo 0 || echo 1)"
  q_true "retry bridge account has no home, login shell, password or other group" \
    "home=$(awk -F: '{print $6}' <<<"$D442_PASSWD"), shell=$(awk -F: '{print $7}' <<<"$D442_PASSWD")" \
    "$([ "$(awk -F: '{print $2":"$5":"$6":"$7}' <<<"$D442_PASSWD")" \
          = 'x:NodeGarden appliance retry bridge:/:/usr/sbin/nologin' ] \
       && [ "$(awk -F: '{print $2}' <<<"$D442_SHADOW")" = '!*' ] \
       && [ ! -e "${ROOT_MNT}/home/nodegarden-retry-bridge" ] \
       && [ -z "$(awk -F: '{print $4}' <<<"$D442_GROUP")" ] \
       && [ "$(awk -F: '{print $2":"$3":"$4}' <<<"$D442_GSHADOW")" = '!*::' ] \
       && ! awk -F: '$1!="nodegarden-retry-bridge" && ("," $4 ",") ~ /,nodegarden-retry-bridge,/ {f=1} END {exit !f}' "${ROOT_MNT}/etc/group" \
       && echo 0 || echo 1)"

  # Enabled offline, exactly like the bootstrap service.
  q_true "nodegarden-appliance-retry-bridge.service wants-link is exact" \
    "$(readlink "$D442_LINK" 2>/dev/null || echo missing)" \
    "$([ -L "$D442_LINK" ] && [ "$(readlink "$D442_LINK")" = "$D442_UNIT" ] && echo 0 || echo 1)"
  D442_STATE="$(in_chroot /usr/bin/systemctl is-enabled nodegarden-appliance-retry-bridge.service 2>&1 || true)"
  q_expect "retry bridge enabled under offline systemctl" "$D442_STATE" enabled

  D442_DIRECTIVES="$(grep -Ev '^[[:space:]]*([#;]|$)' "${ROOT_MNT}${D442_UNIT}" 2>/dev/null || true)"
  d442_has() { grep -qx -- "$1" <<<"$D442_DIRECTIVES"; }
  q_true "retry bridge is a fixed, argument-less, always-restarted service" "" \
    "$(d442_has 'Type=exec' \
       && d442_has 'ExecStart=/usr/bin/python3 -I -B /usr/lib/nodegarden-appliance/bridge/retry_bridge.py' \
       && [ "$(grep -c '^ExecStart' <<<"$D442_DIRECTIVES")" = 1 ] \
       && d442_has 'Restart=always' && d442_has 'StartLimitIntervalSec=0' \
       && d442_has 'WantedBy=multi-user.target' \
       && ! grep -Eq '^(ExecStartPre|ExecStartPost|ExecStop|ExecStopPost|ExecReload|ExecCondition)=' <<<"$D442_DIRECTIVES" \
       && echo 0 || echo 1)"
  q_true "retry bridge runs as its static account with no privilege" "" \
    "$(d442_has 'User=nodegarden-retry-bridge' && d442_has 'Group=nodegarden-retry-bridge' \
       && d442_has 'NoNewPrivileges=yes' && d442_has 'CapabilityBoundingSet=' \
       && d442_has 'AmbientCapabilities=' \
       && ! grep -Eq '^(DynamicUser|SupplementaryGroups|ReadWritePaths|BindPaths|AmbientCapabilities=.|CapabilityBoundingSet=.)' <<<"$D442_DIRECTIVES" \
       && echo 0 || echo 1)"
  d442_missing=""
  for d442_directive in ProtectSystem=strict ProtectHome=yes PrivateTmp=yes PrivateDevices=yes \
      ProtectProc=invisible ProtectControlGroups=yes ProtectClock=yes ProtectHostname=yes \
      ProtectKernelTunables=yes ProtectKernelModules=yes ProtectKernelLogs=yes \
      RestrictNamespaces=yes RestrictRealtime=yes RestrictSUIDSGID=yes LockPersonality=yes \
      MemoryDenyWriteExecute=yes RemoveIPC=yes SystemCallArchitectures=native \
      SystemCallFilter=@system-service 'RestrictAddressFamilies=AF_INET AF_UNIX' \
      UMask=0077 TasksMax=16; do
    d442_has "$d442_directive" || d442_missing="${d442_missing} ${d442_directive}"
  done
  q_true "retry bridge carries its complete sandbox" "${d442_missing:-complete}" \
    "$([ -z "$d442_missing" ] && echo 0 || echo 1)"
  q_true "retry bridge keeps its network: IPv4 + system bus, no filter, no private network" "" \
    "$(! grep -Eq '^(PrivateNetwork|IPAddressAllow|IPAddressDeny)=' <<<"$D442_DIRECTIVES" \
       && [ "$(grep -c '^RestrictAddressFamilies=' <<<"$D442_DIRECTIVES")" = 1 ] \
       && echo 0 || echo 1)"
  q_true "retry bridge depends on nothing in the NodeGarden stack" \
    "After=network.target systemd-sysusers.service" \
    "$(d442_has 'After=network.target systemd-sysusers.service' \
       && ! grep -Eq '^(Requires|Requisite|Wants|BindsTo|PartOf|Upholds|OnFailure|OnSuccess|Conflicts|Before)=' <<<"$D442_DIRECTIVES" \
       && ! grep -Eq 'docker|nginx|nodegarden-appliance-converge|network-online|^(Condition|Assert)' <<<"$D442_DIRECTIVES" \
       && echo 0 || echo 1)"

  D442_BRIDGE_FILE="${ROOT_MNT}${D442_BRIDGE}"
  q_true "installed bridge binds 0.0.0.0:8091 (IPv4 only)" "" \
    "$(grep -qx 'BIND_HOST = "0.0.0.0"' "$D442_BRIDGE_FILE" 2>/dev/null \
       && grep -qx 'BIND_PORT = 8091' "$D442_BRIDGE_FILE" && echo 0 || echo 1)"
  q_true "installed bridge starts only the retry-convergence helper unit" "" \
    "$(grep -qx 'HELPER_UNIT = "nodegarden-appliance-retry-convergence.service"' "$D442_BRIDGE_FILE" 2>/dev/null \
       && ! grep -Eq '"(restart|reset-failed|stop|kill|reboot|isolate|--no-block)"|nodegarden-appliance-converge\.service|shell=True|sudo' "$D442_BRIDGE_FILE" \
       && echo 0 || echo 1)"
  unset -f d442_has
  unset D442_LIB D442_BRIDGE D442_UNIT D442_SYSUSERS D442_RULES_DIR D442_RULE D442_LINK D442_POLKITD \
        D442_OTHER_RULES D442_PASSWD_COUNT D442_GROUP_COUNT D442_PASSWD D442_GROUP D442_SHADOW \
        D442_GSHADOW D442_UID D442_GID D442_STATE D442_DIRECTIVES D442_BRIDGE_FILE d442_missing d442_directive
fi

# ── D4.5.2a-3 — Wi-Fi provisioning importer and radio owner ────
# Content, not names: the owner, the canonical v1 codec it loads by sibling
# path, both units and NetworkManager's start-gate drop-in are held to their
# canonical sources; the enablement is exactly NetworkManager.service (both)
# plus multi-user.target (importer).
# STATIC only. Whether the fence holds through systemd-rfkill, the country is
# set before RF, NetworkManager reads the keyfile back, and the FAT is scrubbed
# on real media are the §21 physical questions this qualifier does not ask.
if [ "$CONTRACT" = "firstboot" ] || [ "$CONTRACT" = hygiene ]; then
  app_step "Level 2 — D4.5.2a-3 Wi-Fi importer and radio owner"
  D452_LIB=/usr/lib/nodegarden-appliance
  D452_UNITS=/usr/lib/systemd/system
  for d452_dir in "${D452_LIB}/wifi" "${D452_LIB}/provisioning"; do
    q_true "${d452_dir} is a root-owned 0755 directory" \
      "$(stat -c '%U:%G %a' "${ROOT_MNT}${d452_dir}" 2>/dev/null || echo missing)" \
      "$([ -d "${ROOT_MNT}${d452_dir}" ] && [ ! -L "${ROOT_MNT}${d452_dir}" ] \
         && [ "$(stat -c '%u:%g:%a' "${ROOT_MNT}${d452_dir}")" = 0:0:755 ] && echo 0 || echo 1)"
  done
  q_expect "Wi-Fi owner directory holds exactly the owner" \
    "$(appliance_find_some 16 "${ROOT_MNT}${D452_LIB}/wifi" -mindepth 1 -printf '%f\n' | sort | paste -sd' ' -)" \
    "wifi_owner.py"
  q_expect "provisioning directory holds exactly the v1 codec" \
    "$(appliance_find_some 16 "${ROOT_MNT}${D452_LIB}/provisioning" -mindepth 1 -printf '%f\n' | sort | paste -sd' ' -)" \
    "wifi_provision.py"
  for d452_pair in \
    "${D452_LIB}/wifi/wifi_owner.py|${SCRIPT_DIR}/wifi/wifi_owner.py" \
    "${D452_LIB}/provisioning/wifi_provision.py|${SCRIPT_DIR}/provisioning/wifi_provision.py" \
    "${D452_UNITS}/nodegarden-wifi-import.service|${SCRIPT_DIR}/wifi/nodegarden-wifi-import.service" \
    "${D452_UNITS}/nodegarden-wifi-radio.service|${SCRIPT_DIR}/wifi/nodegarden-wifi-radio.service" \
    "${D452_UNITS}/NetworkManager.service.d/nodegarden-wifi-gate.conf|${SCRIPT_DIR}/wifi/nodegarden-wifi-gate.conf" \
    "${D452_UNITS}/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf|${SCRIPT_DIR}/wifi/nodegarden-wifi-rfkill-saved.conf"; do
    d452_installed="${d452_pair%%|*}"
    d452_source="${d452_pair#*|}"
    q_true "${d452_installed} is a root-owned 0644 regular file" \
      "$(stat -c '%U:%G %a' "${ROOT_MNT}${d452_installed}" 2>/dev/null || echo missing)" \
      "$([ -f "${ROOT_MNT}${d452_installed}" ] && [ ! -L "${ROOT_MNT}${d452_installed}" ] \
         && [ "$(stat -c '%u:%g:%a' "${ROOT_MNT}${d452_installed}")" = 0:0:644 ] && echo 0 || echo 1)"
    q_expect "${d452_installed} matches its canonical source" \
      "$(sha256sum "${ROOT_MNT}${d452_installed}" 2>/dev/null | cut -d' ' -f1 || echo missing)" \
      "$(sha256sum "$d452_source" | cut -d' ' -f1)"
  done
  for d452_link in \
    "NetworkManager.service.wants/nodegarden-wifi-import.service" \
    "NetworkManager.service.wants/nodegarden-wifi-radio.service" \
    "multi-user.target.wants/nodegarden-wifi-import.service"; do
    q_expect "${d452_link} enables the canonical unit" \
      "$(readlink "${ROOT_MNT}/etc/systemd/system/${d452_link}" 2>/dev/null || echo missing)" \
      "${D452_UNITS}/${d452_link##*/}"
  done
  D452_OTHER_LINKS="$(appliance_find_some 8 "${ROOT_MNT}/etc/systemd" "${ROOT_MNT}/usr/lib/systemd" \
      -type l -name 'nodegarden-wifi-*' | sed "s|^${ROOT_MNT}||" \
      | { grep -Fvx -e /etc/systemd/system/NetworkManager.service.wants/nodegarden-wifi-import.service \
                   -e /etc/systemd/system/NetworkManager.service.wants/nodegarden-wifi-radio.service \
                   -e /etc/systemd/system/multi-user.target.wants/nodegarden-wifi-import.service \
          || [ "$?" -eq 1 ]; } | paste -sd' ' -)"
  q_true "no other Wi-Fi unit link, alias or mask" "${D452_OTHER_LINKS:-none}" \
    "$([ -z "$D452_OTHER_LINKS" ] && echo 0 || echo 1)"
  q_present "NetworkManager unit the Wi-Fi owner orders against" /usr/lib/systemd/system/NetworkManager.service
  # §16.2.4: systemd-rfkill restores no unblocked wlan state. Its only
  # drop-in, vendor or local, is NodeGarden's, so nothing removes, resets or
  # precedes the ExecStartPre= that proves the saved wlan state blocked.
  q_present "systemd-rfkill unit NodeGarden's ExecStartPre= drop-in extends" /usr/lib/systemd/system/systemd-rfkill.service
  D452_RFKILL_DROPINS="$(appliance_find_some 8 "${ROOT_MNT}/etc/systemd/system/systemd-rfkill.service.d" \
      "${ROOT_MNT}/usr/lib/systemd/system/systemd-rfkill.service.d" -mindepth 1 2>/dev/null \
      | sed "s|^${ROOT_MNT}||" | sort | paste -sd' ' -)"
  q_expect "systemd-rfkill's only drop-in is NodeGarden's" "${D452_RFKILL_DROPINS:-none}" \
    "${D452_UNITS}/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf"
  # A failed ExecStartPre= fails systemd-rfkill (and, at its start limit, its
  # socket) only: nothing in the image hard-depends on either, and neither
  # carries a failure action, so Ethernet and boot are not held.
  D452_RFKILL_DEPENDERS="$( { grep -rlsE \
      '^[[:space:]]*(Requires|Requisite|BindsTo|PartOf|Upholds|PropagatesStopTo|OnSuccess|OnFailure)=.*systemd-rfkill\.(service|socket)' \
      "${ROOT_MNT}/etc/systemd/system" "${ROOT_MNT}/usr/lib/systemd/system" || true
    appliance_find_some 8 "${ROOT_MNT}/etc/systemd/system" "${ROOT_MNT}/usr/lib/systemd/system" \
      \( -path '*.requires/systemd-rfkill.*' -o -path '*.upholds/systemd-rfkill.*' \); } \
      | sed "s|^${ROOT_MNT}||" | sort | paste -sd' ' -)"
  q_true "no unit hard-depends on systemd-rfkill" "${D452_RFKILL_DEPENDERS:-none}" \
    "$([ -z "$D452_RFKILL_DEPENDERS" ] && echo 0 || echo 1)"
  D452_RFKILL_ACTIONS="$( { grep -lsE '^[[:space:]]*(FailureAction|SuccessAction|StartLimitAction|OnFailure|OnSuccess)=' \
      "${ROOT_MNT}/usr/lib/systemd/system/systemd-rfkill.service" "${ROOT_MNT}/usr/lib/systemd/system/systemd-rfkill.socket" \
      "${ROOT_MNT}${D452_UNITS}/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf" || true; } \
      | sed "s|^${ROOT_MNT}||" | paste -sd' ' -)"
  q_true "systemd-rfkill carries no failure action" "${D452_RFKILL_ACTIONS:-none}" \
    "$([ -z "$D452_RFKILL_ACTIONS" ] && echo 0 || echo 1)"
  q_absent "no NodeGarden Wi-Fi profile baked" /etc/NetworkManager/system-connections/nodegarden-wifi.nmconnection
  q_true "/etc/NetworkManager/system-connections is a root-owned 0700 directory" \
    "$(stat -c '%U:%G %a' "${ROOT_MNT}/etc/NetworkManager/system-connections" 2>/dev/null || echo missing)" \
    "$([ -d "${ROOT_MNT}/etc/NetworkManager/system-connections" ] \
       && [ ! -L "${ROOT_MNT}/etc/NetworkManager/system-connections" ] \
       && [ "$(stat -c '%u:%g:%a' "${ROOT_MNT}/etc/NetworkManager/system-connections")" = 0:0:700 ] \
       && echo 0 || echo 1)"
  q_absent "no Wi-Fi owner state baked" /var/lib/nodegarden-appliance/wifi
  # D4.5.2a-4 (§19.3): the capability marker the SD-prep tool requires, byte
  # for byte, and none of the provisioning names on the distributable FAT.
  q_true "boot-FAT capability marker is a plain file" \
    "$(stat -c '%F %s' "${BOOT_MNT}/nodegarden-boot.id" 2>/dev/null || echo missing)" \
    "$([ -f "${BOOT_MNT}/nodegarden-boot.id" ] && [ ! -L "${BOOT_MNT}/nodegarden-boot.id" ] && echo 0 || echo 1)"
  q_expect "boot-FAT capability marker matches its canonical source" \
    "$(sha256sum "${BOOT_MNT}/nodegarden-boot.id" 2>/dev/null | cut -d' ' -f1 || echo missing)" \
    "$(sha256sum "${SCRIPT_DIR}/provisioning/nodegarden-boot.id" | cut -d' ' -f1)"
  for d452_fat_name in nodegarden-wifi-provision nodegarden-wifi-provision.partial \
                       ._nodegarden-wifi-provision ._nodegarden-wifi-provision.partial; do
    q_absent "no Wi-Fi provisioning material on the boot FAT" "${BOOT_REL}/${d452_fat_name}"
  done
  unset D452_LIB D452_UNITS D452_OTHER_LINKS D452_RFKILL_DROPINS D452_RFKILL_DEPENDERS D452_RFKILL_ACTIONS d452_dir d452_pair d452_installed d452_source d452_link \
    d452_fat_name
fi

if [ "$CONTRACT" = hygiene ]; then
  app_step "Level 2 — D3.5 golden-image hygiene"

  HYGIENE_REPORT="${WORK_DIR}/hygiene.report"
  hygiene_rc=0
  appliance_hygiene_check "$ROOT_MNT" "$BOOT_MNT" > "$HYGIENE_REPORT" || hygiene_rc=$?
  while IFS=$'\t' read -r hygiene_status hygiene_key hygiene_detail; do
    [ -n "$hygiene_status" ] || continue
    q_result "$hygiene_status" "hygiene: ${hygiene_key}" "$hygiene_detail"
  done < "$HYGIENE_REPORT"
  [ "$hygiene_rc" -eq 0 ] || app_warn "One or more shared hygiene assertions failed"

  q_true "D3.5 evidence sidecar present" "$(basename "$EVIDENCE_SIDECAR")" \
    "$([ -f "$EVIDENCE_SIDECAR" ] && echo 0 || echo 1)"
  if [ -f "$EVIDENCE_SIDECAR" ]; then
    q_expect "artifact and evidence have the same owner" \
      "$(stat -c %u "$ARTIFACT"):$(stat -c %g "$ARTIFACT")" \
      "$(stat -c %u "$EVIDENCE_SIDECAR"):$(stat -c %g "$EVIDENCE_SIDECAR")"
  fi
  # The third member of the artifact set, handed over by the same build.
  q_true "D3.6.3 input manifest present" "$(basename "$INPUTS_MANIFEST")" \
    "$([ -f "$INPUTS_MANIFEST" ] && echo 0 || echo 1)"
  if [ -f "$INPUTS_MANIFEST" ]; then
    q_expect "artifact and input manifest have the same owner" \
      "$(stat -c %u "$ARTIFACT"):$(stat -c %g "$ARTIFACT")" \
      "$(stat -c %u "$INPUTS_MANIFEST"):$(stat -c %g "$INPUTS_MANIFEST")"
  fi

  SSHSWITCH=/usr/lib/raspberrypi-sys-mods/sshswitch
  q_true "upstream sshswitch consumer preserved" "$SSHSWITCH" \
    "$([ -x "${ROOT_MNT}${SSHSWITCH}" ] && echo 0 || echo 1)"
  SSHSWITCH_STATE="$(in_chroot /usr/bin/systemctl is-enabled sshswitch.service 2>&1 || true)"
  q_expect "upstream ssh marker consumer enabled" "$SSHSWITCH_STATE" enabled
  SSH_STATE="$(in_chroot /usr/bin/systemctl is-enabled ssh.service 2>&1 || true)"
  q_expect "SSH daemon disabled by default" "$SSH_STATE" disabled
  # G1, as the image's own systemd decides it: neither the daemon nor its
  # port-22 socket is enabled now or by the first-boot preset, while the
  # marker consumer that deliberately enables the daemon keeps its preset.
  SSH_STATE="$(in_chroot /usr/bin/systemctl is-enabled ssh.socket 2>&1 || true)"
  q_expect "SSH socket disabled by default" "$SSH_STATE" disabled
  for SSH_UNIT in ssh.service ssh.socket sshswitch.service; do
    SSH_STATE="$(in_chroot /usr/bin/systemctl list-unit-files --no-legend --no-pager "$SSH_UNIT" \
      2>/dev/null | awk -v unit="$SSH_UNIT" '$1 == unit { print $3 }' || true)"
    case "$SSH_UNIT" in
      sshswitch.service) q_expect "first-boot preset keeps ${SSH_UNIT} enabled" "${SSH_STATE:-none}" enabled ;;
      *) q_expect "first-boot preset leaves ${SSH_UNIT} disabled" "${SSH_STATE:-none}" disabled ;;
    esac
  done
  unset SSH_UNIT
  q_true "ssh marker accepts only ssh/ssh.txt and consumes it" \
    "enables ssh.service; removes marker" \
    "$([ "$(grep -c '"$FWLOC/ssh" "$FWLOC/ssh.txt"' "${ROOT_MNT}${SSHSWITCH}" || true)" = 1 ] \
       && grep -q 'rm -f "$file"' "${ROOT_MNT}${SSHSWITCH}" \
       && grep -q 'systemctl enable --now --no-block ssh' "${ROOT_MNT}${SSHSWITCH}" \
       && echo 0 || echo 1)"
  q_true "ssh marker creates no credential or account" "daemon enablement only" \
    "$(! grep -Eq 'useradd|usermod|chpasswd|authorized_keys|userconf|passwd[[:space:]]' \
       "${ROOT_MNT}${SSHSWITCH}" && echo 0 || echo 1)"
  # The seed policy has two halves. Absence of the builder's seed is asserted
  # by the shared contract above; this is the other half — the device must
  # still be able to save entropy of its own, or "absent" would just mean
  # every Appliance runs permanently without a persistent seed.
  q_true "fresh per-device random seed generator preserved" \
    "systemd-random-seed.service wanted by sysinit.target" \
    "$([ -f "${ROOT_MNT}/usr/lib/systemd/system/systemd-random-seed.service" ] \
       && [ -L "${ROOT_MNT}/usr/lib/systemd/system/sysinit.target.wants/systemd-random-seed.service" ] \
       && echo 0 || echo 1)"
  q_true "unique first-boot SSH host-key generator preserved" \
    "regenerate_ssh_host_keys.service ConditionFirstBoot=yes" \
    "$([ -f "${ROOT_MNT}/usr/lib/systemd/system/regenerate_ssh_host_keys.service" ] \
       && grep -qx 'ConditionFirstBoot=yes' \
         "${ROOT_MNT}/usr/lib/systemd/system/regenerate_ssh_host_keys.service" \
       && grep -q 'ssh-keygen -A' \
         "${ROOT_MNT}/usr/lib/systemd/system/regenerate_ssh_host_keys.service" \
       && echo 0 || echo 1)"

  # `dpkg -s` exits 0 for a package that is merely REMOVED: installing chrony
  # takes systemd-timesyncd to "deinstall ok config-files", which keeps a dpkg
  # record and /etc/systemd/timesyncd.conf while deleting the unit. The
  # invariant D3.5 owns is that no timesyncd unit can compete with chrony —
  # not that dpkg has forgotten the package — so assert the installed state
  # and the unit, and let inert config files of a removed package remain.
  TIMESYNCD_STATUS="$(in_chroot /usr/bin/dpkg-query -W -f='${Status}' \
    systemd-timesyncd 2>/dev/null || true)"
  q_true "systemd-timesyncd not installed" \
    "dpkg status: ${TIMESYNCD_STATUS:-no record}" \
    "$(case "$TIMESYNCD_STATUS" in *" installed") echo 1 ;; *) echo 0 ;; esac)"
  TIMESYNCD_UNIT="$(in_chroot /usr/bin/systemctl is-enabled systemd-timesyncd 2>&1 || true)"
  q_expect "no competing timesyncd unit" "$TIMESYNCD_UNIT" "not-found"
  CHRONY_STATE="$(in_chroot /usr/bin/systemctl is-enabled chrony.service 2>&1 || true)"
  q_expect "Chrony enabled as sole time owner" "$CHRONY_STATE" enabled
fi

# ── Builder residue ────────────────────────────────────────────
app_step "Level 2 — builder residue"
q_absent "policy-rc.d removed"           /usr/sbin/policy-rc.d
QEMU_LEFT="$(appliance_find_some 3 "${ROOT_MNT}/usr/bin" -maxdepth 1 -name 'qemu-*-static')"
q_true "no QEMU binary left in the image" "${QEMU_LEFT:-none}" "$([ -z "$QEMU_LEFT" ] && echo 0 || echo 1)"
APT_LISTS="$(appliance_count_matches "${ROOT_MNT}/var/lib/apt/lists" -type f -name '*_Packages*')"
q_expect "apt package lists cleaned"     "$APT_LISTS" "0"

# ── D3.5 carry-forward inventory (recorded, not asserted) ──────
app_step "D3.5 carry-forward (recorded, not a gate)"
app_info "machine-id: ${MACHINE_ID:-(empty file)} (gated above — it arms ConditionFirstBoot)"
app_info "SSH host keys: $(appliance_count_matches "${ROOT_MNT}/etc/ssh" -maxdepth 1 -name 'ssh_host_*_key')"
app_info "authorized_keys: $(appliance_count_matches "${ROOT_MNT}/root" "${ROOT_MNT}/home" -name authorized_keys)"
app_info "NetworkManager profiles: $(appliance_count_matches "${ROOT_MNT}/etc/NetworkManager/system-connections" -type f)"
app_info "wpa_supplicant.conf: $([ -f "${ROOT_MNT}/etc/wpa_supplicant/wpa_supplicant.conf" ] && echo present || echo absent)"
app_info "SSH enabled at boot: $(appliance_path_exists "${ROOT_MNT}/etc/systemd/system/multi-user.target.wants/ssh.service" && echo yes || echo no)"
app_info "Default users: $(awk -F: '$3>=1000 && $3<65534 {print $1}' "${ROOT_MNT}/etc/passwd" | paste -sd' ' - || echo none)"

# ── Time stack (recorded — D3.4 reads this) ────────────────────
# Debian's chrony and systemd-timesyncd both Provide time-daemon and cannot
# coexist, so installing chrony REMOVES timesyncd. That is apt's packaging
# decision, not a NodeGarden configuration one: the builder neither asked for
# it nor wrote any chrony configuration. install.sh --mode=appliance still
# owns /etc/chrony/conf.d/nodegarden.conf and the NTP server posture, and
# will simply find nothing to disable.
TIMESYNCD_PKG="$(in_chroot /usr/bin/dpkg -s systemd-timesyncd 2>/dev/null | sed -n 's/^Status: //p' || true)"
app_info "systemd-timesyncd package: ${TIMESYNCD_PKG:-absent}"
app_info "systemd-timesyncd unit: $(in_chroot /usr/bin/systemctl is-enabled systemd-timesyncd 2>&1 || true)"
app_info "chrony enabled at boot: $(appliance_path_exists "${ROOT_MNT}/etc/systemd/system/multi-user.target.wants/chrony.service" && echo yes || echo no)"
app_info "avahi-daemon enabled at boot: $(appliance_path_exists "${ROOT_MNT}/etc/systemd/system/dbus-org.freedesktop.Avahi.service" && echo yes || echo no)"
app_info "NodeGarden chrony drop-in: $(appliance_path_exists "${ROOT_MNT}/etc/chrony/conf.d/nodegarden.conf" && echo PRESENT || echo absent)"

# ── Verdict ────────────────────────────────────────────────────
echo
if [ "$Q_FAIL" -eq 0 ]; then
  echo -e "${A_OK}QUALIFICATION PASSED${A_OFF} — ${Q_PASS} assertions, 0 failures"
  echo "  contract: ${CONTRACT}$([ "$CONTRACT" != prepared ] && echo "  (${MF_CANDIDATE_ID}, ${MF_IMAGES})")"
  echo "  ${ARTIFACT}"
  echo "  SHA256 ${ARTIFACT_SHA}"
  echo
  exit 0
fi
echo -e "${A_ERR}QUALIFICATION FAILED${A_OFF} — ${Q_PASS} passed, ${Q_FAIL} failed"
echo
exit 1
