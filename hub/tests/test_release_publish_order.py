"""Nothing becomes public until everything has passed.

THE DEFECT THIS PINS
--------------------
build-images.sh --mode publish pushed the multi-platform index straight to
GHCR as part of the build. So the order was:

    build -> PUSH -> smoke -> manifest -> bundle -> scan -> validate

The versioned reference — immutable, pullable, installable — existed before a
single smoke test had run, before the secret scan, and before the release was
validated at all. Every check after the push was a check that could no longer
prevent anything: it could only report, afterwards, that something already
published was wrong.

The order is now:

    build exact OCI object -> load it -> amd64 smoke -> arm64 smoke
        -> manifest -> bundle -> source -> checksums -> scan -> validate
        -> PROMOTE the exact qualified bytes -> verify the registry got them

TWO HARNESSES
-------------
order       release.sh is executed unmodified with a PATH of fakes. Each step
            can be made to fail on demand, and promotion is observable as a
            recorded invocation. The question every test asks is the same
            one: did anything reach the registry?

promotion   promote-images.sh is executed unmodified against a real
            dist/images.json and real OCI layout directories, with a fake
            docker standing in for a registry. This is where the exact-digest
            source, the post-push verification and the immutability rules are
            proved.

No GHCR, no network, no registry, no images. Nothing here can publish.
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
RELEASE_SH = RELEASE_DIR / "release.sh"
PROMOTE_SH = RELEASE_DIR / "promote-images.sh"
VERSION = (REPO_ROOT / "VERSION").read_text().strip()

REAL_BASH = shutil.which("bash")
REAL_GIT = shutil.which("git")
REAL_PYTHON3 = shutil.which("python3")

GHCR = "ghcr.io/nodegarden-org"

# Distinct, well-formed digests. Distinct because every claim in this file is
# about one specific set of bytes rather than another.
def _digest(seed: str) -> str:
    return "sha256:" + (seed * 64)[:64]

HUB_INDEX = _digest("a1")
HUB_AMD64 = _digest("a2")
HUB_ARM64 = _digest("a3")
FRONTEND_INDEX = _digest("b1")
FRONTEND_AMD64 = _digest("b2")
FRONTEND_ARM64 = _digest("b3")
OTHER_INDEX = _digest("cc")

QUALIFIED = {
    "hub": {"index_digest": HUB_INDEX,
            "platforms": {"linux/amd64": HUB_AMD64, "linux/arm64": HUB_ARM64}},
    "frontend": {"index_digest": FRONTEND_INDEX,
                 "platforms": {"linux/amd64": FRONTEND_AMD64,
                               "linux/arm64": FRONTEND_ARM64}},
}


@pytest.fixture(autouse=True)
def _requires_shell_tools():
    if not (REAL_BASH and REAL_GIT and REAL_PYTHON3):
        pytest.skip("bash, git and python3 are required to exercise release.sh")


# ══════════════════════════════════════════════════════════════
# HARNESS 1 — the order release.sh actually runs its steps in
# ══════════════════════════════════════════════════════════════

# Every sibling script release.sh calls, each failable through the
# environment. Promotion is recorded rather than performed: whether it was
# reached at all is the entire subject of this half of the file.
_ORDER_BASH_SHIM = """#!/bin/sh
log() { printf '%s\\n' "$*" >> "$NG_LOG"; }
fail_if() {  # fail_if <var name>
  eval "code=\\${$1:-0}"
  if [ "$code" != "0" ]; then
    echo "injected failure: $1" >&2
    exit "$code"
  fi
}
case "${1:-}" in
  */build-images.sh)
    shift; log "build-images $*"
    fail_if NG_FAIL_BUILD
    mkdir -p "$NODEGARDEN_DIST_DIR/oci/hub" "$NODEGARDEN_DIST_DIR/oci/frontend"
    printf '{}\\n' > "$NODEGARDEN_DIST_DIR/images.json"
    exit 0 ;;
  */smoke-images.sh)
    shift; log "smoke-images $*"
    case "$*" in
      *"linux/amd64"*) fail_if NG_FAIL_SMOKE_AMD64 ;;
      *"linux/arm64"*) fail_if NG_FAIL_SMOKE_ARM64 ;;
    esac
    exit 0 ;;
  */build-bundle.sh)
    shift; log "build-bundle $*"
    fail_if NG_FAIL_BUNDLE
    : > "$NODEGARDEN_DIST_DIR/nodegarden-${NG_VERSION}.tar.gz"
    exit 0 ;;
  */build-source-archive.sh)
    shift; log "build-source-archive $*"
    fail_if NG_FAIL_SOURCE
    : > "$NODEGARDEN_DIST_DIR/nodegarden-${NG_VERSION}-source.tar.gz"
    exit 0 ;;
  */validate-release.sh)
    shift; log "validate-release $*"
    fail_if NG_FAIL_VALIDATE
    exit 0 ;;
  */promote-images.sh)
    shift; log "promote-images $*"
    exit 0 ;;
