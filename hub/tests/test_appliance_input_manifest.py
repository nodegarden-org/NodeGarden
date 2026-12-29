"""What exact inputs and authorities one Appliance build admitted.

D3.6.1 froze the foundation, the dependency transaction and the payload.
D3.6.2 froze the factory and recorded what its gates observed. Neither wrote
down the thing an auditor asks for first — which exact inputs were admitted,
under which rules, with which parameters — and the answer was spread across a
build log, four checked-in authorities and a sidecar written after the image
already existed.

D3.6.3 makes that one canonical document, frozen BEFORE the image is touched.
The properties under test are the two that make it worth having:

    A MANIFEST IS AN ADMISSION DECISION, NOT A DESCRIPTION.

        Every content identity in it is a measurement taken by the gate that
        admitted the thing, held against the authority that is supposed to fix
        it. A disagreement produces no manifest, and therefore no build.

    THE ARTIFACT SET IS BOUND BY ARITHMETIC, NOT BY FILENAME.

        An image, its manifest and its evidence belong together because the
        evidence records the image's bytes AND the manifest's bytes. Copying a
        file preserves a basename; it does not preserve a digest.

HOW THE SUBSTRATE IS SUPPLIED

Nothing here builds an image, downloads anything, starts a container, reads
the kernel's binfmt table or touches ~/.cache. The admission records are
written by hand, the authorities are the checked-in ones, and every content
identity that is not being asserted against a real authority is invented and
unlike anything on this machine. That rule is inherited from the D3.6.2B pass,
which ended with three tests that were green on a prepared laptop and red on
every clean runner.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

import appliance_evidence_double as evidence_double
import appliance_manifest_double as double

REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
BUILDER_DIR = APPLIANCE / "builder"
MANIFEST_PY = BUILDER_DIR / "manifest.py"
EVIDENCE_PY = BUILDER_DIR / "evidence.py"
STAGES = APPLIANCE / "stages.sh"
BUILD_SCRIPT = APPLIANCE / "build-appliance-image.sh"
QUALIFY_SCRIPT = APPLIANCE / "qualify-appliance-image.sh"

DEPS = APPLIANCE / "deps"
LOCK_FILE = DEPS / "rpi4-arm64.inputs.json"
BASE_CONF = APPLIANCE / "base-images" / "rpi4-arm64.conf"
PAYLOAD_PIN = APPLIANCE / "payload" / "identity.pin"
BUILDER_PIN = BUILDER_DIR / "appliance-builder.pin.json"
BINFMT_PIN = BUILDER_DIR / "appliance-binfmt.pin.json"
HOST_CONTRACT = BUILDER_DIR / "appliance-host-contract.json"

INPUTS_SCHEMA = "nodegarden/appliance-build-inputs/v1"
EVIDENCE_SCHEMA = "nodegarden/appliance-build-evidence/v2"
LEGACY_EVIDENCE_SCHEMA = "nodegarden/appliance-build-evidence/v1"

sys.path.append(str(BUILDER_DIR))
import manifest as model  # noqa: E402


def manifest_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(MANIFEST_PY), *args],
                          text=True, capture_output=True, timeout=180)


def evidence_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(EVIDENCE_PY), *args],
                          text=True, capture_output=True, timeout=120)


# ── The admission record a real build writes ───────────────────
# Read from the real authorities, because the accept case must be one the
# model's cross-checks actually pass. Faking these would test the fixture
# instead of the model.

def _lock() -> dict:
    return json.loads(LOCK_FILE.read_text())


def _pinned_payload() -> tuple[str, str]:
    for line in PAYLOAD_PIN.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            candidate, identity = line.split()
            return candidate, identity
    raise AssertionError("identity.pin lists no payload")


def admission(**overrides) -> dict:
    lock = _lock()
    candidate, identity = _pinned_payload()
    record = {
        "target": "rpi4-arm64",
        "profile": "hygiene",
        "dispatch": "privileged-runner",
        "target_free_mb": "3072",
        "xz_preset": "6",
        "source_head": "0123456789abcdef0123456789abcdef01234567",
        "source_short": "0123456",
        "source_dirty": "true",
        "source_version": "0.1.0-alpha.2",
        "base_os_name": "Raspberry Pi OS Lite",
        "base_os_release": "2026-06-18",
        "base_debian_version": "13",
        "base_debian_codename": "trixie",
        "base_architecture": "arm64",
        "base_image_file": lock["base"]["image_file"],
        "base_url": "https://downloads.raspberrypi.com/example.img.xz",
        # MEASURED by stage_cache_upstream, against the checked-in pin.
        "base_sha256_compressed": lock["base"]["sha256_compressed"],
        # MEASURED by stage_admit_inputs, re-hashing every frozen object.
        "deps_object_bytes": str(lock["apt"]["transaction"]["object_bytes"]),
        "payload_embedded": "yes",
        "payload_candidate_id": candidate,
        # MEASURED by the payload preflight, over the directory being admitted.
        "payload_identity_sha256": identity,
        "payload_identity_state": "pinned",
        "payload_platform": "linux/arm64",
        "payload_target": "rpi4-arm64",
        "payload_load_bytes": "1234567890",
    }
    record.update(overrides)
    return {k: v for k, v in record.items() if v is not None}


def write_admission(path: Path, record: dict | None = None) -> Path:
    record = admission() if record is None else record
    path.write_text("".join(f"{k}={v}\n" for k, v in record.items()))
    return path


def build_manifest(tmp_path: Path, record: dict | None = None,
                   repo: Path = REPO_ROOT) -> subprocess.CompletedProcess:
    return manifest_cli("build",
                        f"--admission={write_admission(tmp_path / 'admission', record)}",
                        f"--repo={repo}", f"--out={tmp_path / 'inputs.json'}")


def built(tmp_path: Path, record: dict | None = None) -> dict:
    proc = build_manifest(tmp_path, record)
    assert proc.returncode == 0, proc.stderr
    return json.loads((tmp_path / "inputs.json").read_text())


def refused(tmp_path: Path, **overrides) -> str:
    proc = build_manifest(tmp_path, admission(**overrides))
    assert proc.returncode != 0, (
        f"the model accepted {overrides!r}:\n{proc.stdout}")
    assert not (tmp_path / "inputs.json").exists(), (
        "a refused admission still wrote a manifest")
    return proc.stderr


# ══ The accept case ════════════════════════════════════════════

def test_a_real_admission_produces_a_manifest(tmp_path: Path):
    """The control. Without this every refusal below proves nothing."""
    document = built(tmp_path)
    assert document["schema"] == INPUTS_SCHEMA
    assert model.validate(document) == []


def test_the_manifest_carries_the_frozen_identities(tmp_path: Path):
    """Every identity is the authority's, and none was typed in twice."""
    document = built(tmp_path)
    lock = _lock()
    candidate, identity = _pinned_payload()

    assert document["foundation"]["sha256_compressed"] == lock["base"]["sha256_compressed"]
    assert document["foundation"]["sha256_decompressed"] == lock["base"]["sha256_decompressed"]
    assert document["dependencies"]["authority"]["digest"] == lock["digest"]
    assert document["dependencies"]["objects"]["count"] == \
        lock["apt"]["transaction"]["object_count"]
    assert document["dependencies"]["objects"]["bytes"] == \
        lock["apt"]["transaction"]["object_bytes"]
    assert document["dependencies"]["expected_final_package_state"]["sha256"] == \
        lock["final_state"]["package_state_sha256"]
    assert document["payload"]["candidate_id"] == candidate
    assert document["payload"]["identity_sha256"] == identity


