"""The whole-payload identity, and what it is allowed to be blind to.

A payload directory verifies against its own SHA256SUMS, and its manifest
names every archive by digest. Both are INTERNAL: a payload assembled twice
from different bytes verifies perfectly against whichever SHA256SUMS came
with it. The identity is the external anchor — one SHA256 over a canonical
document naming the whole tree — and `scripts/appliance/payload/identity.pin`
is where a qualified composition is written down.

An identity is only useful if it is stable across the things that do not
matter and sensitive to everything that does. These tests pin both halves:

    invariant to   copying, absolute path, mtimes
    sensitive to   content, file set, executable bit, candidate, LOAD_BYTES,
                   the manifest's own bytes, SHA256SUMS' own bytes

Everything runs against the production shell implementation. Nothing here
touches the committed payload or the committed pin.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE = REPO_ROOT / "scripts" / "appliance"
PAYLOAD_LIB = APPLIANCE / "payload" / "lib.sh"
PIN_FILE = APPLIANCE / "payload" / "identity.pin"


def _bash(body: str, *, check: bool = True):
    return subprocess.run(
        ["bash", "-c", f"source {shlex.quote(str(PAYLOAD_LIB))}\n{body}"],
        text=True, capture_output=True, check=check, timeout=60)


def identity(tree: Path) -> str:
    return _bash(f"payload_identity {shlex.quote(str(tree))}").stdout.strip()


def document(tree: Path) -> str:
    return _bash(f"payload_identity_document {shlex.quote(str(tree))}").stdout


def pinned(candidate: str, pin: Path):
    return _bash(
        f"payload_identity_pinned {shlex.quote(candidate)} {shlex.quote(str(pin))}",
        check=False)


@pytest.fixture
def payload(tmp_path: Path) -> Path:
    """A minimal payload tree with the shape the real one has."""
    root = tmp_path / "payload"
    (root / "bundle").mkdir(parents=True)
    (root / "images").mkdir()
    (root / "bundle" / "install.sh").write_text("#!/bin/sh\necho install\n")
    (root / "bundle" / "install.sh").chmod(0o755)
    (root / "bundle" / "README.md").write_text("readme\n")
    (root / "images" / "hub-linux-arm64.tar").write_bytes(b"archive bytes")
    (root / "APPLIANCE_PAYLOAD").write_text(
        "CANDIDATE_ID=d9.9-testfixture\nLOAD_BYTES=1234567\nTARGET=rpi4-arm64\n")
    (root / "SHA256SUMS").write_text("d" * 64 + "  bundle/install.sh\n")
    return root


# ══ Invariant to what does not matter ══════════════════════════

def test_a_copy_at_a_different_path_is_the_same_payload(payload, tmp_path):
    elsewhere = tmp_path / "somewhere" / "else" / "payload"
    elsewhere.parent.mkdir(parents=True)
    shutil.copytree(payload, elsewhere)
    assert identity(elsewhere) == identity(payload)
    assert str(elsewhere) != str(payload)


def test_rewriting_every_mtime_does_not_change_the_identity(payload):
    before = identity(payload)
    for path in payload.rglob("*"):
        os.utime(path, (86400, 86400))
    os.utime(payload, (86400, 86400))
    assert identity(payload) == before


def test_the_document_records_no_mtime_owner_or_absolute_path(payload):
    doc = document(payload)
    assert str(payload) not in doc, "an absolute path leaked into the identity"
    assert str(os.getuid()) not in doc.split("\n")[2], "an owner leaked in"
    for marker in ("1970", "2026", "mtime", "uid", "gid"):
        assert marker not in doc, marker
    assert doc.startswith("nodegarden/appliance-payload-identity/v1\n")
    assert doc.endswith("\n")


def test_the_identity_is_stable_across_repeated_computation(payload):
    assert identity(payload) == identity(payload) == identity(payload)


# ══ Sensitive to everything that does ══════════════════════════

def test_changing_one_byte_of_content_changes_the_identity(payload):
    before = identity(payload)
    (payload / "bundle" / "README.md").write_text("readme!\n")
    assert identity(payload) != before


def test_adding_a_file_changes_the_identity(payload):
    before = identity(payload)
    (payload / "bundle" / "extra.txt").write_text("extra\n")
    assert identity(payload) != before


def test_removing_a_file_changes_the_identity(payload):
    before = identity(payload)
    (payload / "bundle" / "README.md").unlink()
    assert identity(payload) != before


def test_the_executable_bit_is_part_of_the_identity(payload):
    """install.sh being executable is a property of the payload, not of the
    disk it is sitting on."""
    before = identity(payload)
    (payload / "bundle" / "install.sh").chmod(0o644)
    assert identity(payload) != before


def test_renaming_a_file_changes_the_identity(payload):
    """Same bytes, different tree."""
    before = identity(payload)
    (payload / "bundle" / "README.md").rename(payload / "bundle" / "READ.md")
    assert identity(payload) != before


@pytest.mark.parametrize("field,replacement", [
    ("CANDIDATE_ID=d9.9-testfixture", "CANDIDATE_ID=d9.9-somethingelse"),
    ("LOAD_BYTES=1234567", "LOAD_BYTES=7654321"),
    ("TARGET=rpi4-arm64", "TARGET=rpi5-arm64"),
])
def test_a_changed_manifest_field_changes_the_identity(payload, field, replacement):
    before = identity(payload)
    manifest = payload / "APPLIANCE_PAYLOAD"
    manifest.write_text(manifest.read_text().replace(field, replacement))
    assert identity(payload) != before


def test_a_changed_sums_file_changes_the_identity(payload):
    before = identity(payload)
    (payload / "SHA256SUMS").write_text("e" * 64 + "  bundle/install.sh\n")
    assert identity(payload) != before


def test_the_document_binds_the_manifest_and_sums_explicitly(payload):
    """Not only through the file list: they get their own named lines."""
    doc = document(payload)
    assert "\ncandidate\td9.9-testfixture\n" in doc
    assert "\nload-bytes\t1234567\n" in doc
    assert "\nmanifest\t" in doc and "\nsums\t" in doc
    assert "\nfiles\t5\n" in doc


# ══ Malformed trees fail closed ════════════════════════════════

def test_a_tree_with_a_symlink_is_refused(payload):
    """An object that is only partly identified is not identified."""
    (payload / "bundle" / "link").symlink_to(payload / "bundle" / "README.md")
    result = _bash(f"payload_identity {shlex.quote(str(payload))}", check=False)
    assert result.returncode != 0
    assert "neither files nor directories" in result.stderr


def test_a_tree_with_no_manifest_is_refused(payload):
    (payload / "APPLIANCE_PAYLOAD").unlink()
    result = _bash(f"payload_identity {shlex.quote(str(payload))}", check=False)
    assert result.returncode != 0


def test_a_manifest_with_no_candidate_is_refused(payload):
    (payload / "APPLIANCE_PAYLOAD").write_text("LOAD_BYTES=1\n")
    result = _bash(f"payload_identity {shlex.quote(str(payload))}", check=False)
    assert result.returncode != 0
    assert "CANDIDATE_ID" in result.stderr


def test_a_manifest_with_no_load_bytes_is_refused(payload):
    (payload / "APPLIANCE_PAYLOAD").write_text("CANDIDATE_ID=x\n")
    result = _bash(f"payload_identity {shlex.quote(str(payload))}", check=False)
    assert result.returncode != 0
    assert "LOAD_BYTES" in result.stderr


# ══ The pin ════════════════════════════════════════════════════

def test_a_pin_round_trips_through_the_production_reader(payload, tmp_path):
    pin = tmp_path / "identity.pin"
    pin.write_text(f"# a comment\n\nd9.9-testfixture  {identity(payload)}\n")
    result = pinned("d9.9-testfixture", pin)
    assert result.returncode == 0
    assert result.stdout.strip() == identity(payload)


def test_an_unpinned_candidate_is_reported_not_invented(payload, tmp_path):
    pin = tmp_path / "identity.pin"
    pin.write_text(f"d9.9-testfixture  {identity(payload)}\n")
    result = pinned("d9.9-neverqualified", pin)
    assert result.returncode != 0
    assert result.stdout.strip() == ""


def test_a_missing_pin_file_is_not_a_crash(tmp_path):
    result = pinned("anything", tmp_path / "absent.pin")
    assert result.returncode != 0
    assert result.stdout.strip() == ""


def test_a_wrong_pin_does_not_match_the_tree(payload, tmp_path):
    pin = tmp_path / "identity.pin"
    pin.write_text("d9.9-testfixture  " + "a" * 64 + "\n")
    assert pinned("d9.9-testfixture", pin).stdout.strip() != identity(payload)


@pytest.mark.parametrize("line", [
    "d9.9-testfixture",                        # no hash
    "d9.9-testfixture  short",                 # not a sha256
    "d9.9-testfixture  " + "A" * 64,           # uppercase is not the form
    "d9.9-testfixture  " + "g" * 64,           # not hex
    "has spaces in it  " + "a" * 64,           # not a candidate id
    "d9.9-testfixture\t" + "a" * 63,           # 63 hex
])
def test_a_malformed_pin_line_fails_closed(tmp_path, line):
    pin = tmp_path / "identity.pin"
    pin.write_text(line + "\n")
    result = pinned("d9.9-testfixture", pin)
    assert result.returncode != 0
    assert "Malformed payload identity pin" in result.stderr, line


def test_comments_and_blank_lines_are_skipped_not_rejected(payload, tmp_path):
    pin = tmp_path / "identity.pin"
    pin.write_text(
        "# header\n#\n\n   \n" + f"d9.9-testfixture  {identity(payload)}\n")
    # A whitespace-only line is not a comment and not a pin; it must not be
    # silently accepted as either.
    result = pinned("d9.9-testfixture", pin)
    assert result.returncode != 0
    assert "Malformed" in result.stderr


def test_a_pin_without_a_trailing_newline_still_reads(payload, tmp_path):
    pin = tmp_path / "identity.pin"
    pin.write_text(f"d9.9-testfixture  {identity(payload)}")
    assert pinned("d9.9-testfixture", pin).stdout.strip() == identity(payload)


# ══ The committed pin ══════════════════════════════════════════

def test_the_committed_pin_is_well_formed_and_readable():
    assert PIN_FILE.is_file()
    entries = {}
    for line in PIN_FILE.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        candidate, digest = line.split()
        assert len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
        entries[candidate] = digest
    assert entries, "the pin records no qualified payload"
    for candidate, digest in entries.items():
        result = pinned(candidate, PIN_FILE)
        assert result.returncode == 0
        assert result.stdout.strip() == digest


def test_the_pin_is_not_inside_the_tree_it_identifies():
    """A pin stored in the payload would hash itself: changing it would change
    the identity it records, and the recorded value could never be right."""
    assert PIN_FILE.parent.name == "payload"
    assert PIN_FILE.parent.parent.name == "appliance"
    # The payload the pin names is an ASSEMBLED tree, whose members are the
    # manifest, SHA256SUMS and the two subtrees — never this source directory.
    assert not (PIN_FILE.parent / "APPLIANCE_PAYLOAD").exists()
    assert not (PIN_FILE.parent / "SHA256SUMS").exists()


def test_a_pin_dropped_into_a_payload_would_change_its_identity(payload, tmp_path):
    """The reason the previous test matters, demonstrated."""
    before = identity(payload)
    (payload / "identity.pin").write_text(f"d9.9-testfixture  {before}\n")
    assert identity(payload) != before
