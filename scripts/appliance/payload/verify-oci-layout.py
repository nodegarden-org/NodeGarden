#!/usr/bin/env python3
"""verify-oci-layout.py — prove a canonical OCI layout is the pinned image.

    scripts/appliance/payload/verify-oci-layout.py LAYOUT \\
        --index=sha256:… --platform=linux/arm64 \\
        --manifest=sha256:… --config=sha256:…

Exit 0 and KEY=VALUE lines on stdout when LAYOUT is exactly the pinned
image; exit 1 with one reason on stderr when it is not; exit 2 on usage.

WHY
---
images.pin names Hub and Frontend by the digest of their multi-platform
image index, and APPLIANCE_PAYLOAD repeats that digest as the identity of
what the payload carries. For SOURCE=oci-layout, build-payload.sh used to
check only that the pin LOOKED like a digest: it loaded whatever layout sat
in dist/oci/ and recorded the pinned index as if it had been compared. A
single-platform layout holding the right arm64 manifest, or another index
with the same arm64 child, produced a payload claiming an index it never
saw. This is that comparison, made before anything is loaded.

WHAT "EXACTLY THE PINNED IMAGE" MEANS
-------------------------------------
* index.json names one image, and it is an image index: the canonical
  release object is multi-platform, so a layout pointing straight at a
  manifest is a substitute, however right its arm64 content.
* That index is the pinned digest, its blob exists, and its bytes hash to
  it at the descriptor's size.
* Every descriptor reachable from it — child manifests, configs, layers, on
  every platform — is present as a regular file and hashes to its digest at
  its size. `docker load` reads the whole layout, so the whole layout is
  what is proven.
* The index names each release platform (linux/amd64, linux/arm64) exactly
  once, and the pinned platform resolves, by the release reader's own
  semantics (scripts/release/read-oci-digests.py), to the pinned manifest.
  Its config is the pinned config and says the same platform.
* Nothing in the layout is a symlink or a special file. `docker load` is fed
  `tar -C LAYOUT .`, which archives a link as a link: what the daemon would
  resolve is not what was hashed here.

No fallback: a layout that fails any of these is not loaded, and nothing
here knows a registry or a tag to try instead.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import stat
import sys
from pathlib import Path

READER_PATH = Path(__file__).resolve().parents[2] / "release" / "read-oci-digests.py"
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
LAYOUT_VERSION = "1.0.0"
# One tag, both platforms: docs/distribution/RELEASES.md, and RELEASE_PLATFORMS
# in scripts/release/lib.sh.
RELEASE_PLATFORMS = ("linux/amd64", "linux/arm64")
MEDIA_TYPES_MANIFEST = (
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)
# index.json, image indexes, manifests and configs are small documents. A
# bound keeps a hostile layout from making this read gigabytes as JSON.
MAX_DOCUMENT_BYTES = 4 * 1024 * 1024
CHUNK = 1024 * 1024


class LayoutError(Exception):
    """The layout is not the pinned image. The message says why."""


def load_reader():
    """The release tooling's reader: one answer to "what does this index say"."""
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("read_oci_digests", READER_PATH)
    if spec is None or spec.loader is None:
        raise LayoutError(f"cannot load the release reader {READER_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def regular_file(layout: Path, rel: str) -> tuple[Path, os.stat_result]:
    path = layout / rel
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise LayoutError(f"{rel} is missing") from None
    if not stat.S_ISREG(st.st_mode):
        raise LayoutError(f"{rel} is not a regular file")
    return path, st


def plain_tree(layout: Path) -> None:
    """Every entry under the layout is a real directory or a regular file."""
    for directory, subdirs, files in os.walk(layout):
        for name in sorted(subdirs + files):
            path = Path(directory, name)
            mode = os.lstat(path).st_mode
            if stat.S_ISLNK(mode):
                raise LayoutError(f"{path.relative_to(layout)} is a symlink, "
                                  "not a regular file or directory")
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise LayoutError(f"{path.relative_to(layout)} is not a regular file or directory")


def document(path: Path, rel: str) -> dict:
    data = path.read_bytes()
    if len(data) > MAX_DOCUMENT_BYTES:
        raise LayoutError(f"{rel} is larger than any OCI document")
    try:
        doc = json.loads(data)
    except ValueError:
        raise LayoutError(f"{rel} is not JSON") from None
    if not isinstance(doc, dict):
        raise LayoutError(f"{rel} is not a JSON object")
    return doc


def blob_rel(digest: object) -> str:
    if not isinstance(digest, str) or not DIGEST.match(digest):
        raise LayoutError(f"descriptor digest {digest!r} is not a sha256 digest")
    return "blobs/sha256/" + digest.split(":", 1)[1]


class Graph:
    """Every blob reachable from one descriptor, each hashed once."""

    def __init__(self, layout: Path, index_types: tuple[str, ...]):
        self.layout = layout
        self.index_types = index_types
        self.verified: dict[str, dict | None] = {}
        self.bytes = 0

    def blob(self, descriptor: object) -> dict | None:
        """Hash one blob against its descriptor; parse it if it is a document."""
        if not isinstance(descriptor, dict):
            raise LayoutError("a descriptor is not a JSON object")
        digest, size = descriptor.get("digest"), descriptor.get("size")
        rel = blob_rel(digest)
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            raise LayoutError(f"{digest}: descriptor size {size!r} is not a byte count")
        if digest in self.verified:
            return self.verified[digest]
        path, st = regular_file(self.layout, rel)
        if st.st_size != size:
            raise LayoutError(f"{digest}: blob is {st.st_size} bytes, descriptor says {size}")
        sha = hashlib.sha256()
        with open(path, "rb") as handle:
            while chunk := handle.read(CHUNK):
                sha.update(chunk)
        if "sha256:" + sha.hexdigest() != digest:
            raise LayoutError(f"{rel} does not hash to {digest}")
        media_type = descriptor.get("mediaType")
        doc = None
        if media_type in self.index_types or media_type in MEDIA_TYPES_MANIFEST:
            doc = document(path, rel)
            if doc.get("mediaType", media_type) != media_type:
                raise LayoutError(f"{digest} is a {doc.get('mediaType')}, "
                                  f"descriptor says {media_type}")
        self.verified[digest] = doc
        self.bytes += size
        return doc

    def walk(self, descriptor: dict) -> dict | None:
        """The blob, and everything it references."""
        doc = self.blob(descriptor)
        media_type = descriptor.get("mediaType")
        if media_type in self.index_types:
            children = doc.get("manifests")
            if not isinstance(children, list) or not children:
                raise LayoutError(f"{descriptor['digest']}: image index lists no manifests")
            for child in children:
                if not isinstance(child, dict) or not child.get("mediaType"):
                    raise LayoutError(f"{descriptor['digest']}: a child has no mediaType")
                self.walk(child)
        elif media_type in MEDIA_TYPES_MANIFEST:
            layers = doc.get("layers")
            if not isinstance(layers, list):
                raise LayoutError(f"{descriptor['digest']}: manifest has no layer list")
            self.blob(doc.get("config"))
            for layer in layers:
                self.blob(layer)
        return doc


def verify(layout: Path, index: str, platform: str, manifest: str, config: str) -> dict:
    reader = load_reader()
    index_types = tuple(reader.MEDIA_TYPES_INDEX)

    if layout.is_symlink():
        raise LayoutError(f"{layout} is a symlink: the acquisition daemon would not see "
                          "the directory verified here")
    if not layout.is_dir():
        raise LayoutError(f"{layout} is not a directory")
    plain_tree(layout)
    path, _ = regular_file(layout, "oci-layout")
    if document(path, "oci-layout").get("imageLayoutVersion") != LAYOUT_VERSION:
        raise LayoutError(f"oci-layout does not declare imageLayoutVersion {LAYOUT_VERSION}")
    path, _ = regular_file(layout, "index.json")
    entries = document(path, "index.json").get("manifests")
    if not isinstance(entries, list) or len(entries) != 1 or not isinstance(entries[0], dict):
        raise LayoutError("index.json must name exactly one image; "
                          f"it names {len(entries) if isinstance(entries, list) else 'none'}")
    entry = entries[0]
    if entry.get("mediaType") not in index_types:
        raise LayoutError(f"index.json names a {entry.get('mediaType')}, not an image index: "
                          "a single-platform layout is not the canonical release object")
    if entry.get("digest") != index:
        raise LayoutError(f"index.json names image index {entry.get('digest')}, "
                          f"the pin is {index}")

    graph = Graph(layout, index_types)
    canonical = graph.walk(entry)

    # The release reader's answer, from the layout as a whole. Hashing has
    # already proven the bytes it is about to read.
    try:
        report = reader.read_directory(str(layout))
    except SystemExit as refused:
        raise LayoutError(f"the release reader refused the layout: {refused}") from None
    if report.get("index_digest") != index:
        raise LayoutError(f"the release reader reports index {report.get('index_digest')}, "
                          f"the pin is {index}")
    named: dict[str, list[dict]] = {}
    for child in canonical["manifests"]:
        named.setdefault(reader._platform_name(child.get("platform") or {}), []).append(child)
    for required in dict.fromkeys(RELEASE_PLATFORMS + (platform,)):
        count = len(named.get(required, []))
        if count != 1:
            raise LayoutError(f"the index names {count} {required} manifests, not exactly one")
    found = report.get("platforms", {}).get(platform)
    if found != manifest or named[platform][0].get("digest") != manifest:
        raise LayoutError(f"{platform} is {found}, the pin is {manifest}")

    image = graph.verified[manifest]
    if image is None:
        raise LayoutError(f"{manifest} is not an image manifest")
    if image["config"].get("digest") != config:
        raise LayoutError(f"{platform} config is {image['config'].get('digest')}, "
                          f"the pin is {config}")
    path, _ = regular_file(layout, blob_rel(config))
    settings = document(path, blob_rel(config))
    os_name, _, architecture = platform.partition("/")
    if (settings.get("os"), settings.get("architecture")) != (os_name, architecture.split("/")[0]):
        raise LayoutError(f"{config} describes {settings.get('os')}/"
                          f"{settings.get('architecture')}, not {platform}")

    return {
        "INDEX_DIGEST": index,
        "PLATFORM": platform,
        "MANIFEST_DIGEST": manifest,
        "CONFIG_DIGEST": config,
        "PLATFORMS": ",".join(sorted(report["platforms"])),
        "BLOBS": len(graph.verified),
        "BYTES": graph.bytes,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("layout", type=Path)
    parser.add_argument("--index", required=True)
    parser.add_argument("--platform", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--config", required=True)
    args = parser.parse_args(argv)
    for flag in ("index", "manifest", "config"):
        if not DIGEST.match(getattr(args, flag)):
            parser.error(f"--{flag} is not a sha256 digest")
    try:
        result = verify(args.layout, args.index, args.platform, args.manifest, args.config)
    except LayoutError as refused:
        print(f"verify-oci-layout: {refused}", file=sys.stderr)
        return 1
    for key, value in result.items():
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
