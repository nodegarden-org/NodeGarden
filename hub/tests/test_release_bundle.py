"""The Existing-Linux release bundle: what a stranger actually receives.

D1 made NodeGarden installable. D2 makes it *distributable*, and the bundle
is where that distinction lives. Everything here pins one of two properties:

  NOTHING EXTRA TRAVELS.  The bundle is built from an explicit allow-list
  (scripts/release/bundle.manifest), never from ``tar -czf release.tar.gz .``.
  These tests fail in both directions — a missing file breaks an install, and
  an unexpected file is how a developer's .env, a probe document or a runtime
  database reaches somebody else's machine.

  IT WORKS WITHOUT THE REPOSITORY.  A tester has no git checkout, no git, no
  hub/ or frontend/ source, and no developer tooling. The bundle is extracted
  somewhere unrelated and must resolve every file it needs from itself. That
  is asserted against the installer's real file resolution, not by reading
  the manifest twice.

The artifacts are built once for the whole module: these are integration
tests of the release tooling, and building them is the thing under test.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import tarfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_DIR = REPO_ROOT / "scripts" / "release"
BUNDLE_MANIFEST = RELEASE_DIR / "bundle.manifest"
VERSION = (REPO_ROOT / "VERSION").read_text().strip()


def _manifest_entries() -> list[tuple[str, str, str, str]]:
    entries = []
    for line in BUNDLE_MANIFEST.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        origin, mode, source, dest = line.split()
        entries.append((origin, mode, source, dest))
    return entries


@pytest.fixture(scope="module")
def release(tmp_path_factory):
    """Build a candidate release into a scratch dist/ and hand back the paths."""
    dist = tmp_path_factory.mktemp("dist")
    env = {"NODEGARDEN_DIST_DIR": str(dist)}

    manifest = dist / "RELEASE.json"
    subprocess.run(
        ["python3", str(RELEASE_DIR / "generate-release-manifest.py"),
         "--state", "candidate", "--output", str(manifest)],
        check=True, capture_output=True, text=True)

    def run(script: str, *args: str):
        import os
        result = subprocess.run(
            ["bash", str(RELEASE_DIR / script), *args],
            env={**os.environ, **env}, capture_output=True, text=True)
        assert result.returncode == 0, \
            f"{script} failed:\n{result.stdout}\n{result.stderr}"
        return result

    run("build-bundle.sh", "--release-manifest", str(manifest))
    run("build-source-archive.sh")

    return {
        "dist": dist,
        "bundle": dist / f"nodegarden-{VERSION}.tar.gz",
        "source": dist / f"nodegarden-{VERSION}-source.tar.gz",
        "manifest": manifest,
        "prefix": f"nodegarden-{VERSION}",
    }


@pytest.fixture(scope="module")
def bundle_files(release) -> list[str]:
    with tarfile.open(release["bundle"]) as archive:
        return sorted(m.name for m in archive.getmembers() if m.isfile())


@pytest.fixture(scope="module")
def extracted(release, tmp_path_factory) -> Path:
    """The bundle unpacked somewhere with no relationship to the checkout.

    Deliberately not a subdirectory of the repository: the whole claim is
    that nothing here reaches back into a source tree, and a test that
    unpacked inside the repo could not tell the difference.
    """
    target = tmp_path_factory.mktemp("elsewhere")
    with tarfile.open(release["bundle"]) as archive:
        archive.extractall(target)
    return target / release["prefix"]


# ── The allow-list is the bundle ───────────────────────────────

def test_bundle_contains_exactly_what_the_allow_list_names(release, bundle_files):
    expected = sorted(f"{release['prefix']}/{dest}"
                      for _, _, _, dest in _manifest_entries())
    assert bundle_files == expected


def test_bundle_carries_no_source_tree(bundle_files):
    """A released install pulls images. It never builds them, so it has no
    reason to carry the code they are built from."""
    forbidden_roots = ("hub/", "frontend/", "firmware/", "docs/", "tools/",
                       "tests/", ".github/")
    for name in bundle_files:
        relative = name.split("/", 1)[1]
        assert not relative.startswith(forbidden_roots), \
            f"{relative} is source, not installation material"


@pytest.mark.parametrize("pattern,what", [
    (r"(^|/)\.env$", "a real environment file"),
    (r"(^|/)password_file$", "MQTT credentials"),
    (r"\.(db|sqlite|sqlite3)$", "a runtime database"),
    (r"(^|/)\.git", "git metadata"),
    (r"node_modules/", "a dependency tree"),
    (r"dev_secrets\.h$", "developer credentials"),
    (r"PROBE", "a developer probe document"),
    (r"docker-compose\.override\.yml$", "the developer Compose override"),
    (r"\.pio/", "a PlatformIO cache"),
    (r"install\.log$", "an installation log"),
])
def test_bundle_never_contains(bundle_files, pattern, what):
    matches = [n for n in bundle_files if re.search(pattern, n)]
    assert not matches, f"bundle contains {what}: {matches}"


def test_bundle_extracts_to_one_versioned_directory(release):
    with tarfile.open(release["bundle"]) as archive:
        tops = {m.name.split("/")[0] for m in archive.getmembers()}
    assert tops == {release["prefix"]}


def test_archive_layout_is_deterministic(release):
    """Same content selection, same layout — sorted, with no developer
    ownership or timestamps riding along."""
    with tarfile.open(release["bundle"]) as archive:
        members = archive.getmembers()
    names = [m.name for m in members]
    assert names == sorted(names)
    for member in members:
        assert member.uid == 0 and member.gid == 0
        assert member.uname in ("", "root")


# ── The bundle knows its own version ───────────────────────────

def test_bundle_version_matches_its_filename(release, extracted):
    assert (extracted / "VERSION").read_text().strip() == VERSION
    assert release["bundle"].name == f"nodegarden-{VERSION}.tar.gz"


def test_bundle_release_manifest_matches_its_filename(extracted):
    manifest = json.loads((extracted / "RELEASE.json").read_text())
    assert manifest["version"] == VERSION


def test_bundle_readme_names_this_version(extracted):
    readme = (extracted / "README-INSTALL.md").read_text()
    assert f"NodeGarden {VERSION}" in readme
    assert f"nodegarden-{VERSION}.tar.gz" in readme


def test_bundle_compose_pins_no_floating_tag(extracted):
    compose = (extracted / "docker-compose.yml").read_text()
    for floating in ("latest", "main", "master", "edge", "nightly"):
        assert f":{floating}" not in compose, \
            f"the shipped Compose file names the floating tag {floating!r}"


def test_bundle_compose_uses_the_canonical_namespace(extracted):
    compose = (extracted / "docker-compose.yml").read_text()
    assert "ghcr.io/nodegarden-org/" in compose
    assert "nodegarden-app" not in compose


# ── License ────────────────────────────────────────────────────

def test_bundle_carries_the_license_verbatim(extracted):
    assert (extracted / "LICENSE").read_bytes() == \
        (REPO_ROOT / "LICENSE").read_bytes()


# ── Installation without a repository ──────────────────────────

def test_installer_resolves_every_shipped_file_from_the_bundle(extracted):
    """The installer's own file resolution, run inside the extracted bundle.

    install.sh copies three files out of $SCRIPT_DIR into $BASE. This sources
    the *extracted* installer and calls the real install_shipped_file for
    each of them, so the test fails if the bundle omits one — rather than if
    somebody forgets to update a list.
    """
    base = extracted.parent / "base"
    (base / "config" / "mosquitto").mkdir(parents=True)
    script = f"""
