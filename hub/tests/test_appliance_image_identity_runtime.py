"""Real Docker 29/containerd-store regression for Appliance image identity.

The inner daemon has no network and receives only local ``docker save``
archives.  Source CI uses a disposable ``docker:29.7.2-dind`` container and
always runs the synthetic runtime-semantics tests.  A local qualification host
may instead name an already-started disposable rootless daemon with
``NG_D37_DISPOSABLE_DOCKER_HOST`` (and the equivalent
``NG_D37_CLASSIC_DOCKER_HOST`` for the classic-store refusal test).

The frozen factory payload is a separate, explicitly requested qualification:
set ``NG_D37_FACTORY_QUALIFICATION=1`` and point
``NG_APPLIANCE_QUALIFIED_PAYLOAD`` at its extracted payload root.  Once factory
mode is requested, missing input and every authority mismatch are hard failures.

The Debian package epoch/revision in ``rpi4-arm64.final-packages.txt`` maps to
the upstream runtime versions reported by the binaries as follows:

* ``docker-ce[-cli] 5:29.7.2-1~debian.13~trixie`` -> ``29.7.2``
* ``containerd.io 2.3.3-1~debian.13~trixie`` -> ``v2.3.3``
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKER_CLI = shutil.which("docker") or "docker"
SCRIPT = REPO_ROOT / "scripts/appliance/firstboot/nodegarden-appliance-converge"
PAYLOAD_LIB = REPO_ROOT / "scripts/appliance/payload/lib.sh"
STATUS_LIB = REPO_ROOT / "scripts/appliance/status/lib.sh"
PACKAGE_LOCK = REPO_ROOT / "scripts/appliance/deps/rpi4-arm64.final-packages.txt"
DIND_IMAGE = "docker:29.7.2-dind"
IMAGE_NAMES = ("hub", "frontend", "influxdb", "mosquitto")
FACTORY_QUALIFICATION_ENV = "NG_D37_FACTORY_QUALIFICATION"
FACTORY_PAYLOAD_ENV = "NG_APPLIANCE_QUALIFIED_PAYLOAD"
EXACT_IMAGE_AUTHORITY = {
    "hub": {
        "archive": "images/hub-linux-arm64.tar",
        "archive_sha256": "4c0fb6a0f3f97ac649a399890e298e530fa062d90edf2e2b97d6b7e348edef43",
        "compose_ref": "ghcr.io/nodegarden-org/hub:0.1.0-alpha.2",
        "manifest": "sha256:a20b2d107621941df78114b18c64049c20db0a465f195062c7b6a82486e78315",
        "platform": "linux/arm64",
    },
    "frontend": {
        "archive": "images/frontend-linux-arm64.tar",
        "archive_sha256": "1dba27ba13d0f90e6b2188447c1e2eeb0108ba71cda59c3d7b92b8b4fc8cc5dd",
        "compose_ref": "ghcr.io/nodegarden-org/frontend:0.1.0-alpha.2",
        "manifest": "sha256:562a4b53c57dcf1c9e196f008b6aef1a355c47955d22e93921057e3749ef54d8",
        "platform": "linux/arm64",
    },
    "influxdb": {
        "archive": "images/influxdb-linux-arm64.tar",
        "archive_sha256": "4fce8ff444d9b28be9433b20027f5ccdb2db200c05f8bc5bad7aa3da3983190c",
        "compose_ref": "influxdb:1.8.10",
        "manifest": "sha256:93ee9cd349882c18e69980d85fe4d2d0667c9dcbdd611c019bd1f7816884aa81",
        "platform": "linux/arm64",
    },
    "mosquitto": {
        "archive": "images/mosquitto-linux-arm64.tar",
        "archive_sha256": "cae5b4c05f72b12984ec7f553a8f8d0a05904549402594e34439e7d7e82ae9e0",
        "compose_ref": "eclipse-mosquitto:2.0.20",
        "manifest": "sha256:abfdc94b998ecacc5c56c1ae646ae0fa79e115553029f59688f58cee59470db0",
        "platform": "linux/arm64",
    },
}
COMPOSE_REFS = {
    name: EXACT_IMAGE_AUTHORITY[name]["compose_ref"] for name in IMAGE_NAMES
}


def _run(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
    timeout: int = 120,
    stdin: IO[bytes] | None = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv, env=env, text=True, capture_output=True, timeout=timeout, stdin=stdin
    )


def _ci() -> bool:
    return os.environ.get("CI", "").lower() == "true"


def _unavailable(reason: str) -> None:
    message = f"D3.7 real Docker regression unavailable: {reason}"
    if _ci() or _factory_qualification_requested():
        pytest.fail(message)
    pytest.skip(message)


def _factory_qualification_requested() -> bool:
    value = os.environ.get(FACTORY_QUALIFICATION_ENV, "")
    if value in ("", "0"):
        return False
    if value == "1":
        return True
    pytest.fail(f"{FACTORY_QUALIFICATION_ENV} must be unset, 0, or 1; got {value!r}")


def _factory_payload_source() -> Path:
    if not _factory_qualification_requested():
        pytest.skip("factory qualification not requested")
    source_value = os.environ.get(FACTORY_PAYLOAD_ENV)
    if not source_value:
        pytest.fail(
            f"{FACTORY_PAYLOAD_ENV} is required when "
            f"{FACTORY_QUALIFICATION_ENV}=1"
        )
    source = Path(source_value).resolve()
    manifest = source / "APPLIANCE_PAYLOAD"
    if not source.is_dir() or not manifest.is_file() or manifest.is_symlink():
        pytest.fail(f"qualified payload is missing a regular APPLIANCE_PAYLOAD: {source}")
    return source


def _package_versions() -> tuple[str, str]:
    packages = {}
    for line in PACKAGE_LOCK.read_text().splitlines():
        fields = line.split("\t")
        if len(fields) == 3:
            packages[fields[0]] = fields[2]
    assert packages["docker-ce"] == packages["docker-ce-cli"]
    docker_match = re.fullmatch(r"5:(\d+\.\d+\.\d+)-1~debian\.13~trixie", packages["docker-ce"])
    containerd_match = re.fullmatch(
        r"(\d+\.\d+\.\d+)-1~debian\.13~trixie", packages["containerd.io"]
    )
    assert docker_match and containerd_match, packages
    return docker_match.group(1), containerd_match.group(1)


@dataclass
class _Daemon:
    prefix: list[str]
    env: dict[str, str]
    store: str
    container_name: str | None = None
    runtime_image: str = "host-packaged dockerd"

    def docker(self, *args: str, timeout: int = 120) -> subprocess.CompletedProcess:
        return _run(self.prefix + list(args), env=self.env, timeout=timeout)

    def containerd_version(self) -> str:
        if self.container_name:
            result = _run(
                ["docker", "exec", self.container_name, "containerd", "--version"],
                env=self.env,
            )
        else:
            result = _run(["containerd", "--version"], env=self.env)
        assert result.returncode == 0, result.stdout + result.stderr
        match = re.search(r"\bv?(\d+\.\d+\.\d+)\b", result.stdout)
        assert match, result.stdout
        return match.group(1)


def _assert_runtime_authority(daemon: _Daemon) -> None:
    expected_docker, expected_containerd = _package_versions()
    version = daemon.docker(
        "version", "--format", "{{.Server.Version}} {{.Client.Version}}"
    )
    assert version.returncode == 0, version.stdout + version.stderr
    server, client = version.stdout.strip().split()
    assert server == expected_docker
    assert client == expected_docker
    actual_containerd = daemon.containerd_version()
    assert actual_containerd == expected_containerd

    info = daemon.docker("info", "--format", "{{json .DriverStatus}}")
    assert info.returncode == 0, info.stdout + info.stderr
    has_containerd_store = "io.containerd.snapshotter.v1" in info.stdout
    assert has_containerd_store is (daemon.store == "containerd")
    print(f"RUNTIME_DOCKER_VERSION={server}")
    print(f"RUNTIME_CONTAINERD_VERSION={actual_containerd}")
    print(f"RUNTIME_STORE={daemon.store}")
    print(f"RUNTIME_IMAGE={daemon.runtime_image}")


def _external_daemon(store: str, variable: str) -> _Daemon | None:
    host = os.environ.get(variable)
    if not host:
        return None
    if not host.startswith("unix:///tmp/"):
        pytest.fail(f"{variable} must identify a disposable Unix socket under /tmp")
    env = {**os.environ, "DOCKER_HOST": host}
    probe = _run(["docker", "info"], env=env)
    if probe.returncode != 0:
        _unavailable(f"{variable} does not answer: {probe.stderr.strip()}")
    return _Daemon([DOCKER_CLI], env, store)


def _dind_daemon(store: str, mount_root: Path) -> _Daemon:
    if not shutil.which("docker"):
        _unavailable("docker CLI is absent")
    env = dict(os.environ)
    if _run(["docker", "info"], env=env).returncode != 0:
        _unavailable("no outer daemon is available to start privileged dind")

    present = _run(["docker", "image", "inspect", DIND_IMAGE], env=env)
    if present.returncode != 0:
        pulled = _run(["docker", "pull", "-q", DIND_IMAGE], env=env, timeout=600)
        if pulled.returncode != 0:
            _unavailable(f"cannot acquire {DIND_IMAGE}: {pulled.stderr.strip()}")

    image = _run(
        ["docker", "image", "inspect", DIND_IMAGE, "--format", "{{.Id}} {{json .RepoDigests}}"],
        env=env,
    )
    assert image.returncode == 0, image.stdout + image.stderr
    name = f"ng-d37-identity-{os.getpid()}-{store}-{uuid.uuid4().hex[:8]}"
    command = [
        "docker", "run", "-d", "--name", name, "--privileged", "--network", "none",
        "-e", "DOCKER_TLS_CERTDIR=", "-v", f"{mount_root}:{mount_root}:ro", DIND_IMAGE,
    ]
    if store == "classic":
        command += ["--feature", "containerd-snapshotter=false", "--storage-driver", "overlay2"]
    started = _run(command, env=env, timeout=180)
    if started.returncode != 0:
        _run(["docker", "rm", "-f", "-v", name], env=env)
        _unavailable(f"privileged {DIND_IMAGE} failed to start: {started.stderr.strip()}")

    daemon = _Daemon(
        [DOCKER_CLI, "exec", "-i", name, "docker"], env, store,
        container_name=name, runtime_image=image.stdout.strip(),
    )
    for _attempt in range(120):
        if daemon.docker("info", timeout=10).returncode == 0:
            return daemon
        time.sleep(0.5)
    logs = _run(["docker", "logs", name], env=env)
    _run(["docker", "rm", "-f", "-v", name], env=env)
    _unavailable(f"disposable dind did not become ready: {logs.stderr[-2000:]}")
    raise AssertionError("unreachable")


def _daemon_fixture(
    store: str, variable: str, mount_root: Path
) -> Iterator[_Daemon]:
    daemon = _external_daemon(store, variable)
    owned = daemon is None
    if daemon is None:
        daemon = _dind_daemon(store, mount_root)
    try:
        _assert_runtime_authority(daemon)
        yield daemon
    finally:
        if owned and daemon.container_name:
            _run(
                ["docker", "rm", "-f", "-v", daemon.container_name], env=daemon.env
            )


@pytest.fixture(scope="module")
def runtime_daemon(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Daemon]:
    yield from _daemon_fixture(
        "containerd", "NG_D37_DISPOSABLE_DOCKER_HOST", tmp_path_factory.getbasetemp()
    )


@pytest.fixture(scope="module")
def classic_daemon(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Daemon]:
    yield from _daemon_fixture(
        "classic", "NG_D37_CLASSIC_DOCKER_HOST", tmp_path_factory.getbasetemp()
    )


def _add_tar_bytes(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = 0o644
    tar.addfile(info, io.BytesIO(data))


def _containerd_name(reference: str) -> str:
    if "/" not in reference:
        return "docker.io/library/" + reference
    first = reference.split("/", 1)[0]
    if "." not in first and ":" not in first and first != "localhost":
        return "docker.io/" + reference
    return reference


def _synthetic_archive(
    path: Path,
    compose_ref: str,
    *,
    seed: str,
    manifest_annotation: str | None = None,
    nested: bool = False,
) -> dict[str, str]:
    config_blob = json.dumps(
        {
            "architecture": "arm64", "os": "linux", "config": {"Labels": {"seed": seed}},
            "rootfs": {"type": "layers", "diff_ids": []},
        },
        separators=(",", ":"), sort_keys=True,
    ).encode()
    config_digest = "sha256:" + hashlib.sha256(config_blob).hexdigest()
    manifest = {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "config": {
            "mediaType": "application/vnd.oci.image.config.v1+json",
            "digest": config_digest,
            "size": len(config_blob),
        },
        "layers": [],
    }
    if manifest_annotation is not None:
        manifest["annotations"] = {"org.nodegarden.test.variant": manifest_annotation}
    manifest_blob = json.dumps(manifest, separators=(",", ":"), sort_keys=True).encode()
    manifest_digest = "sha256:" + hashlib.sha256(manifest_blob).hexdigest()
    image_descriptor = {
        "mediaType": "application/vnd.oci.image.manifest.v1+json",
        "digest": manifest_digest,
        "size": len(manifest_blob),
        "platform": {"architecture": "arm64", "os": "linux"},
    }
    blobs = {
        "blobs/sha256/" + config_digest.split(":", 1)[1]: config_blob,
        "blobs/sha256/" + manifest_digest.split(":", 1)[1]: manifest_blob,
    }
    if nested:
        nested_blob = json.dumps(
            {
                "schemaVersion": 2,
                "mediaType": "application/vnd.oci.image.index.v1+json",
                "manifests": [image_descriptor],
            },
            separators=(",", ":"), sort_keys=True,
        ).encode()
        nested_digest = "sha256:" + hashlib.sha256(nested_blob).hexdigest()
        blobs["blobs/sha256/" + nested_digest.split(":", 1)[1]] = nested_blob
        target = {
            "mediaType": "application/vnd.oci.image.index.v1+json",
            "digest": nested_digest,
            "size": len(nested_blob),
            "annotations": {
                "io.containerd.image.name": _containerd_name(compose_ref),
                "org.opencontainers.image.ref.name": compose_ref.rsplit(":", 1)[-1],
            },
        }
        legacy = None
    else:
        target = image_descriptor | {
            "annotations": {"io.containerd.image.name": _containerd_name(compose_ref)}
        }
        legacy = [{
            "Config": "blobs/sha256/" + config_digest.split(":", 1)[1],
            "RepoTags": [compose_ref], "Layers": [],
        }]
    index = {
        "schemaVersion": 2,
        "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": [target],
    }
    with tarfile.open(path, "w") as tar:
        _add_tar_bytes(tar, "oci-layout", b'{"imageLayoutVersion":"1.0.0"}')
        _add_tar_bytes(tar, "index.json", json.dumps(index, separators=(",", ":")).encode())
        if legacy is not None:
            _add_tar_bytes(tar, "manifest.json", json.dumps(legacy).encode())
        for name, data in blobs.items():
            _add_tar_bytes(tar, name, data)
    return {"manifest": manifest_digest, "config": config_digest, "archive": str(path)}


def _write_executable(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(0o755)


def _manifest_values(path: Path) -> dict[str, str]:
    return dict(
        line.split("=", 1) for line in path.read_text().splitlines()
        if line and not line.startswith("#") and "=" in line
    )


def _assert_exact_payload_metadata(values: dict[str, str]) -> None:
    assert values.get("IMAGES", "").split() == list(IMAGE_NAMES), (
        "qualified payload image set/order does not match independent authority"
    )
    for name in IMAGE_NAMES:
        upper = name.upper()
        authority = EXACT_IMAGE_AUTHORITY[name]
        assert authority["platform"] == "linux/arm64"
        expected_fields = {
            "ARCHIVE": authority["archive"],
            "ARCHIVE_SHA256": authority["archive_sha256"],
            "COMPOSE_REF": authority["compose_ref"],
            "MANIFEST_DIGEST": authority["manifest"],
            "PLATFORM": authority["platform"],
        }
        for field, expected in expected_fields.items():
            actual = values.get(f"IMAGE_{upper}_{field}")
            assert actual == expected, (
                f"{name} payload {field}={actual!r}; independent authority "
                f"requires {expected!r}"
            )


def _tar_regular_member_bytes(
    archive: tarfile.TarFile, member_name: str
) -> bytes:
    matches = [member for member in archive.getmembers() if member.name == member_name]
    assert len(matches) == 1, (
        f"{archive.name} must contain exactly one regular {member_name}; "
        f"found {len(matches)}"
    )
    member = matches[0]
    assert member.isfile(), f"{archive.name}:{member_name} is not a regular file"
    extracted = archive.extractfile(member)
    assert extracted is not None
    return extracted.read()


def _assert_exact_archives(source: Path) -> None:
    values = _manifest_values(source / "APPLIANCE_PAYLOAD")
    _assert_exact_payload_metadata(values)
    for name in IMAGE_NAMES:
        authority = EXACT_IMAGE_AUTHORITY[name]
        archive_path = source / authority["archive"]
        assert archive_path.is_file() and not archive_path.is_symlink(), (
            f"{name} archive is missing or not a regular file: {archive_path}"
        )
        with archive_path.open("rb") as stream:
            archive_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
        assert archive_sha256 == authority["archive_sha256"], (
            f"{name} archive sha256:{archive_sha256} does not match independent "
            f"authority sha256:{authority['archive_sha256']}"
        )

        with tarfile.open(archive_path, "r:*") as archive:
            index_blob = _tar_regular_member_bytes(archive, "index.json")
            index = json.loads(index_blob)
            assert index.get("schemaVersion") == 2
            descriptors = index.get("manifests")
            assert isinstance(descriptors, list), f"{name} OCI index has no descriptors"
            matching = [
                descriptor for descriptor in descriptors
                if isinstance(descriptor, dict)
                and descriptor.get("digest") == authority["manifest"]
            ]
            assert len(matching) == 1, (
                f"{name} OCI index must resolve exactly one independently pinned target"
            )
            target = matching[0]
            assert target.get("mediaType") in {
                "application/vnd.docker.distribution.manifest.v2+json",
                "application/vnd.oci.image.manifest.v1+json",
            }, f"{name} target is not a single-platform image manifest"
            assert target.get("digest") == authority["manifest"], (
                f"{name} OCI target digest does not match independent authority"
            )
            target_platform = target.get("platform")
            assert isinstance(target_platform, dict)
            assert target_platform.get("architecture") == "arm64" and (
                target_platform.get("os") == "linux"
            ), f"{name} OCI target platform is not linux/arm64"
            manifest_hex = authority["manifest"].removeprefix("sha256:")
            manifest_blob = _tar_regular_member_bytes(
                archive, f"blobs/sha256/{manifest_hex}"
            )
        observed_manifest = "sha256:" + hashlib.sha256(manifest_blob).hexdigest()
        assert observed_manifest == authority["manifest"], (
            f"{name} manifest blob does not reproduce independent authority"
        )


def _copy_regular(source: Path, destination: Path) -> None:
    assert source.is_file() and not source.is_symlink(), source
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def _payload(
    tmp_path: Path,
    records: dict[str, dict[str, str]] | None = None,
    *,
    qualified_source: Path | None = None,
) -> dict:
    payload = tmp_path / "payload"
    runtime = tmp_path / "runtime"
    state = tmp_path / "state"
    install = tmp_path / "install"
    fake_bin = tmp_path / "bin"
    sysfs = tmp_path / "sys-class-block"
    status_library = tmp_path / "usr/lib/nodegarden-appliance/status"
    volatile_state = tmp_path / "run/nodegarden-appliance"
    for directory in (
        payload / "images", payload / "bundle", runtime, fake_bin, status_library
    ):
        directory.mkdir(parents=True, exist_ok=True)

    provenance = "synthetic local docker-save fixture"
    if qualified_source is not None:
        source_values = _manifest_values(qualified_source / "APPLIANCE_PAYLOAD")
        records = {}
        for name in IMAGE_NAMES:
            upper = name.upper()
            authority = EXACT_IMAGE_AUTHORITY[name]
            archive_rel = authority["archive"]
            source_archive = qualified_source / archive_rel
            destination = payload / "images" / f"{name}-linux-arm64.tar"
            _copy_regular(source_archive, destination)
            records[name] = {
                "manifest": authority["manifest"],
                "config": source_values[f"IMAGE_{upper}_CONFIG_DIGEST"],
                "archive": str(destination),
                "archive_sha256": authority["archive_sha256"],
            }
        provenance = f"qualified payload {qualified_source}"
    assert records is not None

    source_head = _run(
        ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
        env=os.environ,
        timeout=30,
    )
    assert source_head.returncode == 0, source_head.stderr
    lines = [
        "SCHEMA=nodegarden-appliance-payload/1", "STAGE=D3.7",
        "CANDIDATE_ID=d3.7-runtime-regression", "CLASSIFICATION=test",
        "OFFICIAL_RELEASE=false", "TARGET=rpi4-arm64", "PLATFORM=linux/arm64",
        "SOURCE_HEAD=" + source_head.stdout.strip(), "SOURCE_SHORT=runtime",
        "SOURCE_DIRTY=false", "SOURCE_VERSION=0.1.0-alpha.2",
        "CREATED_UTC=2026-09-13T00:00:00Z", "BUNDLE_ROOT=bundle",
        "BUNDLE_VERSION=0.1.0-alpha.2", "BUNDLE_INSTALLER=bundle/install.sh",
        "BUNDLE_INSTALLER_SHA256=" + "b" * 64, "BUNDLE_RELEASE_STATE=test",
        "BUNDLE_FILES=1", "SUMS_FILE=SHA256SUMS", "SUMS_SHA256=" + "c" * 64,
        "FILE_COUNT=5", "PAYLOAD_BYTES=4", "LOAD_BYTES=1",
        "LOAD_BYTES_MEASURED_ON=runtime-test", "IMAGES=" + " ".join(IMAGE_NAMES),
    ]
    for name in IMAGE_NAMES:
        upper = name.upper()
        archive = Path(records[name]["archive"])
        destination = payload / "images" / f"{name}-linux-arm64.tar"
        if archive != destination:
            _copy_regular(archive, destination)
        archive_sha256 = records[name].get("archive_sha256", "d" * 64)
        lines += [
            f"IMAGE_{upper}_COMPOSE_REF={COMPOSE_REFS[name]}",
            f"IMAGE_{upper}_ARCHIVE=images/{destination.name}",
            f"IMAGE_{upper}_ARCHIVE_SHA256={archive_sha256}",
            f"IMAGE_{upper}_ARCHIVE_BYTES={destination.stat().st_size}",
            f"IMAGE_{upper}_PLATFORM=linux/arm64",
            f"IMAGE_{upper}_INDEX_DIGEST=sha256:" + "e" * 64,
            f"IMAGE_{upper}_MANIFEST_DIGEST={records[name]['manifest']}",
            f"IMAGE_{upper}_CONFIG_DIGEST={records[name]['config']}",
            f"IMAGE_{upper}_SOURCE=test", f"IMAGE_{upper}_PROVENANCE={provenance}",
        ]
    (payload / "APPLIANCE_PAYLOAD").write_text("\n".join(lines) + "\n")
    (payload / "SHA256SUMS").write_text("")
    shutil.copy2(PAYLOAD_LIB, runtime / "lib.sh")
    status_lib = status_library / "lib.sh"
    shutil.copy2(STATUS_LIB, status_lib)
    status_lib.chmod(0o644)
    (runtime / "images.pin").write_text("runtime-test pins\n")
    event_log = tmp_path / "events"
    _write_executable(
        runtime / "verify-payload.sh",
        '#!/usr/bin/env bash\nprintf "VERIFY\\n" >> "$EVENT_LOG"\n',
    )
    _write_executable(
        payload / "bundle/install.sh",
        """#!/usr/bin/env bash
