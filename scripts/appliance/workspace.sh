#!/usr/bin/env bash
#
# workspace.sh — the NodeGarden Appliance factory workbench.
#
# D3.6.1 through D3.6.3 answered "what is this image made of, and can a
# stranger check". This file answers a different question, and it is an
# operational one:
#
#   How do we ensure that stale files, a previous build, an interrupted run,
#   root-owned scratch, an ambiguous payload directory or two invocations at
#   once can never silently change or contaminate a build?
#
# THE RULE THIS FILE EXISTS TO ENFORCE
#
#   PATH EXISTENCE IS NEVER PROVENANCE.
#
# A file at the usual cache path is not thereby the right input. Identity
# comes from D3.6.1-D3.6.3 — the checksums, the lock, the pins, the frozen
# manifest — and nothing here weakens or replaces any of it. This file owns
# LIFECYCLE: who creates a thing, who may delete it, how long it lives, and
# what must be impossible while it does.
#
# ── The five lifecycle classes ─────────────────────────────────
#
# Every persistent or temporary Appliance object belongs to exactly one.
# There is deliberately no sixth "cache-ish" class: an object nobody owns is
# an object that gets deleted by the wrong hand.
#
#   IMMUTABLE_CONTENT  Pi OS base, the frozen .deb objects and their
#                      metadata, the preserved Builder and binfmt OCI
#                      objects, the preserved qemu-aarch64, qualified
#                      payload snapshots. May survive many builds. Verified
#                      by identity EVERY time before consumption. Never
#                      removed by any cleanup this repository ships.
#
#   HOST_BOOT_STATE    The D3.6.2B same-boot binfmt setup record. An
#                      ephemeral authority binding for one boot — not
#                      scratch, not content. Written by setup-builder-host.sh
#                      and by nothing else; never removed by cleanup.
#
#   RUN_SCRATCH        One invocation's workspace: the working image, its
#                      mounts, per-stage logs, admission scratch. Belongs to
#                      exactly one run, can never be inherited by another,
#                      removed on success and on ordinary failure, and
#                      detectable — not reusable — after a hard kill.
#
#   FINAL_OUTPUT       The artifact set: <name>.img.xz, <name>.inputs.json,
#                      <name>.build.json. Not cache. Never removed by
#                      cleanup, never silently overwritten, published as one
#                      coherent set or not at all.
#
#   DERIVED_CACHE      Regenerable from frozen authority alone, identity
#                      verified on reuse, explicitly collectable. Nothing in
#                      the Appliance workflow currently qualifies; the class
#                      exists so that the first thing which does cannot be
#                      quietly filed under one of the other four.
#
# Sourced, never executed. Requires lib.sh to have been sourced first.

# ── Layout ─────────────────────────────────────────────────────
# Derived from the existing tree rather than replacing it: cache/, deps/ and
# state/ keep their meaning and their contents. What is new is runs/, which
# replaces the two fixed scratch paths (work/<target>, qualify/<target>) that
# one invocation could hand to the next.
# shellcheck disable=SC2034  # every one of these is read by the scripts that source this file
appliance_ws_init() {
  APPLIANCE_WS_ROOT="$(appliance_root_dir)"
  APPLIANCE_WS_RUNS="${APPLIANCE_WS_ROOT}/runs"
  APPLIANCE_WS_LOCKS="${APPLIANCE_WS_ROOT}/state/locks"
  APPLIANCE_WS_PAYLOADS="${APPLIANCE_WS_ROOT}/payloads"
  APPLIANCE_WS_CACHE="${APPLIANCE_WS_ROOT}/cache"
  APPLIANCE_WS_DEPS="${APPLIANCE_WS_ROOT}/deps"
  APPLIANCE_WS_STATE="${APPLIANCE_WS_ROOT}/state"
  APPLIANCE_WS_OUTPUT="${APPLIANCE_WS_ROOT}/output"
}

# The toolchain store: A1's preserved Builder, B's preserved binfmt object and
# qemu-aarch64, and B's same-boot host record. Asked of the model that owns
# it rather than recomputed here, so one location keeps one meaning — and via
# the setup record's own path, because that model resolves the OPERATOR's
# home rather than the process's, which is the difference that matters when
# the reader is root inside the runner.
appliance_ws_toolchain_dir() {
  if [ -n "${NG_APPLIANCE_TOOLCHAIN_DIR:-}" ]; then
    printf '%s\n' "$NG_APPLIANCE_TOOLCHAIN_DIR"
    return 0
  fi
  local state
  if state="$(python3 "${APPLIANCE_LIB_DIR}/builder/binfmt.py" state-path 2>/dev/null)" \
     && [ -n "$state" ]; then
    printf '%s\n' "$(dirname "$(dirname "$state")")"
    return 0
  fi
  printf '%s\n' "${HOME}/.cache/nodegarden/toolchain"
}

# The fixed scratch directories the pre-D3.6.4 tooling used. Each one was a
# single path that every invocation of its tool shared, which is exactly what
# runs/ replaces. They are named here so that what is already on a developer's
# disk still HAS a lifecycle class — an object nobody classified is an object
# nobody may safely delete — and so that reclaiming them is one explicit,
# named command rather than a hand-written rm.
APPLIANCE_WS_LEGACY_SCRATCH=(work qualify acquire prove-deps recon state/inputs state/toolchain)

