"""D4.4.3 Guided First-Boot lifecycle: composed journeys, reboot re-entry and
the single-owner contract.

The journeys compose accepted parts instead of re-testing each alone. The real
convergence worker, driven through the D4.2 fixture of
``test_appliance_firstboot``, publishes the records. The real port-8090 stack
presents them: ``evidence.Collector``, ``status.resolve``,
``service.make_server`` and ``retry_action``'s advisory predicate. The tests
state no product rule of their own. They drive production code and read what a
browser would get.

The authority under test is APPLIANCE_FIRST_BOOT_PRESENTATION.md §7:

* the Guided First-Boot presentation is complete for the current boot when
  authoritative current-boot appliance status is READY;
* ``bootstrap-complete`` selects the later-boot path and is never readiness;
* "Open NodeGarden" is navigation only;
* the Hub's ``first_run_completed_at`` is separate, downstream state.

A reboot is modelled the way the device has one. The kernel boot id changes
and tmpfs ``/run`` is empty, which removes the volatile status and the retry
helper's cooldown. ``/var/lib/nodegarden-appliance``, the install root and
Docker's images are kept.
"""

from __future__ import annotations

import ast
import hashlib
import http.client
import importlib.util
import json
import os
import re
import shlex
import shutil
import sqlite3
import sys
import threading
import time
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

import pytest