read_env_value() { return 1; }
health_json() { printf '{"status":"healthy"}\\n'; }
gate_health_healthy() { return 0; }
gate_ui_reachable() { return 0; }
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then return 0; fi
printf 'INSTALL:%s\\n' "$*" >> "$EVENT_LOG"
""",
    )
    _write_executable(
        fake_bin / "install",
        """#!/usr/bin/env bash
if [ "$#" -eq 9 ] && [ "$1" = -d ] && [ "$2" = -o ] && [ "$3" = 0 ] \
   && [ "$4" = -g ] && [ "$5" = 0 ] && [ "$6" = -m ] && [ "$7" = 0755 ] \
   && [ "$8" = -- ] && [ "$9" = "$FAKE_STATUS_RUNTIME_DIR" ]; then
  mkdir -p -- "$9"
  chmod 0755 -- "$9"
  exit 0
fi
exec /usr/bin/install "$@"
""",
    )
    _write_executable(
        fake_bin / "stat",
        """#!/usr/bin/env bash
if [ "$#" -eq 3 ] && [ "$1" = -c ] && [ "$2" = '%u:%g:%a' ] \
   && [ "$3" = "$FAKE_STATUS_RUNTIME_DIR" ]; then
  printf '0:0:755\\n'
  exit 0
fi
exec /usr/bin/stat "$@"
""",
    )
    _write_executable(fake_bin / "findmnt", "#!/usr/bin/env bash\nprintf '/dev/sda2\\n'\n")
    _write_executable(
        fake_bin / "lsblk",
        """#!/usr/bin/env bash