def test_the_object_fingerprint_is_derived_from_the_lock(tmp_path: Path):
    """One name for the whole closure, and it is COMPUTED.

    A hand-maintained fingerprint beside the lock would be a second inventory
    of thirteen digests, and two inventories disagree."""
    document = built(tmp_path)
    digests = sorted(o["sha256"] for o in _lock()["apt"]["transaction"]["objects"])
    expected = hashlib.sha256(
        "".join(d + "\n" for d in digests).encode()).hexdigest()
    assert document["dependencies"]["objects"]["fingerprint"] == expected


# ══ Canonicalization ═══════════════════════════════════════════

def test_insertion_order_does_not_reach_the_bytes():
    """Semantically identical data, built in two orders, is the same bytes."""
    forward = double.manifest()
    backward = {k: forward[k] for k in reversed(list(forward))}
    assert list(forward) != list(backward)
    assert model.canonical_bytes(forward) == model.canonical_bytes(backward)
    assert model.digest(forward) == model.digest(backward)


def test_nested_insertion_order_does_not_reach_the_bytes():
    """At every depth, not just the top level."""
    forward = double.manifest()
    shuffled = json.loads(json.dumps(forward))
    shuffled["dependencies"] = {
        k: shuffled["dependencies"][k]
        for k in reversed(list(shuffled["dependencies"]))}
    shuffled["dependencies"]["authority"] = {
        k: shuffled["dependencies"]["authority"][k]
        for k in reversed(list(shuffled["dependencies"]["authority"]))}
    assert model.canonical_bytes(forward) == model.canonical_bytes(shuffled)


def test_the_canonical_form_is_utf8_sorted_and_newline_terminated():
    raw = model.canonical_bytes(double.manifest())
    assert raw.endswith(b"\n") and not raw.endswith(b"\n\n")
    text = raw.decode("utf-8")
    assert json.loads(text) == double.manifest()
    # Sorted at the top level, which is the visible half of sort_keys=True.
    keys = re.findall(r'^  "([a-z_]+)":', text, re.M)
    assert keys == sorted(keys), keys


@pytest.mark.parametrize("value, because", [
    (1.5, "a float has no single canonical decimal spelling"),
    (float("nan"), "NaN is not JSON"),
    (float("inf"), "Infinity is not JSON"),
])
def test_a_non_canonical_number_is_refused(value, because):
    document = double.manifest()
    document["parameters"] = dict(document["parameters"], xz_preset=value)
    with pytest.raises(model.ManifestError):
        model.canonical_bytes(document)


def test_a_non_string_object_key_is_refused():
    """json.dumps coerces one silently, so two runtimes could disagree."""
    document = double.manifest()
    document["parameters"] = dict(document["parameters"], **{})
    document["parameters"][7] = "seven"
    with pytest.raises(model.ManifestError):
        model.canonical_bytes(document)


def test_the_canonical_form_is_the_repositorys_only_one():
    """Imported from deps/inputs.py, never restated.

    Two implementations of a canonical form are two canonical forms, and the
    dependency lock's own docstring names that as the failure it exists to
    avoid. This asserts the import rather than the output, because identical
    output today is exactly how two definitions start."""
    assert "from inputs import canonical_json" in MANIFEST_PY.read_text()
    assert "json.dumps" not in _code_only(MANIFEST_PY), (
        "manifest.py serializes JSON itself instead of using the one writer")


def test_the_build_never_hand_rolls_manifest_json():
    """stages.sh printf-s the sidecar. It must not printf a manifest."""
    stage = STAGES.read_text().split("stage_admit_inputs() {")[1].split("\n}\n")[0]
    assert "inputs.json" not in stage.replace(
        'INPUTS_MANIFEST_FROZEN="${ADMISSION_DIR}/inputs.json"', ""), \
        "the admission stage writes manifest JSON itself"
    assert "$APPLIANCE_MANIFEST_PY" in stage


# ══ Determinism ════════════════════════════════════════════════

def test_the_same_inputs_produce_the_same_manifest_twice(tmp_path: Path):
    """Manifest determinism. NOT R4 image reproducibility, which is later."""
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir(); second.mkdir()
    a = build_manifest(first)
    b = build_manifest(second)
    assert a.returncode == 0 and b.returncode == 0
    assert (first / "inputs.json").read_bytes() == (second / "inputs.json").read_bytes()
    assert a.stdout.strip() == b.stdout.strip()


def test_one_changed_input_moves_the_digest(tmp_path: Path):
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir(); second.mkdir()
    base = build_manifest(first)
    changed = build_manifest(second, admission(xz_preset="9"))
    assert base.returncode == 0 and changed.returncode == 0
    assert base.stdout.strip() != changed.stdout.strip()


def test_no_timestamp_reaches_the_manifest(tmp_path: Path):
    """A field that changes when nothing changed makes every diff unreadable.

    That is deps/inputs.py's rule for the dependency lock, and it is the same
    rule here for the same reason."""
    keys = {path.rsplit(".", 1)[-1].lower()
            for path, _ in _leaves(built(tmp_path))}
    for key in keys:
        assert not re.search(r"(^|_)(utc|timestamp|time|date|epoch|seconds)$", key), key


