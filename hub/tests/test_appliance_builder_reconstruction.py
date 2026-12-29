"""The approved Appliance builder can be rebuilt from frozen provenance.

D3.6.2A1 made the builder a frozen INPUT: one preserved OCI object that every
Appliance entry point verifies and consumes, and that nothing rebuilds. This
pass answers the question A1 left open — if that object were LOST, could the
approved builder be reconstructed and independently checked? — without
disturbing a single thing about how a normal release consumes it.

So there are two families of property here, and the second matters as much as
the first:

* the RECOVERY AUTHORITY really freezes what a reconstruction needs — the
  exact base OCI digest, the historical Debian snapshot coordinate, the exact
  package transaction, and the final package state it must land on. Every one
  of those is tested by taking it away or moving it and watching production
  code refuse;

* the RELEASE PATH is untouched. Reconstruction is an explicit operator
  command, no entry point can reach it, the entry points still contain no
  `docker build` at all, and a reconstructed candidate can never be written to
  the tag the entry points consume.

WHY THE SCHEMA TESTS MUTATE A REAL LOCK

Each one starts from the checked-in lock, changes exactly one thing, and
hands it to the real loader through the real CLI. That way the accept case and
the refusal cases differ by one field, and a test cannot pass because the
fixture drifted away from the thing it is supposed to model.

THE TWO IDENTITIES

A reconstruction does not reproduce the approved config digest, and cannot:
the approved config blob carries the nanosecond wall-clock instant its build
finished. So this suite holds the two answers apart and tests each on its own
terms —

    exact_object_identity_match     candidate vs appliance-builder.pin.json
    semantic_reconstruction_match   candidate vs appliance-builder.reconstruct.json

— and the security-critical case gets its own test: the very object A2
validates as a recovery candidate must still be REFUSED by the unmodified A1
release gate. If that ever passes both ways, a reconstruction has become
silently releasable.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
BUILDER_DIR = APPLIANCE / "builder"
RECONSTRUCT_PY = BUILDER_DIR / "reconstruct.py"
RECONSTRUCT_SH = APPLIANCE / "reconstruct-appliance-builder.sh"
LOCK = BUILDER_DIR / "appliance-builder.reconstruct.json"
PIN = BUILDER_DIR / "appliance-builder.pin.json"
RUNNER_DOCKERFILE = APPLIANCE / "runner" / "Dockerfile"

SCHEMA = "nodegarden/appliance-builder-reconstruction/v1"
AUTHORITY_TAG = "nodegarden/appliance-builder:1"

# Restated from the audit, so that moving the base image has to be a
# deliberate edit in two places — the same discipline the pin file gets.
BASE_DIGEST = "sha256:d7e12182ce18b85b93007c1dedf31f2d29e01ccf3182cc4017c709b6259bc132"
SNAPSHOT_STAMP = "20260824T000000Z"
SNAPSHOT_EPOCH = 1787529600

# Measured against the exact base: 78 packages in, 46 added, 124 out.
BASE_PACKAGES = 78
ADDED_PACKAGES = 46
FINAL_PACKAGES = 124


# ══ Production code, loaded once ═══════════════════════════════

def _load_module():
    spec = importlib.util.spec_from_file_location("ng_reconstruct", RECONSTRUCT_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


reconstruct = _load_module()


def _load_builder():
    spec = importlib.util.spec_from_file_location(
        "ng_builder", BUILDER_DIR / "builder.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder_module = _load_builder()


def _cli(*args: str, lock: Path | None = None, expect: int | None = None):
    """Drive the real reconstruct.py CLI."""
    env = dict(os.environ)
    if lock is not None:
        env["NG_APPLIANCE_BUILDER_RECONSTRUCT"] = str(lock)
    proc = subprocess.run(
        ["python3", str(RECONSTRUCT_PY), *args],
        text=True, capture_output=True, timeout=120, env=env, cwd=str(REPO_ROOT),
    )
    if expect is not None:
        assert proc.returncode == expect, (
            f"expected exit {expect}, got {proc.returncode}\n"
            f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
        )
    return proc


@pytest.fixture
def lock_doc() -> dict:
    return json.loads(LOCK.read_text())


def _write(tmp_path: Path, doc: dict) -> Path:
    path = tmp_path / "reconstruct.json"
    path.write_text(json.dumps(doc, indent=2))
    return path


def _refused(tmp_path: Path, doc: dict) -> str:
    """A mutated lock must be refused by the real loader, on stderr."""
    proc = _cli("lock", lock=_write(tmp_path, doc), expect=1)
    return proc.stderr


# ══ The lock is an authority, and only its own ═════════════════

def test_the_lock_freezes_every_reconstruction_input():
    doc = json.loads(LOCK.read_text())
    assert doc["schema"] == SCHEMA
    assert doc["base"]["digest"] == BASE_DIGEST
    assert doc["snapshot"]["timestamp"] == SNAPSHOT_STAMP
    assert doc["expected"]["package_count"] == FINAL_PACKAGES
    assert len(doc["transaction"]["resolution_pins"]) == ADDED_PACKAGES
    assert doc["base"]["package_count"] == BASE_PACKAGES
    _cli("lock", expect=0)


def test_the_lock_never_restates_the_approved_identity():
    """Identity lives in the pin. A lock that also claimed to know it would be
    a second answer to a question that must have exactly one."""
    identity = json.loads(PIN.read_text())["identity"]
    raw = LOCK.read_text()
    assert identity["config_digest"] not in raw
    for diff_id in identity["diff_ids"]:
        assert diff_id not in raw
    # It names the pin instead, and the pin it names is really there.
    assert json.loads(raw)["identity_authority"] == PIN.name
    assert (LOCK.parent / json.loads(raw)["identity_authority"]).is_file()


def test_the_comparison_reads_its_expectation_from_the_pin(lock_doc):
    """Not from the lock — including when the lock is a mutated copy."""
    assert reconstruct.pin_for(lock_doc)["identity"] == \
        json.loads(PIN.read_text())["identity"]


def test_an_unknown_schema_is_refused(tmp_path, lock_doc):
    lock_doc["schema"] = "nodegarden/appliance-builder-reconstruction/v99"
    assert "Unknown builder reconstruction schema" in _refused(tmp_path, lock_doc)


def test_a_missing_lock_is_refused(tmp_path):
    proc = _cli("lock", lock=tmp_path / "absent.json", expect=1)
    assert "missing" in proc.stderr


# ══ The base cannot drift ══════════════════════════════════════

def test_the_locked_base_is_the_one_the_source_dockerfile_pins():
    """The lock and the Dockerfile must name ONE base image.

    The Dockerfile's FROM is what the approved builder was actually built
    from; the lock is what a reconstruction would start from. If those two
    ever disagree, the reconstruction is of a different builder."""
    froms = re.findall(r"^FROM\s+(\S+)", RUNNER_DOCKERFILE.read_text(), re.M)
    assert froms == [f"debian:trixie-slim@{BASE_DIGEST}"]
    doc = json.loads(LOCK.read_text())
    assert froms[0] == f"{doc['base']['reference']}@{doc['base']['digest']}"


def test_a_missing_base_digest_is_refused(tmp_path, lock_doc):
    del lock_doc["base"]["digest"]
    assert "base.digest" in _refused(tmp_path, lock_doc)


@pytest.mark.parametrize("bad", ["", "latest", "d7e12182", "sha512:" + "a" * 64,
                                 "sha256:" + "a" * 63])
def test_a_base_that_is_not_an_exact_oci_digest_is_refused(tmp_path, lock_doc, bad):
    lock_doc["base"]["digest"] = bad
    stderr = _refused(tmp_path, lock_doc)
    assert "base.digest" in stderr or "not a sha256 OCI digest" in stderr


def test_the_generated_dockerfile_starts_from_the_locked_digest(lock_doc):
    text = reconstruct.dockerfile(lock_doc)
    assert f"FROM debian:trixie-slim@{BASE_DIGEST}" in text


def test_a_substituted_base_digest_reaches_the_generated_dockerfile(lock_doc):
    """Non-vacuity: the Dockerfile really is generated FROM the lock."""
    lock_doc["base"]["digest"] = "sha256:" + "b" * 64
    assert ("sha256:" + "b" * 64) in reconstruct.dockerfile(lock_doc)
    assert BASE_DIGEST not in reconstruct.dockerfile(lock_doc)


# ══ The snapshot coordinate cannot be omitted or substituted ═══

def test_the_snapshot_timestamp_and_its_epoch_agree():
    """Both are recorded because both were independently attested — the
    sources-file comment and the base image's own debuerreotype invocation,
    `@1787529600`. Recording two forms of one coordinate is only useful if
    they are checked against each other."""
    import datetime as dt
    doc = json.loads(LOCK.read_text())
    assert doc["snapshot"]["epoch"] == SNAPSHOT_EPOCH
    derived = dt.datetime.fromtimestamp(
        doc["snapshot"]["epoch"], dt.timezone.utc
    ).strftime("%Y%m%dT%H%M%SZ")
    assert derived == doc["snapshot"]["timestamp"] == SNAPSHOT_STAMP


def test_all_three_suites_are_locked_across_both_archives():
    """Every one of them is load-bearing, and that was measured.

    python3.13-minimal and libpython3.13-minimal exist only in trixie-updates;
    fdisk, libfdisk1 and libexpat1 exist only in trixie-security. A lock that
    dropped either suite would describe an unsatisfiable transaction."""
    archives = json.loads(LOCK.read_text())["snapshot"]["archives"]
    by_name = {a["name"]: a for a in archives}
    assert set(by_name) == {"debian", "debian-security"}
    assert by_name["debian"]["suites"] == ["trixie", "trixie-updates"]
    assert by_name["debian-security"]["suites"] == ["trixie-security"]


def test_every_locked_suite_reaches_the_generated_dockerfile(lock_doc):
    text = reconstruct.dockerfile(lock_doc)
    for archive in lock_doc["snapshot"]["archives"]:
        assert f"/{archive['name']}/{SNAPSHOT_STAMP}" in text
        assert f"Suites: {' '.join(archive['suites'])}" in text


def test_the_generated_dockerfile_resolves_no_live_debian_repository(lock_doc):
    """The whole point. A reconstruction that reached deb.debian.org would be
    assembling today's packages while calling itself a recovery."""
    text = reconstruct.dockerfile(lock_doc)
    assert "deb.debian.org" not in text
    assert "snapshot.debian.org" in text
    # And the base image's own live sources are replaced BEFORE the first
    # update, not after it.
    assert text.index("sources.list.d/debian.sources") < text.index("apt-get update")