field=""; device=""
while [ "$#" -gt 0 ]; do
  case "$1" in -o) field="$2"; shift 2 ;; --) device="$2"; break ;; *) shift ;; esac
done
case "${device}:${field}" in
  /dev/sda2:KNAME) printf 'sda2\n' ;; /dev/sda2:TYPE) printf 'part\n' ;;
  /dev/sda2:PKNAME) printf 'sda\n' ;; /dev/sda:TYPE) printf 'disk\n' ;; *) exit 1 ;;
esac
""",
    )
    for name in ("sda2", "sda"):
        (sysfs / name).mkdir(parents=True)
    disk = 32 * 1024**3
    start = 256 * 1024**2
    partition = disk - start - 512 * 1024
    (sysfs / "sda2/start").write_text(f"{start // 512}\n")
    (sysfs / "sda2/size").write_text(f"{partition // 512}\n")
    (sysfs / "sda/size").write_text(f"{disk // 512}\n")
    boot_id = tmp_path / "boot-id"
    boot_id.write_text("11111111-2222-4333-8444-555555555555\n")
    return {
        "payload": payload, "runtime": runtime, "state": state, "install": install,
        "fake_bin": fake_bin, "sysfs": sysfs, "events": event_log,
        "partition": partition, "records": records, "provenance": provenance,
        "status_lib": status_lib, "volatile_state": volatile_state,
        "boot_id": boot_id,
    }


def _synthetic_payload(tmp_path: Path, *, nested_first: bool = False) -> dict:
    source = tmp_path / "source-archives"
    source.mkdir()
    records = {}
    for index, name in enumerate(IMAGE_NAMES):
        records[name] = _synthetic_archive(
            source / f"{name}.tar", COMPOSE_REFS[name], seed=f"image-{index}",
            nested=nested_first and name == "hub",
        )
    return _payload(tmp_path, records)


def _clear_refs(daemon: _Daemon) -> None:
    # The containerd store can retain multiple platform records under one tag.
    # Remove each scoped ref until no record resolves; never use a broad prune.
    for ref in COMPOSE_REFS.values():
        for _record in range(8):
            if daemon.docker("image", "inspect", ref).returncode != 0:
                break
            removed = daemon.docker("image", "rm", "-f", ref)
            assert removed.returncode == 0, removed.stdout + removed.stderr
        else:
            pytest.fail(f"could not clear all disposable records for {ref}")


def _load_archive_over_stdin(
    daemon: _Daemon, archive: Path
) -> subprocess.CompletedProcess:
    # The disposable dind entrypoint mounts a tmpfs over /tmp, so a host pytest
    # path handed to `docker load --input` does not resolve inside the
    # container.  Read the archive here and stream it to the daemon, which is
    # the same host-reads/daemon-receives boundary the _run_worker wrapper
    # gives the production worker.
    assert archive.is_file() and not archive.is_symlink(), (
        f"synthetic archive was not produced as a regular host file: {archive}"
    )
    archive_bytes = archive.stat().st_size
    assert archive_bytes > 0, f"synthetic archive is empty: {archive}"
    with archive.open("rb") as stream:
        return _run(daemon.prefix + ["load"], env=daemon.env, stdin=stream)


def _worker_environment(daemon: _Daemon, layout: dict) -> dict[str, str]:
    return {
        **daemon.env,
        "PATH": f"{layout['fake_bin']}:{daemon.env.get('PATH', os.defpath)}",
        "NODEGARDEN_APPLIANCE_PAYLOAD_ROOT": str(layout["payload"]),
        "NODEGARDEN_APPLIANCE_RUNTIME_ROOT": str(layout["runtime"]),
        "NODEGARDEN_APPLIANCE_STATE_DIR": str(layout["state"]),
        "NODEGARDEN_APPLIANCE_STATUS_LIB": str(layout["status_lib"]),
        "NODEGARDEN_APPLIANCE_STATUS_VOLATILE_PATH": str(
            layout["volatile_state"] / "status"
        ),
        "NODEGARDEN_APPLIANCE_STATUS_PERSISTENT_PATH": str(
            layout["state"] / "status"
        ),
        "NG_STATUS_BOOT_ID_PATH": str(layout["boot_id"]),
        "NODEGARDEN_BASE": str(layout["install"]),
        "NODEGARDEN_APPLIANCE_SYS_CLASS_BLOCK": str(layout["sysfs"]),
        "NODEGARDEN_APPLIANCE_ROOT_FS_BYTES": str(layout["partition"] * 99 // 100),
        "NODEGARDEN_APPLIANCE_ROOT_AVAILABLE_BYTES": "1000000000000",
        "NODEGARDEN_APPLIANCE_RESERVE_BYTES": "1",
        "NODEGARDEN_APPLIANCE_ROOTFS_WAIT_INTERVAL": "0",
        "NODEGARDEN_APPLIANCE_ROOTFS_MAX_ATTEMPTS": "1",
        "EVENT_LOG": str(layout["events"]),
        "FAKE_STATUS_RUNTIME_DIR": str(layout["volatile_state"]),
    }


def _run_worker(daemon: _Daemon, layout: dict) -> subprocess.CompletedProcess:
    wrapper = layout["fake_bin"] / "docker"
    prefix = shlex.join(daemon.prefix)
    _write_executable(
        wrapper,
        f"""#!/usr/bin/env bash
