"""The Appliance dependency lock's fail-closed contracts.

D3.6.1 moved target package installation off the public Internet: the image
builder installs an exact, frozen set of .deb objects from a local repository,
and cannot resolve anything newer. That is only worth something if every way
the frozen set could be wrong is a way the build STOPS.

So these tests are almost all negative. Each one takes the real lock, breaks
exactly one thing about it, and requires the failure. A lock that still
validated after its SHA256 was edited would be a lock in name only.

WHAT IS NOT TESTED HERE
    Actually installing the packages. That needs the pinned base image, root,
    loop devices and an ARM64 emulator, and it is a deliberate act:

        scripts/appliance/deps/prove-offline-install.sh --no-network

    These tests cover the model, the verifier and the generated repository
    metadata — the parts that decide whether that installation is allowed to
    begin.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
DEPS = APPLIANCE / "deps"
INPUTS_PY = DEPS / "inputs.py"
PGP_PY = DEPS / "pgp.py"
DEPS_LIB = DEPS / "lib.sh"
LIB = APPLIANCE / "lib.sh"
TARGET = "rpi4-arm64"
LOCK_FILE = DEPS / f"{TARGET}.inputs.json"
BASE_MANIFEST = DEPS / f"{TARGET}.base-packages.txt"
FINAL_MANIFEST = DEPS / f"{TARGET}.final-packages.txt"
DOCKER_KEY = DEPS / "keys" / "docker-linux-debian.asc"

sys.path.insert(0, str(DEPS))
import inputs  # noqa: E402
import pgp  # noqa: E402

# build-lock.py carries a hyphen, so it cannot be imported by name. It is the
# module that decides which key vouches for a repository, and that decision is
# worth testing against the real implementation rather than a copy of it.
_spec = importlib.util.spec_from_file_location("build_lock", DEPS / "build-lock.py")
build_lock = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_lock)


@pytest.fixture(scope="module")
def lock() -> dict:
    return json.loads(LOCK_FILE.read_text())


def _write(tmp_path: Path, lock: dict) -> Path:
    path = tmp_path / "broken.inputs.json"
    path.write_text(json.dumps(lock, indent=2) + "\n")
    return path


def _verify(path: Path):
    return subprocess.run(
        [sys.executable, str(INPUTS_PY), "verify", str(path)],
        text=True, capture_output=True,
    )


def _code_lines(text: str) -> list[str]:
    """Shell lines with comments dropped.

    These assertions are about what the build DOES, and a stage that explains
    in a comment why it no longer contacts download.docker.com must not fail
    the test that checks it no longer contacts download.docker.com.
    """
    return [line for line in text.splitlines() if not line.lstrip().startswith("#")]


def _bash(body: str, *, check: bool = True, timeout: int = 60):
    script = (
        f"source {shlex.quote(str(LIB))}\n"
        f"source {shlex.quote(str(DEPS_LIB))}\n"
        f"{body}"
    )
    return subprocess.run(["bash", "-c", script], text=True,
                          capture_output=True, check=check, timeout=timeout)


# ══ The lock exists and is what it claims ══════════════════════

def test_the_committed_lock_validates():
    result = _verify(LOCK_FILE)
    assert result.returncode == 0, result.stderr


def test_the_committed_lock_is_in_canonical_form():
    """A lock somebody hand-edited is a lock whose digest means nothing."""
    result = subprocess.run(
        [sys.executable, str(INPUTS_PY), "canonicalize", "--check", str(LOCK_FILE)],
        text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stderr


def test_the_lock_is_bound_to_the_pinned_base_image(lock):
    """The base-image definition and the lock must name the same bytes."""
    conf = (APPLIANCE / "base-images" / f"{TARGET}.conf").read_text()
    pinned = next(line.split("=", 1)[1].strip()
                  for line in conf.splitlines() if line.startswith("SHA256="))
    assert lock["base"]["sha256_compressed"] == pinned
    assert lock["base"]["image_file"] in conf


def test_the_committed_manifests_match_the_lock(lock):
    base = BASE_MANIFEST.read_text()
    final = FINAL_MANIFEST.read_text()
    assert inputs.manifest_hash(base) == lock["base"]["package_state_sha256"]
    assert inputs.manifest_hash(final) == lock["final_state"]["package_state_sha256"]
    assert len(base.splitlines()) == lock["base"]["package_count"]
    assert len(final.splitlines()) == lock["final_state"]["package_count"]


def test_the_manifests_are_canonically_ordered():
    for manifest in (BASE_MANIFEST, FINAL_MANIFEST):
        text = manifest.read_text()
        assert inputs.manifest_text(inputs.parse_manifest(text)) == text, manifest.name


# ══ Lock corruption fails closed ═══════════════════════════════

def test_a_tampered_digest_is_rejected(tmp_path, lock):
    broken = copy.deepcopy(lock)
    broken["digest"] = "0" * 64
    assert _verify(_write(tmp_path, broken)).returncode != 0


def test_an_edited_object_hash_invalidates_the_digest(tmp_path, lock):
    """Editing a package hash without recomputing the digest must be caught."""
    broken = copy.deepcopy(lock)
    broken["apt"]["transaction"]["objects"][0]["sha256"] = "b" * 64
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0
    assert "digest" in result.stderr


def test_an_unknown_schema_is_rejected(tmp_path, lock):
    broken = copy.deepcopy(lock)
    broken["schema"] = "nodegarden/appliance-inputs/v99"
    broken.pop("digest", None)
    assert _verify(_write(tmp_path, broken)).returncode != 0


def test_malformed_json_is_rejected(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{ this is not json")
    assert _verify(path).returncode != 0


def test_a_lock_with_no_objects_is_rejected(tmp_path, lock):
    broken = copy.deepcopy(lock)
    broken["apt"]["transaction"]["objects"] = []
    broken.pop("digest", None)
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0
    assert "freezes nothing" in result.stderr


# ══ Per-object integrity fields ════════════════════════════════

@pytest.mark.parametrize("field,value,expected", [
    ("sha256", "not-a-hash", "sha256"),
    ("sha256", "A" * 64, "sha256"),          # uppercase is not the canonical form
    ("size", -1, "size"),
    ("size", "20526048", "size"),            # a string is not an integer
    ("version", "", "version"),
    ("architecture", "amd64", "architecture"),
    ("name", "Docker-CE", "name"),
])
def test_a_malformed_object_field_is_rejected(tmp_path, lock, field, value, expected):
    broken = copy.deepcopy(lock)
    broken["apt"]["transaction"]["objects"][0][field] = value
    broken.pop("digest", None)
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0
    assert expected in result.stderr


def test_a_missing_object_field_is_rejected(tmp_path, lock):
    for field in inputs.REQUIRED_OBJECT_FIELDS:
        broken = copy.deepcopy(lock)
        del broken["apt"]["transaction"]["objects"][0][field]
        broken.pop("digest", None)
        result = _verify(_write(tmp_path, broken))
        assert result.returncode != 0, f"{field} may be omitted"


def test_two_versions_of_one_package_are_rejected(tmp_path, lock):
    """A transaction installs one version of a package, not two."""
    broken = copy.deepcopy(lock)
    dup = copy.deepcopy(broken["apt"]["transaction"]["objects"][0])
    dup["version"] = "9.9.9"
    dup["sha256"] = "c" * 64
    broken["apt"]["transaction"]["objects"].append(dup)
    broken.pop("digest", None)
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0
    assert "twice" in result.stderr


def test_an_object_from_an_undeclared_repository_is_rejected(tmp_path, lock):
    broken = copy.deepcopy(lock)
    broken["apt"]["transaction"]["objects"][0]["repository"] = "some-other-mirror"
    broken.pop("digest", None)
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0
    assert "not declared" in result.stderr


# ══ Transaction closure ════════════════════════════════════════

def test_an_unexpected_extra_dependency_is_rejected(tmp_path, lock):
    """An object nothing installs is an object nobody reviewed."""
    broken = copy.deepcopy(lock)
    stray = copy.deepcopy(broken["apt"]["transaction"]["objects"][0])
    stray.update(name="telnetd", version="1.0", sha256="d" * 64,
                 filename="telnetd_1.0_arm64.deb")
    broken["apt"]["transaction"]["objects"].append(stray)
    broken.pop("digest", None)
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0
    assert "not installed or upgraded" in result.stderr


def test_an_expected_install_with_no_frozen_object_is_rejected(tmp_path, lock):
    """An install with nothing to install from is a build that reaches out."""
    broken = copy.deepcopy(lock)
    broken["apt"]["transaction"]["expected"]["install"].append(
        {"name": "ripgrep", "architecture": "arm64", "version": "14.1.0-1"})
    broken.pop("digest", None)
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0
    assert "no frozen object" in result.stderr


def test_an_expectation_version_mismatch_is_rejected(tmp_path, lock):
    broken = copy.deepcopy(lock)
    broken["apt"]["transaction"]["expected"]["install"][0]["version"] = "0.0.0"
    broken.pop("digest", None)
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0
    assert "frozen object is" in result.stderr


def test_a_requested_package_must_be_frozen_or_already_in_the_base(tmp_path, lock):
    broken = copy.deepcopy(lock)
    broken["apt"]["transaction"]["requests"][0]["packages"].append("nmap")
    broken.pop("digest", None)
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0
    assert "nmap" in result.stderr


def test_the_recorded_requests_match_the_builders_own_request_list(lock):
    """The lock and stages.sh must ask for the same packages.

    They are written in two places — the lock records what was resolved, and
    deps/lib.sh records what the build asks for. Two places is acceptable
    only while something checks they agree.
    """
    out = _bash(
        'deps_request_stages\n'
        'for s in "${DEPS_REQUEST_ORDER[@]}"; do '
        '  echo "${s}:${DEPS_REQUEST_PACKAGES[$s]}"; done'
    ).stdout
    declared = {}
    for line in out.strip().splitlines():
        stage, _, names = line.partition(":")
        declared[stage] = sorted(names.split())
    recorded = {r["stage"]: sorted(r["packages"])
                for r in lock["apt"]["transaction"]["requests"]}
    assert declared == recorded


def test_the_removal_is_recorded_and_not_also_frozen(lock):
    """chrony displaces systemd-timesyncd; that has to be stated, not implied."""
    removed = {p["name"] for p in lock["apt"]["transaction"]["expected"]["remove"]}
    assert "systemd-timesyncd" in removed
    frozen = {o["name"] for o in lock["apt"]["transaction"]["objects"]}
    assert not (removed & frozen)


def test_packages_already_in_the_base_are_not_downloaded_again(lock):
    """The base pin already fixes 632 packages; re-freezing them is waste."""
    satisfied = set(lock["apt"]["transaction"]["satisfied_by_base"])
    assert satisfied, "the request list should contain something the base provides"
    frozen = {o["name"] for o in lock["apt"]["transaction"]["objects"]}
    assert not (satisfied & frozen)
    base = {e["name"] for e in inputs.parse_manifest(BASE_MANIFEST.read_text())}
    assert satisfied <= base


# ══ Repository trust ═══════════════════════════════════════════

def test_every_repository_is_signed_by_a_declared_key(tmp_path, lock):
    key_ids = {k["id"] for k in lock["apt"]["keys"]}
    for repo in lock["apt"]["repositories"]:
        assert repo["signed_by"] in key_ids, repo["id"]


def test_a_repository_signed_by_an_undeclared_key_is_rejected(tmp_path, lock):
    broken = copy.deepcopy(lock)
    broken["apt"]["repositories"][0]["signed_by"] = "some-key-nobody-declared"
    broken.pop("digest", None)
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0
    assert "not a declared key" in result.stderr


def test_a_malformed_release_hash_is_rejected(tmp_path, lock):
    broken = copy.deepcopy(lock)
    broken["apt"]["repositories"][0]["release_sha256"] = "nope"
    broken.pop("digest", None)
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0
    assert "release_sha256" in result.stderr


def test_the_docker_key_is_frozen_in_the_repository_not_fetched(lock):
    """D3.5 fetched this key live inside the image on every build."""
    assert DOCKER_KEY.is_file()
    key = next(k for k in lock["apt"]["keys"] if k["id"] == "docker-release-ce-deb")
    assert key["source"] == "reviewed-in-repository"
    assert hashlib.sha256(DOCKER_KEY.read_bytes()).hexdigest() == key["sha256"]


def test_the_docker_key_matches_its_reviewed_fingerprint(lock):
    declared = _bash(
        'echo "${DEPS_DOCKER_KEY_FINGERPRINT}|${DEPS_DOCKER_KEY_SHA256}"'
    ).stdout.strip()
    fingerprint, sha = declared.split("|")
    assert pgp.primary_fingerprint(DOCKER_KEY) == fingerprint
    assert hashlib.sha256(DOCKER_KEY.read_bytes()).hexdigest() == sha
    key = next(k for k in lock["apt"]["keys"] if k["id"] == "docker-release-ce-deb")
    assert key["fingerprint"] == fingerprint


def test_a_signing_key_mismatch_is_rejected_by_the_acquisition_constants(tmp_path):
    """Editing the key without reviewing it must not be a silent success."""
    forged = tmp_path / "forged.asc"
    forged.write_bytes(DOCKER_KEY.read_bytes() + b"\n")
    declared_sha = _bash('echo "${DEPS_DOCKER_KEY_SHA256}"').stdout.strip()
    assert hashlib.sha256(forged.read_bytes()).hexdigest() != declared_sha


def test_the_repository_holds_no_private_key_material():
    for key in (DEPS / "keys").iterdir():
        body = key.read_text()
        assert "PRIVATE KEY" not in body, key.name
        assert body.lstrip().startswith("-----BEGIN PGP PUBLIC KEY BLOCK-----"), key.name


def test_the_base_image_keyrings_are_not_acquired(lock):
    """Debian's and Raspberry Pi's keyrings ship inside the pinned base.

    Fetching them would replace a trust root the base pin already fixes with
    one a build downloaded.
    """
    for key_id in ("debian-archive-keyring", "raspberrypi-archive-keyring"):
        key = next(k for k in lock["apt"]["keys"] if k["id"] == key_id)
        assert key["source"] == "pinned-base-image"
        assert len(key["fingerprints"]) >= 1


def test_no_lock_field_carries_a_local_path_or_credential(lock):
    """A lock records what bytes ARE, never where somebody kept them."""
    blob = json.dumps(lock)
    for leak in ("/home/", "/Users/", "/root/", "NODEGARDEN_APPLIANCE_DIR",
                 "password", "token", "Authorization"):
        assert leak not in blob, leak


# ══ Object store verification ══════════════════════════════════
# The build re-hashes every object before trusting it. These drive that
# verifier directly against a synthetic store, so they need no real .debs.

def _store_from(lock: dict, tmp_path: Path, mutate=None) -> Path:
    store = tmp_path / "objects"
    for obj in lock["apt"]["transaction"]["objects"]:
        body = b"\0" * obj["size"]
        digest = obj["sha256"]
        if mutate:
            body, digest = mutate(obj, body, digest)
            if body is None:
                continue
        d = store / "sha256" / digest[:2]
        d.mkdir(parents=True, exist_ok=True)
        (d / digest).write_bytes(body)
    return store


def _fake_lock(lock: dict, tmp_path: Path) -> dict:
    """A lock whose object hashes describe the synthetic bodies above."""
    faked = copy.deepcopy(lock)
    for obj in faked["apt"]["transaction"]["objects"]:
        obj["sha256"] = hashlib.sha256(b"\0" * obj["size"]).hexdigest()
    return faked


def _run_verifier(lock_path: Path, store: Path, report: Path):
    return _bash(
        f'deps_verify_objects {shlex.quote(str(lock_path))} '
        f'{shlex.quote(str(store))} {shlex.quote(str(report))}',
        check=False,
    )


def test_a_complete_object_store_verifies(tmp_path, lock):
    faked = _fake_lock(lock, tmp_path)
    path = _write(tmp_path, faked)
    store = _store_from(faked, tmp_path)
    report = tmp_path / "report.txt"
    assert _run_verifier(path, store, report).returncode == 0
    assert report.read_text() == ""


def test_a_missing_object_fails_the_build(tmp_path, lock):
    faked = _fake_lock(lock, tmp_path)
    path = _write(tmp_path, faked)
    target = faked["apt"]["transaction"]["objects"][0]["sha256"]
    store = _store_from(
        faked, tmp_path,
        mutate=lambda o, b, d: (None, d) if d == target else (b, d))
    report = tmp_path / "report.txt"
    assert _run_verifier(path, store, report).returncode != 0
    assert "MISSING" in report.read_text()


def test_a_modified_object_byte_fails_the_build(tmp_path, lock):
    """The whole point of content addressing: a name cannot vouch for bytes."""
    faked = _fake_lock(lock, tmp_path)
    path = _write(tmp_path, faked)
    store = _store_from(faked, tmp_path)
    obj = faked["apt"]["transaction"]["objects"][0]
    victim = store / "sha256" / obj["sha256"][:2] / obj["sha256"]
    body = bytearray(victim.read_bytes())
    body[0] ^= 0xFF                      # one bit, same size, same filename
    victim.write_bytes(bytes(body))
    report = tmp_path / "report.txt"
    assert _run_verifier(path, store, report).returncode != 0
    assert "CORRUPT" in report.read_text()


def test_a_truncated_object_fails_the_build(tmp_path, lock):
    faked = _fake_lock(lock, tmp_path)
    path = _write(tmp_path, faked)
    store = _store_from(faked, tmp_path)
    obj = faked["apt"]["transaction"]["objects"][0]
    victim = store / "sha256" / obj["sha256"][:2] / obj["sha256"]
    victim.write_bytes(victim.read_bytes()[:-1])
    report = tmp_path / "report.txt"
    assert _run_verifier(path, store, report).returncode != 0
    assert "SIZE" in report.read_text()


def test_a_wrong_recorded_size_fails_the_build(tmp_path, lock):
    faked = _fake_lock(lock, tmp_path)
    store = _store_from(faked, tmp_path)
    faked["apt"]["transaction"]["objects"][0]["size"] += 1
    path = _write(tmp_path, faked)
    report = tmp_path / "report.txt"
    assert _run_verifier(path, store, report).returncode != 0
    assert "SIZE" in report.read_text()


# ══ Deterministic serialization ════════════════════════════════

def test_reordering_arrays_does_not_change_the_digest(lock):
    """Canonical form is what makes the digest mean anything."""
    shuffled = copy.deepcopy(lock)
    txn = shuffled["apt"]["transaction"]
    txn["objects"] = list(reversed(txn["objects"]))
    shuffled["apt"]["repositories"] = list(reversed(shuffled["apt"]["repositories"]))
    shuffled["apt"]["keys"] = list(reversed(shuffled["apt"]["keys"]))
    assert inputs.digest(shuffled) == inputs.digest(lock)


def test_reordering_object_keys_does_not_change_the_digest(lock):
    reordered = copy.deepcopy(lock)
    reordered["apt"]["transaction"]["objects"] = [
        dict(reversed(list(o.items())))
        for o in reordered["apt"]["transaction"]["objects"]
    ]
    assert inputs.digest(reordered) == inputs.digest(lock)


def test_changing_one_byte_of_content_changes_the_digest(lock):
    changed = copy.deepcopy(lock)
    changed["apt"]["transaction"]["objects"][0]["sha256"] = "e" * 64
    assert inputs.digest(changed) != inputs.digest(lock)


def test_canonical_output_is_stable_across_round_trips(lock):
    once = inputs.dump(lock)
    twice = inputs.dump(json.loads(once))
    assert once == twice
    assert once.endswith("}\n")


def test_an_array_of_objects_without_a_declared_ordering_is_refused(lock):
    """A schema addition must declare how it sorts, or be rejected."""
    extended = copy.deepcopy(lock)
    extended["apt"]["mirrors"] = [{"host": "b"}, {"host": "a"}]
    with pytest.raises(ValueError, match="no declared ordering"):
        inputs.digest(extended)


# ══ Generated local repository metadata ════════════════════════

def test_the_generated_packages_index_is_deterministic(lock):
    first = inputs.packages_index(lock, "pool")
    second = inputs.packages_index(lock, "pool")
    assert first == second


def test_the_generated_index_carries_no_timestamp(lock):
    """No Release file, no Date field, no clock anywhere in the build."""
    index = inputs.packages_index(lock, "pool")
    for marker in ("Date:", "Valid-Until:", "20 26", "GMT", "UTC"):
        assert marker not in index, marker


def test_the_generated_index_points_at_the_local_pool(lock):
    index = inputs.packages_index(lock, "pool")
    filenames = [line for line in index.splitlines() if line.startswith("Filename:")]
    assert len(filenames) == len(lock["apt"]["transaction"]["objects"])
    for line in filenames:
        assert line.startswith("Filename: pool/")
        assert "http" not in line


def test_the_generated_index_preserves_the_upstream_signed_hashes(lock):
    """Every dependency decision comes from signed upstream stanza bytes."""
    index = inputs.packages_index(lock, "pool")
    for obj in lock["apt"]["transaction"]["objects"]:
        assert f"SHA256: {obj['sha256']}" in index
        assert f"Package: {obj['name']}" in index
        assert f"Version: {obj['version']}" in index


def test_an_object_with_no_upstream_stanza_cannot_generate_metadata(lock):
    broken = copy.deepcopy(lock)
    del broken["apt"]["transaction"]["objects"][0]["stanza"]
    with pytest.raises(SystemExit, match="no upstream stanza"):
        inputs.packages_index(broken, "pool")


# ══ Final package state ════════════════════════════════════════

def test_a_final_state_difference_is_explained_package_by_package():
    expected = "docker-ce\tarm64\t5:29.7.2\nchrony\tarm64\t4.6.1\n"
    actual = "docker-ce\tarm64\t5:29.7.3\nnmap\tarm64\t7.95\n"
    diff = inputs.compare_manifests(expected, actual)
    joined = "\n".join(diff)
    assert "UNEXPECTED VERSION" in joined and "docker-ce" in joined
    assert "UNEXPECTED INSTALLED" in joined and "nmap" in joined
    assert "UNEXPECTED MISSING" in joined and "chrony" in joined


def test_an_identical_final_state_produces_no_difference():
    text = FINAL_MANIFEST.read_text()
    assert inputs.compare_manifests(text, text) == []


def test_the_frozen_transaction_accounts_for_the_whole_package_delta(lock):
    """base + installs - removals == the final state, exactly."""
    base = {(e["name"], e["architecture"]): e["version"]
            for e in inputs.parse_manifest(BASE_MANIFEST.read_text())}
    txn = lock["apt"]["transaction"]["expected"]
    for pkg in txn["install"] + txn["upgrade"]:
        base[(pkg["name"], pkg["architecture"])] = pkg["version"]
    for pkg in txn["remove"]:
        base.pop((pkg["name"], pkg["architecture"]), None)
    derived = inputs.manifest_text(
        [{"name": n, "architecture": a, "version": v} for (n, a), v in base.items()])
    assert inputs.manifest_hash(derived) == lock["final_state"]["package_state_sha256"]


# ══ The build cannot silently use the public network ═══════════

def test_the_builder_no_longer_fetches_the_docker_key_at_build_time():
    for line in _code_lines((APPLIANCE / "stages.sh").read_text()):
        assert "download.docker.com" not in line, line
        # No network request may be made from INSIDE the image. The one
        # remaining curl in stages.sh is the host-side fetch of the
        # SHA256-pinned base image: cached, checksum-gated, and nothing to do
        # with packages.
        if "curl" in line:
            assert "chroot" not in line, f"a network request from inside the image: {line}"


def test_the_chroot_is_given_no_nameserver():
    """No DNS in the chroot means no silent fallback to a public mirror."""
    for line in _code_lines((APPLIANCE / "stages.sh").read_text()):
        assert "nameserver" not in line, f"the build stages a resolver: {line}"


def test_the_package_transaction_runs_in_a_network_namespace():
    stages = (APPLIANCE / "stages.sh").read_text()
    assert "unshare --net" in stages
    assert "appliance_chroot_offline" in stages


def test_apt_is_pointed_only_at_the_frozen_repository():
    stages = (APPLIANCE / "stages.sh").read_text()
    assert "Dir::Etc::SourceList=/dev/null" in stages
    assert "Dir::Etc::SourceParts=/run/nodegarden-apt/sources.list.d" in stages


def test_the_builder_requires_the_tools_the_offline_path_depends_on():
    builder = (APPLIANCE / "build-appliance-image.sh").read_text()
    tools = builder.split("REQUIRED_TOOLS=(", 1)[1].split(")", 1)[0]
    assert "unshare" in tools
    assert "python3" in tools


def test_acquisition_is_not_reachable_from_the_build():
    """A release build must fail on a missing dependency, never acquire one."""
    builder = (APPLIANCE / "build-appliance-image.sh").read_text()
    stages = (APPLIANCE / "stages.sh").read_text()
    for text in (builder, stages):
        assert "acquire-appliance-dependencies" not in text.replace(
            "scripts/appliance/acquire-appliance-dependencies.sh", "GUIDANCE"
        ), "the build must not invoke acquisition, only name it in guidance"


# ══ Storage hygiene ════════════════════════════════════════════

def test_no_package_objects_are_committed_to_the_repository():
    """Hundreds of megabytes of third-party binaries do not belong in Git."""
    tracked = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files"],
        text=True, capture_output=True, check=True).stdout.splitlines()
    for path in tracked:
        assert not path.endswith(".deb"), path
        assert "deps/objects/" not in path, path
        assert "deps/metadata/" not in path, path


def test_the_committed_dependency_files_stay_small():
    """The lock is meant to be reviewed by a person, in a diff."""
    for path in (LOCK_FILE, BASE_MANIFEST, FINAL_MANIFEST):
        assert path.stat().st_size < 256 * 1024, f"{path.name} is {path.stat().st_size} bytes"


# ══ OpenPGP fingerprint reader ═════════════════════════════════

def test_the_fingerprint_reader_agrees_with_the_published_docker_key():
    assert pgp.primary_fingerprint(DOCKER_KEY) == "9DC858229FC7DD38854AE2D88D81803C0EBFCD88"


def test_the_fingerprint_reader_rejects_bytes_that_are_not_a_key(tmp_path):
    junk = tmp_path / "junk.asc"
    junk.write_bytes(b"this is not an OpenPGP key")
    with pytest.raises(ValueError):
        pgp.primary_fingerprint(junk)


def test_a_fingerprint_alone_cannot_detect_a_truncated_keyring(tmp_path):
    """Why the acquisition gate checks the key's SHA256 as well as its
    fingerprint.

    An OpenPGP fingerprint is a function of the PRIMARY KEY PACKET only, which
    sits at the front of the file. Truncating a keyring therefore leaves the
    fingerprint completely unchanged while removing subkeys, signatures and
    any further keys. A build that identified its trust root by fingerprint
    alone would accept the truncated file without complaint.

    This is not a defect in the fingerprint reader — it is what a fingerprint
    means — and it is exactly why deps/lib.sh pins both values.
    """
    truncated = tmp_path / "truncated.asc"
    body = DOCKER_KEY.read_text().splitlines()
    truncated.write_text("\n".join(body[: len(body) // 2]) + "\n")

    assert pgp.primary_fingerprint(truncated) == pgp.primary_fingerprint(DOCKER_KEY)
    declared_sha = _bash('echo "${DEPS_DOCKER_KEY_SHA256}"').stdout.strip()
    assert hashlib.sha256(truncated.read_bytes()).hexdigest() != declared_sha


# ══ The object store stays read-only ═══════════════════════════
# A trusted object is 0444 at rest. It was not, for a while: the offline
# repository hard-links each object into its pool and then set the POOL
# entry's mode — and a hard link is a second name for one inode, so every
# build silently made the whole store writable. Content addressing meant
# nothing was actually trusted wrongly, but an invariant that quietly stops
# holding is one nobody notices when it starts mattering.

def _synthetic_store(tmp_path: Path, lock: dict) -> Path:
    """A store shaped like the real one: 0444 objects, two-level layout."""
    store = tmp_path / "objects"
    for obj in lock["apt"]["transaction"]["objects"]:
        d = store / "sha256" / obj["sha256"][:2]
        d.mkdir(parents=True, exist_ok=True)
        target = d / obj["sha256"]
        target.write_bytes(b"\0" * obj["size"])
        target.chmod(0o444)
    return store


def test_materializing_the_repository_leaves_the_store_read_only(tmp_path, lock):
    faked = _fake_lock(lock, tmp_path)
    lock_path = _write(tmp_path, faked)
    store = _synthetic_store(tmp_path, faked)

    before = {p: p.stat().st_mode & 0o777 for p in store.rglob("*") if p.is_file()}
    assert before and set(before.values()) == {0o444}

    _bash(f'deps_materialize_repo {shlex.quote(str(lock_path))} '
          f'{shlex.quote(str(store))} {shlex.quote(str(tmp_path / "repo"))}')

    after = {p: p.stat().st_mode & 0o777 for p in store.rglob("*") if p.is_file()}
    assert after == before, "materializing the local repository changed the store"


def test_the_materialized_pool_is_not_writable_either(tmp_path, lock):
    faked = _fake_lock(lock, tmp_path)
    lock_path = _write(tmp_path, faked)
    store = _synthetic_store(tmp_path, faked)
    repo = tmp_path / "repo"
    _bash(f'deps_materialize_repo {shlex.quote(str(lock_path))} '
          f'{shlex.quote(str(store))} {shlex.quote(str(repo))}')

    pool = sorted((repo / "pool").iterdir())
    assert len(pool) == len(faked["apt"]["transaction"]["objects"])
    for entry in pool:
        assert entry.stat().st_mode & 0o222 == 0, f"{entry.name} is writable"
    assert (repo / "Packages").is_file()


def test_the_object_store_promotes_new_objects_read_only(tmp_path):
    """The other half of the invariant: how an object arrives in the store."""
    deb = tmp_path / "thing.deb"
    deb.write_bytes(b"package bytes")
    digest = hashlib.sha256(deb.read_bytes()).hexdigest()
    store = tmp_path / "store"

    build_lock.promote(deb, store, digest)
    obj = store / "sha256" / digest[:2] / digest
    assert obj.stat().st_mode & 0o777 == 0o444

    # And a reused object has its mode re-asserted rather than assumed.
    obj.chmod(0o644)
    build_lock.promote(deb, store, digest)
    assert obj.stat().st_mode & 0o777 == 0o444


# ══ A package filename is a basename ═══════════════════════════
# The filename is joined onto the local pool directory. Anything carrying a
# separator would write outside it, so the validator refuses it before the
# build ever turns it into a path.

@pytest.mark.parametrize("evil", [
    "../foo.deb",
    "subdir/foo.deb",
    "/tmp/foo.deb",
    "..\\foo.deb",
    "../../etc/cron.d/payload.deb",
    "",
    "..",
    ".",
    "./foo.deb",
    ".hidden.deb",
    "foo.deb\n",
])
def test_a_filename_that_is_not_a_bare_basename_is_rejected(tmp_path, lock, evil):
    broken = copy.deepcopy(lock)
    broken["apt"]["transaction"]["objects"][0]["filename"] = evil
    broken.pop("digest", None)
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0, f"{evil!r} was accepted"
    assert "filename" in result.stderr


def test_the_real_filenames_are_all_accepted(lock):
    """The rule must not reject the Debian filenames actually in use."""
    for obj in lock["apt"]["transaction"]["objects"]:
        assert inputs.FILENAME_RE.fullmatch(obj["filename"]), obj["filename"]


def test_materialization_refuses_a_traversing_filename_on_its_own(tmp_path, lock):
    """Defence in depth: the check does not rely on the caller validating."""
    faked = _fake_lock(lock, tmp_path)
    faked["apt"]["transaction"]["objects"][0]["filename"] = "../escaped.deb"
    lock_path = _write(tmp_path, faked)
    store = _synthetic_store(tmp_path, faked)
    result = _bash(
        f'deps_materialize_repo {shlex.quote(str(lock_path))} '
        f'{shlex.quote(str(store))} {shlex.quote(str(tmp_path / "repo"))}',
        check=False)
    assert result.returncode != 0
    assert "basename" in (result.stdout + result.stderr)
    assert not (tmp_path / "escaped.deb").exists()


# ══ A validator matches the WHOLE token ════════════════════════
# Python's ``$`` also matches immediately before a trailing newline, so a
# validator written ``^...$`` with ``.match()`` accepts ``"<valid>\n"``. Every
# pattern in inputs.py describes a complete token, and a value carrying one
# extra byte is not that token: it would be recorded in the lock, covered by
# the lock's digest, and handed to the builder one byte different from the one
# a reviewer read. These drive the REAL validator, not a copy of the patterns.


def _setter(node: dict, field: str):
    def write(value):
        node[field] = value
    return write


WHOLE_TOKEN_VALIDATORS = [
    "sha256", "fingerprint", "name", "version", "architecture", "filename",
]


def _whole_token(lock: dict, field: str):
    """(real value, setter, expected refusal) for one whole-token validator.

    Every value comes out of the committed lock, so "still accepted" means the
    frozen inputs themselves rather than a sample invented to fit the pattern.
    """
    obj = lock["apt"]["transaction"]["objects"][0]
    key = next(k for k in lock["apt"]["keys"] if k["id"] == "docker-release-ce-deb")

    def write_fingerprint(value):
        # Written to both, so the refusal under test is the fingerprint
        # grammar and not the separate "not among fingerprints" check.
        key["fingerprint"] = value
        key["fingerprints"] = [value]

    if field == "fingerprint":
        return (key["fingerprint"], write_fingerprint,
                "fingerprint is not an uppercase hex OpenPGP fingerprint")
    if field == "architecture":
        return (lock["apt"]["architecture"],
                _setter(lock["apt"], "architecture"),
                "apt.architecture is not an architecture")
    expected = {
        "sha256": "sha256 is not a lowercase 64-hex SHA256",
        "name": "name is not a Debian package name",
        "version": "version is not a Debian version",
        "filename": "is not a bare",
    }[field]
    return obj[field], _setter(obj, field), expected


@pytest.mark.parametrize("field", WHOLE_TOKEN_VALIDATORS)
def test_the_frozen_values_still_satisfy_their_validators(lock, field):
    """The strictness fix must not have narrowed the accepted language."""
    probe = copy.deepcopy(lock)
    value, write, _ = _whole_token(probe, field)
    write(value)                      # the real value, written back unchanged
    assert inputs.validate(probe) == []


# ``\n`` is the byte the fix is about; the rest are trailing garbage that has
# to stay rejected. None of them is in any validator's character class, so a
# validator that accepts one is not matching a whole token.
@pytest.mark.parametrize("suffix", ["\n", "\r\n", "\n\n", " ", "!", "/../evil"])
@pytest.mark.parametrize("field", WHOLE_TOKEN_VALIDATORS)
def test_a_valid_value_with_anything_appended_is_rejected(lock, field, suffix):
    broken = copy.deepcopy(lock)
    value, write, expected = _whole_token(broken, field)
    write(value + suffix)
    errors = inputs.validate(broken)
    assert any(expected in err for err in errors), \
        f"{field} accepted {value + suffix!r}: {errors}"


def test_the_verifier_refuses_a_trailing_newline_end_to_end(tmp_path, lock):
    """The production refusal path, not just the validator function."""
    broken = copy.deepcopy(lock)
    value, write, _ = _whole_token(broken, "sha256")
    write(value + "\n")
    broken.pop("digest", None)
    result = _verify(_write(tmp_path, broken))
    assert result.returncode != 0
    assert "sha256 is not a lowercase 64-hex SHA256" in result.stderr


def test_no_whole_token_validator_is_used_with_match():
    """``.match()`` is what let a trailing newline through. It must not return."""
    source = INPUTS_PY.read_text(encoding="utf-8")
    for name in ("SHA256_RE", "FPR_RE", "NAME_RE",
                 "VERSION_RE", "ARCH_RE", "FILENAME_RE"):
        assert f"{name}.fullmatch(" in source, name
        assert f"{name}.match(" not in source, name


@pytest.mark.parametrize("filename", [
    "docker-ce_5%3a29.7.2-1~debian.13~trixie_arm64.deb",  # percent-encoded epoch
    "containerd.io_2.3.3-1~debian.13~trixie_arm64.deb",   # a dot inside the name
    "chrony_4.6.1-3+deb13u2_arm64.deb",                   # '+' in the revision
    "pigz_2.8-1+b1_arm64.deb",
])
def test_the_permitted_filename_grammar_is_unchanged(filename):
    """The unusual characters Debian pool names really use stay accepted."""
    assert inputs.FILENAME_RE.fullmatch(filename), filename


# ══ Unknown repositories fail closed ═══════════════════════════
# Attributing an unrecognized mirror to Debian's keyring would put a
# provenance claim in the lock that nothing established.

def test_the_known_vendors_map_to_their_own_keys():
    for host, vendor, key in [
        ("deb.debian.org", "debian", "debian-archive-keyring"),
        ("archive.raspberrypi.com", "raspberrypi", "raspberrypi-archive-keyring"),
        ("download.docker.com", "docker", "docker-release-ce-deb"),
    ]:
        name = f"{host}_x_dists_trixie_InRelease"
        assert build_lock.vendor_for(name) == vendor
        assert build_lock.signing_key_for(f"{vendor}-trixie", vendor) == key


def test_debian_security_is_still_authorized_by_debians_keyring():
    name = "deb.debian.org_debian-security_dists_trixie-security_InRelease"
    assert build_lock.vendor_for(name) == "debian-security"
    assert build_lock.signing_key_for("debian-security-trixie-security",
                                      "debian-security") == "debian-archive-keyring"


@pytest.mark.parametrize("host", [
    "mirror.example.com",
    "docker-mirror.example.com",     # must NOT inherit Docker's trust
    "deb.debian.org.evil.test",      # must NOT inherit Debian's trust
    "archive.raspberrypi.com.evil",
])
def test_an_unrecognized_repository_is_refused(host):
    name = f"{host}_x_dists_trixie_InRelease"
    vendor = build_lock.vendor_for(name)
    assert vendor not in build_lock.KEY_FOR_VENDOR, vendor
    with pytest.raises(SystemExit, match="unrecognized vendor"):
        build_lock.signing_key_for(f"{vendor}-trixie", vendor)


# An unknown host used to be slugified into a BARE vendor name, in the same
# namespace as the trusted ones. A mirror literally called ``docker`` — or
# ``debian.security``, which slugifies onto ``debian-security`` — therefore
# compared equal to a trusted vendor and collected its signing key. None of
# the currently frozen hosts does that, which is luck, not a design.

@pytest.mark.parametrize("host,slug", [
    ("docker", "docker"),
    ("debian", "debian"),
    ("raspberrypi", "raspberrypi"),
    ("debian.security", "debian-security"),   # punctuation lands on a trusted key
    ("download.docker.com.evil.test", "download-docker-com-evil-test"),
])
def test_an_unknown_host_is_named_in_the_unknown_namespace(host, slug):
    vendor = build_lock.vendor_for(f"{host}_x_dists_trixie_InRelease")
    assert vendor == build_lock.UNKNOWN_VENDOR_PREFIX + slug
    assert vendor not in build_lock.KEY_FOR_VENDOR


@pytest.mark.parametrize("host", ["docker", "debian", "raspberrypi",
                                  "debian.security"])
def test_an_unknown_host_cannot_inherit_a_trusted_signing_key(host):
    """The trust lookup itself, not only the string that feeds it."""
    vendor = build_lock.vendor_for(f"{host}_x_dists_trixie_InRelease")
    with pytest.raises(SystemExit) as raised:
        build_lock.signing_key_for(f"{vendor}-trixie", vendor)
    message = str(raised.value)
    assert "unrecognized vendor" in message
    # Refused outright — not warned about and given a key anyway.
    assert not any(key in message for key in build_lock.KEY_FOR_VENDOR.values())


def test_the_unknown_namespace_is_unspellable_by_a_trusted_vendor():
    """What makes the isolation structural rather than another deny list."""
    assert ":" in build_lock.UNKNOWN_VENDOR_PREFIX
    for vendor in build_lock.KEY_FOR_VENDOR:
        assert ":" not in vendor
        assert not vendor.startswith(build_lock.UNKNOWN_VENDOR_PREFIX)


@pytest.mark.parametrize("list_name,rid", [
    ("deb.debian.org_debian_dists_trixie_InRelease", "debian-trixie"),
    ("deb.debian.org_debian-security_dists_trixie-security_InRelease",
     "debian-security-trixie-security"),
    ("archive.raspberrypi.com_debian_dists_trixie_InRelease", "raspberrypi-trixie"),
    ("download.docker.com_linux_debian_dists_trixie_InRelease", "docker-trixie"),
])
def test_the_known_repository_ids_are_unchanged(list_name, rid):
    """The namespacing must not have moved any id the frozen lock records."""
    assert build_lock.repo_id_for(list_name) == rid


def test_there_is_no_default_vendor_mapping():
    """A default is what turned an unknown mirror into a Debian claim."""
    assert build_lock.signing_key_for.__doc__
    assert set(build_lock.KEY_FOR_VENDOR) == {
        "debian", "debian-security", "raspberrypi", "docker"}


def test_every_repository_in_the_committed_lock_maps_explicitly(lock):
    for repo in lock["apt"]["repositories"]:
        vendor = next(v for v in build_lock.KEY_FOR_VENDOR
                      if repo["id"] == f"{v}-{repo['suite']}")
        assert repo["signed_by"] == build_lock.KEY_FOR_VENDOR[vendor]


# ══ The base binding fails closed ══════════════════════════════
# The lock is resolved against ONE base image. Reusing it against another is
# not a smaller mistake than a corrupt object: that base carries different
# versions of the very packages being upgraded. These drive the REAL
# stage_dependency_lock, with the chroot stubbed, and require it to stop.
#
# Objects are deliberately absent from the probe's store, so the control case
# below fails at object verification. That is what makes the negative cases
# meaningful: they must fail EARLIER, at the binding, having never reached
# the objects — let alone an installation.

STAGES = APPLIANCE / "stages.sh"
LOCK_BASE = json.loads(LOCK_FILE.read_text())["base"]


def _base_binding_probe(tmp_path, *, compressed=None, decompressed=None,
                        manifest=None):
    work = tmp_path / "work"
    root = tmp_path / "approot"
    work.mkdir(); root.mkdir()

    entries = inputs.parse_manifest(manifest if manifest is not None
                                    else BASE_MANIFEST.read_text())
    dpkg = tmp_path / "dpkg-query.txt"
    dpkg.write_text("".join(
        f"ii \t{e['name']}\t{e['architecture']}\t{e['version']}\n" for e in entries))

    # D3.6.3 moved the lock document, its digest and the object store to the
    # admission stage, which runs before anything is mutated. What is left in
    # stage_dependency_lock is the half that needs the mounted rootfs, and it
    # consumes the lock the admission stage resolved rather than resolving one
    # of its own — so the probe supplies it, exactly as admission would.
    script = f"""
