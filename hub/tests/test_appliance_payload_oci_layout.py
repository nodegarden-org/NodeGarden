"""The canonical OCI layout a payload loads is the image index the pins name.

D4.5.2 provenance repair. images.pin names Hub and Frontend by the digest of
their multi-platform image index, and APPLIANCE_PAYLOAD repeats that digest as
the identity of what the payload carries. For SOURCE=oci-layout the payload
builder used to check only that the pin looked like a digest: it loaded
whatever layout sat in dist/oci/, matched the arm64 manifest after the load,
and wrote the pinned index into the manifest as if it had been compared. A
single-platform layout, or another index with the same arm64 child, produced
a payload claiming an index nobody saw.

Covered here, on small synthetic layouts built from real hashes:

  verify-oci-layout.py      the comparison itself, every refusal
  lib.sh                    an oci-layout pin must carry its index; the
                            shell entry point refuses through pay_fail
  build-payload.sh          proven before loaded, end to end against a fake
                            Docker, and APPLIANCE_PAYLOAD records only an
                            index digest that was proven

The real official layouts are multi-hundred-megabyte objects and are not in
Git. Set NG_D452_OFFICIAL_OCI_ROOT to a directory holding hub/ and frontend/
to hold them to the committed pins as well.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from test_appliance_payload_offline_proof import FAKE_DOCKER

REPO_ROOT = Path(__file__).resolve().parents[2]
PAYLOAD = REPO_ROOT / "scripts" / "appliance" / "payload"
VERIFIER = PAYLOAD / "verify-oci-layout.py"
LIB = PAYLOAD / "lib.sh"
BUILD_PAYLOAD = PAYLOAD / "build-payload.sh"
PINS = PAYLOAD / "images.pin"
READER = REPO_ROOT / "scripts" / "release" / "read-oci-digests.py"

INDEX = "application/vnd.oci.image.index.v1+json"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
CONFIG = "application/vnd.oci.image.config.v1+json"
LAYER = "application/vnd.oci.image.layer.v1.tar+gzip"
VERSION = "0.1.0-alpha.2"
COMPOSE_REF = {"hub": f"ghcr.io/nodegarden-org/hub:{VERSION}",
               "frontend": f"ghcr.io/nodegarden-org/frontend:{VERSION}"}
OFFICIAL_OCI_ENV = "NG_D452_OFFICIAL_OCI_ROOT"
OTHER = "sha256:" + "0" * 64


# ── Synthetic layouts ──────────────────────────────────────────

@dataclass
class Layout:
    path: Path
    name: str
    index: str
    index_size: int
    manifests: dict[str, str]
    configs: dict[str, str]
    layers: dict[str, list[str]] = field(default_factory=dict)

    def blob(self, digest: str) -> Path:
        return self.path / "blobs" / "sha256" / digest.split(":", 1)[1]

    def pins(self, **override: str) -> dict[str, str]:
        return {"index": self.index, "platform": "linux/arm64",
                "manifest": self.manifests["linux/arm64"],
                "config": self.configs["linux/arm64"]} | override


def _blob(root: Path, data: bytes) -> dict:
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    (root / "blobs" / "sha256" / digest.split(":", 1)[1]).write_bytes(data)
    return {"digest": digest, "size": len(data)}


def _document(root: Path, content: dict) -> dict:
    return _blob(root, json.dumps(content, sort_keys=True, separators=(",", ":")).encode())


def _wrap(root: Path, *descriptors: dict, name: str = "hub") -> None:
    """index.json the way the release build writes it: one named image."""
    entries = [d | {"annotations": {
        "io.containerd.image.name": f"docker.io/nodegarden/{name}:{VERSION}",
        "org.opencontainers.image.ref.name": VERSION}} for d in descriptors]
    (root / "index.json").write_text(json.dumps(
        {"schemaVersion": 2, "mediaType": INDEX, "manifests": entries}))


def make_layout(root: Path, name: str = "hub", *, arm64_config_arch: str = "arm64",
                platforms: tuple[str, ...] = ("linux/amd64", "linux/arm64"),
                duplicate: str | None = None) -> Layout:
    """A self-consistent two-platform release layout, every digest real."""
    (root / "blobs" / "sha256").mkdir(parents=True)
    (root / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}')
    children, manifests, configs, layers = [], {}, {}, {}
    for platform in platforms:
        os_name, arch = platform.split("/")
        said = arm64_config_arch if arch == "arm64" else arch
        config = _document(root, {"architecture": said, "os": os_name,
                                  "config": {"Labels": {"title": name}}})
        blobs = [_blob(root, f"{name} {platform} layer {i}\n".encode() * 50) | {"mediaType": LAYER}
                 for i in range(2)]
        manifest = _document(root, {"schemaVersion": 2, "mediaType": MANIFEST,
                                    "config": config | {"mediaType": CONFIG}, "layers": blobs})
        children.append({"mediaType": MANIFEST, **manifest,
                         "platform": {"architecture": arch, "os": os_name}})
        manifests[platform] = manifest["digest"]
        configs[platform] = config["digest"]
        layers[platform] = [b["digest"] for b in blobs]
    if duplicate:
        children.append(dict(children[list(manifests).index(duplicate)]))
    index = _document(root, {"schemaVersion": 2, "mediaType": INDEX, "manifests": children})
    _wrap(root, {"mediaType": INDEX, **index}, name=name)
    return Layout(root, name, index["digest"], index["size"], manifests, configs, layers)


def verify(layout: Layout | Path, **pins: str) -> subprocess.CompletedProcess:
    path = layout.path if isinstance(layout, Layout) else layout
    values = layout.pins(**pins) if isinstance(layout, Layout) else pins
    return subprocess.run(
        ["python3", "-B", str(VERIFIER), str(path),
         *(f"--{key}={value}" for key, value in values.items())],
        text=True, capture_output=True)


def refused(result: subprocess.CompletedProcess, reason: str) -> None:
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout == "", "a refused layout printed an identity"
    assert reason in result.stderr, result.stderr


def fields(text: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


@pytest.fixture
def layout(tmp_path: Path) -> Layout:
    return make_layout(tmp_path / "oci" / "hub")


# ══ The comparison ═════════════════════════════════════════════

@pytest.mark.parametrize("name", ["hub", "frontend"])
def test_the_exact_canonical_layout_is_accepted(tmp_path: Path, name: str):
    """Pinned index, arm64 manifest and config: accepted, whole graph hashed."""
    exact = make_layout(tmp_path / name, name)
    result = verify(exact)
    assert result.returncode == 0, result.stderr
    got = fields(result.stdout)
    assert got["INDEX_DIGEST"] == exact.index
    assert got["MANIFEST_DIGEST"] == exact.manifests["linux/arm64"]
    assert got["CONFIG_DIGEST"] == exact.configs["linux/arm64"]
    assert got["PLATFORMS"] == "linux/amd64,linux/arm64"
    # index, two manifests, two configs, four layers: amd64 too, because
    # `docker load` reads the whole layout.
    assert got["BLOBS"] == "9"


def test_the_release_reader_reads_the_same_layout_the_same_way(layout: Layout):
    """The verifier answers with the release reader's semantics, not its own."""
    report = json.loads(subprocess.run(
        ["python3", "-B", str(READER), str(layout.path)],
        text=True, capture_output=True, check=True).stdout)
    assert report == {"index_digest": layout.index, "platforms": layout.manifests}
    assert verify(layout).returncode == 0