def test_the_snapshot_scaffolding_never_survives_into_the_image(lock_doc):
    """The sources file is restored and the pins removed in the same layer, so
    a reconstructed builder's filesystem is not distinguishable from the
    approved one by the fact that it was reconstructed."""
    text = reconstruct.dockerfile(lock_doc)
    assert "mv /var/tmp/ng.sources.orig /etc/apt/sources.list.d/debian.sources" in text
    assert "rm -f /etc/apt/preferences.d/99-nodegarden-reconstruct" in text
    assert "/etc/apt/apt.conf.d/99-nodegarden-reconstruct" in text
    # One RUN, so there is no intermediate layer holding the scaffolding.
    assert len(re.findall(r"^RUN ", text, re.M)) == 1


def test_a_lock_without_a_snapshot_is_refused(tmp_path, lock_doc):
    del lock_doc["snapshot"]["timestamp"]
    assert "snapshot.timestamp" in _refused(tmp_path, lock_doc)


def test_a_lock_without_snapshot_archives_is_refused(tmp_path, lock_doc):
    lock_doc["snapshot"]["archives"] = []
    assert "snapshot.archives" in _refused(tmp_path, lock_doc)


def test_an_archive_missing_its_suites_is_refused(tmp_path, lock_doc):
    del lock_doc["snapshot"]["archives"][0]["suites"]
    assert "suites" in _refused(tmp_path, lock_doc)


# ══ Package versions cannot drift ══════════════════════════════

def _dockerfile_requested() -> list[str]:
    """The package names the SOURCE Dockerfile actually asks for."""
    joined = RUNNER_DOCKERFILE.read_text().replace("\\\n", " ")
    line = next(l for l in joined.splitlines() if "apt-get install" in l)
    tail = line.split("apt-get install", 1)[1].split("&&")[0]
    return [tok for tok in tail.split() if not tok.startswith("-")]


def test_the_locked_request_is_the_source_dockerfiles_request():
    """The one place the lock and the readable Dockerfile could drift apart.

    The Dockerfile is kept as-is — its RUN text is embedded verbatim in the
    approved builder's own OCI history, so it is the last artifact in the tree
    that still corresponds byte-for-byte to what the approved builder ran. It
    is therefore not GENERATED from the lock, which leaves exactly one seam:
    someone editing its package list and not the lock. This is that seam."""
    locked = [e["package"] for e in
              json.loads(LOCK.read_text())["transaction"]["requested"]]
    assert sorted(locked) == sorted(_dockerfile_requested())


def test_every_requested_package_is_installed_at_an_exact_version(lock_doc):
    text = reconstruct.dockerfile(lock_doc)
    install = next(l for l in text.splitlines() if "apt-get install" in l)
    for entry in lock_doc["transaction"]["requested"]:
        assert f"{entry['package']}={entry['version']}" in install


def test_every_resolution_pin_reaches_the_generated_dockerfile(lock_doc):
    text = reconstruct.dockerfile(lock_doc)
    for entry in lock_doc["transaction"]["resolution_pins"]:
        assert f"'Package: {entry['package']}'" in text
        assert f"'Pin: version {entry['version']}'" in text


def test_the_closure_is_pinned_without_being_marked_manually_installed(lock_doc):
    """Only the 14 requested packages go on the apt-get command line.

    Naming all 46 there would force the whole closure to be recorded as
    manually installed, and /var/lib/apt/extended_states — a real file in the
    real image — would then differ from the approved builder's. The other 32
    are constrained by apt preferences instead, which changes what apt PICKS
    without changing what apt RECORDS."""
    text = reconstruct.dockerfile(lock_doc)
    install = next(l for l in text.splitlines() if "apt-get install" in l)
    requested = {e["package"] for e in lock_doc["transaction"]["requested"]}
    assert len(requested) == 14
    for entry in lock_doc["transaction"]["resolution_pins"]:
        if entry["package"] not in requested:
            assert f" {entry['package']}=" not in install


def test_a_requested_package_without_an_exact_version_is_refused(tmp_path, lock_doc):
    del lock_doc["transaction"]["requested"][0]["version"]
    assert "no exact version" in _refused(tmp_path, lock_doc)


def test_a_resolution_pin_without_an_architecture_is_refused(tmp_path, lock_doc):
    del lock_doc["transaction"]["resolution_pins"][0]["architecture"]
    assert "architecture" in _refused(tmp_path, lock_doc)


def test_an_empty_transaction_is_refused(tmp_path, lock_doc):
    lock_doc["transaction"]["requested"] = []
    assert "transaction.requested" in _refused(tmp_path, lock_doc)


def test_a_drifted_package_version_reaches_the_generated_dockerfile(lock_doc):
    """Non-vacuity: versions really are read from the lock, not hardcoded."""
    lock_doc["transaction"]["requested"][0]["version"] = "9.9.9-nonsense"
    assert "9.9.9-nonsense" in reconstruct.dockerfile(lock_doc)


# ══ The expected final state ═══════════════════════════════════

def test_the_lock_expects_the_approved_final_package_state():
    doc = json.loads(LOCK.read_text())
    assert doc["expected"]["package_count"] == FINAL_PACKAGES
    assert len(doc["expected"]["package_state_sha256"]) == 64
    # The arithmetic the transaction claims: the base, plus the closure,
    # with nothing removed or upgraded, is the final state.
    assert doc["transaction"]["removed"] == []
    assert doc["transaction"]["changed"] == []
    assert doc["base"]["package_count"] + len(doc["transaction"]["resolution_pins"]) \
        == doc["expected"]["package_count"]