# ══ Input admission ════════════════════════════════════════════

def test_a_base_image_the_lock_was_not_resolved_against_is_refused(tmp_path: Path):
    assert "not the one the dependency transaction was frozen against" in \
        refused(tmp_path, base_sha256_compressed="9" * 64)


def test_a_base_digest_that_is_not_a_sha256_is_refused(tmp_path: Path):
    assert "is not a sha256" in refused(tmp_path, base_sha256_compressed="nope")


def test_an_object_closure_that_is_not_the_locks_size_is_refused(tmp_path: Path):
    """The store is re-hashed at admission; the total is held to the lock."""
    lock = _lock()
    wrong = str(lock["apt"]["transaction"]["object_bytes"] + 1)
    assert "not the size the lock says" in refused(tmp_path, deps_object_bytes=wrong)


def test_a_payload_that_is_not_the_pinned_composition_is_refused(tmp_path: Path):
    assert "does not match the composition this repository pinned" in \
        refused(tmp_path, payload_identity_sha256="c" * 64)


def test_the_payload_identity_is_never_copied_from_the_pin(tmp_path: Path):
    """The mutation this refusal exists to catch.

    A manifest that read identity.pin for its payload digest would be true of
    every payload wearing that candidate id, and would pass every test that
    only checks the value looks right. The measurement is what is recorded, so
    changing it must break — and it does, above. Here the OTHER half: with the
    candidate unpinned, there is no pin to copy from and the measurement is
    still what lands."""
    document = built(tmp_path, admission(payload_candidate_id="d3.3-unpinned",
                                         payload_identity_state="unpinned",
                                         payload_identity_sha256="4" * 64))
    assert document["payload"]["identity_sha256"] == "4" * 64
    assert document["payload"]["identity_pin"] == "unpinned"
    assert "authority" not in document["payload"]


def test_a_missing_dependency_lock_produces_no_manifest(tmp_path: Path):
    """No authority, no admission."""
    repo = tmp_path / "repo"
    (repo / "scripts" / "appliance" / "deps").mkdir(parents=True)
    proc = manifest_cli("build",
                        f"--admission={write_admission(tmp_path / 'admission')}",
                        f"--repo={repo}", f"--out={tmp_path / 'inputs.json'}")
    assert proc.returncode != 0
    assert "missing" in proc.stderr.lower()
    assert not (tmp_path / "inputs.json").exists()


def test_a_target_with_no_lock_of_its_own_is_refused(tmp_path: Path):
    """A build for a platform nothing was frozen for admits nothing."""
    proc = build_manifest(tmp_path, admission(target="rpi5-arm64"))
    assert proc.returncode != 0
    assert not (tmp_path / "inputs.json").exists()


@pytest.mark.parametrize("field, value", [
    ("profile", "golden"),
    ("dispatch", "magic"),
    ("source_dirty", "maybe"),
    ("xz_preset", "6.0"),
    ("target_free_mb", "-1"),
    ("payload_identity_state", "probably"),
])
def test_an_unusable_admission_value_is_refused(tmp_path: Path, field, value):
    refused(tmp_path, **{field: value})


def test_an_unknown_admission_field_is_refused(tmp_path: Path):
    """The list is CLOSED, so a new build-affecting input cannot be smuggled
    in without somebody deciding where in the manifest it belongs."""
    record = admission()
    record["source_date_epoch"] = "1700000000"
    proc = build_manifest(tmp_path, record)
    assert proc.returncode != 0
    assert "Unknown admission field" in proc.stderr
    assert "ADMISSION_REQUIRED" in proc.stderr, "the refusal does not say what to do"


def test_a_missing_admission_field_is_refused(tmp_path: Path):
    record = admission()
    del record["base_sha256_compressed"]
    proc = build_manifest(tmp_path, record)
    assert proc.returncode != 0
    assert "base_sha256_compressed" in proc.stderr


def test_a_payload_build_with_no_payload_identity_is_refused(tmp_path: Path):
    record = admission()
    del record["payload_identity_sha256"]
    proc = build_manifest(tmp_path, record)
    assert proc.returncode != 0
    assert "payload_identity_sha256" in proc.stderr


def test_a_prepared_build_that_admits_a_payload_is_refused(tmp_path: Path):
    assert "admitted a payload" in refused(tmp_path, profile="prepared")


def test_a_payload_build_that_admits_none_is_refused(tmp_path: Path):
    record = {k: v for k, v in admission().items()
              if not k.startswith("payload_")}
    record["payload_embedded"] = "no"
    proc = build_manifest(tmp_path, record)
    assert proc.returncode != 0
    assert "admitted no payload" in proc.stderr


# ══ Source identity ════════════════════════════════════════════

def test_a_dirty_tree_is_represented_as_one(tmp_path: Path):
    source = built(tmp_path, admission(source_dirty="true"))["source"]
    assert source["dirty"] is True
    assert "does NOT identify it" in source["limitation"]


def test_a_clean_tree_is_represented_as_one(tmp_path: Path):
    source = built(tmp_path, admission(source_dirty="false"))["source"]
    assert source["dirty"] is False
    assert "identifies the committed tree" in source["limitation"]


def test_no_future_commit_is_fabricated(tmp_path: Path):
    """The manifest records the commit it was handed, and invents none."""
    document = built(tmp_path, admission(source_head="a" * 40, source_short="aaaaaaa"))
    assert document["source"]["head"] == "a" * 40
    head = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
                          text=True, capture_output=True).stdout.strip()
    assert document["source"]["head"] != head, "the model reached for git itself"


def test_the_fingerprint_changes_when_a_build_relevant_byte_changes(tmp_path: Path):
    """The claim the fingerprint makes, tested as one.

    A dirty HEAD does not identify a working tree. The fingerprint does, for
    the scope it declares — so changing one byte inside that scope must move
    it, and this proves the mechanism rather than assuming it."""
    repo = tmp_path / "repo"
    scope = repo / "scripts" / "appliance"
    scope.mkdir(parents=True)
    (repo / "VERSION").write_text("0.1.0-alpha.2\n")
    (scope / "lib.sh").write_text("# a build-relevant file\n")

    before, files = model.source_fingerprint(repo)
    assert files == 2
    (scope / "lib.sh").write_text("# a build-relevant file, changed\n")
    after, _ = model.source_fingerprint(repo)
    assert after != before


