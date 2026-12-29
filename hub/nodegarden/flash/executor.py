"""The hub-direct flash worker.

Owns one flash from staged bytes to terminal state: spawn the runner, follow
its event stream, and guarantee that the port is free and the staging
directory is gone when it ends — whatever ends it.

ORPHAN PREVENTION
-----------------
`proc.wait(timeout=...)` raises when the timeout expires and *leaves the
process running*. An esptool left behind that way keeps the USB port open, so
the port lock would be released while the device was still claimed and the
next flash would fail for reasons nobody could see. Every timeout path here
therefore terminates, waits briefly, kills, and reaps, before anything is
allowed to conclude.

TESTABILITY
-----------
The runner is a command, not an import. Tests point `runner_command` at a
script that prints a scripted event stream — the same protocol, no serial port
and no esptool — which is how the worker's real behaviour (progress, stage
transitions, classification, cleanup, locking) is covered rather than its
source text.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading

from .errors import (
    ARTIFACT_INTEGRITY_FAILED,
    CHIP_MISMATCH,
    FLASH_TOOL_UNAVAILABLE,
    INTERNAL_ERROR,
    TARGET_IDENTITY_FAILED,
    classify_failure,
    failure,
)
from .progress import (
    STAGE_PREPARING,
    classify_line,
)
from .session import FlashSession, FlashSessionStore

log = logging.getLogger(__name__)

# Whole-job ceiling. A full erase plus ~1 MB write over USB is well under a
# minute in practice; ten times that is a wedged tool, not a slow one.
DEFAULT_TIMEOUT_SECONDS = 600

# After SIGTERM, how long a well-behaved esptool gets to close the port.
TERMINATE_GRACE_SECONDS = 5

# After SIGKILL, how long to reap before giving up on the wait.
KILL_GRACE_SECONDS = 5

# The runner, as a command. Overridable per call for tests.
DEFAULT_RUNNER_COMMAND = (sys.executable, "-m", "nodegarden.flash.esptool_runner")

# Codes the runner may name directly; anything else is classified from stage
# plus diagnostics on this side.
_RUNNER_CODES = {
    "flash_tool_unavailable": FLASH_TOOL_UNAVAILABLE,
    "chip_mismatch": CHIP_MISMATCH,
    TARGET_IDENTITY_FAILED: TARGET_IDENTITY_FAILED,
    "artifact_integrity_failed": ARTIFACT_INTEGRITY_FAILED,
}


def node_id_from_mac(mac: str | None) -> str | None:
    """The node id an ESP32 with this MAC will announce itself as.

    Delegates to the canonical derivation so the flash page and the node that
    later appears cannot disagree about who was just flashed.
    """
    from .node_identity import derive_node_id
    return derive_node_id(mac)


class FlashWorker:
    """Runs one session's flash to a terminal state."""

    def __init__(
        self,
        session: FlashSession,
        plan,
        store: FlashSessionStore,
        *,
        runner_command: tuple[str, ...] | list[str] = DEFAULT_RUNNER_COMMAND,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        on_complete=None,
        on_reinstall_erase=None,
    ):
        self._session = session
        self._plan = plan
        self._store = store
        self._runner = list(runner_command)
        self._timeout = timeout_seconds
        self._on_complete = on_complete
        self._on_reinstall_erase = on_reinstall_erase
        self._proc: subprocess.Popen | None = None

    # -- entry points ------------------------------------------

    def start(self) -> threading.Thread:
        thread = threading.Thread(
            target=self.run, name=f"flash-{self._session.session_id}",
            daemon=True)
        thread.start()
        return thread

    def run(self) -> None:
        session = self._session
        workdir = None
        try:
            # The provisioning image carries live credentials, so the staging
            # directory is 0700 and lives no longer than the flash.
            workdir = tempfile.mkdtemp(prefix="ng-flash-")
            job_path = self._stage(workdir)
            self._execute(job_path)
        except Exception as exc:  # noqa: BLE001 — nothing may escape a worker
            log.exception("Flash session %s failed unexpectedly",
                          session.session_id)
            session.append_log(f"{type(exc).__name__}: {exc}")
            session.finish_failed(failure(INTERNAL_ERROR))
        finally:
            self._reap()
            if workdir:
                shutil.rmtree(workdir, ignore_errors=True)
            # Always, on every path: the cable is free again.
            self._store.release(session.session_id)
            if self._on_complete is not None:
                try:
                    self._on_complete(session)
                except Exception:  # noqa: BLE001
                    log.exception("Flash completion hook failed for %s",
                                  session.session_id)

    # -- staging -----------------------------------------------

    def _stage(self, workdir: str) -> str:
        """Write every plan step to disk and describe the job for the runner."""
        session = self._session
        session.set_stage(STAGE_PREPARING)

        steps = []
        for step in sorted(self._plan.steps, key=lambda s: s.offset):
            data = step.read()  # a bundle artifact is verified as it is read
            staged = os.path.join(workdir, step.filename)
            with open(staged, "wb") as handle:
                handle.write(data)
            steps.append({
                "role": step.role,
                "offset": step.offset,
                # The plan's length and the digest of the bytes staged (the
                # provisioning image's never leaves this 0700 directory):
                # the runner holds the staged file against both before it
                # erases, and writes the bytes it checked (R4c F1).
                "size": step.size,
                "sha256": hashlib.sha256(data).hexdigest(),
                "path": staged,
            })

        session.total_bytes = sum(s["size"] for s in steps)

        job = {
            "port": session.port,
            "expect_chip": self._plan.chip,
            "intent": session.intent,
            "expect_node_id": session.node_id,
            "flash_mode": self._plan.flash_mode,
            "flash_freq": self._plan.flash_freq,
            "flash_size": self._plan.flash_size,
            "erase_before_write": bool(self._plan.erase_before_write),
            "steps": steps,
        }
        job_path = os.path.join(workdir, "job.json")
        with open(job_path, "w", encoding="utf-8") as handle:
            json.dump(job, handle)
        return job_path

    # -- execution ---------------------------------------------

    def _execute(self, job_path: str) -> None:
        session = self._session
        try:
            self._proc = subprocess.Popen(
                self._runner + [job_path],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        except OSError as exc:
            session.append_log(f"could not start the flashing tool: {exc}")
            session.finish_failed(failure(FLASH_TOOL_UNAVAILABLE))
            return

        # A watchdog rather than proc.wait(timeout=): wait() would raise and
        # leave the process alive, still holding the port.
        timed_out = threading.Event()
        timer = threading.Timer(self._timeout, self._on_timeout, args=(timed_out,))
        timer.daemon = True
        timer.start()

        result: dict | None = None
        try:
            assert self._proc.stdout is not None
            for line in self._proc.stdout:
                event = self._parse_event(line)
                if event is None:
                    continue
                if event.get("event") == "result":
                    result = event
                    continue
                self._apply(event)
        finally:
            timer.cancel()

        stderr_text = ""
        if self._proc.stderr is not None:
            try:
                stderr_text = self._proc.stderr.read() or ""
            except (OSError, ValueError):
                stderr_text = ""
        for line in stderr_text.splitlines():
            session.append_log(line)

        returncode = self._reap()
        self._conclude(result, returncode, stderr_text, timed_out.is_set())

    def _parse_event(self, line: str) -> dict | None:
        text = (line or "").strip()
        if not text:
            return None
        try:
            event = json.loads(text)
        except json.JSONDecodeError:
            # Anything the runner did not frame is still diagnostics worth
            # keeping, and may still name a stage.
            self._session.append_log(text)
            stage = classify_line(text)
            if stage:
                self._session.set_stage(stage)
            return None
        return event if isinstance(event, dict) else None

    def _apply(self, event: dict) -> None:
        session = self._session
        kind = event.get("event")

        if kind == "stage":
            stage = event.get("stage")
            if isinstance(stage, str):
                session.set_stage(stage)
        elif kind == "progress":
            session.set_progress(
                int(event.get("written_bytes") or 0),
                int(event.get("total_bytes") or 0) or None,
            )
        elif kind == "erased":
            session.erase_completed = True
            if self._on_reinstall_erase is not None and session.verified_reinstall:
                self._on_reinstall_erase(session.node_id)
        elif kind == "chip":
            chip = event.get("chip")
            mac = event.get("mac")
            if isinstance(chip, str):
                session.chip = chip
            if isinstance(mac, str):
                session.mac = mac
                session.detected_node_id = node_id_from_mac(mac)
        elif kind == "log":
            text = event.get("text")
            if isinstance(text, str):
                session.append_log(text)

    def _conclude(
        self, result: dict | None, returncode: int | None,
        stderr_text: str, timed_out: bool,
    ) -> None:
        session = self._session

        if result is not None and result.get("erase_completed"):
            session.erase_completed = True

        # The runner's own account of the failure belongs in Technical
        # details. It is never the primary copy — classify_failure decides
        # that — but withholding it entirely would leave a bug report with
        # nothing in it.
        runner_error = (result or {}).get("error")
        if runner_error:
            session.append_log(str(runner_error))

        if timed_out:
            session.finish_failed(classify_failure(
                session.stage, "", erase_completed=session.erase_completed,
                timed_out=True))
            return

        if result is not None and result.get("ok"):
            if session.intent == "reinstall" and not session.verified_reinstall:
                session.finish_failed(failure(
                    TARGET_IDENTITY_FAILED, node_needs_reflash=session.erase_completed))
                return
            session.finish_ok()
            return

        # Everything the failure could have been described by, in one string.
        diagnostics = "\n".join(filter(None, [
            (result or {}).get("error") or "",
            stderr_text,
            "\n".join(session.technical_log()[-20:]),
        ]))

        named = _RUNNER_CODES.get((result or {}).get("code") or "")
        if named is not None:
            session.finish_failed(failure(
                named, node_needs_reflash=session.erase_completed))
            return

        if result is None and returncode in (None, 0):
            # The runner exited cleanly without ever saying how it went. That
            # is not a success — a flash is only successful when something
            # says so.
            session.append_log(
                "the flashing tool exited without reporting a result")
            session.finish_failed(failure(
                INTERNAL_ERROR, node_needs_reflash=session.erase_completed))
            return

        stage = (result or {}).get("stage") or session.stage
        session.finish_failed(classify_failure(
            stage, diagnostics, erase_completed=session.erase_completed))

    # -- process lifecycle -------------------------------------

    def _on_timeout(self, flag: threading.Event) -> None:
        """Stop a flash that has run too long, and make sure it is really gone."""
        flag.set()
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        self._session.append_log(
            f"the flash exceeded {self._timeout}s and was stopped")
        try:
            proc.terminate()
        except OSError:
            return
        try:
            proc.wait(timeout=TERMINATE_GRACE_SECONDS)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            proc.kill()
        except OSError:
            return
        try:
            proc.wait(timeout=KILL_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            # Unkillable means stuck in the kernel on the USB device. Say so;
            # do not report a tidy failure that implies the port is free.
            log.error(
                "Flash runner for %s survived SIGKILL; the USB port may stay "
                "claimed until the device is unplugged",
                self._session.session_id)

    def _reap(self) -> int | None:
        """Close pipes and collect the child, so no zombie is left behind."""
        proc = self._proc
        if proc is None:
            return None
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=TERMINATE_GRACE_SECONDS)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                    proc.wait(timeout=KILL_GRACE_SECONDS)
                except (OSError, subprocess.TimeoutExpired):
                    return None
        return proc.returncode
