"""The ARM64 runtime gate: a release that cannot run arm64 is not a release.

THE DEFECT THIS PINS
--------------------
D2 qualifies a linux/arm64 release image as one that was *built and executed*
under emulation. release.sh built both platforms, ran the native smoke tests,
then probed whether this machine could execute an arm64 container — and when
it could not, warned and carried on to write RELEASE.json, build the bundle,
validate it and exit 0.

So a candidate could report success while the required arm64 runtime smoke
test never ran. QEMU binfmt is a documented release prerequisite, not an
optional extra, and the authoritative gate now fails closed on its absence.

HOW THIS IS TESTED WITHOUT A RELEASE
------------------------------------
release.sh itself is executed, unmodified, with a PATH of fake commands. The
real script makes the real decisions; only the things that would touch the
world are replaced:

  docker   never runs a container. Whether ``--platform linux/arm64`` can
           execute is the single knob these tests turn. The arm64 probe now
           runs the QUALIFIED image with --pull=never rather than reaching
           for alpine:latest or the GHCR ref, so the shim sees the release's
           own image and no registry is involved even in principle.
  bash     intercepts the sibling release scripts release.sh shells out to,
           so nothing is built, no image is pushed, and the arm64 smoke run
           is observable as a recorded invocation rather than ten minutes of
           emulation.
  python3  intercepts generate-release-manifest.py, so "did the run get as
           far as the manifest?" is an assertion rather than a real manifest.
  git      publish-only, so ``--publish`` can reach the shared gate without
           a clean tree and a real vX.Y.Z tag on HEAD.

  promote-images.sh
           intercepted like the other sibling scripts. It is the only step
           that writes to a registry, so "did this run promote anything?" is
           a recorded invocation these tests can assert did NOT happen.

Nothing here publishes, pushes, installs QEMU or touches host binfmt.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_SH = REPO_ROOT / "scripts" / "release" / "release.sh"
VERSION = (REPO_ROOT / "VERSION").read_text().strip()

# Resolved before any shim exists, so the shims can fall through to the real
# tools instead of recursing into themselves.
REAL_BASH = shutil.which("bash")
REAL_GIT = shutil.which("git")
REAL_PYTHON3 = shutil.which("python3")

ARM64_SMOKE = "--platform linux/arm64"


# ── The fake world ─────────────────────────────────────────────

# ── The manifest state vocabulary these fakes must not be laxer than ──
# generate-release-manifest.py and validate-release-manifest.py both declare
# argparse ``choices=("candidate", "published")``. The fakes used to accept
# any --state at all, which is precisely how `--state publish` — an
# operational MODE, not a manifest state — reached production and stayed
# green here while failing every real run. Mirroring only that enum boundary
# is enough; a fake that is more permissive than the tool it stands in for
# tests nothing.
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


# Records every call, and stands in for the release scripts release.sh
# invokes as `bash <path>`. Anything else is the real bash.
_BASH_SHIM = "#!/bin/sh\n" + _STATE_GUARD + """
log() { printf '%s\\n' "$*" >> "$NG_FAKE_LOG"; }
case "${1:-}" in
  */build-images.sh)
    shift; log "build-images $*"
    mkdir -p "$NODEGARDEN_DIST_DIR/oci/hub" "$NODEGARDEN_DIST_DIR/oci/frontend"
    printf '{}\\n' > "$NODEGARDEN_DIST_DIR/oci/hub/index.json"
    printf '{}\\n' > "$NODEGARDEN_DIST_DIR/oci/frontend/index.json"
    printf '{}\\n' > "$NODEGARDEN_DIST_DIR/images.json"
    exit 0 ;;
  */smoke-images.sh)
    shift; log "smoke-images $*"
    case "$*" in
      *"linux/arm64"*) exit "${NG_FAKE_ARM64_SMOKE_EXIT:-0}" ;;
    esac
    exit 0 ;;
  */build-bundle.sh)
    shift; log "build-bundle $*"
    : > "$NODEGARDEN_DIST_DIR/nodegarden-${NG_FAKE_VERSION}.tar.gz"
    exit 0 ;;
  */build-source-archive.sh)
    shift; log "build-source-archive $*"
    : > "$NODEGARDEN_DIST_DIR/nodegarden-${NG_FAKE_VERSION}-source.tar.gz"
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

# The only knob that matters: can this machine execute a linux/arm64
# container? `docker load` succeeds so the candidate path takes its
# multi-platform branch, exactly as it does on a host with the containerd
# image store.
_DOCKER_SHIM = """#!/bin/sh
printf '%s\\n' "docker $*" >> "$NG_FAKE_LOG"
case "${1:-}" in
  load) exit 0 ;;
esac
case " $* " in
  *" --platform linux/arm64 "*) exit "${NG_FAKE_ARM64_RUN_EXIT:-1}" ;;
esac
exit 0
"""

_PYTHON3_SHIM = "#!/bin/sh\n" + _STATE_GUARD + """
case "${1:-}" in
  */generate-release-manifest.py)
    shift; printf '%s\\n' "generate-release-manifest $*" >> "$NG_FAKE_LOG"
    require_state "$@"
    printf '{"state": "fake"}\\n' > "$NODEGARDEN_DIST_DIR/RELEASE.json"
    exit 0 ;;
esac
exec "$NG_REAL_PYTHON3" "$@"
"""