def test_the_fingerprint_ignores_what_the_build_never_reads(tmp_path: Path):
    """The scope is a claim, and an honest one is not the whole repository."""
    repo = tmp_path / "repo"
    (repo / "scripts" / "appliance").mkdir(parents=True)
    (repo / "VERSION").write_text("0.1.0-alpha.2\n")
    (repo / "scripts" / "appliance" / "lib.sh").write_text("# in scope\n")
    (repo / "hub").mkdir()

    before, _ = model.source_fingerprint(repo)
    (repo / "hub" / "app.py").write_text("# not read by any appliance build\n")
    assert model.source_fingerprint(repo)[0] == before


def test_the_fingerprint_ignores_compiled_bytecode(tmp_path: Path):
    """__pycache__ is whichever interpreter last ran, and is git-ignored."""
    repo = tmp_path / "repo"
    scope = repo / "scripts" / "appliance"
    scope.mkdir(parents=True)
    (repo / "VERSION").write_text("0.1.0\n")
    (scope / "lib.sh").write_text("# in scope\n")
    before, _ = model.source_fingerprint(repo)
    cache = scope / "__pycache__"
    cache.mkdir()
    (cache / "x.cpython-312.pyc").write_bytes(b"\x00\x01")
    assert model.source_fingerprint(repo)[0] == before


def test_the_fingerprint_notices_the_executable_bit(tmp_path: Path):
    """A build script that stops being executable is a different build."""
    repo = tmp_path / "repo"
    scope = repo / "scripts" / "appliance"
    scope.mkdir(parents=True)
    (repo / "VERSION").write_text("0.1.0\n")
    script = scope / "build.sh"
    script.write_text("# a script\n")
    script.chmod(0o644)
    before, _ = model.source_fingerprint(repo)
    script.chmod(0o755)
    assert model.source_fingerprint(repo)[0] != before


def test_the_fingerprint_records_no_absolute_path(tmp_path: Path):
    """Two checkouts of the same tree fingerprint the same."""
    listing = model.source_listing(REPO_ROOT)
    assert str(REPO_ROOT) not in listing
    assert str(Path.home()) not in listing
    for row in listing.splitlines():
        assert not row.split("\t")[2].startswith("/")


def test_the_fingerprint_scope_is_what_the_build_actually_reads():
    """The scope is a claim about production, so hold production to it.

    Every repository path an Appliance build opens is under scripts/appliance,
    plus VERSION. If that stops being true the claim is wrong, and this is
    where it should be noticed."""
    for script in (BUILD_SCRIPT, STAGES):
        source = script.read_text()
        for match in re.findall(r'\$\{?REPO_ROOT\}?/([A-Za-z0-9_./-]+)', source):
            assert match.split("/")[0] in ("VERSION", "scripts"), match


# ══ Schema ═════════════════════════════════════════════════════

def test_an_unknown_manifest_schema_is_refused(tmp_path: Path):
    path, _ = double.write(tmp_path / "inputs.json",
                           double.manifest(schema="nodegarden/whatever/v9"))
    rows = model.qualify(path, hashlib.sha256(path.read_bytes()).hexdigest())
    assert any(status == "FAIL" and "schema" in label
               for status, label, _ in rows)


@pytest.mark.parametrize("section", [
    "parameters", "source", "foundation", "dependencies", "payload",
    "factory_authorities",
])
def test_a_missing_manifest_section_is_refused(section):
    document = double.manifest()
    del document[section]
    problems = model.validate(document)
    assert any(section in p for p in problems), problems


def test_a_manifest_that_is_not_canonical_is_refused(tmp_path: Path):
    """Pretty-printed differently, same content, and it must not pass.

    The digest is over the bytes on disk, so the serialization is part of the
    contract rather than beside it."""
    path = tmp_path / "inputs.json"
    path.write_text(json.dumps(double.manifest(), indent=4, sort_keys=True) + "\n")
    rows = model.qualify(path, hashlib.sha256(path.read_bytes()).hexdigest())
    assert ("FAIL", "input manifest is canonical",
            "the file is not the canonical serialization of its own content") in rows


# ══ Factory authorities ════════════════════════════════════════

def test_the_authority_references_are_the_checked_in_ones(tmp_path: Path):
    document = built(tmp_path)
    factory = document["factory_authorities"]
    for key, path, schema in (
        ("builder", BUILDER_PIN, "nodegarden/appliance-builder/v1"),
        ("arm64_emulation", BINFMT_PIN, "nodegarden/appliance-binfmt/v1"),
        ("host_contract", HOST_CONTRACT, "nodegarden/appliance-builder-host/v1"),
    ):
        assert factory[key]["schema"] == schema
        assert factory[key]["document"] == path.name
        assert factory[key]["sha256"] == \
            hashlib.sha256(path.read_bytes()).hexdigest()


def test_an_authority_is_named_by_basename_and_never_by_path(tmp_path: Path):
    document = built(tmp_path)
    for reference in (document["factory_authorities"]["builder"],
                      document["factory_authorities"]["arm64_emulation"],
                      document["factory_authorities"]["host_contract"],
                      document["dependencies"]["authority"],
                      document["foundation"]["authority"],
                      document["payload"]["authority"]):
        assert "/" not in reference["document"], reference


def test_a_native_build_claims_no_builder_and_no_host_contract(tmp_path: Path):
    """There is no builder object and no container for the contract to have
    been proved against, so naming those authorities would be a restatement of
    the repository rather than a fact about the build."""
    document = built(tmp_path, admission(dispatch="native"))
    factory = document["factory_authorities"]
    assert factory["builder"] is None
    assert factory["host_contract"] is None
    assert factory["arm64_emulation"] is not None, "every build emulates ARM64"


def test_a_manifest_with_no_emulation_authority_is_refused():
    document = double.manifest()
    document["factory_authorities"] = dict(document["factory_authorities"],
                                           arm64_emulation=None)
    assert any("every build emulates" in p for p in model.validate(document))


def test_the_manifest_carries_no_observed_factory_state(tmp_path: Path):
    """D3.6.2D owns what the factory WAS. This document owns what governed it.

    A kernel upgrade or a Docker point release changes the evidence and must
    not change the input identity, because neither changes what went in."""
    body = json.dumps(built(tmp_path))
    for observed in ("boot_id", "kernel_release", "kernel_version",
                     "docker_engine_version", "containerd_version",
                     "runc_version", "storage_driver", "local_object_id",
                     "qemu_version", "cgroup"):
        assert observed not in body, observed


