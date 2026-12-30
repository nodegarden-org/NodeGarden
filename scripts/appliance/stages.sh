#!/usr/bin/env bash
#
# stages.sh — what the NodeGarden Appliance image builder actually does to a
# Raspberry Pi OS image, one stage at a time.
#
# The rule this file exists to keep: the IMAGE BUILDER prepares the machine,
# and install.sh --mode=appliance installs NodeGarden. Nothing here may
# create /opt/nodegarden, a NodeGarden account, NodeGarden credentials, a
# NodeGarden unit file, or a staged release payload. Stage 80 is not a
# comment about that intention — it is the executable proof of it.
#
# Sourced by build-appliance-image.sh, which owns the ordering.
#
# The payload library is sourced HERE rather than left to the caller: stage 89
# and stage 90 are what use PAYLOAD_IMAGE_ROOT, and a file that reads a
# constant should be the file that guarantees it exists. Left implicit, the
# no-payload assertions would compare against an empty path and report the
# rootfs itself as a payload — passing or failing for the wrong reason.
# shellcheck source=scripts/appliance/payload/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/payload/lib.sh"
# shellcheck source=scripts/appliance/hygiene.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/hygiene.sh"
# The frozen dependency inputs the package stages install from, and the
# reviewed repository trust they install under. Sourced here for the same
# reason as the payload library above: stages 75, 80 and 85 are what read it.
# shellcheck source=scripts/appliance/deps/lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/deps/lib.sh"
deps_request_stages

# ── Fault injection (builder qualification only) ───────────────
# Inert unless NG_APPLIANCE_FAULT names a stage. It exists so the failure
# paths in this file — a package install that dies with the image mounted, a
# workspace that runs out of room — can be exercised for real instead of
# being reasoned about. Never set in a normal build.
appliance_fault() {
  [ "${NG_APPLIANCE_FAULT:-}" = "$1" ] || return 0
  app_warn "Fault injection active: ${1}"
  return 1
}

# The image pins the embedded payload was verified against, and therefore the
# pins first-boot convergence must re-verify it against on the device. The
# Closed Alpha Factory passes the exact-commit candidate's own pins
# (--payload-pins); every other build keeps the committed graph.
appliance_payload_image_pins() {
  if [ -n "${APPLIANCE_PAYLOAD_PINS:-}" ]; then
    printf '%s\n' "$APPLIANCE_PAYLOAD_PINS"
  else
    printf '%s\n' "${APPLIANCE_DIR}/payload/images.pin"
  fi
}

# ══ 10 — upstream cache ════════════════════════════════════════
# THE RELEASE TRANSFORMATION ACQUIRES NOTHING.
#
# This stage READS. It verifies the cached upstream object against the pin
# and consumes it, or it refuses. It does not download, it does not
# quarantine, and it does not touch the persistent cache in any way — a
# build that could fetch or repair its own frozen inputs could not honestly
# describe what it was built from, because "what it was built from" would be
# whatever the network served during the build.
#
# Until D3.6.4 this stage did fetch: a cache miss downloaded, and an entry
# that failed the pin was renamed aside and re-downloaded. Both are
# ACQUISITION, and acquisition is a separate, explicitly invoked act:
#
#   ./scripts/appliance/acquire-appliance-dependencies.sh --acquire-base
#
# That command owns the network, the temporary file, the verification and the
# atomic publication. This one owns none of them. The separation is the point:
# a release build is a transformation of already-admitted bytes.
stage_cache_upstream() {
  app_step "Upstream base image"
  UPSTREAM_CACHED="${CACHE_DIR}/${BASE_IMAGE_FILE}"

  [ -f "$UPSTREAM_CACHED" ] || app_fail \
    "The pinned base image is not in the cache" \
    "Expected: ${UPSTREAM_CACHED}
  A build consumes frozen inputs; it does not fetch them. Nothing has been
  decompressed, mounted or installed, and nothing has been written to the
  cache." \
    "Acquire it once, deliberately:
      ./scripts/appliance/acquire-appliance-dependencies.sh --acquire-base"

  app_info "Cache hit: ${UPSTREAM_CACHED}"
  appliance_verify_sha256 "$UPSTREAM_CACHED" "$BASE_SHA256" || app_fail \
    "The cached base image does not match the pin" \
    "Expected: ${BASE_SHA256}
  Actual:   ${APPLIANCE_MEASURED_SHA256}
  The entry has been left exactly as it is: moving or replacing it is the
  acquisition path's job, not this one's. Nothing has been decompressed,
  mounted or installed." \
    "Inspect it, then re-acquire it deliberately:
      ./scripts/appliance/acquire-appliance-dependencies.sh --acquire-base"

  app_ok "Cached upstream image matches the pin"
  UPSTREAM_CACHE_STATE="hit-verified"
  UPSTREAM_VERIFIED_SHA256="$APPLIANCE_MEASURED_SHA256"
}

# Publishes the digest it MEASURED, so a caller that needs the value does not
# hash half a gigabyte a second time to get it — and so the value that reaches
# the input manifest is the one this comparison was made against, rather than
# the pin it was compared to. A manifest carrying the pin would be true of
# every build; one carrying the measurement is about this one.
appliance_verify_sha256() {
  local file="$1" expected="$2"
  APPLIANCE_MEASURED_SHA256="$(sha256sum "$file" | cut -d' ' -f1)"
  [ "$APPLIANCE_MEASURED_SHA256" = "$expected" ]
}

# ══ 15 — input admission (D3.6.3) ══════════════════════════════
# THE LAST POINT AT WHICH NOTHING HAS BEEN MUTATED.
#
# Everything the transformation consumes from outside the frozen builder is
# verified here, and what the verification MEASURED becomes one canonical
# input manifest whose exact bytes are frozen for this invocation. Only then
# may stage 20 decompress the base image, which is the first thing this build
# writes that is not a content-addressed cache entry.
#
# The ordering is the point. A manifest assembled after the image existed
# could be made to say anything, because it would be describing an outcome
# rather than gating one. So:
#
#   verify every input  →  capture what was measured  →  freeze the manifest
#   →  take its digest  →  and only then mutate
#
# If any input fails to verify, there is no manifest. If the manifest cannot
# be written, there is no build. Neither failure costs a workspace, a loop
# device or a thirteen-minute wait.
#
# The dependency lock and the frozen objects are verified HERE rather than in
# stage 65, where they used to be: by then the image is decompressed, grown
# and mounted, so a corrupt .deb was discovered after five gigabytes of work
# and — more importantly — after the manifest would have had to be written.
# Stage 65 keeps the half that genuinely needs the mounted rootfs.
stage_admit_inputs() {
  app_step "Input admission"

  # Inside this run's own scratch. It used to be a fixed state/inputs that
  # every build cleared and rewrote, so the manifest governing a build and the
  # manifest left over from the previous one lived at one path a moment apart.
  ADMISSION_DIR="${RUN_DIR:?the admission stage needs a run workspace}/inputs"
  mkdir -p "$ADMISSION_DIR"

  # ── The frozen dependency transaction ────────────────────────
  deps_set_roots "$APPLIANCE_ROOT"
  DEPS_LOCK_FILE="$(deps_lock_path "$APPLIANCE_DIR" "$TARGET")"
  [ -r "$DEPS_LOCK_FILE" ] || app_fail \
    "No dependency lock for target ${TARGET}" \
    "The Appliance installs an exact, frozen set of packages. Without the lock there is nothing to install from, and this build will NOT fall back to public repositories." \
    "Acquire them deliberately:
      scripts/appliance/acquire-appliance-dependencies.sh --target=${TARGET}"

  python3 "$(deps_inputs_py "$APPLIANCE_DIR")" verify "$DEPS_LOCK_FILE" >/dev/null \
    || app_fail "The dependency lock did not validate" \
      "$(python3 "$(deps_inputs_py "$APPLIANCE_DIR")" verify "$DEPS_LOCK_FILE" 2>&1 || true)" \
      "Re-acquire the dependencies rather than editing the lock by hand."
  DEPS_LOCK_DIGEST="$(python3 "$(deps_inputs_py "$APPLIANCE_DIR")" digest "$DEPS_LOCK_FILE")"
  app_ok "Lock $(basename "$DEPS_LOCK_FILE") verified — digest ${DEPS_LOCK_DIGEST}"

  # Re-hashed every build. The store is content-addressed precisely so that a
  # filename can never vouch for its contents, and a cache hit is not
  # evidence of anything.
  local report="${ADMISSION_DIR}/object-verification.txt"
  DEPS_OBJECT_BYTES="$(deps_verify_objects "$DEPS_LOCK_FILE" "$DEPS_OBJECT_DIR" "$report")" || app_fail \
    "The frozen package objects failed verification" \
    "$(cat "$report")" \
    "Re-acquire them:
      scripts/appliance/acquire-appliance-dependencies.sh --target=${TARGET}"
  DEPS_OBJECT_COUNT="$(deps_lock_field "$DEPS_LOCK_FILE" apt.transaction.object_count)"
  app_ok "${DEPS_OBJECT_COUNT} package objects re-hashed and verified ($(appliance_human "$DEPS_OBJECT_BYTES"))"

  appliance_fault dependency-objects || app_fail \
    "Frozen package objects are unavailable (fault injection)" \
    "This is the qualification path for a missing dependency: the build must abort rather than reach for a public repository." \
    "Unset NG_APPLIANCE_FAULT."

  # ── What this build was asked to produce ─────────────────────
  local profile="prepared"
  [ -n "${PAYLOAD_SRC:-}" ] && profile="payload"
  [ "${FIRSTBOOT:-0}" -eq 1 ] && profile="firstboot"
  [ "${HYGIENE:-0}" -eq 1 ] && profile="hygiene"

  local dispatch="native"
  [ "${NG_APPLIANCE_IN_RUNNER:-0}" = "1" ] && dispatch="privileged-runner"

  # ── The admission record ─────────────────────────────────────
  # Flat KEY=VALUE, handed to the manifest model. Every content identity in
  # it is a MEASUREMENT taken by the gate that admitted the thing — the
  # cached base image re-hashed against the pin in stage 10, the objects
  # re-hashed against the lock above, the payload identity computed over the
  # directory this build stakes its output on. None of them is copied from an
  # authority; the model holds each against its authority and refuses on a
  # disagreement.
  #
  # Deliberately absent: every path. The cache root, the workspace, the
  # payload's source directory and the output name are this machine's
  # filesystem layout, and a manifest that may become public must identify
  # content instead.
  local admission="${ADMISSION_DIR}/admission"
  {
    printf 'target=%s\n'                  "$TARGET"
    printf 'profile=%s\n'                 "$profile"
    printf 'dispatch=%s\n'                "$dispatch"
    printf 'target_free_mb=%s\n'          "$APPLIANCE_TARGET_FREE_MB"
    printf 'xz_preset=%s\n'               "$XZ_PRESET"
    printf 'source_head=%s\n'             "$SOURCE_HEAD"
    printf 'source_short=%s\n'            "$SOURCE_SHORT"
    printf 'source_dirty=%s\n'            "$SOURCE_DIRTY"
    printf 'source_version=%s\n'          "$SOURCE_VERSION"
    printf 'base_os_name=%s\n'            "$BASE_OS_NAME"
    printf 'base_os_release=%s\n'         "$BASE_OS_RELEASE"
    printf 'base_debian_version=%s\n'     "$BASE_DEBIAN_VERSION"
    printf 'base_debian_codename=%s\n'    "$BASE_DEBIAN_CODENAME"
    printf 'base_architecture=%s\n'       "$BASE_ARCH"
    printf 'base_image_file=%s\n'         "$BASE_IMAGE_FILE"
    printf 'base_url=%s\n'                "$BASE_URL"
    printf 'base_sha256_compressed=%s\n'  "$UPSTREAM_VERIFIED_SHA256"
    printf 'deps_object_bytes=%s\n'       "$DEPS_OBJECT_BYTES"
    printf 'payload_embedded=%s\n'        "$([ -n "${PAYLOAD_SRC:-}" ] && echo yes || echo no)"
    if [ -n "${PAYLOAD_SRC:-}" ]; then
      printf 'payload_candidate_id=%s\n'      "$PAYLOAD_CANDIDATE_ID"
      printf 'payload_identity_sha256=%s\n'   "$PAYLOAD_IDENTITY_SHA256"
      printf 'payload_identity_state=%s\n'    "$PAYLOAD_IDENTITY_STATE"
      printf 'payload_platform=%s\n'          "$MF_PLATFORM"
      printf 'payload_target=%s\n'            "$MF_TARGET"
      printf 'payload_load_bytes=%s\n'        "$PAYLOAD_LOAD_BYTES"
    fi
  } > "$admission"

  # ── Frozen for this invocation ───────────────────────────────
  # Written once, hashed once, and never regenerated. stage_write_evidence
  # COPIES these exact bytes next to the finished artifact and records this
  # digest; it does not build a second manifest that "should be the same".
  INPUTS_MANIFEST_FROZEN="${ADMISSION_DIR}/inputs.json"
  INPUTS_SHA256="$(python3 "$APPLIANCE_MANIFEST_PY" build \
    "--admission=${admission}" "--repo=${REPO_ROOT}" \
    "--out=${INPUTS_MANIFEST_FROZEN}")" || app_fail \
    "This build cannot state the inputs it was given" \
    "The reason is named above. Nothing has been decompressed, mounted or
  installed: an image whose inputs cannot be written down is an image nobody
  can account for, so the build stops while stopping is still free." \
    "Fix the input the model named, then re-run."

  # The manifest is now read-only for the rest of the build. Nothing below
  # may rewrite it, and the digest recorded in the sidecar is this one.
  chmod 0444 "$INPUTS_MANIFEST_FROZEN"
  app_ok "Input manifest frozen — ${INPUTS_SHA256}"
  app_dim "$(python3 "$APPLIANCE_MANIFEST_PY" fingerprint --repo="$REPO_ROOT" \
    | awk '{printf "build-relevant source: %s (%s files)\n", $1, $2}')"
}

# ══ 20 — workspace ═════════════════════════════════════════════
# The workspace belongs to THIS invocation and to no other. It lives inside
# the run directory the entry point created under the build lock, so there is
# nothing here to clear and nothing a previous run could have left: a
# directory that did not exist a moment ago cannot be somebody else's.
#
# The cached upstream file is only ever read.
stage_prepare_workspace() {
  app_step "Workspace"
  [ -n "${WORK_DIR:-}" ] || app_fail \
    "This build has no run workspace" \
    "The workspace is created by the entry point, under the build lock, before anything is verified." \
    "This is a builder bug — report it."
  [ -e "$WORK_DIR" ] && app_fail \
    "The run workspace already exists: ${WORK_DIR}" \
    "A run directory is created fresh for one invocation. Finding one already populated means two builds are sharing it, which is the thing the lock exists to prevent." \
    "This is a builder bug — report it."
  mkdir -p "$WORK_DIR"
  WORK_IMG="${WORK_DIR}/prepared-working.img"
  ROOT_MNT="${WORK_DIR}/mnt/root"
  BOOT_MNT_REL=""   # set only after the upstream fstab contract is verified

  local avail_kb need_kb
  avail_kb="$(df -Pk "$WORK_DIR" | awk 'NR==2{print $4}')"
  # Decompressed image + growth + the compressed output, with slack.
  need_kb=$(( (APPLIANCE_MIN_WORKSPACE_MB + APPLIANCE_TARGET_FREE_MB) * 1024 ))
  if ! appliance_fault workspace-disk; then avail_kb=0; fi
  [ "$avail_kb" -ge "$need_kb" ] || app_fail \
    "Not enough room in the builder workspace" \
    "$(( avail_kb / 1024 )) MB available at ${WORK_DIR}; this build needs about $(( need_kb / 1024 )) MB for the decompressed image, its growth and the compressed output." \
    "Free space there, or point the builder elsewhere:
      NODEGARDEN_APPLIANCE_DIR=/path/with/room scripts/appliance/build-appliance-image.sh"

  app_info "Decompressing $(basename "$UPSTREAM_CACHED")"
  local t0; t0="$(date +%s)"
  xz --decompress --stdout "$UPSTREAM_CACHED" > "$WORK_IMG" || app_fail \
    "Could not decompress the cached upstream image" "" ""
  UPSTREAM_DECOMPRESSED_BYTES="$(stat -c %s "$WORK_IMG")"
  # Hashed BEFORE the working copy is grown or mounted. This is half of what
  # binds the dependency lock to this exact base image, and it has to be the
  # pristine image's identity rather than a workspace's.
  UPSTREAM_DECOMPRESSED_SHA256="$(sha256sum "$WORK_IMG" | cut -d' ' -f1)"
  app_ok "Working image: $(appliance_human "$UPSTREAM_DECOMPRESSED_BYTES") ($(( $(date +%s) - t0 ))s)"
  app_ok "Decompressed SHA256: ${UPSTREAM_DECOMPRESSED_SHA256}"
}