source {shlex.quote(str(extracted / 'install.sh'))}
SCRIPT_DIR={shlex.quote(str(extracted))}
BASE={shlex.quote(str(base))}
install_shipped_file "$SCRIPT_DIR/docker-compose.yml" "$BASE/docker-compose.yml"
install_shipped_file "$SCRIPT_DIR/config/mosquitto/mosquitto.conf" \
                     "$BASE/config/mosquitto/mosquitto.conf"
install_shipped_file "$SCRIPT_DIR/scripts/nodegarden-report" "$BASE/nodegarden-report"
printf 'RESOLVED\\n'
"""
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert "RESOLVED" in result.stdout, result.stderr
    assert (base / "docker-compose.yml").exists()
    assert (base / "config" / "mosquitto" / "mosquitto.conf").exists()
    assert (base / "nodegarden-report").exists()


def test_installer_reads_its_version_from_the_bundle(extracted):
    """No .env, no override, no git: the bundle's own VERSION is what pins
    the images, and it must resolve to a non-floating version."""
    script = f"""
source {shlex.quote(str(extracted / 'install.sh'))}
resolve_install_version {shlex.quote(str(extracted))} /nonexistent/.env 0 0 ""
"""
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == VERSION


def test_product_install_paths_never_reach_outside_the_bundle(extracted):
    """Every $SCRIPT_DIR path the installer touches is either in the bundle
    or is guarded behind the developer --build branch.

    This is the contract that keeps "no source checkout required" true as
    install.sh changes. A new $SCRIPT_DIR/<something> that the bundle does
    not ship fails here, at the moment it is added.
    """
    text = (extracted / "install.sh").read_text()
    referenced = set(re.findall(r'\$SCRIPT_DIR/([A-Za-z0-9_./-]+)', text))

    # Resolvable from the bundle itself.
    shipped = {p for p in referenced if (extracted / p).exists()}

    # Developer-only build contexts. install.sh reaches for these solely
    # inside `if [ "$BUILD_MODE" -eq 1 ]`, and fails clearly when they are
    # absent — which is exactly what a product bundle wants.
    developer_only = {"hub/Dockerfile", "frontend/Dockerfile"}

    unresolved = referenced - shipped - developer_only
    assert not unresolved, (
        "install.sh reads these from the source checkout, and the bundle "
        f"does not ship them: {sorted(unresolved)}"
    )


def test_build_mode_fails_clearly_inside_a_bundle(extracted):
    """--build is a developer path. In a bundle it must say so, not fail with
    a Docker error about a missing context."""
    text = (extracted / "install.sh").read_text()
    assert "--build needs a NodeGarden source checkout" in text


def test_bundle_needs_no_git(extracted):
    """Nothing on the product install path shells out to git.

    A tester has no repository and may not even have git installed. Prose
    that mentions git — a comment, or the message pointing a developer at a
    clone — is fine; what must not exist is git in command position.
    """
    lines = [line for line in (extracted / "install.sh").read_text().splitlines()
             if not line.lstrip().startswith("#")]
    invocations = [line for line in lines
                   if re.search(r'(^|[;&|(`]|\$\()\s*git\s', line)]
    assert not invocations, \
        f"install.sh invokes git on the product path: {invocations}"


# ── Source archive ─────────────────────────────────────────────

def test_source_archive_extracts_to_one_versioned_directory(release):
    with tarfile.open(release["source"]) as archive:
        tops = {m.name.split("/")[0] for m in archive.getmembers()}
    assert tops == {f"nodegarden-{VERSION}-source"}


def test_source_archive_carries_the_agpl_obligations(release):
    prefix = f"nodegarden-{VERSION}-source"
    with tarfile.open(release["source"]) as archive:
        names = set(archive.getnames())
    for required in ("LICENSE", "DCO", "CONTRIBUTING.md", "TRADEMARK.md",
                     "docs/PLUGIN_POLICY.md", "VERSION",
                     "hub/Dockerfile", "frontend/Dockerfile",
                     "firmware/platformio.ini",
                     "frontend/THIRD_PARTY_LICENSES.md",
                     "frontend/public/fonts/inter/OFL.txt"):
        assert f"{prefix}/{required}" in names, f"source archive lost {required}"


def test_source_archive_carries_no_untracked_or_local_state(release):
    with tarfile.open(release["source"]) as archive:
        names = archive.getnames()
    # Tracked evidence documents under docs/ are source and belong here —
    # they are the project's record of what was measured. What must not
    # appear is anything git never tracked, plus local state and secrets.
    for pattern in (r"/\.git/", r"/\.env$", r"node_modules/", r"/\.pio/",
                    r"dev_secrets\.h$", r"password_file$", r"/data/"):
        matches = [n for n in names if re.search(pattern, n)]
        assert not matches, f"source archive contains {pattern}: {matches[:5]}"


def test_source_archive_contains_only_tracked_content(release):
    """`git archive` cannot emit an untracked file, and this proves the
    archive was built that way rather than from a working directory."""
    tracked = set(subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-tree", "-r", "--name-only", "HEAD"],
        check=True, capture_output=True, text=True).stdout.split())
    prefix = f"nodegarden-{VERSION}-source/"
    with tarfile.open(release["source"]) as archive:
        shipped = {m.name[len(prefix):] for m in archive.getmembers() if m.isfile()}
    assert shipped <= tracked, \
        f"source archive holds untracked files: {sorted(shipped - tracked)[:5]}"


def test_source_archive_describes_the_version_it_is_named_after(release):
    prefix = f"nodegarden-{VERSION}-source"
    with tarfile.open(release["source"]) as archive:
        member = archive.extractfile(f"{prefix}/VERSION")
        assert member is not None
        assert member.read().decode().strip() == VERSION


# ── Checksums ──────────────────────────────────────────────────

def test_checksums_verify(release, tmp_path):
    sums = release["dist"] / "SHA256SUMS"
    lines = []
    for artifact in (release["bundle"], release["source"], release["manifest"]):
        digest = subprocess.run(["sha256sum", artifact.name],
                                cwd=release["dist"], check=True,
                                capture_output=True, text=True).stdout
        lines.append(digest)
    sums.write_text("".join(lines))

    result = subprocess.run(["sha256sum", "-c", "SHA256SUMS"],
                            cwd=release["dist"], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count(": OK") == 3
