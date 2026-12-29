#!/usr/bin/env python3
"""scan-artifacts.py — what must never leave the building.

    scripts/release/scan-artifacts.py --bundle dist/nodegarden-X.tar.gz \
        --source-archive dist/nodegarden-X-source.tar.gz \
        --release-json dist/RELEASE.json \
        --firmware hub/firmware_targets/esp32/release/firmware.bin \
        --evidence out/d3.3-rpi4-arm64-payload-abc1234.build.json \
        --image ghcr.io/nodegarden-org/hub:X

WHAT THIS PROVES, AND WHAT IT DOES NOT
--------------------------------------
This is not a "no secrets" oracle, and it is written so nobody mistakes it
for one. A regex cannot prove the absence of secrets in general, and a scanner
that claimed to would be worse than none, because it would be believed.

What it actually does is three narrow, checkable things:

  1. KNOWN VALUES.  It looks for *this machine's* real credentials — the
     values in firmware/include/dev_secrets.h and a local .env, if they
     exist — inside the release artifacts. This is the exact failure that
     already happened once to this project: a developer's WiFi and MQTT
     passwords compiled into a distributed firmware. Known-value search is
     the only technique that would have caught it, and it catches it every
     time. It can only run where those files exist, so it is defence in
     depth on top of the structural protections, never the only protection.

  2. PROHIBITED PATHS.  Whole categories of file are named and refused by
     path: .env, mosquitto password files, SQLite databases, private keys,
     dev_secrets.h, anything under secrets/. These do not need to be read to
     be wrong; their presence in a release is the finding.

  3. DEVELOPER IDENTITY.  Host paths that reveal whose machine built this.
     Findings are classified rather than counted, because the honest answer
     differs by artifact — see below. Files NodeGarden generated in full —
     evidence sidecars, passed with --evidence — are held to a stricter,
     generic version of this check, because every byte in them is ours:

         BUILD EVIDENCE MUST IDENTIFY CONTENT,
         NOT THE BUILD HOST'S FILESYSTEM LAYOUT.

Everything else is out of scope and stays out of scope. Consolidated
dependency-license and SBOM scanning is later hardening, recorded as such in
docs/distribution/RELEASES.md.

HOST-PATH CLASSIFICATION
------------------------
    ACTIVE BUILD LEAK          a built artifact carries the path of the
                               machine that built it. Always a finding.
    HISTORICAL SOURCE EVIDENCE tracked documentation deliberately recording
                               what happened, in the source archive only.
                               Rewriting history to make grep quiet would
                               destroy the record; this is reported, not
                               failed.
    THIRD-PARTY STRING         a path belonging to an upstream dependency,
                               not to NodeGarden or its developer.
    FALSE POSITIVE             matched the pattern, means nothing.

Exit status is non-zero when anything is classified ACTIVE BUILD LEAK, or any
known secret value or prohibited path is found.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# tarfile is imported where it is used, in scan_archive. The Appliance
# builder's workshop container carries python3-minimal, which has no tarfile
# and never needs one: it scans evidence sidecars, not tarballs. A top-level
# import would make an evidence scan fail there for a module it does not use.

REPO_ROOT = Path(__file__).resolve().parents[2]

# ── Developer identity ─────────────────────────────────────────
# Ordinary image accounts are not build-host paths. Match the whole
# account so e.g. a developer named "node-builder" still trips the check.
HOST_PATH_PATTERNS = [
    rb"/home/(?!(?:pi|node|ng)(?![A-Za-z0-9._-]))[A-Za-z0-9._-]+",
    rb"/Users/[A-Za-z0-9._-]+",
    rb"C:\\\\Users\\\\[A-Za-z0-9._-]+",
    rb"Desktop/nodegarden\b",
]

# Tracked documentation that deliberately records project history. A path
# under one of these in the SOURCE ARCHIVE is evidence, not a leak.
HISTORICAL_SOURCE_PREFIXES = (
    "docs/",
    "CONTRIBUTING.md",
    "README.md",
)

# Scanner vocabulary, and the tests that plant paths to prove it fires. Each
# such pair MUST contain these strings: one defines the patterns, the other
# demonstrates they work. Such a string sits in every checkout on every
# machine by construction, so it names nobody's build machine and reveals
# nothing about who produced a release — the scanner was matching its own
# definitions and calling the match a leak.
#
# Enumerated file by file, deliberately. Exempting `scripts/` or `tests/`
# wholesale would hide a real hardcoded home directory in some unrelated
# script; a developer path anywhere else is still an ACTIVE BUILD LEAK, in
# source code as much as in a binary.
SCANNER_OWN_SOURCE = (
    # This scanner and the tests that prove it fires.
    "scripts/release/scan-artifacts.py",
    "hub/tests/test_release_scanners.py",
    # The Appliance hygiene scanner and the tests that prove it fires. Same
    # shape, same reason: hygiene.sh greps a built rootfs for developer paths,
    # so it has to name them, and its test plants one to prove the grep works.
    "scripts/appliance/hygiene.sh",
    "hub/tests/test_appliance_hygiene.py",
)

# Only these known synthetic homes in these exact tracked files. The same
# path elsewhere, including a built copy, still fails the release.
SOURCE_HOME_FIXTURES = {
    ("hub/tests/test_appliance_storage_lifecycle.py", b"/home/somebody"),
    ("hub/tests/test_appliance_image_builder.py", b"/home/exampledeveloper"),
    ("hub/tests/test_installer_appliance_contract.py", b"/home/alice"),
    ("scripts/appliance/qualify-appliance-image.sh", b"/home/nodegarden-bootstrap"),
    ("scripts/appliance/qualify-appliance-image.sh", b"/home/nodegarden-retry-bridge"),
}

# ── Generated evidence sidecars ────────────────────────────────
# A build-evidence file (`*.build.json` beside an Appliance image) is held to
# a stricter rule than any other artifact, and it can be, because of what it
# is: a small file NodeGarden generates from end to end. Every byte in it was
# chosen by this project. There is no upstream layer in it, no vendored
# dependency, no third-party string — so a path that names somebody's home
# directory or scratch space got there one way only, from the machine that
# ran the build.
#
# Even system account homes such as /home/node and /home/pi are refused
# inside generated evidence. The contract this enforces:
#
#   BUILD EVIDENCE MUST IDENTIFY CONTENT, NOT THE BUILD HOST'S
#   FILESYSTEM LAYOUT.
#
# In-image absolute paths are a different thing and stay legal: an evidence
# file saying the payload lives at /usr/lib/nodegarden-appliance/payload is
# describing the ARTIFACT, which is exactly its job. What is refused is the
# builder's own filesystem — home directories, caches, workspaces, scratch.
EVIDENCE_HOST_PATH_PATTERNS = [
    rb"/home/[A-Za-z0-9._-]+",
    rb"/Users/[A-Za-z0-9._-]+",
    rb"C:\\\\Users\\\\[A-Za-z0-9._-]+",
    rb"/root/[A-Za-z0-9._-]+",
    rb"/tmp/[A-Za-z0-9._-]+",
    rb"/var/tmp/[A-Za-z0-9._-]+",
]


def local_build_roots() -> list[bytes]:
    """The absolute paths THIS machine builds in, resolved when the scan runs.

    The patterns above catch a conventional home directory. They cannot catch
    a build root somewhere unconventional — a HOME pointed at scratch space,
    a CI checkout under /builds, a cache relocated with
    NODEGARDEN_APPLIANCE_DIR. Those are just as much this host's filesystem
    layout, so the three roots the Appliance builder actually uses are also
    searched for literally.

    Read from the environment at call time rather than at import, so the
    check follows the build it is scanning rather than the process that
    happened to load this module.

    Near-root values (``/``, ``/tmp``) are dropped: they would match paths
    that reveal nothing, and a scanner that fires on everything is a scanner
    nobody reads.
    """
    appliance_dir = os.environ.get("NODEGARDEN_APPLIANCE_DIR")
    home = os.environ.get("HOME")
    roots: list[bytes] = []
    for value in (home, str(REPO_ROOT), appliance_dir,
                  f"{home}/.cache/nodegarden" if home else None):
        if not value:
            continue
        value = value.rstrip("/")
        if value.count("/") < 2 or len(value) < 8:
            continue
        if value.encode() not in roots:
            roots.append(value.encode())
    return roots

# ── Prohibited paths ───────────────────────────────────────────
# Named by what they are. Their presence is the finding; nothing is read.
PROHIBITED_PATH_PATTERNS = [
    (re.compile(r"(^|/)\.env$"), "runtime environment file"),
    (re.compile(r"(^|/)\.env\.[^/]*$"), "runtime environment file"),
    (re.compile(r"(^|/)password_file$"), "Mosquitto credential file"),
    (re.compile(r"(^|/)dev_secrets\.h$"), "developer credential header"),
    (re.compile(r"\.(db|sqlite|sqlite3)(-wal|-shm)?$"), "runtime database"),
    (re.compile(r"\.(pem|key|crt|p12|pfx)$"), "private key or certificate"),
    (re.compile(r"(^|/)secrets/"), "secrets directory"),
    (re.compile(r"(^|/)\.git/"), "git metadata"),
    (re.compile(r"(^|/)node_modules/"), "developer dependency tree"),
    (re.compile(r"(^|/)\.pio/"), "PlatformIO build cache"),
    (re.compile(r"(^|/)install\.log$"), "installation log"),
    (re.compile(r"(^|/)\.uninstall-state$"), "install change record"),
]

# ``.env.example`` is documentation of the knobs, ships on purpose, and holds
# no values. Everything else matching the patterns above is a finding.
PROHIBITED_PATH_ALLOW = {".env.example"}

# ── Known secret values ────────────────────────────────────────
SECRET_MACROS = (
    "DEV_WIFI_SSID", "DEV_WIFI_PASSWORD", "DEV_MQTT_HOST",
    "DEV_MQTT_USERNAME", "DEV_MQTT_PASSWORD",
)
# Keys in a local .env whose values must never appear in a release artifact.
SECRET_ENV_KEYS = ("HUB_WIFI_SSID", "MQTT_PASSWORD", "INFLUXDB_TOKEN")

# Values too short or too generic to be evidence of anything. Searching for
# them would produce noise that trains everyone to ignore this scanner.
MIN_SECRET_LENGTH = 6
SECRET_VALUE_DENYLIST = {"changeme", "password", "example", "localhost",
                         "nodegarden", "nodegarden.local", "0.0.0.0"}


class Finding:
    def __init__(self, severity: str, artifact: str, detail: str,
                 classification: str = ""):
        self.severity = severity
        self.artifact = artifact
        self.detail = detail
        self.classification = classification

    def __str__(self) -> str:
        tag = f"[{self.classification}] " if self.classification else ""
        return f"{self.severity:8s} {self.artifact}: {tag}{self.detail}"


def load_known_secrets() -> dict[str, str]:
    """This machine's real credentials, if it has any.

    Read only to prove absence. Values are never printed — a finding names
    the macro or key, never what it contained.
    """
    known: dict[str, str] = {}

    header = REPO_ROOT / "firmware" / "include" / "dev_secrets.h"
    example = REPO_ROOT / "firmware" / "include" / "dev_secrets.example.h"
    placeholders: dict[str, str] = {}
    if example.exists():
        text = example.read_text(encoding="utf-8", errors="replace")
        for macro in SECRET_MACROS:
            match = re.search(rf'^\s*#define\s+{macro}\s+"([^"]*)"', text, re.M)
            if match:
                placeholders[macro] = match.group(1)
    if header.exists():
        text = header.read_text(encoding="utf-8", errors="replace")
        for macro in SECRET_MACROS:
            match = re.search(rf'^\s*#define\s+{macro}\s+"([^"]*)"', text, re.M)
            if not match:
                continue
            value = match.group(1)
            # A local file still at its placeholder value is not a secret.
            if value and value != placeholders.get(macro):
                known[f"dev_secrets.h:{macro}"] = value

    env = REPO_ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, value = line.partition("=")
            key = key.strip()
            if key in SECRET_ENV_KEYS:
                known[f".env:{key}"] = value.strip().strip("'\"")

    candidates = {
        name: value for name, value in known.items()
        if len(value) >= MIN_SECRET_LENGTH
        and value.lower() not in SECRET_VALUE_DENYLIST
    }
    return _drop_values_that_are_in_the_source(candidates)


def _drop_values_that_are_in_the_source(candidates: dict[str, str]) -> dict[str, str]:
    """Remove candidates that already appear in the tracked source tree.

    A dev_secrets.h holds credentials AND identifiers side by side. The MQTT
    *username*, for instance, is part of the MQTT contract: it is written down
    in hub/nodegarden/init/, in docs/MQTT_CONTRACT.md, and it is supposed to
    be. Searching release artifacts for it flags the Hub's own source code as
    a credential leak — noise that teaches everyone to ignore this scanner,
    which is the one outcome worse than not having it.

    The rule is structural rather than a hand-maintained list of which macros
    "count": a value the project has published in its own repository is not a
    secret this release could leak. Anything genuinely secret is absent from
    the tree, so it survives this filter and is searched for.

    Excluded candidates are NAMED, never silently dropped — if a value that
    should have been secret turns up in tracked source, that is itself worth
    knowing about, and it is a different problem from a leaky release.
    """
    kept: dict[str, str] = {}
    for name, value in candidates.items():
        try:
            found = subprocess.run(
                ["git", "-C", str(REPO_ROOT), "grep", "-l", "--fixed-strings",
                 "--", value, "HEAD"],
                capture_output=True, text=True)
        except FileNotFoundError:
            # No git here — the Appliance builder's workshop container has
            # none. The filter can only ever REMOVE candidates, so failing to
            # run it keeps every candidate and searches for more, not fewer.
            # Erring toward noise is the right way for this one to break.
            print(f"  {name}: git unavailable, so it cannot be checked against "
                  "the tracked source; searched for anyway")
            kept[name] = value
            continue
        if found.returncode == 0 and found.stdout.strip():
            where = found.stdout.split()[0].split(":", 1)[-1]
            print(f"  {name}: already in the tracked source ({where}); it is a "
                  "project identifier, not a secret — not searched for")
            continue
        kept[name] = value
    return kept


def scan_bytes(name: str, payload: bytes, known: dict[str, str],
               *, source_path: str = "", is_source_archive: bool = False,
               is_evidence: bool = False,
               findings: list[Finding] | None = None) -> list[Finding]:
    found = findings if findings is not None else []

    for label, value in known.items():
        if value.encode("utf-8") in payload:
            found.append(Finding(
                "CRITICAL", name,
                f"contains the local development value of {label}"))

    patterns = list(HOST_PATH_PATTERNS)
    if is_evidence:
        # Generated evidence is NodeGarden's own output end to end, so the
        # generic patterns and this machine's real build roots both apply.
        # None of the source-archive exemptions do: generated evidence is
        # never tracked documentation and never the scanner's own source.
        patterns += EVIDENCE_HOST_PATH_PATTERNS
        patterns += [re.escape(root) for root in local_build_roots()]

    # A home directory can match both the generic rule and this host's HOME.
    # Report each matched path only once.
    seen: set[bytes] = set()
    for pattern in patterns:
        for match in sorted(set(re.findall(pattern, payload)) - seen):
            seen.add(match)
            text = match.decode("utf-8", "replace")
            if is_source_archive and source_path.startswith(HISTORICAL_SOURCE_PREFIXES):
                classification = "HISTORICAL SOURCE EVIDENCE"
                severity = "NOTE"
            elif is_source_archive and (source_path, match) in SOURCE_HOME_FIXTURES:
                classification = "SYNTHETIC SOURCE FIXTURE"
                severity = "NOTE"
            elif is_source_archive and source_path in SCANNER_OWN_SOURCE:
                classification = "SCANNER PATTERN DEFINITION"
                severity = "NOTE"
            else:
                classification = "ACTIVE BUILD LEAK"
                severity = "FAIL"
            where = f"{name}::{source_path}" if source_path else name
            found.append(Finding(severity, where, f"developer path {text}",
                                 classification))
    return found


def scan_archive(path: Path, known: dict[str, str], *,
                 is_source_archive: bool) -> list[Finding]:
    import tarfile

    findings: list[Finding] = []
    with tarfile.open(path) as archive:
        for member in archive.getmembers():
            # Strip the single top-level prefix directory so the patterns
            # read against repository-relative paths.
            relative = member.name.split("/", 1)[1] if "/" in member.name else ""
            if not relative:
                continue

            base = relative.rsplit("/", 1)[-1]
            if base not in PROHIBITED_PATH_ALLOW:
                for pattern, description in PROHIBITED_PATH_PATTERNS:
                    if pattern.search(relative):
                        findings.append(Finding(
                            "CRITICAL", path.name,
                            f"contains a {description}: {relative}"))
                        break

            if not member.isfile():
                continue
            handle = archive.extractfile(member)
            if handle is None:
                continue
            payload = handle.read()
            scan_bytes(path.name, payload, known, source_path=relative,
                       is_source_archive=is_source_archive, findings=findings)
    return findings


def scan_file(path: Path, known: dict[str, str]) -> list[Finding]:
    return scan_bytes(str(path), path.read_bytes(), known)


def scan_evidence(path: Path, known: dict[str, str]) -> list[Finding]:
    """A NodeGarden-generated metadata/evidence sidecar, held to the strict rule.

    These are the files that travel with an artifact to say what it is — the
    `*.build.json` written beside an Appliance image, and anything later
    joining it. They are meant to be read by somebody who did not run the
    build, which is precisely why they must not describe the machine that
    did.
    """
    return scan_bytes(str(path), path.read_bytes(), known, is_evidence=True)


def scan_image(ref: str, known: dict[str, str]) -> list[Finding]:
    """Scan an image's NodeGarden-owned content and its metadata.

    Deliberately not the whole root filesystem. A Debian or Alpine base
    carries tens of thousands of upstream files whose strings say nothing
    about this release, and scanning them produces noise, not assurance. What
    is scanned is what NodeGarden put there — /app in the Hub, the served web
    root in the frontend — plus the image config, where an accidentally baked
    build argument would show up.
    """
    findings: list[Finding] = []

    try:
        config = subprocess.run(
            ["docker", "image", "inspect", ref], check=True,
            capture_output=True, text=True).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return [Finding("SKIP", ref, "image not available locally; not scanned")]

    scan_bytes(f"{ref} (image config)", config.encode(), known, findings=findings)

    owned = "/app" if "/hub:" in ref else "/usr/share/nginx/html"
    listing = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "", ref,
         "find", owned, "-type", "f"],
        capture_output=True, text=True)
    if listing.returncode != 0:
        findings.append(Finding("SKIP", ref, f"could not list {owned}"))
        return findings

    for line in listing.stdout.splitlines():
        relative = line.lstrip("/")
        for pattern, description in PROHIBITED_PATH_PATTERNS:
            if pattern.search(relative) and relative.rsplit("/", 1)[-1] \
                    not in PROHIBITED_PATH_ALLOW:
                findings.append(Finding(
                    "CRITICAL", ref, f"contains a {description}: {line}"))
                break

    # The Hub's own Python and the firmware seed are where a leaked value
    # would actually land, so those bytes are read.
    payload = subprocess.run(
        ["docker", "run", "--rm", "--entrypoint", "", ref,
         "sh", "-c", f"find {owned} -type f -exec cat {{}} +"],
        capture_output=True)
    if payload.returncode == 0:
        scan_bytes(f"{ref} ({owned})", payload.stdout, known, findings=findings)

    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--source-archive", type=Path)
    parser.add_argument("--release-json", type=Path)
    parser.add_argument("--firmware", type=Path)
    parser.add_argument("--evidence", action="append", default=[], type=Path,
                        help="a NodeGarden-generated evidence sidecar "
                             "(e.g. an Appliance image's *.build.json); "
                             "scanned under the strict no-host-path rule")
    parser.add_argument("--image", action="append", default=[])
    parser.add_argument("--json", type=Path, help="also write findings here")
    args = parser.parse_args()

    known = load_known_secrets()
    print(f"Known-value search: {len(known)} local secret value(s) available "
          "to prove absent"
          + ("" if known else " — none on this machine, so that half of the "
                              "scan proves nothing here"))

    findings: list[Finding] = []
    scanned: list[str] = []

    if args.bundle and args.bundle.exists():
        findings += scan_archive(args.bundle, known, is_source_archive=False)
        scanned.append(str(args.bundle))
    if args.source_archive and args.source_archive.exists():
        findings += scan_archive(args.source_archive, known, is_source_archive=True)
        scanned.append(str(args.source_archive))
    for path in (args.release_json, args.firmware):
        if path and path.exists():
            findings += scan_file(path, known)
            scanned.append(str(path))
    for path in args.evidence:
        if path.exists():
            findings += scan_evidence(path, known)
            scanned.append(f"{path} (evidence)")
    for ref in args.image:
        findings += scan_image(ref, known)
        scanned.append(ref)

    print(f"Scanned {len(scanned)} artifact(s):")
    for item in scanned:
        print(f"  {item}")

    if args.json:
        args.json.write_text(json.dumps(
            [{"severity": f.severity, "artifact": f.artifact,
              "classification": f.classification, "detail": f.detail}
             for f in findings], indent=2) + "\n")

    blocking = [f for f in findings if f.severity in ("CRITICAL", "FAIL")]
    notes = [f for f in findings if f.severity not in ("CRITICAL", "FAIL")]

    if notes:
        print(f"\n{len(notes)} note(s), not blocking:")
        for finding in notes:
            print(f"  {finding}")

    if blocking:
        print(f"\n✗ {len(blocking)} blocking finding(s):", file=sys.stderr)
        for finding in blocking:
            print(f"  {finding}", file=sys.stderr)
        return 1

    print("\n✓ No prohibited material found in the scanned artifacts.")
    print("  This is the result of the three checks above, not a general "
          "proof that no secret exists anywhere.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