# ── Classification ─────────────────────────────────────────────
# The single answer to "what is this thing, and who may delete it". Used by
# the status command, by the cleanup command, and by the tests that hold
# both to the taxonomy above.
#
# Answers for a path that need not exist: classification is a property of the
# LAYOUT, not of what happens to be on disk this afternoon.
appliance_ws_class() {
  local path="$1" real root runs
  appliance_ws_init
  real="$(appliance_ws_canonical "$path")" || return 1
  root="$(appliance_ws_canonical "$APPLIANCE_WS_ROOT")" || return 1
  runs="${root}/runs"

  local toolchain; toolchain="$(appliance_ws_canonical "$(appliance_ws_toolchain_dir)")"
  if [ -n "$toolchain" ]; then
    case "$real" in
      "${toolchain}/host"|"${toolchain}/host"/*) printf 'HOST_BOOT_STATE\n'; return 0 ;;
      "$toolchain"|"${toolchain}"/*)             printf 'IMMUTABLE_CONTENT\n'; return 0 ;;
    esac
  fi

  # Legacy fixed workspaces first: they sit beside the classes below and must
  # not be swept into one of them by a prefix match.
  local legacy
  for legacy in "${APPLIANCE_WS_LEGACY_SCRATCH[@]}"; do
    case "$real" in
      "${root}/${legacy}"|"${root}/${legacy}"/*) printf 'RUN_SCRATCH\n'; return 0 ;;
    esac
  done

  case "$real" in
    "$runs"|"${runs}"/*)                          printf 'RUN_SCRATCH\n' ;;
    "${root}/cache"|"${root}/cache"/*)            printf 'IMMUTABLE_CONTENT\n' ;;
    "${root}/deps"|"${root}/deps"/*)              printf 'IMMUTABLE_CONTENT\n' ;;
    # The payload store, and the payload snapshots this repository's tooling
    # has always written as <root>/payload and <root>/payload-<something>.
    # They are qualified inputs, not cache: losing one costs a re-assembly
    # that needs a registry, and one of them is what every qualified image
    # was built from.
    # payload-work is the payload assembler's own scratch, and it owns it:
    # its trap removes it on success and on failure alike, and the next
    # assembly clears it first. Checked before the snapshot patterns below,
    # which would otherwise claim it by prefix.
    "${root}/payload-work"|"${root}/payload-work"/*) printf 'RUN_SCRATCH\n' ;;
    "${root}/payloads"|"${root}/payloads"/*)      printf 'IMMUTABLE_CONTENT\n' ;;
    "${root}/payload"|"${root}/payload"/*)        printf 'IMMUTABLE_CONTENT\n' ;;
    "${root}/payload-"*)                          printf 'IMMUTABLE_CONTENT\n' ;;
    # Lock files carry no content and are never deleted: an flock is owned by
    # the kernel and by the live process holding it, so removing the file
    # would only let a second run open a different one and proceed.
    "${root}/state"|"${root}/state/locks"|"${root}/state/locks"/*) printf 'HOST_BOOT_STATE\n' ;;
    # Artifact sets. <root>/output is the default; the output-<label>/
    # siblings are how every qualification pass in this repository's history
    # has kept its own set apart. All of them are FINAL_OUTPUT, which is the
    # class nothing here ever removes.
    "${root}/output"|"${root}/output"/*)          printf 'FINAL_OUTPUT\n' ;;
    "${root}/output-"*)                           printf 'FINAL_OUTPUT\n' ;;
    *)                                            printf 'UNKNOWN\n' ;;
  esac
}

# Legacy fixed workspaces that are actually present. Printed one per line.
appliance_ws_list_legacy_scratch() {
  local legacy dir
  appliance_ws_init
  for legacy in "${APPLIANCE_WS_LEGACY_SCRATCH[@]}"; do
    dir="${APPLIANCE_WS_ROOT}/${legacy}"
    [ -d "$dir" ] && [ ! -L "$dir" ] && printf '%s\n' "$dir"
  done
  return 0
}

# Removes ONE legacy fixed workspace, by its exact known name and no other.
# Deliberately a separate primitive from appliance_ws_rm_run: this one takes
# no caller-supplied path at all, only an index into the list above, so there
# is nothing for a caller to redirect.
appliance_ws_rm_legacy_scratch() {
  local wanted="$1" legacy dir real root
  appliance_ws_init
  root="$(appliance_ws_canonical "$APPLIANCE_WS_ROOT")"
  for legacy in "${APPLIANCE_WS_LEGACY_SCRATCH[@]}"; do
    [ "$legacy" = "$wanted" ] || continue
    dir="${APPLIANCE_WS_ROOT}/${legacy}"
    real="$(appliance_ws_canonical "$dir")"
    # The canonical path must still be the one the name describes: a symlink
    # planted at work/ resolves elsewhere and is refused, not followed.
    [ "$real" = "${root}/${legacy}" ] || appliance_ws_refuse_delete "$dir" \
      "It does not resolve to ${root}/${legacy}."
    [ -L "$dir" ] && appliance_ws_refuse_delete "$dir" "It is a symbolic link."
    [ -d "$real" ] || return 0
    appliance_ws_release_run_resources "$real"

    # Root-owned content is the normal case here: these directories were
    # written by privileged builds. Rather than widen the privileged deleter
    # to reach the builder root — where cache/, deps/, payloads/ and output/
    # also live — the directory is RENAMED into runs/ first.
    #
    # A rename needs write permission on the PARENT, which the operator has
    # because the operator owns the builder root. It moves no bytes, and what
    # arrives in runs/ is then removed by the one primitive that already
    # exists for exactly that, whose privileged half mounts runs/ and nothing
    # else.
    mkdir -p "$APPLIANCE_WS_RUNS" || return 1
    local parked
    parked="$(mktemp -du "${APPLIANCE_WS_RUNS}/legacy-${legacy//\//-}.XXXXXXXX")" || return 1
    mv -- "$real" "$parked" || {
      app_warn "Could not move ${dir} into run scratch to remove it"
      return 1
    }
    appliance_ws_rm_run "$parked"
    return $?
  done
  appliance_ws_refuse_delete "$wanted" \
    "'${wanted}' is not one of this builder's legacy scratch directories."
}

# readlink -f without requiring the leaf to exist, and without ever printing
# a partially resolved path: a cleanup decision made on half a resolution is
# a cleanup decision made on a guess.
appliance_ws_canonical() {
  local path="$1"
  [ -n "$path" ] || return 1
  readlink -m -- "$path" 2>/dev/null
}

# ══ The safe delete boundary ═══════════════════════════════════
#
# ONE primitive, and it deletes exactly one kind of thing: a run directory
# directly under this builder root's runs/. Not a generic "remove a path",
# not a privileged rm helper with a nice name — those are the shapes that
# eventually delete somebody's home directory.
#
# Everything below must hold before a single byte is unlinked:
#
#   * the canonical target is strictly below the canonical runs root;
#   * it is EXACTLY one component below it, so no path inside a run can be
#     handed in and no ancestor can;
#   * its name is a run name this builder generates;
#   * it is a real directory, not a symlink (a symlink here resolves
#     elsewhere and is refused rather than followed);
#   * it is none of the protected roots, checked by canonical path.
#
# rm -rf itself never traverses symlinks, so a symlink planted INSIDE a run
# directory removes the link and never the target. That is a property of rm,
# and appliance_ws_rm_run is tested for it rather than trusting the sentence.
APPLIANCE_WS_RUN_NAME_RE='^[a-z][a-z0-9]*-[a-z0-9][a-z0-9._-]*\.[A-Za-z0-9]{8,}$'

# The paths that must survive every cleanup this repository can perform.
# Printed one per line so the tests can enumerate them instead of restating
# the list and drifting from it.
appliance_ws_protected_roots() {
  appliance_ws_init
  local root; root="$(appliance_ws_canonical "$APPLIANCE_WS_ROOT")"
  printf '%s\n' /
  [ -n "${HOME:-}" ] && appliance_ws_canonical "$HOME"
  [ -n "${REPO_ROOT:-}" ] && appliance_ws_canonical "$REPO_ROOT"
  appliance_ws_canonical "$(dirname "$root")"
  appliance_ws_canonical "$(appliance_ws_toolchain_dir)"
  printf '%s\n' "$root" "${root}/cache" "${root}/deps" "${root}/payloads" \
    "${root}/output" "${root}/state" "${root}/runs"
}

appliance_ws_refuse_delete() {
  local target="$1" why="$2"
  app_fail \
    "Refusing to delete ${target}" \
    "${why}

  Appliance cleanup removes exactly one kind of object: a run directory
  directly under ${APPLIANCE_WS_RUNS}. Nothing else, ever." \
    "This is a lifecycle bug — report it rather than deleting the path by hand."
}

# Removes ONE run directory. Returns 0 on success; fails closed and loudly on
# anything it cannot prove it owns.
appliance_ws_rm_run() {
  local target="$1" real runs protected name
  appliance_ws_init
  [ -n "$target" ] || appliance_ws_refuse_delete "(empty path)" "No path was given."

  real="$(appliance_ws_canonical "$target")" || appliance_ws_refuse_delete \
    "$target" "The path could not be resolved."
  runs="$(appliance_ws_canonical "$APPLIANCE_WS_RUNS")"

  # Protected roots first, by canonical path, so that a symlink or a ".."
  # that resolves onto one of them is refused before anything else is asked.
  while IFS= read -r protected; do
    [ -n "$protected" ] || continue
    [ "$real" = "$protected" ] && appliance_ws_refuse_delete "$real" \
      "That is a protected lifecycle root."
  done < <(appliance_ws_protected_roots)

  case "$real" in
    "${runs}"/*) ;;
    *) appliance_ws_refuse_delete "$real" \
         "It resolves outside the run-scratch root ${runs}." ;;
  esac

  name="${real#"${runs}/"}"
  case "$name" in
    */*) appliance_ws_refuse_delete "$real" \
           "It is inside a run directory rather than being one. Cleanup removes whole runs." ;;
  esac
  [[ "$name" =~ $APPLIANCE_WS_RUN_NAME_RE ]] || appliance_ws_refuse_delete "$real" \
    "'${name}' is not a name this builder generates for a run directory."

  # A symlink AT the run's own path resolves somewhere else entirely; the
  # canonical check above already refused it, and this refuses the case where
  # the link points back inside runs/ and would otherwise look legitimate.
  [ -L "$target" ] && appliance_ws_refuse_delete "$target" \
    "A run directory is a directory. This is a symbolic link."

  [ -e "$real" ] || return 0
  [ -d "$real" ] || appliance_ws_refuse_delete "$real" "It is not a directory."

  # Anything this run left mounted or attached is released first — by
  # ownership, never by pattern. Deleting the backing file of a live loop
  # device leaves the kernel writing into a file nobody can name.
  appliance_ws_release_run_resources "$real"

  rm -rf -- "$real" 2>/dev/null && return 0

  # Root-owned content from a privileged run. The narrow privileged path
  # handles it; there is deliberately no sudo here.
  appliance_ws_rm_run_privileged "$name"
}

