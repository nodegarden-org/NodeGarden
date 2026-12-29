#!/usr/bin/env python3
"""read-oci-digests.py — which platforms an image index actually contains.

    scripts/release/read-oci-digests.py dist/oci/hub          # OCI directory
    scripts/release/read-oci-digests.py dist/oci/hub.tar      # OCI archive
    docker buildx imagetools inspect REF --raw | \
        scripts/release/read-oci-digests.py --from-index -

Prints JSON:

    {"index_digest": "sha256:…" | null,
     "platforms": {"linux/amd64": "sha256:…", "linux/arm64": "sha256:…"}}

WHY
---
"We built for two platforms" is a claim about an artifact, so it is read off
the artifact. A multi-platform build that quietly produced one platform has a
one-entry index, and that shows up here — before publication, not after.

THREE CONTAINERS, ONE READER
----------------------------
The canonical release image object is an OCI *directory* layout, because that
is what `docker buildx imagetools create` can promote to a registry by digest
without rebuilding. An OCI *archive* is the same layout in a tar, and a
registry serves the same index over HTTP.

All three land on the same document and the same semantic validation. The
directory and archive paths differ in exactly one thing — how a member is
opened — so there is one implementation of "what does this index say",
parameterised by that. Two readers that could disagree about whether arm64 is
present would be two answers to the question this file exists to answer once.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tarfile
from typing import Callable

MEDIA_TYPES_INDEX = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
)

# A function that opens a named member of an OCI layout ("index.json",
# "blobs/sha256/<hex>") and returns the parsed JSON. The only thing that
# differs between a directory layout and an archived one.
Loader = Callable[[str], dict]


def _platform_name(platform: dict) -> str | None:
    architecture = platform.get("architecture")
    if not architecture or architecture == "unknown":
        # Attestation manifests carry the "unknown/unknown" placeholder
        # platform. They are not architectures.
        return None
    name = f"{platform.get('os', 'linux')}/{architecture}"
    if platform.get("variant"):
        name += "/" + platform["variant"]
    return name


def platforms_of_index(index: dict) -> dict[str, str]:
    found: dict[str, str] = {}
    for manifest in index.get("manifests", []):
        name = _platform_name(manifest.get("platform") or {})
        if name:
            found[name] = manifest["digest"]
    return found


def read_layout(source: str, load: Loader) -> dict:
    """Read an OCI layout, however its members are stored.

    ``source`` names the layout only for error messages; ``load`` is what
    actually reaches the bytes.
    """
    entries = load("index.json").get("manifests", [])
    if not entries:
        raise SystemExit(f"{source}: index.json lists no manifests")

    # buildx writes one top-level entry per built tag. A multi-platform build
    # points it at an image index; a single-platform build points it straight
    # at a manifest. Both are handled, because the second is a real — and
    # wrong — outcome worth reporting clearly.
    entry = entries[0]
    digest = entry["digest"]
    if entry.get("mediaType") in MEDIA_TYPES_INDEX:
        algo, _, hexdigest = digest.partition(":")
        return {"index_digest": digest,
                "platforms": platforms_of_index(load(f"blobs/{algo}/{hexdigest}"))}

    name = _platform_name(entry.get("platform") or {})
    return {"index_digest": digest,
            "platforms": {name: digest} if name else {}}


def read_archive(archive_path: str) -> dict:
    """An OCI layout inside a tar, as written by `buildx --output type=oci`."""
    with tarfile.open(archive_path) as archive:
        def load(name: str) -> dict:
            member = archive.extractfile(name)
            if member is None:
                raise SystemExit(f"{archive_path}: no member {name}")
            return json.load(member)

        return read_layout(archive_path, load)


def read_directory(layout_path: str) -> dict:
    """An OCI layout on disk, as written by `buildx --output type=oci,tar=false`.

    This is the canonical form: it is what the promotion step hands to
    `docker buildx imagetools create` as `oci-layout://<path>@<digest>`, so
    the digests reported here are exactly the digests that get promoted.
    """
    def load(name: str) -> dict:
        member = os.path.join(layout_path, name)
        if not os.path.isfile(member):
            raise SystemExit(f"{layout_path}: no member {name}")
        with open(member) as handle:
            return json.load(handle)

    return read_layout(layout_path, load)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path",
                        help="OCI directory layout, OCI archive, or a raw "
                             "index JSON with --from-index")
    parser.add_argument("--from-index", action="store_true",
                        help="read a raw image index document ('-' for stdin) "
                             "instead of an OCI layout")
    args = parser.parse_args()

    if args.from_index:
        source = sys.stdin if args.path == "-" else open(args.path)
        index = json.load(source)
        # The registry knows the index by the digest the client asked for, so
        # the document itself does not carry it. The caller supplies it from
        # the push metadata.
        result = {"index_digest": None, "platforms": platforms_of_index(index)}
    elif os.path.isdir(args.path):
        result = read_directory(args.path)
    else:
        result = read_archive(args.path)

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
