"""The dist/ output lifecycle: a failed run must not leave a stale release.

THE DEFECT THIS PINS
--------------------
``dist/`` is a persistent generated-output namespace that every release run
writes into and nothing ever cleared. So this sequence was possible, and it
happened:

  1. a complete candidate for 09999a0 sits in dist/ — bundle, source archive,
     RELEASE.json, SHA256SUMS, scan-findings.json
  2. a new run starts at 478e10c and gets as far as building images
  3. the Frontend image build dies on a transient DNS failure
  4. dist/ now holds fresh OCI archives from 478e10c *beside* the complete,
     internally consistent, checksum-clean 09999a0 candidate
  5. `validate-release.sh --state candidate` compares that release against
     itself — checksums, bundle allow-list, versions, licences, manifest
     shape — and every one of those passes, so it exits 0

A release describing the wrong commit passed every check the project had.

TWO INDEPENDENT PROTECTIONS
---------------------------
Each is exercised here, and each is shown to work where the other cannot:

  cleanup    release.sh invalidates the previous run's final outputs before
             the image build, so step 4 cannot arise in the first place.
  identity   validate-release.sh requires RELEASE.json's git_sha to be this
             checkout's HEAD, so a stale candidate that reaches dist/ by some
             other route — including one placed there *after* cleanup ran —
             is rejected anyway.

What is deliberately NOT claimed: that a failed run leaves no partial files
at all. This is a fail-safe, not a transaction. The guarantee is narrower and
exact — a failed run cannot leave a *previous complete candidate* that looks
current.

HOW THIS IS TESTED WITHOUT A RELEASE
------------------------------------
Two harnesses, both running the real scripts:

  release.sh      executed unmodified with a PATH of fake commands. Only the
                  things that would touch the world are replaced: `bash`
                  intercepts the sibling release scripts, so the image build
                  is a recorded invocation whose exit code is this file's
                  knob rather than twenty minutes of buildx; `docker` never
                  runs a container; `python3` intercepts the manifest
                  generator. The cleanup under test is release.sh's own code,
                  making its own decisions.

  validate-release.sh  executed unmodified against a genuinely coherent
                  scratch candidate — a real bundle from build-bundle.sh and
                  a real `git archive HEAD` tarball with real checksums —
                  differing from a good release in exactly one respect, the
                  commit its manifest names.

Everything happens under NODEGARDEN_DIST_DIR in tmp_path. The repository's
own dist/ is never read or written, nothing is built, pushed or published.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_DIR = REPO_ROOT / "scripts" / "release"
RELEASE_SH = RELEASE_DIR / "release.sh"
VALIDATE_SH = RELEASE_DIR / "validate-release.sh"
BUILD_BUNDLE_SH = RELEASE_DIR / "build-bundle.sh"
BUILD_SOURCE_SH = RELEASE_DIR / "build-source-archive.sh"
FIRMWARE = REPO_ROOT / "hub/firmware_targets/esp32/release/firmware.bin"

VERSION = (REPO_ROOT / "VERSION").read_text().strip()
BUNDLE = f"nodegarden-{VERSION}.tar.gz"
SOURCE_ARCHIVE = f"nodegarden-{VERSION}-source.tar.gz"

# The outputs a release run must not inherit from the run before it, and the
# image-build products it must inherit, because --skip-images reuses them.
FINAL_OUTPUTS = (BUNDLE, SOURCE_ARCHIVE, "RELEASE.json", "SHA256SUMS",
                 "scan-findings.json")
# dist/oci/<name>/ is an OCI *directory* layout — the canonical release image
# object — so the reusable material is a file inside it rather than a tarball.
REUSABLE = ("images.json", "oci/hub/index.json")

# A real earlier commit on this branch. Its only job is to be a valid git SHA
# that is not HEAD — the 09999a0 release left behind in the real incident.
STALE_SHA = "09999a097d29d30f241c463f93da525e30a9c45d"

# Resolved before any shim exists, so the shims can fall through to the real
# tools instead of recursing into themselves.
REAL_BASH = shutil.which("bash")
REAL_GIT = shutil.which("git")
REAL_PYTHON3 = shutil.which("python3")


def head_sha() -> str:
    return subprocess.run([REAL_GIT, "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture(autouse=True)
def _requires_shell_tools():
    if not (REAL_BASH and REAL_GIT and REAL_PYTHON3):
        pytest.skip("bash, git and python3 are required to exercise release.sh")
    if head_sha() == STALE_SHA:
        pytest.skip("HEAD is the commit this file uses as 'some other commit'")


# ── A coherent candidate, built by the real scripts ─────────────

def release_manifest(git_sha: str, state: str = "candidate") -> dict:
    """A RELEASE.json that validate-release-manifest.py accepts, in either
    state, differing between fixtures only in the commit it names."""
    digest = "sha256:" + "0" * 64

    def image(name: str) -> dict:
        return {
            "reference": f"ghcr.io/nodegarden-org/{name}:{VERSION}",
            "index_digest": digest,
            "platforms": {"linux/amd64": digest, "linux/arm64": digest},
        }

    return {
        "product": "NodeGarden",
        "version": VERSION,
        "channel": "alpha",
        "state": state,
        "git_sha": git_sha,
        "git_tag": f"v{VERSION}",
        "source": "https://github.com/nodegarden-org/NodeGarden",
        "website": "https://nodegarden.org",
        "license": "AGPL-3.0-only",
        "platforms": ["linux/amd64", "linux/arm64"],
        "images": {"hub": image("hub"), "frontend": image("frontend")},
        "firmware": {
            "target": "esp32",
            "sha256": hashlib.sha256(FIRMWARE.read_bytes()).hexdigest(),
            "secret_source": "example",
        },
    }


# validate-release.sh requires both QUALIFIED release images to be in the
# local image store, because it scans them and a scan that skips its inputs
# is not a scan. These tests are about the dist/ output lifecycle and have no
# images — and building two real ones per test would take twenty minutes — so
# docker is doubled for the direct validator runs.
#
# It reports the images as present and empty: `image inspect` returns a
# config with nothing in it, and the two `docker run` listings return no
# files. scan-artifacts.py therefore scans two images and finds nothing,
# which is the correct outcome for an image with no content and keeps these
# tests measuring the one thing they are about. That the requirement itself
# bites when an image is genuinely absent is proved separately, in
# test_release_publish_order.py.
_DOCKER_PRESENT_SHIM = """#!/bin/sh
case "${1:-} ${2:-}" in
  "image inspect") echo '[]'; exit 0 ;;
