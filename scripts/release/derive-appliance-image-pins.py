#!/usr/bin/env python3
"""M2-A: derive candidate-specific Appliance image pins from QUALIFIED local OCI bytes.

Input: an already validated `scripts/release/release.sh --candidate` result.
Output: a new, untrusted-for-promotion images.pin file for build-payload.sh.

No network, Docker access, registry reads, tag creation, privileged operations,
release admission, or publication. Final authority/promotion is M3/M5, NOT here.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERIFIER = ROOT / "scripts/appliance/payload/verify-oci-layout.py"
READER = ROOT / "scripts/release/read-oci-digests.py"
PRODUCTS = ("hub", "frontend")
UPSTREAM = ("influxdb", "mosquitto")
NAMES = PRODUCTS + UPSTREAM
PROPERTIES = ("COMPOSE_REF", "SOURCE", "SOURCE_PATH", "INDEX_DIGEST",
              "MANIFEST_DIGEST", "CONFIG_DIGEST", "PROVENANCE")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)-alpha\.([1-9][0-9]*)\Z")
KEY = re.compile(r"[A-Z][A-Z0-9_]*\Z")


class DeriveError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise DeriveError(message)


def git(*args: str, repo: Path) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    require(result.returncode == 0, "git check failed: " + args[0])
    return result.stdout.strip()


def read_pin_source(path: Path) -> dict[str, str]:
    """Strictly parse data; never `source` a pin file as shell code."""
    require(path.is_file() and not path.is_symlink(), "upstream pin source missing or symlinked")
    allowed = {"PLATFORM", "IMAGES"}
    allowed.update(f"IMAGE_{n.upper()}_{k}" for n in NAMES for k in PROPERTIES)
    result: dict[str, str] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line or line.startswith("#"):
            continue
        require("=" in line, f"malformed source pin line {number}")
        k, v = line.split("=", 1)
        require(bool(KEY.fullmatch(k)) and k in allowed and k not in result,
                f"unknown or repeated source pin key at line {number}")
        require("\r" not in v and "\n" not in v, f"invalid source pin value at line {number}")
        result[k] = v
    require(result.get("PLATFORM") == "linux/arm64", "source pin platform changed")
    require(result.get("IMAGES", "").split() == ["hub", "frontend", "influxdb", "mosquitto"],
            "source pin image inventory changed")
    for n in UPSTREAM:
        p = f"IMAGE_{n.upper()}_"
        for k in ("COMPOSE_REF", "SOURCE", "SOURCE_PATH", "INDEX_DIGEST",
                  "MANIFEST_DIGEST", "CONFIG_DIGEST", "PROVENANCE"):
            require(bool(result.get(p + k)), f"upstream {n} missing {k}")
        require(result[p + "SOURCE"] == "registry", f"upstream {n} source changed")
        for k in ("INDEX_DIGEST", "MANIFEST_DIGEST", "CONFIG_DIGEST"):
            require(bool(DIGEST.fullmatch(result[p + k])), f"upstream {n} {k} malformed")
    return result


def read_json_strict(path: Path) -> dict:
    require(path.is_file() and not path.is_symlink(), "candidate RELEASE.json missing or symlinked")
    def unique(pairs):
        d = {}
        for k, v in pairs:
            require(k not in d, "duplicate JSON key: " + k)
            d[k] = v
        return d
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique,
                          parse_constant=lambda v: (_ for _ in ()).throw(DeriveError("invalid JSON constant")))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise DeriveError("invalid candidate RELEASE.json") from exc
    require(type(data) is dict, "candidate RELEASE.json must be an object")
    return data


def sha_blob(layout: Path, value: str) -> dict:
    require(bool(DIGEST.fullmatch(value)), "non-digest in OCI manifest")
    blob = layout / "blobs/sha256" / value[7:]
    require(blob.is_file() and not blob.is_symlink(), "OCI manifest blob missing or symlinked")
    raw = blob.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == value[7:], "OCI manifest blob digest mismatch")
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise DeriveError("malformed OCI manifest JSON") from exc
    require(type(doc) is dict, "OCI manifest is not an object")
    return doc


def verify_layout(layout: Path, *, index: str, manifest: str, config: str) -> None:
    """Call existing full OCI graph verifier: no weaker second hash-check path."""
    cmd = [sys.executable, str(VERIFIER), str(layout), f"--index={index}",
           "--platform=linux/arm64", f"--manifest={manifest}", f"--config={config}"]
    result = subprocess.run(cmd, capture_output=True, text=True)
    require(result.returncode == 0,
            "complete OCI graph refused: " + (result.stderr.strip()[:500] or "verifier failed"))


def derive(repo: Path) -> bytes:
    """Produce deterministic pin bytes. The return value is NOT release authority."""
    repo = repo.resolve(strict=True)
    commit = git("rev-parse", "HEAD", repo=repo)
    require(bool(SHA40.fullmatch(commit)), "HEAD is not a full source commit")
    require(not git("status", "--porcelain", "--untracked-files=no", repo=repo),
            "tracked source is dirty")
    version = (repo / "VERSION").read_text(encoding="utf-8").strip()
    require(bool(VERSION.fullmatch(version)), "current software release only supports Closed Alpha VERSION")
    source = read_pin_source(repo / "scripts/appliance/payload/images.pin")
    doc = read_json_strict(repo / "dist/RELEASE.json")
    require(doc.get("state") == "candidate", "RELEASE.json is not an unpublished candidate")
    require(doc.get("git_sha") == commit and doc.get("version") == version,
            "candidate source/version does not match checkout")
    require(doc.get("platforms") == ["linux/amd64", "linux/arm64"],
            "candidate release platform inventory differs")
    require(type(doc.get("images")) is dict and set(doc["images"]) == set(PRODUCTS),
            "candidate image inventory differs")
    source_images: dict[str, dict[str, str]] = {}
    for name in PRODUCTS:
        entry = doc["images"][name]
        require(type(entry) is dict, f"{name}: invalid candidate record")
        reference = f"ghcr.io/nodegarden-org/{name}:{version}"
        require(entry.get("reference") == reference, f"{name}: unexpected Compose reference")
        index = entry.get("index_digest")
        platforms = entry.get("platforms")
        require(type(platforms) is dict and set(platforms) == {"linux/amd64", "linux/arm64"},
                f"{name}: candidate does not declare both platforms")
        require(bool(DIGEST.fullmatch(index)) if type(index) is str else False,
                f"{name}: missing canonical OCI index digest")
        manifest = platforms["linux/arm64"]
        require(type(manifest) is str and bool(DIGEST.fullmatch(manifest)),
                f"{name}: missing ARM64 manifest digest")
        layout = repo / "dist" / "oci" / name
        image = sha_blob(layout, manifest)
        config = image.get("config", {}).get("digest") if type(image.get("config")) is dict else None
        require(type(config) is str and bool(DIGEST.fullmatch(config)),
                f"{name}: no config digest in OCI manifest")
        verify_layout(layout, index=index, manifest=manifest, config=config)
        # Read the same canonical layout independently: a forged manifest may
        # name a bogus AMD64 child while correctly naming the ARM64 one.
        observed = subprocess.run([sys.executable, str(READER), str(layout)],
                                  capture_output=True, text=True)
        require(observed.returncode == 0, f"{name}: OCI platform reader refused")
        try:
            observed_doc = json.loads(observed.stdout)
        except json.JSONDecodeError as exc:
            raise DeriveError(f"{name}: malformed OCI platform reader output") from exc
        require(observed_doc.get("index_digest") == index and
                observed_doc.get("platforms") == platforms,
                f"{name}: RELEASE.json platform digests differ from OCI bytes")
        source_images[name] = {
            "COMPOSE_REF": reference, "SOURCE": "oci-layout",
            "SOURCE_PATH": f"dist/oci/{name}", "INDEX_DIGEST": index,
            "MANIFEST_DIGEST": manifest, "CONFIG_DIGEST": config,
            "PROVENANCE": f"Unpublished candidate from commit {commit}; graph verified before payload assembly",
        }
    rows = ["# Generated by scripts/release/derive-appliance-image-pins.py",
            "# NOT an authorization, publication, or trusted generation seal.",
            f"# Source commit: {commit}", f"# Candidate version: {version}",
            "PLATFORM=linux/arm64", "IMAGES=hub frontend influxdb mosquitto"]
    for name in NAMES:
        rows.append("")
        for k in PROPERTIES:
            value = (source_images[name][k] if name in PRODUCTS else
                     source[f"IMAGE_{name.upper()}_{k}"])
            rows.append(f"IMAGE_{name.upper()}_{k}={value}")
    return ("\n".join(rows) + "\n").encode("utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist/appliance-images.pin")
    args = parser.parse_args()
    try:
        result = derive(ROOT)
        out = args.output.absolute()
        # An output is a new artifact, never an implicit re-pin of a previous candidate.
        require(out.parent.resolve(strict=True) == (ROOT / "dist").resolve(strict=True),
                "output must be a direct child of dist/")
        require(out.name == "appliance-images.pin" and not out.is_symlink(),
                "output name must be dist/appliance-images.pin")
        fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(result)
                stream.flush()
                os.fsync(stream.fileno())
        except BaseException:
            out.unlink(missing_ok=True)
            raise
        print(f"CANDIDATE_IMAGE_PINS_READY={out}")
        print(f"CANDIDATE_PIN_SHA256={hashlib.sha256(result).hexdigest()}")
        return 0
    except (DeriveError, FileExistsError, OSError, ValueError, KeyError, TypeError) as exc:
        print("CANDIDATE_IMAGE_PINS_DENIED: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
