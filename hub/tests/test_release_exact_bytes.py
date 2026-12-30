"""The bytes that are qualified must be the bytes that are published.

THE DEFECTS THIS PINS
---------------------
Three separate ways the release used to qualify something other than what it
would ship:

  a second build   build-images.sh produced the multi-platform object AND,
                   separately, rebuilt the native platform with `--load` so
                   there was something to smoke test. Same source, same
                   Dockerfile — but different bytes, and nothing tied the
                   image that was tested to the image that shipped.

  an implicit pull `docker image inspect <ref>` proving a ref was local said
                   nothing about which PLATFORM was local. `docker run
                   --platform linux/arm64 <ref>` on a host holding only the
                   amd64 variant would go and fetch arm64 from the registry
                   and smoke test that instead — the one image in the world
                   that had not been qualified here.

  a skipped scan   validate-release.sh added each image to the artifact scan
                   only if it happened to be present, so a release whose
                   images were missing simply scanned less and passed.

All three are now hard failures. These tests drive the real scripts with a
fake docker, so no daemon, no images, no network and no registry are involved.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_DIR = REPO_ROOT / "scripts" / "release"
BUILD_IMAGES_SH = RELEASE_DIR / "build-images.sh"
SMOKE_SH = RELEASE_DIR / "smoke-images.sh"
VALIDATE_SH = RELEASE_DIR / "validate-release.sh"
VERSION = (REPO_ROOT / "VERSION").read_text().strip()

REAL_BASH = shutil.which("bash")
REAL_PYTHON3 = shutil.which("python3")

AMD64 = "sha256:" + "11" * 32
ARM64 = "sha256:" + "22" * 32
INDEX = "sha256:" + "33" * 32
WRONG = "sha256:" + "99" * 32


@pytest.fixture(autouse=True)
def _requires_shell_tools():
    if not (REAL_BASH and REAL_PYTHON3):
        pytest.skip("bash and python3 are required to exercise the release scripts")


# ══════════════════════════════════════════════════════════════
# build-images.sh — loading the exact object, and proving it
# ══════════════════════════════════════════════════════════════

# Stands in for Docker completely. `buildx build` writes a prepared OCI layout
# to whatever --output dest it is given, so read-oci-digests.py runs for real
# against a real layout; `load` and `image inspect --platform` are the knobs
# these tests turn.
_BUILD_DOCKER_SHIM = """#!/bin/sh
log() { printf '%s\\n' "docker $*" >> "$NG_LOG"; }
log "$@"

case "${1:-} ${2:-}" in
  "buildx version") exit 0 ;;
  "buildx inspect") exit 0 ;;
  "buildx create")  exit 0 ;;
  "buildx imagetools") exit 1 ;;
  "version --format") echo amd64; exit 0 ;;
esac

if [ "${1:-}" = "buildx" ] && [ "${2:-}" = "build" ]; then
  for arg in "$@"; do
    case "$arg" in
      type=oci,dest=*)
        dest="${arg#type=oci,dest=}"
        dest="${dest%%,*}"
        rm -rf "$dest"
        mkdir -p "$(dirname "$dest")"
        cp -r "$NG_LAYOUT_TEMPLATE" "$dest"
        ;;
    esac
  done
  exit 0
fi

if [ "${1:-}" = "load" ]; then
  cat > /dev/null
  exit "${NG_LOAD_EXIT:-0}"
fi

if [ "${1:-}" = "image" ] && [ "${2:-}" = "inspect" ]; then
  platform=""
  while [ $# -gt 0 ]; do
    case "$1" in --platform) platform="$2"; shift 2 ;; *) shift ;; esac
  done
  case "$platform" in
    linux/amd64) [ "${NG_NO_AMD64:-0}" = "1" ] && exit 1
                 echo "${NG_AMD64_ID:-$NG_AMD64}"; exit 0 ;;
    linux/arm64) [ "${NG_NO_ARM64:-0}" = "1" ] && exit 1
                 echo "${NG_ARM64_ID:-$NG_ARM64}"; exit 0 ;;
    *) echo '[]'; exit 0 ;;
  esac