def test_a_lock_without_an_expected_final_state_is_refused(tmp_path, lock_doc):
    del lock_doc["expected"]["package_state_sha256"]
    assert "expected.package_state_sha256" in _refused(tmp_path, lock_doc)


def test_a_lock_without_an_expected_count_is_refused(tmp_path, lock_doc):
    del lock_doc["expected"]["package_count"]
    assert "expected.package_count" in _refused(tmp_path, lock_doc)


# ══ Reconstruction is explicit, and reaches nothing ════════════

TRANSFORMATION_ENTRY_POINTS = [
    "build-appliance-image.sh",
    "qualify-appliance-image.sh",
    "acquire-appliance-dependencies.sh",
    "deps/prove-offline-install.sh",
]


def _uncommented(path: Path) -> str:
    return "\n".join(
        line for line in path.read_text().splitlines()
        if not line.lstrip().startswith("#")
    )


# Same shape as the A1 suite's guard, and for the same reason: the separator
# is horizontal whitespace or a line continuation, NEVER a bare newline. A
# `\s+` here reaches across the whole file and cheerfully matches a `docker
# run` on one line against the word "build" forty lines later.
_SEP = r"(?:[ \t]|\\\n)+"
_ARG = r"[^\s;|&]+"
DOCKER_BUILD = re.compile(rf"docker{_SEP}(?:{_ARG}{_SEP})*?build\b")


@pytest.mark.parametrize("name", TRANSFORMATION_ENTRY_POINTS)
def test_no_entry_point_can_reach_the_reconstruction_command(name):
    """Reconstruction is out-of-band recovery. A release that could invoke it
    would be a release constructing its own toolchain — which is the entire
    thing D3.6.2A1 removed."""
    text = _uncommented(APPLIANCE / name)
    assert RECONSTRUCT_SH.name not in text
    assert "reconstruct.py" not in text
    assert "reconstruct" not in text.lower()


def test_nothing_but_the_operator_command_can_invoke_reconstruction():
    """Across the whole Appliance tree.

    Scoped to INVOCATION rather than to the word: builder.py's docstring now
    explains the exact-object/equivalence distinction at length, and prose
    about a boundary is not a crossing of it. What must not exist anywhere is
    something that RUNS the reconstruction path."""
    allowed = {RECONSTRUCT_SH.name, "reconstruct.py"}
    for path in sorted(APPLIANCE.rglob("*.sh")) + sorted(APPLIANCE.rglob("*.py")):
        if path.name in allowed:
            continue
        text = _uncommented(path)
        rel = path.relative_to(REPO_ROOT)
        assert "reconstruct.py" not in text, f"{rel} runs the reconstruction module"
        assert RECONSTRUCT_SH.name not in text, f"{rel} runs the reconstruction command"
        assert "import reconstruct" not in text, f"{rel} imports reconstruction"


@pytest.mark.parametrize("name", TRANSFORMATION_ENTRY_POINTS)
def test_every_entry_point_still_contains_no_docker_build(name):
    """A2 must not have reintroduced what A1 removed. Restated here rather
    than only in the A1 suite, because A2 is the pass that adds the tree's
    one legitimate `docker build` and this is where that could go wrong."""
    assert not DOCKER_BUILD.search(_uncommented(APPLIANCE / name))


def test_the_reconstruction_command_is_the_only_script_that_builds():
    """One `docker build` in the tree, in the one script whose whole purpose
    is to perform it."""
    builders = [
        p for p in sorted(APPLIANCE.rglob("*.sh"))
        if DOCKER_BUILD.search(_uncommented(p))
    ]
    assert [p.name for p in builders] == [RECONSTRUCT_SH.name]


def test_the_command_does_not_require_the_approved_builder_to_run():
    """The recovery case, at the shell boundary this time.

    An earlier revision of this script gated the whole run on the approved
    builder being present, which would have made it refuse to work in exactly
    the disaster it exists for. The approved image is now reported on, not
    demanded: both authorities it measures against are files in the repo."""
    text = RECONSTRUCT_SH.read_text()
    assert "The approved builder is not available to compare against" not in text
    assert "Not present. That is fine" in text
    # What IS still required is the pinned base — a reconstruction has to
    # start from something exact.
    assert "The pinned base image is not in the local Docker store" in text


def test_a_requested_cross_check_must_actually_exist():
    """Optional, but not silently skipped when it was asked for."""
    text = RECONSTRUCT_SH.read_text()
    assert 'docker image inspect "$CROSS_CHECK"' in text
    assert "was requested but that image is not present" in text


def test_the_reconstruction_command_never_pulls_the_base_it_needs():
    """It requires the pinned base to be present and TELLS the operator how to
    get it. An input arrives because someone decided it should — the same rule
    acquire-appliance-builder.sh follows.

    The script does contain the string `docker pull`, once, inside the
    operator guidance of an app_fail. That is instructional text, not a
    command, so this asserts the two things that actually distinguish them:
    the build never re-resolves the base against a registry, and the only
    occurrence of a pull is the one being quoted at a human."""
    text = RECONSTRUCT_SH.read_text()
    assert "--pull=false" in text
    assert re.findall(r"docker pull\b", text) == ["docker pull"]
    assert "docker pull ${BASE_REF}@${BASE_DIGEST}" in text
    # And it is inside the guidance string, indented under an app_fail, not a
    # line the shell would ever execute.
    guidance = next(l for l in text.splitlines() if "docker pull" in l)
    assert guidance.startswith("      ")


def test_the_reconstruction_command_is_executable_and_lints_clean():
    assert os.access(RECONSTRUCT_SH, os.X_OK)
    subprocess.run(["bash", "-n", str(RECONSTRUCT_SH)], check=True)


def test_the_generated_dockerfile_is_never_checked_in():
    """It is generated from the lock on every run. A committed copy would be
    a second package authority, free to drift from the first."""
    assert not (APPLIANCE / "runner" / "Dockerfile.reconstruct").exists()
    assert reconstruct.dockerfile(json.loads(LOCK.read_text())).startswith(
        "# GENERATED"
    )


def test_the_dockerfile_can_be_inspected_without_docker_or_network():
    """`--dockerfile` is how an auditor reads what a reconstruction would run.
    It must not require the thing being audited to be available."""
    proc = subprocess.run(
        [str(RECONSTRUCT_SH), "--dockerfile"],
        text=True, capture_output=True, timeout=60, cwd=str(REPO_ROOT),
        env={**os.environ, "PATH": "/usr/bin:/bin"},
    )
    assert proc.returncode == 0, proc.stderr
    assert "snapshot.debian.org" in proc.stdout
    assert "deb.debian.org" not in proc.stdout


# ══ The authority tag is not a build target ════════════════════

@pytest.mark.parametrize("tag", [
    AUTHORITY_TAG,
    "nodegarden/appliance-builder",
    "nodegarden/appliance-builder:latest",
])
def test_a_reconstruction_can_never_be_written_to_the_authority(tag):
    """A candidate is EVIDENCE ABOUT the approved builder, never a
    replacement for it. A recovery tool that could overwrite the object it is
    corroborating would be worse than no tool at all."""
    proc = _cli("assert-writable", f"--tag={tag}", expect=1)
    assert "Refusing" in proc.stderr


def test_a_pass_owned_tag_is_accepted():
    proc = _cli("assert-writable", "--tag=nodegarden/appliance-builder-candidate:x",
                expect=0)
    assert proc.stdout.strip() == "nodegarden/appliance-builder-candidate:x"