esac
exec "$NG_REAL_BASH" "$@"
"""

# Never runs anything. arm64 is executable, so the runtime gate is not what
# any of these tests is about.
_ORDER_DOCKER_SHIM = """#!/bin/sh
printf '%s\\n' "docker $*" >> "$NG_LOG"
exit 0
"""

_ORDER_PYTHON3_SHIM = """#!/bin/sh
case "${1:-}" in
  */generate-release-manifest.py)
    shift; printf '%s\\n' "generate-release-manifest $*" >> "$NG_LOG"
    if [ "${NG_FAIL_MANIFEST:-0}" != "0" ]; then
      echo "injected failure: NG_FAIL_MANIFEST" >&2
      exit "$NG_FAIL_MANIFEST"
    fi
    printf '{"state":"published"}\\n' > "$NODEGARDEN_DIST_DIR/RELEASE.json"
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

    def invoked(self, needle: str) -> bool:
        return any(needle in call for call in self.calls)

    @property
    def promoted(self) -> bool:
        """Did anything at all reach the registry?"""
        return self.invoked("promote-images")


def release(tmp_path: Path, **failures: str) -> Run:
    """Run the real release.sh --publish, failing one step on demand."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    for name, body in {"bash": _ORDER_BASH_SHIM,
                       "docker": _ORDER_DOCKER_SHIM,
                       "python3": _ORDER_PYTHON3_SHIM,
                       "git": _GIT_SHIM}.items():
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
        **failures,
    )
    proc = subprocess.run([REAL_BASH, str(RELEASE_SH), "--publish"],
                          capture_output=True, text=True, env=env, timeout=180)
    return Run(proc, log)


# ══ TEST A — build failure ══

def test_build_failure_promotes_nothing(tmp_path):
    run = release(tmp_path, NG_FAIL_BUILD="1")

    assert run.returncode != 0, run.output
    assert run.invoked("build-images --mode publish")
    assert not run.promoted, "a failed build still reached the registry"


# ══ TEST B — amd64 smoke failure ══

def test_amd64_smoke_failure_promotes_nothing(tmp_path):
    """The amd64 image is the one most people install. Before this pass it
    was already published by the time it was first started."""
    run = release(tmp_path, NG_FAIL_SMOKE_AMD64="1")

    assert run.returncode != 0, run.output
    assert run.invoked("smoke-images --platform linux/amd64")
    assert not run.promoted, "an image that failed its smoke test was published"


# ══ TEST C — arm64 smoke failure ══

def test_arm64_smoke_failure_promotes_nothing(tmp_path):
    run = release(tmp_path, NG_FAIL_SMOKE_ARM64="1")

    assert run.returncode != 0, run.output
    assert run.invoked("smoke-images --platform linux/arm64")
    assert not run.promoted


# ══ TEST D — manifest / bundle / checksum failure ══

@pytest.mark.parametrize("knob,step", [
    ("NG_FAIL_MANIFEST", "generate-release-manifest"),
    ("NG_FAIL_BUNDLE", "build-bundle"),
    ("NG_FAIL_SOURCE", "build-source-archive"),
])
def test_artifact_failure_promotes_nothing(tmp_path, knob, step):
    run = release(tmp_path / knob, **{knob: "1"})

    assert run.returncode != 0, run.output
    assert run.invoked(step)
    assert not run.promoted


# ══ TEST E — scan / final validation failure ══

def test_validation_failure_promotes_nothing(tmp_path):
    """The last gate, and the one that runs the artifact scan. A release that
    fails it must leave the registry exactly as it found it."""
    run = release(tmp_path, NG_FAIL_VALIDATE="1")

    assert run.returncode != 0, run.output
    assert run.invoked("validate-release --state published")
    assert not run.promoted, "a release that failed validation was published"


# ══ TEST F — the happy path still publishes ══

def test_successful_qualification_promotes(tmp_path):
    """A pipeline that never published would also 'fix' the defect."""
    run = release(tmp_path)

    assert run.returncode == 0, run.output
    assert run.promoted, f"a fully qualified release published nothing:\n{run.calls}"


def test_promotion_is_the_last_step(tmp_path):
    """Ordering, read off the recorded sequence rather than off the source.

    Everything that can refuse the release must already have run, so the
    promotion is the final entry in the log.
    """
    run = release(tmp_path)
    assert run.returncode == 0, run.output

    order = [c.split()[0] for c in run.calls if not c.startswith("docker")]
    assert order[-1] == "promote-images", order

    for step in ("build-images", "smoke-images", "generate-release-manifest",
                 "build-bundle", "build-source-archive", "validate-release"):
        assert order.index(step) < order.index("promote-images"), (
            f"{step} ran after the images were already public: {order}")


def test_both_platforms_are_smoked_before_promotion(tmp_path):
    """'native, then arm64' used to mean an arm64 host smoked arm64 twice and
    amd64 never. Both are named explicitly now, so both are proved."""
    run = release(tmp_path)
    assert run.returncode == 0, run.output

    assert run.invoked("smoke-images --platform linux/amd64")
    assert run.invoked("smoke-images --platform linux/arm64")


def test_candidate_mode_never_promotes(tmp_path):
    """A candidate publishes nothing — that is what makes it a candidate."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    for name, body in {"bash": _ORDER_BASH_SHIM,
                       "docker": _ORDER_DOCKER_SHIM,
                       "python3": _ORDER_PYTHON3_SHIM}.items():
        shim = bin_dir / name
        shim.write_text(body)
        shim.chmod(0o755)
    log = tmp_path / "calls.log"
    env = dict(os.environ)
    env.update(
        PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
        NODEGARDEN_DIST_DIR=str(tmp_path / "dist"),
        NG_LOG=str(log), NG_VERSION=VERSION,
        NG_REAL_BASH=REAL_BASH, NG_REAL_PYTHON3=REAL_PYTHON3,
    )
    proc = subprocess.run([REAL_BASH, str(RELEASE_SH), "--candidate"],
                          capture_output=True, text=True, env=env, timeout=180)
    run = Run(proc, log)

    assert run.returncode == 0, run.output
    assert not run.promoted
    assert run.invoked("validate-release --state candidate")


