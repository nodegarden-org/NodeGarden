#!/usr/bin/env python3
"""validate-release-manifest.py — is this RELEASE.json a release?

    scripts/release/validate-release-manifest.py --manifest dist/RELEASE.json \
        --state published

Separate from the generator on purpose. The generator is trusted to produce a
manifest; this decides whether a manifest — including one that arrived from
somewhere else, or was hand-edited, or was produced by an older version of
the tooling — describes something we would let a user install.

``validate()`` returns the list of problems, so hub/tests can assert on the
same rules the release pipeline enforces rather than on a copy of them.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tarfile
from pathlib import Path

VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+-alpha\.\d+$")
SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")
DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")

CANONICAL_NAMESPACE = "ghcr.io/nodegarden-org"
CANONICAL_SOURCE = "https://github.com/nodegarden-org/NodeGarden"
REQUIRED_PLATFORMS = ("linux/amd64", "linux/arm64")
FLOATING_TAGS = {"latest", "main", "master", "edge", "nightly", "dev"}
REQUIRED_IMAGES = ("hub", "frontend")


def validate(manifest: dict, state: str) -> list[str]:
    problems: list[str] = []

    def require(condition: bool, message: str) -> None:
        if not condition:
            problems.append(message)

    require(manifest.get("product") == "NodeGarden",
            f"product is {manifest.get('product')!r}, expected 'NodeGarden'")

    version = manifest.get("version", "")
    require(bool(VERSION_PATTERN.match(version)),
            f"version {version!r} is not MAJOR.MINOR.PATCH-alpha.N")

    require(manifest.get("state") == state,
            f"manifest state is {manifest.get('state')!r}, expected {state!r}")

    require(bool(SHA_PATTERN.match(manifest.get("git_sha", ""))),
            f"git_sha {manifest.get('git_sha')!r} is not a full git SHA")

    require(manifest.get("source") == CANONICAL_SOURCE,
            f"source is {manifest.get('source')!r}, expected {CANONICAL_SOURCE}")

    require(manifest.get("license") == "AGPL-3.0-only",
            f"license is {manifest.get('license')!r}, expected AGPL-3.0-only")

    # ── Images ────────────────────────────────────────────────
    images = manifest.get("images") or {}
    for name in REQUIRED_IMAGES:
        entry = images.get(name)
        if not entry:
            problems.append(f"no {name} image recorded")
            continue

        reference = entry.get("reference", "")
        expected = f"{CANONICAL_NAMESPACE}/{name}:{version}"
        require(reference == expected,
                f"{name} reference is {reference!r}, expected {expected!r}")

        tag = reference.rsplit(":", 1)[-1] if ":" in reference else ""
        require(tag not in FLOATING_TAGS,
                f"{name} is tagged with the floating tag {tag!r}")
        require("-amd64" not in reference and "-arm64" not in reference,
                f"{name} reference {reference!r} carries an architecture suffix; "
                "the product tag is one tag for both platforms")

        index_digest = entry.get("index_digest")
        platforms = entry.get("platforms") or {}

        if state == "published":
            require(bool(index_digest and DIGEST_PATTERN.match(index_digest)),
                    f"{name} has no valid index_digest; a published release "
                    "records what was actually pushed")
            for platform in REQUIRED_PLATFORMS:
                digest = platforms.get(platform)
                require(bool(digest and DIGEST_PATTERN.match(digest)),
                        f"{name} is missing a valid digest for {platform}")
        else:
            # A candidate may not know its digests — but it may not pretend
            # to either. A malformed digest is worse than an absent one.
            if index_digest is not None:
                require(bool(DIGEST_PATTERN.match(index_digest)),
                        f"{name} index_digest {index_digest!r} is malformed")
            for platform, digest in platforms.items():
                if digest is not None:
                    require(bool(DIGEST_PATTERN.match(digest)),
                            f"{name} {platform} digest {digest!r} is malformed")

    # ── Firmware ──────────────────────────────────────────────
    firmware = manifest.get("firmware") or {}
    require(bool(firmware.get("target")), "firmware target is not recorded")
    require(bool(SHA256_PATTERN.match(firmware.get("sha256", ""))),
            f"firmware sha256 {firmware.get('sha256')!r} is not a SHA-256 digest")
    require(firmware.get("secret_source") == "example",
            f"firmware secret_source is {firmware.get('secret_source')!r}; a "
            "distributable release is compiled against the example credentials")

    # ── Published-only requirements ───────────────────────────
    if state == "published":
        tag = manifest.get("git_tag")
        require(tag == f"v{version}",
                f"git_tag is {tag!r}, expected 'v{version}'")

    return problems


def check_bundle(bundle: Path, version: str, expected: bytes) -> list[str]:
    """Compare the original bytes without extracting files or following links."""
    target = f"nodegarden-{version}/RELEASE.json"
    found = False
    try:
        with tarfile.open(bundle, mode="r|gz") as archive:
            for entry in archive:
                if entry.name != target:
                    continue
                if found or entry.type not in (tarfile.REGTYPE, tarfile.AREGTYPE):
                    return [f"expected one regular file at {target}"]
                found = True
                if entry.size != len(expected):
                    return ["bundled RELEASE.json differs from dist/RELEASE.json"]
                with archive.extractfile(entry) as file:
                    if file.read() != expected:
                        return ["bundled RELEASE.json differs from dist/RELEASE.json"]
    except (tarfile.TarError, OSError, EOFError) as exc:
        return [f"cannot read bundled RELEASE.json: {exc}"]
    return [] if found else [f"missing {target}"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--bundle", type=Path,
                        help="also require an identical RELEASE.json inside the Linux bundle")
    parser.add_argument("--state", choices=("candidate", "published"),
                        default="candidate")
    args = parser.parse_args()

    raw = args.manifest.read_bytes()
    manifest = json.loads(raw.decode("utf-8"))
    problems = validate(manifest, args.state)
    if args.bundle is not None and not problems:
        problems.extend(check_bundle(args.bundle, manifest["version"], raw))
    if problems:
        print(f"✗ {args.manifest} is not a valid {args.state} release manifest:",
              file=sys.stderr)
        for problem in problems:
            print(f"    {problem}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