# ══ 30 — real upstream layout ══════════════════════════════════
# Discovered from the image in front of us. No partition number, offset or
# partition identity is carried over from a tutorial or from Bookworm.
# D4.5.2a-1 explicitly requires the upstream /boot/firmware fstab contract.
stage_inspect_layout() {
  app_step "Upstream image layout"
  appliance_loop_attach "$WORK_IMG" "$WORK_DIR"
  app_info "Loop device: ${LOOP_DEV} (verified to back ${WORK_IMG})"

  PART_TABLE="$(sfdisk --json "$LOOP_DEV" | sed -n 's/.*"label": *"\([^"]*\)".*/\1/p' | head -1)"
  PART_COUNT="$(lsblk -nlo NAME "$LOOP_DEV" | tail -n +2 | wc -l)"
  app_info "Partition table: ${PART_TABLE}, ${PART_COUNT} partition(s)"

  BOOT_PART=""; ROOT_PART=""
  local part fstype
  while read -r part; do
    [ -n "$part" ] || continue
    fstype="$(blkid -o value -s TYPE "$part" 2>/dev/null || true)"
    case "$fstype" in
      vfat)              [ -n "$BOOT_PART" ] || { BOOT_PART="$part"; BOOT_FSTYPE="$fstype"; } ;;
      ext2|ext3|ext4)    [ -n "$ROOT_PART" ] || { ROOT_PART="$part"; ROOT_FSTYPE="$fstype"; } ;;
    esac
  done < <(lsblk -nlpo NAME "$LOOP_DEV" | tail -n +2)

  [ -n "$BOOT_PART" ] || app_fail "No FAT boot partition found in the upstream image" \
    "A Raspberry Pi boots from a FAT partition; without one this is not a Pi image." \
    "Check the pinned base image."
  [ -n "$ROOT_PART" ] || app_fail "No ext root partition found in the upstream image" "" ""

  ROOT_PART_NUM="${ROOT_PART##*p}"
  BOOT_PART_NUM="${BOOT_PART##*p}"
  ROOT_PARTUUID="$(blkid -o value -s PARTUUID "$ROOT_PART")"
  BOOT_PARTUUID="$(blkid -o value -s PARTUUID "$BOOT_PART")"

  local rs re bs be
  bs="$(cat "/sys/block/$(basename "$LOOP_DEV")/$(basename "$BOOT_PART")/start")"
  be="$(cat "/sys/block/$(basename "$LOOP_DEV")/$(basename "$BOOT_PART")/size")"
  rs="$(cat "/sys/block/$(basename "$LOOP_DEV")/$(basename "$ROOT_PART")/start")"
  re="$(cat "/sys/block/$(basename "$LOOP_DEV")/$(basename "$ROOT_PART")/size")"
  BOOT_PART_DESC="p${BOOT_PART_NUM} ${BOOT_FSTYPE} start=${bs}s size=${be}s ($(appliance_human $((be*512)))) PARTUUID=${BOOT_PARTUUID}"
  ROOT_PART_DESC="p${ROOT_PART_NUM} ${ROOT_FSTYPE} start=${rs}s size=${re}s ($(appliance_human $((re*512)))) PARTUUID=${ROOT_PARTUUID}"
  ROOT_PART_BYTES_BEFORE=$((re * 512))
  app_ok "Boot: ${BOOT_PART_DESC}"
  app_ok "Root: ${ROOT_PART_DESC}"

  # Root must be the last partition, or growing the image cannot grow it.
  local last_start=0 p pstart
  while read -r p; do
    [ -n "$p" ] || continue
    pstart="$(cat "/sys/block/$(basename "$LOOP_DEV")/$(basename "$p")/start")"
    [ "$pstart" -gt "$last_start" ] && last_start="$pstart"
  done < <(lsblk -nlpo NAME "$LOOP_DEV" | tail -n +2)
  [ "$rs" -eq "$last_start" ] || app_fail \
    "The root partition is not the last partition in the image" \
    "This builder grows the working image by extending the final partition. Upstream has changed its layout." \
    "Re-inspect the pinned image before changing anything here."

  # Free space, measured rather than assumed.
  appliance_mount "$ROOT_PART" "$ROOT_MNT" -o ro
  # Admit the exact upstream mount before rootfs expansion or any writable
  # image mount. Bind its source to the actual boot partition found above.
  appliance_boot_fat_fstab check
  read -r ROOT_FS_SIZE_BEFORE ROOT_FS_USED_BEFORE ROOT_FS_FREE_BEFORE < <(
    df -B1 --output=size,used,avail "$ROOT_MNT" | awk 'NR==2{print $1, $2, $3}')
  app_ok "Root filesystem: $(appliance_human "$ROOT_FS_USED_BEFORE") used, $(appliance_human "$ROOT_FS_FREE_BEFORE") free of $(appliance_human "$ROOT_FS_SIZE_BEFORE")"
  appliance_unmount "$ROOT_MNT"; appliance_untrack_mount "$ROOT_MNT"
  appliance_loop_detach "$LOOP_DEV"; LOOP_DEV=""
}

# ══ 40 — working rootfs capacity ═══════════════════════════════
# Only the mutable working copy is ever enlarged. The cached upstream object
# is not touched, and no decision about the user's SD card is made here.
stage_expand_rootfs() {
  app_step "Working rootfs capacity"
  IMAGE_BYTES_BEFORE="$(stat -c %s "$WORK_IMG")"
  local free_mb deficit_mb grow_mb
  free_mb=$(( ROOT_FS_FREE_BEFORE / 1024 / 1024 ))

  if [ "$free_mb" -ge "$APPLIANCE_TARGET_FREE_MB" ]; then
    app_ok "Root filesystem already has ${free_mb} MB free (target ${APPLIANCE_TARGET_FREE_MB} MB) — not enlarging"
    EXPANSION_REQUIRED="no"
    IMAGE_BYTES_AFTER="$IMAGE_BYTES_BEFORE"
    appliance_loop_attach "$WORK_IMG" "$WORK_DIR"
    ROOT_PART="${LOOP_DEV}p${ROOT_PART_NUM}"; BOOT_PART="${LOOP_DEV}p${BOOT_PART_NUM}"
    return 0
  fi

  EXPANSION_REQUIRED="yes"
  deficit_mb=$(( APPLIANCE_TARGET_FREE_MB - free_mb ))
  grow_mb=$(( ((deficit_mb + 127) / 64) * 64 ))   # round up, plus slack
  app_info "Root filesystem has ${free_mb} MB free; target is ${APPLIANCE_TARGET_FREE_MB} MB — growing the working image by ${grow_mb} MB"

  # Grow the FILE while nothing is attached to it.
  truncate -s "+${grow_mb}M" "$WORK_IMG"
  IMAGE_BYTES_AFTER="$(stat -c %s "$WORK_IMG")"

  appliance_loop_attach "$WORK_IMG" "$WORK_DIR"
  appliance_assert_loop_backs "$LOOP_DEV" "$WORK_IMG"
  app_info "Extending partition ${ROOT_PART_NUM} to the end of the working image"
  echo ',+' | sfdisk --quiet --no-reread --force -N "$ROOT_PART_NUM" "$LOOP_DEV" >/dev/null || app_fail \
    "Could not extend the root partition" "" ""
  # Detach and re-attach so the kernel re-reads the table deterministically.
  appliance_loop_detach "$LOOP_DEV"
  appliance_loop_attach "$WORK_IMG" "$WORK_DIR"
  ROOT_PART="${LOOP_DEV}p${ROOT_PART_NUM}"; BOOT_PART="${LOOP_DEV}p${BOOT_PART_NUM}"

  appliance_assert_loop_backs "$LOOP_DEV" "$WORK_IMG"
  e2fsck -f -p "$ROOT_PART" >/dev/null 2>&1 || {
    local rc=$?
    # e2fsck returns 1 when it corrected errors; that is a success here.
    [ "$rc" -le 1 ] || app_fail "e2fsck failed on the working root filesystem (exit ${rc})" "" ""
  }
  resize2fs "$ROOT_PART" >/dev/null 2>&1 || app_fail \
    "Could not resize the working root filesystem" "" ""

  # The partition identity must survive: cmdline.txt boots by PARTUUID.
  local partuuid_after; partuuid_after="$(blkid -o value -s PARTUUID "$ROOT_PART")"
  [ "$partuuid_after" = "$ROOT_PARTUUID" ] || app_fail \
    "Growing the image changed the root PARTUUID (${ROOT_PARTUUID} → ${partuuid_after})" \
    "cmdline.txt boots the Pi by PARTUUID; a changed identity is an unbootable image." \
    "This is a builder bug — report it."

  local rsize; rsize="$(cat "/sys/block/$(basename "$LOOP_DEV")/$(basename "$ROOT_PART")/size")"
  ROOT_PART_BYTES_AFTER=$((rsize * 512))
  app_ok "Working image $(appliance_human "$IMAGE_BYTES_BEFORE") → $(appliance_human "$IMAGE_BYTES_AFTER"), root partition → $(appliance_human "$ROOT_PART_BYTES_AFTER")"
}

# Shared by the read-only layout gate, mutation and final assertion. This
# helper runs on the builder host; no runtime provisioning code is installed.
appliance_boot_fat_fstab() {
  python3 "${APPLIANCE_DIR}/boot-fat.py" "$1" "${ROOT_MNT}/etc/fstab" "$BOOT_PARTUUID" \
    || app_fail "Boot-FAT fstab contract failed (${1})" \
      "The image must have exactly one /boot/firmware vfat entry bound to its measured boot PARTUUID." \
      "Re-inspect the upstream image; do not repair unexpected mount options automatically."
}

# ══ 50 — mount ═════════════════════════════════════════════════
stage_mount_image() {
  app_step "Mounting the working image"
  appliance_assert_loop_backs "$LOOP_DEV" "$WORK_IMG"
  appliance_mount "$ROOT_PART" "$ROOT_MNT"

  # Recheck the upstream pre-state, rewrite only its options, and verify the
  # result on disk. No fallback to the first FAT row or a guessed mountpoint.
  appliance_boot_fat_fstab harden
  BOOT_MNT_REL="/boot/firmware"
  BOOT_MNT="${ROOT_MNT}${BOOT_MNT_REL}"
  appliance_mount "$BOOT_PART" "$BOOT_MNT"
  app_ok "root → ${ROOT_MNT}, boot → ${BOOT_MNT_REL}"

  read -r _ _ ROOT_FS_FREE_MOUNTED < <(df -B1 --output=size,used,avail "$ROOT_MNT" | awk 'NR==2{print $1, $2, $3}')
  ROOT_FS_FREE_AFTER_EXPAND="$ROOT_FS_FREE_MOUNTED"
  app_info "Root filesystem free before package installation: $(appliance_human "$ROOT_FS_FREE_AFTER_EXPAND")"

  # Qualification path for "interrupted while mounted": the build is signalled
  # at its most dangerous moment — loop device attached, both filesystems
  # mounted — so that the traps can be proven rather than described.
  if ! appliance_fault interrupt-mounted; then
    app_warn "Interrupting the build with the image mounted and ${LOOP_DEV} attached"
    kill -INT $$
    sleep 10
  fi
}