from test_appliance_firstboot import (  # noqa: F401  fixture re-export
    BOOT_NEXT,
    SCRIPT as CONVERGE_SCRIPT,
    _boot_id,
    _clear_events,
    _committed_statuses,
    _events,
    _reboot,
    _run,
    _write_executable,
    appliance,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
APPLIANCE_DIR = REPO_ROOT / "scripts" / "appliance"
BOOTSTRAP_DIR = APPLIANCE_DIR / "bootstrap"
RECOVERY_DIR = APPLIANCE_DIR / "recovery"
SERVICE_PY = BOOTSTRAP_DIR / "service.py"
EVIDENCE_PY = BOOTSTRAP_DIR / "evidence.py"
NETWORK_PY = BOOTSTRAP_DIR / "network.py"
RETRY_ACTION_PY = BOOTSTRAP_DIR / "retry_action.py"
BRIDGE_PY = RECOVERY_DIR / "retry_bridge.py"
HELPER_PY = RECOVERY_DIR / "retry_convergence.py"
STATUS_PY = APPLIANCE_DIR / "status" / "status.py"
STATUS_LIB = APPLIANCE_DIR / "status" / "lib.sh"
HUB_SETUP_STATE_PY = REPO_ROOT / "hub" / "nodegarden" / "api" / "setup_state.py"


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # Registered before exec_module: @dataclass needs sys.modules[__module__].
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


service = _load("appliance_lifecycle_service", SERVICE_PY)
evidence = service.evidence
retry_action = service.retry_action
status = _load("appliance_lifecycle_status", STATUS_PY)
helper = _load("appliance_lifecycle_retry_helper", HELPER_PY)
network = _load("appliance_lifecycle_network", NETWORK_PY)

PAGE_HOST = "nodegarden.local:8090"
PAGE_HOST_IPV4 = "192.168.1.50:8090"


def _show(active: str, sub: str, result: str, code: int) -> str:
    return (
        f"LoadState=loaded\nActiveState={active}\nSubState={sub}\n"
        f"Result={result}\nExecMainStatus={code}\n"
    )


# What `systemctl show` says about nodegarden-appliance-converge.service.
UNIT_IDLE = _show("inactive", "dead", "success", 0)  # not started, or oneshot done
UNIT_RUNNING = _show("activating", "start", "success", 0)
UNIT_AUTO_RESTART = _show("activating", "auto-restart", "exit-code", 1)  # RestartSec pending


@dataclass(frozen=True)
class View:
    """One browser load of ``/`` plus the ``/api/status`` beside it."""

    key: str
    verdict: str
    body: str
    api: dict[str, Any]

    @property
    def open_url(self) -> str | None:
        found = re.search(r'<a class="open" href="([^"]*)">Open NodeGarden</a>', self.verdict)
        return found.group(1) if found else None

    @property
    def retry(self) -> bool:
        return 'id="ng-retry"' in self.verdict

    @property
    def markup(self) -> str:
        """The server-rendered page without its two inline scripts."""
        return re.sub(r"<script>.*?</script>", "", self.body, flags=re.S)


class _NoNetwork:
    def collect(self) -> None:
        return None


class Page:
    """The real 8090 stack over one evidence tree and a fake ``systemctl``."""

    def __init__(
        self, root: Path, *, volatile: Path, persistent: Path, rootfs_marker: Path,
        boot_id: Path, network_reader=None,
    ) -> None:
        root.mkdir(parents=True)
        self.volatile = volatile
        self.persistent = persistent
        self.show = root / "show.out"
        systemctl = root / "systemctl"
        systemctl.write_text(f"#!/bin/sh\ncat {shlex.quote(str(self.show))}\n")
        systemctl.chmod(0o755)
        self.unit(UNIT_IDLE)
        collector = evidence.Collector(evidence.Sources(
            status_module=STATUS_PY,
            volatile_status=volatile,
            persistent_status=persistent,
            rootfs_marker=rootfs_marker,
            boot_id=boot_id,
            systemctl=systemctl,
        ))
        self.server = service.make_server(
            collector, host="127.0.0.1", port=0,
            network_reader=network_reader if network_reader is not None else _NoNetwork()
        )
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def unit(self, show: str) -> None:
        self.show.write_text(show)

    def request(self, method: str, path: str, host: str = PAGE_HOST) -> tuple[int, str]:
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", host)
            conn.endheaders()
            response = conn.getresponse()
            return response.status, response.read().decode()
        finally:
            conn.close()

    def view(self, host: str = PAGE_HOST) -> View:
        code, body = self.request("GET", "/", host)
        assert code == 200
        code, raw = self.request("GET", "/api/status", host)
        assert code == 200
        verdict = re.search(
            r'<section class="verdict" id="ng-verdict" data-state="([a-z_]+)".*?</section>',
            body, re.S,
        )
        assert verdict, body
        return View(verdict.group(1), verdict.group(0), body, json.loads(raw))

    def replay(self, snapshot: Path, unit: str, host: str = PAGE_HOST) -> View:
        """Show the page as it was when ``snapshot`` was the published state."""
        shutil.copyfile(snapshot / "volatile", self.volatile)
        if (snapshot / "persistent").exists():
            shutil.copyfile(snapshot / "persistent", self.persistent)
        else:
            self.persistent.unlink(missing_ok=True)
        self.unit(unit)
        return self.view(host)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def live(appliance: dict):
    """The page over the worker's own /run, /var and boot id."""
    root = appliance["state"].parent
    page = Page(
        root / "page-live",
        volatile=appliance["volatile_state"] / "status",
        persistent=appliance["state"] / "status",
        rootfs_marker=appliance["state"] / "rootfs-growth-failure",
        boot_id=Path(appliance["env"]["NG_STATUS_BOOT_ID_PATH"]),
    )
    yield page
    page.close()


# Wraps the fixture's status library once more. Each successful publication by
# the real worker is copied aside, so every intermediate state can be replayed
# through the page afterwards. Nothing about the record is changed.
_JOURNEY_LIB = """\
source @FIXTURE_LIB@
eval "$(declare -f ng_status_publish | sed '1s/ng_status_publish/ng_status_publish_fixture/')"
ng_status_publish() {
  local rc=0 n
  ng_status_publish_fixture "$@" || rc=$?
  [ "$rc" -eq 0 ] || return "$rc"
  n=$(( $(cat "$JOURNEY_DIR/count" 2>/dev/null || printf 0) + 1 ))
  printf '%s\\n' "$n" > "$JOURNEY_DIR/count"
  mkdir -p "$JOURNEY_DIR/$n"
  cp -- "$1" "$JOURNEY_DIR/$n/volatile"
  if [ -f "$2" ]; then cp -- "$2" "$JOURNEY_DIR/$n/persistent"; fi
}
"""


class Journey:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def snapshots(self) -> list[Path]:
        found = [p for p in self.directory.iterdir() if p.is_dir()]
        return sorted(found, key=lambda p: int(p.name))

    def reset(self) -> None:
        shutil.rmtree(self.directory)
        self.directory.mkdir()


@pytest.fixture
def journey(appliance: dict) -> Journey:
    directory = appliance["state"].parent / "journey"
    directory.mkdir()
    wrapper = appliance["runtime"] / "status-lib-journey.sh"
    wrapper.write_text(_JOURNEY_LIB.replace(
        "@FIXTURE_LIB@", shlex.quote(appliance["env"]["NODEGARDEN_APPLIANCE_STATUS_LIB"])
    ))
    appliance["env"]["NODEGARDEN_APPLIANCE_STATUS_LIB"] = str(wrapper)
    appliance["env"]["JOURNEY_DIR"] = str(directory)
    return Journey(directory)


@pytest.fixture
def replay(appliance: dict):
    """A second page whose evidence is a snapshot of the worker's records."""
    root = appliance["state"].parent / "page-replay"
    page = Page(
        root,
        volatile=root / "run-status",
        persistent=root / "var-status",
        rootfs_marker=root / "rootfs-growth-failure",
        boot_id=Path(appliance["env"]["NG_STATUS_BOOT_ID_PATH"]),
    )
    yield page
    page.close()


def _hang_payload_verification(appliance: dict) -> None:
    """Let a test park the worker in `preparing`, inside payload verification."""
    _write_executable(
        appliance["runtime"] / "verify-payload.sh",
        """#!/usr/bin/env bash
printf 'VERIFY\\n' >> "$EVENT_LOG"
if [ "${VERIFY_HANG:-0}" -eq 1 ]; then while :; do sleep 1; done; fi
[ "${VERIFY_FAIL:-0}" -eq 0 ] || exit "${VERIFY_FAIL_RC:-7}"
""",
    )


def _await(condition, what: str, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= deadline:
            pytest.fail(f"timed out waiting for {what}")
        time.sleep(0.02)


def _current_state(appliance: dict) -> str | None:
    try:
        text = (appliance["volatile_state"] / "status").read_text()
    except FileNotFoundError:
        return None
    return dict(line.split("=", 1) for line in text.splitlines()).get("STATE")


def _tree_digest(*roots: Path) -> str:
    digest = hashlib.sha256()
    for root in roots:
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            digest.update(str(path).encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def _assert_nothing_from_this_boot_yet(page: Page, earlier_boot: str) -> View:
    """After a reboot and before convergence publishes: only Checking."""
    page.unit(UNIT_IDLE)
    view = page.view()
    assert view.key == service.PRESENTATION_UNAVAILABLE
    assert view.api["state"] == "unknown"
    assert view.api["resolved_from"] == "none"
    assert view.api["boot_id"] == BOOT_NEXT
    history = view.api["appliance"]["history"]
    assert history is None or history["boot_id"] == earlier_boot
    assert view.open_url is None
    assert not view.retry
    return view


def _assert_ready(page: Page, boot: str) -> View:
    page.unit(UNIT_IDLE)
    view = page.view()
    assert view.key == service.PRESENTATION_READY
    assert (view.api["state"], view.api["resolved_from"]) == ("ready", "status_record")
    assert (view.api["appliance"]["origin"], view.api["boot_id"]) == ("volatile", boot)
    assert view.open_url == "http://nodegarden.local/"
    assert not view.retry
    return view


# ── Journeys ───────────────────────────────────────────────────


def test_j1_happy_path_checking_preparing_starting_ready_then_open_nodegarden(
    appliance, journey, live, replay,
):
    boot = _boot_id(appliance)
    checking = live.view()
    assert checking.key == service.PRESENTATION_UNAVAILABLE
    assert checking.api["state"] == "unknown"
    assert checking.open_url is None

    assert _run(appliance).returncode == 0
    steps = [replay.replay(snapshot, UNIT_RUNNING) for snapshot in journey.snapshots()]
    assert [(v.key, v.api["state"]) for v in steps] == [
        (service.PRESENTATION_CONVERGING, "preparing"),
        (service.PRESENTATION_STARTING, "starting"),
        (service.PRESENTATION_READY, "ready"),
    ]
    # Navigation is offered at READY and nowhere before it.
    assert [v.open_url for v in steps[:-1]] == [None, None]
    assert not any(v.retry for v in steps)

    ready = _assert_ready(live, boot)
    assert "Your hub finished starting up at" in ready.verdict
    assert "not a live health check" in ready.verdict
    assert live.view(PAGE_HOST_IPV4).open_url == "http://192.168.1.50/"


def test_open_nodegarden_is_navigation_only(appliance, live):
    assert _run(appliance).returncode == 0
    ready = _assert_ready(live, _boot_id(appliance))
    # A plain link to the normal UI on port 80: no form, no bridge, no 8090.
    assert "<form" not in ready.body
    assert ready.open_url == "http://nodegarden.local/"
    roots = (appliance["state"], appliance["volatile_state"].parent, appliance["install"])
    before = _tree_digest(*roots)
    for method, path in (("GET", "/"), ("HEAD", "/"), ("GET", "/api/status"), ("GET", "/")):
        assert live.request(method, path)[0] == 200
    assert _tree_digest(*roots) == before
    again = _assert_ready(live, _boot_id(appliance)).api
    assert {k: v for k, v in again.items() if k != "observed_utc"} == {
        k: v for k, v in ready.api.items() if k != "observed_utc"
    }


def test_j2_retry_path_try_again_trying_again_then_ready(appliance, journey, live, replay):
    boot = _boot_id(appliance)
    appliance["env"]["DOCKER_UNAVAILABLE"] = "1"
    assert _run(appliance).returncode == 1
    snapshots = journey.snapshots()
    assert [replay.replay(s, UNIT_RUNNING).key for s in snapshots] == [
        service.PRESENTATION_CONVERGING, service.PRESENTATION_RETRYABLE,
    ]
    failed = snapshots[-1]

    # Try again is shown exactly when the helper's own predicates allow it:
    # only while systemd holds the automatic retry, and only on <host>:8090.
    offered = {}
    for name, unit in (("running", UNIT_RUNNING), ("auto_restart", UNIT_AUTO_RESTART)):
        view = replay.replay(failed, unit)
        assert view.key == service.PRESENTATION_RETRYABLE
        assert view.retry == retry_action.eligible(view.api)
        offered[name] = view.retry
    assert offered == {"running": False, "auto_restart": True}
    assert not replay.replay(failed, UNIT_AUTO_RESTART, host="nodegarden.local").retry

    # "Trying again…" is browser-local. The server never renders it and has no
    # state for it; it exists only as a literal in the hash-pinned retry script.
    offer = replay.replay(failed, UNIT_AUTO_RESTART)
    assert retry_action.ACCEPTED_TEXT not in offer.markup
    assert retry_action.NOTE in offer.body
    assert "'Trying again\\u2026'" in retry_action.SCRIPT

    # The helper accepted the request and systemd started convergence, but the
    # worker has not published yet: authority is still the failure.
    accepted = replay.replay(failed, UNIT_RUNNING)
    assert (accepted.key, accepted.api["state"]) == (service.PRESENTATION_RETRYABLE, "failed")
    assert not accepted.retry

    journey.reset()
    appliance["env"]["DOCKER_UNAVAILABLE"] = "0"
    assert _run(appliance).returncode == 0
    assert [replay.replay(s, UNIT_RUNNING).key for s in journey.snapshots()] == [
        service.PRESENTATION_CONVERGING, service.PRESENTATION_STARTING,
        service.PRESENTATION_READY,
    ]
    _assert_ready(live, boot)


def test_there_is_no_recovering_state_anywhere_in_the_vocabulary():
    assert not any("recover" in state for state in status.STATES)
    assert not any("recover" in key for key in service.PRESENTATION_LABELS)
    assert retry_action.ACCEPTED_TEXT == "Trying again…"


# ── Reboot / re-entry matrix ───────────────────────────────────


def test_r1_fresh_boot(appliance, live):
    # A factory card: no marker, no persistent history, nothing in /run.
    assert not appliance["state"].exists()
    assert not appliance["volatile_state"].exists()
    view = live.view()
    assert view.key == service.PRESENTATION_UNAVAILABLE
    assert view.api["appliance"]["history"] is None
    assert _run(appliance).returncode == 0
    assert _committed_statuses(appliance) == [
        "STATUS:preparing:", "STATUS:starting:", "STATUS:ready:",
    ]
    assert len([e for e in _events(appliance) if e.startswith("INSTALL:")]) == 1
    _assert_ready(live, _boot_id(appliance))


def test_r2_reboot_while_preparing(appliance, live):
    first_boot = _boot_id(appliance)
    _hang_payload_verification(appliance)
    appliance["env"]["VERIFY_HANG"] = "1"
    tree = appliance["spawn"]()
    _await(lambda: _current_state(appliance) == "preparing", "preparing")
    live.unit(UNIT_RUNNING)
    assert live.view().key == service.PRESENTATION_CONVERGING

    tree.stop()
    _reboot(appliance)
    _assert_nothing_from_this_boot_yet(live, first_boot)

    appliance["env"]["VERIFY_HANG"] = "0"
    _clear_events(appliance)
    assert _run(appliance).returncode == 0
    # No marker was committed, so the new boot starts over on the fresh path.
    assert _committed_statuses(appliance)[0] == "STATUS:preparing:"
    assert len([e for e in _events(appliance) if e.startswith("INSTALL:")]) == 1
    _assert_ready(live, BOOT_NEXT)


def test_r3_reboot_from_retryable_failed(appliance, live):
    first_boot = _boot_id(appliance)
    appliance["env"]["DOCKER_UNAVAILABLE"] = "1"
    assert _run(appliance).returncode == 1
    live.unit(UNIT_AUTO_RESTART)
    before = live.view()
    assert (before.key, before.retry) == (service.PRESENTATION_RETRYABLE, True)

    _reboot(appliance)
    _assert_nothing_from_this_boot_yet(live, first_boot)

    appliance["env"]["DOCKER_UNAVAILABLE"] = "0"
    _clear_events(appliance)
    assert _run(appliance).returncode == 0
    assert _committed_statuses(appliance)[0] == "STATUS:preparing:"
    _assert_ready(live, BOOT_NEXT)


def test_r4_reboot_immediately_after_an_accepted_retry(appliance, live):
    first_boot = _boot_id(appliance)
    appliance["env"]["DOCKER_UNAVAILABLE"] = "1"
    assert _run(appliance).returncode == 1
    live.unit(UNIT_AUTO_RESTART)
    assert live.view().retry

    # The helper reserves its per-boot cooldown in its own /run directory, and
    # systemd starts convergence, which gets as far as `preparing`.
    cooldown_dir = appliance["volatile_state"].parent / "nodegarden-appliance-recovery"
    cooldown_dir.mkdir(mode=0o700)
    dir_fd = os.open(cooldown_dir, os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert helper.reserve(dir_fd, first_boot, 5 * 10**9)
    finally:
        os.close(dir_fd)
    reservation = (cooldown_dir / helper.STATE_NAME).read_text()
    _hang_payload_verification(appliance)
    appliance["env"].update(DOCKER_UNAVAILABLE="0", VERIFY_HANG="1")
    tree = appliance["spawn"]()
    _await(lambda: _current_state(appliance) == "preparing", "the retry's preparing")
    live.unit(UNIT_RUNNING)
    assert live.view().key == service.PRESENTATION_CONVERGING

    tree.stop()
    _reboot(appliance)
    assert not cooldown_dir.exists()
    _assert_nothing_from_this_boot_yet(live, first_boot)
    # The cooldown is per boot. Had the reservation survived, it still could
    # not limit the new boot; within its own boot it would.
    old = helper.parse_cooldown(reservation, status)
    assert helper.cooldown_decision(old, BOOT_NEXT, 6 * 10**9) == helper.Decision(
        True, "ratelimit:stale_boot"
    )
    assert helper.cooldown_decision(old, first_boot, 6 * 10**9) == helper.Decision(
        False, helper.CODE_COOLDOWN_ACTIVE
    )

    appliance["env"]["VERIFY_HANG"] = "0"
    assert _run(appliance).returncode == 0
    _assert_ready(live, BOOT_NEXT)


@pytest.mark.parametrize("moment", ["installer_running", "health_gate_after_marker"])
def test_r5_reboot_during_convergence(appliance, live, moment):
    first_boot = _boot_id(appliance)
    marker = appliance["state"] / "bootstrap-complete"
    if moment == "installer_running":
        appliance["env"]["INSTALL_BEHAVIOUR"] = "wait"
        tree = appliance["spawn"]()
        _await(lambda: any(e.startswith("INSTALL:") for e in _events(appliance)), "installer")
        assert not marker.exists()
    else:
        appliance["env"].update(
            HEALTH_UI_OK="0", NODEGARDEN_APPLIANCE_HEALTH_TIMEOUT="30",
            NODEGARDEN_APPLIANCE_HEALTH_INTERVAL="1",
        )
        tree = appliance["spawn"]()
        _await(marker.is_file, "the completion marker")
    assert _current_state(appliance) == "starting"
    live.unit(UNIT_RUNNING)
    assert live.view().key == service.PRESENTATION_STARTING

    tree.stop()
    _reboot(appliance)
    _assert_nothing_from_this_boot_yet(live, first_boot)

    _clear_events(appliance)
    appliance["env"].update(
        INSTALL_BEHAVIOUR="success", HEALTH_UI_OK="1", NODEGARDEN_APPLIANCE_HEALTH_TIMEOUT="2",
    )
    assert _run(appliance).returncode == 0
    installs = [e for e in _events(appliance) if e.startswith("INSTALL:")]
    if moment == "installer_running":
        # Interrupted before the marker: the fresh path, installer again.
        assert _committed_statuses(appliance)[0] == "STATUS:preparing:"
        assert len(installs) == 1
    else:
        # The marker selects the later-boot path; it did not make boot A ready.
        assert _committed_statuses(appliance) == ["STATUS:starting:", "STATUS:ready:"]
        assert installs == []
    _assert_ready(live, BOOT_NEXT)


def test_r6_reboot_after_ready_before_open_nodegarden(appliance, live):
    first_boot = _boot_id(appliance)
    assert _run(appliance).returncode == 0
    _assert_ready(live, first_boot)
    assert (appliance["state"] / "bootstrap-complete").is_file()

    _reboot(appliance)
    view = _assert_nothing_from_this_boot_yet(live, first_boot)
    # Neither the earlier READY nor the persistent installer marker is READY now.
    assert view.api["appliance"]["history"]["state"] == "ready"

    _clear_events(appliance)
    assert _run(appliance).returncode == 0
    assert _committed_statuses(appliance) == ["STATUS:starting:", "STATUS:ready:"]
    _assert_ready(live, BOOT_NEXT)


def test_r7_reboot_after_entering_the_hub(appliance, live):
    first_boot = _boot_id(appliance)
    assert _run(appliance).returncode == 0
    _assert_ready(live, first_boot)

    # The user followed Open NodeGarden and finished Hub onboarding ("Start
    # setup"). That state is the Hub's own, in the Hub's database.
    database = appliance["install"] / "data" / "sqlite" / "nodegarden.db"
    database.parent.mkdir(parents=True)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE hub_settings (setting_key TEXT PRIMARY KEY, value_json TEXT, "
            "description TEXT, created_at TEXT, updated_at TEXT)"
        )
        conn.execute(
            "INSERT INTO hub_settings VALUES ('first_run_completed_at', ?, '', '', '')",
            (json.dumps("2026-09-28T10:00:00Z"),),
        )
    conn.close()
    hub_state = database.read_bytes()

    _reboot(appliance)
    # A completed Hub onboarding does not establish appliance READY.
    _assert_nothing_from_this_boot_yet(live, first_boot)

    _clear_events(appliance)
    assert _run(appliance).returncode == 0
    assert _committed_statuses(appliance) == ["STATUS:starting:", "STATUS:ready:"]
    _assert_ready(live, BOOT_NEXT)
    # Neither convergence nor the page touched the Hub's state.
    assert database.read_bytes() == hub_state


# ── Single owner ───────────────────────────────────────────────
#
# Explicit assertions over the known D4.4 files. Python is read through its
# AST, so docstrings and comments never count; the worker has its comments
# stripped.

PRESENTATION_AND_RETRY = (EVIDENCE_PY, NETWORK_PY, SERVICE_PY, RETRY_ACTION_PY, BRIDGE_PY, HELPER_PY)


def _code_strings(path: Path) -> list[str]:
    tree = ast.parse(path.read_text())
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                docstrings.add(id(body[0].value))
    return [
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        and id(node) not in docstrings
    ]


def _imports(path: Path) -> set[str]:
    names = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    return names


def _shell_code(path: Path) -> str:
    return "\n".join(
        line for line in path.read_text().splitlines() if not line.lstrip().startswith("#")
    )


def _worker_function(name: str) -> list[str]:
    found = re.search(rf"^{name}\(\) \{{\n(.*?)^\}}", _shell_code(CONVERGE_SCRIPT), re.M | re.S)
    assert found, name
    return [line.strip() for line in found.group(1).splitlines() if line.strip()]


def test_convergence_worker_is_the_only_publisher_of_appliance_status():
    code = _shell_code(CONVERGE_SCRIPT)
    assert code.count("ng_status_publish ") == 1
    assert 'ng_status_publish "$STATUS_VOLATILE_PATH" "$STATUS_PERSISTENT_PATH"' in code
    assert '"SOURCE=converge"' in code
    for path in PRESENTATION_AND_RETRY:
        strings = _code_strings(path)
        assert not any("ng_status_publish" in s or "lib.sh" in s for s in strings), path
        assert not any(
            s in (status.VOLATILE_PATH, status.PERSISTENT_PATH) for s in strings
        ), path


def test_bootstrap_complete_belongs_to_convergence_and_is_not_readiness():
    code = _shell_code(CONVERGE_SCRIPT)
    assert 'COMPLETE_MARKER="${STATE_DIR}/bootstrap-complete"' in code
    # Read in one function and written, by atomic rename, in one other.
    uses = [line.strip() for line in code.splitlines() if '"$COMPLETE_MARKER"' in line]
    reader = _worker_function("load_completion_marker")
    writer = _worker_function("write_completion_marker")
    assert uses == [line for line in reader + writer if '"$COMPLETE_MARKER"' in line]
    assert [line for line in writer if '"$COMPLETE_MARKER"' in line] == [
        'mv "$tmp" "$COMPLETE_MARKER"'
    ]

    main = _worker_function("main")
    later = main.index("if load_completion_marker; then")
    # Just the later-boot block: it ends where the fresh path begins.
    fresh_start = main.index(
        'publish_transient_or_restart preparing "" true none fresh_preparation'
    )
    assert later < fresh_start
    tail = main[later:fresh_start]
    # Later-boot path: the marker selects it; health, not the marker, precedes
    # ready. D4.5.1b inserted a LAN gate and made the health/ready step a loop,
    # so the ordering is asserted as relationships rather than one exact slice
    # — the invariant is the sequence, not the line count.
    assert tail[1] == (
        'publish_transient_or_restart starting "" true none later_convergence_and_health_verification'
    )
    order = [
        "wait_for_lan_candidate",          # no LAN, no convergence
        "converge_installed_stack",
        "clear_rootfs_growth_failure",
        "finish_runtime_health_or_fail",   # health before any ready
        "if current_lan_available; then",  # and LAN again, immediately before it
        'finalize_nominal 0 ready "" false none ready_after_runtime_health',
    ]
    positions = [tail.index(step) for step in order]
    assert positions == sorted(positions), list(zip(order, positions))
    # The marker never reaches `ready` on its own: nothing publishes ready on
    # this path except the line that follows both gates.
    assert [line for line in tail if line.startswith("finalize_nominal 0 ready")] == [order[-1]]
    # Fresh path: the marker is written before, and independently of, the health gate.
    fresh = main.index("write_completion_marker")
    assert main[fresh:fresh + 3] == [
        "write_completion_marker",
        "finish_runtime_health_or_fail",
        'finalize_nominal 0 ready "" false none ready_after_runtime_health',
    ]


def test_presentation_and_retry_path_never_read_bootstrap_complete():
    for path in PRESENTATION_AND_RETRY:
        assert not any("bootstrap-complete" in s for s in _code_strings(path)), path
    # Every evidence input is a named source. None is the installer marker.
    assert {f.name for f in fields(evidence.Sources)} == {
        "status_module", "volatile_status", "persistent_status", "rootfs_marker",
        "boot_id", "systemctl", "systemctl_timeout",
    }
    assert {f.name for f in fields(helper.Sources)} == {
        "status_module", "volatile_status", "boot_id", "systemctl",
        "systemctl_timeout", "runtime_dir",
    }
    # The bridge cannot read a file at all: no os, pathlib or sqlite3, no open().
    assert not {"os", "pathlib", "sqlite3", "shutil"} & _imports(BRIDGE_PY)
    assert not any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open"
        for node in ast.walk(ast.parse(BRIDGE_PY.read_text()))
    )


HUB_FIRST_RUN_TERMS = ("first_run_completed_at", "hub_settings", "setup-state", "nodegarden.db")


def test_presentation_and_bridge_never_touch_hub_first_run_state():
    for path in PRESENTATION_AND_RETRY:
        assert "sqlite3" not in _imports(path), path
        strings = _code_strings(path)
        assert not any(term in s for s in strings for term in HUB_FIRST_RUN_TERMS), path


def test_hub_first_run_state_does_not_establish_appliance_ready():
    for text in (_shell_code(CONVERGE_SCRIPT), _shell_code(STATUS_LIB), STATUS_PY.read_text()):
        assert not any(term in text for term in HUB_FIRST_RUN_TERMS)
    # The Hub's own first-run owner knows nothing of appliance status.
    assert "first_run_completed_at" in _code_strings(HUB_SETUP_STATE_PY)
    assert not any("nodegarden-appliance" in s for s in _code_strings(HUB_SETUP_STATE_PY))


def test_browser_local_retry_copy_never_manufactures_appliance_state():
    script = retry_action.SCRIPT
    # The verdict region is only ever read; the page re-reads authority instead.
    assert "setAttribute('data-state'" not in script
    assert "innerHTML" not in script
    assert "getAttribute('data-state')" in script
    assert "note.textContent=text" in script
    assert "new CustomEvent('ng-refresh')" in script


# ── D4.5.1b — the waiting-for-network page becomes reachable ───
# The presentation for a current-boot network wait has existed and been
# tested since D4.4.1, but nothing ever produced the record on a later boot:
# install.sh writes it and install.sh does not run on that path, so the
# persisted record named the first boot forever and the reader refused it as
# stale. This drives the real worker with no LAN and reads what a browser
# would actually get.


def test_d451b_later_boot_without_lan_shows_waiting_for_a_network_connection(appliance):
    from test_appliance_firstboot import (
        NO_LAN, _await_status, _clear_events, _run, _set_lan,
    )

    assert _run(appliance).returncode == 0
    _reboot(appliance)
    _clear_events(appliance)
    _set_lan(appliance, NO_LAN)

    root = appliance["state"].parent
    page = Page(
        root / "page-network",
        volatile=appliance["volatile_state"] / "status",
        persistent=appliance["state"] / "status",
        rootfs_marker=appliance["state"] / "rootfs-growth-failure",
        boot_id=Path(appliance["env"]["NG_STATUS_BOOT_ID_PATH"]),
        network_reader=network.Reader(network.Sources(
            observation=str(appliance["install"] / ".appliance-network"),
            boot_id=str(appliance["env"]["NG_STATUS_BOOT_ID_PATH"]),
        )),
    )

    appliance["spawn"]()
    try:
        _await_status(appliance, "waiting")
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            view = page.view()
            if "Waiting for a connection" in view.verdict:
                break
            time.sleep(0.1)
        else:
            raise AssertionError(
                "the page never showed the network wait\n" + page.view().body[:2000]
            )
        assert view.key == service.PRESENTATION_CONVERGING
        # Never readiness, and never the ambiguity copy.
        assert view.open_url is None
        assert "more than one network" not in view.body
    finally:
        appliance["owned"].release_all()
        page.close()
