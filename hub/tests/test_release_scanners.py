"""The two scanners that stand between a build and a stranger's machine.

THE ARTIFACT SCAN
-----------------
scripts/release/scan-artifacts.py does three narrow things — known-value
search, prohibited paths, developer identity — and claims nothing beyond
them. These tests hold it to both halves of that: it must catch what it says
it catches, and it must not be quietly weakened into a scanner that passes
everything.

The known-value half is the one that matters most, because it is the check
that would have caught this project's real credential incident: a developer's
WiFi and MQTT passwords compiled into a distributed firmware. So it is tested
with a planted secret, not with a hopeful regex.

THE DCO SCRIPT
--------------
scripts/ci/check-dco.sh enforces the project's sign-off policy. The tests
pin what it accepts as much as what it rejects: NodeGarden has no CLA and
does not require a legal name, so a stable pseudonym must pass. A check that
quietly demanded more than the DCO would be a policy change smuggled in as a
script.
"""

from __future__ import annotations

import importlib.util
import subprocess
import json
import tarfile
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCANNER = REPO_ROOT / "scripts" / "release" / "scan-artifacts.py"
DCO_SCRIPT = REPO_ROOT / "scripts" / "ci" / "check-dco.sh"


def _load_scanner():
    spec = importlib.util.spec_from_file_location("ng_scanner", SCANNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scanner = _load_scanner()


def _tarball(path: Path, files: dict[str, bytes], prefix: str = "pkg-1.0") -> Path:
    with tarfile.open(path, "w:gz") as archive:
        for name, payload in files.items():
            member = tarfile.TarInfo(f"{prefix}/{name}")
            member.size = len(payload)
            archive.addfile(member, __import__("io").BytesIO(payload))
    return path


# ── Known secret values ────────────────────────────────────────

def test_a_planted_secret_is_found(tmp_path):
    """The incident, reproduced: a real credential inside a release artifact."""
    secret = "hunter2-real-wifi-password"
    archive = _tarball(tmp_path / "bundle.tar.gz",
                       {"install.sh": f"WIFI={secret}\n".encode()})
    findings = scanner.scan_archive(
        archive, {"dev_secrets.h:DEV_WIFI_PASSWORD": secret},
        is_source_archive=False)
    assert any(f.severity == "CRITICAL" for f in findings)
    assert any("DEV_WIFI_PASSWORD" in f.detail for f in findings)


def test_a_finding_never_prints_the_secret_itself(tmp_path):
    """A scanner that echoes the credential into a build log has moved the
    leak, not stopped it."""
    secret = "hunter2-real-wifi-password"
    archive = _tarball(tmp_path / "bundle.tar.gz",
                       {"install.sh": f"WIFI={secret}\n".encode()})
    findings = scanner.scan_archive(
        archive, {"dev_secrets.h:DEV_WIFI_PASSWORD": secret},
        is_source_archive=False)
    for finding in findings:
        assert secret not in str(finding)


def test_placeholder_values_are_not_treated_as_secrets():
    """The example credentials ship on purpose. Flagging them would train
    everybody to ignore this scanner."""
    known = scanner.load_known_secrets()
    for value in known.values():
        assert value.lower() not in scanner.SECRET_VALUE_DENYLIST
        assert len(value) >= scanner.MIN_SECRET_LENGTH


def test_values_published_in_the_source_are_not_treated_as_secrets():
    """A dev_secrets.h holds credentials and identifiers side by side.

    The MQTT *username* is part of the MQTT contract — it is written down in
    hub/nodegarden/init/ and in docs/MQTT_CONTRACT.md on purpose. Searching
    release artifacts for it flags the Hub's own source as a credential leak,
    which is noise that teaches everyone to ignore the scanner.

    The rule is structural rather than a list of which macros "count": a
    value the project publishes in its own repository is not a secret this
    release could leak.
    """
    published = (REPO_ROOT / "VERSION").read_text().strip()
    # Generated, never written down. The filter asks `git grep HEAD` whether a
    # value is in the tracked source, and THIS FILE is tracked source — so a
    # literal absent-value fixture stops being absent the moment the test is
    # committed, and the test would then assert against its own text rather
    # than against the filter. It has to be a value no commit can contain.
    absent = f"fixture-absent-{uuid.uuid4()}"
    kept = scanner._drop_values_that_are_in_the_source(
        {"fixture:PUBLISHED": published,
         "fixture:SECRET": absent})
    assert "fixture:PUBLISHED" not in kept, \
        "a value already in the tracked source was searched for as a secret"
    assert "fixture:SECRET" in kept, \
        "a genuinely absent value must still be searched for"


def test_excluded_values_are_named_rather_than_silently_dropped(capsys):
    """If something that should have been secret is in the source tree, that
    is worth knowing — it is a different problem, not a non-problem."""
    published = (REPO_ROOT / "VERSION").read_text().strip()
    scanner._drop_values_that_are_in_the_source({"fixture:PUBLISHED": published})
    out = capsys.readouterr().out
    assert "fixture:PUBLISHED" in out
    assert "not searched for" in out
    assert published not in out, "the excluded value itself must not be printed"


# ── Prohibited paths ───────────────────────────────────────────

@pytest.mark.parametrize("path", [
    ".env", "config/mosquitto/password_file", "data/nodegarden.db",
    "certs/server.key", "secrets/token", "firmware/include/dev_secrets.h",
    ".git/config", "frontend/node_modules/react/index.js",
])
def test_prohibited_paths_are_refused(tmp_path, path):
    archive = _tarball(tmp_path / f"a{abs(hash(path))}.tar.gz", {path: b"x"})
    findings = scanner.scan_archive(archive, {}, is_source_archive=False)
    assert any(f.severity == "CRITICAL" for f in findings), \
        f"{path} was allowed into a release artifact"


def test_env_example_is_allowed(tmp_path):
    """It documents the knobs and holds no values; the bundle ships it."""
    archive = _tarball(tmp_path / "ok.tar.gz", {".env.example": b"HTTP_PORT=80\n"})
    findings = scanner.scan_archive(archive, {}, is_source_archive=False)
    assert not [f for f in findings if f.severity == "CRITICAL"]


# ── Developer identity, and its classification ─────────────────

@pytest.mark.parametrize("account", ["runner", "pi.user", "node-builder", "ng_test"])
def test_home_paths_do_not_require_a_known_name_or_project_directory(account):
    findings = scanner.scan_bytes("bundle", f"/home/{account}/build".encode(), {})
    assert [f.severity for f in findings] == ["FAIL"]


def test_synthetic_home_exemption_is_limited_to_each_source_fixture():
    for path, home in scanner.SOURCE_HOME_FIXTURES:
        findings = scanner.scan_bytes("src", home, {}, source_path=path, is_source_archive=True)
        assert [f.severity for f in findings] == ["NOTE"]
        for source, payload in [(False, home), (True, home + b"-builder")]:
            findings = scanner.scan_bytes("pkg", payload, {}, source_path=path,
                                          is_source_archive=source)
            assert [f.severity for f in findings] == ["FAIL"]


def test_a_developer_path_in_a_built_artifact_is_an_active_leak(tmp_path):
    archive = _tarball(tmp_path / "bundle.tar.gz",
                       {"install.sh": b"# built in /home/test-builder/Desktop/nodegarden\n"})
    findings = scanner.scan_archive(archive, {}, is_source_archive=False)
    leaks = [f for f in findings if f.classification == "ACTIVE BUILD LEAK"]
    assert leaks
    assert all(f.severity == "FAIL" for f in leaks)


def test_a_developer_path_in_tracked_documentation_is_evidence_not_a_leak(tmp_path):
    """The project's evidence documents deliberately record what happened.
    Rewriting history to make grep quiet would destroy the record, so these
    are reported and do not fail a release."""
    archive = _tarball(tmp_path / "source.tar.gz",
                       {"docs/evidence/hub/PROBE.md":
                        b"observed at /home/test-builder/Desktop/nodegarden\n"})
    findings = scanner.scan_archive(archive, {}, is_source_archive=True)
    assert findings
    assert all(f.classification == "HISTORICAL SOURCE EVIDENCE" for f in findings)
    assert not [f for f in findings if f.severity in ("CRITICAL", "FAIL")]


def test_a_developer_path_in_source_code_is_still_a_leak(tmp_path):
    """The documentation exemption is for documentation. Code that hardcodes
    a developer's home directory is a defect wherever it lives."""
    archive = _tarball(tmp_path / "source.tar.gz",
                       {"hub/nodegarden/config.py":
                        b'DEFAULT = "/home/test-builder/Desktop/nodegarden"\n'})
    findings = scanner.scan_archive(archive, {}, is_source_archive=True)
    assert [f for f in findings if f.classification == "ACTIVE BUILD LEAK"]


def test_the_scanners_own_patterns_are_not_a_leak(tmp_path):
    """The detector defines the paths it hunts for, and this file plants them
    to prove it fires. Once both are tracked they enter the source archive,
    where the scanner matched its own definitions and failed the release.

    Such a string is in every checkout on every machine, so it names nobody's
    build machine. Reported, so the exemption stays visible; not fatal.
    """
    for own in scanner.SCANNER_OWN_SOURCE:
        archive = _tarball(tmp_path / f"src{abs(hash(own))}.tar.gz",
                           {own: b'rb"/home/test-builder\\b",\n'})
        findings = scanner.scan_archive(archive, {}, is_source_archive=True)
        assert findings, f"{own} should still be reported"
        assert all(f.classification == "SCANNER PATTERN DEFINITION"
                   for f in findings), own
        assert not [f for f in findings if f.severity in ("CRITICAL", "FAIL")], own


def test_the_scanner_exemption_does_not_cover_neighbouring_files(tmp_path):
    """The narrowness IS the property. Exempting scripts/ or tests/ wholesale
    would hide a real hardcoded home directory in an unrelated script, which
    is the exact defect this scanner exists to catch."""
    for neighbour in ("scripts/release/build-bundle.sh",
                      "scripts/release/lib.sh",
                      "hub/tests/test_release_bundle.py",
                      "hub/nodegarden/main.py"):
        archive = _tarball(tmp_path / f"n{abs(hash(neighbour))}.tar.gz",
                           {neighbour: b'HOME = "/home/test-builder/Desktop/nodegarden"\n'})
        findings = scanner.scan_archive(archive, {}, is_source_archive=True)
        assert [f for f in findings if f.classification == "ACTIVE BUILD LEAK"], \
            f"a developer path in {neighbour} must still fail the release"


def test_the_scanner_exemption_never_applies_to_a_built_artifact(tmp_path):
    """A file NAMED like the scanner, inside the bundle or an image, is not
    the scanner — it is a built artifact carrying a developer path."""
    for own in scanner.SCANNER_OWN_SOURCE:
        archive = _tarball(tmp_path / f"b{abs(hash(own))}.tar.gz",
                           {own: b'rb"/home/test-builder\\b",\n'})
        findings = scanner.scan_archive(archive, {}, is_source_archive=False)
        assert [f for f in findings if f.classification == "ACTIVE BUILD LEAK"], \
            f"{own} in a built artifact must still fail"


# ── Generated evidence sidecars ────────────────────────────────
#
# A NodeGarden-generated evidence file is held to a stricter rule than the
# artifacts above, and the tests here are what keep the two apart. The rule:
#
#     BUILD EVIDENCE MUST IDENTIFY CONTENT,
#     NOT THE BUILD HOST'S FILESYSTEM LAYOUT.
#
# It can be stricter because of what such a file is — small, and generated by
# this project from end to end. A /home/<anyone>/ pattern would be far too
# broad for a source archive or a container image, where /home/node and
# /home/pi are ordinary upstream content. Inside a file every byte of which
# NodeGarden wrote, it has no innocent reading.

def _sidecar(tmp_path: Path, payload: dict, name: str = "d3.3.build.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(payload, indent=2))
    return path


CLEAN_EVIDENCE = {
    "stage": "D3.3",
    "target": "rpi4-arm64",
    "source": {"head": "0" * 40, "short": "0123456", "dirty": True,
               "version_file": "0.1.0-alpha.2"},
    "payload": {
        "embedded": "yes",
        "root": "/usr/lib/nodegarden-appliance/payload",
        "candidate_id": "d3.3-0123456-dirty",
        "sums_sha256": "e1" * 32,
        "installer_sha256": "ae" * 32,
    },
    "arm64": {"interpreter": "/usr/bin/qemu-aarch64"},
}


def test_corrected_evidence_passes(tmp_path):
    """The shape D3.3 actually writes: content identity, in-image paths, and
    nothing about the machine that produced it."""
    assert scanner.scan_evidence(_sidecar(tmp_path, CLEAN_EVIDENCE), {}) == []


@pytest.mark.parametrize("leak", [
    "/home/exampledeveloper/project/payload",
    "/home/test-builder/.cache/nodegarden/appliance/payload",
    "/home/node/nodegarden/payload",
    "/home/runner/work/nodegarden/payload",
    "/Users/exampledeveloper/nodegarden/payload",
    "/root/build/nodegarden/payload",
    "/tmp/build-4213/payload",
    "/var/tmp/nodegarden-build/payload",
])
def test_a_developer_path_in_generated_evidence_fails(tmp_path, leak):
    """Generated evidence must not contain even an image account's home."""
    leaking = json.loads(json.dumps(CLEAN_EVIDENCE))
    leaking["payload"]["source"] = leak
    findings = scanner.scan_evidence(_sidecar(tmp_path, leaking), {})
    assert findings, f"a sidecar naming {leak} must be a finding"
    assert all(f.classification == "ACTIVE BUILD LEAK" for f in findings)
    assert all(f.severity == "FAIL" for f in findings)


def test_this_machines_build_roots_are_refused_wherever_they_live(tmp_path, monkeypatch):
    """A. B. C. — the cache, the workspace and HOME, resolved at scan time.

    A build root does not have to look like a home directory. HOME pointed at
    scratch space, a CI checkout under /builds, a cache relocated with
    NODEGARDEN_APPLIANCE_DIR: the patterns cannot know those by shape, so the
    scanner reads the ones the builder actually uses out of the environment.
    """
    # Deliberately under NONE of /home, /Users, /root or /tmp, so the generic
    # patterns cannot catch these and only the environment lookup can. The
    # directories need not exist: what is scanned is the sidecar's bytes.
    fake_home = "/srv/buildbot"
    fake_cache = "/builds/ci/nodegarden-appliance"
    monkeypatch.setenv("HOME", fake_home)
    monkeypatch.setenv("NODEGARDEN_APPLIANCE_DIR", fake_cache)

    for leak in (fake_home, fake_cache, f"{fake_cache}/payload",
                 f"{fake_home}/.cache/nodegarden", str(REPO_ROOT)):
        leaking = json.loads(json.dumps(CLEAN_EVIDENCE))
        leaking["payload"]["source"] = leak
        findings = scanner.scan_evidence(
            _sidecar(tmp_path, leaking, f"e{abs(hash(leak))}.build.json"), {})
        assert findings, f"a sidecar naming this machine's {leak} must be a finding"
        assert all(f.severity == "FAIL" for f in findings)

    # And the same paths are NOT findings for a build that did not use them:
    # the check follows the environment, it is not a hardcoded list.
    monkeypatch.setenv("HOME", "/srv/someone-else")
    monkeypatch.delenv("NODEGARDEN_APPLIANCE_DIR")
    unrelated = json.loads(json.dumps(CLEAN_EVIDENCE))
    unrelated["payload"]["source"] = fake_cache
    assert scanner.scan_evidence(
        _sidecar(tmp_path, unrelated, "other.build.json"), {}) == []


def test_in_image_paths_are_not_a_leak(tmp_path):
    """The distinction the strict rule turns on. An absolute path describing
    the ARTIFACT is evidence doing its job; one describing the BUILDER is the
    defect. Confusing the two would make the check unusable, because an
    appliance sidecar is largely a description of a filesystem."""
    document = json.loads(json.dumps(CLEAN_EVIDENCE))
    document["payload"]["root"] = "/usr/lib/nodegarden-appliance/payload"
    document["boot"] = {"firmware": "/boot/firmware/start4.elf"}
    document["expansion"] = {"unit": "/etc/systemd/system/rpi-resize.service"}
    document["docker"] = {"store": "/var/lib/docker"}
    assert scanner.scan_evidence(_sidecar(tmp_path, document), {}) == []


@pytest.mark.parametrize("account", ["node", "ng", "pi"])
def test_the_strict_rule_applies_only_to_evidence(tmp_path, account):
    """Narrowness, the D2 principle, restated for the new patterns. A
    /home/node in a container image is upstream content and must not become a
    release-blocking finding just because the evidence rule exists."""
    upstream = f"WORKDIR /home/{account}/app\n".encode()
    assert scanner.scan_bytes("evidence", upstream, {}, is_evidence=True)[0].severity == "FAIL"
    assert scanner.scan_bytes("hub:X (image config)", upstream, {}) == []
    assert scanner.scan_bytes("bundle.tar.gz", upstream, {},
                              source_path="node_modules/x/package.json") == []


def test_the_evidence_patterns_do_not_flag_the_scanners_own_source(tmp_path):
    """The lesson this repository already learned once. The scanner defines
    the paths it hunts for and this file plants them; both are tracked, so
    both enter the source archive. The strict patterns must not reach into
    that archive and call the definitions a leak."""
    for own in scanner.SCANNER_OWN_SOURCE:
        archive = _tarball(tmp_path / f"ev{abs(hash(own))}.tar.gz",
                           {own: b'rb"/home/[A-Za-z0-9._-]+",\n'})
        findings = scanner.scan_archive(archive, {}, is_source_archive=True)
        assert not [f for f in findings if f.severity in ("CRITICAL", "FAIL")], \
            f"{own} must not fail a release for defining a pattern"


def test_one_path_produces_one_finding(tmp_path, monkeypatch):
    """Overlapping evidence, generic and local home rules yield one finding."""
    monkeypatch.setenv("HOME", "/home/test-builder")
    leaking = json.loads(json.dumps(CLEAN_EVIDENCE))
    leaking["payload"]["source"] = "/home/test-builder"
    findings = scanner.scan_evidence(_sidecar(tmp_path, leaking), {})
    assert len(findings) == 1, [str(f) for f in findings]


def test_a_clean_artifact_produces_no_findings(tmp_path):
    archive = _tarball(tmp_path / "clean.tar.gz", {
        "install.sh": b"#!/usr/bin/env bash\necho hello\n",
        "VERSION": b"0.1.0-alpha.1\n",
    })
    assert scanner.scan_archive(archive, {}, is_source_archive=False) == []


# ── The real release firmware ──────────────────────────────────

def test_the_shipped_firmware_carries_no_developer_home_path():
    """The ESP32 seed the Hub image ships is a binary a stranger receives.

    Toolchain __FILE__ strings are unavoidable in an Arduino build; a
    toolchain path that names somebody's home directory is not. The build
    remaps them (firmware/scripts/build_meta.py), and this is what proves
    the remap is still in effect.
    """
    binary = REPO_ROOT / "hub" / "firmware_targets" / "esp32" / "release" / "firmware.bin"
    findings = scanner.scan_file(binary, {})
    leaks = [f for f in findings if f.classification == "ACTIVE BUILD LEAK"]
    assert not leaks, (
        "The released firmware seed names the machine that built it:\n  "
        + "\n  ".join(sorted({f.detail for f in leaks}))
        + "\n\nThis seed predates the -ffile-prefix-map remap, or the remap "
          "regressed. Re-stamp it from a CLEAN tree — the exporter refuses a "
          "dirty one, and rightly so:\n"
          "    cd firmware && pio run -e esp32-node-release\n"
          "then commit the regenerated hub/firmware_targets/esp32/ bundle."
    )


# ── DCO ────────────────────────────────────────────────────────

@pytest.fixture
def repo(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email",
                    "test@example.org"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name",
                    "Test"], check=True)
    return tmp_path


def _commit(repo: Path, message: str) -> None:
    (repo / "file").write_text(message)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", message],
                   check=True)