fi
exit 0
"""


def write_layout_template(root: Path) -> None:
    """A real OCI directory layout the fake buildx 'produces'."""
    import hashlib

    blobs = root / "blobs" / "sha256"
    blobs.mkdir(parents=True)
    (root / "oci-layout").write_text(json.dumps({"imageLayoutVersion": "1.0.0"}))

    manifests = []
    for platform, digest in (("linux/amd64", AMD64), ("linux/arm64", ARM64)):
        os_name, architecture = platform.split("/")
        (blobs / digest.split(":")[1]).write_bytes(b"{}")
        manifests.append({
            "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "digest": digest, "size": 2,
            "platform": {"os": os_name, "architecture": architecture}})

    index = {"schemaVersion": 2,
             "mediaType": "application/vnd.oci.image.index.v1+json",
             "manifests": manifests}
    payload = json.dumps(index, separators=(",", ":")).encode()
    index_digest = "sha256:" + hashlib.sha256(payload).hexdigest()
    (blobs / index_digest.split(":")[1]).write_bytes(payload)
    (root / "index.json").write_text(json.dumps({
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": [{"mediaType": "application/vnd.oci.image.index.v1+json",
                       "digest": index_digest, "size": len(payload)}]}))


class Result:
    def __init__(self, proc, log: Path):
        self.proc = proc
        self.calls = log.read_text().splitlines() if log.exists() else []

    @property
    def returncode(self) -> int:
        return self.proc.returncode

    @property
    def output(self) -> str:
        return self.proc.stdout + self.proc.stderr


@pytest.fixture
def build_images(tmp_path):
    template = tmp_path / "template"
    write_layout_template(template)
    dist = tmp_path / "dist"
    log = tmp_path / "calls.log"

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim = bin_dir / "docker"
    shim.write_text(_BUILD_DOCKER_SHIM)
    shim.chmod(0o755)

    def run(**extra: str) -> Result:
        env = dict(os.environ)
        env.update(
            PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
            NODEGARDEN_DIST_DIR=str(dist),
            NG_LOG=str(log),
            NG_LAYOUT_TEMPLATE=str(template),
            NG_AMD64=AMD64,
            NG_ARM64=ARM64,
            **extra,
        )
        proc = subprocess.run(
            [REAL_BASH, str(BUILD_IMAGES_SH), "--mode", "candidate"],
            capture_output=True, text=True, env=env,
            cwd=str(REPO_ROOT), timeout=180)
        return Result(proc, log)

    run.dist = dist
    return run


def test_the_layout_is_the_thing_that_gets_built(build_images):
    """Both images land in dist/oci/<name>/ as directory layouts, and their
    content digests are recorded before anything else happens."""
    result = build_images()
    assert result.returncode == 0, result.output

    for name in ("hub", "frontend"):
        layout = build_images.dist / "oci" / name
        assert layout.is_dir(), f"{name} was not built as a directory layout"
        assert (layout / "index.json").is_file()

    images = json.loads((build_images.dist / "images.json").read_text())
    for name in ("hub", "frontend"):
        assert images[name]["platforms"]["linux/amd64"] == AMD64
        assert images[name]["platforms"]["linux/arm64"] == ARM64


def test_the_build_never_pushes(build_images):
    """The defect, at its source: `--push` is gone from the build entirely,
    in both modes. Nothing here may contact a registry."""
    result = build_images()
    assert result.returncode == 0, result.output

    for call in result.calls:
        assert "--push" not in call, f"the build pushed to a registry: {call}"
        assert "imagetools create" not in call, f"the build promoted: {call}"


def test_a_failed_multi_platform_load_is_fatal(build_images):
    """No containerd image store means the exact object cannot be loaded,
    which means it cannot be executed, which means it cannot be qualified.
    There is deliberately no fallback to pulling it from a registry."""
    result = build_images(NG_LOAD_EXIT="1")

    assert result.returncode != 0, result.output
    assert "could not load" in result.output, result.output
    assert "containerd" in result.output, result.output


@pytest.mark.parametrize("knob,platform", [
    ("NG_NO_AMD64", "linux/amd64"),
    ("NG_NO_ARM64", "linux/arm64"),
])
def test_a_platform_missing_after_the_load_is_fatal(build_images, knob, platform):
    """A load that 'succeeded' but left a platform behind is the exact state
    in which a later `docker run --platform` would silently pull it."""
    result = build_images(**{knob: "1"})

    assert result.returncode != 0, result.output
    assert "not present in the local image store" in result.output, result.output
    assert platform in result.output


@pytest.mark.parametrize("knob", ["NG_AMD64_ID", "NG_ARM64_ID"])
def test_loading_different_bytes_than_were_built_is_fatal(build_images, knob):
    """The exact-byte tie, proved by breaking it. If what landed in the image
    store is not what the layout records, the image that would be smoke
    tested is not the image that would be published."""
    result = build_images(**{knob: WRONG})

    assert result.returncode != 0, result.output
    assert "not the image that would be published" in result.output, result.output
    assert WRONG in result.output


# ══════════════════════════════════════════════════════════════
# smoke-images.sh — no run may be satisfied by a registry
# ══════════════════════════════════════════════════════════════

_SMOKE_DOCKER_SHIM = """#!/bin/sh
printf '%s\\n' "docker $*" >> "$NG_LOG"
case "${1:-} ${2:-}" in
  "version --format") echo amd64; exit 0 ;;
