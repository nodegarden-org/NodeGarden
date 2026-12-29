"""M2-B: orchestration is untrusted, source-bound and never publishes."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FILE = ROOT / "scripts/release/prepare-appliance-candidate.py"
SPEC = importlib.util.spec_from_file_location("prepare_appliance_candidate", FILE)
assert SPEC is not None and SPEC.loader is not None
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


@pytest.fixture
def project(tmp_path, monkeypatch):
    repo = tmp_path / "checkout"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.org")
    (repo / "VERSION").write_text("0.1.0-alpha.3\n")
    (repo / "install.sh").write_text("installer\n")
    git(repo, "add", "VERSION", "install.sh")
    git(repo, "commit", "-qm", "fixture")
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "update-ref", "refs/remotes/origin/main", head)
    monkeypatch.delenv("NODEGARDEN_DIST_DIR", raising=False)
    monkeypatch.delenv("NODEGARDEN_APPLIANCE_DIR", raising=False)
    return repo, head


def test_exact_clean_head_has_no_writes(project):
    repo, head = project
    assert mod.preflight(repo, head)[0] == "0.1.0-alpha.3"
    assert not (repo / "dist").exists()


@pytest.mark.parametrize("bad", ["", "a" * 39, "z" * 40, "A" * 40])
def test_noncanonical_commit_denied(project, bad):
    with pytest.raises(mod.PreparationError, match="SHA40"):
        mod.preflight(project[0], bad)


def test_different_head_denied(project):
    repo, _ = project
    with pytest.raises(mod.PreparationError, match="HEAD differs"):
        mod.preflight(repo, "a" * 40)


def test_stale_main_denied(project):
    repo, head = project
    tree = git(repo, "rev-parse", "HEAD^{tree}")
    other = git(repo, "commit-tree", tree, "-p", head, "-m", "fixture-other")
    git(repo, "update-ref", "refs/remotes/origin/main", other)
    with pytest.raises(mod.PreparationError, match="origin/main"):
        mod.preflight(repo, head)


def test_dirty_and_untracked_denied(project):
    repo, head = project
    (repo / "VERSION").write_text("0.1.0-alpha.4\n")
    with pytest.raises(mod.PreparationError, match="uncommitted"):
        mod.preflight(repo, head)
    (repo / "VERSION").write_text("0.1.0-alpha.3\n")
    (repo / "unknown.txt").write_text("untracked")
    with pytest.raises(mod.PreparationError, match="untracked"):
        mod.preflight(repo, head)


def test_previous_dist_and_symlink_denied(project):
    repo, head = project
    dist = repo / "dist"
    dist.mkdir()
    (dist / "oci").mkdir()
    with pytest.raises(mod.PreparationError, match="previous or foreign"):
        mod.preflight(repo, head)
    (dist / "oci").rmdir()
    dist.rmdir()
    dist.symlink_to(repo)
    with pytest.raises(mod.PreparationError, match="symlink"):
        mod.preflight(repo, head)


def test_external_workspace_redirect_denied(project, monkeypatch):
    repo, head = project
    monkeypatch.setenv("NODEGARDEN_DIST_DIR", "/outside")
    with pytest.raises(mod.PreparationError, match="NODEGARDEN_DIST_DIR"):
        mod.preflight(repo, head)
    monkeypatch.delenv("NODEGARDEN_DIST_DIR")
    monkeypatch.setenv("NODEGARDEN_APPLIANCE_DIR", "/outside")
    with pytest.raises(mod.PreparationError, match="NODEGARDEN_APPLIANCE_DIR"):
        mod.preflight(repo, head)


def test_payload_manifest_duplicate_denied(tmp_path):
    p = tmp_path / "APPLIANCE_PAYLOAD"
    p.write_text("SOURCE_HEAD=a\nSOURCE_HEAD=b\n")
    with pytest.raises(mod.PreparationError, match="duplicated"):
        mod.manifest_fields(p)


def test_receipt_is_non_overwriting(tmp_path):
    path = tmp_path / "appliance-preparation.json"
    mod.write_receipt(path, {"state": "candidate"})
    original = path.read_bytes()
    with pytest.raises(FileExistsError):
        mod.write_receipt(path, {"state": "replacement"})
    assert path.read_bytes() == original


def test_full_orchestration_order_and_no_publish(project, monkeypatch):
    repo, head = project
    calls = []
    fake = {"schema": mod.RECEIPT_SCHEMA, "classification": "untrusted-candidate",
            "payload_identity_sha256": "c" * 64}
    monkeypatch.setattr(mod, "command", lambda args, **kw: calls.append((args, kw)) or "")
    monkeypatch.setattr(mod, "preflight", lambda r, h: ("0.1.0-alpha.3", "abcdef0"))
    monkeypatch.setattr(mod, "validate_candidate", lambda *a: fake)
    monkeypatch.setattr(mod.os, "geteuid", lambda: 1000)
    (repo / "dist").mkdir()
    result = mod.prepare(repo, head)
    assert result == fake
    assert len(calls) == 3
    commands = [x[0] for x in calls]
    assert commands[0][-1] == "--candidate"
    assert commands[1][-1].endswith("derive-appliance-image-pins.py")
    assert any(x.startswith("--pins=") for x in commands[2])
    assert any(x.startswith("--output=") for x in commands[2])
    assert "--force" not in str(commands)
    assert "--allow-dirty" not in str(commands)
    assert "--skip-load-proof" not in str(commands)
    assert "--publish" not in str(commands)
    assert json.loads((repo / "dist/appliance-preparation.json").read_text()) == fake
    assert calls[2][1]["env"]["NODEGARDEN_APPLIANCE_DIR"] == str(repo / "dist/appliance-work")


def test_root_preparation_denied_before_build(project, monkeypatch):
    repo, head = project
    monkeypatch.setattr(mod.os, "geteuid", lambda: 0)
    with pytest.raises(mod.PreparationError, match="non-root"):
        mod.prepare(repo, head)
    assert not (repo / "dist").exists()


def test_validate_candidate_rejects_wrong_installer_or_source(project, monkeypatch):
    repo, head = project
    dist = repo / "dist"
    payload = dist / "appliance-payload"
    (payload / "bundle").mkdir(parents=True)
    (payload / "bundle" / "install.sh").write_text("installer\n")
    (payload / "SHA256SUMS").write_text("sums\n")
    (dist / "appliance-images.pin").write_text("pins\n")
    (dist / "RELEASE.json").write_text("release\n")
    fields = {"CANDIDATE_ID": "d3.3-abcdef0", "SOURCE_HEAD": head,
              "SOURCE_VERSION": "0.1.0-alpha.3", "SOURCE_DIRTY": "false",
              "CLASSIFICATION": "internal-development", "OFFICIAL_RELEASE": "false",
              "BUNDLE_INSTALLER_SHA256": "0" * 64}
    (payload / "APPLIANCE_PAYLOAD").write_text("".join(f"{k}={v}\n" for k, v in fields.items()))
    with pytest.raises(mod.PreparationError, match="installer differs"):
        mod.validate_candidate(repo, head, "0.1.0-alpha.3", "abcdef0")
    fields["BUNDLE_INSTALLER_SHA256"] = mod.digest(repo / "install.sh")
    fields["SOURCE_HEAD"] = "f" * 40
    (payload / "APPLIANCE_PAYLOAD").write_text("".join(f"{k}={v}\n" for k, v in fields.items()))
    with pytest.raises(mod.PreparationError, match="payload source"):
        mod.validate_candidate(repo, head, "0.1.0-alpha.3", "abcdef0")


def test_failed_oci_pins_step_never_emits_receipt(project, monkeypatch):
    repo, head = project
    calls = []
    monkeypatch.setattr(mod, "preflight", lambda r, h: ("0.1.0-alpha.3", "abcdef0"))
    monkeypatch.setattr(mod.os, "geteuid", lambda: 1000)
    def step(args, **kw):
        calls.append(args)
        if len(calls) == 2:
            raise mod.PreparationError("OCI pin derivation refused")
        return ""
    monkeypatch.setattr(mod, "command", step)
    with pytest.raises(mod.PreparationError, match="OCI pin derivation refused"):
        mod.prepare(repo, head)
    assert len(calls) == 2
    assert not (repo / "dist/appliance-preparation.json").exists()


def test_failed_final_payload_verification_never_emits_receipt(project, monkeypatch):
    repo, head = project
    monkeypatch.setattr(mod, "preflight", lambda r, h: ("0.1.0-alpha.3", "abcdef0"))
    monkeypatch.setattr(mod.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(mod, "command", lambda *a, **kw: "")
    monkeypatch.setattr(mod, "validate_candidate", lambda *a: (_ for _ in ()).throw(
        mod.PreparationError("payload identity mismatch")))
    with pytest.raises(mod.PreparationError, match="payload identity mismatch"):
        mod.prepare(repo, head)
    assert not (repo / "dist/appliance-preparation.json").exists()
