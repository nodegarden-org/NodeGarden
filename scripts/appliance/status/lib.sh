#!/usr/bin/env bash
#
# lib.sh — the NodeGarden Appliance status record, writer half.
#
# D4.0. This file owns the schema, the allow-list, the validators and the
# atomic writer for the appliance status record. It owns nothing else: no
# systemd, no HTTP, no recovery, no network, and no knowledge of what any
# particular state means to a product surface.
#
# Sourced, never executed.
#
# WHY BASH AND PYTHON BOTH EXIST
#
# The accepted D3.7 convergence worker is Bash, and it runs in the one place
# on the appliance where a new interpreter dependency is least welcome: the
# path that decides whether storage is safe to write to at all. So the WRITER
# is Bash, using nothing but the shell, coreutils and the same
# `mktemp`+`rename` discipline the accepted worker already proves correct.
#
# The reader is a separate Python module (status.py) because the eventual
# bootstrap service is Python and needs a read-model with precedence, not just
# a parser. Two implementations of one contract can drift, so the constants
# below are extracted and compared against Python's in
# hub/tests/test_appliance_status_contract.py. That conformance test is the
# thing that keeps them honest; if you add a field here, that test fails until
# Python agrees.
#
# NOTHING IN THIS FILE WRITES TO A REAL APPLIANCE PATH BY ITSELF. Every entry
# point takes its target path as an argument, so tests never touch /run or
# /var/lib.
#
# THREE PRODUCT INVARIANTS THIS FILE EXISTS TO ENFORCE
#
#   1. A record is data. It is parsed with an explicit allow-list, never
#      sourced and never eval'd, so a status file cannot run a command.
#   2. A partially written record is never visible. Publication is
#      whole-or-nothing through rename(2).
#   3. Failing to persist is reported to the caller, never swallowed. The
#      reader's job is to turn absence into `unknown`; this file's job is to
#      make sure absence is honest.

# ── Schema ─────────────────────────────────────────────────────
# shellcheck disable=SC2034  # read by the scripts that source this file
NG_STATUS_SCHEMA="nodegarden-appliance-status/1"

# ── Canonical paths ────────────────────────────────────────────
# Definitions only. Nothing here creates, opens or writes them: the callers
# pass a path explicitly so that a test can pass a temporary one.
#
# Volatile lives on tmpfs. That is the whole point — /run is writable when the
# root filesystem is read-only, which is precisely the failure this contract
# has to stay legible through.
# shellcheck disable=SC2034
NG_STATUS_VOLATILE_DIR="/run/nodegarden-appliance"
# shellcheck disable=SC2034
NG_STATUS_VOLATILE_PATH="/run/nodegarden-appliance/status"
# shellcheck disable=SC2034
NG_STATUS_PERSISTENT_DIR="/var/lib/nodegarden-appliance"
# shellcheck disable=SC2034
NG_STATUS_PERSISTENT_PATH="/var/lib/nodegarden-appliance/status"

# ── Allow-list ─────────────────────────────────────────────────
# An unknown key is refused rather than ignored. A misspelled DATA_SAFE must
# not silently become a record that claims nothing about data safety.
NG_STATUS_REQUIRED_KEYS=(
  SCHEMA STATE BOOT_ID UPDATED_UTC RETRYABLE ACTION_REQUIRED DATA_SAFE SOURCE
)
NG_STATUS_OPTIONAL_KEYS=(REASON DETAIL SINCE_UTC)

# ── Enumerations ───────────────────────────────────────────────
# Six top-level states. `unknown` is writable — a component may legitimately
# record that it has lost track — and is also what the reader synthesises when
# no valid current record exists.
NG_STATUS_STATES=(unknown preparing waiting starting ready failed)

# Reason codes are validated separately from the top-level state, because the
# two vocabularies change at different rates and for different reasons.
NG_STATUS_REASONS=(
  storage_growth_failed
  storage_io_failed
  storage_readonly
  network_unavailable
  payload_invalid
  docker_unavailable
  service_convergence_failed
  interrupted_initialization
)