# ══════════════════════════════════════════════════════════════
# HARNESS 2 — promote-images.sh against a fake registry
# ══════════════════════════════════════════════════════════════

# A registry made of files. Each ref has a .digest (what the registry holds)
# and a .raw (the index document it serves). `imagetools create` writes both,
# so "what the registry holds afterwards" is a real consequence of the push
# rather than something the test asserts into being.
#
# NG_CORRUPT_PUSH makes the registry store something other than what was
# pushed. Nothing in reality should do that — which is exactly why the
# verification step after promotion has to be proved to notice.
_REGISTRY_DOCKER_SHIM = """#!/bin/sh
log() { printf '%s\\n' "$*" >> "$NG_LOG"; }
slot() { printf '%s/%s' "$NG_REGISTRY" "$(printf '%s' "$1" | tr '/:' '__')"; }

if [ "${1:-}" = "buildx" ] && [ "${2:-}" = "imagetools" ]; then
  action="$3"; shift 3
  case "$action" in
    inspect)
      ref="$1"; shift
      file="$(slot "$ref")"
      [ -f "${file}.digest" ] || { echo "manifest unknown" >&2; exit 1; }
      case "$*" in
        *--raw*) cat "${file}.raw" ;;
        *) printf '"%s"\\n' "$(cat "${file}.digest")" ;;
      esac
      exit 0 ;;
    create)
      log "imagetools create $*"
      ref=""; source=""
      while [ $# -gt 0 ]; do
        case "$1" in
          --tag|-t) ref="$2"; shift 2 ;;
          oci-layout://*) source="$1"; shift ;;
          *) shift ;;
        esac
      done
      [ -n "$ref" ] || { echo "no --tag" >&2; exit 1; }
      [ -n "$source" ] || { echo "no oci-layout source" >&2; exit 1; }
      layout="${source#oci-layout://}"
      digest="${layout#*@}"
      layout="${layout%@*}"
      [ -d "$layout" ] || { echo "no such layout: $layout" >&2; exit 1; }
      [ -f "$layout/index.json" ] || { echo "not an OCI layout: $layout" >&2; exit 1; }
      file="$(slot "$ref")"
      if [ "${NG_CORRUPT_PUSH:-0}" = "1" ]; then
        printf '%s' "$NG_CORRUPT_DIGEST" > "${file}.digest"
      else
        printf '%s' "$digest" > "${file}.digest"
      fi
      cp "$layout/published-index.json" "${file}.raw"
      exit 0 ;;
  esac
fi
log "docker $*"
exit 0
"""