if [ "${{1:-}}" = load ] && [ "${{2:-}}" = --input ] && [ "$#" -eq 3 ]; then
  archive="$3"
  exec {prefix} load < "$archive"
fi
exec {prefix} "$@"
""",
    )
    env = _worker_environment(daemon, layout)
    return _run([str(SCRIPT)], env=env, timeout=600)


def _events(layout: dict) -> list[str]:
    return layout["events"].read_text().splitlines() if layout["events"].exists() else []


def _assert_image_identity_terminal_status(layout: dict) -> None:
    status_path = layout["volatile_state"] / "status"
    assert status_path.is_file() and not status_path.is_symlink()
    status = _manifest_values(status_path)
    updated = status.pop("UPDATED_UTC")
    since = status.pop("SINCE_UTC")
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", updated)
    assert since == updated
    assert status == {
        "SCHEMA": "nodegarden-appliance-status/1",
        "STATE": "failed",
        "BOOT_ID": "11111111-2222-4333-8444-555555555555",
        "RETRYABLE": "false",
        "ACTION_REQUIRED": "required",
        "DATA_SAFE": "unknown",
        "SOURCE": "converge",
        "DETAIL": "image_identity_invalid",
        "REASON": "service_convergence_failed",
    }


def test_real_runtime_harness_contains_canonical_d4_2_status_prerequisite(
    tmp_path: Path,
):
    layout = _synthetic_payload(tmp_path)
    daemon = _Daemon([DOCKER_CLI], dict(os.environ), "containerd")
    env = _worker_environment(daemon, layout)
    assert layout["status_lib"].read_bytes() == STATUS_LIB.read_bytes()
    assert layout["status_lib"].stat().st_mode & 0o777 == 0o644
    assert env["NODEGARDEN_APPLIANCE_STATUS_LIB"] == str(layout["status_lib"])
    assert env["NODEGARDEN_APPLIANCE_STATUS_VOLATILE_PATH"] == str(
        layout["volatile_state"] / "status"
    )
    assert env["NODEGARDEN_APPLIANCE_STATUS_PERSISTENT_PATH"] == str(
        layout["state"] / "status"
    )
    assert env["NG_STATUS_BOOT_ID_PATH"] == str(layout["boot_id"])


def test_real_containerd_worker_loads_all_images_and_reaches_installer(
    runtime_daemon: _Daemon, tmp_path: Path
):
    _clear_refs(runtime_daemon)
    layout = _synthetic_payload(tmp_path)
    result = _run_worker(runtime_daemon, layout)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _events(layout) == ["VERIFY", "INSTALL:--mode=appliance"]
    for name in IMAGE_NAMES:
        observed = runtime_daemon.docker(
            "image", "inspect", "--format",
            "{{.Descriptor.digest}} {{.Os}}/{{.Architecture}}", COMPOSE_REFS[name],
        )
        assert observed.stdout.strip() == layout["records"][name]["manifest"] + " linux/arm64"
    assert (layout["state"] / "bootstrap-complete").is_file()


def test_real_containerd_replaces_same_config_different_manifest_tag(
    runtime_daemon: _Daemon, tmp_path: Path
):
    _clear_refs(runtime_daemon)
    layout = _synthetic_payload(tmp_path)
    expected_manifest = layout["records"]["hub"]["manifest"]
    wrong = _synthetic_archive(
        tmp_path / "same-config-different-manifest.tar", "ng-d37/wrong:1",
        seed="image-0", manifest_annotation="changed-manifest",
    )
    assert wrong["config"] == layout["records"]["hub"]["config"]
    assert wrong["manifest"] != expected_manifest
    loaded = _load_archive_over_stdin(runtime_daemon, Path(wrong["archive"]))
    assert loaded.returncode == 0, (
        f"docker load of the wrong-manifest archive failed: rc={loaded.returncode}\n"
        f"stdout: {loaded.stdout}\nstderr: {loaded.stderr}"
    )
    tagged = runtime_daemon.docker("tag", wrong["manifest"], COMPOSE_REFS["hub"])
    assert tagged.returncode == 0, (
        f"docker tag of the wrong manifest onto {COMPOSE_REFS['hub']} failed: "
        f"rc={tagged.returncode}\nstdout: {tagged.stdout}\nstderr: {tagged.stderr}"
    )
    # Prove the precondition through the same real daemon before the worker
    # runs: the hub tag must resolve to the wrong manifest, not the qualified one.
    before = runtime_daemon.docker(
        "image", "inspect", "--format", "{{.Descriptor.digest}}", COMPOSE_REFS["hub"]
    )
    assert before.returncode == 0, before.stdout + before.stderr
    pre_worker_manifest = before.stdout.strip()
    assert pre_worker_manifest == wrong["manifest"], (
        f"{COMPOSE_REFS['hub']} was not pointed at the wrong manifest "
        f"{wrong['manifest']} before the worker ran; observed {pre_worker_manifest}"
    )
    assert pre_worker_manifest != expected_manifest
    result = _run_worker(runtime_daemon, layout)
    assert result.returncode == 0, result.stdout + result.stderr
    observed = runtime_daemon.docker(
        "image", "inspect", "--format",
        "{{.Descriptor.digest}} {{.Os}}/{{.Architecture}}", COMPOSE_REFS["hub"],
    )
    assert observed.returncode == 0, observed.stdout + observed.stderr
    assert observed.stdout.strip() == f"{expected_manifest} linux/arm64"


def test_real_containerd_wrong_postload_manifest_exits_22_before_progression(
    runtime_daemon: _Daemon, tmp_path: Path
):
    _clear_refs(runtime_daemon)
    layout = _synthetic_payload(tmp_path)
    manifest = layout["payload"] / "APPLIANCE_PAYLOAD"
    expected = layout["records"]["hub"]["manifest"]
    manifest.write_text(manifest.read_text().replace(expected, "sha256:" + "9" * 64, 1))
    result = _run_worker(runtime_daemon, layout)
    assert result.returncode == 22, result.stdout + result.stderr
    _assert_image_identity_terminal_status(layout)
    assert "Loading qualified image" in result.stdout
    assert runtime_daemon.docker("image", "inspect", COMPOSE_REFS["frontend"]).returncode != 0
    assert "INSTALL:--mode=appliance" not in _events(layout)


def test_real_containerd_nested_index_target_cannot_pass_as_child_manifest(
    runtime_daemon: _Daemon, tmp_path: Path
):
    _clear_refs(runtime_daemon)
    layout = _synthetic_payload(tmp_path, nested_first=True)
    result = _run_worker(runtime_daemon, layout)
    assert result.returncode == 22, result.stdout + result.stderr
    _assert_image_identity_terminal_status(layout)
    observed = runtime_daemon.docker(
        "image", "inspect", "--format", "{{.Descriptor.digest}}", COMPOSE_REFS["hub"]
    )
    assert observed.returncode == 0, observed.stdout + observed.stderr
    assert observed.stdout.strip() != layout["records"]["hub"]["manifest"]
    assert runtime_daemon.docker("image", "inspect", COMPOSE_REFS["frontend"]).returncode != 0


def test_real_classic_store_fails_closed_after_load(
    classic_daemon: _Daemon, tmp_path: Path
):
    _clear_refs(classic_daemon)
    layout = _synthetic_payload(tmp_path)
    result = _run_worker(classic_daemon, layout)
    assert result.returncode == 22, result.stdout + result.stderr
    _assert_image_identity_terminal_status(layout)
    assert "containerd image store required" in result.stderr
    assert classic_daemon.docker("image", "inspect", COMPOSE_REFS["frontend"]).returncode != 0


def test_exact_qualified_payload_worker_regression(
    runtime_daemon: _Daemon, tmp_path: Path
):
    source = _factory_payload_source()
    _assert_exact_archives(source)
    _clear_refs(runtime_daemon)
    layout = _payload(tmp_path, qualified_source=source)
    result = _run_worker(runtime_daemon, layout)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _events(layout) == ["VERIFY", "INSTALL:--mode=appliance"]
    for name in IMAGE_NAMES:
        authority = EXACT_IMAGE_AUTHORITY[name]
        assert f"Loading qualified image {authority['compose_ref']}" in result.stdout
        observed = runtime_daemon.docker(
            "image", "inspect", "--format",
            "{{.Descriptor.digest}} {{.Os}}/{{.Architecture}}",
            authority["compose_ref"],
        )
        assert observed.returncode == 0, observed.stdout + observed.stderr
        expected = f"{authority['manifest']} {authority['platform']}"
        assert observed.stdout.strip() == expected
        print(
            f"FACTORY_IMAGE={name} "
            f"REF={authority['compose_ref']} "
            f"ARCHIVE_SHA256={authority['archive_sha256']} "
            f"DESCRIPTOR={authority['manifest']} "
            f"PLATFORM={authority['platform']}"
        )
    print(f"RUNTIME_ARTIFACT_PATH={source}")


def test_source_ci_does_not_imply_factory_qualification(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("CI", "true")
    monkeypatch.delenv(FACTORY_QUALIFICATION_ENV, raising=False)
    monkeypatch.delenv(FACTORY_PAYLOAD_ENV, raising=False)
    assert not _factory_qualification_requested()
    with pytest.raises(pytest.skip.Exception, match="factory qualification not requested"):
        _factory_payload_source()


def test_factory_mode_missing_payload_is_a_hard_failure(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv(FACTORY_QUALIFICATION_ENV, "1")
    monkeypatch.delenv(FACTORY_PAYLOAD_ENV, raising=False)
    assert _factory_qualification_requested()
    with pytest.raises(pytest.fail.Exception, match=f"{FACTORY_PAYLOAD_ENV} is required"):
        _factory_payload_source()


@pytest.mark.parametrize("name", IMAGE_NAMES)
def test_factory_authority_rejects_payload_manifest_override(name: str):
    values = {"IMAGES": " ".join(IMAGE_NAMES)}
    for image_name in IMAGE_NAMES:
        upper = image_name.upper()
        authority = EXACT_IMAGE_AUTHORITY[image_name]
        values.update(
            {
                f"IMAGE_{upper}_ARCHIVE": authority["archive"],
                f"IMAGE_{upper}_ARCHIVE_SHA256": authority["archive_sha256"],
                f"IMAGE_{upper}_COMPOSE_REF": authority["compose_ref"],
                f"IMAGE_{upper}_MANIFEST_DIGEST": authority["manifest"],
                f"IMAGE_{upper}_PLATFORM": authority["platform"],
            }
        )
    values[f"IMAGE_{name.upper()}_MANIFEST_DIGEST"] = "sha256:" + "9" * 64
    with pytest.raises(AssertionError, match=f"{name} payload MANIFEST_DIGEST"):
        _assert_exact_payload_metadata(values)


def test_ci_capability_failures_are_not_silent_skips(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CI", "true")
    with pytest.raises(pytest.fail.Exception, match="real Docker regression unavailable"):
        _unavailable("injected missing privileged-container capability")


def test_factory_capability_failures_are_not_silent_skips(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setenv(FACTORY_QUALIFICATION_ENV, "1")
    with pytest.raises(pytest.fail.Exception, match="real Docker regression unavailable"):
        _unavailable("injected missing factory runtime capability")
