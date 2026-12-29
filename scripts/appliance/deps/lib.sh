#!/usr/bin/env bash
#
# deps/lib.sh — shared machinery for the Appliance dependency lock.
#
# Sourced by BOTH sides of the acquisition/build boundary:
#
#   acquire-appliance-dependencies.sh   writes a lock (network allowed)
#   stages.sh                           consumes one (no public network)
#
# It is deliberately one file. The constants below — which key, which
# keyring path, which repository — are the answer to "what is this Appliance
# allowed to install from", and an answer that exists in two places is an
# answer that can disagree with itself.
#
# Nothing here executes a lock file. The lock is JSON, read by
# ./inputs.py, and the object store is addressed by content.

# ── Reviewed repository trust ──────────────────────────────────
# The Docker signing key is a REVIEWED INPUT of this repository, not
# something a build downloads. D3.5 fetched it live inside the image on every
# build: whatever download.docker.com served at that moment became the trust
# root for every Docker package on the appliance. D3.6.1 removes that from
# the build path entirely.
#
# The fingerprint is Docker's published one for "Docker Release (CE deb)".
# Changing either value below is a deliberate key review, and the acquisition
# tool refuses to proceed if the file and these constants disagree.
# shellcheck disable=SC2034  # read by ../acquire-appliance-dependencies.sh
DEPS_DOCKER_KEY_FILE="docker-linux-debian.asc"
DEPS_DOCKER_KEY_FINGERPRINT="9DC858229FC7DD38854AE2D88D81803C0EBFCD88"
DEPS_DOCKER_KEY_SHA256="1500c1f56fa9e26b9b8f42452a553675796ade0807cdce11975eb98170b3a570"
DEPS_DOCKER_KEYRING_PATH="/etc/apt/keyrings/docker.asc"
DEPS_DOCKER_URI="https://download.docker.com/linux/debian"

# Debian's and Raspberry Pi's keyrings are NOT acquired: they ship inside the
# SHA256-pinned base image, so the base pin already fixes them. The lock
# records their content hashes as evidence; nothing downloads them.
# shellcheck disable=SC2034  # read by ../acquire-appliance-dependencies.sh
DEPS_DEBIAN_KEYRING_PATH="/usr/share/keyrings/debian-archive-keyring.pgp"
# shellcheck disable=SC2034  # read by ../acquire-appliance-dependencies.sh
DEPS_RASPI_KEYRING_PATH="/usr/share/keyrings/raspberrypi-archive-keyring.pgp"

# Where the offline transaction's local repository is mounted inside the
# image while it runs. Removed before the image is finalized.
DEPS_LOCAL_REPO_PATH="/srv/nodegarden-deps"

# ── Build-only staging ─────────────────────────────────────────
# Everything D3.6.1 puts INSIDE the image while a build runs, and that must
# therefore be gone from a finished one. None of it belongs to the product:
# an image still carrying it would ship a file:// package source, and a Pi
# would boot with a package repository pointing at a directory that no longer
# exists.
#
# THE LIST LIVES HERE, next to the constants that create these paths, so that
# the code which stages them and the qualifier which forbids them cannot
# describe different sets. Each entry is "<path>|<human label>".
#
# The last two are D3.5's: it wrote Docker's apt source and fetched Docker's
# signing key into every image. D3.6.1 does neither, and a reappearance would
# mean the live-repository path had come back.
# shellcheck disable=SC2034  # read by ../qualify-appliance-image.sh
DEPS_BUILD_ONLY_PATHS=(
  "${DEPS_LOCAL_REPO_PATH}|frozen local package repository"
  "/run/nodegarden-apt|offline APT configuration"
  "/run/nodegarden-apt-lists|offline APT list state"
  "/etc/apt/sources.list.d/nodegarden-frozen.list|frozen package source list"
  "/etc/apt/sources.list.d/docker.list|Docker apt source"
  "/etc/apt/keyrings/docker.asc|fetched Docker signing key"
)

# ── Roots ──────────────────────────────────────────────────────
# Large immutable objects live under the builder root, never in Git.
deps_set_roots() {
  local appliance_root="$1"
  DEPS_ROOT="${appliance_root}/deps"
  DEPS_OBJECT_DIR="${DEPS_ROOT}/objects"
  DEPS_METADATA_DIR="${DEPS_ROOT}/metadata"
  export DEPS_ROOT DEPS_OBJECT_DIR DEPS_METADATA_DIR
}

deps_lock_path()           { printf '%s/deps/%s.inputs.json\n' "$1" "$2"; }
deps_base_manifest_path()  { printf '%s/deps/%s.base-packages.txt\n' "$1" "$2"; }
deps_final_manifest_path() { printf '%s/deps/%s.final-packages.txt\n' "$1" "$2"; }
deps_inputs_py()           { printf '%s/deps/inputs.py\n' "$1"; }

