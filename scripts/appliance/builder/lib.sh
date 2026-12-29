#!/usr/bin/env bash
#
# builder/lib.sh — how an Appliance entry point gets a builder to run in.
#
# Sourced by every script that dispatches work into the privileged runner:
#
#   build-appliance-image.sh          builds the image
#   qualify-appliance-image.sh        qualifies one
#   acquire-appliance-dependencies.sh writes the dependency lock
#   deps/prove-offline-install.sh     proves the frozen transaction installs
#
# It is deliberately one file, for the same reason deps/lib.sh is: "which
# builder is this Appliance allowed to be built by" is a question that must
# have exactly one answer, and an answer living in four scripts is an answer
# that can disagree with itself. Before D3.6.2 it did live in four scripts —
# four copies of `docker build -t nodegarden/appliance-builder:1` — and every
# one of them constructed a fresh toolchain out of whatever Debian was
# serving that afternoon.
#
# THE RULE THIS FILE EXISTS TO ENFORCE
#
#   Normal image transformation never constructs its own toolchain.
#
# Building an image and building the thing that builds images are different
# acts with different provenance requirements, and collapsing them is how a
# build ends up unable to say what produced it. Acquiring a builder is now an
# explicit, separate command:
#
#   ./scripts/appliance/acquire-appliance-builder.sh
#
# WHAT IS AND IS NOT DECIDED HERE
#
# The identity model — config digest plus ordered rootfs diff_ids, and why
# `docker image inspect .Id`, the tag and the archive hash are all refused as
# identity — lives in builder.py, which is where the comparison happens. This
# file is the shell adapter: it turns a verified builder into something
# `docker run` can be handed, and turns a refusal into a message a developer
# can act on.
#
# Sourced, never executed.

# ── Location ───────────────────────────────────────────────────
APPLIANCE_BUILDER_LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APPLIANCE_BUILDER_PY="${APPLIANCE_BUILDER_LIB_DIR}/builder.py"
# shellcheck disable=SC2034  # read by acquire-appliance-builder.sh
APPLIANCE_BUILDER_PIN="${APPLIANCE_BUILDER_LIB_DIR}/appliance-builder.pin.json"

# The reference a candidate builder is looked for under. Overridable ONLY so
# that the fault-path tests can point production code at a throwaway tag; an
# override changes where this looks, never what it demands, so a wrong
# builder under any name still fails the pin.
APPLIANCE_BUILDER_IMAGE="${NG_APPLIANCE_BUILDER_IMAGE:-nodegarden/appliance-builder:1}"

# ── The gate ───────────────────────────────────────────────────
# Emits the verified builder's immutable local handle on stdout, and nothing
# else on stdout — callers capture it in a command substitution. Diagnostics
# go to stderr. Returns non-zero if there is no builder, or the wrong one.
#
# There is no fallback here on purpose. Not an auto-build, not an auto-pull,
# not a warn-and-continue: every one of those turns "the toolchain is wrong"
# into "the toolchain is now silently something else", which is the failure
# this whole boundary exists to make impossible.
appliance_builder_runtime_handle() {
  local -a record_args=()
  [ -n "${1:-}" ] && record_args=("--record=$1")
  python3 "$APPLIANCE_BUILDER_PY" verify --quiet \
    --image="$APPLIANCE_BUILDER_IMAGE" "${record_args[@]+"${record_args[@]}"}"
}

# The dispatch-time wrapper: verify, announce, and hand back the handle.
#
# Used as:
#
#   handle="$(appliance_builder_prepare)" || exit 1
#   exec docker run --pull=never ... "$handle" ...
#
# The HANDLE is what the caller must run — never the tag it was found under.
# Re-resolving the tag after verification would reopen exactly the window the
# verification closed: check one object, execute another.
#
# stdout carries the handle and nothing else, so the progress lines go to
# stderr alongside the verifier's own diagnostics. On refusal the verifier
# has already explained what was expected and what was found; this adds the
# one thing it cannot know, which is that the caller is now giving up.
# D3.6.2D: an optional record path. Given one, the SAME verification that
# produces the handle also writes down what it measured, and the build's
# evidence names the object that ran instead of the object the pin asked for.
# The record is a by-product of the gate, never a second run of it: verifying
# twice to produce evidence would be two answers waiting to disagree, and the
# artifact would carry the one that was not used.
appliance_builder_prepare() {
  local record="${1:-}" handle
  app_step "Builder toolchain" >&2
  if ! handle="$(appliance_builder_runtime_handle "$record")"; then
    app_warn "This build does not construct a builder. Make the pinned one available:"
    app_warn "  ./scripts/appliance/acquire-appliance-builder.sh"
    return 1
  fi
  app_ok "Pinned builder verified" >&2
  app_dim "  ${handle}" >&2
  printf '%s\n' "$handle"
}

# Where preserved builder objects live: outside Git, content-addressed by the
# builder's own config digest. Large immutable objects are never checked in —
# the same rule the frozen .deb closure follows.
appliance_builder_store_path() {
  python3 "$APPLIANCE_BUILDER_PY" store-path
}
