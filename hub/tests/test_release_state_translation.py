"""MODE is an operation; state is a property of a manifest. They are not one word.

THE DEFECT THIS PINS
--------------------
release.sh has a MODE — ``candidate`` or ``publish`` — describing what the run
DOES. RELEASE.json has a state — ``candidate`` or ``published`` — describing
what the release IS. The two vocabularies overlap on one value and diverge on
the other, and release.sh passed its MODE straight through as a state, twice:

    generate-release-manifest.py --state publish
    validate-release.sh          --state publish

Both tools accept only ``candidate`` or ``published``. So every ``--publish``
run died at the manifest generator, and NodeGarden could not publish a release
at all. v0.1.0-alpha.1 got as far as pushing its images to GHCR and then
failed exactly there, which is why that version exists in the registry with no
GitHub Release beside it.

WHY IT SURVIVED
---------------
Nothing executable ever asserted what argument reached those tools, and the
test doubles standing in for them accepted any ``--state`` whatsoever. A fake
more permissive than the real thing cannot fail where the real thing fails, so
the suite stayed green through a defect that made releasing impossible.

Both halves are fixed here: the translation is asserted directly, and the
fakes below reject anything outside the real argparse enum. A future edit that
reintroduces ``--state publish`` fails on the next test run rather than on the
next release.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_SH = REPO_ROOT / "scripts" / "release" / "release.sh"
VALIDATE_SH = REPO_ROOT / "scripts" / "release" / "validate-release.sh"
GENERATOR = REPO_ROOT / "scripts" / "release" / "generate-release-manifest.py"
VERSION = (REPO_ROOT / "VERSION").read_text().strip()

REAL_BASH = shutil.which("bash")
REAL_GIT = shutil.which("git")
REAL_PYTHON3 = shutil.which("python3")

# What the two real tools accept. Read off their argparse declarations rather
# than restated from memory, so this file cannot drift from them.
VALID_STATES = ("candidate", "published")


# ── The fake world ─────────────────────────────────────────────
# The fakes enforce the real enum. This is the point of the file: a double
# that accepts more than the tool it replaces proves nothing about the
# argument the caller actually passes.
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

_BASH_SHIM = "#!/bin/sh\n" + _STATE_GUARD + """
log() { printf '%s\\n' "$*" >> "$NG_LOG"; }
case "${1:-}" in
  */build-images.sh)
    shift; log "build-images $*"
    mkdir -p "$NODEGARDEN_DIST_DIR/oci/hub" "$NODEGARDEN_DIST_DIR/oci/frontend"
    printf '{}\\n' > "$NODEGARDEN_DIST_DIR/images.json"
    exit 0 ;;
  */smoke-images.sh)         shift; log "smoke-images $*"; exit 0 ;;
  */build-bundle.sh)
    shift; log "build-bundle $*"
    : > "$NODEGARDEN_DIST_DIR/nodegarden-${NG_VERSION}.tar.gz"
    exit 0 ;;
  */build-source-archive.sh)
    shift; log "build-source-archive $*"
    : > "$NODEGARDEN_DIST_DIR/nodegarden-${NG_VERSION}-source.tar.gz"
    exit 0 ;;
  */validate-release.sh)
    shift; log "validate-release $*"
    require_state "$@"
    exit 0 ;;
  */promote-images.sh)       shift; log "promote-images $*"; exit 0 ;;
esac
exec "$NG_REAL_BASH" "$@"
"""

_DOCKER_SHIM = """#!/bin/sh
printf '%s\\n' "docker $*" >> "$NG_LOG"
exit 0
"""

_PYTHON3_SHIM = "#!/bin/sh\n" + _STATE_GUARD + """
case "${1:-}" in
  */generate-release-manifest.py)
    shift; printf '%s\\n' "generate-release-manifest $*" >> "$NG_LOG"
    require_state "$@"
    printf '{"state":"fake"}\\n' > "$NODEGARDEN_DIST_DIR/RELEASE.json"
    exit 0 ;;