esac
if [ "${1:-}" = "image" ] && [ "${2:-}" = "inspect" ]; then
  exit "${NG_INSPECT_EXIT:-0}"
fi
exit "${NG_RUN_EXIT:-0}"
"""


def run_smoke(tmp_path: Path, *args: str, **extra: str) -> Result:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    shim = bin_dir / "docker"
    shim.write_text(_SMOKE_DOCKER_SHIM)
    shim.chmod(0o755)
    log = tmp_path / "calls.log"

    env = dict(os.environ)
    env.update(PATH=f"{bin_dir}{os.pathsep}{env['PATH']}", NG_LOG=str(log), **extra)
    proc = subprocess.run([REAL_BASH, str(SMOKE_SH), *args],
                          capture_output=True, text=True, env=env,
                          cwd=str(REPO_ROOT), timeout=180)
    return Result(proc, log)


@pytest.mark.parametrize("platform", ["linux/amd64", "linux/arm64"])
def test_every_container_forbids_pulling(tmp_path, platform):
    """--pull=never on every single `docker run`. Not most of them: a smoke
    test that could be satisfied by a registry is not a smoke test, and one
    forgotten invocation is enough to lose the guarantee."""
    result = run_smoke(tmp_path / platform.replace("/", "-"),
                       "--platform", platform)

    runs = [c for c in result.calls if c.startswith("docker run")]
    assert runs, "the smoke test started no containers at all"
    for call in runs:
        assert "--pull=never" in call, (
            f"a container was started without --pull=never, so a registry "
            f"could have supplied it:\n  {call}")


@pytest.mark.parametrize("platform", ["linux/amd64", "linux/arm64"])
def test_the_platform_under_test_is_always_explicit(tmp_path, platform):
    result = run_smoke(tmp_path / platform.replace("/", "-"),
                       "--platform", platform)

    for call in [c for c in result.calls if c.startswith("docker run")]:
        assert f"--platform {platform}" in call, call


def test_a_missing_local_platform_stops_before_any_container(tmp_path):
    """The implicit-pull defect. When the requested platform is not in the
    local store the run stops there — rather than starting a container that
    Docker would helpfully fetch for it."""
    result = run_smoke(tmp_path, "--platform", "linux/arm64", NG_INSPECT_EXIT="1")

    assert result.returncode != 0, result.output
    assert "has no linux/arm64 variant" in result.output, result.output
    assert "never pull" in result.output
    assert not [c for c in result.calls if c.startswith("docker run")], (
        "a container was started despite the platform being absent locally")


def test_the_local_platform_is_checked_with_the_platform(tmp_path):
    """`docker image inspect <ref>` was the old check and is not enough: it
    answers 'is this ref here', not 'is this PLATFORM of it here'."""
    result = run_smoke(tmp_path, "--platform", "linux/arm64")

    inspects = [c for c in result.calls if c.startswith("docker image inspect")]
    assert inspects, "the local-presence check never ran"
    for call in inspects:
        assert "--platform linux/arm64" in call, (
            f"presence was checked without naming a platform: {call}")


def test_the_images_smoked_are_the_local_ones(tmp_path):
    """Never a GHCR ref. There must be no registry coordinate to fall back to
    even in principle."""
    result = run_smoke(tmp_path, "--platform", "linux/amd64")

    for call in result.calls:
        assert "ghcr.io" not in call, (
            f"the smoke test referred to a registry image: {call}")
    assert any(f"nodegarden/hub:{VERSION}" in c for c in result.calls)
    assert any(f"nodegarden/frontend:{VERSION}" in c for c in result.calls)


# ══════════════════════════════════════════════════════════════
# validate-release.sh — the artifact scan fails closed
# ══════════════════════════════════════════════════════════════

def _scan_docker_shim(missing: str) -> str:
    """A docker that reports every qualified image present except one."""
    return f"""#!/bin/sh
