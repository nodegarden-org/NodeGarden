#!/usr/bin/env python3
"""generate-release-manifest.py — write RELEASE.json for a NodeGarden release.

    scripts/release/generate-release-manifest.py --state candidate
    scripts/release/generate-release-manifest.py --state published \
        --images dist/images.json --tag v0.1.0-alpha.1

RELEASE.json is the machine-readable answer to "what exactly is this
release?". It is carried inside the Existing-Linux bundle and published
alongside it, so a tester, a support request and a later Appliance build all
read the same facts from the same file.

CANDIDATE VS PUBLISHED
----------------------
The two release paths share this generator; they differ in what they are
allowed to leave unknown.

A *candidate* is built before anything is published. Its images exist only
locally or in an OCI layout, so it has no registry digests. It says so, in
the file, with ``"state": "candidate"`` — it never invents a placeholder
digest, because a placeholder is indistinguishable from a real answer once it
is written down.

A *published* release must know everything: a clean tagged revision, one
index digest per image, and both platforms. Anything missing is a hard error
here, before publication, rather than a puzzle afterwards.

The schema is small on purpose. Fields exist because something reads them.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

PRODUCT_NAME = "NodeGarden"
GHCR_NAMESPACE = "ghcr.io/nodegarden-org"
SOURCE_URL = "https://github.com/nodegarden-org/NodeGarden"
WEBSITE_URL = "https://nodegarden.org"
LICENSE_ID = "AGPL-3.0-only"

VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+-alpha\.\d+$")
DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")

REQUIRED_PLATFORMS = ("linux/amd64", "linux/arm64")

# The firmware seed the Hub image carries. RELEASE.json records the hash of
# these exact bytes, and the hash is read off the binary rather than copied
# out of the firmware manifest — recording one file's hash while packaging a
# different file is precisely the failure this guards against.
FIRMWARE_TARGET = "esp32"
FIRMWARE_DIR = REPO_ROOT / "hub" / "firmware_targets" / FIRMWARE_TARGET / "release"
FIRMWARE_BINARY = FIRMWARE_DIR / "firmware.bin"
FIRMWARE_MANIFEST = FIRMWARE_DIR / "firmware.json"


class ManifestError(RuntimeError):
    """The release cannot be described honestly with the facts available."""


def _git(*args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(REPO_ROOT), *args], text=True
    ).strip()


def read_version() -> str:
    version = (REPO_ROOT / "VERSION").read_text().strip()
    if not VERSION_PATTERN.match(version):
        raise ManifestError(
            f"VERSION '{version}' is not a Closed Alpha release version "
            "(expected MAJOR.MINOR.PATCH-alpha.N)"
        )
    return version


def firmware_section() -> dict:
    """Describe the firmware seed, verified against its own bytes.

    The Hub image ships hub/firmware_targets/<target>/release/firmware.bin and
    seeds its firmware store from it on first start. RELEASE.json must name
    the hash of *that* file. Both hashes are computed here and compared, so a
    manifest that has drifted from the binary beside it stops the release
    instead of shipping.
    """
    if not FIRMWARE_BINARY.exists():
        raise ManifestError(
            f"no firmware seed at {FIRMWARE_BINARY}. Every release carries the "
            "firmware a fresh install flashes its first node with."
        )
    payload = FIRMWARE_BINARY.read_bytes()
    actual = hashlib.sha256(payload).hexdigest()

    manifest = json.loads(FIRMWARE_MANIFEST.read_text())
    declared = manifest.get("sha256")
    if declared != actual:
        raise ManifestError(
            f"{FIRMWARE_MANIFEST} declares sha256 {declared}, but the binary "
            f"beside it hashes to {actual}. The seed and its manifest were "
            "not produced by the same build."
        )

    secret_source = manifest.get("secret_source")
    if secret_source != "example":
        raise ManifestError(
            f"firmware seed declares secret_source={secret_source!r}. A "
            "distributable release is compiled against dev_secrets.example.h; "
            "anything else is a development binary carrying real credentials."
        )
    if manifest.get("git_dirty"):
        raise ManifestError(
            "firmware seed was exported from a dirty tree and cannot be "
            "traced back to a commit."
        )

    return {
        "target": manifest["firmware_target"],
        "version": manifest["version"],
        "build_hash": manifest["build_hash"],
        "sha256": actual,
        "file_size": manifest["file_size"],
        "secret_source": secret_source,
        "pio_environment": manifest["pio_environment"],
    }


def image_section(name: str, version: str, digests: dict | None, state: str) -> dict:
    """One image's entry.

    ``reference`` is always the product ref — one versioned tag per image, no
    architecture suffix, no ``latest`` alias. The digests are what make the
    version immutable in practice: a later build that produces different bytes
    produces a different index digest, and validate-release.sh compares them.
    """
    entry: dict = {
        "reference": f"{GHCR_NAMESPACE}/{name}:{version}",
        "index_digest": None,
        "platforms": {},
    }

    if digests:
        index_digest = digests.get("index_digest")
        if index_digest and not DIGEST_PATTERN.match(index_digest):
            raise ManifestError(f"{name}: malformed index digest {index_digest!r}")
        entry["index_digest"] = index_digest
        for platform, digest in sorted((digests.get("platforms") or {}).items()):
            if digest and not DIGEST_PATTERN.match(digest):
                raise ManifestError(
                    f"{name}/{platform}: malformed platform digest {digest!r}")
            entry["platforms"][platform] = digest

    if state == "published":
        if not entry["index_digest"]:
            raise ManifestError(
                f"{name}: a published release records the image index digest. "
                "None was supplied — publish the image first, or generate a "
                "candidate manifest instead."
            )
        missing = [p for p in REQUIRED_PLATFORMS if not entry["platforms"].get(p)]
        if missing:
            raise ManifestError(
                f"{name}: published release is missing {', '.join(missing)}. "
                "One tag, both platforms — an amd64-only image is not a "
                "NodeGarden release."
            )
    return entry


def build(state: str, images: dict, tag: str | None, released_at: str | None) -> dict:
    version = read_version()

    git_sha = _git("rev-parse", "HEAD")
    dirty = subprocess.call(
        ["git", "-C", str(REPO_ROOT), "diff", "--quiet", "HEAD", "--"]
    ) != 0

    if state == "published":
        if dirty:
            raise ManifestError(
                "the working tree has uncommitted changes to tracked files. A "
                "published release records a git SHA that must identify the "
                "exact source it was built from."
            )
        expected_tag = f"v{version}"
        if tag is None:
            tag = expected_tag
        if tag != expected_tag:
            raise ManifestError(
                f"release tag '{tag}' does not match VERSION '{version}' "
                f"(expected '{expected_tag}')"
            )

    manifest = {
        "product": PRODUCT_NAME,
        "version": version,
        "channel": "alpha",
        # Not a schema version: this is what the release *is*, and both values
        # change how every consumer must read the digests below.
        "state": state,
        "git_sha": git_sha,
        "released_at": released_at or datetime.now(timezone.utc)
                                             .strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": SOURCE_URL,
        "website": WEBSITE_URL,
        "license": LICENSE_ID,
        "platforms": list(REQUIRED_PLATFORMS),
        "images": {
            "hub": image_section("hub", version, images.get("hub"), state),
            "frontend": image_section(
                "frontend", version, images.get("frontend"), state),
        },
        "firmware": firmware_section(),
        "artifacts": {
            "bundle": f"nodegarden-{version}.tar.gz",
            "source_archive": f"nodegarden-{version}-source.tar.gz",
            "checksums": "SHA256SUMS",
        },
    }
    if state == "published":
        manifest["git_tag"] = tag
    else:
        # Said in the file, not only in a build log. Anybody holding a
        # candidate manifest can tell that nothing was published.
        manifest["note"] = (
            "Release candidate: these images were built but not published. "
            "No registry digests exist for this build."
        )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", choices=("candidate", "published"),
                        default="candidate")
    parser.add_argument("--images", type=Path,
                        help="JSON written by build-images.sh, carrying the "
                             "digests of the images just built")
    parser.add_argument("--tag", help="release tag, for --state published")
    parser.add_argument("--released-at",
                        help="override the release timestamp (RFC3339 Z)")
    parser.add_argument("--output", type=Path, default=REPO_ROOT / "dist" / "RELEASE.json")
    args = parser.parse_args()

    images = json.loads(args.images.read_text()) if args.images else {}

    try:
        manifest = build(args.state, images, args.tag, args.released_at)
    except ManifestError as exc:
        print(f"✗ {exc}", file=sys.stderr)
        return 1

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"✓ {args.output} ({manifest['state']} {manifest['version']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
