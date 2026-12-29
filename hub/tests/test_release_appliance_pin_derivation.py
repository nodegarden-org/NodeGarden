"""M2-A: content-derived pins must never reuse drifting global product digests."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "scripts/release/derive-appliance-image-pins.py"
SPEC = importlib.util.spec_from_file_location("derive_appliance_image_pins", SOURCE)
assert SPEC and SPEC.loader
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

INDEX_TYPE = "application/vnd.oci.image.index.v1+json"
MANIFEST_TYPE = "application/vnd.oci.image.manifest.v1+json"
CONFIG_TYPE = "application/vnd.oci.image.config.v1+json"


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], text=True,
                          capture_output=True, check=True)
    return proc.stdout.strip()


def blob(layout: Path, data: dict) -> dict:
    content = json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    sha = hashlib.sha256(content).hexdigest()
    path = layout / "blobs" / "sha256" / sha
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return {"mediaType": data.get("mediaType", CONFIG_TYPE),
            "digest": "sha256:" + sha, "size": len(content)}


def layout(layout_path: Path) -> tuple[str, str, str]:
    layout_path.mkdir(parents=True)
    (layout_path / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}\n')
    manifests = []
    arm_digest = arm_config = amd_digest = None
    for arch in ("amd64", "arm64"):
        cfg = blob(layout_path, {"os": "linux", "architecture": arch})
        man = blob(layout_path, {"schemaVersion": 2, "mediaType": MANIFEST_TYPE,
                                 "config": cfg, "layers": []})
        man["platform"] = {"os": "linux", "architecture": arch}
        manifests.append(man)
        if arch == "arm64":
            arm_digest, arm_config = man["digest"], cfg["digest"]
        else:
            amd_digest = man["digest"]
    index = blob(layout_path, {"schemaVersion": 2, "mediaType": INDEX_TYPE,
                               "manifests": manifests})
    (layout_path / "index.json").write_text(json.dumps({"schemaVersion": 2,
                                                          "manifests": [index]}) + "\n")
    assert arm_digest and arm_config
    return index["digest"], arm_digest, arm_config, amd_digest


@pytest.fixture
def project(tmp_path: Path) -> tuple[Path, dict]:
    repo = tmp_path / "source"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "example@example.org")
    git(repo, "config", "user.name", "Test")
    (repo / "VERSION").write_text("0.1.0-alpha.3\n")
    upstream = ["PLATFORM=linux/arm64", "IMAGES=hub frontend influxdb mosquitto"]
    for name in ("influxdb", "mosquitto"):
        upper = name.upper()
        for key, value in {
            "COMPOSE_REF": f"{name}:1.0", "SOURCE": "registry",
            "SOURCE_PATH": f"docker.io/library/{name}:1.0",
            "INDEX_DIGEST": "sha256:" + "a" * 64,
            "MANIFEST_DIGEST": "sha256:" + "b" * 64,
            "CONFIG_DIGEST": "sha256:" + "c" * 64,
            "PROVENANCE": "Pinned upstream fixture",
        }.items():
            upstream.append(f"IMAGE_{upper}_{key}={value}")
    src = repo / "scripts/appliance/payload"
    src.mkdir(parents=True)
    (src / "images.pin").write_text("\n".join(upstream) + "\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "source")
    commit = git(repo, "rev-parse", "HEAD")
    products = {}
    for name in mod.PRODUCTS:
        idx, man, _cfg, amd = layout(repo / "dist/oci" / name)
        products[name] = {"reference": f"ghcr.io/nodegarden-org/{name}:0.1.0-alpha.3",
                          "index_digest": idx,
                          "platforms": {"linux/amd64": amd,
                                        "linux/arm64": man}}
    release = {"state": "candidate", "git_sha": commit,
               "version": "0.1.0-alpha.3", "platforms": ["linux/amd64", "linux/arm64"],
               "images": products}
    (repo / "dist/RELEASE.json").write_text(json.dumps(release) + "\n")
    return repo, release


def test_generates_new_digest_pins_from_exact_local_oci_bytes(project):
    repo, manifest = project
    output = mod.derive(repo).decode()
    assert "IMAGES=hub frontend influxdb mosquitto" in output
    assert f"# Source commit: {manifest['git_sha']}" in output
    for name in mod.PRODUCTS:
        prefix = f"IMAGE_{name.upper()}_"
        assert prefix + "INDEX_DIGEST=" + manifest["images"][name]["index_digest"] in output
        assert prefix + "MANIFEST_DIGEST=" + manifest["images"][name]["platforms"]["linux/arm64"] in output
        # Both product graphs are generated, not copied from global images.pin.
        assert prefix + "SOURCE=oci-layout" in output
    assert "IMAGE_INFLUXDB_MANIFEST_DIGEST=sha256:" + "b" * 64 in output
    assert output == mod.derive(repo).decode(), "same checked bytes -> deterministic pins"


def test_rejects_changed_source_commit(project):
    repo, manifest = project
    manifest["git_sha"] = "0" * 40
    (repo / "dist/RELEASE.json").write_text(json.dumps(manifest))
    with pytest.raises(mod.DeriveError, match="source/version"):
        mod.derive(repo)


def test_rejects_unqualified_and_published_manifest(project):
    repo, manifest = project
    for state in ("published", "draft", ""):
        manifest["state"] = state
        (repo / "dist/RELEASE.json").write_text(json.dumps(manifest))
        with pytest.raises(mod.DeriveError, match="unpublished candidate"):
            mod.derive(repo)


def test_rejects_changed_oci_index_claim(project):
    repo, manifest = project
    manifest["images"]["hub"]["index_digest"] = "sha256:" + "0" * 64
    (repo / "dist/RELEASE.json").write_text(json.dumps(manifest))
    with pytest.raises(mod.DeriveError, match="complete OCI graph refused"):
        mod.derive(repo)


def test_rejects_misreported_amd64_digest(project):
    repo, manifest = project
    manifest["images"]["hub"]["platforms"]["linux/amd64"] = "sha256:" + "d" * 64
    (repo / "dist/RELEASE.json").write_text(json.dumps(manifest))
    with pytest.raises(mod.DeriveError, match="platform digests differ"):
        mod.derive(repo)


def test_rejects_corrupt_oci_blob(project):
    repo, manifest = project
    hub = repo / "dist/oci/hub"
    digest = manifest["images"]["hub"]["platforms"]["linux/arm64"]
    (hub / "blobs/sha256" / digest[7:]).write_text("corrupted")
    with pytest.raises(mod.DeriveError, match="OCI manifest blob digest mismatch"):
        mod.derive(repo)


def test_rejects_missing_and_duplicate_json_keys(project):
    repo, _ = project
    path = repo / "dist/RELEASE.json"
    path.write_text('{"state":"candidate","state":"candidate"}')
    with pytest.raises(mod.DeriveError, match="duplicate JSON key"):
        mod.derive(repo)
    path.unlink()
    with pytest.raises(mod.DeriveError, match="missing"):
        mod.derive(repo)


def test_rejects_dirty_tracked_checkout(project):
    repo, _ = project
    (repo / "VERSION").write_text("0.1.0-alpha.4\n")
    with pytest.raises(mod.DeriveError, match="tracked source is dirty"):
        mod.derive(repo)


def test_rejects_changed_third_party_pin(project):
    repo, _ = project
    pins = repo / "scripts/appliance/payload/images.pin"
    pins.write_text(pins.read_text().replace("IMAGE_MOSQUITTO_MANIFEST_DIGEST=sha256:",
                                             "IMAGE_MOSQUITTO_MANIFEST_DIGEST=sha256:bogus"))
    with pytest.raises(mod.DeriveError, match="upstream mosquitto MANIFEST_DIGEST malformed"):
        mod.read_pin_source(pins)


def test_rejects_mismatched_reference_and_architecture(project):
    repo, manifest = project
    manifest["images"]["hub"]["reference"] = "ghcr.io/example/hub:latest"
    (repo / "dist/RELEASE.json").write_text(json.dumps(manifest))
    with pytest.raises(mod.DeriveError, match="unexpected Compose reference"):
        mod.derive(repo)
    manifest["images"]["hub"]["reference"] = "ghcr.io/nodegarden-org/hub:0.1.0-alpha.3"
    manifest["images"]["hub"]["platforms"].pop("linux/amd64")
    (repo / "dist/RELEASE.json").write_text(json.dumps(manifest))
    with pytest.raises(mod.DeriveError, match="both platforms"):
        mod.derive(repo)


def test_refuses_symlinked_vendor_pins(project):
    repo, _ = project
    pins = repo / "scripts/appliance/payload/images.pin"
    original = pins.with_suffix(".orig")
    pins.rename(original)
    pins.symlink_to(original)
    with pytest.raises(mod.DeriveError, match="symlinked"):
        mod.read_pin_source(pins)


def test_existing_output_is_not_replaced(project, monkeypatch, tmp_path):
    repo, _ = project
    output = repo / "dist/appliance-images.pin"
    output.write_bytes(b"old preserved")
    monkeypatch.setattr(mod, "ROOT", repo)
    monkeypatch.setattr(sys, "argv", ["tool", "--output", str(output)])
    assert mod.main() == 1
    assert output.read_bytes() == b"old preserved"