def test_the_command_refuses_the_authority_tag_before_building_anything(tmp_path):
    """End to end, through the real script, with a PATH that has no docker at
    all: the refusal must come before anything is built."""
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for tool in ("python3", "bash", "sed", "date", "mktemp", "readlink",
                 "dirname", "rm", "cat", "printf", "echo"):
        found = shutil.which(tool)
        if found:
            (fake_bin / tool).symlink_to(found)
    proc = subprocess.run(
        [str(RECONSTRUCT_SH), f"--tag={AUTHORITY_TAG}"],
        text=True, capture_output=True, timeout=120, cwd=str(REPO_ROOT),
        env={**os.environ, "PATH": str(fake_bin)},
    )
    assert proc.returncode != 0
    assert "Refusing" in proc.stderr + proc.stdout


def test_the_default_candidate_tag_is_pass_owned():
    """The default is generated, not the authority, so a bare invocation
    cannot land on the wrong object."""
    text = RECONSTRUCT_SH.read_text()
    assert "nodegarden/appliance-builder-candidate:" in text
    assert 'TAG="nodegarden/appliance-builder:1"' not in text


def test_the_command_only_ever_removes_its_own_candidate():
    """Cleanup is scoped to the image this run created. The authority image
    and the preserved archive are never removal candidates."""
    text = RECONSTRUCT_SH.read_text()
    removals = re.findall(r"docker image rm[^\n]*", text)
    assert removals and all("$CLEANUP_IMAGE" in r for r in removals)
    assert "CLEANUP_IMAGE=\"$TAG\"" in text


# ══ The canonical forms, and what they refuse to measure ══════

def test_mtime_is_kept_out_of_the_semantic_contract():
    """It is the field that decides diff_ids and says nothing about whether
    two builders behave identically, so it is measured separately."""
    assert "mtime" not in reconstruct.SEMANTIC_FIELDS
    assert set(reconstruct.SEMANTIC_FIELDS) == {
        "type", "mode", "uid", "gid", "link", "device", "xattrs", "size", "sha256"
    }


def test_the_canonical_rootfs_records_the_whole_access_contract():
    """Every field the equivalence claim rests on is in the rendered text."""
    inventory = {
        "usr/bin/tool": {"type": "file", "mode": 0o4755, "uid": 7, "gid": 9,
                         "link": "", "device": "", "xattrs": {"security.capability": "0102"},
                         "size": 5, "sha256": "ab" * 32, "mtime": 12345},
        "dev/null": {"type": "chr", "mode": 0o666, "uid": 0, "gid": 0, "link": "",
                     "device": "1,3", "xattrs": {}, "mtime": 0},
    }
    text, sha = reconstruct.canonical_rootfs(inventory)
    assert text.startswith(reconstruct.ROOTFS_SCHEMA + "\n")
    assert "4755" in text and "\t7\t9\t" in text
    assert "security.capability=0102" in text
    assert "1,3" in text
    assert "12345" not in text, "mtime leaked into the canonical form"
    assert len(sha) == 64


def test_the_canonical_rootfs_is_order_independent_and_deterministic():
    a = {"b/x": {"type": "file", "mode": 0o644, "uid": 0, "gid": 0, "link": "",
                 "device": "", "xattrs": {}, "size": 1, "sha256": "aa", "mtime": 1},
         "a/y": {"type": "dir", "mode": 0o755, "uid": 0, "gid": 0, "link": "",
                 "device": "", "xattrs": {}, "mtime": 2}}
    b = dict(reversed(list(a.items())))
    assert reconstruct.canonical_rootfs(a) == reconstruct.canonical_rootfs(b)


def test_the_runtime_config_excludes_build_encoding():
    """created, history and diff_ids describe construction, not the runtime
    builder, and belong to exact-object identity instead."""
    cfg = {"architecture": "amd64", "os": "linux",
           "config": {"Entrypoint": ["/bin/bash"]},
           "created": "2026-08-25T18:04:24.231154708+02:00",
           "history": [{"created_by": "RUN x"}],
           "rootfs": {"diff_ids": ["sha256:" + "a" * 64]}}
    text, _ = reconstruct.canonical_runtime_config(cfg)
    assert "2026-08-25" not in text
    assert "created_by" not in text
    assert "diff_ids" not in text
    assert "Entrypoint" in text


def test_the_runtime_config_treats_absent_and_empty_alike():
    """An absent User and User:"" are the same runtime contract. Treating
    them as different would make this a report on JSON encoding."""
    a = {"architecture": "amd64", "os": "linux",
         "config": {"Entrypoint": ["/bin/bash"]}}
    b = {"architecture": "amd64", "os": "linux",
         "config": {"Entrypoint": ["/bin/bash"], "User": "", "Labels": None,
                    "OnBuild": []}}
    assert reconstruct.canonical_runtime_config(a) == \
        reconstruct.canonical_runtime_config(b)


def test_a_declared_volume_is_not_pruned_away():
    """OCI declares a volume as a path mapped to an EMPTY object. Pruning
    empties recursively would erase the declaration itself."""
    a = {"architecture": "amd64", "os": "linux", "config": {}}
    b = {"architecture": "amd64", "os": "linux",
         "config": {"Volumes": {"/data": {}}}}
    assert reconstruct.canonical_runtime_config(a)[1] != \
        reconstruct.canonical_runtime_config(b)[1]
    assert "/data" in reconstruct.canonical_runtime_config(b)[0]


def test_the_export_artifacts_docker_injects_are_excluded():
    """/etc/hosts and friends are properties of the export, not of the image.
    They are excluded from BOTH sides, never from one."""
    assert reconstruct.EXPORT_ARTIFACTS == frozenset(
        {".dockerenv", "etc/hosts", "etc/hostname", "etc/resolv.conf"}
    )


# ══ Against the real approved builder ══════════════════════════

def _real_builder_present() -> bool:
    if not shutil.which("docker"):
        return False
    return subprocess.run(
        ["docker", "image", "inspect", AUTHORITY_TAG],
        capture_output=True,
    ).returncode == 0


def _dockerfile_run_instruction() -> str:
    """The runner Dockerfile's RUN, with continuations joined as the
    Dockerfile parser joins them."""
    joined = RUNNER_DOCKERFILE.read_text().replace("\\\n", "")
    return next(l for l in joined.splitlines() if l.startswith("RUN "))[len("RUN "):]


@pytest.mark.skipif(not _real_builder_present(),
                    reason="the approved builder is not in this Docker store")
def test_the_checked_in_dockerfile_is_what_actually_built_the_approved_builder():
    """The reason the source Dockerfile is not rewritten into snapshot form.

    BuildKit records the shell command of every RUN in the image's own OCI
    history. So the approved builder carries, inside the config blob whose
    digest the pin fixes, the verbatim text of the instruction that produced
    its package layer — and that text is still sitting in
    scripts/appliance/runner/Dockerfile.

    That makes the Dockerfile the last artifact in the tree that corresponds
    byte-for-byte to what the approved builder actually executed, which is
    worth more as provenance than it would be worth as a shorter recovery
    path. The reconstruction Dockerfile is generated from the lock instead.

    This test is what keeps that claim true: edit the RUN and it fails."""
    cfg = reconstruct.image_config(AUTHORITY_TAG)
    runs = [h["created_by"] for h in cfg["history"]
            if h.get("created_by", "").startswith("RUN ")]
    assert len(runs) == 1, runs

    executed = runs[0]
    assert executed.startswith("RUN /bin/sh -c ")
    assert executed.endswith(" # buildkit")
    executed = executed[len("RUN /bin/sh -c "):-len(" # buildkit")]

    assert executed == _dockerfile_run_instruction()


@pytest.mark.skipif(not _real_builder_present(),
                    reason="the approved builder is not in this Docker store")
def test_the_approved_builder_was_built_from_the_locked_base():
    """Its first layer IS the pinned base's only layer, so the base recorded
    in the lock is not merely plausible — it is the one that is actually in
    there."""
    cfg = reconstruct.image_config(AUTHORITY_TAG)
    base_cfg = reconstruct.image_config(
        f"{json.loads(LOCK.read_text())['base']['reference']}@{BASE_DIGEST}"
    )
    assert cfg["rootfs"]["diff_ids"][:1] == base_cfg["rootfs"]["diff_ids"]
    # And the base's own build command attests the snapshot the lock freezes.
    assert f"@{SNAPSHOT_EPOCH}" in base_cfg["history"][0]["created_by"]