NG_STATUS_ACTIONS=(none optional required)
NG_STATUS_BOOLEANS=(true false)
# DATA_SAFE has three values on purpose. "I do not know whether your data
# survived" is a distinct and honest answer, and collapsing it into `false`
# would make the appliance cry wolf on every unclassified fault.
NG_STATUS_TRISTATE=(true false unknown)
# Provenance. Which component asserted this record. The reader uses it to
# refuse to let history masquerade as current health.
NG_STATUS_SOURCES=(converge installer bootstrap recovery)

# ── Bounds ─────────────────────────────────────────────────────
# A status record is a fixed, small set of short values. Bounding both the
# whole file and each value keeps a reader's work constant no matter what is
# on disk, and keeps a "diagnostic" from becoming an arbitrary blob channel.
# shellcheck disable=SC2034
NG_STATUS_MAX_BYTES=4096
NG_STATUS_MAX_DETAIL=200
NG_STATUS_MAX_VALUE=64

# ── Small helpers ──────────────────────────────────────────────

ng_status_in_list() {
  local needle="$1"; shift
  local item
  for item in "$@"; do
    [ "$needle" = "$item" ] && return 0
  done
  return 1
}

ng_status_key_allowed() {
  ng_status_in_list "$1" "${NG_STATUS_REQUIRED_KEYS[@]}" "${NG_STATUS_OPTIONAL_KEYS[@]}"
}

# A value must be printable ASCII, single-line and untrimmed-clean. [:print:]
# under LC_ALL=C excludes every control character, which is what refuses
# newline and carriage-return injection outright rather than escaping it: a
# value that cannot be represented is a value this writer declines to write.
#
# ASCII-only is a ratified product rule, not an accident of the C locale.
# Every value in this record is machine diagnostic text -- enums, digests,
# timestamps, and a bounded DETAIL written for an operator or a log. None of it
# is localized human copy; that is derived later, by presentation layers, from
# STATE and REASON. So `Größe` is refused here on purpose, and the reader
# refuses it too. See P-1 in the D4.0 review.
ng_status_value_clean() {
  # `local LC_ALL=C` pins the character classes below to ASCII for the life of
  # this call and restores the caller's locale on return, so [:print:] means
  # the same thing here as Python's isascii()+isprintable() pair does in
  # status.py. Without it a UTF-8 locale would widen [:print:] and the two
  # implementations would disagree about what a clean value is.
  # shellcheck disable=SC2034  # consumed by bash's locale-aware [[ =~ ]] below
  local LC_ALL=C
  local value="$1"
  [[ ! "$value" =~ [^[:print:]] ]] || return 1
  [ "${value# }" = "$value" ] || return 1
  [ "${value% }" = "$value" ] || return 1
  return 0
}

# Strict RFC-3339-in-UTC, the exact shape `date -u +%Y-%m-%dT%H:%M:%SZ` emits
# and the shape the accepted converge worker already writes. Shape is checked
# by regex and the CALENDAR is checked by round-tripping through date(1), so
# 2026-02-30 is refused here exactly as Python's strptime refuses it. The two
# implementations have to agree on this or the conformance test fails.
#
# Ratified range is years 0001-9999. The four-digit shape gives the upper
# bound; year 0000 needs an explicit refusal because GNU date accepts and
# round-trips it while Python's datetime has MINYEAR = 1. Without this line the
# writer would emit a timestamp the reader discards. See P-2 in the D4.0 review.
ng_status_valid_timestamp() {
  local value="$1" back
  [[ "$value" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]] || return 1
  [ "${value:0:4}" != "0000" ] || return 1
  back="$(date -u -d "$value" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null)" || return 1
  [ "$back" = "$value" ]
}