esac
exit 0
"""


def dist_env(dist: Path) -> dict:
    env = dict(os.environ)
    env["NODEGARDEN_DIST_DIR"] = str(dist)
    return env


def with_docker_double(dist: Path, env: dict) -> dict:
    """Put a docker that reports the qualified images present on PATH."""
    bin_dir = dist.parent / "docker-double"
    bin_dir.mkdir(parents=True, exist_ok=True)
    shim = bin_dir / "docker"
    shim.write_text(_DOCKER_PRESENT_SHIM)
    shim.chmod(0o755)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    return env


def run_script(script: Path, dist: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([REAL_BASH, str(script), *args], cwd=str(REPO_ROOT),
                          env=with_docker_double(dist, dist_env(dist)),
                          capture_output=True, text=True, timeout=600)


@pytest.fixture(scope="module")
def source_tarball(tmp_path_factory) -> Path:
    """One real `git archive HEAD` tarball, reused by every candidate below.

    It is identical for every fixture — the archive describes HEAD whatever
    the manifest beside it claims — so it is built once rather than per test.
    """
    dist = tmp_path_factory.mktemp("source") / "dist"
    proc = run_script(BUILD_SOURCE_SH, dist)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return dist / SOURCE_ARCHIVE


@pytest.fixture
def candidate(source_tarball):
    """Build a complete, internally consistent candidate in a scratch dist.

    Real bundle, real source archive, real checksums. Nothing about it is
    wrong except, for the stale variant, the commit its manifest names — the
    whole point being that self-consistency is not enough.
    """
    def _build(dist: Path, git_sha: str, state: str = "candidate") -> Path:
        dist.mkdir(parents=True, exist_ok=True)
        (dist / "RELEASE.json").write_text(
            json.dumps(release_manifest(git_sha, state), indent=2) + "\n")
        proc = run_script(BUILD_BUNDLE_SH, dist)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        shutil.copy2(source_tarball, dist / SOURCE_ARCHIVE)
        sums = subprocess.run(
            ["sha256sum", BUNDLE, SOURCE_ARCHIVE, "RELEASE.json"],
            cwd=str(dist), capture_output=True, text=True, check=True)
        (dist / "SHA256SUMS").write_text(sums.stdout)
        return dist
    return _build


def validate(dist: Path, state: str = "candidate") -> subprocess.CompletedProcess:
    """The real validator, against a scratch dist."""
    return run_script(VALIDATE_SH, dist, "--state", state)


# ── The fake world release.sh runs in ──────────────────────────

# ── The manifest state vocabulary these fakes must not be laxer than ──
# generate-release-manifest.py and validate-release-manifest.py both declare
# argparse ``choices=("candidate", "published")``. A fake that accepts any
# --state is more permissive than the tool it replaces, and therefore proves
# nothing about the argument release.sh actually passes.
_STATE_GUARD = """
require_state() {
  state=candidate
  while [ $# -gt 0 ]; do
    case "$1" in
      --state) state="${2:-}"; shift 2 ;;
      *) shift ;;
    esac
  done
  case "$state" in
    candidate|published) : ;;
    *) echo "fake: --state '$state' is not candidate|published" >&2; exit 64 ;;
  esac
}
"""


# Stands in for the sibling scripts release.sh shells out to. The image build
# is the failure this file injects: it is the step the real incident died in,
# and the step everything expensive lives behind.
_BASH_SHIM = "#!/bin/sh\n" + _STATE_GUARD + """
log() { printf '%s\\n' "$*" >> "$NG_LOG"; }
case "${1:-}" in
  */build-images.sh)
    shift; log "build-images $*"
    if [ "${NG_BUILD_IMAGES_EXIT:-0}" != "0" ]; then
      echo "injected image build failure" >&2
      exit "$NG_BUILD_IMAGES_EXIT"
    fi
    mkdir -p "$NODEGARDEN_DIST_DIR/oci/hub" "$NODEGARDEN_DIST_DIR/oci/frontend"
    printf 'fresh oci\\n' > "$NODEGARDEN_DIST_DIR/oci/hub/index.json"
    printf 'fresh oci\\n' > "$NODEGARDEN_DIST_DIR/oci/frontend/index.json"
    printf '{}\\n' > "$NODEGARDEN_DIST_DIR/images.json"
    exit 0 ;;
  */smoke-images.sh)         shift; log "smoke-images $*"; exit 0 ;;
  */build-bundle.sh)
    shift; log "build-bundle $*"
    printf 'rebuilt bundle\\n' > "$NODEGARDEN_DIST_DIR/nodegarden-${NG_VERSION}.tar.gz"
    exit 0 ;;
  */build-source-archive.sh)
    shift; log "build-source-archive $*"
    printf 'rebuilt source\\n' > "$NODEGARDEN_DIST_DIR/nodegarden-${NG_VERSION}-source.tar.gz"
    exit 0 ;;
  */validate-release.sh)
    shift; log "validate-release $*"
    require_state "$@"
    exit 0 ;;
  */promote-images.sh)
    shift; log "promote-images $*"
    exit 0 ;;