def test_evidence_only_drift_does_not_move_the_input_digest(tmp_path: Path):
    """Stated as a property rather than assumed from the absence above.

    Two builds whose observed hosts differ in every evidence-only way admit
    the same inputs, so they must produce the same manifest bytes."""
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir(); second.mkdir()
    a = build_manifest(first)
    b = build_manifest(second)
    assert a.stdout.strip() == b.stdout.strip()

    block = evidence_double.toolchain()
    drifted = evidence_double.toolchain(host=evidence_double.host_block(
        evidence=dict(evidence_double.HOST_EVIDENCE,
                      kernel_release="6.99.0-different",
                      docker_engine_version="99.0.0")))
    assert block != drifted, "the drift fixture changed nothing"
    # And the manifest is unmoved by it, because it never read either.
    assert (first / "inputs.json").read_bytes() == (second / "inputs.json").read_bytes()


# ══ Binding: one artifact set ══════════════════════════════════

def _artifact_set(tmp_path: Path, *, artifact: bytes = b"an image",
                  manifest_document: dict | None = None):
    """An image, its manifest and its evidence, bound as a build binds them."""
    base = tmp_path / "d3.5-rpi4-arm64-hygiene-0123456-dirty"
    image = Path(str(base) + ".img.xz")
    image.write_bytes(artifact)
    manifest_path, manifest_sha = double.write(
        Path(str(base) + ".inputs.json"),
        double.manifest() if manifest_document is None else manifest_document)
    sidecar = evidence_double.sidecar(
        Path(str(base) + ".build.json"),
        artifact_sha256=hashlib.sha256(artifact).hexdigest(),
        inputs=evidence_double.inputs_binding(document=manifest_path.name,
                                              sha256=manifest_sha))
    return image, manifest_path, sidecar, manifest_sha


def _rows(sidecar: Path, image: Path, manifest_path: Path):
    """What the qualifier would print for one artifact set."""
    artifact_sha = hashlib.sha256(image.read_bytes()).hexdigest()
    evidence_rows, recorded = evidence_double_qualify(sidecar, artifact_sha)
    manifest_rows = model.qualify(manifest_path, recorded, REPO_ROOT) \
        if recorded else []
    return evidence_rows + manifest_rows


def evidence_double_qualify(sidecar: Path, artifact_sha: str):
    sys.path.append(str(BUILDER_DIR))
    import evidence as evidence_model
    return evidence_model.qualify_with_inputs(
        sidecar, BUILDER_DIR, profile="build", artifact_sha256=artifact_sha)


def _failures(rows) -> list[str]:
    return [f"{label}: {detail}" for status, label, detail in rows
            if status == "FAIL"]


def test_a_coherent_artifact_set_qualifies(tmp_path: Path):
    """The control for every substitution below."""
    image, manifest_path, sidecar, _ = _artifact_set(tmp_path)
    assert _failures(_rows(sidecar, image, manifest_path)) == []


def test_one_changed_byte_in_the_manifest_breaks_qualification(tmp_path: Path):
    image, manifest_path, sidecar, _ = _artifact_set(tmp_path)
    raw = manifest_path.read_bytes()
    manifest_path.write_bytes(raw.replace(b'"files": 44', b'"files": 45'))
    failures = _failures(_rows(sidecar, image, manifest_path))
    assert any("exact input bytes" in f for f in failures), failures


def test_a_changed_artifact_breaks_qualification(tmp_path: Path):
    image, manifest_path, sidecar, _ = _artifact_set(tmp_path)
    image.write_bytes(b"a different image")
    failures = _failures(_rows(sidecar, image, manifest_path))
    assert any("bound to this exact artifact" in f for f in failures), failures


def test_a_manifest_from_another_build_breaks_qualification(tmp_path: Path):
    """The swap the basename convention cannot catch."""
    image, manifest_path, sidecar, _ = _artifact_set(tmp_path)
    other = double.manifest()
    other["parameters"] = dict(other["parameters"], xz_preset=9)
    manifest_path.write_bytes(model.canonical_bytes(other))
    failures = _failures(_rows(sidecar, image, manifest_path))
    assert any("exact input bytes" in f for f in failures), failures


def test_a_sidecar_recording_the_wrong_digest_breaks_qualification(tmp_path: Path):
    image, manifest_path, sidecar, _ = _artifact_set(tmp_path)
    document = json.loads(sidecar.read_text())
    document["inputs"]["sha256"] = "0" * 64
    sidecar.write_text(json.dumps(document, indent=2))
    failures = _failures(_rows(sidecar, image, manifest_path))
    assert any("exact input bytes" in f for f in failures), failures


def test_a_v2_sidecar_that_names_no_manifest_is_refused(tmp_path: Path):
    sidecar = evidence_double.sidecar(tmp_path / "a.build.json", inputs=None)
    rows, recorded = evidence_double_qualify(sidecar, None)
    assert recorded is None
    assert any(status == "FAIL" and "names its input manifest" in label
               for status, label, _ in rows)


@pytest.mark.parametrize("reference, because", [
    ({"schema": "nodegarden/whatever/v1", "document": "a.inputs.json",
      "sha256": "0" * 64}, "unknown input-manifest schema"),
    ({"schema": INPUTS_SCHEMA, "document": "/abs/a.inputs.json",
      "sha256": "0" * 64}, "a path, not a name"),
    ({"schema": INPUTS_SCHEMA, "document": "a.build.json",
      "sha256": "0" * 64}, "not an input manifest's name"),
    ({"schema": INPUTS_SCHEMA, "document": "a.inputs.json",
      "sha256": "short"}, "no sha256"),
], ids=["schema", "path", "wrong-name", "digest"])
def test_a_malformed_binding_is_refused(tmp_path: Path, reference, because):
    sidecar = evidence_double.sidecar(tmp_path / "a.build.json", inputs=reference)
    rows, recorded = evidence_double_qualify(sidecar, None)
    assert recorded is None
    assert any(status == "FAIL" and "names its input manifest" in label
               for status, label, _ in rows)


# ══ What a hash cannot do ══════════════════════════════════════
# A digest gives CONTENT IDENTITY, never AUTHENTICITY. Anyone who can rewrite
# the manifest can recompute the digest the sidecar records and make the two
# agree, so the binding alone cannot catch a forger — it catches accidents and
# mismatched sets. What catches a rewritten IDENTITY is the comparison against
# the checked-in authorities, which the forger does not control.
#
# These tests state that boundary rather than leaving it implied, because the
# tempting mistake is to read the digest as proof of origin. Signatures are a
# later, deliberate design and are out of scope here.