# The kernel's boot id, canonical lowercase dashed UUID, exactly as
# /proc/sys/kernel/random/boot_id renders it.
ng_status_valid_boot_id() {
  [[ "$1" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]]
}

# Injectable so a test never reads the real kernel boot id.
ng_status_boot_id() {
  local path="${NG_STATUS_BOOT_ID_PATH:-/proc/sys/kernel/random/boot_id}" value
  [ -r "$path" ] || return 1
  IFS= read -r value < "$path" || return 1
  ng_status_valid_boot_id "$value" || return 1
  printf '%s\n' "$value"
}

# ── Field validation ───────────────────────────────────────────
# One function, every key. Both the writer and any future Bash reader go
# through it, so there is exactly one answer to "is this a legal value".
ng_status_valid_field() {
  local key="$1" value="$2"
  ng_status_value_clean "$value" || return 1
  case "$key" in
    DETAIL) [ "${#value}" -le "$NG_STATUS_MAX_DETAIL" ] || return 1 ;;
    *)      [ "${#value}" -le "$NG_STATUS_MAX_VALUE" ] || return 1 ;;
  esac
  case "$key" in
    SCHEMA)          [ "$value" = "$NG_STATUS_SCHEMA" ] ;;
    STATE)           ng_status_in_list "$value" "${NG_STATUS_STATES[@]}" ;;
    REASON)          ng_status_in_list "$value" "${NG_STATUS_REASONS[@]}" ;;
    ACTION_REQUIRED) ng_status_in_list "$value" "${NG_STATUS_ACTIONS[@]}" ;;
    RETRYABLE)       ng_status_in_list "$value" "${NG_STATUS_BOOLEANS[@]}" ;;
    DATA_SAFE)       ng_status_in_list "$value" "${NG_STATUS_TRISTATE[@]}" ;;
    SOURCE)          ng_status_in_list "$value" "${NG_STATUS_SOURCES[@]}" ;;
    BOOT_ID)         ng_status_valid_boot_id "$value" ;;
    UPDATED_UTC)     ng_status_valid_timestamp "$value" ;;
    SINCE_UTC)       ng_status_valid_timestamp "$value" ;;
    # Bounded and clean above. A DETAIL that is present must say something:
    # `DETAIL=` is neither "no detail" nor a detail, and a reader would have to
    # invent a meaning for it.
    DETAIL)          [ -n "$value" ] ;;
    *)               return 1 ;;
  esac
}

# ── Cross-field coherence ──────────────────────────────────────
# Three rules, all about refusing records that contradict themselves.
#
#   failed without a reason is an alarm with no diagnosis, and the product
#   cannot choose a sentence to show for it.
#
#   ready with a reason is a contradiction. Reason codes in this vocabulary
#   are all faults; a record saying the appliance was proven ready when it was
#   published cannot also name one. If it does, some writer forgot to clear a
#   field, and a reader would have to guess which half to believe.
#
#   unknown with DATA_SAFE=true or DATA_SAFE=false is a contradiction too (D-6
#   in the D4.0 final correction). `unknown` asserts nothing, so it cannot
#   assert that data is safe or that it is not; the only coherent DATA_SAFE is
#   `unknown`. The record is refused, never rewritten to `unknown`. The Python
#   reader enforces the same rule on its own, so a record that did not come
#   from this writer cannot slip past it.
#
# Usage: ng_status_coherent STATE REASON DATA_SAFE
ng_status_coherent() {
  local state="$1" reason="${2:-}" data_safe="${3:-}"
  case "$state" in
    failed)  [ -n "$reason" ] || return 1 ;;
    ready)   [ -z "$reason" ] || return 1 ;;
    unknown) [ "$data_safe" = unknown ] || return 1 ;;
  esac
  return 0
}