# ── Mounts and loop devices belonging to one run ───────────────
# Ownership is proved from the kernel's own records, never from a name that
# merely looks like ours:
#
#   a mount is this run's if its mount point is inside this run directory;
#   a loop device is this run's if its BACKING FILE is inside it.
#
# There is no "this loop looks old" and no "the path contains nodegarden".
appliance_ws_release_run_resources() {
  local run="$1" mnt lo
  # Deepest first, so a bind inside the rootfs is released before the rootfs.
  while IFS= read -r mnt; do
    [ -n "$mnt" ] || continue
    app_info "Releasing mount left by an interrupted run: ${mnt}"
    umount "$mnt" 2>/dev/null || umount -f "$mnt" 2>/dev/null || \
      app_warn "Could not unmount ${mnt}"
  done < <(appliance_ws_run_mounts "$run" | LC_ALL=C sort -r)

  while IFS= read -r lo; do
    [ -n "$lo" ] || continue
    app_info "Detaching loop device left by an interrupted run: ${lo}"
    losetup -d "$lo" 2>/dev/null || app_warn "Could not detach ${lo}"
  done < <(appliance_ws_run_loops "$run")
}

appliance_ws_run_mounts() {
  local run="$1" target
  command -v findmnt >/dev/null 2>&1 || return 0
  while IFS= read -r target; do
    [ -n "$target" ] || continue
    case "$target" in
      "$run"|"${run}"/*) printf '%s\n' "$target" ;;
    esac
  done < <(findmnt -rn -o TARGET 2>/dev/null || true)
}

appliance_ws_run_loops() {
  local run="$1" name backing real
  for name in /sys/block/loop*; do
    [ -r "${name}/loop/backing_file" ] || continue
    backing="$(cat "${name}/loop/backing_file" 2>/dev/null)" || continue
    case "$backing" in *" (deleted)") backing="${backing% (deleted)}" ;; esac
    real="$(appliance_ws_canonical "$backing")"
    case "$real" in
      "${run}"/*) printf '/dev/%s\n' "$(basename "$name")" ;;
    esac
  done
}

# ── Root-owned run scratch ─────────────────────────────────────
# A privileged build writes root-owned files into its own run directory. An
# unprivileged operator cannot unlink them and this machine has no
# passwordless sudo, so the ONE thing that can is the pinned Builder — the
# same frozen object the build itself runs in.
#
# The contract is deliberately narrow enough that it cannot become a
# privileged rm utility:
#
#   * the exact A1 Builder is verified first, by its config digest and
#     ordered diff_ids, exactly as a build verifies it;
#   * --pull=never, --network=none: it fetches nothing and reaches nothing;
#   * the ONLY host path mounted is runs/ — not the builder root, not the
#     toolchain, not the repository, not $HOME;
#   * the argument is a run NAME, never a host path, so there is no host path
#     for a caller to redirect;
#   * the name is re-validated inside the container against the same pattern,
#     and the container refuses anything containing a slash or a "..".
#
# It therefore cannot express "delete ~/.cache/nodegarden/toolchain": that
# path is not mounted, cannot be reached from runs/, and cannot be named.
appliance_ws_rm_run_privileged() {
  local name="$1" runs handle
  appliance_ws_init
  runs="$(appliance_ws_canonical "$APPLIANCE_WS_RUNS")"
  [[ "$name" =~ $APPLIANCE_WS_RUN_NAME_RE ]] || appliance_ws_refuse_delete "$name" \
    "'${name}' is not a run name."

  if [ "$(id -u)" -eq 0 ]; then
    rm -rf -- "${runs:?}/${name:?}" && return 0
    app_warn "Could not remove ${runs}/${name} even as root"
    return 1
  fi

  command -v docker >/dev/null 2>&1 || {
    app_warn "Run scratch ${name} is root-owned and Docker is not available to remove it"
    app_warn "  sudo rm -rf ${runs}/${name}"
    return 1
  }
  handle="$(appliance_builder_runtime_handle 2>/dev/null)" || {
    app_warn "Run scratch ${name} is root-owned and the pinned builder is unavailable to remove it"
    app_warn "  ./scripts/appliance/acquire-appliance-builder.sh"
    return 1
  }

  docker run --rm --pull=never --network=none \
    -v "${runs}:/runs" \
    --entrypoint /bin/sh "$handle" -c '
      set -eu
      name="$1"
      case "$name" in
        */*|.|..|"") echo "refusing $name" >&2; exit 2 ;;
      esac
      [ -d "/runs/$name" ] || exit 0
      rm -rf -- "/runs/$name"
    ' _ "$name" >/dev/null 2>&1 || {
      app_warn "The pinned builder could not remove root-owned run scratch ${name}"
      return 1
    }
  return 0
}

