"""One OCI layout, two containers, identical digests.

WHY THIS EXISTS
---------------
The canonical release image object is an OCI *directory* layout, because that
is the form `docker buildx imagetools create` can promote to a registry by
digest without rebuilding. read-oci-digests.py previously understood only the
tar form.

Extending it created the risk this file removes: two code paths that could
disagree about what an index contains. "Both platforms are present" is the
question the release rests on, and it must have one answer whether it is asked
of a directory, of a tar, or of a registry document.

The layouts here are built by hand rather than by Docker, so these tests need
no daemon, no network and no images — and they can express malformed cases a
real build would never produce.
"""

from __future__ import annotations

import json
import hashlib
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
READER = REPO_ROOT / "scripts" / "release" / "read-oci-digests.py"

INDEX_MEDIA_TYPE = "application/vnd.oci.image.index.v1+json"
MANIFEST_MEDIA_TYPE = "application/vnd.oci.image.manifest.v1+json"


def blob(content: dict) -> tuple[str, bytes]:
    """A JSON blob and the digest it is addressed by."""
    payload = json.dumps(content, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(payload).hexdigest(), payload


def build_layout(root: Path, platforms=("linux/amd64", "linux/arm64")) -> dict:
    """A real, self-consistent multi-platform OCI directory layout."""
    root.mkdir(parents=True, exist_ok=True)
    blobs = root / "blobs" / "sha256"
    blobs.mkdir(parents=True, exist_ok=True)
    (root / "oci-layout").write_text(json.dumps({"imageLayoutVersion": "1.0.0"}))

    manifests = []
    expected = {}
    for platform in platforms:
        os_name, architecture = platform.split("/")
        digest, payload = blob({"mediaType": MANIFEST_MEDIA_TYPE,
                                "config": {"platform": platform}})
        (blobs / digest.split(":")[1]).write_bytes(payload)
        manifests.append({"mediaType": MANIFEST_MEDIA_TYPE, "digest": digest,
                          "size": len(payload),
                          "platform": {"os": os_name, "architecture": architecture}})
        expected[platform] = digest

    index_digest, index_payload = blob(
        {"schemaVersion": 2, "mediaType": INDEX_MEDIA_TYPE, "manifests": manifests})
    (blobs / index_digest.split(":")[1]).write_bytes(index_payload)

    (root / "index.json").write_text(json.dumps({
        "schemaVersion": 2,
        "mediaType": INDEX_MEDIA_TYPE,
        "manifests": [{"mediaType": INDEX_MEDIA_TYPE, "digest": index_digest,
                       "size": len(index_payload),
                       "annotations": {
                           "org.opencontainers.image.ref.name": "0.1.0-alpha.1"}}],
    }))
    return {"index_digest": index_digest, "platforms": expected}


def archive_of(layout: Path, destination: Path) -> Path:
    """The same layout, in a tar — exactly what `--output type=oci` writes."""
    with tarfile.open(destination, "w") as tar:
        for path in sorted(layout.rglob("*")):
            if path.is_file():
                tar.add(path, arcname=str(path.relative_to(layout)))
    return destination


def read(path: Path, *args: str) -> dict:
    proc = subprocess.run([sys.executable, str(READER), str(path), *args],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return json.loads(proc.stdout)


def read_failing(path: Path, *args: str) -> str:
    proc = subprocess.run([sys.executable, str(READER), str(path), *args],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode != 0, f"expected a refusal, got:\n{proc.stdout}"
    return proc.stdout + proc.stderr


# ══ The two forms agree, exactly ══

def test_directory_and_archive_report_identical_digests(tmp_path):
    """The claim the promotion step depends on. If these ever diverge, a
    release could qualify one set of digests and publish another."""
    layout = tmp_path / "layout"
    expected = build_layout(layout)
    archive = archive_of(layout, tmp_path / "layout.tar")

    from_directory = read(layout)
    from_archive = read(archive)

    assert from_directory == from_archive, (
        f"the same OCI content read two ways gave two answers:\n"
        f"  directory: {from_directory}\n  archive:   {from_archive}")

    assert from_directory["index_digest"] == expected["index_digest"]
    assert from_directory["platforms"]["linux/amd64"] == expected["platforms"]["linux/amd64"]
    assert from_directory["platforms"]["linux/arm64"] == expected["platforms"]["linux/arm64"]


def test_the_registry_form_agrees_too(tmp_path):
    """A published index served over HTTP is the third container for the same
    document, and --from-index must extract the same platform digests."""
    layout = tmp_path / "layout"
    expected = build_layout(layout)

    index_blob = (layout / "blobs" / "sha256"
                  / expected["index_digest"].split(":")[1])
    raw = tmp_path / "raw-index.json"
    raw.write_bytes(index_blob.read_bytes())

    from_registry = read(raw, "--from-index")

    assert from_registry["platforms"] == expected["platforms"]
    # A registry knows an index by the digest the client asked for, so the
    # document itself does not carry it. Saying null is honest; inventing one
    # would not be.
    assert from_registry["index_digest"] is None


# ══ The semantics carry over to the directory path ══

def test_a_single_platform_layout_is_reported_as_such(tmp_path):
    """A multi-platform build that quietly produced one platform must be
    visible here — before publication, not after."""
    layout = tmp_path / "layout"
    build_layout(layout, platforms=("linux/amd64",))

    result = read(layout)

    assert set(result["platforms"]) == {"linux/amd64"}
    assert "linux/arm64" not in result["platforms"]


def test_attestation_manifests_are_not_counted_as_platforms(tmp_path):
    """unknown/unknown entries are attestations, not architectures. Counting
    one as a platform would let an arm64-less index look complete."""
    layout = tmp_path / "layout"
    build_layout(layout)

    index_json = json.loads((layout / "index.json").read_text())
    index_digest = index_json["manifests"][0]["digest"]
    blob_path = layout / "blobs" / "sha256" / index_digest.split(":")[1]
    index = json.loads(blob_path.read_bytes())
    index["manifests"].append({
        "mediaType": MANIFEST_MEDIA_TYPE,
        "digest": "sha256:" + "e" * 64, "size": 10,
        "platform": {"os": "unknown", "architecture": "unknown"}})
    blob_path.write_bytes(json.dumps(index, separators=(",", ":")).encode())

    result = read(layout)

    assert set(result["platforms"]) == {"linux/amd64", "linux/arm64"}


def test_an_empty_index_is_refused(tmp_path):
    layout = tmp_path / "layout"
    build_layout(layout)
    (layout / "index.json").write_text(json.dumps(
        {"schemaVersion": 2, "manifests": []}))

    assert "lists no manifests" in read_failing(layout)


def test_a_missing_blob_is_refused(tmp_path):
    """A layout whose index points at a blob that is not there is not a
    release object, and saying so beats reporting zero platforms."""
    layout = tmp_path / "layout"
    expected = build_layout(layout)
    (layout / "blobs" / "sha256" / expected["index_digest"].split(":")[1]).unlink()

    assert "no member" in read_failing(layout)


def test_a_directory_without_an_index_is_refused(tmp_path):
    layout = tmp_path / "not-a-layout"
    layout.mkdir()

    assert "no member index.json" in read_failing(layout)


# ══ The reader picks the right form on its own ══

def test_the_form_is_detected_from_the_path(tmp_path):
    """build-images.sh passes a directory and nothing else has to change;
    an existing tar keeps working. One argument, no mode flag to get wrong."""
    layout = tmp_path / "layout"
    build_layout(layout)
    archive = archive_of(layout, tmp_path / "layout.tar")

    assert read(layout)["platforms"], "a directory was not read as a layout"
    assert read(archive)["platforms"], "an archive was not read as a layout"