set -uo pipefail
source {shlex.quote(str(LIB))}
source {shlex.quote(str(STAGES))}
source {shlex.quote(str(DEPS_LIB))}
appliance_chroot() {{ cat {shlex.quote(str(dpkg))}; }}
APPLIANCE_ROOT={shlex.quote(str(root))}
WORK_DIR={shlex.quote(str(work))}
TARGET={TARGET}
deps_set_roots {shlex.quote(str(root))}
DEPS_LOCK_FILE={shlex.quote(str(LOCK_FILE))}
BASE_SHA256={compressed or LOCK_BASE["sha256_compressed"]}
UPSTREAM_DECOMPRESSED_SHA256={decompressed or LOCK_BASE["sha256_decompressed"]}
stage_dependency_lock
"""
    return subprocess.run(["bash", "-c", script], text=True,
                          capture_output=True, timeout=120)


def test_the_probe_reaches_the_binding_and_passes_it_for_the_real_base(tmp_path):
    """The control. Without this the negative tests below prove nothing."""
    result = _base_binding_probe(tmp_path)
    assert "Base binding: compressed and decompressed SHA256 both match" in result.stdout
    assert f"Base package state: {LOCK_BASE['package_count']} packages" in result.stdout
    # It got past the binding and died materializing the offline repository
    # from the deliberately empty store. Since D3.6.3 the objects are re-hashed
    # at admission, before anything is mutated, so by the time this stage runs
    # they are an input it was handed rather than one it checks.
    assert result.returncode != 0
    assert "could not be written" in result.stderr


def test_a_wrong_compressed_base_sha_is_refused(tmp_path):
    result = _base_binding_probe(tmp_path, compressed="0" * 64)
    assert result.returncode != 0
    assert "does not match this base image" in result.stderr
    assert "Base binding" not in result.stdout
    assert "package objects" not in result.stderr, "it reached the objects"


def test_a_wrong_decompressed_base_sha_is_refused(tmp_path):
    result = _base_binding_probe(tmp_path, decompressed="1" * 64)
    assert result.returncode != 0
    assert "does not match this base image" in result.stderr
    assert "Lock decompressed" in result.stderr
    assert "package objects" not in result.stderr


def test_a_wrong_base_package_state_is_refused(tmp_path):
    """The image's bytes can match while its package state does not — a base
    somebody already installed into is not the base the lock was resolved
    against."""
    drifted = inputs.parse_manifest(BASE_MANIFEST.read_text())
    drifted.append({"name": "zzz-unexpected", "architecture": "arm64",
                    "version": "1.0"})
    result = _base_binding_probe(tmp_path, manifest=inputs.manifest_text(drifted))
    assert result.returncode != 0
    assert "does not match this base image" in result.stderr
    assert LOCK_BASE["package_state_sha256"] in result.stderr
    assert "package objects" not in result.stderr


def test_a_refused_base_never_offers_to_re_resolve(tmp_path):
    """Fail closed means fail. It must not acquire, and must not resolve."""
    result = _base_binding_probe(tmp_path, compressed="0" * 64)
    combined = result.stdout + result.stderr
    assert "Re-acquire the dependencies" in combined, "no guidance offered"
    for verb in ("Installing", "apt-get install", "Downloading"):
        assert verb not in combined, f"the build acted after refusing: {verb}"


# ══ A finished image carries no build staging ══════════════════
# The offline transaction bind-mounts a local package repository INTO the
# image while the build runs. The build removes all of it; these are the
# standing proof that it did, rather than the assumption that it does.

QUALIFIER = APPLIANCE / "qualify-appliance-image.sh"


def _build_only_paths() -> dict[str, str]:
    out = _bash('printf "%s\\n" "${DEPS_BUILD_ONLY_PATHS[@]}"').stdout
    return {line.split("|", 1)[0]: line.split("|", 1)[1]
            for line in out.splitlines() if line.strip()}


def test_the_build_only_path_set_covers_what_the_build_actually_stages():
    """Every path the build mounts or writes into the image must be listed."""
    staged = _build_only_paths()
    stages = STAGES.read_text()
    assert "/srv/nodegarden-deps" in staged
    assert "/run/nodegarden-apt" in staged
    assert "/run/nodegarden-apt-lists" in staged
    # Whatever DEPS_LOCAL_REPO_PATH is, the build mounts it and the list names it.
    repo_path = _bash('printf "%s" "$DEPS_LOCAL_REPO_PATH"').stdout.strip()
    assert repo_path in staged
    assert "DEPS_LOCAL_REPO_PATH" in stages
    for path, label in staged.items():
        assert path.startswith("/"), path
        assert label and "|" not in label


def test_the_qualifier_checks_every_build_only_path():
    """The list is only worth having while something iterates all of it."""
    qualifier = QUALIFIER.read_text()
    assert "DEPS_BUILD_ONLY_PATHS" in qualifier
    assert 'source "${SCRIPT_DIR}/deps/lib.sh"' in qualifier
    # No second, hand-maintained copy of the paths in the qualifier itself.
    for path in _build_only_paths():
        assert qualifier.count(path) == 0, (
            f"{path} is hardcoded in the qualifier as well as in deps/lib.sh")


@pytest.mark.parametrize("residue", [
    "srv/nodegarden-deps",
    "run/nodegarden-apt",
    "run/nodegarden-apt-lists",
    "etc/apt/sources.list.d/nodegarden-frozen.list",
    "etc/apt/sources.list.d/docker.list",
    "etc/apt/keyrings/docker.asc",
])
def test_residue_left_in_a_rootfs_is_detected(tmp_path, residue):
    """Non-vacuity: the check fires on a rootfs that still has the staging."""
    root = tmp_path / "rootfs"
    (root / residue).parent.mkdir(parents=True, exist_ok=True)
    (root / residue).write_text("left behind\n")

    listed = _build_only_paths()
    assert f"/{residue}" in listed, f"/{residue} is not in DEPS_BUILD_ONLY_PATHS"
    found = _bash(
        f'appliance_path_exists {shlex.quote(str(root / residue))} '
        f'&& echo FOUND || echo CLEAN').stdout.strip()
    assert found == "FOUND"


def test_a_clean_rootfs_reports_no_residue(tmp_path):
    """The other half: it must not fire on an image that is actually clean."""
    root = tmp_path / "rootfs"
    (root / "etc" / "apt" / "sources.list.d").mkdir(parents=True)
    (root / "srv").mkdir()
    (root / "run").mkdir()
    for path in _build_only_paths():
        found = _bash(
            f'appliance_path_exists {shlex.quote(str(root) + path)} '
            f'&& echo FOUND || echo CLEAN').stdout.strip()
        assert found == "CLEAN", path

    stray = _bash(
        f'appliance_find_some 5 {shlex.quote(str(root))} -maxdepth 5 '
        f'\\( -name "nodegarden-deps*" -o -name "nodegarden-apt*" '
        f'-o -name "nodegarden-frozen*" \\)').stdout.strip()
    assert stray == ""
    debs = _bash(
        f'appliance_count_matches {shlex.quote(str(root))} -type f -name "*.deb"'
    ).stdout.strip()
    assert debs == "0"


def test_a_stray_deb_in_a_rootfs_is_counted(tmp_path):
    root = tmp_path / "rootfs"
    (root / "var" / "cache" / "apt" / "archives").mkdir(parents=True)
    (root / "var" / "cache" / "apt" / "archives" / "leftover.deb").write_bytes(b"x")
    debs = _bash(
        f'appliance_count_matches {shlex.quote(str(root))} -type f -name "*.deb"'
    ).stdout.strip()
    assert debs == "1"