def _check(repo: Path, *args: str):
    return subprocess.run(["bash", str(DCO_SCRIPT), *args],
                          cwd=repo, capture_output=True, text=True)


def test_a_signed_off_commit_passes(repo):
    _commit(repo, "feat: something\n\nSigned-off-by: Test Contributor <contributor@example.org>")
    assert _check(repo).returncode == 0


def test_an_unsigned_commit_fails(repo):
    _commit(repo, "feat: something")
    result = _check(repo)
    assert result.returncode != 0
    assert "sign-off" in result.stderr


def test_a_stable_pseudonym_is_accepted(repo):
    """NodeGarden requires a stable identity, not a legal name, and has no
    CLA. A check that demanded more would be a policy change."""
    _commit(repo, "feat: something\n\nSigned-off-by: greenthumb <greenthumb@example.org>")
    assert _check(repo).returncode == 0


def test_a_signoff_without_an_address_fails(repo):
    _commit(repo, "feat: something\n\nSigned-off-by: Somebody")
    assert _check(repo).returncode != 0


def test_a_range_checks_every_commit(repo):
    _commit(repo, "chore: base\n\nSigned-off-by: Test Contributor <contributor@example.org>")
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()
    _commit(repo, "feat: good\n\nSigned-off-by: Test Contributor <contributor@example.org>")
    _commit(repo, "feat: forgot")
    result = _check(repo, base)
    assert result.returncode != 0
    assert "1 commit(s)" in result.stderr