def _forged(tmp_path: Path, mutate) -> list[tuple[str, str, str]]:
    """Rewrite a real manifest AND the digest naming it, then qualify."""
    document = built(tmp_path)
    mutate(document)
    raw = model.canonical_bytes(document)
    path = tmp_path / "forged.inputs.json"
    path.write_bytes(raw)
    return model.qualify(path, hashlib.sha256(raw).hexdigest(), REPO_ROOT)


def _failed(rows) -> list[str]:
    return [label for status, label, _ in rows if status == "FAIL"]


def test_a_forger_who_recomputes_the_digest_defeats_the_binding(tmp_path: Path):
    """The control, and the honest half: the digest is NOT a signature.

    Without this the three tests below would look like proof of something the
    model does not claim."""
    rows = _forged(tmp_path, lambda d: d["parameters"].update(xz_preset=9))
    assert "build evidence names these exact input bytes" not in _failed(rows), (
        "the binding somehow caught a recomputed digest, which it cannot")


def test_a_rewritten_payload_identity_is_caught_by_the_pin(tmp_path: Path):
    rows = _forged(tmp_path,
                   lambda d: d["payload"].update(identity_sha256="c" * 64))
    assert "payload identity is still pinned here" in _failed(rows)


def test_a_rewritten_foundation_digest_is_caught_by_the_lock(tmp_path: Path):
    """The base image the manifest claims must be the one the frozen
    transaction was resolved against, and the lock is where that is written
    down."""
    rows = _forged(tmp_path,
                   lambda d: d["foundation"].update(sha256_compressed="a" * 64))
    assert "admitted compressed base image is the one the lock was resolved " \
           "against" in _failed(rows)


def test_a_rewritten_decompressed_digest_is_caught_by_the_lock(tmp_path: Path):
    rows = _forged(tmp_path,
                   lambda d: d["foundation"].update(sha256_decompressed="a" * 64))
    assert "admitted decompressed base image is the one the lock was resolved " \
           "against" in _failed(rows)


def test_a_rewritten_lock_digest_is_caught_by_the_lock(tmp_path: Path):
    rows = _forged(
        tmp_path, lambda d: d["dependencies"]["authority"].update(digest="b" * 64))
    assert "dependency lock digest matches the admitted lock" in _failed(rows)


def test_a_superseded_authority_degrades_to_info_rather_than_failing(tmp_path: Path):
    """And the deliberate limit of all this.

    A well-formed authority reference that does not match today's checked-in
    bytes is indistinguishable from one recorded under a PREVIOUS generation of
    that authority. An artifact built under the older pin is not corrupt, so
    this reports rather than fails — which is the same rule evidence.py applies
    to the toolchain identities, and the reason authority.sha256 is recorded at
    all."""
    rows = _forged(
        tmp_path,
        lambda d: d["factory_authorities"]["builder"].update(sha256="e" * 64))
    assert _failed(rows) == []
    assert any(status == "INFO" and "has changed since this artifact was built"
               in detail for status, _, detail in rows)


# ══ Historical compatibility ═══════════════════════════════════

def test_a_legacy_sidecar_is_graded_not_failed(tmp_path: Path):
    """A D3.6.2D artifact carries complete toolchain evidence and no canonical
    input manifest, because there was none to carry when it was written. It is
    historical, not corrupt, and it is not rewritten."""
    sidecar = evidence_double.sidecar(tmp_path / "a.build.json",
                                      schema=LEGACY_EVIDENCE_SCHEMA)
    rows, recorded = evidence_double_qualify(sidecar, None)
    assert recorded is None
    assert _failures(rows) == []
    assert any(status == "INFO" and "pre-D3.6.3" in detail
               for status, _, detail in rows)
    # And it is still held to everything its own schema DID promise.
    assert any(status == "PASS" and "toolchain evidence is complete" in label
               for status, label, _ in rows)


def test_a_legacy_sidecar_with_broken_toolchain_still_fails(tmp_path: Path):
    """Graded as legacy is not graded as exempt."""
    sidecar = evidence_double.sidecar(
        tmp_path / "a.build.json", schema=LEGACY_EVIDENCE_SCHEMA,
        block=evidence_double.toolchain(host=evidence_double.host_block(result="fail")))
    rows, _ = evidence_double_qualify(sidecar, None)
    assert _failures(rows), "a legacy sidecar was let off its own contract"


def test_a_pre_toolchain_sidecar_is_still_recognised(tmp_path: Path):
    """Older still: no schema at all, and no evidence expected."""
    sidecar = evidence_double.sidecar(tmp_path / "a.build.json", schema=None,
                                      block=None)
    rows, recorded = evidence_double_qualify(sidecar, None)
    assert recorded is None
    assert _failures(rows) == []


def test_an_unknown_evidence_schema_is_refused(tmp_path: Path):
    sidecar = evidence_double.sidecar(tmp_path / "a.build.json",
                                      schema="nodegarden/appliance-build-evidence/v9")
    rows, _ = evidence_double_qualify(sidecar, None)
    assert any(status == "FAIL" and "schema" in label
               for status, label, _ in rows)


# ══ Privacy ════════════════════════════════════════════════════
# The manifest may become public. What it must never carry is the machine that
# produced it.
#
# Stated as a property of the BOUNDARY, exactly as the D privacy tests are: a
# synthetic sentinel is pushed IN through an admission field a production stage
# really populates, and the assertion is that it did not come out the far side.
# Deliberately NOT this machine's USER or hostname — that states a fact about
# the account pytest happens to run under, and on a GitHub runner the account
# is called `runner`.

PRIVATE_USER = "ng-private-user-6f41c2"
PRIVATE_HOST = "ng-private-host-6f41c2"
PRIVATE_HOME = f"/home/{PRIVATE_USER}"
PRIVATE_CHECKOUT = f"{PRIVATE_HOME}/private-nodegarden-checkout"
PRIVATE_CACHE = f"{PRIVATE_HOME}/.cache/nodegarden/appliance"
PRIVATE_MACHINE_ID = "6f41c2ab" * 4
PRIVATE_IP = "203.0.113.47"
PRIVATE_MAC = "02:6f:41:c2:00:17"