def test_a_single_platform_layout_with_the_right_arm64_manifest_is_refused(layout: Layout):
    """The old frozen-archive shape: right arm64 content, no canonical index."""
    arm64 = layout.manifests["linux/arm64"]
    _wrap(layout.path, {"mediaType": MANIFEST, "digest": arm64,
                        "size": layout.blob(arm64).stat().st_size,
                        "platform": {"architecture": "arm64", "os": "linux"}})
    refused(verify(layout), "not an image index")
    refused(verify(layout, index=arm64), "not an image index")


def test_a_wrong_index_pin_is_refused(layout: Layout):
    refused(verify(layout, index=OTHER), f"the pin is {OTHER}")


def test_another_valid_index_with_the_same_arm64_child_is_refused(layout: Layout):
    """A second, perfectly valid index — what the stale candidate was."""
    children = json.loads(layout.blob(layout.index).read_bytes())["manifests"]
    other = _document(layout.path, {"schemaVersion": 2, "mediaType": INDEX,
                                    "manifests": list(reversed(children))})
    _wrap(layout.path, {"mediaType": INDEX, **other})
    assert verify(layout, index=other["digest"]).returncode == 0, "fixture is not valid"
    refused(verify(layout), f"names image index {other['digest']}")


def test_an_index_blob_rewritten_under_its_own_name_is_refused(layout: Layout):
    path = layout.blob(layout.index)
    data = path.read_bytes()
    tampered = data.replace(b'"amd64"', b'"arm32"', 1)
    assert tampered != data and len(tampered) == len(data)
    path.write_bytes(tampered)
    refused(verify(layout), "does not hash to")