# ══ Locking ════════════════════════════════════════════════════
#
# flock, on a file descriptor this process holds. The kernel owns the lock,
# so it is released when the process dies for ANY reason — including SIGKILL,
# which no trap survives. A stale lock FILE therefore never blocks anything:
# what blocks is a live holder, and only while it lives.
#
# Deliberately NOT a PID file. A PID file that outlives its writer has to be
# adjudicated by whoever finds it, which is exactly the "is this stale?"
# guess that produces two builds in one workspace.
#
# The fd is not close-on-exec, so a dispatcher that exec's `docker run` keeps
# the lock for the container's whole life and drops it when the container
# exits.
APPLIANCE_WS_LOCK_HELD=""
appliance_ws_lock() {
  local name="$1" what="${2:-this operation}" file
  appliance_ws_init

  # One lock per process. Re-opening fd 9 would silently drop the first lock
  # while the caller believed it still held both, which is a worse failure
  # than refusing: no entry point in this repository takes two, and one that
  # needed to would need a design rather than a reused descriptor.
  [ -z "$APPLIANCE_WS_LOCK_HELD" ] || app_fail \
    "This process already holds the ${APPLIANCE_WS_LOCK_HELD} lock" \
    "It was asked for ${name} as well. One operation takes one lock, because the descriptor that holds it is a single fixed one." \
    "This is a lifecycle bug — report it."

  mkdir -p "$APPLIANCE_WS_LOCKS" 2>/dev/null || true
  file="${APPLIANCE_WS_LOCKS}/${name}.lock"

  command -v flock >/dev/null 2>&1 || app_fail \
    "flock is not available, and this operation will not run unserialised" \
    "Two Appliance operations sharing a workspace can silently produce an artifact neither of them describes." \
    "Install util-linux."

  exec 9>>"$file" || app_fail "Could not open the lock file ${file}" "" ""
  if ! flock -n 9; then
    exec 9>&-
    app_fail \
      "Another Appliance operation holds the ${name} lock" \
      "${what} mutates state this machine has exactly one of. Two at once is how one run's workspace becomes another run's input, so the second one refuses rather than racing." \
      "Wait for it to finish, or find it:
      ./scripts/appliance/manage-storage.sh status"
  fi
  APPLIANCE_WS_LOCK_HELD="$name"
}