@pytest.mark.skipif(not _real_builder_present(),
                    reason="the approved builder is not in this Docker store")
def test_the_approved_config_digest_carries_a_wall_clock_that_cannot_recur():
    """Why an exact OCI reproduction is not on the table, stated as a fact
    about the approved object rather than as an excuse.

    The config blob the pin fixes contains the nanosecond instant, with a
    local UTC offset, at which one particular build finished. It is hashed
    into the config digest and is derivable from no frozen input. Reproducing
    it would mean forging it."""
    cfg = reconstruct.image_config(AUTHORITY_TAG)
    created = cfg["created"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{9}[+-]\d{2}:\d{2}",
                        created), created
    # Nothing in the frozen provenance names it.
    assert created not in LOCK.read_text()
    assert created not in RUNNER_DOCKERFILE.read_text()


@pytest.mark.skipif(not _real_builder_present(),
                    reason="the approved builder is not in this Docker store")
def test_the_lock_describes_the_package_state_of_the_real_approved_builder():
    """The one thing no fixture can prove: that the frozen expectation is
    still what the approved object actually contains."""
    count, sha, _ = reconstruct.package_state(AUTHORITY_TAG)
    expected = json.loads(LOCK.read_text())["expected"]
    assert count == expected["package_count"] == FINAL_PACKAGES
    assert sha == expected["package_state_sha256"]


# ══════════════════════════════════════════════════════════════
# Exact object identity vs reconstruction equivalence
# ══════════════════════════════════════════════════════════════
#
# The distinction this whole pass exists to draw, and the one place it could
# quietly collapse. Everything below drives production code against synthetic
# images through a fake Docker, because the interesting cases — the approved
# builder being ABSENT, a candidate with a capability that should not be
# there — cannot be staged against the real 149 MB object without endangering
# it.
#
# The fake can be told to refuse specific references outright. That is how
# "A2 still works when the approved object is gone" stops being an assertion
# about the code's shape and becomes an observation of it running.

RECON_FAKE_DOCKER = r"""#!/usr/bin/env python3
import json, os, pathlib, sys

state = pathlib.Path(os.environ["NG_RECON_STATE"])
argv = sys.argv[1:]
with (state / "log").open("a") as fh:
    fh.write(" ".join(argv) + "\n")

refs = json.loads((state / "refs.json").read_text())
withheld = json.loads((state / "withheld.json").read_text())

# Deliberately unavailable references. This is the disaster being simulated.
for token in argv:
    if token in withheld:
        print("FAKE DOCKER: %s is not available" % token, file=sys.stderr)
        sys.exit(1)

cmd = argv[0] if argv else ""

if cmd == "image" and len(argv) > 1 and argv[1] == "inspect":
    entry = refs.get(argv[-1])
    if entry is None:
        print("No such image: " + argv[-1], file=sys.stderr)
        sys.exit(1)
    print(entry["id"])
    sys.exit(0)

if cmd == "save":
    entry = refs.get(argv[-1])
    if entry is None:
        print("No such image: " + argv[-1], file=sys.stderr)
        sys.exit(1)
    sys.stdout.buffer.write(pathlib.Path(entry["save"]).read_bytes())
    sys.exit(0)

if cmd == "create":
    entry = refs.get(argv[-1])
    if entry is None:
        print("No such image: " + argv[-1], file=sys.stderr)
        sys.exit(1)
    cid = "c" + entry["id"].split(":")[-1][:16]
    (state / ("cont-" + cid)).write_text(argv[-1])
    print(cid)
    sys.exit(0)

if cmd == "export":
    ref = (state / ("cont-" + argv[-1])).read_text()
    sys.stdout.buffer.write(pathlib.Path(refs[ref]["export"]).read_bytes())
    sys.exit(0)

if cmd == "rm":
    sys.exit(0)

if cmd == "run":
    for token in argv:
        if token in refs:
            sys.stdout.write(refs[token]["packages"])
            sys.exit(0)
    print("FAKE DOCKER: no known image in run", file=sys.stderr)
    sys.exit(1)

print("FAKE DOCKER: refusing " + " ".join(argv), file=sys.stderr)
sys.exit(97)
"""


def _export_tar(path: Path, files: dict) -> None:
    """A synthetic `docker export` stream: one merged rootfs."""
    with tarfile.open(path, "w", format=tarfile.PAX_FORMAT) as tar:
        for name in sorted(files):
            spec = dict(files[name])
            info = tarfile.TarInfo(name)
            info.mode = spec.get("mode", 0o644)
            info.uid = spec.get("uid", 0)
            info.gid = spec.get("gid", 0)
            info.mtime = spec.get("mtime", 0)
            kind = spec.get("type", "file")
            if kind == "dir":
                info.type = tarfile.DIRTYPE
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = spec["link"]
            else:
                info.type = tarfile.REGTYPE
                payload = spec.get("content", b"")
                info.size = len(payload)
            if spec.get("xattrs"):
                info.pax_headers = {
                    "SCHILY.xattr." + k: v for k, v in spec["xattrs"].items()
                }
            if kind == "file":
                tar.addfile(info, io.BytesIO(spec.get("content", b"")))
            else:
                tar.addfile(info)


def _save_tar(path: Path, config: dict) -> str:
    """A synthetic `docker save` OCI layout: manifest plus config blob."""
    raw = json.dumps(config, sort_keys=True).encode()
    digest = hashlib.sha256(raw).hexdigest()
    manifest = json.dumps(
        [{"Config": f"blobs/sha256/{digest}", "RepoTags": [], "Layers": []}]
    ).encode()

    def add(tar, name, payload):
        info = tarfile.TarInfo(name)
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    with tarfile.open(path, "w") as tar:
        add(tar, f"blobs/sha256/{digest}", raw)
        add(tar, "manifest.json", manifest)
    return "sha256:" + digest


BASE_FILES = {
    "usr": {"type": "dir", "mode": 0o755},
    "usr/bin": {"type": "dir", "mode": 0o755},
    "usr/bin/tool": {"mode": 0o755, "content": b"ELF-ish payload"},
    "usr/bin/link": {"type": "symlink", "mode": 0o777, "link": "tool"},
    "var": {"type": "dir", "mode": 0o755},
    "var/log": {"type": "dir", "mode": 0o755},
    "var/log/dpkg.log": {"mode": 0o644, "content": b"2026-08-25 install tool\n"},
    "var/log/wtmp": {"mode": 0o664, "gid": 43, "content": b"stable-from-base"},
}

SYNTH_PACKAGES = "bash\t5.2.37-2+b9\tamd64\ncoreutils\t9.7-3\tamd64\n"

BASE_CONFIG = {
    "architecture": "amd64",
    "os": "linux",
    "config": {"Env": ["PATH=/usr/bin"], "Entrypoint": ["/bin/bash"]},
    "created": "2026-08-25T18:04:24.231154708+02:00",
    "history": [{"created_by": "RUN /bin/sh -c true # buildkit"}],
    "rootfs": {"type": "layers", "diff_ids": ["sha256:" + "a" * 64]},
}