# Publish mode only. release.sh refuses to publish from a dirty tree or an
# untagged HEAD, both of which are true of any working checkout — and neither
# is what these tests are about.
_GIT_SHIM = """#!/bin/sh
SHA=1111111111111111111111111111111111111111
while [ "${1:-}" = "-C" ]; do shift 2; done
case "$*" in
  "rev-parse HEAD")             echo "$SHA"; exit 0 ;;
  "rev-parse --short HEAD")     echo "1111111"; exit 0 ;;
  "diff --quiet HEAD --")       exit 0 ;;
  "rev-parse -q --verify refs/tags/"*) exit 0 ;;
  "rev-list -n1 refs/tags/"*)   echo "$SHA"; exit 0 ;;
  "show -s --format=%at HEAD")  echo 1700000000; exit 0 ;;
esac
exec "$NG_REAL_GIT" "$@"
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


def release(
    tmp_path: Path,
    mode: str,
    *,
    arm64_runs: bool,
    arm64_smoke_passes: bool = True,
) -> Run:
    """Run the real release.sh in a fake world.

    ``arm64_runs`` is whether ``docker run --platform linux/arm64`` works on
    this pretend host — the QEMU binfmt question, and nothing else.
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    shims = dict(SHIMS)
    if mode == "publish":
        shims["git"] = _GIT_SHIM
    for name, body in shims.items():
        shim = bin_dir / name
        shim.write_text(body)
        shim.chmod(0o755)

    dist = tmp_path / "dist"
    log = tmp_path / "calls.log"

    env = dict(os.environ)
    env.update(
        PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
        NODEGARDEN_DIST_DIR=str(dist),
        NG_FAKE_LOG=str(log),
        NG_FAKE_VERSION=VERSION,
        NG_REAL_BASH=REAL_BASH,
        NG_REAL_GIT=REAL_GIT,
        NG_REAL_PYTHON3=REAL_PYTHON3,
        NG_FAKE_ARM64_RUN_EXIT="0" if arm64_runs else "1",
        NG_FAKE_ARM64_SMOKE_EXIT="0" if arm64_smoke_passes else "1",
    )

    proc = subprocess.run(
        [REAL_BASH, str(RELEASE_SH), f"--{mode}"],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    return Run(proc, log, dist)


@pytest.fixture(autouse=True)
def _requires_shell_tools():
    if not (REAL_BASH and REAL_GIT and REAL_PYTHON3):
        pytest.skip("bash, git and python3 are required to exercise release.sh")


# ── The gate is fatal, in both authoritative modes ─────────────

@pytest.mark.parametrize("mode", ["candidate", "publish"])
def test_release_fails_when_arm64_cannot_run(tmp_path, mode):
    """No arm64 execution, no release. The whole point of this pass."""
    run = release(tmp_path, mode, arm64_runs=False)

    assert run.returncode != 0, (
        f"release.sh --{mode} exited 0 without ever running the required "
        f"arm64 runtime smoke test:\n{run.output}"
    )
    # Failed for this reason, not some incidental one.
    assert "linux/arm64" in run.output
    assert "cannot be RUN here" in run.output
    # The maintainer is told what to do, and it is not done for them.
    assert "tonistiigi/binfmt" in run.output

    # The arm64 smoke test genuinely did not run — this is a gate, not a
    # report of a failure that happened downstream.
    assert not run.invoked(f"smoke-images {ARM64_SMOKE}")


@pytest.mark.parametrize("mode", ["candidate", "publish"])
def test_arm64_failure_stops_before_any_release_artifact(tmp_path, mode):
    """It stops AT the gate: nothing describing a release gets written."""
    run = release(tmp_path, mode, arm64_runs=False)

    assert not run.invoked("generate-release-manifest")
    assert not run.invoked("build-bundle")
    assert not run.invoked("validate-release")
    assert not (run.dist / "RELEASE.json").exists()
    assert not (run.dist / "SHA256SUMS").exists()


# ── The gate is passable, and only one way ─────────────────────

@pytest.mark.parametrize("mode", ["candidate", "publish"])
def test_release_continues_when_arm64_runs_and_smoke_passes(tmp_path, mode):
    """The positive path still exists — this pass closed one door, not two."""
    run = release(tmp_path, mode, arm64_runs=True)

    assert run.returncode == 0, run.output
    assert run.invoked(f"smoke-images {ARM64_SMOKE}"), (
        f"arm64 was runnable but its smoke test was never invoked:\n"
        f"{run.calls}"
    )
    assert run.invoked("generate-release-manifest")
    assert (run.dist / "SHA256SUMS").exists()


@pytest.mark.parametrize("mode", ["candidate", "publish"])
def test_release_fails_when_arm64_smoke_fails(tmp_path, mode):
    """A gate that only catches 'absent' would let 'broken' through."""
    run = release(tmp_path, mode, arm64_runs=True, arm64_smoke_passes=False)

    assert run.returncode != 0, run.output
    assert run.invoked(f"smoke-images {ARM64_SMOKE}")
    assert not run.invoked("generate-release-manifest")


# ── Both modes really do share one gate ────────────────────────

def test_candidate_and_publish_take_the_same_required_path(tmp_path):
    """Not read off the source: both modes are run and compared.

    ``--publish`` differs from ``--candidate`` by what it pushes, never by
    what it is allowed to skip. Recording the arm64 decision under both modes
    is what stops a future edit from making the gate candidate-only.
    """
    for mode in ("candidate", "publish"):
        blocked = release(tmp_path / f"{mode}-blocked", mode, arm64_runs=False)
        allowed = release(tmp_path / f"{mode}-allowed", mode, arm64_runs=True)

        assert blocked.returncode != 0, f"--{mode} did not fail closed"
        assert allowed.returncode == 0, allowed.output
        # And each mode really did reach the gate through its own build step.
        assert blocked.invoked(f"build-images --mode {mode}")