# ── The requested transaction ──────────────────────────────────
# THE single source of truth for which packages a NodeGarden Appliance
# explicitly asks for, in the two stages the image builder installs them.
#
# Both stages carry --no-install-recommends and then exactly the recommends
# that matter to an appliance: parallel decompression for image loads and the
# process tools the Docker daemon shells out to. Not git. Not
# rootless-extras. Not docker-buildx-plugin — that is a build tool and this
# is a runtime.
deps_request_stages() {
  DEPS_REQUEST_ORDER=(docker host-prereqs)
  declare -gA DEPS_REQUEST_PACKAGES=(
    [docker]="docker-ce docker-ce-cli containerd.io docker-compose-plugin iptables pigz procps xz-utils"
    [host-prereqs]="avahi-daemon avahi-utils chrony"
  )
  declare -gA DEPS_REQUEST_LABEL=(
    [docker]="Docker Engine + Compose v2"
    [host-prereqs]="Appliance host prerequisites"
  )
}

# ── Canonical package manifest ─────────────────────────────────
# <name>\t<architecture>\t<version>, installed packages only, sorted under C
# collation. The same shape on both sides of the build, so the base state and
# the final state can be hashed and compared with nothing left to interpret.
#
# Takes the name of a function that runs a command inside the target rootfs,
# so the acquisition tool and the image builder can each pass their own.
deps_dpkg_manifest() {
  local runner="$1"
  "$runner" /usr/bin/dpkg-query -W \
    -f='${db:Status-Abbrev}\t${Package}\t${Architecture}\t${Version}\n' \
    | awk -F'\t' '$1 ~ /^ii/ { printf "%s\t%s\t%s\n", $2, $3, $4 }' \
    | LC_ALL=C sort -t$'\t' -k1,1 -k2,2
}

# ── Key identity ───────────────────────────────────────────────
# The primary key's fingerprint, computed from the key's own bytes rather
# than trusted from a comment next to it — and without requiring GnuPG in the
# builder image. See ./pgp.py for why.
deps_key_fingerprint() {
  local key="$1"
  python3 "$(dirname "${BASH_SOURCE[0]}")/pgp.py" fingerprint "$key"
}

# ── Lock access ────────────────────────────────────────────────
deps_lock_pins() {
  local lock="$1"
  python3 - "$lock" <<'PY'
import json, sys
lock = json.load(open(sys.argv[1]))
for obj in lock["apt"]["transaction"]["objects"]:
    print(f"{obj['name']}={obj['version']}")
PY
}

# The version the lock freezes for one package, or nothing if the lock
# freezes no object for it — which means the base image already satisfies
# the request at a version the transaction was resolved against.
deps_locked_version() {
  local lock="$1" name="$2"
  python3 - "$lock" "$name" <<'PY'
import json, sys
lock = json.load(open(sys.argv[1]))
for obj in lock["apt"]["transaction"]["objects"]:
    if obj["name"] == sys.argv[2]:
        print(obj["version"])
        break
PY
}

deps_lock_field() {
  local lock="$1" path="$2"
  python3 - "$lock" "$path" <<'PY'
import json, sys
node = json.load(open(sys.argv[1]))
for part in sys.argv[2].split("."):
    node = node[int(part)] if part.isdigit() else node[part]
print(node)
PY
}

# ── Build-side verification ────────────────────────────────────
# Every object is re-hashed before it is trusted, every time. A cache hit is
# not evidence: the store is content-addressed precisely so that the name of
# a file cannot vouch for its contents, and the check costs a few seconds
# against a build that would otherwise ship unverified third-party binaries.
deps_verify_objects() {
  local lock="$1" store="$2" out_missing="$3"
  python3 - "$lock" "$store" "$out_missing" <<'PY'
import hashlib, json, os, sys

lock_path, store, report = sys.argv[1], sys.argv[2], sys.argv[3]
lock = json.load(open(lock_path))
problems, total_bytes = [], 0

for obj in lock["apt"]["transaction"]["objects"]:
    digest = obj["sha256"]
    path = os.path.join(store, "sha256", digest[:2], digest)
    label = f"{obj['name']}={obj['version']} ({obj['architecture']})"
    if not os.path.isfile(path):
        problems.append(f"MISSING   {label}: no object {digest}")
        continue
    size = os.path.getsize(path)
    if size != obj["size"]:
        problems.append(f"SIZE      {label}: expected {obj['size']} bytes, found {size}")
        continue
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != digest:
        problems.append(f"CORRUPT   {label}: content hashes to {h.hexdigest()}")
        continue
    total_bytes += size

with open(report, "w") as fh:
    fh.write("\n".join(problems))
print(total_bytes)
sys.exit(1 if problems else 0)
PY
}