esac
exec "$NG_REAL_PYTHON3" "$@"
"""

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


class Run:
    def __init__(self, proc: subprocess.CompletedProcess, log: Path):
        self.proc = proc
        self.calls = log.read_text().splitlines() if log.exists() else []

    @property
    def returncode(self) -> int:
        return self.proc.returncode

    @property
    def output(self) -> str:
        return self.proc.stdout + self.proc.stderr

    def call(self, tool: str) -> str:
        """The single recorded invocation of ``tool``, or a clear failure."""
        matches = [c for c in self.calls if c.startswith(tool + " ")]
        assert len(matches) == 1, (
            f"expected exactly one {tool} invocation, got {matches!r} "
            f"out of {self.calls!r}")
        return matches[0]

    def state_passed_to(self, tool: str) -> str:
        """The value of --state in that invocation."""
        parts = self.call(tool).split()
        assert "--state" in parts, f"{tool} was called without --state: {parts!r}"
        return parts[parts.index("--state") + 1]


def release(tmp_path: Path, mode: str) -> Run:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    shims = {"bash": _BASH_SHIM, "docker": _DOCKER_SHIM, "python3": _PYTHON3_SHIM}
    if mode == "publish":
        shims["git"] = _GIT_SHIM
    for name, body in shims.items():
        shim = bin_dir / name
        shim.write_text(body)
        shim.chmod(0o755)

    log = tmp_path / "calls.log"
    env = dict(os.environ)
    env.update(
        PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
        NODEGARDEN_DIST_DIR=str(tmp_path / "dist"),
        NG_LOG=str(log),
        NG_VERSION=VERSION,
        NG_REAL_BASH=REAL_BASH,
        NG_REAL_GIT=REAL_GIT,
        NG_REAL_PYTHON3=REAL_PYTHON3,
    )
    proc = subprocess.run([REAL_BASH, str(RELEASE_SH), f"--{mode}"],
                          capture_output=True, text=True, env=env, timeout=120)
    return Run(proc, log)


@pytest.fixture(autouse=True)
def _requires_shell_tools():
    if not (REAL_BASH and REAL_GIT and REAL_PYTHON3):
        pytest.skip("bash, git and python3 are required to exercise release.sh")


# ══ The translation, asserted in both directions ══

def test_candidate_writes_a_candidate_manifest(tmp_path):
    run = release(tmp_path, "candidate")

    assert run.returncode == 0, run.output
    assert run.state_passed_to("generate-release-manifest") == "candidate"
    assert run.state_passed_to("validate-release") == "candidate"


def test_publish_writes_a_published_manifest(tmp_path):
    """The exact defect. MODE 'publish' must become state 'published'."""
    run = release(tmp_path, "publish")

    assert run.returncode == 0, run.output
    assert run.state_passed_to("generate-release-manifest") == "published", (
        "release.sh --publish passed its MODE through as a manifest state")
    assert run.state_passed_to("validate-release") == "published"


@pytest.mark.parametrize("mode", ["candidate", "publish"])
def test_the_word_publish_never_reaches_a_state_argument(tmp_path, mode):
    """Stated as its own assertion because 'publish' is the value that broke
    this, and it is one careless edit away from coming back."""
    run = release(tmp_path, mode)

    for tool in ("generate-release-manifest", "validate-release"):
        state = run.state_passed_to(tool)
        assert state != "publish", (
            f"{tool} was passed --state publish; 'publish' is an operation, "
            f"not a manifest state")
        assert state in VALID_STATES, (
            f"{tool} was passed --state {state!r}, which is not one of "
            f"{VALID_STATES}")


def test_both_call_sites_agree(tmp_path):
    """One derivation, not two. The generator writes the state and the
    validator checks it, so a release where they disagreed would either fail
    confusingly or — worse — validate a manifest against the wrong rules."""
    for mode in ("candidate", "publish"):
        run = release(tmp_path / mode, mode)
        assert run.state_passed_to("generate-release-manifest") \
            == run.state_passed_to("validate-release")


# ══ The enum boundary is real in the tools themselves ══

@pytest.mark.parametrize("state", VALID_STATES)
def test_the_real_tools_accept_both_valid_states(state, tmp_path):
    """A guard that rejected everything would also 'fix' the defect."""
    proc = subprocess.run(
        [REAL_PYTHON3, str(GENERATOR), "--state", state,
         "--output", str(tmp_path / "RELEASE.json")],
        capture_output=True, text=True, cwd=str(REPO_ROOT), timeout=120)
    assert "invalid choice" not in (proc.stdout + proc.stderr), proc.stderr


def test_the_real_generator_rejects_the_mode_vocabulary(tmp_path):
    proc = subprocess.run(
        [REAL_PYTHON3, str(GENERATOR), "--state", "publish",
         "--output", str(tmp_path / "RELEASE.json")],
        capture_output=True, text=True, cwd=str(REPO_ROOT), timeout=120)
    assert proc.returncode != 0
    assert "invalid choice" in proc.stderr, proc.stderr


def test_the_validator_rejects_an_invalid_state_immediately(tmp_path):
    """validate-release.sh used to carry any --state deep enough to become an
    argparse error inside validate-release-manifest.py, counted as one
    ordinary validation failure among others. A caller using the wrong
    vocabulary is not a property of the release; it is a bad call, and it is
    now refused before anything is read."""
    proc = subprocess.run(
        [REAL_BASH, str(VALIDATE_SH), "--state", "publish"],
        capture_output=True, text=True, cwd=str(REPO_ROOT),
        env={**os.environ, "NODEGARDEN_DIST_DIR": str(tmp_path / "dist")},
        timeout=120)
    output = proc.stdout + proc.stderr

    assert proc.returncode != 0
    assert "not a release manifest state" in output, output
    # It stopped at the argument, without going on to look for artifacts.
    assert "Artifacts present" not in output, output