def test_an_arm64_manifest_that_differs_from_the_pin_is_refused(layout: Layout):
    refused(verify(layout, manifest=layout.manifests["linux/amd64"]), "linux/arm64 is")


def test_a_config_that_differs_from_the_pin_is_refused(layout: Layout):
    refused(verify(layout, config=layout.configs["linux/amd64"]), "config is")


def test_a_config_for_another_platform_is_refused(tmp_path: Path):
    mislabelled = make_layout(tmp_path / "hub", arm64_config_arch="amd64")
    refused(verify(mislabelled), "not linux/arm64")


def test_a_missing_canonical_index_blob_is_refused(layout: Layout):
    layout.blob(layout.index).unlink()
    refused(verify(layout), "is missing")


@pytest.mark.parametrize("platform", ["linux/amd64", "linux/arm64"])
def test_a_missing_layer_on_any_platform_is_refused(layout: Layout, platform: str):
    """No dangling reference anywhere in the graph, not only on arm64."""
    layout.blob(layout.layers[platform][1]).unlink()
    refused(verify(layout), "is missing")


def test_a_missing_config_is_refused(layout: Layout):
    layout.blob(layout.configs["linux/amd64"]).unlink()
    refused(verify(layout), "is missing")


def test_a_layer_rewritten_under_its_own_name_is_refused(layout: Layout):
    path = layout.blob(layout.layers["linux/amd64"][0])
    data = bytearray(path.read_bytes())
    data[0] ^= 1
    path.write_bytes(bytes(data))
    refused(verify(layout), "does not hash to")


def test_a_descriptor_size_that_lies_is_refused(layout: Layout):
    _wrap(layout.path, {"mediaType": INDEX, "digest": layout.index, "size": layout.index_size + 1})
    refused(verify(layout), "descriptor says")


def test_a_malformed_index_json_is_refused(layout: Layout):
    (layout.path / "index.json").write_text('{"manifests": [')
    refused(verify(layout), "index.json is not JSON")


def test_a_malformed_canonical_index_is_refused(layout: Layout):
    """Hash-correct, pinned, and not an index: refused before it is parsed as one."""
    broken = _blob(layout.path, b'{"schemaVersion": 2, "manifests": [')
    _wrap(layout.path, {"mediaType": INDEX, **broken})
    refused(verify(layout, index=broken["digest"]), "is not JSON")


def test_an_index_listing_no_manifests_is_refused(layout: Layout):
    empty = _document(layout.path, {"schemaVersion": 2, "mediaType": INDEX, "manifests": []})
    _wrap(layout.path, {"mediaType": INDEX, **empty})
    refused(verify(layout, index=empty["digest"]), "lists no manifests")


def test_a_layout_naming_two_images_is_refused(layout: Layout):
    arm64 = layout.manifests["linux/arm64"]
    _wrap(layout.path,
          {"mediaType": INDEX, "digest": layout.index, "size": layout.index_size},
          {"mediaType": MANIFEST, "digest": arm64, "size": layout.blob(arm64).stat().st_size})
    refused(verify(layout), "exactly one image")


@pytest.mark.parametrize("platform", ["linux/amd64", "linux/arm64"])
def test_an_index_naming_a_platform_twice_is_refused(tmp_path: Path, platform: str):
    doubled = make_layout(tmp_path / "hub", duplicate=platform)
    refused(verify(doubled), f"2 {platform} manifests, not exactly one")


def test_an_index_without_amd64_is_refused(tmp_path: Path):
    """The arm64 half of the release is still not the release object."""
    arm64_only = make_layout(tmp_path / "hub", platforms=("linux/arm64",))
    refused(verify(arm64_only), "0 linux/amd64 manifests, not exactly one")


def test_a_symlinked_blob_is_refused(layout: Layout, tmp_path: Path):
    path = layout.blob(layout.layers["linux/arm64"][0])
    outside = tmp_path / "elsewhere"
    outside.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(outside)
    refused(verify(layout), "not a regular file")