# ── Local offline repository ───────────────────────────────────
# Materializes the frozen objects as a flat file:// APT repository. The pool
# entries are hard links into the content-addressed store where possible, so
# a build does not copy several hundred megabytes to install from them.
deps_materialize_repo() {
  local lock="$1" store="$2" dest="$3" pool_rel="pool"
  rm -rf "$dest"
  mkdir -p "${dest}/${pool_rel}"
  # The failure guard rides on the command itself rather than a later `$?`
  # test: this function is sourced by more than one tool, and a pool that was
  # only partly materialized must not look like a pool that was materialized.
  python3 - "$lock" "$store" "$dest" "$pool_rel" <<'PY' || app_fail \
    "Could not materialize the frozen local package repository" \
    "The object store and the lock disagree, or the pool could not be written." \
    "Re-acquire the dependencies:
      scripts/appliance/acquire-appliance-dependencies.sh"
import json, os, sys

lock_path, store, dest, pool_rel = sys.argv[1:5]
lock = json.load(open(lock_path))
pool = os.path.join(dest, pool_rel)

for obj in lock["apt"]["transaction"]["objects"]:
    digest = obj["sha256"]
    name = obj["filename"]
    # inputs.py validates this before a build ever gets here, and the lock's
    # digest covers it. Re-checked anyway, because THIS is the line that turns
    # a lock field into a filesystem path, and a function that is only safe
    # when its caller remembered to validate is a function waiting to be
    # called from somewhere that did not.
    if name != os.path.basename(name) or name in (".", "..") or not name:
        raise SystemExit(f"refusing to materialize {name!r}: not a bare basename")
    src = os.path.join(store, "sha256", digest[:2], digest)
    dst = os.path.join(pool, name)
    try:
        os.link(src, dst)
        # NO chmod HERE, DELIBERATELY. A hard link is not a second file: it is
        # a second name for the same inode, so changing the pool entry's mode
        # changes the STORE OBJECT'S mode. This is exactly how the store's
        # read-only 0444 used to be silently stripped on every build. The link
        # inherits 0444, which is all APT needs — it only ever reads.
    except OSError:
        # Across filesystems a hard link is not available; copy instead.
        # python3-minimal has no shutil, and this is all shutil would do.
        with open(src, "rb") as fin, open(dst, "wb") as fout:
            for chunk in iter(lambda: fin.read(1 << 20), b""):
                fout.write(chunk)
        # Safe here, and only here: this is an independently owned inode, so
        # the mode is this copy's alone. Set to the same 0444 the store uses
        # rather than to something laxer, so both paths agree.
        os.chmod(dst, 0o444)
PY
  python3 "$(dirname "${BASH_SOURCE[0]}")/inputs.py" packages-index "$lock" \
    --pool-dir="$pool_rel" > "${dest}/Packages" || app_fail \
    "Could not generate the local repository index" "" ""
  chmod 0644 "${dest}/Packages"
}

# ── Lock assembly ──────────────────────────────────────────────
# Collects the chroot-side material the assembler cannot reach on its own —
# the post-transaction package state and the explicit request list — and
# hands everything to build-lock.py.
#
# Reads the acquisition tool's stage globals rather than taking twenty
# arguments, in the same style as stages.sh: the caller is the one script
# that sets them, and an argument list that long is its own defect.
deps_build_lock() {
  local script_dir="$1"
  local final_manifest="${WORK_DIR}/final-packages.txt"
  deps_dpkg_manifest acq_chroot > "$final_manifest"

  # "stage:pkg,pkg;stage:pkg,pkg", in the order the builder installs them.
  local requests="" stage
  for stage in "${DEPS_REQUEST_ORDER[@]}"; do
    [ -z "$requests" ] || requests="${requests};"
    requests="${requests}${stage}:$(printf '%s' "${DEPS_REQUEST_PACKAGES[$stage]}" | tr ' ' ',')"
  done

  python3 "${script_dir}/deps/build-lock.py" \
    --target="$TARGET" \
    --root-mnt="$ROOT_MNT" \
    --archives="$ARCHIVES_DIR" \
    --work="$WORK_DIR" \
    --store="$DEPS_OBJECT_DIR" \
    --metadata-out="$DEPS_METADATA_DIR" \
    --base-manifest="$BASE_MANIFEST" \
    --final-manifest="$final_manifest" \
    --plan="${WORK_DIR}/plan.txt" \
    --base-sha256-compressed="$BASE_SHA256" \
    --base-sha256-decompressed="$BASE_DECOMPRESSED_SHA256" \
    --base-image-file="$BASE_IMAGE_FILE" \
    --architecture="$BASE_ARCH" \
    --codename="$BASE_DEBIAN_CODENAME" \
    --docker-key-sha256="$DEPS_DOCKER_KEY_SHA256" \
    --docker-key-fingerprint="$DEPS_DOCKER_KEY_FINGERPRINT" \
    --docker-keyring-path="$DEPS_DOCKER_KEYRING_PATH" \
    --docker-uri="$DEPS_DOCKER_URI" \
    --debian-keyring-sha256="$DEBIAN_KEYRING_SHA256" \
    --raspi-keyring-sha256="$RASPI_KEYRING_SHA256" \
    --requests="$requests" \
    --pin-source="$DEPS_PIN_SOURCE" \
    --lock-out="$LOCK_FILE" \
    --base-manifest-out="$BASE_MANIFEST_FILE" \
    --final-manifest-out="$FINAL_MANIFEST_FILE"
}