# Which artifacts the first-boot root expansion depends on, discovered from
# the image rather than assumed. Sets EXPANSION_MECHANISM, EXPANSION_UNITS,
# EXPANSION_WANTS and FIRSTBOOT_MARKER.
appliance_detect_root_expansion() {
  EXPANSION_MECHANISM=""; EXPANSION_UNITS=""; EXPANSION_WANTS=""

  FIRSTBOOT_MARKER="(absent)"
  if [ -f "${ROOT_MNT}/etc/machine-id" ]; then
    FIRSTBOOT_MARKER="$(tr -d '\n' < "${ROOT_MNT}/etc/machine-id")"
    [ -n "$FIRSTBOOT_MARKER" ] || FIRSTBOOT_MARKER="(empty)"
  fi

  # Trixie: a systemd unit gated on ConditionFirstBoot.
  local unit
  for unit in rpi-resize.service systemd-growfs-root.service; do
    [ -f "${ROOT_MNT}/usr/lib/systemd/system/${unit}" ] || continue
    EXPANSION_UNITS="${EXPANSION_UNITS}/usr/lib/systemd/system/${unit} "
  done
  local want
  for want in "${ROOT_MNT}"/etc/systemd/system/*.wants/rpi-resize.service; do
    appliance_path_exists "$want" || continue
    EXPANSION_WANTS="${EXPANSION_WANTS}${want#"$ROOT_MNT"} "
  done
  if [ -n "$EXPANSION_WANTS" ]; then
    EXPANSION_MECHANISM="rpi-resize.service (ConditionFirstBoot, enabled in${EXPANSION_WANTS%% *}) + systemd-growfs-root"
    case "$CMDLINE_TEXT" in
      *" resize"*|*"resize "*) EXPANSION_MECHANISM="cmdline 'resize' + ${EXPANSION_MECHANISM}" ;;
    esac
    return 0
  fi

  # Bookworm and older: an init= hook, or the sysv resize2fs_once script.
  local init_target
  init_target="$(printf '%s\n' "$CMDLINE_TEXT" | tr ' ' '\n' | sed -n 's/^init=//p' | head -1)"
  if [ -n "$init_target" ] && [ -e "${ROOT_MNT}${init_target}" ]; then
    EXPANSION_MECHANISM="cmdline init=${init_target}"
    EXPANSION_UNITS="${init_target} "
    return 0
  fi
  if [ -x "${ROOT_MNT}/etc/init.d/resize2fs_once" ]; then
    EXPANSION_MECHANISM="/etc/init.d/resize2fs_once"
    EXPANSION_UNITS="/etc/init.d/resize2fs_once "
    return 0
  fi

  app_fail \
    "Could not find the upstream first-boot root-expansion mechanism" \
    "A prepared image that cannot expand its root filesystem wastes every SD card larger than the image. The builder refuses to produce one silently. Upstream may have changed the mechanism again.
  cmdline.txt: ${CMDLINE_TEXT}" \
    "Inspect the pinned base image and teach appliance_detect_root_expansion the new mechanism."
}

# A deterministic description of everything the expansion depends on. Taken
# before the build touches the image and again at the end; the two must be
# identical. Comparing a fingerprint rather than a list of checksums means a
# mechanism that gains a file is noticed instead of being silently unguarded.
appliance_expansion_fingerprint() {
  local p
  printf 'cmdline %s\n' "$(sha256sum "$CMDLINE_PATH" | cut -d' ' -f1)"
  # Content, not checksum: this string IS the one-shot marker.
  printf 'first-boot-marker %s\n' \
    "$( [ -f "${ROOT_MNT}/etc/machine-id" ] && tr -d '\n' < "${ROOT_MNT}/etc/machine-id" || echo ABSENT )"
  printf 'dbus-machine-id %s\n' \
    "$( appliance_path_exists "${ROOT_MNT}/var/lib/dbus/machine-id" && echo PRESENT || echo ABSENT )"
  for p in $EXPANSION_UNITS; do
    printf 'unit %s %s\n' "$p" \
      "$( [ -f "${ROOT_MNT}${p}" ] && sha256sum "${ROOT_MNT}${p}" | cut -d' ' -f1 || echo MISSING )"
  done
  for p in $EXPANSION_WANTS; do
    printf 'enabled %s %s\n' "$p" "$( appliance_path_exists "${ROOT_MNT}${p}" && echo yes || echo no )"
  done
  # The Pi initramfs is what acts on the cmdline `resize` token.
  for p in "${BOOT_MNT}"/initramfs*; do
    [ -f "$p" ] || continue
    printf 'initramfs %s %s\n' "$(basename "$p")" "$(sha256sum "$p" | cut -d' ' -f1)"
  done
}

# ══ 55 — upstream state inventory ══════════════════════════════
# Recorded BEFORE the builder changes anything, so "did we cause this?" is
# answerable rather than arguable.
stage_record_upstream_state() {
  app_step "Upstream image state (recorded before any change)"

  # Root expansion mechanism — discovered, not remembered from Bookworm.
  #
  # Raspberry Pi OS Trixie does NOT use Bookworm's
  # init=/usr/lib/raspberrypi-sys-mods/firstboot. It uses:
  #
  #   cmdline.txt `resize`      the Pi initramfs grows the root PARTITION
  #   systemd-growfs-root       grows the root FILESYSTEM into it
  #   rpi-resize.service        ConditionFirstBoot=yes, enabled in
  #                             sysinit.target.wants, pulls in the two above
  #
  # ConditionFirstBoot is true only while /etc/machine-id is uninitialized.
  # That makes machine-id the one-shot marker, and it is why this builder
  # treats a machine-id written by apt inside the chroot as a defect rather
  # than as untidiness: it would silently disable root expansion on every
  # card ever flashed from the image.
  CMDLINE_PATH="${BOOT_MNT}/cmdline.txt"
  [ -f "$CMDLINE_PATH" ] || app_fail "No cmdline.txt on the boot filesystem" \
    "Every Raspberry Pi OS image carries one; without it the kernel command line cannot be checked." ""
  CMDLINE_TEXT="$(tr -d '\n' < "$CMDLINE_PATH")"

  appliance_detect_root_expansion
  app_ok "Root expansion: ${EXPANSION_MECHANISM}"
  app_info "First-boot marker: /etc/machine-id = '${FIRSTBOOT_MARKER}'"

  EXPANSION_FINGERPRINT_BEFORE="$(appliance_expansion_fingerprint)"
  # The exact upstream marker bytes, kept so they can be put back if a
  # package postinst initialises them mid-build.
  MACHINE_ID_BACKUP="${WORK_DIR}/machine-id.upstream"
  if [ -f "${ROOT_MNT}/etc/machine-id" ]; then
    cp -a "${ROOT_MNT}/etc/machine-id" "$MACHINE_ID_BACKUP"
  else
    rm -f "$MACHINE_ID_BACKUP"
  fi

  # User / SSH / network / identity inventory.
  UPSTREAM_USERS="$(awk -F: '$3>=1000 && $3<65534 {print $1":"$3}' "${ROOT_MNT}/etc/passwd" | paste -sd' ' -)"
  [ -n "$UPSTREAM_USERS" ] || UPSTREAM_USERS="none"
  UPSTREAM_SSH_ENABLED="no"
  appliance_path_exists "${ROOT_MNT}/etc/systemd/system/multi-user.target.wants/ssh.service" && UPSTREAM_SSH_ENABLED="yes"
  appliance_path_exists "${ROOT_MNT}/etc/systemd/system/sshd.service" && UPSTREAM_SSH_ENABLED="yes"
  UPSTREAM_SSH_HOSTKEYS="$(appliance_count_matches "${ROOT_MNT}/etc/ssh" -maxdepth 1 -name 'ssh_host_*_key')"
  UPSTREAM_AUTHORIZED_KEYS="$(appliance_count_matches "${ROOT_MNT}/root" "${ROOT_MNT}/home" -name authorized_keys)"
  if [ -f "${ROOT_MNT}/etc/machine-id" ]; then
    UPSTREAM_MACHINE_ID="$(tr -d '\n' < "${ROOT_MNT}/etc/machine-id")"
    [ -n "$UPSTREAM_MACHINE_ID" ] || UPSTREAM_MACHINE_ID="(empty file)"
  else
    UPSTREAM_MACHINE_ID="(absent)"
  fi
  UPSTREAM_NM_PROFILES="$(appliance_count_matches "${ROOT_MNT}/etc/NetworkManager/system-connections" -type f)"
  UPSTREAM_WPA_SUPPLICANT="absent"
  [ -f "${ROOT_MNT}/etc/wpa_supplicant/wpa_supplicant.conf" ] && UPSTREAM_WPA_SUPPLICANT="present"
  UPSTREAM_HOSTNAME="$(tr -d '\n' < "${ROOT_MNT}/etc/hostname" 2>/dev/null || echo '(absent)')"

  app_info "Default users: ${UPSTREAM_USERS}"
  app_info "SSH enabled: ${UPSTREAM_SSH_ENABLED}, host keys: ${UPSTREAM_SSH_HOSTKEYS}, authorized_keys: ${UPSTREAM_AUTHORIZED_KEYS}"
  app_info "machine-id: ${UPSTREAM_MACHINE_ID}, NetworkManager profiles: ${UPSTREAM_NM_PROFILES}, wpa_supplicant: ${UPSTREAM_WPA_SUPPLICANT}"
  app_info "Hostname: ${UPSTREAM_HOSTNAME}"
}

# ══ 60 — ARM64 execution gate ══════════════════════════════════
# The host-substrate half of this gate lives in lib.sh, next to the loop and
# mount infrastructure: dependency acquisition drives the same ARM64 chroot
# and needs the same answer, and a second copy of "may this host emulate
# ARM64" is a second answer waiting to disagree.
#
# There is no fallback here, and that is the point. Before D3.6.2B a handler
# without flag F was met with a warning and a workaround: the builder copied
# the interpreter the handler named into the image and ran the chroot through
# that. Inside the runner container that pathname resolves to the runner's
# OWN qemu-user-static — a different QEMU, of a different version, from a
# different source than the one the host was set up with. So a build could
# silently swap its emulator and report success, which makes "what did this
# image get built through" unanswerable.
#
# One approved substrate or none. Missing F is now a refusal, upstream in
# lib.sh, and nothing is ever staged into the image.
#
# Not `command -v qemu-aarch64-static`. An actual ARM64 binary from inside
# the image, executed through the mechanism the package installation will
# use, before anything is installed.
stage_arm64_gate() {
  app_step "ARM64 execution gate"

  # Verified, same-boot, pinned-identity host state, or this build stops.
  appliance_binfmt_require_verified_host

  # The kernel holds the interpreter open (flag F), so the chroot needs no
  # copy of QEMU and the finished image is left with no builder binary in it
  # at all. Retained as an evidence field because the qualifier asserts on
  # it, and because "no" is a claim worth making explicitly.
  QEMU_COPIED_INTO_IMAGE="no"
  app_ok "binfmt handler '${BINFMT_ENTRY}' verified: flags ${BINFMT_FLAGS}, registered this boot"
  app_dim "  qemu-aarch64 ${BINFMT_QEMU_SHA256}"
  app_dim "  interpreter ${BINFMT_INTERP} (kernel-held under F; no host file, and none needed)"

  # The proof: the image's OWN ARM64 dpkg, run through the chroot. Nothing
  # above substitutes for it — a handler can satisfy every constraint and
  # still not execute.
  local arch
  arch="$(appliance_chroot /usr/bin/dpkg --print-architecture 2>/dev/null || true)"
  [ "$arch" = "${BASE_ARCH}" ] || app_fail \
    "ARM64 execution through the chroot does not work" \
    "Ran 'dpkg --print-architecture' inside the image and got '${arch:-nothing}' instead of '${BASE_ARCH}'. The handler is verified and registered, but not functional, so no package could be installed." \
    "Re-prepare the host and re-run:
      ./scripts/appliance/setup-builder-host.sh --replace-arm64"
  ARM64_EXEC_PROOF="chroot dpkg --print-architecture → ${arch}"
  app_ok "ARM64 userspace executes inside the image (${ARM64_EXEC_PROOF})"
}

# ══ 65 — chroot preparation ════════════════════════════════════
# The minimum needed to install packages, and nothing that leaks host state
# into the image. No host users, no host SSH config, no Docker credentials,
# no NetworkManager profiles.
stage_chroot_prep() {
  app_step "Chroot preparation"
  appliance_mount none "${ROOT_MNT}/proc"    -t proc
  appliance_mount none "${ROOT_MNT}/sys"     -t sysfs
  appliance_mount /dev  "${ROOT_MNT}/dev"    --bind
  appliance_mount none "${ROOT_MNT}/dev/pts" -t devpts

  # NO DNS IS STAGED. Through D3.5 the builder wrote `nameserver 1.1.1.1`
  # into the image so that apt could reach the network, and put the original
  # back on the way out. Since D3.6.1 every package comes from the frozen
  # local repository, so the chroot has no reason to resolve a name — and a
  # chroot that cannot resolve a name cannot quietly fall back to a public
  # mirror.
  #
  # The file is therefore only READ, never replaced: what it was is recorded
  # for the build log, and upstream's own resolv.conf is left exactly as it
  # shipped, symlink and all. There is deliberately no saved copy and no
  # restore path — a restore that never runs is a restore nobody would notice
  # breaking, and getting it wrong would leave a builder's nameserver in a
  # shipped image.
  local rc="${ROOT_MNT}/etc/resolv.conf"
  if [ -L "$rc" ]; then
    RESOLV_ORIGINAL_KIND="symlink -> $(readlink "$rc")"
  elif [ -f "$rc" ]; then
    RESOLV_ORIGINAL_KIND="file"
  else
    RESOLV_ORIGINAL_KIND="absent"
  fi

  # Nothing may be started inside the image. Docker in particular must be
  # installed and enabled for a real boot, never run by the builder.
  cat > "${ROOT_MNT}/usr/sbin/policy-rc.d" <<'POLICY'
#!/bin/sh
# Placed by the NodeGarden appliance image builder; removed when it finishes.
exit 101
POLICY
  chmod +x "${ROOT_MNT}/usr/sbin/policy-rc.d"
  app_ok "proc/sys/dev/pts bound, no DNS staged (resolv.conf left ${RESOLV_ORIGINAL_KIND}), service starts blocked"
}

stage_chroot_teardown() {
  rm -f "${ROOT_MNT}/usr/sbin/policy-rc.d"
  # resolv.conf is deliberately NOT touched here: since D3.6.1 the builder
  # never replaced it, so there is nothing to put back and no window in which
  # a failed restore could leave a builder's nameserver in a shipped image.
  deps_release_mounts
  # No QEMU removal: nothing stages one. The approved substrate is the
  # kernel-held interpreter under flag F, so no emulator ever enters the
  # image and there is none to take back out. See stage_arm64_gate.
  # apt's package cache is builder residue, not appliance content.
  appliance_chroot /usr/bin/apt-get -qq clean >/dev/null 2>&1 || true
  rm -rf "${ROOT_MNT}/var/lib/apt/lists"/*
  CHROOT_TORN_DOWN="yes"
}

appliance_chroot() {
  chroot "$ROOT_MNT" /usr/bin/env -i \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    HOME=/root LC_ALL=C DEBIAN_FRONTEND=noninteractive \
    "$@"
}

# ══ 70 — Trixie compatibility gate ═════════════════════════════
# Everything install.sh --mode=appliance will reach for, checked inside the
# image before a single package is added.
stage_compat_gate() {
  app_step "Raspberry Pi OS ${BASE_DEBIAN_CODENAME} compatibility gate"
  local osr="${ROOT_MNT}/etc/os-release"
  [ -r "$osr" ] || app_fail "The image has no /etc/os-release" "" ""
  IMAGE_OS_ID="$(sed -n 's/^ID=//p' "$osr" | tr -d '"')"
  IMAGE_OS_IDLIKE="$(sed -n 's/^ID_LIKE=//p' "$osr" | tr -d '"')"
  IMAGE_OS_VERSION_ID="$(sed -n 's/^VERSION_ID=//p' "$osr" | tr -d '"')"
  IMAGE_OS_CODENAME="$(sed -n 's/^VERSION_CODENAME=//p' "$osr" | tr -d '"')"
  IMAGE_OS_PRETTY="$(sed -n 's/^PRETTY_NAME=//p' "$osr" | tr -d '"')"

  case " ${IMAGE_OS_ID} ${IMAGE_OS_IDLIKE} " in
    *" debian "*|*" raspbian "*) app_ok "Debian family: ${IMAGE_OS_PRETTY}" ;;
    *) app_fail "The pinned image is not Debian-family (ID=${IMAGE_OS_ID})" \
         "install.sh's package handling and the whole Appliance contract assume a Debian userspace." \
         "STOP and report this before changing anything." ;;
  esac
  [ "$IMAGE_OS_VERSION_ID" = "${BASE_DEBIAN_VERSION}" ] || app_fail \
    "The pinned image is Debian ${IMAGE_OS_VERSION_ID}, not ${BASE_DEBIAN_VERSION}" \
    "The base-image definition and the bytes disagree." \
    "Re-verify the pin in scripts/appliance/base-images/."
  [ "$IMAGE_OS_CODENAME" = "${BASE_DEBIAN_CODENAME}" ] || app_fail \
    "The pinned image is '${IMAGE_OS_CODENAME}', not '${BASE_DEBIAN_CODENAME}'" "" ""
  app_ok "Debian ${IMAGE_OS_VERSION_ID} (${IMAGE_OS_CODENAME})"

  IMAGE_DPKG_ARCH="$(appliance_chroot /usr/bin/dpkg --print-architecture)"
  [ "$IMAGE_DPKG_ARCH" = "${BASE_ARCH}" ] || app_fail \
    "The image reports dpkg architecture '${IMAGE_DPKG_ARCH}', not '${BASE_ARCH}'" "" ""
  app_ok "dpkg architecture: ${IMAGE_DPKG_ARCH}"

  # The tools the shared installer actually uses. A missing one is a real
  # Trixie blocker and a reason to STOP, not to weaken install.sh. D4.1b
  # executes this exact target-owned sysusers binary later through the same
  # chroot, so prove its image path rather than accepting a host-side tool.
  COMPAT_TOOLS=""; local tool missing=()
  if [ -x "${ROOT_MNT}/usr/bin/systemd-sysusers" ]; then
    COMPAT_TOOLS="${COMPAT_TOOLS}systemd-sysusers "
  else
    missing+=("systemd-sysusers")
  fi
  for tool in systemctl hostnamectl useradd getent timeout ip ss apt-get dpkg id chpasswd; do
    if appliance_chroot /bin/sh -c "command -v ${tool}" >/dev/null 2>&1; then
      COMPAT_TOOLS="${COMPAT_TOOLS}${tool} "
    else
      missing+=("$tool")
    fi
  done
  [ -d "${ROOT_MNT}/usr/lib/systemd" ] || missing+=("systemd")
  if [ "${#missing[@]}" -gt 0 ]; then
    app_fail "Raspberry Pi OS ${BASE_DEBIAN_CODENAME} is missing tooling the Appliance contract depends on: ${missing[*]}" \
      "install.sh --mode=appliance uses these directly. This is a genuine base-OS blocker, not something to work around in the installer." \
      "STOP and report it. Do not weaken D3.1 and do not fall back to Bookworm without a decision."
  fi
  app_ok "Installer tooling present: ${COMPAT_TOOLS}"
  IMAGE_SYSTEMD_VERSION="$(appliance_chroot /usr/bin/systemctl --version 2>/dev/null | head -1 || true)"
  app_ok "${IMAGE_SYSTEMD_VERSION:-systemd present}"
}

# ══ 75 — frozen dependency inputs ══════════════════════════════
# Everything the two package stages below install is decided HERE, before a
# single package is unpacked, and none of it involves the network.
#
# The lock is bound to THIS base image. The same transaction against a
# different Raspberry Pi OS release is not the same transaction — its base
# already carries different versions of the packages being upgraded — so a
# lock whose base identity does not match is refused rather than re-resolved.
# "Never silently re-resolve" is the whole point: a build that can quietly
# pick newer packages is a build with no reproducible dependency set.
# The half of the frozen-input contract that needs the image in front of it.
#
# The lock document, its digest and the thirteen objects were verified in
# stage 15, before anything was mutated, and are NOT re-verified here: they
# were admitted, the input manifest says so, and a second verification with a
# second set of variables is a second source of truth waiting to disagree.
#
# What is left is everything that can only be asked of a mounted rootfs — the
# base package state the transaction was resolved against, and the offline
# repository the transaction runs from.
stage_dependency_lock() {
  app_step "Frozen dependency inputs"

  # ── Base binding ─────────────────────────────────────────────
  local want_compressed want_decompressed want_state want_count
  want_compressed="$(deps_lock_field "$DEPS_LOCK_FILE" base.sha256_compressed)"
  want_decompressed="$(deps_lock_field "$DEPS_LOCK_FILE" base.sha256_decompressed)"
  want_state="$(deps_lock_field "$DEPS_LOCK_FILE" base.package_state_sha256)"
  want_count="$(deps_lock_field "$DEPS_LOCK_FILE" base.package_count)"

  [ "$want_compressed" = "$BASE_SHA256" ] || app_fail \
    "The dependency lock does not match this base image" \
    "Lock base:  ${want_compressed}
  This build:  ${BASE_SHA256}
  The frozen transaction was resolved against a different Raspberry Pi OS release, whose packages are at different versions." \
    "Re-acquire the dependencies for this base image:
      scripts/appliance/acquire-appliance-dependencies.sh --target=${TARGET} --refresh"
  [ "$want_decompressed" = "$UPSTREAM_DECOMPRESSED_SHA256" ] || app_fail \
    "The dependency lock does not match this base image" \
    "Lock decompressed:  ${want_decompressed}
  This build:          ${UPSTREAM_DECOMPRESSED_SHA256}" \
    "Re-acquire the dependencies for this base image."
  app_ok "Base binding: compressed and decompressed SHA256 both match the lock"

  # The base's own package state, measured from the image in front of us.
  # The two image hashes already prove the bytes; this proves that what the
  # transaction was resolved AGAINST is what is actually mounted.
  local base_manifest="${WORK_DIR}/base-packages.txt"
  deps_dpkg_manifest appliance_chroot > "$base_manifest"
  BASE_PACKAGE_COUNT="$(wc -l < "$base_manifest")"
  BASE_PACKAGE_STATE_SHA256="$(sha256sum "$base_manifest" | cut -d' ' -f1)"
  [ "$BASE_PACKAGE_STATE_SHA256" = "$want_state" ] || app_fail \
    "dependency lock does not match this base image" \
    "The lock was resolved against a base package state hashing ${want_state} (${want_count} packages); this image's state hashes ${BASE_PACKAGE_STATE_SHA256} (${BASE_PACKAGE_COUNT} packages)." \
    "Re-acquire the dependencies rather than letting the build resolve new ones."
  app_ok "Base package state: ${BASE_PACKAGE_COUNT} packages, ${BASE_PACKAGE_STATE_SHA256}"

  # ── Local offline repository ─────────────────────────────────
  # Materialized from objects stage 15 already re-hashed against the lock.
  DEPS_REPO_HOST="${WORK_DIR}/deps-repo"
  deps_materialize_repo "$DEPS_LOCK_FILE" "$DEPS_OBJECT_DIR" "$DEPS_REPO_HOST"
  DEPS_REPO_MNT="${ROOT_MNT}${DEPS_LOCAL_REPO_PATH}"
  appliance_mount "$DEPS_REPO_HOST" "$DEPS_REPO_MNT" --bind -o ro
  DEPS_REPO_MOUNTED="yes"

  # APT is pointed at this repository through options, for the duration of
  # two commands. The image's own /etc/apt is never edited: nothing has to be
  # restored afterwards, so nothing can be left behind if the build dies.
  DEPS_APT_ETC="${WORK_DIR}/apt-etc"
  rm -rf "$DEPS_APT_ETC"; mkdir -p "${DEPS_APT_ETC}/sources.list.d"
  cat > "${DEPS_APT_ETC}/sources.list.d/nodegarden-frozen.list" <<EOF
# The ONLY package source this build has. Generated from the dependency lock.
# trusted=yes because the trust decision was made at acquisition time against
# signed upstream metadata, and every object here was re-hashed against the
# lock minutes ago. There is no network to authenticate to.
deb [trusted=yes] file://${DEPS_LOCAL_REPO_PATH} ./
EOF
  appliance_mount "$DEPS_APT_ETC" "${ROOT_MNT}/run/nodegarden-apt" --bind -o ro
  DEPS_APT_ETC_MOUNTED="yes"

  # APT will not create its own state directories. These live under /run so
  # that whatever survives a crashed build is on a tmpfs the appliance clears
  # at boot, and so the image's real /var/lib/apt/lists is never written to.
  mkdir -p "${ROOT_MNT}/run/nodegarden-apt-lists/partial"

  appliance_chroot_offline /usr/bin/apt-get "${DEPS_APT_OPTS[@]}" -qq update >/dev/null \
    || app_fail "Could not index the frozen local package repository" "" ""
  app_ok "Local repository indexed offline at ${DEPS_LOCAL_REPO_PATH} (${DEPS_OBJECT_COUNT} packages, no network)"
}

# APT, told to look only at the frozen repository. Dir::Etc::* replaces the
# image's sources for these commands only; Dir::State::Lists keeps the
# generated index out of the image entirely.
DEPS_APT_OPTS=(
  -o Dir::Etc::SourceList=/dev/null
  -o Dir::Etc::SourceParts=/run/nodegarden-apt/sources.list.d
  -o Dir::State::Lists=/run/nodegarden-apt-lists
  -o Acquire::Retries=0
  -o APT::Get::AllowUnauthenticated=false
)

# Every package operation runs in a network namespace with no interface but
# loopback. This is the positive proof: not "we did not observe a download",
# but "a download was not possible". It applies to BUILD TIME only — the
# finished image's own networking is untouched.
appliance_chroot_offline() {
  unshare --net -- chroot "$ROOT_MNT" /usr/bin/env -i \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    HOME=/root LC_ALL=C DEBIAN_FRONTEND=noninteractive \
    "$@"
}

deps_release_mounts() {
  if [ "${DEPS_APT_ETC_MOUNTED:-no}" = "yes" ]; then
    appliance_unmount "${ROOT_MNT}/run/nodegarden-apt"
    appliance_untrack_mount "${ROOT_MNT}/run/nodegarden-apt"
    rmdir "${ROOT_MNT}/run/nodegarden-apt" 2>/dev/null || true
    DEPS_APT_ETC_MOUNTED="no"
  fi
  if [ "${DEPS_REPO_MOUNTED:-no}" = "yes" ]; then
    appliance_unmount "$DEPS_REPO_MNT"
    appliance_untrack_mount "$DEPS_REPO_MNT"
    rmdir "$DEPS_REPO_MNT" 2>/dev/null || true
    DEPS_REPO_MOUNTED="no"
  fi
  rm -rf "${ROOT_MNT}/run/nodegarden-apt-lists"
}

# ══ 80 — Docker runtime ════════════════════════════════════════
# The smallest set that makes `docker` and `docker compose` work. Buildx is
# deliberately absent: the release factory needs it, an appliance does not.
#
# Installed from the frozen local repository, at the exact versions the lock
# names, with no network namespace to reach a repository through. D3.5 fetched
# Docker's signing key live inside the image on every build and resolved
# against download.docker.com; both are gone.
stage_install_docker() {
  app_step "Docker Engine + Compose v2"

  appliance_fault package-install || app_fail \
    "Package installation failed inside the mounted image (fault injection)" \
    "This is the qualification path for a failed apt install: the build must abort with the image still safely torn down and no output artifact produced." \
    "Unset NG_APPLIANCE_FAULT."

  app_info "Installing ${DEPS_REQUEST_PACKAGES[docker]}"
  deps_install_stage docker

  DOCKER_VERSION="$(appliance_chroot /usr/bin/docker --version 2>/dev/null || true)"
  COMPOSE_VERSION="$(appliance_chroot /usr/bin/docker compose version 2>/dev/null || true)"
  [ -n "$DOCKER_VERSION" ] || app_fail "docker --version produced nothing inside the image" "" ""
  [ -n "$COMPOSE_VERSION" ] || app_fail \
    "docker compose version produced nothing inside the image" \
    "install.sh treats Docker-without-Compose-v2 as a broken appliance image, by name." \
    "Check that docker-compose-plugin installed for ${IMAGE_DPKG_ARCH}."
  app_ok "$DOCKER_VERSION"
  app_ok "$COMPOSE_VERSION"

  # Enabled for a normal boot; never started here.
  appliance_chroot /usr/bin/systemctl enable docker.service containerd.service >/dev/null 2>&1 || true
  DOCKER_ENABLED="no"; CONTAINERD_ENABLED="no"
  appliance_path_exists "${ROOT_MNT}/etc/systemd/system/multi-user.target.wants/docker.service" && DOCKER_ENABLED="yes"
  appliance_path_exists "${ROOT_MNT}/etc/systemd/system/multi-user.target.wants/containerd.service" && CONTAINERD_ENABLED="yes"
  [ "$DOCKER_ENABLED" = "yes" ] || app_fail \
    "docker.service is installed but not enabled for boot" \
    "A first boot would come up without a Docker daemon and install.sh would stop at 'the Docker daemon is not responding'." \
    "This is a builder bug — report it."
  app_ok "docker.service enabled for boot (containerd.service: ${CONTAINERD_ENABLED})"
}

# One request stage, installed offline at exactly the locked versions.
#
# Every package is named as name=version. APT is therefore not choosing a
# version at all: it is being told one, and the only repository it can see
# holds exactly that one. A lock/repository disagreement fails here rather
# than producing an image nobody asked for.
deps_install_stage() {
  local stage="$1"
  # Declared separately on purpose: bash expands every word of a `local`
  # command before it creates any of them, so `local a="$1" b="$a"` reads an
  # unset `a` — and under `set -u` that is a build that dies with an
  # unbound-variable message instead of installing anything.
  local name version log pinned=()
  log="${WORK_DIR}/apt-${stage}.log"
  for name in ${DEPS_REQUEST_PACKAGES[$stage]}; do
    version="$(deps_locked_version "$DEPS_LOCK_FILE" "$name")"
    if [ -n "$version" ]; then
      pinned+=("${name}=${version}")
    else
      # Already at the locked version in the base image; requested anyway so
      # the transaction still states its requirement rather than assuming it.
      pinned+=("$name")
    fi
  done
  appliance_chroot_offline /usr/bin/apt-get "${DEPS_APT_OPTS[@]}" \
      install -y --no-install-recommends "${pinned[@]}" > "$log" 2>&1 || {
    sed 's/^/    /' "$log" >&2
    app_fail \
      "Could not install the frozen ${stage} packages inside the image" \
      "The transaction ran with no network namespace and only the frozen local repository, so this is a lock problem, not a connectivity problem." \
      "Re-acquire the dependencies:
      scripts/appliance/acquire-appliance-dependencies.sh --target=${TARGET}"
  }
}

# ══ 85 — Appliance host prerequisites ══════════════════════════
# PACKAGES ONLY. Every line of CONFIGURATION here belongs to
# install.sh --mode=appliance and is deliberately absent.
stage_install_host_prereqs() {
  app_step "Appliance host prerequisites"
  app_info "Installing ${DEPS_REQUEST_PACKAGES[host-prereqs]}"
  deps_install_stage host-prereqs

  local pkg
  for pkg in avahi-daemon avahi-utils chrony; do
    appliance_chroot /usr/bin/dpkg -s "$pkg" >/dev/null 2>&1 || app_fail \
      "${pkg} is not installed after apt reported success" "" ""
  done
  [ -x "${ROOT_MNT}/usr/bin/avahi-resolve-host-name" ] || app_fail \
    "avahi-resolve-host-name is missing from the image" \
    "It is the tool the appliance mDNS gate is guarded on. Without it that gate can only pass by being absent — the exact defect D3.1 fixed." \
    "Check that avahi-utils installed."
  [ -x "${ROOT_MNT}/usr/sbin/chronyd" ] || app_fail "chronyd is missing from the image" "" ""
  app_ok "avahi-daemon, avahi-utils (avahi-resolve-host-name), chrony (chronyd) installed"

  # What the packages did to the time stack on their own is recorded, not
  # arranged: D3.2 must not disable timesyncd on NodeGarden's behalf.
  TIMESYNCD_STATE="$(appliance_chroot /usr/bin/systemctl is-enabled systemd-timesyncd 2>&1 || true)"
  app_info "systemd-timesyncd after installing chrony: ${TIMESYNCD_STATE}"
}

# ══ 87 — final package state ═══════════════════════════════════
# R3 output evidence, checked against the lock's frozen expectation. Not "did
# apt report success" — what is actually installed, package by package,
# compared to what the transaction was supposed to produce.
stage_verify_final_packages() {
  app_step "Final package state"
  deps_release_mounts

  FINAL_MANIFEST="${WORK_DIR}/final-packages.txt"
  deps_dpkg_manifest appliance_chroot > "$FINAL_MANIFEST"
  FINAL_PACKAGE_COUNT="$(wc -l < "$FINAL_MANIFEST")"
  FINAL_PACKAGE_STATE_SHA256="$(sha256sum "$FINAL_MANIFEST" | cut -d' ' -f1)"

  local expected_file expected_hash
  expected_file="$(deps_final_manifest_path "$APPLIANCE_DIR" "$TARGET")"
  expected_hash="$(deps_lock_field "$DEPS_LOCK_FILE" final_state.package_state_sha256)"

  if [ "$FINAL_PACKAGE_STATE_SHA256" != "$expected_hash" ]; then
    local diff
    diff="$(python3 "$(deps_inputs_py "$APPLIANCE_DIR")" compare \
      "$expected_file" "$FINAL_MANIFEST" 2>&1 || true)"
    app_fail \
      "The installed package state is not the one the dependency lock froze" \
      "Expected ${expected_hash}
  Installed ${FINAL_PACKAGE_STATE_SHA256}

  ${diff}" \
      "Every difference above is a package this build installed, upgraded or
  removed that the frozen transaction did not account for. Re-acquire the
  dependencies deliberately rather than accepting the drift."
  fi
  app_ok "${FINAL_PACKAGE_COUNT} packages installed, exactly as frozen"
  app_ok "Package-manifest SHA256: ${FINAL_PACKAGE_STATE_SHA256}"
}

# ══ 88 — preserve the upstream first-boot state ════════════════
# Installing packages inside a chroot runs postinst scripts, and systemd's
# and dbus's initialise /etc/machine-id. On Raspberry Pi OS Trixie that is
# not untidiness: rpi-resize.service is gated on ConditionFirstBoot=yes,
# which is true only while machine-id reads "uninitialized". A build that
# leaves a real machine-id behind produces an image that never expands its
# root filesystem — on every card ever flashed from it, silently.
#
# This restores the upstream marker. It is not the D3.5 hygiene pass; it is
# Phase 9's "do not consume the one-shot marker", made good.
stage_preserve_first_boot() {
  app_step "Upstream first-boot state"
  local current="(absent)"
  [ -f "${ROOT_MNT}/etc/machine-id" ] && current="$(tr -d '\n' < "${ROOT_MNT}/etc/machine-id")"

  FIRSTBOOT_MARKER_RESTORED="no"
  if [ "$current" != "$FIRSTBOOT_MARKER" ]; then
    if [ -f "$MACHINE_ID_BACKUP" ]; then
      cp -a "$MACHINE_ID_BACKUP" "${ROOT_MNT}/etc/machine-id"
    else
      rm -f "${ROOT_MNT}/etc/machine-id"
    fi
    FIRSTBOOT_MARKER_RESTORED="yes"
    app_warn "Package installation initialised /etc/machine-id ('${current}') — upstream marker restored"
  else
    app_ok "First-boot marker untouched by the build ('${FIRSTBOOT_MARKER}')"
  fi

  # dbus keeps its own copy, and its presence is equally a "this machine has
  # booted" claim. Removed only if the build is what created it.
  if appliance_path_exists "${ROOT_MNT}/var/lib/dbus/machine-id" \
     && ! grep -q '^dbus-machine-id PRESENT$' <<< "$EXPANSION_FINGERPRINT_BEFORE"; then
    rm -f "${ROOT_MNT}/var/lib/dbus/machine-id"
    app_warn "Removed /var/lib/dbus/machine-id created during the build"
  fi
}

# ══ 89 — embedded product payload (D3.3, optional) ═════════════
# The one stage that puts NodeGarden content on the image — and it still does
# not install NodeGarden. It copies an already-verified directory and nothing
# else: no registry is contacted, no archive is opened, no Docker daemon is
# started, and no per-device state is created. If this stage ever needs a
# credential, the acquisition/staging split has been broken.
#
# The payload is an INPUT that D3.4 consumes on first boot, not a part of an
# installation. That is why it lives under /usr/lib, owned by the OS, and not
# under /opt/nodegarden, which belongs to the instance install.sh creates and
# which stage 90 still requires to be absent.
stage_stage_payload() {
  [ -n "${PAYLOAD_SRC:-}" ] || { PAYLOAD_STAGED="no"; return 0; }
  app_step "Embedded product payload"

  local dest="${ROOT_MNT}${PAYLOAD_IMAGE_ROOT}"
  appliance_path_exists "$dest" && app_fail \
    "The image already contains ${PAYLOAD_IMAGE_ROOT}" \
    "The builder stages a payload into a clean upstream image; it does not merge into one that already carries product content." \
    "This is a builder bug — report it."

  # Room to land, decided before a single byte is written. Running the root
  # filesystem out of space halfway through a 385 MB copy would leave a
  # truncated archive that hashes wrong — discoverable, but only after a
  # thirteen-minute build.
  local free_now need
  read -r _ _ free_now < <(df -B1 --output=size,used,avail "$ROOT_MNT" | awk 'NR==2{print $1, $2, $3}')
  need=$(( PAYLOAD_SRC_BYTES + PAYLOAD_LOAD_BYTES ))
  [ "$free_now" -ge "$need" ] || app_fail \
    "Not enough room in the image root filesystem for the payload" \
    "Free: $(appliance_human "$free_now")
  Payload: $(appliance_human "$PAYLOAD_SRC_BYTES"), plus $(appliance_human "$PAYLOAD_LOAD_BYTES") that D3.4 needs to load it.
  An image that cannot hold what it must load on first boot is not a payload-bearing image." \
    "Raise the target:
      ${SCRIPT_PATH} --payload=... --target-free-mb=$(( (need / 1024 / 1024) + 768 ))"

  app_info "Copying $(appliance_human "$PAYLOAD_SRC_BYTES") from ${PAYLOAD_SRC}"
  mkdir -p "$(dirname "$dest")"
  cp -a "${PAYLOAD_SRC}/." "$dest/" || app_fail \
    "Could not copy the payload into the image" "" ""

  # ── Deliberate ownership ─────────────────────────────────────
  # root:root, and writable by nobody else. The `pi` account is dormant in a
  # D3.2 image but it exists, and a payload a non-root user can edit is a
  # payload whose hashes prove nothing about what first boot will load.
  # Executability is preserved rather than reset: install.sh and
  # nodegarden-report are executable in the bundle by the release manifest's
  # own decision, and this stage does not get to overrule it.
  chown -R 0:0 "$dest"
  find "$dest" -type d -exec chmod 755 {} +
  find "$dest" -type f -perm -u+x -exec chmod 755 {} +
  find "$dest" -type f ! -perm -u+x -exec chmod 644 {} +
  chmod 755 "$(dirname "$dest")"

  # ── Verified again, in place ─────────────────────────────────
  # The source directory was verified before the build started. This checks
  # the bytes that actually landed: a copy is a place where things go wrong,
  # and "we verified the original" is not a statement about the image.
  local sums="${dest}/${PAYLOAD_SUMS_NAME}"
  [ -f "$sums" ] || app_fail "The staged payload has no ${PAYLOAD_SUMS_NAME}" "" ""
  ( cd "$dest" && sha256sum --quiet -c "$PAYLOAD_SUMS_NAME" ) >/dev/null 2>&1 || app_fail \
    "The payload does not match its own hashes after being copied into the image" \
    "$( cd "$dest" && sha256sum --quiet -c "$PAYLOAD_SUMS_NAME" 2>&1 | head -5 )" \
    "Re-run the build. If it persists, the workspace filesystem is suspect."

  PAYLOAD_FILE_COUNT="$(appliance_count_matches "$dest" -type f)"
  PAYLOAD_STAGED_BYTES="$(du -sB1 "$dest" | cut -f1)"
  PAYLOAD_WORLD_WRITABLE="$(appliance_count_matches "$dest" -perm -o+w)"
  PAYLOAD_NON_ROOT="$(appliance_count_matches "$dest" ! -user 0)"
  [ "$PAYLOAD_WORLD_WRITABLE" -eq 0 ] || app_fail \
    "${PAYLOAD_WORLD_WRITABLE} staged payload path(s) are world-writable" "" ""
  [ "$PAYLOAD_NON_ROOT" -eq 0 ] || app_fail \
    "${PAYLOAD_NON_ROOT} staged payload path(s) are not owned by root" "" ""

  PAYLOAD_STAGED="yes"
  app_ok "Payload staged at ${PAYLOAD_IMAGE_ROOT} (${PAYLOAD_FILE_COUNT} files, $(appliance_human "$PAYLOAD_STAGED_BYTES"))"
  app_ok "Every staged file matches its recorded hash"
  app_ok "root:root, nothing writable by the dormant 'pi' account"
  app_dim "Archives are EMBEDDED, not loaded. Docker has not run; D3.4 loads them."

  read -r _ _ ROOT_FS_FREE_AFTER_PAYLOAD < <(df -B1 --output=size,used,avail "$ROOT_MNT" | awk 'NR==2{print $1, $2, $3}')
  app_info "Root filesystem free after staging: $(appliance_human "$ROOT_FS_FREE_AFTER_PAYLOAD")"
  [ "$ROOT_FS_FREE_AFTER_PAYLOAD" -ge "$PAYLOAD_LOAD_BYTES" ] || app_fail \
    "The image has less free space than D3.4 needs to load the payload" \
    "Free after staging: $(appliance_human "$ROOT_FS_FREE_AFTER_PAYLOAD")
  Measured load cost:  $(appliance_human "$PAYLOAD_LOAD_BYTES")
  First boot expands the root filesystem to fill the card, but the shipped image is sized so that a load would fit even if it did not." \
    "Re-run with a larger --target-free-mb."
  app_ok "Free space covers the measured $(appliance_human "$PAYLOAD_LOAD_BYTES") load, before first-boot expansion"
}

# ══ 89.5 — Appliance first boot (D3.4, optional) ═══════════════
# Static policy and executables only. This stage must not start systemd,
# Docker, the convergence worker, or the shared installer. Per-device state
# remains absent until a real boot.
#
# D4.1b adds the read-only bootstrap status service, the accepted D4.0 status
# reader it consumes, and the early identity unit — installed and enabled,
# never run. The hostname is NOT set here: the sealed image keeps upstream's,
# and nodegarden-appliance-identity.service sets it on the device at runtime.
#
# D4.3.1 adds the local retry-convergence helper and its dedicated oneshot
# unit — installed, never enabled and never run: the unit has no [Install]
# section and gets no wants-link, so it runs only when explicitly started.
#
# D4.4.2.1 adds the retry bridge: an unprivileged, enabled service on 8091
# with its own static sysusers account, and one polkit rule that lets that
# account start the D4.3.1 unit and nothing else. The helper, its unit and
# its directory are installed exactly as before.
stage_install_firstboot() {
  FIRSTBOOT_INSTALLED="no"
  [ "${FIRSTBOOT:-0}" -eq 1 ] || return 0
  [ "${PAYLOAD_STAGED:-no}" = "yes" ] || app_fail \
    "First-boot machinery requires a staged payload" "" ""

  app_step "Appliance first-boot policy"
  local source_root="${APPLIANCE_DIR}/firstboot"
  local runtime_root="${ROOT_MNT}/usr/lib/nodegarden-appliance/runtime"
  local unit_root="${ROOT_MNT}/usr/lib/systemd/system"
  local etc_units="${ROOT_MNT}/etc/systemd/system"
  local unit
  local -a cloud_units=(
    cloud-init.target cloud-config.target
    cloud-init-main.service cloud-init-local.service cloud-init-network.service
    cloud-config.service cloud-final.service
    cloud-init-hotplugd.service cloud-init-hotplugd.socket
  )

  for unit in nodegarden-appliance-converge nodegarden-appliance-converge.service \
              nodegarden-appliance-converge.timer; do
    [ -r "${source_root}/${unit}" ] || app_fail "Missing first-boot asset: ${unit}" "" ""
  done

  # D4.1b inputs plus D4.2's convergence-owned D4.0 writer, all checked before
  # the image is touched. The writer is a library, never a service or timer.
  local bootstrap_source="${APPLIANCE_DIR}/bootstrap"
  local sysusers_source="${bootstrap_source}/nodegarden-appliance-bootstrap.sysusers"
  local sysusers_image_path="/usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf"
  local sysusers_target="${ROOT_MNT}/usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf"
  local status_source="${APPLIANCE_DIR}/status/status.py"
  local status_writer_source="${APPLIANCE_DIR}/status/lib.sh"
  local library_root="${ROOT_MNT}/usr/lib/nodegarden-appliance"
  local multi_user_wants="${etc_units}/multi-user.target.wants"
  local -a bootstrap_units=(
    nodegarden-appliance-identity.service
    nodegarden-appliance-bootstrap.service
  )
  for unit in service.py evidence.py network.py retry_action.py growth.css "${bootstrap_units[@]}"; do
    [ -f "${bootstrap_source}/${unit}" ] && [ -r "${bootstrap_source}/${unit}" ] \
      || app_fail "Missing bootstrap asset: bootstrap/${unit}" "" ""
  done
  local recovery_source="${APPLIANCE_DIR}/recovery"
  local retry_unit=nodegarden-appliance-retry-convergence.service
  for unit in retry_convergence.py "$retry_unit"; do
    [ -f "${recovery_source}/${unit}" ] && [ -r "${recovery_source}/${unit}" ] \
      || app_fail "Missing recovery asset: recovery/${unit}" "" ""
  done
  local bridge_unit=nodegarden-appliance-retry-bridge.service
  local bridge_sysusers_source="${recovery_source}/nodegarden-appliance-retry-bridge.sysusers"
  local bridge_sysusers_image_path="/usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf"
  local bridge_sysusers_target="${ROOT_MNT}/usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf"
  local bridge_rule=60-nodegarden-appliance-retry-bridge.rules
  local polkit_rules="${ROOT_MNT}/usr/share/polkit-1/rules.d"
  for unit in retry_bridge.py "$bridge_unit" nodegarden-appliance-retry-bridge.sysusers "$bridge_rule"; do
    [ -f "${recovery_source}/${unit}" ] && [ -r "${recovery_source}/${unit}" ] \
      || app_fail "Missing recovery asset: recovery/${unit}" "" ""
  done
  [ -f "$sysusers_source" ] && [ -r "$sysusers_source" ] || app_fail \
    "Missing bootstrap asset: bootstrap/nodegarden-appliance-bootstrap.sysusers" "" ""
  [ -f "$status_source" ] && [ -r "$status_source" ] || app_fail \
    "Missing D4.0 status reader: status/status.py" \
    "The bootstrap service resolves appliance state only through the accepted D4.0 read-model. Without it the image would carry a status page that can never read a record." ""
  [ -f "$status_writer_source" ] && [ -r "$status_writer_source" ] || app_fail \
    "Missing D4.0 status writer: status/lib.sh" \
    "D4.2 convergence cannot publish lifecycle state without the canonical validated writer." ""
  for unit in "${bootstrap_units[@]}"; do
    [ ! -e "${multi_user_wants}/${unit}" ] && [ ! -L "${multi_user_wants}/${unit}" ] \
      || app_fail "A local ${unit} enablement already exists" "" ""
  done
  [ ! -e "$sysusers_target" ] && [ ! -L "$sysusers_target" ] || app_fail \
    "A bootstrap sysusers configuration already exists" "${sysusers_target#${ROOT_MNT}}" ""
  ! grep -q '^nodegarden-bootstrap:' "${ROOT_MNT}/etc/passwd" 2>/dev/null || app_fail \
    "The nodegarden-bootstrap account already exists" "/etc/passwd must come from the unmodified base image." ""
  ! grep -q '^nodegarden-bootstrap:' "${ROOT_MNT}/etc/group" 2>/dev/null || app_fail \
    "The nodegarden-bootstrap group already exists" "/etc/group must come from the unmodified base image." ""
  [ ! -e "${multi_user_wants}/${bridge_unit}" ] && [ ! -L "${multi_user_wants}/${bridge_unit}" ] \
    || app_fail "A local ${bridge_unit} enablement already exists" "" ""
  [ ! -e "$bridge_sysusers_target" ] && [ ! -L "$bridge_sysusers_target" ] || app_fail \
    "A retry bridge sysusers configuration already exists" "${bridge_sysusers_target#${ROOT_MNT}}" ""
  ! grep -q '^nodegarden-retry-bridge:' "${ROOT_MNT}/etc/passwd" 2>/dev/null || app_fail \
    "The nodegarden-retry-bridge account already exists" "/etc/passwd must come from the unmodified base image." ""
  ! grep -q '^nodegarden-retry-bridge:' "${ROOT_MNT}/etc/group" 2>/dev/null || app_fail \
    "The nodegarden-retry-bridge group already exists" "/etc/group must come from the unmodified base image." ""
  # polkitd's vendor rules directory. Used as the package left it -- its owner
  # and mode are polkitd's -- and never replaced by a link or a file.
  [ ! -L "$polkit_rules" ] && { [ ! -e "$polkit_rules" ] || [ -d "$polkit_rules" ]; } || app_fail \
    "The polkit rules directory is not a directory" "${polkit_rules#${ROOT_MNT}}" ""
  [ ! -e "${polkit_rules}/${bridge_rule}" ] && [ ! -L "${polkit_rules}/${bridge_rule}" ] || app_fail \
    "A retry bridge polkit rule already exists" "${polkit_rules#${ROOT_MNT}}/${bridge_rule}" ""
  # D4.5.2a-3: the Wi-Fi owner, the canonical v1 codec it imports, and its
  # two units. Enabled for NetworkManager.service (and the importer for
  # multi-user.target too). NetworkManager's start gate is a vendor drop-in
  # (§16.2 S7). No state, profile or artifact is created here.
  # D4.5.2 RF hardening (§16.2.4): systemd-rfkill.service's vendor drop-in
  # runs the Wi-Fi owner as its ExecStartPre; there is no unit of its own.
  local wifi_source="${APPLIANCE_DIR}/wifi"
  local codec_source="${APPLIANCE_DIR}/provisioning/wifi_provision.py"
  local nm_wants="${etc_units}/NetworkManager.service.wants"
  local nm_dropins="${unit_root}/NetworkManager.service.d"
  local nm_gate=nodegarden-wifi-gate.conf
  local rfkill_dropins="${unit_root}/systemd-rfkill.service.d"
  local rfkill_saved_dropin=nodegarden-wifi-rfkill-saved.conf
  local -a wifi_units=(nodegarden-wifi-import.service nodegarden-wifi-radio.service)
  for unit in wifi_owner.py "${wifi_units[@]}" "$nm_gate" "$rfkill_saved_dropin"; do
    [ -f "${wifi_source}/${unit}" ] && [ -r "${wifi_source}/${unit}" ] \
      || app_fail "Missing Wi-Fi owner asset: wifi/${unit}" "" ""
  done
  [ -f "$codec_source" ] && [ -r "$codec_source" ] || app_fail \
    "Missing Wi-Fi provisioning codec: provisioning/wifi_provision.py" "" ""
  # D4.5.2a-4 (§19.3): the boot-FAT capability marker, written only into
  # images that carry this importer. Byte-identical in every such image: it
  # names a capability, never a device, card or build.
  local boot_marker_source="${APPLIANCE_DIR}/provisioning/nodegarden-boot.id"
  local boot_marker="${BOOT_MNT:-}/nodegarden-boot.id"
  [ -f "$boot_marker_source" ] && [ -r "$boot_marker_source" ] || app_fail \
    "Missing boot-FAT capability marker: provisioning/nodegarden-boot.id" "" ""
  [ -n "${BOOT_MNT:-}" ] && [ -d "$BOOT_MNT" ] && [ ! -L "$BOOT_MNT" ] || app_fail \
    "The boot FAT is not mounted" "" ""
  [ ! -e "$boot_marker" ] && [ ! -L "$boot_marker" ] || app_fail \
    "A boot-FAT capability marker already exists on the base image's FAT" \
    "${boot_marker#${ROOT_MNT}}" ""
  # The directory the importer commits the NodeGarden keyfile into comes from
  # the base image's NetworkManager; it is made root-only below, never replaced.
  local nm_connections="${ROOT_MNT}/etc/NetworkManager/system-connections"
  [ -d "$nm_connections" ] && [ ! -L "$nm_connections" ] || app_fail \
    "NetworkManager's system-connections directory is missing or not a real directory" \
    "${nm_connections#${ROOT_MNT}}" ""
  for unit in "${wifi_units[@]}"; do
    [ ! -e "${nm_wants}/${unit}" ] && [ ! -L "${nm_wants}/${unit}" ] \
      && [ ! -e "${multi_user_wants}/${unit}" ] && [ ! -L "${multi_user_wants}/${unit}" ] \
      || app_fail "A local ${unit} enablement already exists" "" ""
  done
  [ ! -e "${nm_dropins}/${nm_gate}" ] && [ ! -L "${nm_dropins}/${nm_gate}" ] || app_fail \
    "A NetworkManager ${nm_gate} drop-in already exists" "${nm_dropins#${ROOT_MNT}}/${nm_gate}" ""
  [ ! -e "${rfkill_dropins}/${rfkill_saved_dropin}" ] && [ ! -L "${rfkill_dropins}/${rfkill_saved_dropin}" ] \
    || app_fail "A systemd-rfkill ${rfkill_saved_dropin} drop-in already exists" \
         "${rfkill_dropins#${ROOT_MNT}}/${rfkill_saved_dropin}" ""

  mkdir -p "$runtime_root" "$unit_root" "$etc_units/timers.target.wants" \
           "${ROOT_MNT}/etc/cloud"
  install -o 0 -g 0 -m 0755 "${source_root}/nodegarden-appliance-converge" \
    "${runtime_root}/nodegarden-appliance-converge"
  install -o 0 -g 0 -m 0755 "${APPLIANCE_DIR}/payload/verify-payload.sh" \
    "${runtime_root}/verify-payload.sh"
  install -o 0 -g 0 -m 0644 "${APPLIANCE_DIR}/payload/lib.sh" "${runtime_root}/lib.sh"
  # The pins the embedded payload was verified against (Closed Alpha Factory:
  # the exact-commit candidate's own pins), so first-boot convergence on the
  # device re-verifies the same image graph the build and qualifier checked.
  install -o 0 -g 0 -m 0644 "$(appliance_payload_image_pins)" "${runtime_root}/images.pin"
  install -o 0 -g 0 -m 0644 "${source_root}/nodegarden-appliance-converge.service" \
    "${unit_root}/nodegarden-appliance-converge.service"
  install -o 0 -g 0 -m 0644 "${source_root}/nodegarden-appliance-converge.timer" \
    "${unit_root}/nodegarden-appliance-converge.timer"
  ln -s /usr/lib/systemd/system/nodegarden-appliance-converge.timer \
    "${etc_units}/timers.target.wants/nodegarden-appliance-converge.timer"

  # The bootstrap surface (D4.1b). The image's /usr/bin/python3 runs the
  # service, which embeds the local growth artwork in the first response.
  # A fixed wants-link enables the unit without a live systemd manager.
  install -d -o 0 -g 0 -m 0755 "${library_root}/bootstrap" "${library_root}/status"
  install -o 0 -g 0 -m 0644 "${bootstrap_source}/service.py" "${library_root}/bootstrap/service.py"
  install -o 0 -g 0 -m 0644 "${bootstrap_source}/evidence.py" "${library_root}/bootstrap/evidence.py"
  install -o 0 -g 0 -m 0644 "${bootstrap_source}/network.py" "${library_root}/bootstrap/network.py"
  install -o 0 -g 0 -m 0644 "${bootstrap_source}/retry_action.py" "${library_root}/bootstrap/retry_action.py"
  install -o 0 -g 0 -m 0644 "${bootstrap_source}/growth.css" "${library_root}/bootstrap/growth.css"
  install -o 0 -g 0 -m 0644 "$status_source" "${library_root}/status/status.py"
  install -o 0 -g 0 -m 0644 "$status_writer_source" "${library_root}/status/lib.sh"
  install -d -o 0 -g 0 -m 0755 "${ROOT_MNT}/usr/lib/sysusers.d"
  install -o 0 -g 0 -m 0644 "$sysusers_source" "$sysusers_target"

  # The D4.3.1 local retry-convergence control plane. A source module run by
  # the image's /usr/bin/python3 like the bootstrap service, beside the D4.0
  # reader it loads, and its static unit. Deliberately no enablement link.
  install -d -o 0 -g 0 -m 0755 "${library_root}/recovery"
  install -o 0 -g 0 -m 0644 "${recovery_source}/retry_convergence.py" \
    "${library_root}/recovery/retry_convergence.py"
  install -o 0 -g 0 -m 0644 "${recovery_source}/${retry_unit}" "${unit_root}/${retry_unit}"

  # The D4.4.2.1 retry bridge. Its own directory, so the qualified helper's
  # directory keeps exactly the helper; its own static account; and its one
  # polkit rule, into polkitd's vendor directory without touching that
  # directory's owner or mode.
  install -d -o 0 -g 0 -m 0755 "${library_root}/bridge"
  install -o 0 -g 0 -m 0644 "${recovery_source}/retry_bridge.py" "${library_root}/bridge/retry_bridge.py"
  install -o 0 -g 0 -m 0644 "$bridge_sysusers_source" "$bridge_sysusers_target"
  [ -d "$polkit_rules" ] || install -d -o 0 -g 0 -m 0755 "$polkit_rules"
  install -o 0 -g 0 -m 0644 "${recovery_source}/${bridge_rule}" "${polkit_rules}/${bridge_rule}"

  local shadow_mode gshadow_mode
  # A real Debian image already has these databases. Preserve their modes;
  # skeletal qualification roots get a secure owner-only mode if sysusers
  # must create the files as part of modeling the same account transaction.
  shadow_mode="$(stat -c %a "${ROOT_MNT}/etc/shadow" 2>/dev/null || true)"
  gshadow_mode="$(stat -c %a "${ROOT_MNT}/etc/gshadow" 2>/dev/null || true)"

  # Bake the dedicated identity into the target root now, using the target
  # OS's own sysusers implementation through the established appliance
  # chroot. The one explicit image-relative positional path is load-bearing:
  # omitting it would process every applicable sysusers.d entry in the image.
  appliance_chroot /usr/bin/systemd-sysusers "$sysusers_image_path" || app_fail \
    "Could not materialize the nodegarden-bootstrap system account" \
    "Only ${sysusers_image_path} was passed to the target image's systemd-sysusers." ""
  chmod "${shadow_mode:-0600}" "${ROOT_MNT}/etc/shadow"
  chmod "${gshadow_mode:-0600}" "${ROOT_MNT}/etc/gshadow"
  # The retry bridge account, the same way and in its own transaction, after
  # the modes above are restored: sysusers rewrites the shadow databases
  # owner-only, and each run must find them as the image keeps them.
  appliance_chroot /usr/bin/systemd-sysusers "$bridge_sysusers_image_path" || app_fail \
    "Could not materialize the nodegarden-retry-bridge system account" \
    "Only ${bridge_sysusers_image_path} was passed to the target image's systemd-sysusers." ""
  chmod "${shadow_mode:-0600}" "${ROOT_MNT}/etc/shadow"
  chmod "${gshadow_mode:-0600}" "${ROOT_MNT}/etc/gshadow"

  local bootstrap_passwd bootstrap_group bootstrap_uid bootstrap_gid
  bootstrap_passwd="$(awk -F: '$1=="nodegarden-bootstrap" {print}' "${ROOT_MNT}/etc/passwd")"
  bootstrap_group="$(awk -F: '$1=="nodegarden-bootstrap" {print}' "${ROOT_MNT}/etc/group")"
  [ "$(grep -c '^nodegarden-bootstrap:' "${ROOT_MNT}/etc/passwd")" -eq 1 ] \
    && [ "$(grep -c '^nodegarden-bootstrap:' "${ROOT_MNT}/etc/group")" -eq 1 ] \
    || app_fail "The bootstrap system identity is not unique" "" ""
  bootstrap_uid="$(awk -F: '{print $3}' <<<"$bootstrap_passwd")"
  bootstrap_gid="$(awk -F: '{print $4}' <<<"$bootstrap_passwd")"
  [ "$bootstrap_uid" -gt 0 ] 2>/dev/null && [ "$bootstrap_gid" -gt 0 ] 2>/dev/null \
    && [ "$(awk -F: '{print $3}' <<<"$bootstrap_group")" = "$bootstrap_gid" ] \
    && [ "$(awk -F: '{print $6":"$7}' <<<"$bootstrap_passwd")" = "/:/usr/sbin/nologin" ] \
    && [ -z "$(awk -F: '{print $4}' <<<"$bootstrap_group")" ] \
    && ! awk -F: '$1!="nodegarden-bootstrap" && ("," $4 ",") ~ /,nodegarden-bootstrap,/ {found=1} END {exit !found}' "${ROOT_MNT}/etc/group" \
    || app_fail "The materialized bootstrap identity violates its account contract" \
      "It must be non-root, use its exact primary group, have home / and nologin, and have no supplementary groups." ""

  local bridge_passwd bridge_group bridge_uid bridge_gid
  bridge_passwd="$(awk -F: '$1=="nodegarden-retry-bridge" {print}' "${ROOT_MNT}/etc/passwd")"
  bridge_group="$(awk -F: '$1=="nodegarden-retry-bridge" {print}' "${ROOT_MNT}/etc/group")"
  [ "$(grep -c '^nodegarden-retry-bridge:' "${ROOT_MNT}/etc/passwd")" -eq 1 ] \
    && [ "$(grep -c '^nodegarden-retry-bridge:' "${ROOT_MNT}/etc/group")" -eq 1 ] \
    || app_fail "The retry bridge system identity is not unique" "" ""
  bridge_uid="$(awk -F: '{print $3}' <<<"$bridge_passwd")"
  bridge_gid="$(awk -F: '{print $4}' <<<"$bridge_passwd")"
  [ "$bridge_uid" -gt 0 ] 2>/dev/null && [ "$bridge_gid" -gt 0 ] 2>/dev/null \
    && [ "$bridge_uid" != "$bootstrap_uid" ] && [ "$bridge_gid" != "$bootstrap_gid" ] \
    && [ "$(awk -F: '{print $3}' <<<"$bridge_group")" = "$bridge_gid" ] \
    && [ "$(awk -F: '{print $6":"$7}' <<<"$bridge_passwd")" = "/:/usr/sbin/nologin" ] \
    && [ -z "$(awk -F: '{print $4}' <<<"$bridge_group")" ] \
    && ! awk -F: '$1!="nodegarden-retry-bridge" && ("," $4 ",") ~ /,nodegarden-retry-bridge,/ {found=1} END {exit !found}' "${ROOT_MNT}/etc/group" \
    || app_fail "The materialized retry bridge identity violates its account contract" \
      "It must be non-root, distinct from the bootstrap account, use its exact primary group, have home / and nologin, and have no supplementary groups." ""

  mkdir -p "$multi_user_wants"
  for unit in "${bootstrap_units[@]}"; do
    install -o 0 -g 0 -m 0644 "${bootstrap_source}/${unit}" "${unit_root}/${unit}"
    ln -s "/usr/lib/systemd/system/${unit}" "${multi_user_wants}/${unit}"
  done
  install -o 0 -g 0 -m 0644 "${recovery_source}/${bridge_unit}" "${unit_root}/${bridge_unit}"
  ln -s "/usr/lib/systemd/system/${bridge_unit}" "${multi_user_wants}/${bridge_unit}"

  # D4.5.2a-3. Source modules run by the image's /usr/bin/python3, in the
  # repository's layout so the owner finds the codec by sibling path.
  install -d -o 0 -g 0 -m 0755 "${library_root}/wifi" "${library_root}/provisioning"
  install -o 0 -g 0 -m 0644 "${wifi_source}/wifi_owner.py" "${library_root}/wifi/wifi_owner.py"
  install -o 0 -g 0 -m 0644 "$codec_source" "${library_root}/provisioning/wifi_provision.py"
  mkdir -p "$nm_wants"
  for unit in "${wifi_units[@]}"; do
    install -o 0 -g 0 -m 0644 "${wifi_source}/${unit}" "${unit_root}/${unit}"
    ln -s "/usr/lib/systemd/system/${unit}" "${nm_wants}/${unit}"
  done
  ln -s /usr/lib/systemd/system/nodegarden-wifi-import.service \
    "${multi_user_wants}/nodegarden-wifi-import.service"
  # NetworkManager starts only on the importer's permit for the boot.
  install -d -o 0 -g 0 -m 0755 "$nm_dropins"
  install -o 0 -g 0 -m 0644 "${wifi_source}/${nm_gate}" "${nm_dropins}/${nm_gate}"
  install -d -o 0 -g 0 -m 0755 "$rfkill_dropins"
  install -o 0 -g 0 -m 0644 "${wifi_source}/${rfkill_saved_dropin}" "${rfkill_dropins}/${rfkill_saved_dropin}"
  # §15: the only directory that ever holds the NodeGarden keyfile is
  # root:root 0700. Upstream ships it 0755; NetworkManager runs as root.
  install -d -o 0 -g 0 -m 0700 "$nm_connections"
  # §19.3: byte for byte. FAT keeps no owner or mode of its own; the Pi's
  # hardened mount (§12) decides those.
  cp -- "$boot_marker_source" "$boot_marker"
  cmp -s -- "$boot_marker_source" "$boot_marker" || app_fail \
    "The boot-FAT capability marker did not read back byte for byte" \
    "${boot_marker#${ROOT_MNT}}" ""

  # The upstream enabled wants-link may remain. A mask in /etc has higher
  # unit-file precedence, so even that old link resolves to /dev/null.
  [ ! -e "${etc_units}/userconfig.service" ] || app_fail \
    "A local userconfig.service override already exists" "" ""
  ln -s /dev/null "${etc_units}/userconfig.service"

  # cloud-init itself documents this marker as its supported global disable
  # mechanism. Masks add fail-closed defence against a generator, dependency,
  # or manual start trying any installed cloud-init entry point.
  : > "${ROOT_MNT}/etc/cloud/cloud-init.disabled"
  chmod 0644 "${ROOT_MNT}/etc/cloud/cloud-init.disabled"
  for unit in "${cloud_units[@]}"; do
    [ ! -e "${etc_units}/${unit}" ] || app_fail \
      "A local ${unit} override already exists" "" ""
    ln -s /dev/null "${etc_units}/${unit}"
  done

  # Raspberry Pi OS ships an active NoCloud seed on the boot filesystem:
  # user-data, a fixed `instance_id: rpios-image` in meta-data, and a
  # network-config template. Once cloud-init is not a provisioning owner,
  # leaving that seed behind is both misleading and a latent second-owner
  # configuration if a mask is ever removed. D3.2/D3.3 remain byte-for-byte
  # unchanged; this is explicit D3.4 policy only.
  rm -f "${BOOT_MNT}/user-data" "${BOOT_MNT}/meta-data" "${BOOT_MNT}/network-config"

  FIRSTBOOT_INSTALLED="yes"
  app_ok "Convergence timer enabled under timers.target (asynchronous to multi-user.target)"
  app_ok "Bootstrap status service and early identity unit enabled under multi-user.target"
  app_ok "Static nodegarden-bootstrap account materialized from its single sysusers.d entry"
  app_ok "D4.0 status reader and convergence-owned writer installed from canonical source"
  app_ok "Local retry-convergence helper and static oneshot unit installed, not enabled"
  app_ok "Retry bridge enabled under multi-user.target as nodegarden-retry-bridge, with its one polkit rule"
  app_ok "Wi-Fi importer and radio owner enabled for NetworkManager.service; system-connections root:root 0700; no Wi-Fi state, profile or artifact"
  app_ok "Boot-FAT capability marker nodegarden-boot.id written, identical in every compatible image"
  app_dim "Hostname left as upstream's; nodegarden is set at runtime by the identity unit"
  app_ok "userconfig.service masked; no userconf credential created"
  app_ok "cloud-init disabled by marker and all installed entry points masked"
  app_ok "upstream NoCloud user-data, meta-data and network-config removed"
  app_dim "No service was started, no image was loaded, and no runtime state was created"
}

# ══ 90 — prepared, not installed ═══════════════════════════════
# The architectural rule, executed. If the image builder ever starts
# recreating installation logic, this stage is what fails.
stage_assert_prepared_not_installed() {
  app_step "Prepared-not-installed assertions"
  PREPARED_ASSERTIONS=""
  local failures=0

  _absent() {
    local label="$1" path="$2"
    if appliance_path_exists "${ROOT_MNT}${path}"; then
      app_warn "PRESENT (must be absent): ${label} — ${path}"
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}${label}=FAIL"$'\n'
      failures=$((failures + 1))
    else
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}${label}=PASS"$'\n'
    fi
  }

  _absent "/opt/nodegarden"                 /opt/nodegarden
  _absent "NodeGarden .env"                 /opt/nodegarden/.env
  _absent "NodeGarden .uninstall-state"     /opt/nodegarden/.uninstall-state
  _absent "NodeGarden install.log"          /opt/nodegarden/install.log
  _absent "Appliance network state"         /opt/nodegarden/.appliance-network
  _absent "MQTT password file"              /opt/nodegarden/config/mosquitto/password_file
  _absent "NodeGarden Compose project"      /opt/nodegarden/docker-compose.yml
  _absent "NodeGarden Avahi configuration"  /etc/avahi/services/nodegarden.service
  _absent "NodeGarden Chrony drop-in"       /etc/chrony/conf.d/nodegarden.conf
  _absent "NodeGarden udev rules"           /etc/udev/rules.d/99-nodegarden.rules
  _absent "Staged release bundle"           /opt/nodegarden/release
  _absent "Staged image payload"            /var/lib/nodegarden
  _absent "Appliance runtime state"          /var/lib/nodegarden-appliance
  _absent "Docker registry credentials"     /root/.docker/config.json
  # D4.5.2a-3: Wi-Fi provisioning is runtime-only, in every profile.
  _absent "NodeGarden Wi-Fi profile"        /etc/NetworkManager/system-connections/nodegarden-wifi.nmconnection
  _absent "NodeGarden Wi-Fi profile staging" /var/lib/nodegarden-appliance/wifi/.nodegarden-wifi.nmconnection.tmp
  local wifi_fat_name
  for wifi_fat_name in nodegarden-wifi-provision nodegarden-wifi-provision.partial \
                       ._nodegarden-wifi-provision ._nodegarden-wifi-provision.partial; do
    if appliance_path_exists "${BOOT_MNT}/${wifi_fat_name}"; then
      app_warn "PRESENT (must be absent): Wi-Fi provisioning material on the boot FAT — ${wifi_fat_name}"
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}wifi-fat-artifact=FAIL"$'\n'
      failures=$((failures + 1))
    fi
  done

  # ── The payload boundary, both ways ──────────────────────────
  # A payload is product content, so its presence is not something to be
  # inferred from what happens to be on disk. Either the build was asked for
  # one and it must be there, or it was not and the image must be exactly the
  # D3.2 prepared OS. The second half is what keeps the no-payload mode
  # honest: without it, "D3.2 still produces zero NodeGarden payload" would
  # be a claim nobody checks.
  if [ "${PAYLOAD_STAGED:-no}" = "yes" ]; then
    if appliance_path_exists "${ROOT_MNT}${PAYLOAD_IMAGE_ROOT}/${PAYLOAD_MANIFEST_NAME}"; then
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}payload-present=PASS"$'\n'
    else
      app_warn "ABSENT (must be present): the payload this build was asked to embed"
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}payload-present=FAIL"$'\n'
      failures=$((failures + 1))
    fi
  else
    _absent "Appliance payload root"        "${PAYLOAD_IMAGE_ROOT}"
    _absent "Appliance payload parent"      /usr/lib/nodegarden-appliance
  fi

  # The D4.1b bootstrap surface belongs to the first-boot profiles only. A D3.2
  # or D3.3 image carrying it would run a status page for a convergence it
  # does not have.
  if [ "${FIRSTBOOT_INSTALLED:-no}" != "yes" ]; then
    _absent "Appliance bootstrap runtime"   /usr/lib/nodegarden-appliance/bootstrap
    _absent "Appliance status reader"       /usr/lib/nodegarden-appliance/status
    _absent "Appliance recovery helper"     /usr/lib/nodegarden-appliance/recovery
    _absent "Appliance bootstrap sysusers"  /usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf
    _absent "Appliance retry bridge"        /usr/lib/nodegarden-appliance/bridge
    _absent "Appliance retry bridge sysusers" /usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf
    _absent "Appliance retry bridge polkit rule" /usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules
    _absent "Appliance Wi-Fi owner"         /usr/lib/nodegarden-appliance/wifi
    _absent "Appliance Wi-Fi codec"         /usr/lib/nodegarden-appliance/provisioning
    _absent "Appliance NetworkManager start gate" /usr/lib/systemd/system/NetworkManager.service.d/nodegarden-wifi-gate.conf
    _absent "Appliance systemd-rfkill drop-in" /usr/lib/systemd/system/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf
    # §19.3: no capability marker on an image whose FAT nothing would import.
    if appliance_path_exists "${BOOT_MNT}/nodegarden-boot.id"; then
      app_warn "PRESENT (must be absent): the boot-FAT capability marker on an image without the Wi-Fi importer"
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}boot-fat-marker=FAIL"$'\n'
      failures=$((failures + 1))
    fi
    if grep -Eq '^nodegarden-(bootstrap|retry-bridge):' "${ROOT_MNT}/etc/passwd" 2>/dev/null \
       || grep -Eq '^nodegarden-(bootstrap|retry-bridge):' "${ROOT_MNT}/etc/group" 2>/dev/null; then
      app_warn "PRESENT (must be absent): nodegarden-bootstrap or nodegarden-retry-bridge system identity"
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}bootstrap-account=FAIL"$'\n'
      failures=$((failures + 1))
    else
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}bootstrap-account=PASS"$'\n'
    fi
  fi

  # Container archives anywhere OTHER than the payload root. A tar that
  # arrived by some path nobody designed is exactly what this notices — in
  # both modes, because in no-payload mode there must be none at all.
  local stray_tars
  if [ "${PAYLOAD_STAGED:-no}" = "yes" ]; then
    stray_tars="$(appliance_find_some 5 "$ROOT_MNT" -path "${ROOT_MNT}${PAYLOAD_IMAGE_ROOT}" -prune -o \
        -type f \( -name 'hub*.tar' -o -name 'frontend*.tar' -o -name 'influxdb*.tar' \
                    -o -name 'mosquitto*.tar' -o -name 'nodegarden-*.tar*' \) -print)"
  else
    stray_tars="$(appliance_find_some 5 "$ROOT_MNT" \
        -type f \( -name 'hub*.tar' -o -name 'frontend*.tar' -o -name 'influxdb*.tar' \
                    -o -name 'mosquitto*.tar' -o -name 'nodegarden-*.tar*' \) -print)"
  fi
  if [ -n "$stray_tars" ]; then
    app_warn "PRESENT (must be absent): container archive(s) outside the payload root: ${stray_tars}"
    PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}no-stray-archives=FAIL"$'\n'
    failures=$((failures + 1))
  else
    PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}no-stray-archives=PASS"$'\n'
  fi

  # No NodeGarden runtime account.
  if grep -qiE '^nodegarden:' "${ROOT_MNT}/etc/passwd" 2>/dev/null; then
    app_warn "PRESENT (must be absent): NodeGarden runtime account"
    PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}runtime-account=FAIL"$'\n'
    failures=$((failures + 1))
  else
    PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}runtime-account=PASS"$'\n'
  fi

  # D3.2/D3.3 carry no NodeGarden units. D3.4 carries exactly the static
  # convergence service/timer and its enablement link, plus the D4.1b
  # bootstrap and identity units and their multi-user.target links, but still
  # no runtime installation or completion state.
  local units
  units="$(appliance_find_some 5 "${ROOT_MNT}/etc/systemd" "${ROOT_MNT}/usr/lib/systemd" \
            "${ROOT_MNT}/lib/systemd" -iname '*nodegarden*')"
  if [ "${FIRSTBOOT_INSTALLED:-no}" = "yes" ]; then
    local firstboot_missing=0 expected
    for expected in \
      /usr/lib/systemd/system/nodegarden-appliance-converge.service \
      /usr/lib/systemd/system/nodegarden-appliance-converge.timer \
      /etc/systemd/system/timers.target.wants/nodegarden-appliance-converge.timer \
      /usr/lib/systemd/system/nodegarden-appliance-identity.service \
      /usr/lib/systemd/system/nodegarden-appliance-bootstrap.service \
      /etc/systemd/system/multi-user.target.wants/nodegarden-appliance-identity.service \
      /etc/systemd/system/multi-user.target.wants/nodegarden-appliance-bootstrap.service \
      /usr/lib/systemd/system/nodegarden-appliance-retry-convergence.service \
      /usr/lib/systemd/system/nodegarden-appliance-retry-bridge.service \
      /etc/systemd/system/multi-user.target.wants/nodegarden-appliance-retry-bridge.service \
      /usr/lib/systemd/system/nodegarden-wifi-import.service \
      /usr/lib/systemd/system/nodegarden-wifi-radio.service \
      /usr/lib/systemd/system/NetworkManager.service.d/nodegarden-wifi-gate.conf \
      /usr/lib/systemd/system/systemd-rfkill.service.d/nodegarden-wifi-rfkill-saved.conf \
      /etc/systemd/system/NetworkManager.service.wants/nodegarden-wifi-import.service \
      /etc/systemd/system/NetworkManager.service.wants/nodegarden-wifi-radio.service \
      /etc/systemd/system/multi-user.target.wants/nodegarden-wifi-import.service; do
      appliance_path_exists "${ROOT_MNT}${expected}" || firstboot_missing=$((firstboot_missing + 1))
    done
    if [ "$firstboot_missing" -eq 0 ]; then
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}systemd-firstboot-unit=PASS"$'\n'
    else
      app_warn "ABSENT: ${firstboot_missing} required NodeGarden first-boot unit path(s)"
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}systemd-firstboot-unit=FAIL"$'\n'
      failures=$((failures + 1))
    fi
    # §19.3: the capability marker, byte for byte, as a plain file at the FAT root.
    if [ -f "${BOOT_MNT}/nodegarden-boot.id" ] && [ ! -L "${BOOT_MNT}/nodegarden-boot.id" ] \
       && cmp -s -- "${APPLIANCE_DIR}/provisioning/nodegarden-boot.id" "${BOOT_MNT}/nodegarden-boot.id"; then
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}boot-fat-marker=PASS"$'\n'
    else
      app_warn "ABSENT or altered: the boot-FAT capability marker nodegarden-boot.id"
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}boot-fat-marker=FAIL"$'\n'
      failures=$((failures + 1))
    fi
    local bootstrap_missing=0
    for expected in bootstrap/service.py bootstrap/evidence.py bootstrap/network.py bootstrap/retry_action.py \
                    bootstrap/growth.css \
                    status/status.py status/lib.sh recovery/retry_convergence.py bridge/retry_bridge.py \
                    wifi/wifi_owner.py provisioning/wifi_provision.py; do
      [ -f "${ROOT_MNT}/usr/lib/nodegarden-appliance/${expected}" ] \
        || bootstrap_missing=$((bootstrap_missing + 1))
    done
    if [ "$bootstrap_missing" -eq 0 ]; then
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}bootstrap-runtime=PASS"$'\n'
    else
      app_warn "ABSENT: ${bootstrap_missing} required D4.1b bootstrap runtime file(s)"
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}bootstrap-runtime=FAIL"$'\n'
      failures=$((failures + 1))
    fi
    if [ -f "${ROOT_MNT}/usr/lib/sysusers.d/nodegarden-appliance-bootstrap.conf" ] \
       && [ "$(grep -c '^nodegarden-bootstrap:' "${ROOT_MNT}/etc/passwd" 2>/dev/null || true)" -eq 1 ] \
       && [ "$(grep -c '^nodegarden-bootstrap:' "${ROOT_MNT}/etc/group" 2>/dev/null || true)" -eq 1 ]; then
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}bootstrap-account=PASS"$'\n'
    else
      app_warn "ABSENT: required D4.1b sysusers config or static account"
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}bootstrap-account=FAIL"$'\n'
      failures=$((failures + 1))
    fi
    # D4.4.2.1: the retry bridge's static account and its one polkit rule.
    if [ -f "${ROOT_MNT}/usr/lib/sysusers.d/nodegarden-appliance-retry-bridge.conf" ] \
       && [ "$(grep -c '^nodegarden-retry-bridge:' "${ROOT_MNT}/etc/passwd" 2>/dev/null || true)" -eq 1 ] \
       && [ "$(grep -c '^nodegarden-retry-bridge:' "${ROOT_MNT}/etc/group" 2>/dev/null || true)" -eq 1 ]; then
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}retry-bridge-account=PASS"$'\n'
    else
      app_warn "ABSENT: required D4.4.2.1 retry bridge sysusers config or static account"
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}retry-bridge-account=FAIL"$'\n'
      failures=$((failures + 1))
    fi
    if [ -f "${ROOT_MNT}/usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules" ] \
       && [ ! -L "${ROOT_MNT}/usr/share/polkit-1/rules.d/60-nodegarden-appliance-retry-bridge.rules" ]; then
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}retry-bridge-polkit-rule=PASS"$'\n'
    else
      app_warn "ABSENT: required D4.4.2.1 retry bridge polkit rule"
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}retry-bridge-polkit-rule=FAIL"$'\n'
      failures=$((failures + 1))
    fi
    # D4.3.1: the retry unit is static. Any link to it — a wants-link, an
    # alias, a mask — means something enabled or rewired the recovery action.
    local retry_links
    retry_links="$(appliance_find_some 5 "${ROOT_MNT}/etc/systemd" "${ROOT_MNT}/usr/lib/systemd" \
                    "${ROOT_MNT}/lib/systemd" -type l -name 'nodegarden-appliance-retry-convergence.service')"
    if [ -z "$retry_links" ]; then
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}retry-convergence-not-enabled=PASS"$'\n'
    else
      app_warn "PRESENT (must be absent): link(s) to the static retry-convergence unit: ${retry_links}"
      PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}retry-convergence-not-enabled=FAIL"$'\n'
      failures=$((failures + 1))
    fi
  elif [ -n "$units" ]; then
    app_warn "PRESENT (must be absent): NodeGarden systemd unit(s): ${units}"
    PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}systemd-unit=FAIL"$'\n'
    failures=$((failures + 1))
  else
    PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}systemd-unit=PASS"$'\n'
  fi

  # The hostname is still upstream's, in every profile. The builder never sets
  # it: on a D4.1b image nodegarden-appliance-identity.service does, at runtime
  # on the device, and install.sh --mode=appliance remains the fallback owner.
  IMAGE_HOSTNAME="$(tr -d '\n' < "${ROOT_MNT}/etc/hostname" 2>/dev/null || echo '')"
  if [ "$IMAGE_HOSTNAME" = "nodegarden" ]; then
    app_warn "PRESENT (must not be preset): hostname 'nodegarden'"
    PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}hostname-not-preset=FAIL"$'\n'
    failures=$((failures + 1))
  else
    PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}hostname-not-preset=PASS"$'\n'
  fi

  # ── Docker state boundary ────────────────────────────────────
  # A structural /var/lib/docker created by the package is fine. A populated
  # runtime store — images, containers, credentials — is not.
  DOCKER_IMAGES_PRESENT=0; DOCKER_CONTAINERS_PRESENT=0
  if [ -d "${ROOT_MNT}/var/lib/docker" ]; then
    DOCKER_CONTAINERS_PRESENT="$(appliance_count_matches "${ROOT_MNT}/var/lib/docker/containers" -mindepth 1 -maxdepth 1)"
    DOCKER_IMAGES_PRESENT="$(appliance_count_matches "${ROOT_MNT}/var/lib/docker/image" -name 'repositories.json' -size +2c)"
    DOCKER_STORE_STATE="present ($(appliance_count_matches "${ROOT_MNT}/var/lib/docker" -mindepth 1 -maxdepth 1) entries)"
  else
    DOCKER_STORE_STATE="absent"
  fi
  if [ "$DOCKER_CONTAINERS_PRESENT" -ne 0 ] || [ "$DOCKER_IMAGES_PRESENT" -ne 0 ]; then
    app_warn "PRESENT (must be absent): a populated Docker runtime store"
    PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}docker-store-empty=FAIL"$'\n'
    failures=$((failures + 1))
  else
    PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}docker-store-empty=PASS"$'\n'
  fi

  # ── Upstream root expansion, still intact ────────────────────
  # Everything the mechanism depends on, compared against the fingerprint
  # taken before the build changed anything: the kernel command line, the
  # units, their enablement, the Pi initramfs, and the first-boot marker.
  local fingerprint_now
  fingerprint_now="$(appliance_expansion_fingerprint)"
  if [ "$fingerprint_now" = "$EXPANSION_FINGERPRINT_BEFORE" ]; then
    PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}root-expansion-preserved=PASS"$'\n'
    EXPANSION_PRESERVED="yes"
    app_ok "Upstream root expansion untouched (${EXPANSION_MECHANISM})"
    app_dim "first-boot marker still '${FIRSTBOOT_MARKER}' — ConditionFirstBoot=yes holds"
  else
    app_warn "The upstream root-expansion mechanism was modified by this build:"
    diff <(printf '%s\n' "$EXPANSION_FINGERPRINT_BEFORE") <(printf '%s\n' "$fingerprint_now") \
      | sed 's/^/      /' >&2 || true
    PREPARED_ASSERTIONS="${PREPARED_ASSERTIONS}root-expansion-preserved=FAIL"$'\n'
    EXPANSION_PRESERVED="no"
    failures=$((failures + 1))
  fi

  [ "$failures" -eq 0 ] || app_fail \
    "The prepared image contains NodeGarden installation state (${failures} assertion(s) failed)" \
    "The image builder prepares the machine; install.sh --mode=appliance installs NodeGarden. If the builder starts recreating installation logic, D3 has failed architecturally." \
    "Fix the stage that produced the state listed above."
  app_ok "All prepared-not-installed assertions pass"

  # Record what the build itself generated, for the D3.5 hygiene pass.
  IMAGE_MACHINE_ID="(absent)"
  if [ -f "${ROOT_MNT}/etc/machine-id" ]; then
    IMAGE_MACHINE_ID="$(tr -d '\n' < "${ROOT_MNT}/etc/machine-id")"
    [ -n "$IMAGE_MACHINE_ID" ] || IMAGE_MACHINE_ID="(empty file)"
  fi
  IMAGE_SSH_HOSTKEYS="$(appliance_count_matches "${ROOT_MNT}/etc/ssh" -maxdepth 1 -name 'ssh_host_*_key')"
  IMAGE_NM_PROFILES="$(appliance_count_matches "${ROOT_MNT}/etc/NetworkManager/system-connections" -type f)"
  IMAGE_AUTHORIZED_KEYS="$(appliance_count_matches "${ROOT_MNT}/root" "${ROOT_MNT}/home" -name authorized_keys)"
  read -r _ _ ROOT_FS_FREE_AFTER_INSTALL < <(df -B1 --output=size,used,avail "$ROOT_MNT" | awk 'NR==2{print $1, $2, $3}')
  app_info "Root filesystem free after package installation: $(appliance_human "$ROOT_FS_FREE_AFTER_INSTALL")"
}

# ══ 95 — package inventory ═════════════════════════════════════
stage_record_packages() {
  app_step "Installed package versions"
  PACKAGE_VERSIONS=""
  local pkg ver
  for pkg in docker-ce docker-ce-cli containerd.io docker-compose-plugin \
             avahi-daemon avahi-utils chrony iptables pigz procps xz-utils \
             raspberrypi-sys-mods raspi-firmware systemd; do
    ver="$(appliance_chroot /usr/bin/dpkg-query -W -f='${Version}' "$pkg" 2>/dev/null || true)"
    [ -n "$ver" ] || ver="(not installed)"
    PACKAGE_VERSIONS="${PACKAGE_VERSIONS}${pkg} ${ver}"$'\n'
    app_info "$(printf '%-24s %s' "$pkg" "$ver")"
  done
  KERNEL_PACKAGES="$(appliance_chroot /usr/bin/dpkg-query -W -f='${Package} ${Version}\n' 'linux-image-*' 'raspberrypi-kernel' 2>/dev/null | grep -v '(not installed)' || true)"
}

# ══ 97 — Pi 4 boot structure ═══════════════════════════════════
# Read out of the boot filesystem that exists, not out of a Bookworm-era
# filename list.
stage_verify_pi_boot() {
  app_step "Raspberry Pi 4 boot structure"
  BOOT_KERNELS="$(find "$BOOT_MNT" -maxdepth 1 -name 'kernel*.img' -printf '%f ' 2>/dev/null)"
  [ -n "$BOOT_KERNELS" ] || app_fail "No kernel image on the boot filesystem" "" ""

  # The Pi 4 device tree, by its actual upstream name.
  PI4_DTB=""
  local dtb
  for dtb in bcm2711-rpi-4-b.dtb bcm2711-rpi-400.dtb bcm2711-rpi-cm4.dtb; do
    [ -f "${BOOT_MNT}/${dtb}" ] && PI4_DTB="${PI4_DTB}${dtb} "
  done
  [ -n "$PI4_DTB" ] || app_fail \
    "No Raspberry Pi 4 device tree (bcm2711-*.dtb) on the boot filesystem" \
    "Without it this image cannot boot on the hardware D3.2 targets." \
    "Check the pinned base image and the build's boot-partition handling."

  BOOT_FIRMWARE=""
  for dtb in start4.elf fixup4.dat bootcode.bin start.elf fixup.dat; do
    [ -f "${BOOT_MNT}/${dtb}" ] && BOOT_FIRMWARE="${BOOT_FIRMWARE}${dtb} "
  done
  case "$BOOT_FIRMWARE" in
    *start4.elf*) : ;;
    *) app_fail "The Pi 4 GPU firmware (start4.elf) is missing from the boot filesystem" "" "" ;;
  esac

  BOOT_CONFIG_PRESENT="no"
  [ -f "${BOOT_MNT}/config.txt" ] && BOOT_CONFIG_PRESENT="yes"
  [ "$BOOT_CONFIG_PRESENT" = "yes" ] || app_fail "config.txt is missing from the boot filesystem" "" ""

  # cmdline.txt must still be a single line naming the root the image has.
  local cmdline_lines
  cmdline_lines="$(grep -c '' "$CMDLINE_PATH")"
  [ "$cmdline_lines" -le 1 ] || app_warn "cmdline.txt has ${cmdline_lines} lines; the Pi reads only the first"
  case "$CMDLINE_TEXT" in
    *"root=PARTUUID=${ROOT_PARTUUID}"*) app_ok "cmdline.txt boots root=PARTUUID=${ROOT_PARTUUID}" ;;
    *"root="*) app_warn "cmdline.txt names a root the builder did not verify: ${CMDLINE_TEXT}" ;;
    *) app_fail "cmdline.txt does not name a root filesystem" "" "" ;;
  esac

  # Nothing PC-shaped may have appeared.
  PC_BOOT_ARTEFACTS="$(appliance_find_some 5 "$BOOT_MNT" "${ROOT_MNT}/boot" -maxdepth 2 \
      \( -iname 'grub*' -o -iname '*.efi' -o -name 'EFI' \))"
  [ -z "$PC_BOOT_ARTEFACTS" ] || app_fail \
    "PC bootloader artefacts found in the image: ${PC_BOOT_ARTEFACTS}" \
    "This image is explicitly Raspberry Pi 4 ARM64. GRUB or UEFI here would mean the builder has drifted." \
    "This is a builder bug — report it."

  app_ok "Kernels: ${BOOT_KERNELS}"
  app_ok "Pi 4 device trees: ${PI4_DTB}"
  app_ok "Firmware: ${BOOT_FIRMWARE}"
  app_ok "No GRUB/UEFI/PC bootloader artefacts"
}

# ══ 98 — final golden-image hygiene (D3.5, optional) ══════════
# This deliberately follows every stage capable of creating package logs,
# machine identity or transient runtime state. It does not run first boot,
# load an image, invoke install.sh, create an account or generate a secret.
stage_final_hygiene() {
  [ "${HYGIENE:-0}" -eq 1 ] || { HYGIENE_APPLIED="no"; return 0; }
  app_step "Final golden-image hygiene"

  appliance_hygiene_sanitize "$ROOT_MNT" "$BOOT_MNT" || app_fail \
    "The D3.5 golden-image sanitizer refused the image" \
    "A path it owns, such as the SSH generator mask or first-boot preset, is already something else or is reached through a symlink." \
    "Find the stage that created it; the sanitizer never follows or overwrites it."

  local report="${WORK_DIR}/hygiene.report" rc=0 status key detail
  appliance_hygiene_check "$ROOT_MNT" "$BOOT_MNT" > "$report" || rc=$?
  while IFS=$'\t' read -r status key detail; do
    [ -n "$status" ] || continue
    if [ "$status" = PASS ]; then
      app_ok "${key}: ${detail}"
    else
      app_warn "${key}: ${detail}"
    fi
  done < "$report"
  [ "$rc" -eq 0 ] || app_fail \
    "The D3.5 golden-image hygiene contract failed" \
    "The final image still contains identity, credential, runtime or ownership state listed above." \
    "Fix the stage that created the state; do not weaken the hygiene assertion."

  HYGIENE_APPLIED="yes"
  HYGIENE_ASSERTIONS="$(wc -l < "$report")"
  app_ok "D3.5 hygiene: ${HYGIENE_ASSERTIONS} assertions pass"
}

# ══ 99 — finalize ══════════════════════════════════════════════
# Tear the image down cleanly, prove the filesystems are healthy with nothing
# attached, compress to a temporary name, and only then claim the output
# path. A previous successful artifact is never silently overwritten.
stage_finalize() {
  app_step "Finalizing"
  # Package installation and hygiene must not undo the mount boundary.
  appliance_boot_fat_fstab verify
  [ "${CHROOT_TORN_DOWN:-no}" = "yes" ] || stage_chroot_teardown

  # Reverse order, explicitly — never `umount -a`.
  appliance_unmount "${ROOT_MNT}/dev/pts"; appliance_untrack_mount "${ROOT_MNT}/dev/pts"
  appliance_unmount "${ROOT_MNT}/dev";     appliance_untrack_mount "${ROOT_MNT}/dev"
  appliance_unmount "${ROOT_MNT}/sys";     appliance_untrack_mount "${ROOT_MNT}/sys"
  appliance_unmount "${ROOT_MNT}/proc";    appliance_untrack_mount "${ROOT_MNT}/proc"
  appliance_unmount "$BOOT_MNT";           appliance_untrack_mount "$BOOT_MNT"
  appliance_unmount "$ROOT_MNT";           appliance_untrack_mount "$ROOT_MNT"

  appliance_assert_loop_backs "$LOOP_DEV" "$WORK_IMG"
  # Filesystem health with nothing mounted. -p repairs only what is safe to
  # repair without asking; anything worse is a failed build.
  local rc=0
  e2fsck -f -p "$ROOT_PART" >/dev/null 2>&1 || rc=$?
  [ "$rc" -le 1 ] || app_fail "The prepared root filesystem is not clean (e2fsck exit ${rc})" \
    "A filesystem that needs manual repair must not be shipped, even internally." ""
  ROOT_FSCK_RESULT="clean (e2fsck exit ${rc})"
  rc=0
  fsck.vfat -n "$BOOT_PART" >/dev/null 2>&1 || rc=$?
  BOOT_FSCK_RESULT="exit ${rc}"
  app_ok "Filesystems checked: root ${ROOT_FSCK_RESULT}, boot ${BOOT_FSCK_RESULT}"

  # ── The workspace must not be readable in the artifact ───────
  #
  # ext4 records the directory a filesystem was last mounted on, in the
  # superblock, and the kernel samples it the first time a file is opened
  # through that mount. So the released root filesystem can carry
  # `/home/<developer>/.cache/nodegarden/appliance/...` — a build-host path,
  # inside the shipped image, where no scan of the evidence documents would
  # ever look.
  #
  # It is empty in artifacts built on THIS machine today, and that is an
  # accident worth stating plainly: the kernel builds the string in a 64-byte
  # buffer and gives up if it does not fit, and the old fixed workspace mount
  # point happened to be exactly 64 characters long. A shorter $HOME, a
  # shorter NODEGARDEN_APPLIANCE_DIR, or a different run directory name — and
  # D3.6.4 changes that name — makes it fit, and the developer's home
  # directory is written into the superblock of every image shipped.
  #
  # Cleared explicitly, so that the guarantee stops depending on the length of
  # somebody's home directory. This writes the value the field already holds
  # in every artifact built here so far, so it changes no released bytes; what
  # it changes is that the value is now guaranteed rather than lucky.
  #
  # Narrow on purpose: one field, cleared because the LIFECYCLE put a
  # workspace path in it. It is not the start of a normalisation pass.
  tune2fs -M "" "$ROOT_PART" >/dev/null 2>&1 || app_fail \
    "Could not clear the root filesystem's last-mounted path" \
    "That field would otherwise carry this build host's workspace directory inside the shipped image." ""
  app_ok "Root filesystem last-mounted path cleared"

  appliance_loop_detach "$LOOP_DEV"; LOOP_DEV=""

  # Measured with nothing mounted. --one-file-system so that a stray mount
  # inside the workspace could never make this walk into /proc, where the
  # transient entries under a live PID make `du` fail outright.
  WORK_DISK_BYTES="$(du -sB1 --one-file-system "$WORK_DIR" | cut -f1)"
  FINAL_IMAGE_BYTES="$(stat -c %s "$WORK_IMG")"
  IMAGE_SHA256="$(sha256sum "$WORK_IMG" | cut -d' ' -f1)"

  # ── Staging, not publication ─────────────────────────────────
  # The artifact set is assembled in a private directory INSIDE the output
  # directory — inside it so that every later rename is same-filesystem and
  # therefore atomic, private so that nothing here is visible as a finished
  # artifact while it is being written. Publication is one ordered set of
  # renames, and it happens after all three members exist and verify.
  mkdir -p "$OUTPUT_DIR"
  STAGE_DIR="$(appliance_ws_staging_dir "$OUTPUT_DIR" "$(basename "${RUN_DIR:?}")")"
  # Through the checked primitive, not a bare rm: --output-dir is a
  # caller-supplied path, and every destructive call in this builder goes
  # through the one boundary that proves what it is about to remove. Reaching
  # a staging directory that already exists means an earlier run with this
  # run's name died here, which cannot happen — but the recovery still has to
  # be the safe one.
  appliance_ws_rm_staging "$STAGE_DIR"
  mkdir -p "$STAGE_DIR" || app_fail \
    "Could not create the artifact staging directory ${STAGE_DIR}" "" ""
  STAGED_OUTPUT="${STAGE_DIR}/$(basename "$OUTPUT_PATH")"

  app_info "Compressing (xz -${XZ_PRESET} -T0) → $(basename "$OUTPUT_PATH")"
  local t0; t0="$(date +%s)"
  xz --compress --keep --stdout "-${XZ_PRESET}" -T0 "$WORK_IMG" > "$STAGED_OUTPUT" || app_fail \
    "Could not compress the prepared image" "" ""
  app_info "Compression: $(( $(date +%s) - t0 ))s"
  xz -t "$STAGED_OUTPUT" || app_fail "The compressed artifact failed its own integrity test" "" ""

  OUTPUT_BYTES="$(stat -c %s "$STAGED_OUTPUT")"
  OUTPUT_SHA256="$(sha256sum "$STAGED_OUTPUT" | cut -d' ' -f1)"
  # Both the working image and the compressed artifact exist at once during
  # compression; that moment is the peak.
  PEAK_WORKSPACE_BYTES=$(( WORK_DISK_BYTES + OUTPUT_BYTES ))
  app_ok "Artifact staged: $(basename "$OUTPUT_PATH") ($(appliance_human "$OUTPUT_BYTES"))"
}

# ── Build evidence ─────────────────────────────────────────────
# An internal artifact still has to be able to say what it is: which source
# tree, which upstream bytes, which packages. Written next to the image.
stage_write_evidence() {
  # Written beside the STAGED image, not beside the published one: all three
  # members of the artifact set are assembled privately and published
  # together. Falls back to the output path so that the generator can still
  # be driven directly by its own tests.
  local staged="${STAGED_OUTPUT:-$OUTPUT_PATH}"
  local ev="${staged%.img.xz}.build.json"

  # ── D3.6.3 — the input manifest, handed over unchanged ───────
  # COPIED, never regenerated. The manifest that governed this build is the
  # one stage 15 froze before the image was touched; rebuilding it here from
  # today's state would produce a document that describes the finished world
  # rather than the admitted one, and the two could differ for reasons nobody
  # would ever see. So the exact bytes are copied out, re-hashed after the
  # copy, and the digest recorded below is the digest of what is on disk.
  local inputs_doc="${staged%.img.xz}.inputs.json"
  [ -n "${INPUTS_MANIFEST_FROZEN:-}" ] && [ -r "${INPUTS_MANIFEST_FROZEN}" ] \
    || app_fail \
      "This artifact has no frozen input manifest to travel with" \
      "The canonical statement of what this build admitted is written before
  any mutation, and carried forward untouched. Reaching the evidence writer
  without it means the build did not pass through its own admission gate." \
      "Re-run the build through its own entry point."
  cp -- "$INPUTS_MANIFEST_FROZEN" "$inputs_doc" || app_fail \
    "Could not place the input manifest beside the artifact" "" ""
  chmod 0644 "$inputs_doc"

  local copied_sha256
  copied_sha256="$(sha256sum "$inputs_doc" | cut -d' ' -f1)"
  [ "$copied_sha256" = "$INPUTS_SHA256" ] || app_fail \
    "The input manifest changed between being frozen and being handed over" \
    "Frozen:    ${INPUTS_SHA256}
  Delivered: ${copied_sha256}
  These are the bytes the build evidence is about to be bound to, so a
  disagreement here would produce an artifact set that does not hold
  together." \
    "This is a builder bug — report it."

  # D3.6.2D — the toolchain block, rendered from what THIS build's gates
  # verified before anything was mutated, together with the D3.6.3 binding to
  # the manifest above. Rendered first and outside the redirection below,
  # because a build whose evidence does not hold together must not produce a
  # sidecar at all: half a passport beside a finished image is worse than
  # none, since it looks like one.
  #
  # The renderer validates before it prints. Missing evidence, a failed host
  # contract, a boot_id disagreement between the emulation gate and the host
  # preflight, a builder block with no verified identity, an input binding
  # that names no document — every one of them stops the build here. See
  # builder/evidence.py.
  local toolchain
  toolchain="$(python3 "$APPLIANCE_EVIDENCE_PY" block \
    "--record=${NG_APPLIANCE_TOOLCHAIN_EVIDENCE:-}" --indent=2 \
    "--inputs-document=$(basename "$inputs_doc")" \
    "--inputs-sha256=${INPUTS_SHA256}")" \
    || app_fail \
      "This artifact cannot be given the evidence it must carry" \
      "The reason is named above. The image exists but no sidecar has been
  written for it: an artifact whose passport is incomplete is not evidence of
  anything, and one that silently omits the section is worse." \
      "Re-run the build through its own entry point."

  {
    printf '{\n'
    printf '  "classification": "INTERNAL-DEVELOPMENT-QUALIFICATION",\n'
    printf '  "not_a_release": "Source is newer than v0.1.0-alpha.2; this is not an official NodeGarden Appliance release artifact.",\n'
    local evidence_stage="D3.2"
    [ "${PAYLOAD_STAGED:-no}" = "yes" ] && evidence_stage="D3.3"
    [ "${FIRSTBOOT_INSTALLED:-no}" = "yes" ] && evidence_stage="D3.4"
    [ "${HYGIENE_APPLIED:-no}" = "yes" ] && evidence_stage="D3.5"
    printf '  "stage": "%s",\n' "$evidence_stage"
    printf '  "target": "%s",\n' "$BASE_TARGET"
    printf '  "built_utc": "%s",\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    printf '  "build_seconds": %s,\n' "$BUILD_SECONDS"
    printf '  "source": { "head": "%s", "short": "%s", "dirty": %s, "version_file": "%s" },\n' \
      "$SOURCE_HEAD" "$SOURCE_SHORT" "$SOURCE_DIRTY" "$SOURCE_VERSION"
    # The sidecar's own schema, and which toolchain and which host actually
    # produced this image — rendered together by one validated call, so a
    # sidecar cannot declare the D3.6.2D schema without carrying the evidence
    # that schema exists to require. Their absence is how a pre-D artifact is
    # recognised as historical rather than declared corrupt.
    printf '%s,\n' "$toolchain"
    printf '  "upstream": { "name": "%s", "release": "%s", "debian": "%s (%s)", "arch": "%s", "file": "%s", "url": "%s", "sha256": "%s", "cache": "%s" },\n' \
      "$BASE_OS_NAME" "$BASE_OS_RELEASE" "$BASE_DEBIAN_VERSION" "$BASE_DEBIAN_CODENAME" \
      "$BASE_ARCH" "$BASE_IMAGE_FILE" "$BASE_URL" "$BASE_SHA256" "$UPSTREAM_CACHE_STATE"
    # R2 evidence: the frozen dependency inputs this image was built from,
    # and the base identity they are bound to. A reader can take the lock
    # digest, the object count and the two package-state hashes and check
    # every one of them against the repository without rebuilding anything.
    printf '  "dependencies": { "lock": "%s", "lock_digest": "%s", "objects": %s, "object_bytes": %s, "base_package_state_sha256": "%s", "base_package_count": %s, "final_package_state_sha256": "%s", "final_package_count": %s, "public_apt_network": "none", "installed_from": "frozen local repository under a network namespace" },\n' \
      "$(basename "$DEPS_LOCK_FILE")" "$DEPS_LOCK_DIGEST" "$DEPS_OBJECT_COUNT" "$DEPS_OBJECT_BYTES" \
      "$BASE_PACKAGE_STATE_SHA256" "$BASE_PACKAGE_COUNT" \
      "$FINAL_PACKAGE_STATE_SHA256" "$FINAL_PACKAGE_COUNT"
    printf '  "sizes": { "upstream_compressed": %s, "upstream_decompressed": %s, "upstream_decompressed_sha256": "%s", "working_image": %s, "output_compressed": %s },\n' \
      "$(stat -c %s "$UPSTREAM_CACHED")" "$UPSTREAM_DECOMPRESSED_BYTES" "$UPSTREAM_DECOMPRESSED_SHA256" \
      "$FINAL_IMAGE_BYTES" "$OUTPUT_BYTES"
    printf '  "rootfs": { "free_before_expand": %s, "free_before_install": %s, "free_after_install": %s, "free_after_payload": %s, "target_free_mb": %s, "expanded": "%s" },\n' \
      "$ROOT_FS_FREE_BEFORE" "$ROOT_FS_FREE_AFTER_EXPAND" "$ROOT_FS_FREE_AFTER_INSTALL" \
      "${ROOT_FS_FREE_AFTER_PAYLOAD:-$ROOT_FS_FREE_AFTER_INSTALL}" "$APPLIANCE_TARGET_FREE_MB" "$EXPANSION_REQUIRED"
    printf '  "arm64": { "binfmt_entry": "%s", "binfmt_flags": "%s", "interpreter": "%s", "qemu_in_image": "%s", "proof": "%s" },\n' \
      "$BINFMT_ENTRY" "$BINFMT_FLAGS" "$BINFMT_INTERP" "$QEMU_COPIED_INTO_IMAGE" "$ARM64_EXEC_PROOF"
      printf '  "root_expansion": { "mechanism": "%s", "preserved": "%s", "first_boot_marker": "%s", "marker_restored_by_build": "%s" },\n' \
      "$EXPANSION_MECHANISM" "$EXPANSION_PRESERVED" "$FIRSTBOOT_MARKER" "$FIRSTBOOT_MARKER_RESTORED"
    printf '  "partitions": { "table": "%s", "count": %s, "boot": "%s", "root": "%s", "root_bytes_before": %s, "root_bytes_after": %s },\n' \
      "$PART_TABLE" "$PART_COUNT" "$BOOT_PART_DESC" "$ROOT_PART_DESC" \
      "$ROOT_PART_BYTES_BEFORE" "${ROOT_PART_BYTES_AFTER:-$ROOT_PART_BYTES_BEFORE}"
    printf '  "docker_state": { "store": "%s", "containers": %s, "image_metadata": %s, "service_enabled": "%s", "containerd_enabled": "%s", "started_during_build": "no" },\n' \
      "$DOCKER_STORE_STATE" "$DOCKER_CONTAINERS_PRESENT" "$DOCKER_IMAGES_PRESENT" \
      "$DOCKER_ENABLED" "$CONTAINERD_ENABLED"
    printf '  "firstboot": { "installed": "%s", "timer_enabled": "%s", "userconfig_masked": "%s", "cloud_init_disabled": "%s", "runtime_state_created": "no" },\n' \
      "${FIRSTBOOT_INSTALLED:-no}" "${FIRSTBOOT_INSTALLED:-no}" \
      "${FIRSTBOOT_INSTALLED:-no}" "${FIRSTBOOT_INSTALLED:-no}"
    printf '  "hygiene": { "applied": "%s", "profile": "%s", "assertions": %s, "machine_id": "uninitialized", "random_seed": "absent", "ssh_marker": "absent", "timesync_owner": "chrony" },\n' \
      "${HYGIENE_APPLIED:-no}" "$APPLIANCE_HYGIENE_PROFILE_VALUE" "${HYGIENE_ASSERTIONS:-0}"
    # The distinction D3.3 turns on: archives are EMBEDDED here, and LOADED by
    # D3.4. Both facts are recorded together so neither can be read alone.
    #
    # There is deliberately no field naming the directory the payload was
    # copied FROM. Build evidence identifies CONTENT, not the build host's
    # filesystem layout: $PAYLOAD_SRC is an absolute path on whichever
    # machine ran the build, so recording it published a developer's home
    # directory in a file meant to be shared. Nothing was lost by removing
    # it. candidate_id names this composition, sums_sha256 fixes every staged
    # byte, installer_sha256 fixes the bundle, and the top-level "source"
    # object names the commit they were all built from — the payload is
    # identified exactly, by what it is rather than by where it sat.
    #
    # "root" below is an in-IMAGE path (/usr/lib/nodegarden-appliance/...),
    # which is a property of the artifact and belongs here.
    printf '  "payload": { "embedded": "%s"' "${PAYLOAD_STAGED:-no}"
    if [ "${PAYLOAD_STAGED:-no}" = "yes" ]; then
      printf ', "root": "%s", "candidate_id": "%s", "classification": "%s", "official_release": %s' \
        "$PAYLOAD_IMAGE_ROOT" "${MF_CANDIDATE_ID}" "${MF_CLASSIFICATION}" "${MF_OFFICIAL_RELEASE}"
      printf ', "files": %s, "bytes": %s, "sums_sha256": "%s"' \
        "$PAYLOAD_FILE_COUNT" "$PAYLOAD_STAGED_BYTES" "${MF_SUMS_SHA256}"
      # The whole-object identity: one externally anchored name for the
      # payload as a single thing, and whether the repository pinned it.
      printf ', "identity_sha256": "%s", "identity_pin": "%s"' \
        "${PAYLOAD_IDENTITY_SHA256:-}" "${PAYLOAD_IDENTITY_STATE:-unpinned}"
      printf ', "image_pins_sha256": "%s"' \
        "$(sha256sum "$(appliance_payload_image_pins)" | cut -d' ' -f1)"
      printf ', "bundle_version": "%s", "bundle_release_state": "%s", "installer_sha256": "%s"' \
        "${MF_BUNDLE_VERSION}" "${MF_BUNDLE_RELEASE_STATE}" "${MF_BUNDLE_INSTALLER_SHA256}"
      printf ', "images": "%s", "images_loaded_into_docker": "no"' "${MF_IMAGES}"
      printf ', "measured_load_bytes": %s, "free_after_staging": %s' \
        "${MF_LOAD_BYTES}" "${ROOT_FS_FREE_AFTER_PAYLOAD:-0}"
    fi
    printf ' },\n'
    printf '  "carry_forward_d3_5": { "machine_id": "%s", "ssh_host_keys": %s, "authorized_keys": %s, "networkmanager_profiles": %s, "upstream_users": "%s", "upstream_ssh_enabled": "%s", "wpa_supplicant": "%s", "timesyncd_after_chrony": "%s" },\n' \
      "$IMAGE_MACHINE_ID" "$IMAGE_SSH_HOSTKEYS" "$IMAGE_AUTHORIZED_KEYS" "$IMAGE_NM_PROFILES" \
      "$UPSTREAM_USERS" "$UPSTREAM_SSH_ENABLED" "$UPSTREAM_WPA_SUPPLICANT" "$TIMESYNCD_STATE"
    printf '  "kernel_packages": "%s",\n' "$(printf '%s' "$KERNEL_PACKAGES" | tr '\n' ';')"
    printf '  "peak_workspace_bytes": %s,\n' "$PEAK_WORKSPACE_BYTES"
    printf '  "boot": { "kernels": "%s", "pi4_device_trees": "%s", "firmware": "%s", "root_fsck": "%s" },\n' \
      "$BOOT_KERNELS" "$PI4_DTB" "$BOOT_FIRMWARE" "$ROOT_FSCK_RESULT"
    printf '  "image": { "sha256_uncompressed": "%s", "sha256_compressed": "%s", "hostname": "%s", "machine_id": "%s", "ssh_host_keys": %s },\n' \
      "$IMAGE_SHA256" "$OUTPUT_SHA256" "$IMAGE_HOSTNAME" "$IMAGE_MACHINE_ID" "$IMAGE_SSH_HOSTKEYS"
    printf '  "packages": {\n'
    local ng_pkg_json_first=1 pkg ver
    while read -r pkg ver; do
      [ -n "$pkg" ] || continue
      [ "$ng_pkg_json_first" -eq 1 ] || printf ',\n'
      ng_pkg_json_first=0
      printf '    "%s": "%s"' "$pkg" "$ver"
    done <<< "$PACKAGE_VERSIONS"
    printf '\n  }\n}\n'
  } > "$ev"
  # shellcheck disable=SC2034  # published by build-appliance-image.sh
  STAGED_EVIDENCE="$ev"
  # shellcheck disable=SC2034  # published by build-appliance-image.sh
  STAGED_INPUTS="$inputs_doc"
  app_ok "Input manifest staged: $(basename "$inputs_doc")"
  app_ok "Build evidence staged: $(basename "$ev")"
}