# ── Writer ─────────────────────────────────────────────────────
# Usage: ng_status_write PATH KEY=VALUE [KEY=VALUE ...]
#
# SCHEMA is supplied by this function and must not be passed in: a caller that
# could choose its own schema string could forge a version it does not
# implement.
#
# Exit codes are the interface. They are distinct because the caller has to be
# able to tell "you asked for something illegal" from "the disk refused",
# and because ng_status_publish below routes on exactly that difference.
#
#   0   published
#   2   validation refused (including a missing PATH); nothing was written
#   3   the filesystem refused; nothing was published
#
# Both non-zero codes are real failures, so under `set -e` a plain call ending
# the caller on 2 or 3 is correct. What this function must never do is die
# part-way through on its own; every step that can fail is tested explicitly.
#
# Publication is atomic. The record is written whole to a dot-prefixed sibling
# temporary and only ever appears under its real name through rename(2), so a
# reader sees the complete previous record or the complete new one and never a
# half-written one. A temporary that cannot be completed is removed rather
# than published, and its name is not one a reader looks for.
ng_status_write() {
  [ "$#" -ge 1 ] || return 2
  local path="$1"; shift
  local dir tmp arg key value line idx body chunk
  local state="" reason="" data_safe=""
  local -a keys=() values=()

  [ -n "$path" ] || return 2

  # A status file is a file. If something replaced it with a symlink, writing
  # through that link would let whoever placed it choose the destination, and
  # this writer may run as root. Refuse rather than follow.
  [ ! -L "$path" ] || return 3

  # A directory at the destination is the one shape that used to produce a
  # LIE: `mv -f tmp somedir` moves the temporary INTO the directory and exits
  # 0, so the writer reported success while publishing nothing and abandoning
  # a temporary inside. Refusing early is the clear failure; `mv -T` below is
  # the belt to this braces, and closes the same window if the directory
  # appears after this check. See W-1 in the D4.0 review.
  [ ! -d "$path" ] || return 3

  for arg in "$@"; do
    [[ "$arg" =~ ^([A-Z][A-Z0-9_]*)=(.*)$ ]] || return 2
    key="${BASH_REMATCH[1]}"; value="${BASH_REMATCH[2]}"
    [ "$key" = SCHEMA ] && return 2
    ng_status_key_allowed "$key" || return 2
    # A duplicate key is a record with two answers. Refuse it here rather
    # than letting last-write-wins pick one silently.
    for line in "${keys[@]+"${keys[@]}"}"; do
      [ "$line" = "$key" ] && return 2
    done
    ng_status_valid_field "$key" "$value" || return 2
    [ "$key" = STATE ] && state="$value"
    [ "$key" = REASON ] && reason="$value"
    [ "$key" = DATA_SAFE ] && data_safe="$value"
    keys+=("$key"); values+=("$value")
  done

  for key in "${NG_STATUS_REQUIRED_KEYS[@]}"; do
    [ "$key" = SCHEMA ] && continue
    ng_status_in_list "$key" "${keys[@]+"${keys[@]}"}" || return 2
  done
  ng_status_coherent "$state" "$reason" "$data_safe" || return 2

  dir="$(dirname -- "$path")"
  [ -d "$dir" ] || return 3
  tmp="$(mktemp "${dir}/.status.XXXXXX" 2>/dev/null)" || return 3

  # The whole record is rendered into memory first and written by a single
  # printf. One write, one status: a partially rendered record cannot report
  # success, and there is no redirection block whose failure could be mistaken
  # for the caller's.
  printf -v body 'SCHEMA=%s\n' "$NG_STATUS_SCHEMA"
  for idx in "${!keys[@]}"; do
    printf -v chunk '%s=%s\n' "${keys[$idx]}" "${values[$idx]}"
    body+="$chunk"
  done

  printf '%s' "$body" > "$tmp" 2>/dev/null || {
    rm -f -- "$tmp" 2>/dev/null || true
    return 3
  }

  chmod 0644 -- "$tmp" 2>/dev/null || {
    rm -f -- "$tmp" 2>/dev/null || true
    return 3
  }

  # Best effort durability before the rename. `sync FILE` is coreutils and is
  # present wherever the rest of this system already assumes coreutils. A
  # kernel or filesystem that will not sync one file is not a reason to refuse
  # to publish a record that is otherwise complete, so this does not gate.
  #
  # The containing directory is deliberately NOT synced. The persistent tier is
  # best-effort history by contract, the volatile tier is tmpfs where the
  # question does not arise, and D4.2 will write a record on every state
  # transition -- an fsync of the state directory on each one is exactly the
  # write amplification an SD card does not need. Recorded as N-1 in the D4.0
  # review; a durability guarantee, if one is ever wanted, belongs in the
  # contract first.
  sync -- "$tmp" 2>/dev/null || true

  # -T (--no-target-directory) is what makes success mean what it says: the
  # destination PATH is replaced, or nothing is. Without it a directory at the
  # destination silently absorbs the temporary and mv still exits 0.
  #
  # It also does the right thing if the destination is a symlink planted
  # between the -L check above and this line: rename(2) replaces the link
  # itself rather than writing through it, so that TOCTOU window (N-3) cannot
  # be used to redirect a write.
  mv -f -T -- "$tmp" "$path" 2>/dev/null || {
    rm -f -- "$tmp" 2>/dev/null || true
    return 3
  }
  return 0
}

