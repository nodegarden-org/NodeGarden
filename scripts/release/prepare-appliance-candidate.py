#!/usr/bin/env python3
"""M2-B: assemble one untrusted Appliance candidate from one exact clean commit.

Orchestrates existing verified builders; does not grant owner approval, edit pins,
seal a factory generation, create Git tags, dispatch jobs or publish artifacts.
Requires an isolated disposable build VM with Docker and enough disk.
Docker socket access grants effective guest-root power; NEVER use on the Factory host.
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
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
ALPHA = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)-alpha\.([1-9][0-9]*)\Z")
CANDIDATE = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}\Z")
RECEIPT_SCHEMA = "nodegarden/appliance-prepared-candidate/v1"


class PreparationError(ValueError):
    """A stale, mismatched or unqualified preparation must not proceed."""


def need(ok: bool, reason: str) -> None:
    if not ok:
        raise PreparationError(reason)


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def command(args: list[str], *, cwd: Path, env: dict[str, str] | None = None,
            live: bool = False) -> str:
    if live:
        # Builds take considerable time. Preserve their real-time logs rather
        # than buffering them into a single, unbounded Python string.
        proc = subprocess.run(args, cwd=cwd, env=env, check=False)
        need(proc.returncode == 0, "build step failed: " + Path(args[0]).name)
        return ""
    proc = subprocess.run(args, cwd=cwd, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, check=False)
    need(proc.returncode == 0,
         "verification command failed: " + Path(args[0]).name + " " +
         (proc.stderr.strip() or proc.stdout.strip())[-700:])
    return proc.stdout.strip()


def git(repo: Path, *args: str) -> str:
    return command(["git", "-C", str(repo), *args], cwd=repo)


def preflight(repo: Path, expected_commit: str) -> tuple[str, str]:
    """Read-only gate: refuses any inherited dist output before running tools."""
    need(bool(HEX40.fullmatch(expected_commit)), "expected commit must be an exact SHA40")
    repo = repo.resolve(strict=True)
    actual = git(repo, "rev-parse", "HEAD")
    need(actual == expected_commit, "checkout HEAD differs from requested commit")
    # The remote ref is an independent local consistency witness, not Github
    # owner authority or proof the remote branch was protected.
    main = git(repo, "rev-parse", "--verify", "refs/remotes/origin/main")
    need(main == expected_commit, "checkout differs from fetched origin/main")
    raw = (repo / "VERSION").read_text(encoding="utf-8")
    version = raw.strip()
    need(bool(ALPHA.fullmatch(version)) and raw == version + "\n",
         "source VERSION is not a canonical Closed Alpha version")
    dist = repo / "dist"
    need(not dist.is_symlink(), "dist is a symlink")
    if dist.exists():
        need(dist.is_dir(), "dist is not a directory")
        need(not any(dist.iterdir()), "dist contains previous or foreign artifacts")
    need(not git(repo, "status", "--porcelain", "--untracked-files=normal"),
         "checkout has uncommitted or untracked files")
    need(not os.environ.get("NODEGARDEN_DIST_DIR"),
         "NODEGARDEN_DIST_DIR would redirect the candidate output")
    need(not os.environ.get("NODEGARDEN_APPLIANCE_DIR"),
         "NODEGARDEN_APPLIANCE_DIR would redirect the payload workspace")
    return version, git(repo, "rev-parse", "--short", "HEAD")


def manifest_fields(path: Path) -> dict[str, str]:
    need(path.is_file() and not path.is_symlink(), "payload manifest missing or symlinked")
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        need("=" in line, "malformed payload manifest line")
        key, value = line.split("=", 1)
        need(bool(re.fullmatch(r"[A-Z][A-Z0-9_]*", key)) and key not in result,
             "invalid or duplicated payload manifest key")
        result[key] = value
    return result


def validate_candidate(repo: Path, expected: str, version: str, short: str) -> dict:
    """Read-only cross-check, after both existing tools have succeeded."""
    dist = repo / "dist"
    payload = dist / "appliance-payload"
    pins = dist / "appliance-images.pin"
    release = dist / "RELEASE.json"
    sums = payload / "SHA256SUMS"
    need(payload.is_dir() and not payload.is_symlink(), "assembled payload missing")
    need(pins.is_file() and not pins.is_symlink(), "candidate pins missing")
    need(release.is_file() and not release.is_symlink(), "candidate release manifest missing")
    need(sums.is_file() and not sums.is_symlink(), "payload hashes missing")
    fields = manifest_fields(payload / "APPLIANCE_PAYLOAD")
    candidate = fields.get("CANDIDATE_ID", "")
    need(bool(CANDIDATE.fullmatch(candidate)) and candidate == f"d3.3-{short}",
         "unexpected payload candidate identity")
    need(fields.get("SOURCE_HEAD") == expected and
         fields.get("SOURCE_VERSION") == version and
         fields.get("SOURCE_DIRTY") == "false", "payload source does not match clean checkout")
    need(fields.get("CLASSIFICATION") == "internal-development" and
         fields.get("OFFICIAL_RELEASE") == "false", "payload claims release authority")
    installer = digest(repo / "install.sh")
    need(fields.get("BUNDLE_INSTALLER_SHA256") == installer and
         digest(payload / "bundle" / "install.sh") == installer,
         "assembled installer differs from this source commit")
    # Explicit pins and source-bound checks; never use global images.pin here.
    command(["bash", str(repo / "scripts/appliance/payload/verify-payload.sh"),
             str(payload), f"--pins={pins}", f"--expect-installer-sha={installer}",
             f"--expect-version={version}", f"--expect-head={expected}", "--quiet"], cwd=repo)
    identity = command(["bash", "-c", 'source "$1"; payload_identity "$2"',
                        "nodegarden-payload-identity",
                        str(repo / "scripts/appliance/payload/lib.sh"), str(payload)], cwd=repo)
    need(bool(HEX64.fullmatch(identity)), "payload identity is not SHA256")
    return {
        "schema": RECEIPT_SCHEMA,
        "classification": "untrusted-candidate",
        "official_release": False,
        "public_release": False,
        "source_commit": expected,
        "version": version,
        "target": "rpi4-arm64",
        "release_manifest_sha256": digest(release),
        "image_pins_sha256": digest(pins),
        "payload_candidate_id": candidate,
        "payload_identity_sha256": identity,
        "payload_sums_sha256": digest(sums),
        "installer_sha256": installer,
    }


def write_receipt(path: Path, data: dict) -> None:
    # The candidate receipt is evidence, not authority. Never replace it.
    encoded = (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "wb") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())


def prepare(repo: Path, expected_commit: str) -> dict:
    repo = repo.resolve(strict=True)
    version, short = preflight(repo, expected_commit)
    # The Python process must not be root. Docker access is nevertheless
    # guest-root equivalent: ONLY run in a disposable preparation VM,
    # never through the protected Factory host Docker socket.
    need(os.geteuid() != 0, "candidate preparation must run as non-root")
    dist = repo / "dist"
    env = dict(os.environ)
    env["NODEGARDEN_APPLIANCE_DIR"] = str(dist / "appliance-work")
    print("CANDIDATE_STEP=software-release", flush=True)
    command(["bash", str(repo / "scripts/release/release.sh"), "--candidate"], cwd=repo, live=True)
    print("CANDIDATE_STEP=image-pins", flush=True)
    command([sys.executable, str(repo / "scripts/release/derive-appliance-image-pins.py")],
            cwd=repo, live=True)
    print("CANDIDATE_STEP=offline-payload", flush=True)
    command(["bash", str(repo / "scripts/appliance/payload/build-payload.sh"),
             f"--pins={dist / 'appliance-images.pin'}",
             f"--output={dist / 'appliance-payload'}"], cwd=repo, env=env, live=True)
    print("CANDIDATE_STEP=final-verification", flush=True)
    data = validate_candidate(repo, expected_commit, version, short)
    write_receipt(dist / "appliance-preparation.json", data)
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-commit", required=True)
    parser.add_argument("--check-only", action="store_true",
                        help="read-only checkout/dist preflight, no Docker or file writes")
    args = parser.parse_args(argv)
    try:
        if args.check_only:
            ver, _short = preflight(ROOT, args.expected_commit)
            print(f"CANDIDATE_PREFLIGHT=PASS VERSION={ver}")
        else:
            data = prepare(ROOT, args.expected_commit)
            print("CANDIDATE_PREPARATION=PASS")
            print("CANDIDATE_PAYLOAD_IDENTITY=" + data["payload_identity_sha256"])
            print("CANDIDATE_AUTHORITY=NONE")
        return 0
    except (PreparationError, OSError, UnicodeError, ValueError) as exc:
        print("CANDIDATE_PREPARATION_DENIED: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