def test_a_symlinked_blob_directory_is_refused(layout: Layout, tmp_path: Path):
    blobs = layout.path / "blobs" / "sha256"
    blobs.rename(tmp_path / "elsewhere")
    blobs.symlink_to(tmp_path / "elsewhere")
    refused(verify(layout), "blobs/sha256 is a symlink")


def test_a_symlink_anywhere_in_the_layout_is_refused(layout: Layout):
    """Even one nothing references: tar would archive it, docker load would see it."""
    (layout.path / "stray").symlink_to(layout.path / "index.json")
    refused(verify(layout), "stray is a symlink")


def test_a_special_file_in_the_layout_is_refused(layout: Layout):
    os.mkfifo(layout.path / "blobs" / "fifo")
    refused(verify(layout), "blobs/fifo is not a regular file or directory")


def test_a_symlinked_layout_is_refused(layout: Layout, tmp_path: Path):
    link = tmp_path / "link"
    link.symlink_to(layout.path)
    refused(verify(link, **layout.pins()), "is a symlink")


def test_a_layout_without_oci_layout_is_refused(layout: Layout):
    (layout.path / "oci-layout").unlink()
    refused(verify(layout), "oci-layout is missing")


def test_a_missing_layout_is_refused(tmp_path: Path, layout: Layout):
    refused(verify(tmp_path / "absent", **layout.pins()), "is not a directory")


def test_pins_that_are_not_digests_are_a_usage_error(layout: Layout):
    result = verify(layout, index="latest")
    assert result.returncode == 2 and result.stdout == ""


# ══ lib.sh ═════════════════════════════════════════════════════

def _pins_file(path: Path, layout: Layout | None, *, source: str = "oci-layout",
               index: bool = True) -> Path:
    upper = "HUB"
    manifest = layout.manifests["linux/arm64"] if layout else OTHER
    config = layout.configs["linux/arm64"] if layout else OTHER
    lines = ["PLATFORM=linux/arm64", "IMAGES=hub",
             f"IMAGE_{upper}_COMPOSE_REF={COMPOSE_REF['hub']}",
             f"IMAGE_{upper}_SOURCE={source}",
             f"IMAGE_{upper}_SOURCE_PATH=dist/oci/hub",
             f"IMAGE_{upper}_MANIFEST_DIGEST={manifest}",
             f"IMAGE_{upper}_CONFIG_DIGEST={config}"]
    if index:
        lines.append(f"IMAGE_{upper}_INDEX_DIGEST={layout.index if layout else OTHER}")
    path.write_text("\n".join(lines) + "\n")
    return path


def _lib(script: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", f"set -euo pipefail; source {shlex.quote(str(LIB))}; {script}"],
                          text=True, capture_output=True)


def test_an_oci_layout_pin_without_an_index_digest_is_refused(tmp_path: Path):
    pins = _pins_file(tmp_path / "images.pin", None, index=False)
    result = _lib(f"payload_load_pins {shlex.quote(str(pins))}")
    assert result.returncode != 0
    assert "missing IMAGE_HUB_INDEX_DIGEST" in result.stderr


def test_a_registry_pin_may_still_omit_its_index_digest(tmp_path: Path):
    """Unchanged: upstream images without an index pin are held to their manifest."""
    pins = _pins_file(tmp_path / "images.pin", None, source="registry", index=False)
    result = _lib(f"payload_load_pins {shlex.quote(str(pins))}")
    assert result.returncode == 0, result.stderr


def test_the_shell_entry_point_accepts_the_pinned_layout(tmp_path: Path, layout: Layout):
    pins = _pins_file(tmp_path / "images.pin", layout)
    result = _lib(f"payload_load_pins {shlex.quote(str(pins))}; "
                  f"payload_verify_oci_layout {shlex.quote(str(layout.path))} hub")
    assert result.returncode == 0, result.stderr
    assert fields(result.stdout)["INDEX_DIGEST"] == layout.index


def test_the_shell_entry_point_refuses_another_layout(tmp_path: Path, layout: Layout):
    pins = _pins_file(tmp_path / "images.pin", layout)
    _wrap(layout.path, {"mediaType": MANIFEST, "digest": layout.manifests["linux/arm64"],
                        "size": layout.blob(layout.manifests["linux/arm64"]).stat().st_size})
    result = _lib(f"payload_load_pins {shlex.quote(str(pins))}; "
                  f"payload_verify_oci_layout {shlex.quote(str(layout.path))} hub; echo REACHED")
    assert result.returncode != 0
    assert "REACHED" not in result.stdout
    assert "is not the pinned image" in result.stderr
    assert "not an image index" in result.stderr