def test_the_check_never_requires_the_signoff_to_match_the_author(repo):
    """The DCO's clause (b) exists so somebody can relay another person's
    patch. Requiring a match would break that."""
    _commit(repo, "feat: relayed\n\nSigned-off-by: Someone Else <else@example.org>")
    assert _check(repo).returncode == 0


def test_a_missing_base_ref_fails(repo):
    _commit(repo, "feat: valid\n\nSigned-off-by: Test <test@example.org>")
    assert _check(repo, "refs/heads/missing").returncode != 0


def test_this_repository_signs_off_its_own_history():
    """Check up to three available commits, including a one-commit import."""
    commits = subprocess.check_output(
        ["git", "rev-list", "--max-count=3", "--no-merges", "HEAD"],
        cwd=REPO_ROOT, text=True).splitlines()
    checked = 0
    for sha in commits:
        # At a shallow boundary Git hides parent links. Read the actual
        # header to avoid mistaking a synthetic PR merge for a root commit.
        header = subprocess.check_output(
            ["git", "cat-file", "commit", sha], cwd=REPO_ROOT).split(b"\n\n", 1)[0]
        if header.count(b"\nparent ") > 1:
            continue
        result = _check(REPO_ROOT, "", sha)
        assert result.returncode == 0, result.stdout + result.stderr
        checked += 1
    if not checked:
        pytest.skip("Only the CI merge commit is available in this checkout")
