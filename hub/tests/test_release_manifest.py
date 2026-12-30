"""RELEASE.json, the version contract, and the firmware a release ships.

Three things are pinned here, and each one has a specific way of going wrong.

  THE VERSION CONTRACT.  VERSION is the source of truth; the git tag must
  agree with it; and no release artifact may carry a floating tag. The
  failure this prevents is a tag that says alpha.2 while the software inside
  is alpha.1 — which nobody notices until a tester reports a bug against a
  version that was never built.

  THE MANIFEST.  A published release must know its digests and both its
  platforms. A candidate may not know them, but may not invent them either:
  a placeholder digest is indistinguishable from a real one once written
  down, so the generator refuses to produce one and the validator refuses to
  accept one.

  THE FIRMWARE SEED.  RELEASE.json records the SHA-256 of the firmware the
  Hub image actually carries. Hashing one file and packaging another is a
  quiet, total failure, so the manifest, the binary and the image are
  checked against each other rather than each being checked alone.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import subprocess
import tarfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_DIR = REPO_ROOT / "scripts" / "release"
LIB_SH = RELEASE_DIR / "lib.sh"
VERSION = (REPO_ROOT / "VERSION").read_text().strip()

FIRMWARE_DIR = REPO_ROOT / "hub" / "firmware_targets" / "esp32" / "release"
FIRMWARE_BINARY = FIRMWARE_DIR / "firmware.bin"
FIRMWARE_MANIFEST = FIRMWARE_DIR / "firmware.json"


def _load(script: str, name: str):
    """Import one of the release scripts as a module, so the tests assert on
    the same functions the pipeline runs rather than on a copy of the rules."""
    spec = importlib.util.spec_from_file_location(name, RELEASE_DIR / script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validator = _load("validate-release-manifest.py", "ng_release_validator")
generator = _load("generate-release-manifest.py", "ng_release_generator")


def _lib(body: str, check: bool = True):
    return subprocess.run(
        ["bash", "-c", f"source {LIB_SH}\n{body}"],
        capture_output=True, text=True, check=check)


def _generate(state: str, **kwargs) -> dict:
    return generator.build(
        state,
        kwargs.get("images", {}),
        kwargs.get("tag"),
        kwargs.get("released_at"),
    )


@pytest.mark.parametrize("kind", ["missing", "duplicate", "symlink", "hardlink", "corrupt"])
def test_bundle_requires_one_regular_manifest(tmp_path, kind):
    bundle = tmp_path / "bundle.tar.gz"
    raw = b'{"product": "NodeGarden"}\n'
    target = f"nodegarden-{VERSION}/RELEASE.json"
    with tarfile.open(bundle, "w:gz") as archive:
        other = tarfile.TarInfo("other.json")
        other.size = len(raw)
        archive.addfile(other, io.BytesIO(raw))
        if kind == "duplicate":
            for _ in range(2):
                entry = tarfile.TarInfo(target)
                entry.size = len(raw)
                archive.addfile(entry, io.BytesIO(raw))
        if kind in ("symlink", "hardlink"):
            entry = tarfile.TarInfo(target)
            entry.type = tarfile.SYMTYPE if kind == "symlink" else tarfile.LNKTYPE
            entry.linkname = other.name
            archive.addfile(entry)
    if kind == "corrupt":
        bundle.write_bytes(b"unreadable")
    assert validator.check_bundle(bundle, VERSION, raw)


# ── The version contract ───────────────────────────────────────

def test_repository_version_is_a_valid_closed_alpha_version():
    result = _lib(f'validate_version "{VERSION}"', check=False)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("bad", [
    "latest", "main", "0.1.0", "0.1.0-beta.1", "v0.1.0-alpha.1",
    "0.1.0-alpha", "0.1-alpha.1", "", "0.1.0-alpha.1-dirty",
])
def test_invalid_versions_are_refused(bad):
    result = _lib(f'validate_version "{bad}"', check=False)
    assert result.returncode != 0, f"{bad!r} was accepted as a release version"


def test_the_release_tag_is_v_plus_version():
    assert _lib(f'version_tag "{VERSION}"').stdout.strip() == f"v{VERSION}"


def test_a_tag_that_disagrees_with_version_is_refused():
    """The failure this exists for: tagging v0.1.0-alpha.2 while VERSION
    still says 0.1.0-alpha.1."""
    result = _lib(
        f'require_tag_matches_version "refs/tags/v0.1.0-alpha.99" "{VERSION}"',
        check=False)
    assert result.returncode != 0
    assert "VERSION" in result.stderr


def test_a_matching_tag_is_accepted():
    result = _lib(
        f'require_tag_matches_version "refs/tags/v{VERSION}" "{VERSION}"',
        check=False)
    assert result.returncode == 0, result.stderr


def test_the_pipeline_never_rewrites_version():
    """Changing the released version is a source change a human signs off.
    No release script may write the file."""
    for script in RELEASE_DIR.glob("*"):
        if not script.is_file():
            continue
        text = script.read_text()
        assert "> \"$REPO_ROOT/VERSION\"" not in text
        assert 'VERSION\").write_text' not in text


def test_the_shipped_env_example_pins_the_version_being_released():
    """The bundle carries VERSION and .env.example side by side.

    .env.example is reference material, not installer input — install.sh
    reads VERSION — so a stale pin here breaks nothing at install time and
    is therefore exactly the kind of drift nobody notices. What it does do
    is tell an operator, in the artifact they were shipped, that they are
    running a version they are not. Bumping VERSION without bumping this
    fails here rather than in somebody's support request.
    """
    line = f"NODEGARDEN_VERSION={VERSION}"
    text = (REPO_ROOT / ".env.example").read_text()
    assert line in text.splitlines(), (
        f".env.example does not pin {VERSION!r}; the repository VERSION and "
        "the example a user is shipped disagree about what this release is"
    )


# ── Manifest generation ────────────────────────────────────────

def test_candidate_manifest_states_that_nothing_was_published():
    manifest = _generate("candidate")
    assert manifest["state"] == "candidate"
    assert manifest["images"]["hub"]["index_digest"] is None
    assert "not published" in manifest["note"]


def test_candidate_manifest_carries_no_placeholder_digest():
    manifest = _generate("candidate")
    blob = json.dumps(manifest)
    for placeholder in ("sha256:0000", "TODO", "PLACEHOLDER", "xxxx", "unknown-digest"):
        assert placeholder not in blob


def _digests(**platforms) -> dict:
    return {"index_digest": "sha256:" + "a" * 64,
            "platforms": {p: "sha256:" + h * 64 for p, h in platforms.items()}}


BOTH_PLATFORMS = {"linux/amd64": "b", "linux/arm64": "c"}


@pytest.fixture
def clean_tree(monkeypatch):
    """Report a clean working tree.

    The published-manifest rules below are about digests, platforms and tags.
    On a developer's machine the tree is usually dirty, and that check fires
    first — so it is neutralised here to let each rule be tested on its own.
    ``test_published_manifest_requires_a_clean_tree`` covers the check itself.
    """
    monkeypatch.setattr(generator.subprocess, "call", lambda *a, **k: 0)


def test_published_manifest_requires_a_clean_tree():
    """Only meaningful because this suite normally runs on a dirty tree —
    which is exactly the situation the rule exists for."""
    if not generator.subprocess.call(
            ["git", "-C", str(REPO_ROOT), "diff", "--quiet", "HEAD", "--"]) != 0:
        pytest.skip("working tree is clean; nothing to prove here")
    with pytest.raises(generator.ManifestError, match="uncommitted changes"):
        _generate("published", images={"hub": _digests(**BOTH_PLATFORMS),
                                       "frontend": _digests(**BOTH_PLATFORMS)},
                  tag=f"v{VERSION}")


def test_published_manifest_requires_digests(clean_tree):
    with pytest.raises(generator.ManifestError, match="index digest"):
        _generate("published", tag=f"v{VERSION}")


def test_published_manifest_requires_both_platforms(clean_tree):
    one_platform = {
        "hub": _digests(**{"linux/amd64": "b"}),
        "frontend": _digests(**BOTH_PLATFORMS),
    }
    with pytest.raises(generator.ManifestError, match="linux/arm64"):
        _generate("published", images=one_platform, tag=f"v{VERSION}")


def test_published_manifest_refuses_a_mismatched_tag(clean_tree):
    both = {name: _digests(**BOTH_PLATFORMS) for name in ("hub", "frontend")}
    with pytest.raises(generator.ManifestError, match="does not match VERSION"):
        _generate("published", images=both, tag="v9.9.9-alpha.1")


def test_a_published_manifest_with_everything_is_accepted(clean_tree):
    both = {name: _digests(**BOTH_PLATFORMS) for name in ("hub", "frontend")}
    manifest = _generate("published", images=both, tag=f"v{VERSION}")
    assert manifest["state"] == "published"
    assert manifest["git_tag"] == f"v{VERSION}"
    assert validator.validate(manifest, "published") == []


@pytest.mark.parametrize("identical", [True, False])
def test_published_bundle_preserves_exact_manifest_bytes(clean_tree, tmp_path, identical):
    both = {name: _digests(**BOTH_PLATFORMS) for name in ("hub", "frontend")}
    manifest = _generate("published", images=both, tag=f"v{VERSION}")
    path = tmp_path / "RELEASE.json"
    path.write_bytes(json.dumps(manifest).encode() + b"\n")
    bundle = tmp_path / "bundle.tar.gz"
    raw = path.read_bytes() if identical else path.read_bytes().rstrip()
    with tarfile.open(bundle, "w:gz") as archive:
        entry = tarfile.TarInfo(f"nodegarden-{VERSION}/RELEASE.json")
        entry.size = len(raw)
        archive.addfile(entry, io.BytesIO(raw))
    result = subprocess.run(
        ["python3", str(RELEASE_DIR / "validate-release-manifest.py"),
         "--state", "published", "--manifest", str(path), "--bundle", str(bundle)],
        capture_output=True, text=True, timeout=15)
    assert (result.returncode == 0) == identical, result.stderr
    if not identical:
        assert "bundled RELEASE.json differs from dist/RELEASE.json" in result.stderr


def test_manifest_records_the_canonical_identity():
    manifest = _generate("candidate")
    assert manifest["product"] == "NodeGarden"
    assert manifest["source"] == "https://github.com/nodegarden-org/NodeGarden"
    assert manifest["license"] == "AGPL-3.0-only"
    assert manifest["version"] == VERSION


def test_manifest_image_references_are_versioned_and_namespaced():
    manifest = _generate("candidate")
    for name in ("hub", "frontend"):
        reference = manifest["images"][name]["reference"]
        assert reference == f"ghcr.io/nodegarden-org/{name}:{VERSION}"
        assert "nodegarden-app" not in reference
        assert not reference.endswith(("-amd64", "-arm64"))


@pytest.mark.parametrize("floating", ["latest", "main", "master", "edge", "nightly"])
def test_manifest_never_names_a_floating_tag(floating):
    blob = json.dumps(_generate("candidate"))
    assert f":{floating}" not in blob


# ── Manifest validation ────────────────────────────────────────

def test_a_generated_candidate_passes_candidate_validation():
    assert validator.validate(_generate("candidate"), "candidate") == []


def test_a_candidate_is_not_a_published_release():
    problems = validator.validate(_generate("candidate"), "published")
    assert problems, "a candidate manifest was accepted as a published release"


def test_validation_rejects_a_floating_product_tag():
    manifest = _generate("candidate")
    manifest["images"]["hub"]["reference"] = "ghcr.io/nodegarden-org/hub:latest"
    problems = validator.validate(manifest, "candidate")
    assert any("latest" in p for p in problems)


def test_validation_rejects_an_architecture_suffixed_tag():
    manifest = _generate("candidate")
    manifest["images"]["hub"]["reference"] = \
        f"ghcr.io/nodegarden-org/hub-arm64:{VERSION}"
    assert validator.validate(manifest, "candidate")


def test_validation_rejects_a_foreign_namespace():
    manifest = _generate("candidate")
    manifest["images"]["hub"]["reference"] = \
        f"ghcr.io/nodegarden-app/hub:{VERSION}"
    problems = validator.validate(manifest, "candidate")
    assert any("reference" in p for p in problems)


def test_validation_rejects_a_malformed_digest():
    manifest = _generate("candidate")
    manifest["images"]["hub"]["index_digest"] = "sha256:not-a-digest"
    assert validator.validate(manifest, "candidate")


def test_validation_rejects_an_unsafe_firmware_secret_source():
    manifest = _generate("candidate")
    manifest["firmware"]["secret_source"] = "dev_secrets.h"
    problems = validator.validate(manifest, "candidate")
    assert any("secret_source" in p for p in problems)


# ── The firmware a release ships ───────────────────────────────

def test_release_manifest_records_the_hash_of_the_packaged_firmware():
    """The one that matters: hashing one file and shipping another."""
    manifest = _generate("candidate")
    actual = hashlib.sha256(FIRMWARE_BINARY.read_bytes()).hexdigest()
    assert manifest["firmware"]["sha256"] == actual


def test_the_firmware_manifest_describes_the_binary_beside_it():
    declared = json.loads(FIRMWARE_MANIFEST.read_text())
    actual = hashlib.sha256(FIRMWARE_BINARY.read_bytes()).hexdigest()
    assert declared["sha256"] == actual
    assert declared["file_size"] == FIRMWARE_BINARY.stat().st_size


def test_the_release_refuses_a_firmware_seed_that_lost_its_binary(tmp_path,
                                                                 monkeypatch):
    monkeypatch.setattr(generator, "FIRMWARE_BINARY", tmp_path / "gone.bin")
    with pytest.raises(generator.ManifestError, match="firmware seed"):
        generator.firmware_section()


def test_the_release_refuses_a_firmware_seed_whose_hash_drifted(tmp_path,
                                                               monkeypatch):
    binary = tmp_path / "firmware.bin"
    binary.write_bytes(b"different bytes entirely")
    monkeypatch.setattr(generator, "FIRMWARE_BINARY", binary)
    with pytest.raises(generator.ManifestError, match="not produced by the same build"):
        generator.firmware_section()


def test_the_release_refuses_a_developer_firmware_build(tmp_path, monkeypatch):
    """A binary compiled against a real dev_secrets.h declares a different
    secret source, and no release may carry one however it got there."""
    payload = FIRMWARE_BINARY.read_bytes()
    binary = tmp_path / "firmware.bin"
    binary.write_bytes(payload)
    manifest = tmp_path / "firmware.json"
    declared = json.loads(FIRMWARE_MANIFEST.read_text())
    declared["secret_source"] = "dev_secrets.h"
    manifest.write_text(json.dumps(declared))

    monkeypatch.setattr(generator, "FIRMWARE_BINARY", binary)
    monkeypatch.setattr(generator, "FIRMWARE_MANIFEST", manifest)
    with pytest.raises(generator.ManifestError, match="secret_source"):
        generator.firmware_section()


def test_the_release_refuses_firmware_built_from_a_dirty_tree(tmp_path,
                                                             monkeypatch):
    binary = tmp_path / "firmware.bin"
    binary.write_bytes(FIRMWARE_BINARY.read_bytes())
    manifest = tmp_path / "firmware.json"
    declared = json.loads(FIRMWARE_MANIFEST.read_text())
    declared["git_dirty"] = True
    manifest.write_text(json.dumps(declared))

    monkeypatch.setattr(generator, "FIRMWARE_BINARY", binary)
    monkeypatch.setattr(generator, "FIRMWARE_MANIFEST", manifest)
    with pytest.raises(generator.ManifestError, match="dirty tree"):
        generator.firmware_section()