# ══ Run identity and ownership ═════════════════════════════════
#
# A run marker is LOCAL OPERATIONAL STATE. It never travels with an artifact,
# it is not build evidence, and nothing in a canonical manifest is derived
# from it. It exists to answer exactly one question at the start of the next
# run: is this directory somebody's live workspace, provably nobody's, or
# something I cannot account for?
#
# PID alone is never proof — PIDs are reused. The marker records the boot id,
# the PID, and that PID's own start time, and ownership is asserted only when
# all three still agree.
APPLIANCE_WS_RUN_MARKER=".ng-run"
APPLIANCE_WS_RUN_SCHEMA="nodegarden/appliance-run/1"

appliance_ws_boot_id() {
  cat /proc/sys/kernel/random/boot_id 2>/dev/null || echo unknown
}

appliance_ws_pid_starttime() {
  local pid="$1"
  awk '{ print $22 }' "/proc/${pid}/stat" 2>/dev/null || true
}

# Creates a fresh, provably unique run directory and its marker. mktemp -d
# guarantees the name has never been used by a run this kernel is still
# hosting; the marker says who is using it now.
appliance_ws_new_run() {
  local operation="$1" target="$2" dir
  appliance_ws_init
  mkdir -p "$APPLIANCE_WS_RUNS" || app_fail \
    "Could not create the run-scratch root ${APPLIANCE_WS_RUNS}" "" ""
  dir="$(mktemp -d "${APPLIANCE_WS_RUNS}/${operation}-${target}.XXXXXXXX")" || app_fail \
    "Could not create a run workspace under ${APPLIANCE_WS_RUNS}" "" ""

  {
    printf 'schema=%s\n'       "$APPLIANCE_WS_RUN_SCHEMA"
    printf 'operation=%s\n'    "$operation"
    printf 'target=%s\n'       "$target"
    printf 'boot_id=%s\n'      "$(appliance_ws_boot_id)"
    printf 'pid=%s\n'          "$$"
    printf 'pid_starttime=%s\n' "$(appliance_ws_pid_starttime "$$")"
    printf 'created_utc=%s\n'  "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  } > "${dir}/${APPLIANCE_WS_RUN_MARKER}"
  chmod 0644 "${dir}/${APPLIANCE_WS_RUN_MARKER}" 2>/dev/null || true

  printf '%s\n' "$dir"
}

# Reads one field out of a marker. No `source`: a marker is data.
appliance_ws_run_field() {
  local dir="$1" key="$2"
  sed -n "s/^${key}=//p" "${dir}/${APPLIANCE_WS_RUN_MARKER}" 2>/dev/null | head -1
}

# Marks a finished run as deliberately preserved. A kept workspace is a
# developer's evidence, so it is not swept up by the next build's reaper —
# but it is still never reused, and it is still collectable on request.
appliance_ws_keep_run() {
  local dir="$1"
  [ -f "${dir}/${APPLIANCE_WS_RUN_MARKER}" ] || return 0
  printf 'kept=yes\n' >> "${dir}/${APPLIANCE_WS_RUN_MARKER}"
}

# live      — a process that still matches the marker is using it
# kept      — finished, and deliberately preserved for debugging
# stale     — provably nobody's: different boot, dead PID, or a reused PID
# unowned   — no marker, or one this version cannot read: FAIL CLOSED
appliance_ws_run_state() {
  local dir="$1" schema boot pid start now_boot now_start
  [ -f "${dir}/${APPLIANCE_WS_RUN_MARKER}" ] || { printf 'unowned\n'; return 0; }
  schema="$(appliance_ws_run_field "$dir" schema)"
  [ "$schema" = "$APPLIANCE_WS_RUN_SCHEMA" ] || { printf 'unowned\n'; return 0; }

  # Asked before liveness, because a kept workspace's process has by
  # definition exited: it was marked on the way out.
  [ "$(appliance_ws_run_field "$dir" kept)" = "yes" ] && { printf 'kept\n'; return 0; }

  boot="$(appliance_ws_run_field "$dir" boot_id)"
  pid="$(appliance_ws_run_field "$dir" pid)"
  start="$(appliance_ws_run_field "$dir" pid_starttime)"
  [ -n "$boot" ] && [ -n "$pid" ] || { printf 'unowned\n'; return 0; }

  now_boot="$(appliance_ws_boot_id)"
  # A registration-free fact: process identifiers mean nothing across a
  # reboot, so a marker from another boot describes a process that cannot
  # exist. This is the common case after a power cut.
  [ "$boot" = "$now_boot" ] || { printf 'stale\n'; return 0; }
  [ -d "/proc/${pid}" ] || { printf 'stale\n'; return 0; }
  now_start="$(appliance_ws_pid_starttime "$pid")"
  [ -n "$start" ] && [ "$start" != "$now_start" ] && { printf 'stale\n'; return 0; }
  printf 'live\n'
}

# Every run directory, one per line, with its state. Read-only.
appliance_ws_list_runs() {
  local dir
  appliance_ws_init
  [ -d "$APPLIANCE_WS_RUNS" ] || return 0
  for dir in "${APPLIANCE_WS_RUNS}"/*; do
    [ -d "$dir" ] || continue
    [ -L "$dir" ] && continue
    printf '%s\t%s\n' "$(appliance_ws_run_state "$dir")" "$dir"
  done
}

# Run at the start of every mutating operation, under the operation's lock.
#
# Stale scratch is removed rather than reported, because ownership has been
# PROVED: a different boot id, or a PID that is gone. Anything ambiguous is
# left alone and named, and the operation continues — an unreadable directory
# next door is not a reason to refuse a build, but it is a reason never to
# touch it.
appliance_ws_reap_stale_runs() {
  local state dir reaped=0 unowned=0
  while IFS=$'\t' read -r state dir; do
    [ -n "$dir" ] || continue
    case "$state" in
      stale)
        app_info "Reclaiming scratch from an interrupted run: $(basename "$dir")"
        appliance_ws_rm_run "$dir" && reaped=$((reaped + 1)) || true
        ;;
      kept)
        app_info "Keeping preserved debug workspace: $(basename "$dir")"
        ;;
    unowned)
        app_warn "Unaccounted directory in run scratch: $(basename "$dir")"
        unowned=$((unowned + 1))
        ;;
    esac
  done < <(appliance_ws_list_runs)
  [ "$reaped" -eq 0 ] || app_ok "Reclaimed ${reaped} interrupted run workspace(s)"
  if [ "$unowned" -gt 0 ]; then
    app_warn "${unowned} run director(ies) carry no readable ownership marker and were left alone."
    app_warn "Inspect them with: ./scripts/appliance/manage-storage.sh status"
  fi
}

# ══ Free space ═════════════════════════════════════════════════
#
# Derived from what this build actually needs, never from a round number
# somebody remembered:
#
#   the decompressed working image  (the pinned base, grown to the target)
# + the compressed artifact         (worst case: no compression at all)
# + a stated margin for filesystem metadata and the staging directory
#
# The base image's decompressed size is a property of the pinned upstream and
# is stated in its definition; the growth is what --target-free-mb asked for.
# If the definition states no size, this reports that it cannot derive a
# figure rather than inventing one.
appliance_ws_required_mb() {
  local decompressed_mb="$1" target_free_mb="$2" margin_mb="${3:-1024}"
  [ -n "$decompressed_mb" ] && [ "$decompressed_mb" -gt 0 ] 2>/dev/null || return 1
  # The compressed artifact never exceeds the working image, and both exist at
  # once during compression. Counting it in full is the honest worst case.
  local working_mb=$(( decompressed_mb + target_free_mb ))
  printf '%s\n' $(( working_mb * 2 + margin_mb ))
}

appliance_ws_free_mb() {
  local probe="$1"
  while [ ! -d "$probe" ] && [ "$probe" != "/" ]; do probe="$(dirname "$probe")"; done
  df -Pk "$probe" 2>/dev/null | awk 'NR==2{print int($4/1024)}'
}

# ══ Payload selection ══════════════════════════════════════════
#
# THE FOOTGUN THIS REPLACES
#
# The payload builder's default output was one fixed, mutable directory:
# <root>/payload. Its name says nothing about what is in it, so "the payload"
# meant "whichever composition was assembled there last". On this machine
# that directory has held d3.3-049b474-dirty for weeks while every qualified
# image was built from a hand-made sibling, payload-clean-520fa81. Two
# directories, one of them qualified, and nothing in the path could tell them
# apart before admission.
#
# THE MODEL
#
# A payload is selected by IDENTITY, never by location:
#
#   --payload-id=<candidate>   resolve the candidate through identity.pin,
#                              then find the one payload in the store whose
#                              CONTENT hashes to that identity.
#
# Zero matches is a failure. Two matches is a failure. A directory that sits
# at the right path but hashes to something else is not a match, so a mutable
# path cannot vote. The store is a location of convenience; the pin is the
# authority, and it lives in Git.
#
# --payload=DIR survives for development, and is held to the same pin. What
# it no longer does is pass an unpinned composition on a warning.
appliance_ws_payload_store() {
  appliance_ws_init
  printf '%s\n' "$APPLIANCE_WS_PAYLOADS"
}

# Every payload directory the store offers, resolved through symlinks so an
# entry may be a link to where a snapshot already lives.
appliance_ws_payload_candidates() {
  local store entry real
  store="$(appliance_ws_payload_store)"
  [ -d "$store" ] || return 0
  for entry in "${store}"/*; do
    [ -d "$entry" ] || continue
    real="$(readlink -f "$entry")" || continue
    [ -f "${real}/${PAYLOAD_MANIFEST_NAME}" ] || continue
    printf '%s\n' "$real"
  done
}

# Resolves a candidate id to exactly one payload directory, by identity.
# Prints the directory on stdout. Every refusal is fatal: a release-capable
# build does not continue with an ambiguous payload.
#
# Closed Alpha Factory: a second argument is the identity the factory verified
# for an exact-commit candidate. It selects only where identity.pin is silent,
# and must agree with the pin where there is one — it never overrides a pin.
appliance_ws_resolve_payload_id() {
  local candidate="$1" factory_identity="${2:-}" pinned dir identity
  local -a matches=() seen=()

  if pinned="$(payload_identity_pinned "$candidate")"; then
    [ -z "$factory_identity" ] || [ "$factory_identity" = "$pinned" ] || app_fail \
      "The factory identity for ${candidate} contradicts identity.pin" \
      "Pinned: ${pinned}
  Factory: ${factory_identity}" ""
  elif [ -n "$factory_identity" ]; then
    pinned="$factory_identity"
  else
    app_fail \
    "No qualified payload is pinned for '${candidate}'" \
    "A payload is selected by identity, not by directory name. scripts/appliance/payload/identity.pin is the only place a qualified composition is written down, and it names no ${candidate}." \
    "Pin the composition deliberately, or name a directory with --payload=DIR."
  fi

  while IFS= read -r dir; do
    [ -n "$dir" ] || continue
    # The same directory reached through two store entries is one payload,
    # not an ambiguity.
    local already=0 s
    for s in ${seen[@]+"${seen[@]}"}; do [ "$s" = "$dir" ] && already=1; done
    [ "$already" -eq 1 ] && continue
    seen+=("$dir")
    identity="$(payload_identity "$dir" 2>/dev/null)" || continue
    [ "$identity" = "$pinned" ] && matches+=("$dir")
  done < <(appliance_ws_payload_candidates)

  [ "${#matches[@]}" -gt 0 ] || app_fail \
    "No payload in the store has the identity pinned for ${candidate}" \
    "Pinned identity: ${pinned}
  Searched:        $(appliance_ws_payload_store)
  A directory whose name says '${candidate}' but whose bytes hash to something else is a different payload, and is not selected. That is the whole point of selecting by identity." \
    "Assemble it, or publish the qualified snapshot into the store:
      scripts/appliance/manage-storage.sh adopt-payload <dir>"

  # Several entries CAN match, and that is not an ambiguity: they matched by
  # content, so they are the same payload reached through different names.
  # Sorted, so the choice is deterministic rather than directory-order.
  printf '%s\n' "${matches[@]}" | LC_ALL=C sort | head -1
}

# ── Admission: is this payload one the repository stands behind? ─
#
# Called by the build once the payload's identity has been MEASURED, whether
# it arrived through --payload-id or --payload=DIR. Both routes are held to
# the same rule, because the rule is about the composition and not about how
# it was named.
#
# Before D3.6.4 an unpinned payload passed on a warning, which is how a dirty
# candidate could be embedded in an image that nobody would afterwards be
# able to qualify. It now stops the build unless the caller says, explicitly,
# that this is development — and that opt-in is recorded in the manifest and
# visible in the artifact's own filename.
#
# Prints the admitted state: "pinned", "factory-bound" or "unpinned".
#
# "factory-bound" (Closed Alpha Factory): identity.pin names no such candidate,
# and the measured identity equals the one the factory verified against the
# owner-dispatched exact-commit candidate receipt. It is a separate state, not
# "pinned", so evidence never claims a Git pin that does not exist.
appliance_ws_admit_payload_identity() {
  local candidate="$1" identity="$2" allow_unqualified="${3:-0}" factory_identity="${4:-}" pinned

  if pinned="$(payload_identity_pinned "$candidate")"; then
    [ "$identity" = "$pinned" ] || app_fail \
      "The payload is not the composition this repository pinned for ${candidate}" \
      "Pinned:   ${pinned}
  This tree: ${identity}
  The payload verifies against its own manifest, so this is not corruption — it is a DIFFERENT payload wearing the same candidate id." \
      "Rebuild the payload, or record the new composition deliberately in scripts/appliance/payload/identity.pin."
    [ -z "$factory_identity" ] || [ "$factory_identity" = "$pinned" ] || app_fail \
      "The factory identity for ${candidate} contradicts identity.pin" "" ""
    printf 'pinned\n'
    return 0
  fi

  if [ -n "$factory_identity" ]; then
    [ "$identity" = "$factory_identity" ] || app_fail \
      "The payload is not the candidate the factory verified" \
      "Factory: ${factory_identity}
  This tree: ${identity}" \
      "The candidate changed after verification. Nothing is built from it."
    printf 'factory-bound\n'
    return 0
  fi

  [ "$allow_unqualified" = "1" ] || app_fail \
    "Payload candidate ${candidate} is not a qualified composition" \
    "Identity: ${identity}
  scripts/appliance/payload/identity.pin is where a qualified payload is
  written down, and it names no ${candidate}. The payload verifies against
  its own SHA256SUMS, so this is not corruption — it is a composition nothing
  outside itself vouches for, and an image built from one cannot be qualified
  as a release candidate." \
    "Pin it deliberately in identity.pin, or say that this is development:
      build-appliance-image.sh --unqualified-payload ..."
  printf 'unpinned\n'
}


# ══ Artifact-set staging ═══════════════════════════════════════
#
# POSIX has no multi-file transaction, and this file does not pretend
# otherwise. What it provides is an honest protocol with one visible
# transition:
#
#   stage all three members into a private directory INSIDE the output
#   directory (so every later rename is same-filesystem and therefore
#   atomic)  →  verify every member  →  rename them into place, with the
#   build evidence LAST.
#
# The evidence is the member that names the other two by digest, so until it
# lands there is no set claiming to be complete — a reader or a qualifier
# sees an image and a manifest that nothing binds, which is exactly what they
# are. A crash between renames leaves that honest partial state, never a set
# whose members disagree.
#
# The staging directory is dot-prefixed and named after the run that owns it,
# so a leftover one is identifiable and is not mistaken for an artifact.
APPLIANCE_WS_STAGING_PREFIX=".ng-staging."

appliance_ws_staging_dir() {
  printf '%s/%s%s\n' "$1" "$APPLIANCE_WS_STAGING_PREFIX" "$2"
}

# Removes ONE staging directory, held to the same shape of proof as a run
# directory: canonical, not a protected root, directly under the directory
# that was named, and carrying the staging prefix in its own basename.
appliance_ws_rm_staging() {
  local dir="$1" real parent base protected
  [ -n "$dir" ] || return 0
  real="$(appliance_ws_canonical "$dir")" || return 1
  base="$(basename "$real")"
  parent="$(dirname "$real")"

  case "$base" in
    "${APPLIANCE_WS_STAGING_PREFIX}"?*) ;;
    *) appliance_ws_refuse_delete "$real" \
         "Only a staging directory is removed here, and its name must begin with '${APPLIANCE_WS_STAGING_PREFIX}'." ;;
  esac
  case "$base" in
    */*|..|.) appliance_ws_refuse_delete "$real" "That is not a single directory name." ;;
  esac
  [ "$parent" != "$real" ] || appliance_ws_refuse_delete "$real" "It has no parent."

  while IFS= read -r protected; do
    [ -n "$protected" ] || continue
    [ "$real" = "$protected" ] && appliance_ws_refuse_delete "$real" \
      "That is a protected lifecycle root."
  done < <(appliance_ws_protected_roots)

  [ -e "$real" ] || return 0
  [ -L "$dir" ] && appliance_ws_refuse_delete "$dir" \
    "A staging directory is a directory. This is a symbolic link."
  [ -d "$real" ] || appliance_ws_refuse_delete "$real" "It is not a directory."
  rm -rf -- "$real"
}