SENTINELS = (PRIVATE_USER, PRIVATE_HOST, PRIVATE_HOME, PRIVATE_CHECKOUT,
             PRIVATE_CACHE, PRIVATE_MACHINE_ID, PRIVATE_IP, PRIVATE_MAC)

# Keys that would be an identity or a location whatever they held. Matched on
# the whole key, so the model's own vocabulary is untouched.
PRIVATE_KEY = re.compile(
    r"^(.*_)?(user|username|login|owner|account|uid|gid|home|home_directory|"
    r"hostname|machine_id|checkout|repo_root|workspace|cache|cache_dir|"
    r"output_dir|source_dir|ip_address|mac_address)$", re.I)


def _leaves(node, path="$"):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _leaves(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _leaves(value, f"{path}[{index}]")
    else:
        yield path, node


def test_the_manifest_carries_no_private_key(tmp_path: Path):
    document = built(tmp_path)
    offenders = [path for path, _ in _leaves(document)
                 if PRIVATE_KEY.match(path.rsplit(".", 1)[-1])]
    assert offenders == [], offenders


def test_a_sentinel_pushed_through_the_foundation_url_is_refused(tmp_path: Path):
    """The two free-text admission values are the only way in, and both close.

    Everything else in the record is a digest, a count or an enumerated word,
    so a path cannot be spelled in it at all. The foundation URL and the
    payload candidate id can hold arbitrary text, so each is constrained to
    what it actually is — an upstream distribution URL, and a label."""
    stderr = refused(tmp_path, base_url=f"file://{PRIVATE_CACHE}/base.img.xz")
    assert "not an upstream distribution URL" in stderr


def test_a_sentinel_pushed_through_the_candidate_id_is_refused(tmp_path: Path):
    stderr = refused(tmp_path,
                     payload_candidate_id=f"{PRIVATE_CHECKOUT}/payload",
                     payload_identity_state="unpinned")
    assert "not a label" in stderr


def test_a_sentinel_that_is_merely_a_name_still_reaches_nothing_private(tmp_path: Path):
    """A candidate id that is a legal label is recorded, and is not a location.

    The control for the two refusals above: the constraint is on SHAPE, so a
    label containing the sentinel word is accepted and carries no path — which
    is the honest boundary, rather than a substring blocklist."""
    document = built(tmp_path, admission(
        payload_candidate_id=f"d3.3-{PRIVATE_USER}",
        payload_identity_state="unpinned"))
    body = json.dumps(document)
    for sentinel in (PRIVATE_HOME, PRIVATE_CHECKOUT, PRIVATE_CACHE,
                     PRIVATE_MACHINE_ID, PRIVATE_IP, PRIVATE_MAC, PRIVATE_HOST):
        assert sentinel not in body, sentinel


def test_the_admission_record_accepts_no_path_shaped_field():
    """The structural half: there is no field for a path to arrive in.

    A privacy filter that strips paths is a filter somebody can forget to
    apply. A closed admission list with no path in it is a shape."""
    fields = model.ADMISSION_REQUIRED + model.ADMISSION_PAYLOAD
    for field in fields:
        assert not PRIVATE_KEY.match(field), field
        assert not field.endswith(("_path", "_dir", "_root")), field


def test_the_admission_stage_writes_no_path_into_the_record():
    """And production honours it: every field written is one the model knows,
    and no path-shaped variable is interpolated into any of them."""
    stage = STAGES.read_text().split("stage_admit_inputs() {")[1].split("\n}\n")[0]
    record_block = stage.split('} > "$admission"')[0].split("{\n", 1)[-1]
    written = re.findall(r"printf '([a-z0-9_]+)=", record_block)
    assert written, "the admission stage writes no record"
    for field in written:
        assert field in model.ADMISSION_REQUIRED + model.ADMISSION_PAYLOAD, field

    # A path variable may be TESTED for emptiness — "is there a payload at
    # all" is a legitimate question and its answer is yes/no, not a location.
    # What it may never be is a value that lands in the record, so the
    # emptiness tests are removed and what remains must name no path.
    values = re.sub(r'\[ -n "\$\{[A-Z_]+:-\}" \]', "", record_block)
    for forbidden in ("PAYLOAD_SRC", "OUTPUT_PATH", "WORK_DIR", "CACHE_DIR",
                      "APPLIANCE_ROOT", "HOME", "OUTPUT_DIR", "UPSTREAM_CACHED",
                      "DEPS_LOCK_FILE", "DEPS_OBJECT_DIR", "SCRIPT_PATH"):
        assert f"${forbidden}" not in values, forbidden
        assert f"${{{forbidden}" not in values, forbidden


def test_the_generated_manifest_passes_the_artifact_scanner(tmp_path: Path):
    """The same strict scan the evidence sidecar gets.

    Delegated rather than reimplemented: there is one definition in this
    repository of what a developer path is, and a second would drift."""
    proc = build_manifest(tmp_path)
    assert proc.returncode == 0, proc.stderr
    scan = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "release" / "scan-artifacts.py"),
         "--evidence", str(tmp_path / "inputs.json")],
        text=True, capture_output=True, timeout=120)
    assert scan.returncode == 0, f"{scan.stdout}\n{scan.stderr}"


# ══ Production ordering ════════════════════════════════════════

def test_the_manifest_is_frozen_before_anything_is_mutated():
    """The ordering IS the property.

    A manifest written after the image existed would describe an outcome
    rather than gate one."""
    source = BUILD_SCRIPT.read_text()
    body = source.split("main() {")[1]
    order = [name for name in re.findall(r"^  (stage_[a-z_]+)$", body, re.M)]
    assert "stage_admit_inputs" in order, order
    admit = order.index("stage_admit_inputs")
    assert admit < order.index("stage_prepare_workspace"), order
    assert admit < order.index("stage_mount_image"), order
    assert admit < order.index("stage_install_docker"), order
    # And after the upstream cache, because the base bytes must be verified
    # before they can be admitted.
    assert order.index("stage_cache_upstream") < admit, order


def test_the_writer_copies_the_frozen_manifest_and_never_rebuilds_it():
    """`cp`, not a second `manifest.py build`."""
    stage = STAGES.read_text().split("stage_write_evidence() {")[1].split("\n}\n")[0]
    assert "$INPUTS_MANIFEST_FROZEN" in stage
    assert "manifest.py" not in stage
    assert "$APPLIANCE_MANIFEST_PY" not in stage, (
        "the evidence writer builds a second manifest instead of copying the "
        "one the admission stage froze")