esac
exec "$NG_REAL_BASH" "$@"
"""

# Nothing is ever run; the arm64 runtime gate is not what this file is about,
# so it is allowed to pass.
_DOCKER_SHIM = """#!/bin/sh
printf '%s\\n' "docker $*" >> "$NG_LOG"
exit 0
"""

# The manifest generator is the line between "this run failed" and "this run
# produced a release". Which side a failure lands on is the thing under test.
_PYTHON3_SHIM = "#!/bin/sh\n" + _STATE_GUARD + """
case "${1:-}" in
  */generate-release-manifest.py)
    shift; printf '%s\\n' "generate-release-manifest $*" >> "$NG_LOG"
    require_state "$@"
    printf '{"state":"candidate","git_sha":"%s"}\\n' "$NG_HEAD_SHA" \\
      > "$NODEGARDEN_DIST_DIR/RELEASE.json"
    exit 0 ;;
esac
exec "$NG_REAL_PYTHON3" "$@"
"""

SHIMS = {"bash": _BASH_SHIM, "docker": _DOCKER_SHIM, "python3": _PYTHON3_SHIM}


class Run:
    """One release.sh invocation and everything it did."""

    def __init__(self, proc: subprocess.CompletedProcess, log: Path, dist: Path):
        self.proc = proc
        self.calls = log.read_text().splitlines() if log.exists() else []
        self.dist = dist

    @property
    def returncode(self) -> int:
        return self.proc.returncode

    @property
    def output(self) -> str:
        return self.proc.stdout + self.proc.stderr

    def invoked(self, needle: str) -> bool:
        return any(needle in call for call in self.calls)


def release(workdir: Path, dist: Path, *, mode: str = "candidate",
            skip_images: bool = False, images_fail: bool = False) -> Run:
    """Run the real release.sh against a scratch dist, in the fake world."""
    bin_dir = workdir / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name, body in SHIMS.items():
        shim = bin_dir / name
        shim.write_text(body)
        shim.chmod(0o755)

    log = workdir / "calls.log"
    env = dist_env(dist)
    env.update(
        PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
        NG_LOG=str(log),
        NG_VERSION=VERSION,
        NG_HEAD_SHA=head_sha(),
        NG_REAL_BASH=REAL_BASH,
        NG_REAL_PYTHON3=REAL_PYTHON3,
        NG_BUILD_IMAGES_EXIT="1" if images_fail else "0",
    )

    argv = [REAL_BASH, str(RELEASE_SH), f"--{mode}"]
    if skip_images:
        argv.append("--skip-images")
    proc = subprocess.run(argv, cwd=str(REPO_ROOT), env=env,
                          capture_output=True, text=True, timeout=300)
    return Run(proc, log, dist)


def seed_previous_run(dist: Path) -> None:
    """A previous run's complete output set, plus its reusable image products.

    The contents are sentinels rather than real artifacts: these tests ask
    whether the files survive, and a sentinel answers that unambiguously.
    """
    (dist / "oci" / "hub").mkdir(parents=True, exist_ok=True)
    (dist / "oci" / "frontend").mkdir(parents=True, exist_ok=True)
    for name in FINAL_OUTPUTS + REUSABLE:
        (dist / name).write_text(f"previous run: {name}\n")


# ══ TEST A — a failed run does not inherit the last one's outputs ══

def test_failed_image_build_leaves_no_previous_candidate(tmp_path):
    """The incident, at the level release.sh controls.

    A complete previous candidate is in dist/. A new run starts and its image
    build fails, exactly as the Frontend build failed on a DNS blip. Before
    the fix, all five of the previous run's final outputs were still sitting
    there afterwards, agreeing with each other and describing another commit.
    """
    dist = tmp_path / "dist"
    dist.mkdir()
    seed_previous_run(dist)

    run = release(tmp_path / "work", dist, images_fail=True)

    assert run.returncode != 0, (
        f"release.sh exited 0 despite a failing image build:\n{run.output}")
    assert "injected image build failure" in run.output
    # It failed AT the image build, having got past the cleanup — not before.
    assert run.invoked("build-images --mode candidate")
    assert not run.invoked("generate-release-manifest")

    for name in FINAL_OUTPUTS:
        assert not (dist / name).exists(), (
            f"{name} survived a failed run and can be mistaken for current "
            f"output:\n{run.output}")


def test_failed_run_keeps_the_reusable_image_products(tmp_path):
    """Narrow on purpose. Cleanup that took oci/ with it would turn a
    fail-safe into a forced twenty-minute rebuild, and --skip-images exists
    precisely to reuse those files."""
    dist = tmp_path / "dist"
    dist.mkdir()
    seed_previous_run(dist)

    run = release(tmp_path / "work", dist, images_fail=True)

    assert run.returncode != 0
    for name in REUSABLE:
        kept = dist / name
        assert kept.exists(), f"{name} was destroyed by the cleanup"
        assert kept.read_text() == f"previous run: {name}\n", (
            f"{name} was replaced rather than preserved")


def test_cleanup_runs_before_the_expensive_work(tmp_path):
    """Ordering is the whole guarantee. Cleaning up after a successful build
    would leave exactly the window the incident fell through, so the previous
    outputs must already be gone by the time build-images is called."""
    dist = tmp_path / "dist"
    dist.mkdir()
    seed_previous_run(dist)

    run = release(tmp_path / "work", dist, images_fail=True)

    # release.sh reports the invalidation, and reports it above the build.
    output = run.output
    assert "Previous release outputs" in output
    assert "5 previous release output(s) invalidated" in output, output
    assert output.index("Previous release outputs") < output.index("injected image build failure")


# ══ TEST B — a stale complete candidate fails HEAD validation ══

@pytest.mark.parametrize("state", ["candidate", "published"])
def test_stale_candidate_from_another_commit_is_rejected(tmp_path, candidate, state):
    """The exact scenario that used to exit 0.

    Everything about this release is right except the commit it describes,
    and every check other than the identity one passes — which is what the
    'exactly one failure' assertion pins. Before the fix there were none.
    """
    dist = candidate(tmp_path / "dist", STALE_SHA, state)

    proc = validate(dist, state)
    output = proc.stdout + proc.stderr

    assert proc.returncode != 0, f"stale candidate validated green:\n{output}"
    assert "different revision than this checkout" in output, output
    # Diagnosable: both revisions are named, not just "mismatch".
    assert STALE_SHA in output
    assert head_sha() in output
    assert "1 validation failure(s)" in output, (
        f"the identity check is meant to be the only thing wrong with this "
        f"release; something else failed too:\n{output}")


# ══ TEST C — the current checkout's own candidate is accepted ══

@pytest.mark.parametrize("state", ["candidate", "published"])
def test_candidate_built_from_head_passes_the_identity_check(tmp_path, candidate, state):
    """A gate that rejected everything would also 'fix' the incident."""
    dist = candidate(tmp_path / "dist", head_sha(), state)

    proc = validate(dist, state)
    output = proc.stdout + proc.stderr

    assert "RELEASE.json describes this checkout" in output, output
    assert "different revision than this checkout" not in output, output


# ══ TEST D — the invalidation is idempotent ══

def test_invalidation_is_idempotent(tmp_path):
    """Run it against a populated dist, then a clean one, then a dist that
    never existed. Absent files are not an error — a fail-safe that only
    works the first time is not one."""
    dist = tmp_path / "dist"
    dist.mkdir()
    seed_previous_run(dist)

    first = release(tmp_path / "one", dist, images_fail=True)
    assert "5 previous release output(s) invalidated" in first.output

    second = release(tmp_path / "two", dist, images_fail=True)
    assert "no previous release output to invalidate" in second.output, second.output
    assert "injected image build failure" in second.output

    missing = release(tmp_path / "three", tmp_path / "never-existed", images_fail=True)
    assert "no previous release output to invalidate" in missing.output, missing.output


# ══ TEST E — --skip-images still reuses what it is meant to ══

def test_skip_images_still_reuses_the_previous_image_build(tmp_path):
    """The reuse contract, exercised rather than asserted about.

    A --skip-images run is driven end to end: it must not call build-images,
    it must still find the images.json the cleanup left alone, and it must
    hand that file to the manifest generator — which is what reuse means.
    """
    dist = tmp_path / "dist"
    dist.mkdir()
    seed_previous_run(dist)

    run = release(tmp_path / "work", dist, skip_images=True)

    assert run.returncode == 0, run.output
    assert not run.invoked("build-images")
    assert (dist / "images.json").read_text() == "previous run: images.json\n"
    assert run.invoked(f"--images {dist}/images.json"), (
        f"--skip-images did not feed the reused images.json to the manifest "
        f"generator:\n{run.calls}")
    # And the run produced its own outputs, rather than the previous run's.
    assert (dist / "SHA256SUMS").read_text() != "previous run: SHA256SUMS\n"


# ══ TEST F — the real incident, end to end, after the fix ══

def test_failed_run_then_validation_cannot_report_a_green_release(tmp_path, candidate):
    """Phase 6: seed a genuinely coherent previous candidate, fail a new run
    in the image build, then ask the authoritative validator what is in
    dist/. Before the fix it said 'passed every release check'."""
    dist = candidate(tmp_path / "dist", STALE_SHA)
    (dist / "images.json").write_text("previous run: images.json\n")
    (dist / "scan-findings.json").write_text("previous run: scan-findings.json\n")

    run = release(tmp_path / "work", dist, images_fail=True)
    assert run.returncode != 0

    # The complete previous candidate is gone…
    for name in FINAL_OUTPUTS:
        assert not (dist / name).exists(), f"{name} survived the failed run"
    # …its reusable image material may remain, which is intended.
    assert (dist / "images.json").exists()

    proc = validate(dist)
    output = proc.stdout + proc.stderr
    assert proc.returncode != 0, f"a failed run still validated green:\n{output}"
    assert "passed every release check" not in output


# ══ TEST G — the two protections fail independently ══

def test_identity_gate_rejects_a_candidate_injected_after_cleanup(tmp_path, candidate):
    """Phase 7: defence in depth, proved rather than assumed.

    Cleanup cannot help here — the stale candidate is placed in dist/ after
    the run that would have cleaned it. Only the identity check stands
    between it and a green validation, and it is enough on its own.
    """
    dist = tmp_path / "dist"
    dist.mkdir()
    run = release(tmp_path / "work", dist, images_fail=True)
    assert run.returncode != 0
    assert not (dist / "RELEASE.json").exists()

    # Now the stale release arrives by some other route entirely.
    candidate(dist, STALE_SHA)
    assert (dist / "RELEASE.json").exists()

    proc = validate(dist)
    output = proc.stdout + proc.stderr
    assert proc.returncode != 0, output
    assert "different revision than this checkout" in output, output
    assert STALE_SHA in output and head_sha() in output