def platform_index(entry: dict) -> dict:
    """The index document a registry serves for a promoted image."""
    return {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": [
            {"mediaType": "application/vnd.oci.image.manifest.v1+json",
             "digest": digest, "size": 100,
             "platform": {"os": platform.split("/")[0],
                          "architecture": platform.split("/")[1]}}
            for platform, digest in sorted(entry["platforms"].items())
        ],
    }


@pytest.fixture
def promotion(tmp_path):
    """A qualified release on disk, a fake registry, and a way to promote."""
    dist = tmp_path / "dist"
    (dist / "oci").mkdir(parents=True)
    registry = tmp_path / "registry"
    registry.mkdir()
    log = tmp_path / "calls.log"

    qualified = json.loads(json.dumps(QUALIFIED))
    (dist / "images.json").write_text(json.dumps(qualified, indent=2))
    for name, entry in qualified.items():
        layout = dist / "oci" / name
        layout.mkdir()
        # Enough of a layout to be recognisable as one, plus the document the
        # fake registry will serve once these bytes are promoted.
        (layout / "index.json").write_text(json.dumps(
            {"schemaVersion": 2,
             "manifests": [{"digest": entry["index_digest"]}]}))
        (layout / "published-index.json").write_text(
            json.dumps(platform_index(entry)))

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {"docker": _REGISTRY_DOCKER_SHIM, "git": _GIT_SHIM}.items():
        shim = bin_dir / name
        shim.write_text(body)
        shim.chmod(0o755)

    def slot(ref: str, extension: str) -> Path:
        # Appended, never Path.with_suffix: the ref contains dots (0.1.0-alpha.1)
        # and with_suffix would replace the last of them instead of adding one,
        # putting the file somewhere the shell shim does not look.
        return registry / (ref.replace("/", "_").replace(":", "_") + extension)

    def publish_existing(name: str, index_digest: str) -> None:
        """Put an image in the registry before promotion runs."""
        entry = json.loads(json.dumps(QUALIFIED[name]))
        entry["index_digest"] = index_digest
        ref = f"{GHCR}/{name}:{VERSION}"
        slot(ref, ".digest").write_text(index_digest)
        slot(ref, ".raw").write_text(json.dumps(platform_index(entry)))

    def promote(**extra: str) -> Run:
        env = dict(os.environ)
        env.update(
            PATH=f"{bin_dir}{os.pathsep}{env['PATH']}",
            NODEGARDEN_DIST_DIR=str(dist),
            NG_LOG=str(log),
            NG_REGISTRY=str(registry),
            NG_REAL_GIT=REAL_GIT,
            **extra,
        )
        proc = subprocess.run([REAL_BASH, str(PROMOTE_SH)],
                              capture_output=True, text=True, env=env, timeout=120)
        return Run(proc, log)

    def registry_digest(name: str) -> str | None:
        path = slot(f"{GHCR}/{name}:{VERSION}", ".digest")
        return path.read_text() if path.exists() else None

    promote.dist = dist
    promote.publish_existing = publish_existing
    promote.registry_digest = registry_digest
    return promote


# ══ TEST G — the promotion source is the exact qualified digest ══

def test_promotion_pushes_the_exact_qualified_layout_by_digest(promotion):
    """Not 'an image built from the same source'. THE object, addressed by
    the content digest dist/images.json recorded before any of this."""
    run = promotion()
    assert run.returncode == 0, run.output

    creates = [c for c in run.calls if c.startswith("imagetools create")]
    assert len(creates) == 2, f"expected one push per image, got {creates!r}"

    for name, entry in QUALIFIED.items():
        layout = promotion.dist / "oci" / name
        expected = f"oci-layout://{layout}@{entry['index_digest']}"
        assert any(expected in c for c in creates), (
            f"{name} was not promoted from its qualified layout at its "
            f"qualified digest.\n  expected source: {expected}\n"
            f"  actual: {creates}")
        assert any(f"--tag {GHCR}/{name}:{VERSION}" in c for c in creates)


def test_promotion_rebuilds_nothing(promotion):
    """A rebuild would produce different bytes with an equally good claim to
    the version. The only thing that may happen here is a copy."""
    run = promotion()
    assert run.returncode == 0, run.output

    for call in run.calls:
        assert "buildx build" not in call, f"promotion rebuilt an image: {call}"