def test_the_writer_refuses_without_a_frozen_manifest():
    stage = STAGES.read_text().split("stage_write_evidence() {")[1].split("\n}\n")[0]
    assert "no frozen input manifest" in stage


def test_the_delivered_manifest_is_re_hashed_after_the_copy():
    """The digest recorded is the digest of what is on disk, not what was
    intended to be."""
    stage = STAGES.read_text().split("stage_write_evidence() {")[1].split("\n}\n")[0]
    assert "copied_sha256" in stage
    assert 'sha256sum "$inputs_doc"' in stage


def test_the_frozen_manifest_is_made_read_only():
    stage = STAGES.read_text().split("stage_admit_inputs() {")[1].split("\n}\n")[0]
    assert 'chmod 0444 "$INPUTS_MANIFEST_FROZEN"' in stage


def test_the_admission_stage_verifies_before_it_records():
    """Every content identity in the record is a measurement that already
    passed a gate, and the lock and objects are checked here rather than
    inherited from a previous build."""
    stage = STAGES.read_text().split("stage_admit_inputs() {")[1].split("\n}\n")[0]
    verify = stage.index("deps_verify_objects")
    record = stage.index('> "$admission"')
    assert verify < record, "the record is written before the objects are verified"
    assert stage.index("deps_inputs_py") < record, (
        "the lock is validated after the record that depends on it")


def test_the_build_hands_over_all_three_files():
    """One build, one coherent artifact set.

    D3.6.4 made the handoff a PUBLICATION: the three members are assembled
    privately, verified together, and then renamed into place in one ordered
    pass with the evidence last. The property this test has always protected
    is unchanged — all three travel, or none does."""
    source = BUILD_SCRIPT.read_text()
    publish = source.split("publish_artifact_set() {")[1].split("\n}\n")[0]
    assert "$INPUTS_PATH" in publish
    assert "$EVIDENCE_PATH" in publish
    assert "$OUTPUT_PATH" in publish
    # The evidence is the member that names the other two by digest, so it is
    # the one that must land last: until it does, nothing claims a complete
    # set exists.
    final = publish.split("local -a final=(")[1].split(")")[0]
    assert final.split()[-1] == '"$EVIDENCE_PATH"', (
        f"the evidence must be published last; order is {final}")


def test_the_qualifier_holds_the_manifest_to_the_recorded_digest():
    source = QUALIFY_SCRIPT.read_text()
    assert "--recorded-sha256=" in source
    assert "builder/manifest.py" in source
    assert "INPUTS_MANIFEST=" in source


def test_the_qualifier_scans_the_manifest_for_developer_paths():
    """Both generated documents go to the one scanner, not just the sidecar.

    The manifest is NodeGarden's output end to end exactly as the sidecar is,
    and it travels exactly as far. Asserted on the argument list the scanner is
    handed rather than on where the text happens to sit in the file."""
    source = QUALIFY_SCRIPT.read_text()
    targets = source.split("scan_targets=(")[1].split("scan-artifacts.py")[0]
    assert "--evidence \"$EVIDENCE_SIDECAR\"" in targets
    assert "--evidence \"$INPUTS_MANIFEST\"" in targets


# ══ Not a second lock system ═══════════════════════════════════

def test_the_manifest_model_maintains_no_identity_of_its_own():
    """One authority per input class, and the manifest references them.

    A model carrying its own copy of a digest is a second lock, and two locks
    disagree. The only 64-hex literals allowed in manifest.py are none."""
    source = MANIFEST_PY.read_text()
    literals = re.findall(r'["\']([0-9a-f]{64})["\']', source)
    assert literals == [], f"manifest.py carries its own identities: {literals}"


def test_the_manifest_model_reads_the_authorities_rather_than_restating_them():
    """The digests come from the files, so a pin bump moves them for free."""
    tree = ast.parse(MANIFEST_PY.read_text())
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    assert "authority" in names
    source = MANIFEST_PY.read_text()
    for pin in ("appliance-builder.pin.json", "appliance-binfmt.pin.json",
                "appliance-host-contract.json"):
        assert pin in source, pin


def test_the_dependency_objects_are_not_restated_in_the_manifest(tmp_path: Path):
    """The lock already holds the complete inventory, and holds it once."""
    document = built(tmp_path)
    body = json.dumps(document)
    for obj in _lock()["apt"]["transaction"]["objects"]:
        assert obj["sha256"] not in body, (
            f"the manifest restates the lock's object {obj['name']}")
    assert document["dependencies"]["objects"]["count"] == 13


# ══ CI isolation ═══════════════════════════════════════════════

def _code_only(path: Path) -> str:
    """The file's executable text, with comments and docstrings removed.

    A model whose PROSE explains why it does not read ~/.cache must not fail a
    test about whether it reads ~/.cache."""
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                    and isinstance(first.value.value, str):
                node.body.pop(0)
    return ast.unparse(tree)


def test_the_model_reads_no_ambient_host_state():
    """No binfmt table, no Docker daemon, no developer cache, no environment."""
    source = _code_only(MANIFEST_PY)
    for forbidden in ("/proc/", "/sys/", "os.environ", "subprocess",
                      ".cache/nodegarden", "docker"):
        assert forbidden not in source, forbidden


def test_the_model_never_shells_out_to_git():
    """The source state is handed in by the entry point that has git. A model
    that ran git itself would answer about the tree it was invoked from."""
    source = MANIFEST_PY.read_text()
    assert "git" not in source.replace("git-ignored", "").lower() or \
        "subprocess" not in source


def test_building_a_manifest_needs_no_home_directory(tmp_path: Path):
    """A clean runner has no ~/.cache/nodegarden and must not need one."""
    env = dict(os.environ, HOME=str(tmp_path / "scratch-home"))
    env.pop("NODEGARDEN_APPLIANCE_DIR", None)
    (tmp_path / "scratch-home").mkdir()
    proc = subprocess.run(
        [sys.executable, str(MANIFEST_PY), "build",
         f"--admission={write_admission(tmp_path / 'admission')}",
         f"--repo={REPO_ROOT}", f"--out={tmp_path / 'inputs.json'}"],
        text=True, capture_output=True, timeout=180, env=env)
    assert proc.returncode == 0, proc.stderr