# ══ build-payload.sh, as written ═══════════════════════════════

def _oci_branch() -> str:
    text = BUILD_PAYLOAD.read_text()
    return text[text.index("    oci-layout)"):text.index("    registry)")]


def test_build_payload_proves_the_layout_before_it_loads_it():
    branch = _oci_branch()
    assert "payload_verify_oci_layout" in branch
    assert branch.index("payload_verify_oci_layout") < branch.index("docker load")
    # The proven directory is the loaded one.
    assert 'dist/oci/${name}' in branch and "/src/oci/${name}" in branch


def test_the_payload_manifest_records_only_a_proven_index():
    text = BUILD_PAYLOAD.read_text()
    assert 'printf \'IMAGE_%s_INDEX_DIGEST=%s\\n\'     "$upper" "${ARCHIVE_INDEXES[$i]}"' in text
    assert 'payload_pin "$n" INDEX_DIGEST' not in text
    assert 'proven_index="$got_index"' in text


# ══ build-payload.sh, end to end ═══════════════════════════════
# The real script, in a private clone of this checkout with the working
# tree's scripts/ laid over it, so dist/oci/ is the clone's and never this
# repository's. Docker is the payload harness's fake: what is under test is
# what happens before and instead of `docker load`.

@pytest.fixture(scope="module")
def clone(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("payload-clone") / "repo"
    subprocess.run(["git", "clone", "--quiet", "--shared", str(REPO_ROOT), str(root)],
                   check=True, capture_output=True)
    shutil.copytree(REPO_ROOT / "scripts", root / "scripts", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    return root


def _save_archive(path: Path, layout: Layout) -> None:
    """What `docker save --platform linux/arm64` writes for the loaded image."""
    manifest = layout.manifests["linux/arm64"]
    config = layout.configs["linux/arm64"]
    index = {"schemaVersion": 2, "manifests": [{
        "mediaType": MANIFEST, "digest": manifest,
        "size": layout.blob(manifest).stat().st_size,
        "platform": {"architecture": "arm64", "os": "linux"},
        "annotations": {"io.containerd.image.name": COMPOSE_REF[layout.name]}}]}
    legacy = [{"Config": "blobs/sha256/" + config.split(":")[1],
               "RepoTags": [COMPOSE_REF[layout.name]], "Layers": []}]
    with tarfile.open(path, "w") as tar:
        def add(name: str, data: bytes) -> None:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        add("index.json", json.dumps(index).encode())
        add("manifest.json", json.dumps(legacy).encode())
        for digest in (manifest, config):
            add("blobs/sha256/" + digest.split(":")[1], layout.blob(digest).read_bytes())


@pytest.fixture
def build(clone: Path, tmp_path: Path):
    """A layout at the clone's dist/oci/hub, its pins, and a way to build."""
    oci = clone / "dist" / "oci"
    shutil.rmtree(clone / "dist", ignore_errors=True)
    exact = make_layout(oci / "hub")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "docker").write_text(FAKE_DOCKER)
    (bindir / "docker").chmod(0o755)
    state = tmp_path / "state"
    root = tmp_path / "builder"
    root.mkdir()
    archive = tmp_path / "saved.tar"
    _save_archive(archive, exact)
    environ = dict(os.environ) | {
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "FAKE_DOCKER_STATE": str(state),
        "NODEGARDEN_APPLIANCE_DIR": str(root),
        "FAKE_SAVE_DIR": str(root / "payload-work" / "stage" / "images"),
        "FAKE_SAVE_SRC": str(archive),
        "FAKE_MANIFEST_DIGEST": exact.manifests["linux/arm64"],
        "FAKE_IMAGE_LS": f"nodegarden/hub:{VERSION}",
    }

    def run(pins: Path) -> tuple[subprocess.CompletedProcess, Path]:
        output = tmp_path / "published"
        result = subprocess.run(
            ["bash", str(clone / "scripts/appliance/payload/build-payload.sh"),
             f"--pins={pins}", f"--output={output}", "--skip-load-proof", "--allow-dirty"],
            text=True, capture_output=True, timeout=600, env=environ)
        return result, output

    yield {"layout": exact, "run": run, "state": state, "tmp": tmp_path}
    shutil.rmtree(clone / "dist", ignore_errors=True)


def _loads(state: Path) -> list[str]:
    calls = (state / "calls").read_text().splitlines() if (state / "calls").exists() else []
    return [c for c in calls if "docker load" in c]


def test_the_payload_records_the_index_it_proved(build):
    exact = build["layout"]
    result, output = build["run"](_pins_file(build["tmp"] / "images.pin", exact))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "canonical index" in result.stdout and "verified" in result.stdout
    assert len(_loads(build["state"])) == 1
    manifest = (output / "APPLIANCE_PAYLOAD").read_text()
    assert f"IMAGE_HUB_INDEX_DIGEST={exact.index}\n" in manifest
    assert f"IMAGE_HUB_MANIFEST_DIGEST={exact.manifests['linux/arm64']}\n" in manifest


def _never_loaded(build, result, output) -> None:
    text = result.stdout + result.stderr
    assert result.returncode != 0, text
    assert "is not the pinned image" in text
    assert _loads(build["state"]) == [], "a refused layout was loaded"
    assert not output.exists(), "a refused layout produced a payload"


def test_a_single_platform_layout_is_never_loaded(build):
    exact = build["layout"]
    pins = _pins_file(build["tmp"] / "images.pin", exact)
    arm64 = exact.manifests["linux/arm64"]
    _wrap(exact.path, {"mediaType": MANIFEST, "digest": arm64,
                       "size": exact.blob(arm64).stat().st_size})
    _never_loaded(build, *build["run"](pins))


def test_another_index_is_never_loaded_or_recorded(build):
    """The defect: same arm64 child, different index, payload claimed the pin."""
    exact = build["layout"]
    pins = _pins_file(build["tmp"] / "images.pin", exact)
    children = json.loads(exact.blob(exact.index).read_bytes())["manifests"]
    other = _document(exact.path, {"schemaVersion": 2, "mediaType": INDEX,
                                   "manifests": list(reversed(children))})
    _wrap(exact.path, {"mediaType": INDEX, **other})
    _never_loaded(build, *build["run"](pins))


def test_a_layout_with_a_missing_blob_is_never_loaded(build):
    exact = build["layout"]
    pins = _pins_file(build["tmp"] / "images.pin", exact)
    exact.blob(exact.layers["linux/amd64"][0]).unlink()
    _never_loaded(build, *build["run"](pins))


def test_a_source_path_other_than_the_loaded_directory_is_refused(build):
    exact = build["layout"]
    pins = _pins_file(build["tmp"] / "images.pin", exact)
    pins.write_text(pins.read_text().replace("SOURCE_PATH=dist/oci/hub", "SOURCE_PATH=dist/oci/../oci/hub"))
    result, output = build["run"](pins)
    assert result.returncode != 0
    assert "not dist/oci/hub" in result.stdout + result.stderr
    assert _loads(build["state"]) == []


# ══ The committed pins, against the real official layouts ══════

def _committed(name: str, key: str) -> str:
    match = re.search(rf"^IMAGE_{name.upper()}_{key}=(.*)$", PINS.read_text(), re.M)
    assert match, f"images.pin has no IMAGE_{name.upper()}_{key}"
    return match.group(1)


@pytest.mark.parametrize("name", ["hub", "frontend"])
def test_the_official_layout_is_the_committed_pin(name: str):
    """Opt-in: the real acquired layouts, held to images.pin exactly."""
    root = os.environ.get(OFFICIAL_OCI_ENV)
    if not root:
        pytest.skip(f"{OFFICIAL_OCI_ENV} is not set; the official layouts are not in Git")
    assert _committed(name, "SOURCE") == "oci-layout"
    assert _committed(name, "SOURCE_PATH") == f"dist/oci/{name}"
    result = _lib(f"payload_load_pins {shlex.quote(str(PINS))}; "
                  f"payload_verify_oci_layout {shlex.quote(str(Path(root) / name))} {name}")
    assert result.returncode == 0, result.stderr
    got = fields(result.stdout)
    assert got["INDEX_DIGEST"] == _committed(name, "INDEX_DIGEST")
    assert got["MANIFEST_DIGEST"] == _committed(name, "MANIFEST_DIGEST")
    assert got["CONFIG_DIGEST"] == _committed(name, "CONFIG_DIGEST")
    assert got["PLATFORMS"] == "linux/amd64,linux/arm64"