def test_promotion_records_what_it_published(promotion):
    run = promotion()
    assert run.returncode == 0, run.output

    assert promotion.registry_digest("hub") == HUB_INDEX
    assert promotion.registry_digest("frontend") == FRONTEND_INDEX


# ══ TEST H — the registry is verified afterwards ══

def test_registry_digest_mismatch_after_promotion_is_fatal(promotion):
    """If what the registry ends up holding is not what was qualified, the
    release says so loudly. It cannot un-publish — and does not pretend it
    can — but it must never report success over bytes it cannot vouch for."""
    run = promotion(NG_CORRUPT_PUSH="1", NG_CORRUPT_DIGEST=OTHER_INDEX)

    assert run.returncode != 0, run.output
    assert "does not hold the qualified object" in run.output, run.output
    assert OTHER_INDEX in run.output and HUB_INDEX in run.output
    # It is honest about the consequence rather than silent about it.
    assert "already visible" in run.output or "Do not announce" in run.output


def test_verification_checks_both_platforms(promotion):
    """An index that lost a platform in transit is a broken release even
    though its digest would still be 'a' digest."""
    run = promotion()
    assert run.returncode == 0, run.output

    output = run.output
    assert "linux/amd64" in output and "linux/arm64" in output
    for digest in (HUB_AMD64, HUB_ARM64, FRONTEND_AMD64, FRONTEND_ARM64):
        assert digest in output, f"{digest} was never verified:\n{output}"


# ══ Phase 17 — digest-aware immutability and resume ══

def test_absent_version_promotes_normally(promotion):
    """Nothing published yet: the ordinary case, and it must stay ordinary."""
    run = promotion()

    assert run.returncode == 0, run.output
    assert promotion.registry_digest("hub") == HUB_INDEX


def test_existing_version_without_override_is_refused(promotion):
    """The default rule, unchanged: a released version is not overwritten,
    and a human decides. Identical bytes are still refused without the
    override — 'nothing would change' is a claim worth making deliberately."""
    promotion.publish_existing("hub", HUB_INDEX)

    run = promotion()

    assert run.returncode != 0, run.output
    assert "already published" in run.output
    assert "NODEGARDEN_ALLOW_REPUBLISH=1" in run.output
    # And it stopped: the frontend was not pushed on the way past.
    assert promotion.registry_digest("frontend") is None


def test_existing_identical_digest_with_override_resumes(promotion):
    """The real failure this permits: two images are two registry writes, so
    a run can genuinely die with the Hub published and the Frontend not.
    Resuming must finish the job without republishing anything."""
    promotion.publish_existing("hub", HUB_INDEX)

    run = promotion(NODEGARDEN_ALLOW_REPUBLISH="1")

    assert run.returncode == 0, run.output
    assert "resuming, nothing to push" in run.output, run.output
    # The Hub was left exactly as it was — not re-pushed…
    creates = [c for c in run.calls if c.startswith("imagetools create")]
    assert not any("/hub:" in c for c in creates), (
        f"an already-published identical image was pushed again: {creates}")
    # …and the half that was missing got published.
    assert len(creates) == 1
    assert promotion.registry_digest("frontend") == FRONTEND_INDEX


def test_existing_different_digest_with_override_is_still_refused(promotion):
    """The line that must never move.

    NODEGARDEN_ALLOW_REPUBLISH means 'resume identical content'. It does not
    mean 'overwrite a release'. Somebody may have installed this version, and
    a version that means two different things is worse than a bad version.
    """
    promotion.publish_existing("hub", OTHER_INDEX)

    run = promotion(NODEGARDEN_ALLOW_REPUBLISH="1")

    assert run.returncode != 0, run.output
    assert "DIFFERENT bytes" in run.output, run.output
    assert "refused whether or not" in run.output, run.output
    # The published bytes are untouched.
    assert promotion.registry_digest("hub") == OTHER_INDEX
    creates = [c for c in run.calls if c.startswith("imagetools create")]
    assert not any("/hub:" in c for c in creates), (
        f"a published release was overwritten with different bytes: {creates}")


def test_a_missing_layout_is_refused(promotion):
    """images.json describing an object that is not on disk means the digests
    it names cannot be the bytes that would be published."""
    shutil.rmtree(promotion.dist / "oci" / "frontend")

    run = promotion()

    assert run.returncode != 0, run.output
    assert "no qualified OCI layout" in run.output, run.output