class ReconDocker:
    """A Docker that serves synthetic images and can withhold real ones."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.state = tmp / "recon-state"
        self.state.mkdir(parents=True)
        (self.state / "log").write_text("")
        self.refs: dict = {}
        self.withheld: list[str] = []
        self._flush()
        self.bin = tmp / "docker"
        self.bin.write_text(RECON_FAKE_DOCKER)
        self.bin.chmod(0o755)

    def _flush(self):
        (self.state / "refs.json").write_text(json.dumps(self.refs))
        (self.state / "withheld.json").write_text(json.dumps(self.withheld))

    def add(self, ref: str, *, files=None, packages=None, config=None) -> str:
        files = BASE_FILES if files is None else files
        packages = SYNTH_PACKAGES if packages is None else packages
        config = BASE_CONFIG if config is None else config
        slug = ref.replace("/", "_").replace(":", "_")
        exp = self.tmp / f"{slug}.export.tar"
        sav = self.tmp / f"{slug}.save.tar"
        _export_tar(exp, files)
        image_id = _save_tar(sav, config)
        entry = {"id": image_id, "save": str(sav), "export": str(exp),
                 "packages": packages}
        self.refs[ref] = entry
        self.refs[image_id] = entry
        self._flush()
        return image_id

    def withhold(self, *refs: str):
        """Make these references behave as if they no longer exist."""
        self.withheld.extend(refs)
        self._flush()

    @property
    def env(self) -> dict:
        return {"NG_APPLIANCE_DOCKER": str(self.bin),
                "NG_RECON_STATE": str(self.state)}

    @property
    def log(self) -> str:
        return (self.state / "log").read_text()

    def clear_log(self):
        """Forget what deriving the fixture did, so a later assertion is
        about the code under test and not about the setup."""
        (self.state / "log").write_text("")


@pytest.fixture
def fake(tmp_path, monkeypatch):
    docker = ReconDocker(tmp_path)
    for key, value in docker.env.items():
        monkeypatch.setenv(key, value)
    return docker


def _synthetic_lock(fingerprint: dict, pin_path: Path) -> dict:
    """A real lock — same schema, same loader — around a synthetic builder."""
    doc = json.loads(LOCK.read_text())
    doc["identity_authority"] = pin_path.name
    doc["expected"] = {
        "package_count": fingerprint["package_count"],
        "package_state_sha256": fingerprint["package_state_sha256"],
        "rootfs_schema": fingerprint["rootfs_schema"],
        "rootfs_path_count": fingerprint["rootfs_path_count"],
        "rootfs_fingerprint_sha256": fingerprint["rootfs_fingerprint_sha256"],
        "runtime_config_schema": fingerprint["runtime_config_schema"],
        "runtime_config_fingerprint_sha256":
            fingerprint["runtime_config_fingerprint_sha256"],
        "generated_content_paths": dict(sorted(reconstruct.GENERATED_CONTENT_PATHS.items())),
    }
    return doc


def _synthetic_pin(tmp_path: Path, config_digest: str, diff_ids: list) -> Path:
    pin = tmp_path / "pin.json"
    pin.write_text(json.dumps({
        "schema": "nodegarden/appliance-builder/v1",
        "identity": {"architecture": "amd64", "os": "linux",
                     "config_digest": config_digest, "diff_ids": diff_ids},
    }))
    return pin


def _stage(tmp_path, fake, *, candidate_files=None, candidate_packages=None,
           candidate_config=None, approved_config=None):
    """Approve one builder, then present a candidate to be judged against it.

    The lock is derived from the APPROVED builder, exactly as the real lock was
    derived from the real one; the candidate is then measured against that
    frozen text, never against the approved image."""
    approved_config = approved_config or BASE_CONFIG
    fake.add("approved:1", config=approved_config)
    approved_fp = reconstruct.semantic_fingerprint("approved:1")
    pin_path = _synthetic_pin(
        tmp_path,
        builder_identity("approved:1")["config_digest"],
        approved_config["rootfs"]["diff_ids"],
    )
    lock_doc = _synthetic_lock(approved_fp, pin_path)
    lock_path = tmp_path / "reconstruct.json"
    lock_path.write_text(json.dumps(lock_doc, indent=2))

    fake.add("candidate:x", files=candidate_files, packages=candidate_packages,
             config=candidate_config or approved_config)
    return lock_path, pin_path


def builder_identity(ref: str) -> dict:
    _, observed = reconstruct.builder.observed_identity(ref)
    return observed


def _judge(lock_path: Path, pin_path: Path, candidate="candidate:x"):
    lock = reconstruct.load_lock(lock_path)
    pin = reconstruct.builder.load_pin(pin_path)
    report = reconstruct.compare(candidate, lock, pin)
    return report, reconstruct.verdict(report)


# ── The two identities are distinct ────────────────────────────

def test_an_identical_rebuild_is_the_exact_object(tmp_path, fake):
    """Same everything, including the config blob: EXACT_OBJECT."""
    lock_path, pin_path = _stage(tmp_path, fake)
    report, (outcome, _) = _judge(lock_path, pin_path)
    assert report["semantic_reconstruction_match"] is True
    assert report["exact_object_identity_match"] is True
    assert outcome == reconstruct.EXACT_OBJECT


def test_a_later_build_of_the_same_builder_is_only_equivalent(tmp_path, fake):
    """The real case: identical filesystem and packages, different `created`
    and a different second-layer diff_id. Equivalent, NOT the same object."""
    later = json.loads(json.dumps(BASE_CONFIG))
    later["created"] = "2026-08-30T22:55:36.935869325+02:00"
    later["rootfs"]["diff_ids"] = ["sha256:" + "b" * 64]
    lock_path, pin_path = _stage(tmp_path, fake, candidate_config=later)
    report, (outcome, why) = _judge(lock_path, pin_path)

    assert report["semantic_reconstruction_match"] is True
    assert report["exact_object_identity_match"] is False
    assert outcome == reconstruct.SEMANTICALLY_EQUIVALENT
    assert "NOT the approved OCI object" in why


def test_a_differing_created_timestamp_alone_is_tolerated(tmp_path, fake):
    """It is build metadata. It must not affect reconstruction equivalence."""
    later = json.loads(json.dumps(BASE_CONFIG))
    later["created"] = "2030-01-01T00:00:00.000000001+05:00"
    later["history"] = [{"created_by": "RUN /bin/sh -c true # buildkit",
                         "created": "2030-01-01T00:00:00Z"}]
    lock_path, pin_path = _stage(tmp_path, fake, candidate_config=later)
    report, _ = _judge(lock_path, pin_path)
    assert report["semantic_reconstruction"]["axes"]["runtime_config"]["matches"]
    assert report["semantic_reconstruction_match"] is True


def test_a_differing_layer_diff_id_alone_does_not_fail_reconstruction(tmp_path, fake):
    """diff_ids are an encoding of how bytes were laid down, not of what the
    builder is. On its own it must cost the exact-object match and nothing
    else."""
    later = json.loads(json.dumps(BASE_CONFIG))
    later["rootfs"]["diff_ids"] = ["sha256:" + "c" * 64]
    lock_path, pin_path = _stage(tmp_path, fake, candidate_config=later)
    report, (outcome, _) = _judge(lock_path, pin_path)
    assert report["semantic_reconstruction_match"] is True
    assert report["exact_object_identity"]["diff_ids_match"] is False
    assert outcome == reconstruct.SEMANTICALLY_EQUIVALENT


def test_an_mtime_only_difference_is_tolerated(tmp_path, fake):
    files = {k: dict(v) for k, v in BASE_FILES.items()}
    for spec in files.values():
        spec["mtime"] = 1893456000
    lock_path, pin_path = _stage(tmp_path, fake, candidate_files=files)
    report, _ = _judge(lock_path, pin_path)
    assert report["semantic_reconstruction"]["axes"]["rootfs"]["matches"]


# ── Drift fails, on every axis ─────────────────────────────────

def test_a_package_state_mismatch_fails(tmp_path, fake):
    lock_path, pin_path = _stage(
        tmp_path, fake,
        candidate_packages="bash\t5.2.37-2+b9\tamd64\ncoreutils\t9.9-1\tamd64\n")
    report, (outcome, why) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.DRIFT
    assert "package_state" in why
    assert report["semantic_reconstruction"]["axes"]["package_state"]["matches"] is False


def test_a_package_count_mismatch_fails(tmp_path, fake):
    lock_path, pin_path = _stage(
        tmp_path, fake,
        candidate_packages=SYNTH_PACKAGES + "extra\t1.0\tamd64\n")
    _, (outcome, why) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.DRIFT
    assert "package_count" in why


def test_an_unexpected_file_content_mismatch_fails(tmp_path, fake):
    files = {k: dict(v) for k, v in BASE_FILES.items()}
    files["usr/bin/tool"]["content"] = b"a DIFFERENT binary"
    lock_path, pin_path = _stage(tmp_path, fake, candidate_files=files)
    _, (outcome, why) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.DRIFT
    assert "rootfs" in why


@pytest.mark.parametrize("mutate", [
    pytest.param(lambda f: f["usr/bin/tool"].update(mode=0o777), id="mode"),
    pytest.param(lambda f: f["usr/bin/tool"].update(uid=1000), id="uid"),
    pytest.param(lambda f: f["usr/bin/tool"].update(gid=1000), id="gid"),
    pytest.param(lambda f: f["usr/bin/link"].update(link="elsewhere"), id="symlink-target"),
    pytest.param(lambda f: f.pop("usr/bin/link"), id="missing-path"),
    pytest.param(lambda f: f.update({"usr/bin/extra": {"content": b"x"}}), id="extra-path"),
])
def test_every_rootfs_semantic_field_is_load_bearing(tmp_path, fake, mutate):
    files = {k: dict(v) for k, v in BASE_FILES.items()}
    mutate(files)
    lock_path, pin_path = _stage(tmp_path, fake, candidate_files=files)
    _, (outcome, _) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.DRIFT


def test_an_added_file_capability_fails(tmp_path, fake):
    """The security case. A reconstruction that quietly grants a binary
    cap_net_raw is not an equivalent builder, and xattrs are how that would
    arrive. Verified reachable with a positive control: capabilities do
    survive `docker export` as SCHILY.xattr.security.capability."""
    files = {k: dict(v) for k, v in BASE_FILES.items()}
    files["usr/bin/tool"]["xattrs"] = {
        "security.capability": "\x01\x00\x00\x02\x00 \x00\x00"
    }
    lock_path, pin_path = _stage(tmp_path, fake, candidate_files=files)
    report, (outcome, _) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.DRIFT
    assert report["semantic_reconstruction"]["axes"]["rootfs"]["matches"] is False


def test_a_removed_file_capability_also_fails(tmp_path, fake):
    """Symmetric: losing a capability is drift too."""
    approved_files = {k: dict(v) for k, v in BASE_FILES.items()}
    approved_files["usr/bin/tool"] = dict(
        approved_files["usr/bin/tool"],
        xattrs={"security.capability": "\x01\x00\x00\x02\x00 \x00\x00"})
    fake.add("approved:1", files=approved_files)
    fp = reconstruct.semantic_fingerprint("approved:1")
    pin_path = _synthetic_pin(tmp_path, builder_identity("approved:1")["config_digest"],
                              BASE_CONFIG["rootfs"]["diff_ids"])
    lock_path = tmp_path / "reconstruct.json"
    lock_path.write_text(json.dumps(_synthetic_lock(fp, pin_path), indent=2))
    fake.add("candidate:x", files=BASE_FILES)
    _, (outcome, _) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.DRIFT


@pytest.mark.parametrize("field,value", [
    ("Env", ["PATH=/somewhere/else"]),
    ("Entrypoint", ["/bin/sh"]),
    ("Cmd", ["surprise"]),
    ("User", "1000"),
    ("WorkingDir", "/elsewhere"),
    ("StopSignal", "SIGKILL"),
    ("Volumes", {"/data": {}}),
    ("Labels", {"injected": "yes"}),
])
def test_any_runtime_config_field_change_fails(tmp_path, fake, field, value):
    """The full Config dictionary is canonicalized, so a field nobody
    enumerated by hand still cannot change unnoticed."""
    later = json.loads(json.dumps(BASE_CONFIG))
    later["config"][field] = value
    lock_path, pin_path = _stage(tmp_path, fake, candidate_config=later)
    report, (outcome, why) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.DRIFT
    assert "runtime_config" in why


@pytest.mark.parametrize("arch_os", [("arm64", "linux"), ("amd64", "windows")])
def test_a_different_architecture_or_os_fails(tmp_path, fake, arch_os):
    later = json.loads(json.dumps(BASE_CONFIG))
    later["architecture"], later["os"] = arch_os
    lock_path, pin_path = _stage(tmp_path, fake, candidate_config=later)
    _, (outcome, _) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.DRIFT


# ── The generated-content allowlist ────────────────────────────

def test_an_allowlisted_generated_log_may_differ(tmp_path, fake):
    """var/log/dpkg.log is in the allowlist, with a written rationale."""
    files = {k: dict(v) for k, v in BASE_FILES.items()}
    files["var/log/dpkg.log"]["content"] = b"2026-08-30 install tool\nlonger\n"
    lock_path, pin_path = _stage(tmp_path, fake, candidate_files=files)
    report, (outcome, _) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.EXACT_OBJECT
    assert report["semantic_reconstruction"]["axes"]["rootfs"]["matches"]


def test_an_unlisted_log_may_not_differ(tmp_path, fake):
    """var/log/wtmp comes from the base and matched, so it is NOT allowlisted
    and is held to its bytes. This is the non-vacuity of the allowlist."""
    assert "var/log/wtmp" not in reconstruct.GENERATED_CONTENT_PATHS
    files = {k: dict(v) for k, v in BASE_FILES.items()}
    files["var/log/wtmp"]["content"] = b"changed-underneath"
    lock_path, pin_path = _stage(tmp_path, fake, candidate_files=files)
    _, (outcome, _) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.DRIFT


def test_an_allowlisted_path_is_still_held_to_its_mode_and_owner(tmp_path, fake):
    """Only the CONTENT of a generated file is tolerated. A dpkg.log that
    turns world-writable is drift."""
    files = {k: dict(v) for k, v in BASE_FILES.items()}
    files["var/log/dpkg.log"]["mode"] = 0o666
    lock_path, pin_path = _stage(tmp_path, fake, candidate_files=files)
    _, (outcome, _) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.DRIFT


def test_an_allowlisted_path_may_not_simply_vanish(tmp_path, fake):
    files = {k: dict(v) for k, v in BASE_FILES.items()}
    del files["var/log/dpkg.log"]
    lock_path, pin_path = _stage(tmp_path, fake, candidate_files=files)
    _, (outcome, _) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.DRIFT


def test_the_allowlist_is_exact_paths_with_rationales_not_wildcards():
    for path, why in reconstruct.GENERATED_CONTENT_PATHS.items():
        assert "*" not in path and "?" not in path, path
        assert not path.endswith("/"), path
        assert len(why.split()) >= 6, f"{path} has no real rationale"
    assert set(reconstruct.GENERATED_CONTENT_PATHS) == {
        "var/log/apt/history.log", "var/log/apt/term.log",
        "var/log/apt/eipp.log.xz", "var/log/dpkg.log",
        "var/log/alternatives.log", "var/cache/ldconfig/aux-cache",
    }


def test_the_lock_and_the_code_must_agree_on_the_allowlist(tmp_path, lock_doc):
    lock_doc["expected"]["generated_content_paths"]["var/lib/dpkg/status"] = "no"
    assert "allowlist" in _refused(tmp_path, lock_doc)


def test_a_tolerated_path_without_a_rationale_is_refused(tmp_path, lock_doc):
    lock_doc["expected"]["generated_content_paths"]["var/log/dpkg.log"] = "  "
    assert "without saying why" in _refused(tmp_path, lock_doc)


# ── Independence from the approved object (the recovery case) ──

def test_a_candidate_validates_with_the_approved_image_withheld(tmp_path, fake):
    """The disaster this command exists for: the approved builder is gone.

    Not a structural assertion — the fake refuses that reference outright, so
    any attempt to read it would fail the run rather than pass it."""
    later = json.loads(json.dumps(BASE_CONFIG))
    later["created"] = "2026-08-30T22:55:36.935869325+02:00"
    later["rootfs"]["diff_ids"] = ["sha256:" + "b" * 64]
    lock_path, pin_path = _stage(tmp_path, fake, candidate_config=later)

    # The lock is now frozen text. Forget that deriving it touched the
    # approved image, then take that image away.
    fake.clear_log()
    fake.withhold("approved:1", AUTHORITY_TAG)

    report, (outcome, _) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.SEMANTICALLY_EQUIVALENT
    assert report["semantic_reconstruction_match"] is True
    assert report["exact_object_identity_match"] is False
    # And it really never went looking.
    assert "approved:1" not in fake.log
    assert AUTHORITY_TAG not in fake.log


def test_a_candidate_validates_with_the_preserved_archive_absent(tmp_path, fake, monkeypatch):
    """The other half of the same disaster: no archive to restore from."""
    empty = tmp_path / "empty-toolchain-store"
    empty.mkdir()
    monkeypatch.setenv("NG_APPLIANCE_TOOLCHAIN_DIR", str(empty))

    lock_path, pin_path = _stage(tmp_path, fake)
    fake.withhold("approved:1", AUTHORITY_TAG)
    _, (outcome, _) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.EXACT_OBJECT
    assert not list(empty.rglob("*")), "the archive store was touched"


def test_the_comparison_never_reads_the_approved_object_even_when_present(tmp_path, fake):
    """Availability must not change behaviour: an authority that happens to be
    there is still not consulted, so a passing recovery cannot secretly
    depend on it."""
    lock_path, pin_path = _stage(tmp_path, fake)
    fake.add(AUTHORITY_TAG)
    fake.clear_log()
    _judge(lock_path, pin_path)
    assert AUTHORITY_TAG not in fake.log


def test_the_semantic_authority_is_checked_in_and_self_sufficient():
    """Everything the recovery path compares against is a file in the repo."""
    expected = json.loads(LOCK.read_text())["expected"]
    for field in ("package_count", "package_state_sha256",
                  "rootfs_schema", "rootfs_path_count",
                  "rootfs_fingerprint_sha256",
                  "runtime_config_schema",
                  "runtime_config_fingerprint_sha256",
                  "generated_content_paths"):
        assert expected.get(field), field
    assert len(expected["rootfs_fingerprint_sha256"]) == 64
    assert len(expected["runtime_config_fingerprint_sha256"]) == 64
    assert expected["rootfs_schema"] == reconstruct.ROOTFS_SCHEMA
    assert expected["runtime_config_schema"] == reconstruct.RUNTIME_CONFIG_SCHEMA


@pytest.mark.parametrize("field", [
    "rootfs_fingerprint_sha256", "runtime_config_fingerprint_sha256",
    "rootfs_path_count",
])
def test_a_lock_missing_a_semantic_authority_field_is_refused(tmp_path, lock_doc, field):
    del lock_doc["expected"][field]
    assert field in _refused(tmp_path, lock_doc)


@pytest.mark.parametrize("field", ["rootfs_schema", "runtime_config_schema"])
def test_a_lock_written_against_another_canonical_form_is_refused(tmp_path, lock_doc, field):
    lock_doc["expected"][field] = "nodegarden/appliance-builder/something/v9"
    assert "different canonical form" in _refused(tmp_path, lock_doc)


# ── Release path stays strict (security-critical) ──────────────

def test_the_same_candidate_that_a2_accepts_is_refused_by_the_a1_gate(tmp_path, fake):
    """THE distinction, end to end and in one place.

    One object. A2 validates it as a recovery candidate; the A1 verifier —
    production code, unmodified — refuses it as not the approved builder. If
    this test ever passes both ways, a reconstruction has become silently
    releasable."""
    later = json.loads(json.dumps(BASE_CONFIG))
    later["created"] = "2026-08-30T22:55:36.935869325+02:00"
    later["rootfs"]["diff_ids"] = ["sha256:" + "b" * 64]
    lock_path, pin_path = _stage(tmp_path, fake, candidate_config=later)

    _, (outcome, _) = _judge(lock_path, pin_path)
    assert outcome == reconstruct.SEMANTICALLY_EQUIVALENT

    with pytest.raises(reconstruct.builder.BuilderError) as err:
        reconstruct.builder.verify("candidate:x", pin_path)
    message = f"{err.value.what} {err.value.why}"
    assert "not the pinned builder" in message
    assert "config_digest" in message or "diff_ids" in message


def test_the_a1_gate_still_demands_all_four_identity_fields():
    """A2 did not quietly widen what a release accepts."""
    assert builder_module.IDENTITY_FIELDS == (
        "architecture", "os", "config_digest", "diff_ids")


def test_the_a1_pin_is_untouched_by_this_pass():
    doc = json.loads(PIN.read_text())
    assert doc["schema"] == "nodegarden/appliance-builder/v1"
    assert set(doc["identity"]) == {"architecture", "os", "config_digest", "diff_ids"}
    assert doc["identity"]["config_digest"] == (
        "sha256:8d0ab17cb22194fe127b38fcfdb01414a2153e1822004515d58e190e04a1cec5")
    assert doc["identity"]["diff_ids"] == [
        "sha256:411a86676185cb54d695a805b238194a64e9b77e0c723f3802fbb87d333ea0b3",
        "sha256:0e38f0ee2699f49f4413beb6aaf6ae979ad66743d0ef65899e10188f41feff0c"]


def test_no_release_entry_point_consults_the_reconstruction_authority():
    """The recovery contract must be unreachable from a release."""
    for name in TRANSFORMATION_ENTRY_POINTS + ["builder/lib.sh"]:
        text = _uncommented(APPLIANCE / name)
        assert "reconstruct" not in text.lower()
        assert LOCK.name not in text


def test_the_gate_library_offers_no_equivalence_shortcut():
    """builder/lib.sh hands releases exactly one thing: the verified exact
    object. Not a fallback, not an 'or equivalent'."""
    text = _uncommented(APPLIANCE / "builder" / "lib.sh")
    assert "semantic" not in text.lower()
    assert "equivalent" not in text.lower()
    assert "reconstruct.py" not in text


# ── Result model and exit policy ───────────────────────────────

def test_the_outcomes_are_three_and_unambiguous():
    assert reconstruct.EXACT_OBJECT == "EXACT_OBJECT"
    assert reconstruct.SEMANTICALLY_EQUIVALENT == "SEMANTICALLY_EQUIVALENT"
    assert reconstruct.DRIFT == "DRIFT"
    # No wording that could be read as "it is the same builder".
    for name in (reconstruct.EXACT_OBJECT, reconstruct.SEMANTICALLY_EQUIVALENT,
                 reconstruct.DRIFT):
        assert "same" not in name.lower()


def test_the_report_states_both_answers_independently(tmp_path, fake):
    later = json.loads(json.dumps(BASE_CONFIG))
    later["created"] = "2027-01-01T00:00:00.000000000+00:00"
    later["rootfs"]["diff_ids"] = ["sha256:" + "d" * 64]
    lock_path, pin_path = _stage(tmp_path, fake, candidate_config=later)
    report, _ = _judge(lock_path, pin_path)
    assert report["exact_object_identity_match"] is False
    assert report["semantic_reconstruction_match"] is True
    assert report["exact_object_identity"]["authority_source"] == PIN.name
    assert report["semantic_reconstruction"]["authority_source"] == LOCK.name


def test_the_operator_command_warns_that_equivalence_is_not_promotion():
    text = RECONSTRUCT_SH.read_text()
    for phrase in (
        "NOT the exact approved Builder OCI object",
        "does NOT satisfy the A1 exact-object pin",
        "MUST NOT be used by normal Appliance release paths",
        "Promotion requires an explicit new Builder generation",
    ):
        assert phrase in text, phrase


def test_there_is_no_automatic_promotion_path():
    """Nothing anywhere retags, re-pins, or preserves a candidate."""
    text = RECONSTRUCT_SH.read_text() + RECONSTRUCT_PY.read_text()
    assert "docker tag" not in text
    assert "--preserve" not in text
    assert "acquire-appliance-builder.sh --preserve" not in text
    for forbidden in ("builder.py export", "builder.py pin"):
        assert forbidden not in text


def test_the_exit_policy_matches_the_outcome_model():
    """Recovery validated exits 0; drift does not."""
    text = RECONSTRUCT_PY.read_text()
    assert "return 0 if outcome in (EXACT_OBJECT, SEMANTICALLY_EQUIVALENT) else 2" in text