# ── Publish to both tiers ──────────────────────────────────────
# Usage: ng_status_publish VOLATILE_PATH PERSISTENT_PATH KEY=VALUE ...
#
# The volatile record is the current-boot observation. It lives on tmpfs, so it
# is the one that can still be written when the root filesystem has gone
# read-only, and it is the only thing this function's exit status is about. The
# persistent record is history, and history is allowed to fail.
#
# The asymmetry is the point. A persistent write that fails must never
# downgrade a volatile write that succeeded, because the boot that most needs
# a status record is the boot least able to store one durably.
#
#   0   the current-boot (volatile) record was published
#   2   validation refused; nothing written anywhere
#   3   the volatile write failed; nothing was published
#
# SAFE AS A PLAIN CALL UNDER `set -euo pipefail` (W-2 in the D4.0 correction).
# The accepted convergence worker runs with errexit, and an earlier revision
# returned 10 for "volatile written, persistent refused". A plain call could not
# survive that: the worker died at the very moment the record it had just
# published explained what was wrong. So the partial success returns 0, and
# every internal write is made inside a conditional so errexit never fires in
# here either. A caller never needs `|| true`.
#
# A partial success is still not reported as a full one. Every call sets
#
#   NG_STATUS_HISTORY   persisted      both tiers written
#                       not_persisted  volatile written, persistent refused;
#                                      one warning line also goes to stderr
#                       not_requested  PERSISTENT_PATH was empty
#                       not_attempted  the volatile tier was not published
#
# and the published volatile record is never rolled back.
# shellcheck disable=SC2034  # NG_STATUS_HISTORY is read by the caller
ng_status_publish() {
  NG_STATUS_HISTORY=not_attempted
  # Missing arguments are a refused request, not an unbound-variable abort of
  # the caller's shell under `set -u`.
  [ "$#" -ge 2 ] || return 2
  local volatile="$1" persistent="$2" rc=0
  shift 2

  ng_status_write "$volatile" "$@" || return $?

  if [ -z "$persistent" ]; then
    NG_STATUS_HISTORY=not_requested
    return 0
  fi

  if ng_status_write "$persistent" "$@"; then
    NG_STATUS_HISTORY=persisted
  else
    rc=$?
    NG_STATUS_HISTORY=not_persisted
    printf 'nodegarden-appliance-status: WARNING: current-boot record published at %s; history not persisted at %s (write status %s)\n' \
      "$volatile" "$persistent" "$rc" >&2 || true
  fi
  return 0
}
