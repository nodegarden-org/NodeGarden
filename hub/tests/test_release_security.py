"""Release security: a distributable firmware never carries real credentials.

THE INCIDENT THIS PINS
----------------------
The development PlatformIO env was also the release env, and main.cpp picked
its credential header with ``#if __has_include("dev_secrets.h")``. So an
ordinary ``pio run`` compiled the developer's real WiFi and MQTT passwords
into the application and exported it straight over the tracked release seed —
the artifact the hub distributes to every node it flashes. Three such binaries
reached git history.

The fix is structural and these tests pin each load-bearing piece of it:

  * only ``env:esp32-node-release`` exports anything at all
  * that env defines NG_RELEASE_BUILD, which makes main.cpp name
    ``dev_secrets.example.h`` directly, so ``dev_secrets.h`` is never
    textually included in a release translation unit
  * the exporter refuses a dirty tree outright, with no override
  * the exporter scans the linked bytes both ways before writing
  * the manifest declares its credential provenance and the hub refuses to
    seed a release that does not

See docs/RELEASE_SECURITY_CONTRACT.md.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from nodegarden.flash.release import BundledReleaseError, load_bundled_release

REPO_ROOT = Path(__file__).resolve().parents[2]
FIRMWARE_DIR = REPO_ROOT / "firmware"
PLATFORMIO_INI = FIRMWARE_DIR / "platformio.ini"
EXPORT_SCRIPT = FIRMWARE_DIR / "scripts" / "export_release.py"
MAIN_CPP = FIRMWARE_DIR / "src" / "main.cpp"
EXAMPLE_SECRETS = FIRMWARE_DIR / "include" / "dev_secrets.example.h"
LOCAL_SECRETS = FIRMWARE_DIR / "include" / "dev_secrets.h"

TRACKED_RELEASE = REPO_ROOT / "hub" / "firmware_targets" / "esp32" / "release"
TRACKED_BINARY = TRACKED_RELEASE / "firmware.bin"
TRACKED_MANIFEST = TRACKED_RELEASE / "firmware.json"

DEV_ENV = "esp32-node"
RELEASE_ENV = "esp32-node-release"


# ── Loading the SCons script without SCons ─────────────────────

class _FakeEnv(dict):
    """Just enough of the PlatformIO/SCons env for the export script."""

    def __init__(self, project_dir, **values):
        super().__init__()
        self._project_dir = str(project_dir)
        self.update(values)

    def get(self, key, default=None):
        return dict.get(self, key, default)

    def subst(self, text):
        return str(text).replace("$PROJECT_DIR", self._project_dir)

    # Module-level SCons wiring — inert here.
    def Append(self, **kwargs):
        pass

    def Alias(self, *args, **kwargs):
        return object()

    def AlwaysBuild(self, *args, **kwargs):
        pass

    def Depends(self, *args, **kwargs):
        pass

    def VerboseAction(self, *args, **kwargs):
        return object()

    def StringifyMacro(self, value):
        return '"%s"' % value

    def BoardConfig(self):
        return {}


def _load_export_module(project_dir, **env_values):
    """Exec export_release.py with a stub SCons environment.

    The script is a SCons tool, not an importable module: it calls
    ``Import("env")`` at module scope. Executing it against a fake env is what
    lets the gates be tested directly instead of only through a real build.
    """
    env = _FakeEnv(project_dir, **env_values)
    namespace = {
        "__name__": "export_release_under_test",
        "__file__": str(EXPORT_SCRIPT),
        "Import": lambda *a, **k: None,
        "env": env,
    }
    code = compile(EXPORT_SCRIPT.read_text(encoding="utf-8"),
                   str(EXPORT_SCRIPT), "exec")
    exec(code, namespace)  # noqa: S102 — loading a known repo script
    return namespace, env


@pytest.fixture
def project(tmp_path):
    """A firmware project dir with the real example header copied in."""
    include = tmp_path / "include"
    include.mkdir()
    shutil.copyfile(EXAMPLE_SECRETS, include / "dev_secrets.example.h")
    return tmp_path


def _example_values():
    module, _ = _load_export_module(FIRMWARE_DIR)
    return module["_read_secret_macros"](EXAMPLE_SECRETS)


def _payload_with(values):
    """A fake linked image embedding the given credential strings."""
    blob = b"\xe9" + b"\x00" * 64
    for value in values:
        blob += value.encode("utf-8") + b"\x00"
    return blob + b"\xff" * 64


# ── 1. The release env cannot consume local dev secrets ────────

def test_main_cpp_names_the_safe_header_directly_in_a_release():
    """A release TU must not even mention dev_secrets.h.

    Deprioritising it is not enough — the guarantee is that the preprocessor
    never has the opportunity to include it.
    """
    source = MAIN_CPP.read_text(encoding="utf-8")
    release_branch = source.split("#if defined(NG_RELEASE_BUILD)", 1)[1]
    release_branch = release_branch.split("#else", 1)[0]

    assert '#include "dev_secrets.example.h"' in release_branch
    assert '#include "dev_secrets.h"' not in release_branch


def test_the_development_branch_still_uses_local_dev_secrets():
    """Developer convenience is preserved; only the release is constrained."""
    source = MAIN_CPP.read_text(encoding="utf-8")
    dev_branch = source.split("#if defined(NG_RELEASE_BUILD)", 1)[1]
    dev_branch = dev_branch.split("#else", 1)[1]
    assert '#include "dev_secrets.h"' in dev_branch


def test_a_release_cannot_be_told_to_allow_dev_secrets():
    """The one named escape hatch is a compile error, not a flag."""
    source = MAIN_CPP.read_text(encoding="utf-8")
    assert "NG_ALLOW_DEV_SECRETS_IN_RELEASE" in source
    assert "#error" in source.split("NG_ALLOW_DEV_SECRETS_IN_RELEASE", 1)[1][:400]


def test_export_refuses_a_build_that_is_not_a_release_build(project):
    """No NG_RELEASE_BUILD means main.cpp took the development branch."""
    module, env = _load_export_module(project, CPPDEFINES=[])
    with pytest.raises(SystemExit) as exc:
        module["_require_release_define"](env)
    assert "NG_RELEASE_BUILD" in str(exc.value)


def test_export_accepts_a_real_release_build(project):
    module, env = _load_export_module(
        project, CPPDEFINES=[("NG_RELEASE_BUILD", "1"), "BOARD_HAS_PSRAM"])
    module["_require_release_define"](env)  # does not raise


# ── 2. The release binary carries the safe example markers ─────

def test_the_scan_requires_every_example_placeholder_present(project):
    module, env = _load_export_module(project)
    values = _example_values()
    assert values, "the example header defines no credential macros"

    module["_scan_release_payload"](env, _payload_with(values.values()))


def test_a_binary_missing_the_placeholders_is_refused(project):
    """If the placeholders are absent, the credentials came from elsewhere."""
    module, env = _load_export_module(project)
    values = _example_values()
    partial = dict(values)
    partial.pop("DEV_WIFI_PASSWORD")

    with pytest.raises(SystemExit) as exc:
        module["_scan_release_payload"](env, _payload_with(partial.values()))
    assert "DEV_WIFI_PASSWORD" in str(exc.value)


# ── 3. An arbitrary real dev secret can never reach the output ─

def test_an_arbitrary_local_secret_in_the_image_is_refused(project):
    """The load-bearing negative assertion, with a value invented here.

    Deliberately not the credential from the real incident: the gate must
    refuse whatever this machine's dev_secrets.h actually holds, not a
    hardcoded list of yesterday's known-bad strings.
    """
    marker = "ng-pass0b-unique-marker-4Kq9wZ2tRxL7"
    (project / "include" / "dev_secrets.h").write_text(
        '#pragma once\n'
        '#define DEV_WIFI_SSID     "ng-real-ssid-Xy7"\n'
        '#define DEV_WIFI_PASSWORD "%s"\n'
        '#define DEV_MQTT_HOST     "10.11.12.13"\n'
        '#define DEV_MQTT_USERNAME "nodegarden_nodes"\n'
        '#define DEV_MQTT_PASSWORD "ng-real-mqtt-pw-8bQ"\n' % marker,
        encoding="utf-8")

    module, env = _load_export_module(project)
    payload = _payload_with(list(_example_values().values()) + [marker])

    with pytest.raises(SystemExit) as exc:
        module["_scan_release_payload"](env, payload)
    message = str(exc.value)
    assert "DEV_WIFI_PASSWORD" in message
    assert marker not in message, "the gate must never echo the secret itself"


def test_a_local_header_left_at_placeholder_values_is_not_a_leak(project):
    """An unfilled copy of the example is not a credential."""
    shutil.copyfile(EXAMPLE_SECRETS, project / "include" / "dev_secrets.h")
    module, env = _load_export_module(project)
    module["_scan_release_payload"](env, _payload_with(_example_values().values()))


# ── 4. A dirty tree is refused outright ────────────────────────

def test_a_dirty_tree_is_refused(project):
    module, env = _load_export_module(project, NG_FW_GIT_DIRTY=True)
    with pytest.raises(SystemExit) as exc:
        module["_require_clean_tree"](env)
    assert "uncommitted" in str(exc.value)


def test_an_unknown_git_state_is_refused(project):
    """Unknown is not clean — a release must be traceable to a commit."""
    module, env = _load_export_module(project, NG_FW_GIT_DIRTY=None)
    with pytest.raises(SystemExit):
        module["_require_clean_tree"](env)


def test_a_clean_tree_passes(project):
    module, env = _load_export_module(project, NG_FW_GIT_DIRTY=False)
    module["_require_clean_tree"](env)


def test_there_is_no_dirty_release_override_anywhere():
    """§13: no bypass may exist that could recreate the original failure."""
    source = EXPORT_SCRIPT.read_text(encoding="utf-8")
    for bypass in ("NG_ALLOW_DIRTY_RELEASE", "ALLOW_DIRTY", "--force",
                   "SKIP_RELEASE_GATE"):
        assert bypass not in source, (
            f"{bypass} would let a dirty developer build become the tracked "
            "release seed again")


# ── 5. A development build exports nothing ─────────────────────

def test_only_the_release_env_is_the_export_authority():
    module, _ = _load_export_module(FIRMWARE_DIR)
    assert module["RELEASE_ENV"] == RELEASE_ENV
    assert module["RELEASE_ENV"] != DEV_ENV


def test_both_envs_exist_and_the_release_env_extends_the_dev_env():
    ini = PLATFORMIO_INI.read_text(encoding="utf-8")
    assert f"[env:{DEV_ENV}]" in ini
    assert f"[env:{RELEASE_ENV}]" in ini

    block = ini.split(f"[env:{RELEASE_ENV}]", 1)[1].split("[env:", 1)[0]
    assert f"extends = env:{DEV_ENV}" in block, (
        "the release must be the same universal firmware, not a fork")
    assert "NG_RELEASE_BUILD=1" in block


def test_a_development_build_exports_nothing(project, capsys):
    """The regression in one assertion: wrong env in, nothing written."""
    module, env = _load_export_module(project, PIOENV=DEV_ENV)
    module["export_bundle"](None, None, env)
    assert "exporting nothing" in capsys.readouterr().out


# ── 6. The hub refuses an unsafe or undeclared secret source ───

APP = b"\xe9" + b"release-bytes" * 128


def _bundled(root: Path, **overrides):
    directory = root / "esp32" / "release"
    directory.mkdir(parents=True)
    (directory / "firmware.bin").write_bytes(APP)
    manifest = {
        "schema_version": 1,
        "firmware_target": "esp32",
        "version": "0.1.0",
        "build_hash": "abc1234",
        "sha256": hashlib.sha256(APP).hexdigest(),
        "file_size": len(APP),
        "git_dirty": False,
        "pio_environment": RELEASE_ENV,
        "secret_source": "example",
        "file": "firmware.bin",
    }
    manifest.update(overrides)
    manifest = {k: v for k, v in manifest.items() if v is not ...}
    (directory / "firmware.json").write_text(json.dumps(manifest))
    return root


def test_a_release_declaring_example_secrets_is_adopted(tmp_path):
    release = load_bundled_release("esp32", root=_bundled(tmp_path))
    assert release is not None
    assert release.secret_source == "example"


def test_a_release_with_no_secret_source_is_refused(tmp_path):
    """Silence is not safety — an undeclared provenance is rejected."""
    with pytest.raises(BundledReleaseError) as exc:
        load_bundled_release("esp32", root=_bundled(tmp_path, secret_source=...))
    assert "secret_source" in str(exc.value)


@pytest.mark.parametrize("unsafe", ["development", "dev_secrets", "local", ""])
def test_a_release_built_from_developer_secrets_is_refused(tmp_path, unsafe):
    with pytest.raises(BundledReleaseError) as exc:
        load_bundled_release("esp32", root=_bundled(tmp_path,
                                                    secret_source=unsafe))
    assert "secret_source" in str(exc.value)


def test_an_unsafe_release_is_never_seeded(tmp_path):
    """The refusal must reach the seeding path, not just the loader."""
    from nodegarden.flash.release import seed_firmware_store

    class _EmptyStore:
        stored = False

        def has_firmware(self):
            return False

        def store(self, *args, **kwargs):
            self.stored = True
            return {}

    store = _EmptyStore()
    assert seed_firmware_store(
        store, "esp32", root=_bundled(tmp_path, secret_source="development")
    ) is None
    assert not store.stored, "an unsafe release must never reach the store"


# ── 8. The tracked release seed stays clean ────────────────────

def test_the_tracked_manifest_declares_a_safe_secret_source():
    manifest = json.loads(TRACKED_MANIFEST.read_text(encoding="utf-8"))
    assert manifest["secret_source"] == "example"
    assert manifest["git_dirty"] is False


def test_the_tracked_manifest_describes_its_own_bytes():
    manifest = json.loads(TRACKED_MANIFEST.read_text(encoding="utf-8"))
    payload = TRACKED_BINARY.read_bytes()
    assert manifest["sha256"] == hashlib.sha256(payload).hexdigest()
    assert manifest["file_size"] == len(payload)


def test_the_tracked_release_binary_carries_the_safe_placeholders():
    payload = TRACKED_BINARY.read_bytes()
    for macro, value in _example_values().items():
        assert value.encode("utf-8") in payload, (
            f"{macro} placeholder missing from the tracked release")


@pytest.mark.skipif(not LOCAL_SECRETS.exists(),
                    reason="no local dev_secrets.h on this machine")
def test_the_tracked_release_binary_carries_no_local_credential():
    """The incident check, run against whatever this machine really holds.

    Never asserts on a hardcoded secret and never prints one: it reports only
    which macro leaked.
    """
    module, _ = _load_export_module(FIRMWARE_DIR)
    local = module["_read_secret_macros"](LOCAL_SECRETS)
    example = _example_values()
    payload = TRACKED_BINARY.read_bytes()

    leaked = [
        macro for macro, value in local.items()
        if value and value != example.get(macro)
        and value.encode("utf-8") in payload
    ]
    assert leaked == [], (
        f"the tracked release binary contains the local value of {leaked}")


# ── The load-bearing regression: dev builds do not touch it ────

def _pio():
    return shutil.which("pio") or shutil.which("platformio")


def _tree_digest(directory: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(directory).as_posix().encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


@pytest.mark.skipif(_pio() is None, reason="PlatformIO is not installed")
@pytest.mark.skipif(os.environ.get("NG_RUN_PIO_TESTS") != "1",
                    reason="set NG_RUN_PIO_TESTS=1 to run the real build")
def test_an_ordinary_development_build_leaves_the_release_bundle_identical():
    """Build the development env for real and prove the seed did not move.

    This is the exact regression: before the split, this build overwrote
    hub/firmware_targets/esp32/release/ with a binary compiled from the
    developer's own credentials.
    """
    bundle = TRACKED_RELEASE.parent
    before = _tree_digest(bundle)

    result = subprocess.run(
        [_pio(), "run", "-e", DEV_ENV],
        cwd=FIRMWARE_DIR, capture_output=True, text=True, timeout=1800,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]

    assert _tree_digest(bundle) == before, (
        "an ordinary development build modified the tracked release bundle")