if [ "${{1:-}} ${{2:-}}" = "image inspect" ]; then
  case "$*" in
    *"{missing}"*) exit 1 ;;
  esac
  echo '[]'
  exit 0
fi
exit 0
"""


@pytest.fixture(scope="module")
def coherent_dist(tmp_path_factory):
    """A complete, internally consistent candidate built by the real scripts.

    Everything about it is right — real bundle, real source archive, real
    checksums, a manifest naming this checkout — so that when validation is
    run against it, the ONLY thing that can be wrong is whichever image the
    test then hides. Without this, validation refuses at "artifacts are
    missing" and never reaches the scan it is meant to be exercising.
    """
    import hashlib

    dist = tmp_path_factory.mktemp("validate") / "dist"
    dist.mkdir(parents=True)
    firmware = REPO_ROOT / "hub/firmware_targets/esp32/release/firmware.bin"
    head = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    digest = "sha256:" + "0" * 64

    (dist / "RELEASE.json").write_text(json.dumps({
        "product": "NodeGarden", "version": VERSION, "channel": "alpha",
        "state": "candidate", "git_sha": head,
        "source": "https://github.com/nodegarden-org/NodeGarden",
        "website": "https://nodegarden.org", "license": "AGPL-3.0-only",
        "platforms": ["linux/amd64", "linux/arm64"],
        "images": {name: {
            "reference": f"ghcr.io/nodegarden-org/{name}:{VERSION}",
            "index_digest": digest,
            "platforms": {"linux/amd64": digest, "linux/arm64": digest},
        } for name in ("hub", "frontend")},
        "firmware": {
            "target": "esp32",
            "sha256": hashlib.sha256(firmware.read_bytes()).hexdigest(),
            "secret_source": "example",
        },
    }, indent=2) + "\n")

    env = {**os.environ, "NODEGARDEN_DIST_DIR": str(dist)}
    for script in (RELEASE_DIR / "build-bundle.sh",
                   RELEASE_DIR / "build-source-archive.sh"):
        proc = subprocess.run([REAL_BASH, str(script)], cwd=str(REPO_ROOT),
                              env=env, capture_output=True, text=True, timeout=600)
        assert proc.returncode == 0, proc.stdout + proc.stderr

    write_dist_checksums(dist)
    return dist


def write_dist_checksums(dist: Path) -> None:
    sums = subprocess.run(
        ["sha256sum", f"nodegarden-{VERSION}.tar.gz",
         f"nodegarden-{VERSION}-source.tar.gz", "RELEASE.json"],
        cwd=str(dist), capture_output=True, text=True, check=True)
    (dist / "SHA256SUMS").write_text(sums.stdout)


def validate_with_docker(tmp_path: Path, dist: Path, shim_body: str):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    shim = bin_dir / "docker"
    shim.write_text(shim_body)
    shim.chmod(0o755)

    env = dict(os.environ)
    env.update(PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
               NODEGARDEN_DIST_DIR=str(dist))
    proc = subprocess.run([REAL_BASH, str(VALIDATE_SH), "--state", "candidate"],
                          capture_output=True, text=True, env=env,
                          cwd=str(REPO_ROOT), timeout=600)
    return proc.returncode, proc.stdout + proc.stderr


def test_a_complete_release_with_both_images_validates(tmp_path, coherent_dist):
    """The control. A gate that refused everything would also 'fix' the
    defect, so the same release with both qualified images present must pass
    — otherwise the test below proves nothing about the images."""
    code, output = validate_with_docker(
        tmp_path, coherent_dist, _scan_docker_shim("no-such-image"))

    assert code == 0, output
    assert "passed every release check" in output, output
    assert f"nodegarden/hub:{VERSION} is present and will be scanned" in output
    assert f"nodegarden/frontend:{VERSION} is present and will be scanned" in output


@pytest.mark.parametrize("change", ["line_endings", "image_digest"])
def test_rechecksummed_manifest_must_match_bundle(tmp_path, coherent_dist, change):
    """Same version and valid checksums do not prove the files agree."""
    dist = shutil.copytree(coherent_dist, tmp_path / "dist")
    path = dist / "RELEASE.json"
    original = path.read_bytes()
    if change == "line_endings":
        changed = original.replace(b"\n", b"\r\n")
    else:
        manifest = json.loads(original)
        manifest["images"]["hub"]["index_digest"] = WRONG
        changed = (json.dumps(manifest, indent=2) + "\n").encode()
        assert len(changed) == len(original)
    assert changed != original
    path.write_bytes(changed)
    write_dist_checksums(dist)

    code, output = validate_with_docker(
        tmp_path, dist, _scan_docker_shim("no-such-image"))

    assert code != 0, output
    assert "bundled RELEASE.json differs from dist/RELEASE.json" in output
    assert "passed every release check" not in output


@pytest.mark.parametrize("missing", ["hub", "frontend"])
def test_a_missing_qualified_image_fails_validation(tmp_path, coherent_dist, missing):
    """Before this pass the scan simply skipped an absent image and this
    exact release validated green — the check silently weakened itself in
    precisely the situation where it mattered.

    Everything else about this release is correct; the one difference from
    the passing control above is that one qualified image cannot be found.
    """
    code, output = validate_with_docker(
        tmp_path, coherent_dist, _scan_docker_shim(f"{missing}:{VERSION}"))

    assert code != 0, f"a release whose {missing} image was absent passed:\n{output}"
    assert "cannot be scanned for secrets" in output, output
    assert f"nodegarden/{missing}:{VERSION}" in output
    assert "passed every release check" not in output


def test_the_scan_targets_the_qualified_local_images(tmp_path):
    """Scanning a registry ref would scan bytes this run did not produce."""
    source = (RELEASE_DIR / "validate-release.sh").read_text()
    scan_block = source.split("Secret / developer-path scan", 1)[1]

    assert "hub_local_image_ref" in scan_block
    assert "frontend_local_image_ref" in scan_block
    assert "hub_image_ref " not in scan_block, (
        "the artifact scan reached for a GHCR reference")
