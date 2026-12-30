"""The NodeGarden Appliance bootstrap status service — a read-only HTTP surface.

D4.1a. Answers one question for someone with only a browser: what can safely be
known about this appliance during early boot?

Three routes, two methods, no mutation:

    GET|HEAD /health      this service is alive enough to answer. Never about
                          the appliance.
    GET|HEAD /api/status  the resolved appliance status, as JSON.
    GET|HEAD /            the same document, as a self-contained HTML page.

Any other path is 404. Any other method is 405 with ``Allow: GET, HEAD``.

Nothing here is live health. Every authoritative state is either what a D4.0 status record
said when it was published, or what the converge unit's exit status proves,
and ``live_verified`` is ``false`` on every response. A ``ready`` is rendered
as "NodeGarden reported ready at <time>", never as a present-tense claim.

D4.4.1 adds one presentation-only input: a strict, current-boot installer
network observation. It can refine only ``starting`` into "Waiting for
network". It cannot change ``/api/status`` or establish any appliance state.

The page carries one inline script, pinned by hash in the CSP. It re-fetches
``/`` with GET and swaps the rendered regions in place; it reads no JSON,
renders nothing itself and has no other request. Without script support a
``<noscript>`` meta refresh reloads the page instead.

D4.4.2.1 adds an optional "Try again" action, owned entirely by the sibling
``retry_action`` module: a second hash-pinned script that POSTs to the separate
retry bridge on the same host, and the advisory predicate that
decides whether the button is shown. This service still only answers GET and
HEAD, runs nothing but ``systemctl show`` and changes nothing. The bridge
origin enters the CSP and the page only for a validated ``Host`` on port 8090.

Standard library only. The service reads no request body, uses no request
value as a path or argument, writes no file and logs no request.
"""

from __future__ import annotations

import base64
import hashlib
import html
import importlib.util
import ipaddress
import json
import re
import sys
import threading
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer
from typing import Any
from urllib.parse import urlsplit


def _load_evidence() -> Any:
    # By explicit sibling path, not sys.path: the unit runs `python3 -I`, which
    # does not put the script directory on sys.path.
    path = Path(__file__).resolve().parent / "evidence.py"
    spec = importlib.util.spec_from_file_location(
        "nodegarden_appliance_bootstrap_evidence", path
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    return module


evidence = _load_evidence()


def _load_network() -> Any:
    path = Path(__file__).resolve().parent / "network.py"
    spec = importlib.util.spec_from_file_location(
        "nodegarden_appliance_bootstrap_network", path
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    return module


network = _load_network()


def _load_retry_action() -> Any:
    # Optional by design: if the D4.4.2 action cannot be loaded, the page
    # simply offers no Try again, and every other behaviour is unchanged.
    path = Path(__file__).resolve().parent / "retry_action.py"
    spec = importlib.util.spec_from_file_location(
        "nodegarden_appliance_bootstrap_retry_action", path
    )
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(spec.name, None)
        return None
    return module


retry_action = _load_retry_action()

SERVICE_NAME = "nodegarden-appliance-bootstrap"
BIND_HOST = "0.0.0.0"
BIND_PORT = 8090
MAX_CONCURRENT_REQUESTS = 16
# Per-connection socket timeout (D4.1b). A client that opens a connection and
# never finishes its request gives its slot back after this long.
REQUEST_TIMEOUT_SECONDS = 3
REFRESH_SECONDS = 5

ALLOW = "GET, HEAD"
JSON_TYPE = "application/json"
HTML_TYPE = "text/html; charset=utf-8"
TEXT_TYPE = "text/plain; charset=utf-8"
HEALTH_BODY = b'{"status":"ok"}'

# ── Document ───────────────────────────────────────────────────


def status_document(snapshot: Any) -> dict[str, Any]:
    """The ``/api/status`` document. D4.0's vocabulary, D4.0's field names.

    Top-level ``state`` .. ``data_safe`` are the resolved answer. ``appliance``
    is ``status.Effective`` verbatim. ``evidence`` is everything D4.1 read on
    its own account, including a derivation when one applied.
    """
    resolved = snapshot.resolved()
    marker = snapshot.rootfs_marker
    return {
        "schema": evidence.SCHEMA,
        "observed_utc": snapshot.observed_utc,
        "boot_id": snapshot.boot_id,
        "live_verified": False,
        "state": resolved["state"],
        "reason": resolved["reason"],
        "action_required": resolved["action_required"],
        "retryable": resolved["retryable"],
        "data_safe": resolved["data_safe"],
        "resolved_from": resolved["resolved_from"],
        "appliance": snapshot.appliance,
        "evidence": {
            "converge_unit": (
                asdict(snapshot.converge_unit)
                if snapshot.converge_unit is not None
                else None
            ),
            "rootfs_growth_failure": {
                "present": marker.present,
                "valid": marker.valid,
                "error": marker.error,
                "failure": marker.failure,
                "observed_utc": marker.observed_utc,
                "attempts": marker.attempts,
            },
            "derived": asdict(snapshot.derived) if snapshot.derived is not None else None,
            "notes": list(snapshot.notes),
        },
    }


def encode_json(document: dict[str, Any]) -> bytes:
    return json.dumps(
        document, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


# ── Human page ─────────────────────────────────────────────────
# Presentation of STATE and REASON only (D4.0 P-1). Every authoritative fact is
# phrased as a past report or as "not known"; nothing says the appliance works now.
#
# The default view is plain language; every machine value stays on the page
# under the collapsed "Technical details" disclosure.

STATE_REPORTS = {
    "unknown": "At {when}, NodeGarden reported that its state was not known.",
    "preparing": "At {when}, NodeGarden reported that it was preparing the system.",
    "waiting": "At {when}, NodeGarden reported that it was waiting on something outside the device.",
    "starting": "At {when}, NodeGarden reported that its services were starting.",
    "ready": "NodeGarden reported ready at {when}.",
    "failed": "At {when}, NodeGarden reported that setup had stopped because of a problem.",
}
NO_RECORD = (
    "No current status record is available, so this page cannot tell yet "
    "what NodeGarden is doing."
)
CONVERGE_STOPPED = (
    "The NodeGarden setup service stopped with an error during this boot. "
    "No status record describes this boot."
)
CAUSE_NOT_KNOWN = "The specific cause is not known."

REASON_TEXT = {
    "storage_growth_failed": "The root filesystem did not finish growing to fill the storage card.",
    "storage_io_failed": "Reading from or writing to the storage card failed.",
    "storage_readonly": "The storage card could not be written to.",
    "network_unavailable": "No usable network connection was available.",
    "payload_invalid": "The NodeGarden software on the storage card failed verification.",
    "docker_unavailable": "The container runtime was not available.",
    "service_convergence_failed": "NodeGarden's services could not be brought up.",
    "interrupted_initialization": "An earlier setup attempt was interrupted.",
}

# "What happened" for the default view. REASON_TEXT stays the precise sentence
# under Technical details, next to the raw code.
REASON_HUMAN = {
    "storage_growth_failed": "Your hub couldn't finish setting up its storage card.",
    "storage_io_failed": "Your hub had trouble reading from or writing to its storage card.",
    "storage_readonly": "Your hub's storage card stopped accepting changes.",
    "network_unavailable": "Your hub doesn't have a usable network connection.",
    "payload_invalid": "The NodeGarden software on the storage card didn't pass its integrity check.",
    "docker_unavailable": "A system component that NodeGarden runs on isn't available.",
    "service_convergence_failed": "NodeGarden's services couldn't be started.",
    "interrupted_initialization": "An earlier setup attempt was interrupted.",
}

ACTION_TEXT = {
    None: "Not known yet",
    "none": "None, according to the status record",
    "optional": "Optional, according to the status record",
    "required": "Required, according to the status record",
}
DATA_SAFE_TEXT = {
    "true": "Reported safe",
    "false": "Reported not safe",
    "unknown": "Unknown",
}
# No entry for None: when retryability is not known, no retry guidance at all.
RETRY_TEXT = {
    "true": "The status record says trying again may help.",
    "false": "The status record says trying again is not expected to help.",
}
LIVE_CHECK_TEXT = (
    "Not performed. This page shows recorded evidence only; "
    "current health has not been checked by this page."
)
AUTOMATIC_RETRY_TEXT = (
    "Handled by systemd. This page cannot start a retry itself. When Try again "
    "is offered, it asks a separate NodeGarden service, and NodeGarden checks "
    "again whether a retry is allowed."
)

PRESENTATION_STARTING = "starting"
PRESENTATION_NETWORK = "waiting_for_network"
PRESENTATION_CONVERGING = "convergence_in_progress"
PRESENTATION_READY = "ready"
PRESENTATION_RETRYABLE = "retryable_failure"
PRESENTATION_TERMINAL = "terminal_failure"
PRESENTATION_UNAVAILABLE = "status_unavailable"

# Short status labels: the pill beside the headline and the page title.
PRESENTATION_LABELS = {
    PRESENTATION_STARTING: "Starting",
    PRESENTATION_NETWORK: "Waiting for network",
    PRESENTATION_CONVERGING: "Preparing",
    PRESENTATION_READY: "Setup complete",
    PRESENTATION_RETRYABLE: "Couldn't finish",
    PRESENTATION_TERMINAL: "Needs attention",
    PRESENTATION_UNAVAILABLE: "Checking",
}

# Visual tone per presentation. Text always carries the meaning; tone only
# picks the status colour and whether the indicator breathes.
TONE_ACTIVE = "active"        # in progress, --status-info, breathing
TONE_NEUTRAL = "neutral"      # nothing known yet, --status-offline, breathing
TONE_DONE = "done"            # reported ready, --status-ok, steady
TONE_ATTENTION = "attention"  # stopped, --status-warning, steady
PRESENTATION_TONES = {
    PRESENTATION_STARTING: TONE_ACTIVE,
    PRESENTATION_NETWORK: TONE_ACTIVE,
    PRESENTATION_CONVERGING: TONE_ACTIVE,
    PRESENTATION_READY: TONE_DONE,
    PRESENTATION_RETRYABLE: TONE_ATTENTION,
    PRESENTATION_TERMINAL: TONE_ATTENTION,
    PRESENTATION_UNAVAILABLE: TONE_NEUTRAL,
}

TERMINAL_GUIDANCE = {
    "payload_invalid": (
        "NodeGarden couldn't verify the software on the storage card. Automatic retry is "
        "disabled. For a fresh installation, recreating the installation media from a "
        "verified NodeGarden release may be appropriate. If data on the storage card "
        "matters, preserve the storage card rather than blindly reflashing it."
    ),
    "storage_growth_failed": (
        "NodeGarden could not complete first-boot storage expansion. Automatic retry is "
        "disabled. Check the storage capacity and health. For a fresh installation, "
        "recreating the appliance on supported storage may be appropriate."
    ),
    "storage_readonly": (
        "The system storage became read-only. NodeGarden deliberately stopped recovery "
        "attempts that could cause more writes. Preserve important data and inspect or "
        "replace the storage before continuing."
    ),
}
# Says nothing about retry: a terminal presentation can carry retryable=null.
TERMINAL_FALLBACK = (
    "Don't erase or reflash the storage card yet; it may hold data you want to keep. "
    "Technical details below show what NodeGarden recorded. Review them before you "
    "decide what to do."
)
DATA_NOT_SAFE_CAUTION = "NodeGarden reported that data on the storage card may not be safe."
KEEP_POWERED = "Keep your hub powered on."

_LOCAL_HOST = re.compile(r"nodegarden(?:-[0-9]+)?\.local", re.IGNORECASE)


def _e(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _when(timestamp: str | None) -> str:
    if not timestamp:
        return "an unrecorded time"
    if len(timestamp) == 20 and timestamp[10] == "T" and timestamp.endswith("Z"):
        return f"{timestamp[:10]} {timestamp[11:19]} UTC"
    return timestamp


def _summary(document: dict[str, Any]) -> str:
    appliance = document["appliance"]
    if document["resolved_from"] == evidence.RESOLVED_FROM_CONVERGE:
        text = CONVERGE_STOPPED
        if document["reason"] is None:
            text += " " + CAUSE_NOT_KNOWN
        return text
    if document["resolved_from"] == evidence.RESOLVED_FROM_NONE:
        return NO_RECORD
    template = STATE_REPORTS.get(document["state"], NO_RECORD)
    return template.format(when=_when(appliance.get("updated_utc")))


def _row(term: str, value_html: str) -> str:
    return f"<dt>{_e(term)}</dt><dd>{value_html}</dd>"


def _sentences(*parts: str) -> str:
    return " ".join(part for part in parts if part)


def _view(key: str, heading: str, summary: str, guidance: str, **extra: str) -> dict[str, str]:
    view = {
        "state": key,
        "label": PRESENTATION_LABELS[key],
        "tone": PRESENTATION_TONES[key],
        "heading": heading,
        "summary": summary,
        "guidance": guidance,
        "next_title": "What to do",
        "caution": "",
    }
    view.update(extra)
    return view


def presentation(document: dict[str, Any], observation: Any | None) -> dict[str, str]:
    """Map authority to product copy without changing the authority itself.

    The order is the D4.4.1 precedence contract. The auxiliary observation is
    consulted in exactly one branch: an already-authoritative ``starting``.
    Within a presentation, copy may follow ``reason`` and ``action_required``
    but never contradicts them.
    """
    state = document["state"]
    reason = document["reason"]
    action = document["action_required"]
    happened = REASON_HUMAN.get(reason, "") if reason is not None else ""
    if state == "ready":
        return _view(
            PRESENTATION_READY,
            "You're ready to grow",
            "Your hub finished starting up at " + _when(document["appliance"]["updated_utc"]) + "."
            if document["appliance"].get("updated_utc") else "Your hub finished starting up.",
            "Continue in the NodeGarden app.",
            next_title="Next step",
        )
    if state == "failed":
        caution = DATA_NOT_SAFE_CAUTION if document["data_safe"] == "false" else ""
        if document["retryable"] == "true" and action == "none":
            return _view(
                PRESENTATION_RETRYABLE,
                "Startup didn't finish this time",
                _sentences(
                    happened or "NodeGarden's setup stopped with an error.",
                    "NodeGarden will try again automatically.",
                ),
                _sentences(KEEP_POWERED, "This page shows the result as soon as there is one."),
                caution=caution,
            )
        return _view(
            PRESENTATION_TERMINAL,
            "Something needs your attention",
            _sentences(
                happened or "NodeGarden's setup stopped with an error, and the cause is not known.",
                "Setup has stopped, and this page can't fix it.",
            ),
            TERMINAL_GUIDANCE.get(reason, TERMINAL_FALLBACK),
            caution=caution,
        )
    if state in ("preparing", "waiting"):
        if reason == "network_unavailable":
            return _view(
                PRESENTATION_CONVERGING,
                "Waiting for a connection",
                happened,
                _sentences(
                    "Check that your hub is plugged into your router with an Ethernet cable.",
                    "Keep it powered on while NodeGarden waits.",
                ),
                label=PRESENTATION_LABELS[PRESENTATION_NETWORK],
            )
        if action == "none":
            guidance = _sentences(KEEP_POWERED, "NodeGarden doesn't need anything else from you right now.")
        elif action == "required":
            guidance = (
                "NodeGarden reported that it needs something from you. "
                "Technical details below show what it recorded."
            )
        elif action == "optional":
            guidance = _sentences(
                KEEP_POWERED, "Technical details below show what NodeGarden is waiting for."
            )
        else:
            guidance = KEEP_POWERED
        return _view(
            PRESENTATION_CONVERGING,
            "Something needs your attention" if action == "required" else "Getting things ready",
            _sentences(happened, "Your hub needs something from you.") if action == "required"
            else "Keep your hub powered on. This can take a while.",
            guidance,
        )
    if state == "starting":
        if observation is not None and observation.is_waiting:
            if observation.reason == "ambiguous_lan_address":
                summary = (
                    "Your hub is connected to more than one network and can't tell "
                    "which one to use."
                )
                guidance = (
                    "Leave just one network connection plugged in. Setup continues by "
                    "itself once there is only one."
                )
            else:
                summary = (
                    "Your hub needs a network address from your router before setup "
                    "can continue."
                )
                guidance = (
                    "Connect your hub to your router with an Ethernet cable, or check that "
                    "the router is on. Setup continues by itself once your hub has an "
                    "address. Wi-Fi setup isn't available on this screen yet."
                )
            return _view(PRESENTATION_NETWORK, "Waiting for a connection", summary, guidance)
        return _view(
            PRESENTATION_STARTING,
            "Bringing NodeGarden to life",
            "Keep your hub powered on while NodeGarden starts.",
            _sentences(KEEP_POWERED, "This page updates by itself."),
        )
    return _view(
        PRESENTATION_UNAVAILABLE,
        "Checking in with your hub",
        "No startup status yet. Keep your hub powered on.",
        _sentences(KEEP_POWERED, "This page updates by itself."),
    )


def _accepted_host(host_header: str | None) -> tuple[str, int | None] | None:
    """``(lower-cased hostname, port)`` for an mDNS/IPv4 Host value, or None."""
    if not host_header or any(char in host_header for char in "/?#@"):
        return None
    try:
        parsed = urlsplit("//" + host_header)
        hostname = parsed.hostname
        # Accessing .port performs strict numeric/range validation.
        port = parsed.port
    except ValueError:
        return None
    if not hostname:
        return None
    try:
        accepted = isinstance(ipaddress.ip_address(hostname), ipaddress.IPv4Address)
    except ValueError:
        accepted = bool(_LOCAL_HOST.fullmatch(hostname))
    if not accepted:
        return None
    return hostname.lower(), port


def normal_ui_url(host_header: str | None) -> str:
    """Port-80 link for the exact mDNS/IP host used to reach this page."""
    accepted = _accepted_host(host_header)
    if accepted is None:
        return "http://nodegarden.local/"
    return f"http://{accepted[0]}/"


def page_hostname(host_header: str | None) -> str | None:
    """The hostname of an exact ``<host>:8090`` Host value, or None.

    Stricter than ``normal_ui_url``: the port must be this service's and be
    spelled canonically, because the retry bridge accepts exactly the origin
    ``http://<host>:8090`` and nothing else.
    """
    if not host_header or not host_header.isascii():
        return None
    accepted = _accepted_host(host_header)
    if accepted is None or accepted[1] != BIND_PORT:
        return None
    if host_header.lower() != f"{accepted[0]}:{BIND_PORT}":
        return None
    return accepted[0]


def _tokens(values: dict[str, str]) -> str:
    return ";".join(f"--{name}:{value}" for name, value in values.items())


# Mirrors of frontend/src/styles/tokens.css, by the same role names. The page
# must stand alone before Docker, so it copies values instead of loading the
# app's stylesheet; a contract test fails when a mirrored value drifts.
PAGE_TOKENS_LIGHT = {
    "bg-app": "#EDF0F5",
    "action-bg": "#4B7A4B",
    "action-text": "#FFFFFF",
    "action-hover": "#3E693F",
    "assessment-critical": "#AD3C36",
    "focus-color": "#2D6978",
    "art-shadow": "rgb(0 0 0 / 0.10)",
    "bg-surface": "#FFFFFF",
    "bg-surface-soft": "#E3E8F0",
    "border-subtle": "#C5CEDA",
    "border-strong": "#748294",
    "text-primary": "#182431",
    "text-secondary": "#43566B",
    "text-muted": "#526274",
    "status-ok": "#426C46",
    "status-info": "#2D6978",
    "status-warning": "#815B17",
    "status-offline": "#59645F",
    "brand-garden": "#6BA46B",
    "brand-garden-on-surface": "#3E693F",
    "brand-on-garden": "#FFFFFF",
}
PAGE_TOKENS_DARK = {
    "bg-app": "#121820",
    "action-bg": "#83B77A",
    "action-text": "#121820",
    "action-hover": "#96C58C",
    "assessment-critical": "#D47F7B",
    "focus-color": "#7EBBCB",
    "art-shadow": "rgb(0 0 0 / 0.10)",
    "bg-surface": "#1C242E",
    "bg-surface-soft": "#252F3B",
    "border-subtle": "#354252",
    "border-strong": "#8492A3",
    "text-primary": "#E8EDF4",
    "text-secondary": "#A8B5C5",
    "text-muted": "#98A7B9",
    "status-ok": "#83B77A",
    "status-info": "#7EBBCB",
    "status-warning": "#D59A2F",
    "status-offline": "#A8B5C5",
    "brand-garden": "#83B77A",
    "brand-garden-on-surface": "#83B77A",
    "brand-on-garden": "#121820",
}
# Theme-independent primitives.
PAGE_TOKENS_SHARED = {
    "font-sans": (
        'Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif'
    ),
    "font-mono": (
        'ui-monospace,"SFMono-Regular",Menlo,Consolas,monospace'
    ),
    "font-hero": "700 clamp(30px, 3vw + 8px, 60px)/1.08 var(--font-sans)",
    "font-lead": "400 clamp(16px, 0.5vw + 12px, 20px)/1.5 var(--font-sans)",
    "font-card": "650 15px/22px var(--font-sans)",
    "font-body": "400 14px/22px var(--font-sans)",
    "font-body-strong": "650 14px/22px var(--font-sans)",
    "font-status": "650 12px/18px var(--font-sans)",
    "font-helper": "500 12px/17px var(--font-sans)",
    "font-section": "650 18px/26px var(--font-sans)",
    "tracking-page": "-0.02em",
    "icon-sm": "16px",
    "icon-md": "20px",
    "motion-process": "800ms",
    "space-2xl": "48px",
    "space-2xs": "4px",
    "space-xs": "8px",
    "space-sm": "12px",
    "space-md": "16px",
    "space-lg": "24px",
    "space-xl": "32px",
    "space-3xl": "64px",
    "radius-sm": "8px",
    "radius-md": "12px",
    "radius-lg": "16px",
    "radius-full": "999px",
    "motion-fast": "160ms",
    "motion-slow": "400ms",
    "ease-out": "cubic-bezier(0.16, 1, 0.3, 1)",
    "touch-target-min": "44px",
}
# Pack F v2.0. Read one fixed, image-installed stylesheet at startup. The
# server never resolves an asset URL, and status must survive missing artwork.
try:
    GROWTH_STYLE = Path(__file__).resolve().with_name("growth.css").read_text(encoding="ascii")
except (OSError, UnicodeError):
    GROWTH_STYLE = ""


PAGE_STYLE = (
    ":root{color-scheme:light;"
    + _tokens(PAGE_TOKENS_SHARED) + ";"
    + _tokens(PAGE_TOKENS_LIGHT) + "}"
    "@media (prefers-color-scheme:dark){:root{color-scheme:dark;"
    + _tokens(PAGE_TOKENS_DARK) + "}}"
    ':root[data-theme="dark"]{color-scheme:dark;' + _tokens(PAGE_TOKENS_DARK) + "}"
    ':root[data-theme="light"]{color-scheme:light;' + _tokens(PAGE_TOKENS_LIGHT) + "}"
    "*,*::before,*::after{box-sizing:border-box}"
    "[hidden]{display:none!important}"
    "html{background:var(--bg-app);color:var(--text-primary)}"
    ":root body{min-height:100svh;background:var(--bg-app)!important;font:var(--font-body)}"
    "body,h1,h2,p,dl,dd{margin:0}"
    "button,a{font:inherit;cursor:pointer;color:inherit}"
    "header,.brand,.tools{display:flex;align-items:center;gap:var(--space-xs)}"
    "header{justify-content:space-between;padding:0 max(4%,(100% - 1250px)/2);min-height:72px;"
    "position:sticky;top:0;z-index:1;background:var(--bg-app)}"
    ".brand{font:var(--font-section);min-height:var(--touch-target-min)}"
    ".mark{display:block;flex:none;width:var(--space-lg);height:var(--space-lg);fill:var(--brand-garden)}"
    ".wordmark{display:block;flex:none;width:6.1372em;fill:var(--text-primary)}"
    ".wordmark .garden{fill:var(--brand-garden)}"
    # Match the website's illustrated download panel and two-tone hero.
    "main{width:min(1100px,92%);margin:auto;display:flex;flex-direction:column;gap:var(--space-md);"
    "min-height:calc(100svh - 72px);padding:var(--space-lg) 0 clamp(24px,9vh,100px)}"
    ".verdict{display:grid;grid-template-columns:46% minmax(0,1fr);align-items:center;gap:3%;"
    "padding:clamp(32px,6vh,72px) 5% clamp(32px,6vh,72px) 2%;border-radius:28px;"
    "background:var(--bg-surface);margin-block:auto;box-shadow:0 1px 2px color-mix(in srgb,var(--text-primary) 4%,transparent)}"
    ".message{display:grid;grid-template-columns:minmax(0,1fr);gap:var(--space-lg);justify-items:start;min-width:0;overflow-wrap:anywhere}"
    ".hero{display:grid;gap:var(--space-md);min-width:0}"
    "h1{font:720 clamp(36px,4.6vw,64px)/1.06 var(--font-sans);letter-spacing:-.056em;"
    "color:var(--action-bg);text-wrap:balance;max-width:13ch}"
    "h1::first-line{color:var(--text-primary)}"
    "[data-tone=attention] h1,.is-stale h1{color:var(--tone)}"
    ".lead{max-width:43ch;color:var(--text-secondary);font:400 clamp(16px,1.3vw,20px)/1.55 var(--font-sans);"
    "letter-spacing:-.006em;text-wrap:balance}"
    "[data-tone=done] .lead{max-width:32ch}"
    ".foot{font:var(--font-helper);color:var(--text-muted);display:flex;align-items:center;gap:var(--space-xs)}"
    ".foot::before{content:'';flex:none;width:7px;height:7px;background:var(--tone);border-radius:50%}"
    ".growth{position:relative;width:min(100%,420px,54vh);justify-self:center;aspect-ratio:1;isolation:isolate}"
    ".growth::after,.growth::before{content:'';position:absolute;inset:0}"
    ".growth::after{background:center/contain no-repeat}"
    ".growth::before{inset:92% 23% -1%;background:radial-gradient(ellipse closest-side,var(--art-shadow),transparent)}"
    ".verdict:has(.message:only-child){grid-template-columns:1fr;padding-inline:5%}"
    ".verdict[data-tone=active]{--tone:var(--status-info)}"
    ".verdict[data-tone=neutral],.is-stale .verdict[data-tone]{--tone:var(--status-offline)}"
    ".verdict[data-tone=done]{--tone:var(--status-ok)}"
    ".verdict[data-tone=attention]{--tone:var(--status-warning)}"
    ".aura{position:absolute;inset:0 -4%;border-radius:var(--radius-full);"
    "background:radial-gradient(closest-side,color-mix(in srgb,var(--tone) 26%,transparent),transparent)}"
    "[data-tone=active] .aura,[data-tone=neutral] .aura{animation:ng-breathe calc(var(--motion-process)*3) ease-in-out infinite}"
    "@keyframes ng-breathe{0%,100%{opacity:.55;transform:scale(.96)}50%{opacity:1;transform:scale(1.03)}}"
    ".is-stale #ng-offline{order:-1}"
    ".is-stale .aura{animation:none;opacity:.6}.is-stale .actions,.is-stale .foot{display:none}"
    ".card,.notice,.caution{width:100%;display:grid;gap:var(--space-xs);text-align:left;overflow-wrap:anywhere;"
    "padding:var(--space-md) var(--space-lg);border:1px solid var(--border-subtle);"
    "border-radius:var(--radius-lg);background:var(--bg-surface);border-left:4px solid var(--status-warning)}"
    ".card{border:0;background:color-mix(in srgb,var(--tone) 9%,var(--bg-surface))}"
    ".card h2{font:var(--font-card);color:var(--tone)}"
    ".caution{border-left-color:var(--assessment-critical);font:var(--font-body-strong)}"
    ".actions:empty{display:none}.card .actions:not(:empty){margin-top:var(--space-2xs)}"
    ".retry{display:none;cursor:pointer}.ng-can-retry .retry{display:inline-flex}"
    ".retry[disabled]{opacity:.6;cursor:progress}"
    ".tools button,.copy,.open,.retry{align-items:center;justify-content:center;gap:var(--space-xs);"
    "min-height:var(--touch-target-min);padding:var(--space-xs) var(--space-md);"
    "border:1px solid var(--border-strong);border-radius:var(--radius-sm);"
    "background:var(--bg-surface);font:var(--font-body-strong);text-decoration:none}"
    ".copy,.open{display:inline-flex}"
    ".open,.retry,.copy{min-height:46px;border-radius:var(--radius-full);padding-inline:18px;"
    "font-size:15px;font-weight:630;gap:var(--space-sm)}"
    ".open::after{content:'';width:8px;height:8px;border:solid currentColor;border-width:2px 2px 0 0;"
    "transform:rotate(45deg);margin-right:var(--space-2xs)}"
    ".open,.retry{background:var(--action-bg);border-color:var(--action-bg);color:var(--action-text)}"
    ".open:hover,.retry:hover{background:var(--action-hover);border-color:var(--action-hover)}"
    ".tools button{display:inline-flex;border-radius:var(--radius-full);font:var(--font-body-strong);"
    "gap:var(--space-2xs);padding:0 var(--space-sm);border-color:var(--border-subtle);color:var(--text-secondary)}"
    ".tools .theme{width:var(--touch-target-min);padding:0;border:none;background:none;color:var(--text-primary)}"
    ".tools button:hover,.tools button[aria-expanded=true],.copy:hover{background:var(--bg-surface-soft)}"
    ".tools span,.tools svg,.copy svg{display:block}.tools svg,.copy svg{width:var(--icon-sm);height:var(--icon-sm);flex:none}"
    ".theme svg,.copy svg{width:var(--icon-md);height:var(--icon-md)}"
    ".tools [aria-expanded=true] svg{transform:rotate(180deg)}"
    ":focus-visible{outline:2px solid var(--focus-color);outline-offset:3px}"
    ".tech{width:100%;text-align:left;min-width:0;scroll-margin-top:88px}"
    "main>.tech{border-radius:22px;background:var(--bg-surface);padding:var(--space-md)}"
    "main>.tech:not([open]):has(>summary[hidden]){display:none}"
    "#ng-checked-wrap{margin-top:var(--space-sm);color:var(--text-muted);font:var(--font-helper)}"
    "#ng-manual:not([hidden]){display:block;margin-top:var(--space-sm)}"
    ".tech summary{display:flex;align-items:center;gap:var(--space-sm);"
    "min-height:var(--touch-target-min);padding:var(--space-xs) var(--space-md);"
    "color:var(--text-secondary);font:var(--font-body-strong);cursor:pointer;list-style:none}"
    ".tech summary::-webkit-details-marker{display:none}"
    ".tech summary::before{content:'';width:6px;height:6px;border:solid currentColor;"
    "border-width:0 2px 2px 0;transform:rotate(-45deg)}"
    ".tech[open]>summary::before{transform:rotate(45deg)}"
    ".tech dl{display:grid;grid-template-columns:minmax(9rem,max-content) minmax(0,1fr);"
    "gap:var(--space-xs) var(--space-md);margin:0;padding:0 var(--space-md) var(--space-md)}"
    ".tech dt{color:var(--text-muted);font-weight:600}"
    ".tech dd{overflow-wrap:anywhere}"
    "code,textarea{font-family:var(--font-mono);font-size:.9em;overflow-wrap:anywhere}"
    "textarea{width:100%;margin-top:var(--space-xs)}"
    "@media (max-width:760px){header{min-height:64px;padding-inline:3%}"
    "main{width:94%;padding-block:var(--space-sm) var(--space-lg);min-height:calc(100svh - 64px)}"
    ".verdict{grid-template-columns:minmax(0,1fr);padding:var(--space-lg) 5% var(--space-xl);"
    "gap:var(--space-lg);border-radius:22px;text-align:center}"
    ".message{justify-items:center;gap:var(--space-md)}.hero{justify-items:center;gap:var(--space-sm)}"
    "h1{font-size:clamp(29px,7.4vw,44px);line-height:1.1}.lead{font-size:15px;text-wrap:balance}"
    ".growth{width:min(90%,300px,34svh)}"
    ".card,.notice,.caution{padding:var(--space-md)}.foot{max-width:34ch;text-wrap:balance}.foot::before{display:none}}"
    "@media (max-width:550px){.brand{min-width:var(--touch-target-min);justify-content:center}"
    ".wordmark{display:none}.tools button{font:var(--font-status)}}"
    "@media (max-width:359.98px){.mark{width:var(--space-md);height:var(--space-md)}}"
    ".sr{position:absolute;width:1px;height:1px;margin:-1px;overflow:hidden;"
    "clip-path:inset(50%);white-space:nowrap}"
    "@media (max-width:640px){.tech dl{grid-template-columns:minmax(0,1fr);gap:0}"
    ".tech dd{margin-bottom:var(--space-xs)}}"
    "@media (prefers-reduced-motion:reduce){*,*::before,*::after{"
    "animation:none!important;transition:none!important}}"
)

# Same adaptive browser icon as frontend/public/favicon.svg, embedded to
# avoid a separate favicon request before the normal UI exists.
FAVICON = (
    '<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,'
    "PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAuMjUgLTEuMTI1IDMxLjc1IDMxLjc1"
    "IiB3aWR0aD0iMzIiIGhlaWdodD0iMzIiIHJvbGU9ImltZyIgYXJpYS1sYWJlbD0iTm9kZUdhcmRlbiI+CiAgPHRpdGxlPk5v"
    "ZGVHYXJkZW48L3RpdGxlPgogIDxzdHlsZT5AbWVkaWEgKHByZWZlcnMtY29sb3Itc2NoZW1lOiBkYXJrKSB7IHBhdGggeyBm"
    "aWxsOiAjODNCNzdBOyB9IH08L3N0eWxlPgogIDxwYXRoIGZpbGw9IiM2QkE0NkIiIGQ9Ik0xNSAyN0MzIDIzIDMgMTIgNCA1"
    "YzEwIDIgMTUgNyAxMSAyMk0xNyAyNUMxNiA5IDIzIDQgMzAgM2MwIDEyLTQgMjAtMTMgMjIiLz4KPC9zdmc+Cg=="
    '">'
)

BRAND_MARK = (
    '<svg viewBox="0 0 32 32" class="mark" focusable="false" aria-hidden="true">'
    '<path d="M15 27C3 23 3 12 4 5c10 2 15 7 11 22M17 25C16 9 23 4 30 3c0 12-4 20-13 22"/>'
    '</svg>'
)

# Inter 650 outlines from frontend/public/brand/nodegarden-wordmark-light.svg.
# 110.4697px at 18px = 6.1372em. Keep the page independent of the web app and fonts.
BRAND_WORDMARK = """<svg viewBox="0 0 110.4697265625 26" class="wordmark" focusable="false" aria-hidden="true">
  <g transform="translate(0 19) scale(0.0087890625 -0.0087890625)">
    <g>
      <path transform="translate(0 0)" d="M142.199 0V1490H463.402L956.449 702.604Q990.349 648.054 1027.049 581.954Q1063.749 515.854 1102.349 434.528Q1140.949 353.203 1179.399 252.653H1148.799Q1141.599 336.403 1136.024 427.503Q1130.449 518.603 1127.199 601.479Q1123.949 684.354 1123.949 741.604V1490H1415.651V0H1093.349L647.401 711.196Q601.851 785.497 562.101 856.097Q522.351 926.697 478.176 1014.222Q434.001 1101.747 372.001 1224.147H410.152Q416.502 1115.847 422.077 1017.347Q427.652 918.847 431.052 840.297Q434.452 761.747 434.452 712.296V0Z"/>
      <path transform="translate(1558 0)" d="M625.6 -22.2Q460.1 -22.2 338.625 50.025Q217.15 122.25 151.125 252.025Q85.099 381.8 85.099 553.8Q85.099 727.45 151.125 857.5Q217.15 987.55 338.625 1059.775Q460.1 1132 625.6 1132Q791.651 1132 912.951 1059.775Q1034.251 987.55 1100.276 857.5Q1166.301 727.45 1166.301 553.8Q1166.301 381.8 1100.276 252.025Q1034.251 122.25 912.951 50.025Q791.651 -22.2 625.6 -22.2ZM625.6 201.352Q711.15 201.352 768.174 248.101Q825.199 294.851 853.449 374.951Q881.698 455.05 881.698 554.7Q881.698 655.35 853.449 735.324Q825.199 815.299 768.174 861.874Q711.15 908.448 625.6 908.448Q540.151 908.448 483.451 861.874Q426.752 815.299 398.502 735.599Q370.252 655.9 370.252 554.7Q370.252 455.05 398.502 374.951Q426.752 294.851 483.451 248.101Q540.151 201.352 625.6 201.352Z"/>
      <path transform="translate(2809 0)" d="M543.249 -19.5Q413.249 -19.5 309.174 47.675Q205.099 114.85 145.099 243.5Q85.099 372.15 85.099 556.9Q85.099 745.6 146.725 873.75Q208.35 1001.9 312.199 1066.95Q416.049 1132 541.999 1132Q639.299 1132 702.624 1099.375Q765.949 1066.75 804.049 1020.125Q842.149 973.5 861.499 931.35H871.899V1490H1151.802V0H876.999V177.95H861.499Q841.249 135.25 802.374 89.65Q763.499 44.05 700.574 12.275Q637.649 -19.5 543.249 -19.5ZM624.701 207.652Q705.55 207.652 762.05 251.702Q818.549 295.751 848.024 374.551Q877.499 453.351 877.499 558Q877.499 663.549 848.299 741.199Q819.099 818.849 762.6 861.848Q706.1 904.848 624.701 904.848Q541.651 904.848 485.327 860.198Q429.002 815.549 400.527 737.349Q372.052 659.15 372.052 558Q372.052 456.75 400.802 377.451Q429.552 298.151 486.152 252.902Q542.751 207.652 624.701 207.652Z"/>
      <path transform="translate(4094 0)" d="M632.5 -22.2Q462.85 -22.2 339.95 48.225Q217.05 118.65 151.075 247.65Q85.099 376.65 85.099 552.7Q85.099 725.15 150.475 855.475Q215.85 985.8 335.425 1058.9Q455 1132 616.45 1132Q722.551 1132 816.251 1098Q909.951 1064 981.576 994.45Q1053.201 924.9 1093.851 818.35Q1134.501 711.8 1134.501 566.25V483.6H208V666.2H996.55L865.749 614.701Q865.749 705.8 837.774 773.75Q809.799 841.699 754.849 879.399Q699.9 917.099 618.25 917.099Q536.601 917.099 479.451 878.849Q422.302 840.599 392.402 775.95Q362.502 711.3 362.502 630.65V503.099Q362.502 401.6 396.727 332.201Q430.952 262.801 492.926 227.751Q554.901 192.702 636.65 192.702Q691.4 192.702 736.175 208.326Q780.949 223.951 813.199 254.801Q845.449 285.651 862.399 330.951L1117.401 281.151Q1090.501 189.95 1024.451 121.675Q958.401 53.4 859.251 15.6Q760.1 -22.2 632.5 -22.2Z"/>
    </g>
    <g class="garden">
      <path transform="translate(5310 0)" d="M793.95 -20Q586.85 -20 430.325 72.775Q273.8 165.55 186.199 336.825Q98.599 508.1 98.599 743.1Q98.599 984.15 189.125 1155.65Q279.65 1327.15 435.3 1418.575Q590.95 1510 786.45 1510Q910.75 1510 1018.201 1473.875Q1125.651 1437.75 1209.801 1370.95Q1293.951 1304.15 1347.451 1212.85Q1400.951 1121.55 1417.351 1011.75H1125.948Q1109.248 1068.449 1079.124 1113.299Q1048.999 1158.149 1006.399 1189.923Q963.799 1221.698 909.725 1238.248Q855.65 1254.798 790.6 1254.798Q673.101 1254.798 581.851 1195.848Q490.602 1136.898 439.077 1023.174Q387.552 909.449 387.552 745.8Q387.552 582.351 438.677 468.451Q489.802 354.552 581.476 294.877Q673.151 235.202 795.75 235.202Q906.45 235.202 986.924 276.777Q1067.399 318.352 1110.549 394.801Q1153.698 471.25 1153.698 575.099L1216.549 565.45H819.9V786.351H1431.501V604Q1431.501 410.45 1349.351 270.625Q1267.201 130.8 1123.401 55.4Q979.6 -20 793.95 -20Z"/>
      <path transform="translate(6846 0)" d="M445.349 -22.4Q338.899 -22.4 254.199 15.575Q169.499 53.55 120.749 128.3Q72 203.05 72 313.5Q72 407.7 106.849 469.95Q141.699 532.2 201.824 569.85Q261.949 607.5 337.824 626.975Q413.699 646.45 495.749 654.65Q593.049 664.95 653.124 673.3Q713.199 681.65 741.449 699.775Q769.699 717.9 769.699 754.85V759.95Q769.699 811.5 748.424 847.174Q727.149 882.849 685.949 901.874Q644.75 920.899 584.3 920.899Q523.201 920.899 477.901 902.199Q432.601 883.499 403.852 852.974Q375.102 822.449 362.052 785.699L104 833.249Q134.849 931.649 202.899 997.924Q270.949 1064.199 368.624 1098.1Q466.299 1132 584.25 1132Q668.601 1132 751.351 1111.975Q834.102 1091.95 901.502 1047.45Q968.902 1002.949 1009.252 929.85Q1049.602 856.75 1049.602 750.05V0H783.049V154.7H772.849Q747.099 104.9 702.624 64.75Q658.149 24.6 594.299 1.1Q530.449 -22.4 445.349 -22.4ZM520.901 179.351Q596.6 179.351 652.775 209.351Q708.949 239.351 740.224 289.7Q771.499 340.05 771.499 400.4V527.049Q758.249 517.199 729.799 508.724Q701.349 500.249 666 493.599Q630.65 486.949 596.5 482.124Q562.351 477.299 537.251 473.849Q480.351 466.299 436.001 448.149Q391.651 430 366.652 398.8Q341.652 367.6 341.652 319.35Q341.652 273.501 364.902 242.376Q388.152 211.251 428.451 195.301Q468.751 179.351 520.901 179.351Z"/>
      <path transform="translate(8028 0)" d="M132.799 0V1118H404.002V927.099H416.002Q446.552 1027.4 520.202 1080.25Q593.852 1133.1 688.901 1133.1Q711.602 1133.1 738.427 1130.75Q765.252 1128.4 784.852 1124.25V870.798Q766.951 876.848 729.776 881.073Q692.601 885.298 658.851 885.298Q588.301 885.298 532.227 854.948Q476.152 824.598 444.427 771.048Q412.702 717.498 412.702 646.899V0Z"/>
      <path transform="translate(8804 0)" d="M543.249 -19.5Q413.249 -19.5 309.174 47.675Q205.099 114.85 145.099 243.5Q85.099 372.15 85.099 556.9Q85.099 745.6 146.725 873.75Q208.35 1001.9 312.199 1066.95Q416.049 1132 541.999 1132Q639.299 1132 702.624 1099.375Q765.949 1066.75 804.049 1020.125Q842.149 973.5 861.499 931.35H871.899V1490H1151.802V0H876.999V177.95H861.499Q841.249 135.25 802.374 89.65Q763.499 44.05 700.574 12.275Q637.649 -19.5 543.249 -19.5ZM624.701 207.652Q705.55 207.652 762.05 251.702Q818.549 295.751 848.024 374.551Q877.499 453.351 877.499 558Q877.499 663.549 848.299 741.199Q819.099 818.849 762.6 861.848Q706.1 904.848 624.701 904.848Q541.651 904.848 485.327 860.198Q429.002 815.549 400.527 737.349Q372.052 659.15 372.052 558Q372.052 456.75 400.802 377.451Q429.552 298.151 486.152 252.902Q542.751 207.652 624.701 207.652Z"/>
      <path transform="translate(10089 0)" d="M632.5 -22.2Q462.85 -22.2 339.95 48.225Q217.05 118.65 151.075 247.65Q85.099 376.65 85.099 552.7Q85.099 725.15 150.475 855.475Q215.85 985.8 335.425 1058.9Q455 1132 616.45 1132Q722.551 1132 816.251 1098Q909.951 1064 981.576 994.45Q1053.201 924.9 1093.851 818.35Q1134.501 711.8 1134.501 566.25V483.6H208V666.2H996.55L865.749 614.701Q865.749 705.8 837.774 773.75Q809.799 841.699 754.849 879.399Q699.9 917.099 618.25 917.099Q536.601 917.099 479.451 878.849Q422.302 840.599 392.402 775.95Q362.502 711.3 362.502 630.65V503.099Q362.502 401.6 396.727 332.201Q430.952 262.801 492.926 227.751Q554.901 192.702 636.65 192.702Q691.4 192.702 736.175 208.326Q780.949 223.951 813.199 254.801Q845.449 285.651 862.399 330.951L1117.401 281.151Q1090.501 189.95 1024.451 121.675Q958.401 53.4 859.251 15.6Q760.1 -22.2 632.5 -22.2Z"/>
      <path transform="translate(11305 0)" d="M412.702 651.099V0H132.799V1118H397.602L401.752 840.25H382.602Q427.752 982.649 518.202 1057.325Q608.652 1132 747.802 1132Q863.502 1132 949.627 1082.125Q1035.752 1032.25 1083.477 938.075Q1131.202 843.9 1131.202 710.9V0H851.299V664.849Q851.299 773.149 795.275 834.673Q739.25 896.198 640.701 896.198Q574.651 896.198 523.026 867.273Q471.402 838.348 442.052 783.724Q412.702 729.099 412.702 651.099Z"/>
    </g>
  </g>
</svg>"""


def _icon(path: str) -> str:
    return (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="{path}"/></svg>'
    )


def _growth(state: str) -> str:
    if not GROWTH_STYLE:
        return ""
    stage = {PRESENTATION_UNAVAILABLE: 0, PRESENTATION_CONVERGING: 1, PRESENTATION_STARTING: 2,
             PRESENTATION_NETWORK: 2, PRESENTATION_READY: 3}.get(state)
    pose = "upright" if stage is not None else "droop" if state == PRESENTATION_RETRYABLE else "kink"
    # On failure the client keeps the last stage it actually saw. With no
    # history the seed is valid in every pose, including without JavaScript.
    return (
        f'<div class="growth" data-stage="{stage or 0}" data-pose="{pose}" aria-hidden="true">'
        '<span class="aura"></span></div>'
    )


# In-place refresh (D4.4.1 presentation pass). Re-fetches this same page with
# GET every REFRESH_SECONDS and swaps the status and Technical details regions,
# so the disclosure stays open and keyboard focus is not reset. The server
# stays the only renderer: nothing here interprets /api/status. Without script
# support the <noscript> meta refresh keeps the old whole-page reload.
PAGE_SCRIPT = (
    "(function(){'use strict';"
    f"var PERIOD={REFRESH_SECONDS * 1000},STALE_AFTER=2,d=document,main=d.querySelector('main');"
    "if(!window.fetch||!window.DOMParser||!window.Promise||!main){"
    "setTimeout(function(){location.replace(location.href);},PERIOD);return;}"
    "var failures=0,timer=0,busy=false,again=false,verdict=byId('ng-verdict'),"
    "shown=verdict?verdict.outerHTML:'';"
    "function byId(id,root){return (root||d).getElementById(id);}"
    "var details=byId('ng-details'),toggle=byId('ng-toggle'),theme=byId('ng-theme'),copy=byId('ng-copy');"
    "byId('ng-tools').hidden=false;copy.hidden=false;details.querySelector('summary').hidden=true;"
    "toggle.addEventListener('click',function(){details.open=!details.open;"
    "toggle.setAttribute('aria-expanded',details.open?'true':'false');"
    "if(details.open)details.scrollIntoView({block:'nearest'});});"
    "function setTheme(dark){d.documentElement.setAttribute('data-theme',dark?'dark':'light');"
    "theme.setAttribute('aria-label',dark?'Switch to light theme':'Switch to dark theme');"
    "byId('ng-moon').hidden=dark;byId('ng-sun').hidden=!dark;}"
    "setTheme(!!window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches);"
    "theme.addEventListener('click',function(){setTheme(!byId('ng-moon').hidden);});"
    "copy.addEventListener('click',function(){var text=byId('ng-diagnostics').textContent,"
    "manual=byId('ng-manual'),field=byId('ng-text'),label=byId('ng-copied');"
    "label.textContent='';manual.hidden=true;"
    "function select(){field.value=text;manual.hidden=false;field.focus();field.select();}"
    "try{if(!window.isSecureContext||!navigator.clipboard){select();return;}"
    "navigator.clipboard.writeText(text).then(function(){label.textContent='Copied.';},select);}"
    "catch(e){select();}});"
    "function selecting(node){var s=window.getSelection&&window.getSelection();"
    "return !!(s&&!s.isCollapsed&&node.contains(s.anchorNode));}"
    "function apply(next){var now=byId('ng-verdict'),incoming=byId('ng-verdict',next);"
    "if(!now||!incoming)throw new Error('layout');"
    "if(incoming.outerHTML!==shown){var before=now.getAttribute('data-state'),"
    "fresh=d.importNode(incoming,true),state=fresh.getAttribute('data-state'),"
    "heading=fresh.querySelector('h1'),say=byId('ng-announce');"
    "var growth=fresh.querySelector('.growth'),prior=now.querySelector('.growth');"
    "if(growth&&prior&&growth.dataset.pose!=='upright')growth.dataset.stage=prior.dataset.stage;"
    "shown=incoming.outerHTML;"
    "now.parentNode.replaceChild(fresh,now);d.title=next.title;"
    "if(say&&heading&&state!==before)say.textContent=heading.textContent;}"
    "var tech=byId('ng-tech-body'),techNext=byId('ng-tech-body',next);"
    "if(tech&&techNext&&!selecting(tech))tech.parentNode.replaceChild(d.importNode(techNext,true),tech);}"
    "function settle(ok){failures=ok?0:failures+1;var stale=failures>=STALE_AFTER,"
    "notice=byId('ng-offline'),wrap=byId('ng-checked-wrap'),at=byId('ng-checked');"
    "main.classList.toggle('is-stale',stale);if(notice)notice.hidden=!stale;"
    "if(ok&&wrap&&at){at.textContent=new Date().toLocaleTimeString();wrap.hidden=false;}}"
    "main.addEventListener('click',function(e){if(failures>=STALE_AFTER&&e.target.closest('.actions')){"
    "e.preventDefault();e.stopImmediatePropagation();}},true);"
    "function schedule(){if(again&&!busy){again=false;poll();return;}"
    "if(!timer&&!busy&&!d.hidden)timer=setTimeout(poll,PERIOD);}"
    "function poll(){timer=0;busy=true;"
    "var abort=window.AbortController?new AbortController():null,"
    "guard=abort?setTimeout(function(){abort.abort();},PERIOD-1000):0;"
    "fetch('/',{method:'GET',cache:'no-store',credentials:'omit',redirect:'error',"
    "headers:{'X-NodeGarden-Refresh':'1'},signal:abort?abort.signal:undefined}).then(function(response){"
    "var type=response.headers.get('Content-Type')||'';"
    "if(!response.ok||type.indexOf('text/html')!==0)throw new Error('status');"
    "return response.text();}).then(function(text){"
    "apply(new DOMParser().parseFromString(text,'text/html'));settle(true);"
    "}).catch(function(){settle(false);}).then(function(){"
    "clearTimeout(guard);busy=false;schedule();});}"
    "d.addEventListener('visibilitychange',function(){if(!d.hidden&&!timer&&!busy)poll();});"
    # D4.4.2.1: the Try again script asks for an immediate authoritative
    # re-read after the bridge answers; a poll in flight is followed by one.
    "d.addEventListener('ng-refresh',function(){if(busy){again=true;return;}"
    "clearTimeout(timer);timer=0;poll();});"
    "settle(true);schedule();})();"
)
PAGE_SCRIPT_HASH = base64.b64encode(hashlib.sha256(PAGE_SCRIPT.encode("utf-8")).digest()).decode(
    "ascii"
)


def content_security_policy(
    retry_script_hash: str | None = None, bridge: str | None = None,
) -> str:
    """Script: the inline scripts on the page, each pinned by hash. Connect:
    same origin for the page's own GET, plus -- only for a validated Host --
    the one retry bridge origin on that host. Artwork is inline data only."""
    scripts = f"'sha256-{PAGE_SCRIPT_HASH}'"
    if retry_script_hash:
        scripts += f" 'sha256-{retry_script_hash}'"
    connect = "'self'" + (f" {bridge}" if bridge else "")
    return (
        f"default-src 'none'; script-src {scripts}; connect-src {connect}; "
        "style-src 'unsafe-inline'; img-src data:; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )


# Every response except a page that offers the retry action.
CONTENT_SECURITY_POLICY = content_security_policy()


def retry_bridge_origin(host_header: str | None) -> str | None:
    """The bridge origin a page reached through ``host_header`` may call."""
    if retry_action is None or not retry_action.available():
        return None
    hostname = page_hostname(host_header)
    return retry_action.bridge_origin(hostname) if hostname else None


def page_policy(bridge: str | None) -> str:
    if bridge is None or retry_action is None:
        return CONTENT_SECURITY_POLICY
    return content_security_policy(retry_action.SCRIPT_HASH, bridge)


def _technical_rows(
    document: dict[str, Any],
    view: dict[str, str],
    network_observation: Any | None,
) -> list[str]:
    appliance = document["appliance"]
    reason = document["reason"]
    rows = [
        _row("Status record", _e(_summary(document))),
        _row(
            "First-boot state",
            f"{_e(PRESENTATION_LABELS[view['state']])} <code>{_e(view['state'])}</code>",
        ),
        _row("Authoritative state", f"<code>{_e(document['state'])}</code>"),
    ]
    if reason is not None:
        rows.append(
            _row(
                "Reason",
                f"{_e(REASON_TEXT.get(reason, 'Reported problem.'))} <code>{_e(reason)}</code>",
            )
        )
    rows.append(_row("Action needed", _e(ACTION_TEXT.get(document["action_required"], "Not known yet"))))
    rows.append(_row("Data safety", _e(DATA_SAFE_TEXT.get(document["data_safe"], "Unknown"))))
    retry = RETRY_TEXT.get(document["retryable"])
    if retry is not None:
        rows.append(_row("Trying again", _e(retry)))
    if view["state"] == PRESENTATION_RETRYABLE:
        rows.append(_row("Automatic retry", _e(AUTOMATIC_RETRY_TEXT)))
    if appliance.get("updated_utc"):
        rows.append(_row("Record published", _e(_when(appliance["updated_utc"]))))
    rows.append(_row("Observed by this page", _e(_when(document["observed_utc"]))))
    rows.append(
        _row(
            "Live check",
            f"{_e(LIVE_CHECK_TEXT)} <code>live_verified: "
            f"{'true' if document['live_verified'] else 'false'}</code>",
        )
    )
    rows.append(_row("Resolved from", f"<code>{_e(document['resolved_from'])}</code>"))
    rows.append(_row("Record origin", f"<code>{_e(appliance.get('origin'))}</code>"))
    rows.append(_row("Record source", f"<code>{_e(appliance.get('source'))}</code>"))
    if network_observation is not None:
        if network_observation.valid:
            rows.append(
                _row(
                    "Network observation",
                    f"<code>{_e(network_observation.state)} "
                    f"reason={_e(network_observation.reason)}</code>",
                )
            )
        elif network_observation.error != "absent":
            rows.append(
                _row(
                    "Network observation",
                    f"Ignored (<code>{_e(network_observation.error)}</code>)",
                )
            )
    if appliance.get("detail") is not None:
        rows.append(_row("Record detail", f"<code>{_e(appliance['detail'])}</code>"))
    history = appliance.get("history")
    if history:
        rows.append(
            _row(
                "Earlier record (not current)",
                f"<code>{_e(history.get('state'))}</code> at {_e(_when(history.get('updated_utc')))}",
            )
        )
    derived = document["evidence"]["derived"]
    if derived is not None:
        rows.append(_row("Derivation", f"<code>{_e(derived['derivation'])}</code>"))
    unit = document["evidence"]["converge_unit"]
    if unit is not None:
        rows.append(
            _row(
                "Setup service",
                "<code>"
                + _e(
                    f"{unit['active_state']}/{unit['sub_state']} "
                    f"result={unit['result']} exit={unit['exec_main_status']}"
                )
                + "</code>",
            )
        )
    notes = list(appliance.get("notes") or []) + document["evidence"]["notes"]
    if notes:
        rows.append(_row("Notes", "<code>" + _e(" ".join(notes)) + "</code>"))
    rows.append(_row("Boot id", f"<code>{_e(document['boot_id'])}</code>"))
    return rows


def render_page(
    document: dict[str, Any],
    network_observation: Any | None = None,
    open_url: str = "http://nodegarden.local/",
    bridge: str | None = None,
    *,
    refresh: bool = False,
) -> str:
    """Render the human page from the ``/api/status`` document, so the page can
    never say something the API does not.

    ``bridge`` is the validated retry bridge origin (``retry_bridge_origin``)
    or None. Without it the page carries no retry action at all."""
    # Only the verdict and diagnostics are replaced on a poll. Keep all ten
    # WebPs in the original document instead of transferring them every 5 s.
    artwork = "" if refresh else GROWTH_STYLE
    view = presentation(document, network_observation)
    retry = retry_action if bridge is not None else None
    state = view["state"]
    actions = ""
    if retry is not None and state == PRESENTATION_RETRYABLE and retry.eligible(document):
        # Advisory only. The helper checks again against fresh evidence.
        actions = retry.BUTTON
    ready = state == PRESENTATION_READY
    if ready:
        actions = f'<a class="open" href="{_e(open_url)}">Open NodeGarden</a>'
    caution = f'<p class="caution">{_e(view["caution"])}</p>' if view["caution"] else ""
    intervention = state in (PRESENTATION_NETWORK, PRESENTATION_RETRYABLE, PRESENTATION_TERMINAL) or (
        state == PRESENTATION_CONVERGING
        and (document["reason"] == "network_unavailable" or document["action_required"] == "required")
    )
    guidance = ""
    if intervention:
        guidance = (
            '<div class="card"><h2>What to do</h2>'
            f'<p class="guidance">{_e(view["guidance"])}</p>'
            f'<div class="actions">{actions}</div></div>'
        )
    elif ready:
        guidance = f'<div class="actions">{actions}</div>'
    footer = "A record from startup, not a live health check." if ready else "This page updates automatically."
    verdict = (
        f'<section class="verdict" id="ng-verdict" data-state="{_e(state)}" '
        f'data-tone="{_e(view["tone"])}" aria-labelledby="ng-title">'
        f'{_growth(state)}'
        '<div class="message"><div class="hero">'
        f'<h1 id="ng-title">{_e(view["heading"])}</h1>'
        f'<p class="lead">{_e(view["summary"])}</p></div>'
        f'{caution}{guidance}<p class="foot">{footer}</p></div></section>'
    )
    rows = _technical_rows(document, view, network_observation)
    if not intervention:
        rows.append(_row("Guidance", _e(view["guidance"])))
    if state in (PRESENTATION_STARTING, PRESENTATION_CONVERGING) and document["reason"] is not None:
        rows.append(_row("Startup so far", _e(REASON_HUMAN.get(document["reason"], ""))))
    # Avoid copying any free text from device records, logs or notes.
    fields = ("observed_utc", "boot_id", "state", "reason", "action_required", "retryable",
              "data_safe", "resolved_from", "live_verified")
    diagnostics = json.dumps({key: document[key] for key in fields}, indent=2, ensure_ascii=True)
    chevron = _icon("m6 9 6 6 6-6")
    moon = _icon("M20.99 12.4A9 9 0 0 1 11.6 3 9 9 0 1 0 20.99 12.4Z")
    sun = _icon("M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5")
    copy = _icon("M9 9h12v12H9zM6 15H3V3h12v3")
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="color-scheme" content="light dark">\n'
        f'<noscript><meta http-equiv="refresh" content="{REFRESH_SECONDS}"></noscript>\n'
        f"<title>{_e(view['label'])} · NodeGarden</title>\n"
        f"{FAVICON}\n"
        f"<style>{PAGE_STYLE}{artwork}</style>\n</head>\n<body>\n"
        f'<header><p class="brand">{BRAND_MARK}{BRAND_WORDMARK}<span class="sr">NodeGarden</span></p>'
        '<div class="tools" id="ng-tools" hidden>'
        '<button type="button" id="ng-toggle" aria-controls="ng-details" aria-expanded="false">'
        f'Technical details{chevron}</button>'
        '<button type="button" class="theme" id="ng-theme" aria-label="Switch theme">'
        f'<span id="ng-moon">{moon}</span><span id="ng-sun">{sun}</span></button></div></header>\n'
        f"<main>\n{verdict}\n"
        + (f"{retry.NOTE}\n" if retry is not None else "")
        + '<p class="notice" id="ng-offline" role="status" hidden>'
        "We lost touch with your hub. This page keeps checking. "
        "The status above may be out of date.</p>\n"
        '<details class="tech" id="ng-details"><summary>Technical details</summary>'
        '<details class="tech"><summary>Startup assessment</summary>'
        f'<div id="ng-tech-body"><dl>{"".join(rows)}</dl>'
        f'<pre id="ng-diagnostics" hidden>{_e(diagnostics)}</pre></div></details>'
        '<button type="button" class="copy" id="ng-copy" hidden>'
        f'{copy}Copy diagnostics</button> <span id="ng-copied" role="status"></span>'
        '<label id="ng-manual" hidden>Select the text and copy it by hand.'
        '<textarea id="ng-text" readonly rows="8"></textarea></label>'
        '<p id="ng-checked-wrap" hidden>Last checked <span id="ng-checked"></span></p></details>\n'
        '<p class="sr" id="ng-announce" aria-live="polite"></p>\n'
        "</main>\n"
        f"<script>{PAGE_SCRIPT}</script>\n"
        + (f"<script>{retry.SCRIPT}</script>\n" if retry is not None else "")
        + "</body>\n</html>\n"
    )


# ── HTTP ───────────────────────────────────────────────────────


class BootstrapRequestHandler(BaseHTTPRequestHandler):
    """GET and HEAD on three fixed routes. Nothing else does anything."""

    protocol_version = "HTTP/1.0"
    timeout = REQUEST_TIMEOUT_SECONDS
    collector: Any = None
    network_reader: Any = None

    def version_string(self) -> str:
        return SERVICE_NAME

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # No per-request logging: an unauthenticated LAN surface that logs
        # each request is a journal-fill vector.
        return

    def do_GET(self) -> None:
        self._serve(head=False)

    def do_HEAD(self) -> None:
        self._serve(head=True)

    def __getattr__(self, name: str) -> Any:
        # Every method other than GET and HEAD: 405, never dispatched further.
        if name.startswith("do_"):
            return self._method_not_allowed
        raise AttributeError(name)

    def _method_not_allowed(self) -> None:
        self._send(
            HTTPStatus.METHOD_NOT_ALLOWED,
            TEXT_TYPE,
            b"405 Method Not Allowed\n",
            head=False,
            extra=(("Allow", ALLOW),),
        )

    def _serve(self, *, head: bool) -> None:
        try:
            route = urlsplit(self.path).path
        except ValueError:
            route = None
        policy = CONTENT_SECURITY_POLICY
        try:
            if route == "/health":
                status, content_type, body = HTTPStatus.OK, JSON_TYPE, HEALTH_BODY
            elif route == "/api/status":
                document = status_document(self.collector.collect())
                status, content_type, body = HTTPStatus.OK, JSON_TYPE, encode_json(document)
            elif route == "/":
                document = status_document(self.collector.collect())
                observation = self.network_reader.collect()
                # A repeated Host is ambiguous: no retry action for it.
                hosts = self.headers.get_all("Host") or []
                bridge = retry_bridge_origin(hosts[0] if len(hosts) == 1 else None)
                status, content_type = HTTPStatus.OK, HTML_TYPE
                body = render_page(
                    document,
                    observation,
                    normal_ui_url(self.headers.get("Host")),
                    bridge,
                    refresh=self.headers.get("X-NodeGarden-Refresh") == "1",
                ).encode("utf-8")
                policy = page_policy(bridge)
            else:
                status, content_type, body = HTTPStatus.NOT_FOUND, TEXT_TYPE, b"404 Not Found\n"
        except Exception:
            # Never a traceback to the client.
            status, content_type, body = (
                HTTPStatus.INTERNAL_SERVER_ERROR, TEXT_TYPE, b"500 Internal Server Error\n",
            )
            policy = CONTENT_SECURITY_POLICY
        self._send(status, content_type, body, head=head, policy=policy)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        # Replaces the stdlib error page: fixed text, no request echo, and the
        # same headers as every other response.
        try:
            phrase = HTTPStatus(code).phrase
        except ValueError:
            phrase = "Error"
        self.close_connection = True
        head = getattr(self, "command", None) == "HEAD"
        self._send(code, TEXT_TYPE, f"{code} {phrase}\n".encode("ascii"), head=head)

    def _send(
        self,
        status: int,
        content_type: str,
        body: bytes,
        *,
        head: bool,
        extra: tuple[tuple[str, str], ...] = (),
        policy: str = CONTENT_SECURITY_POLICY,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", policy)
        for name, value in extra:
            self.send_header(name, value)
        self.end_headers()
        if not head:
            self.wfile.write(body)


class BootstrapHTTPServer(ThreadingHTTPServer):
    """A threading server with a hard cap on concurrent requests."""

    daemon_threads = True
    block_on_close = False
    allow_reuse_address = True

    def __init__(
        self,
        address: tuple[str, int],
        handler: type[BaseHTTPRequestHandler],
        max_concurrent: int = MAX_CONCURRENT_REQUESTS,
    ) -> None:
        self._slots = threading.BoundedSemaphore(max_concurrent)
        super().__init__(address, handler)

    def server_bind(self) -> None:
        # HTTPServer.server_bind calls socket.getfqdn(), a resolver lookup that
        # can stall for seconds on an early-boot device with no DNS. Bind only.
        TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = port

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request: Any, client_address: Any) -> None:
        # A client that disconnects mid-response is not worth a traceback in
        # the journal, and a traceback per request is the journal-fill vector.
        return


def make_server(
    collector: Any,
    host: str = BIND_HOST,
    port: int = BIND_PORT,
    network_reader: Any | None = None,
) -> BootstrapHTTPServer:
    if network_reader is None:
        network_reader = network.Reader()
    handler = type(
        "BoundBootstrapRequestHandler",
        (BootstrapRequestHandler,),
        {"collector": collector, "network_reader": network_reader},
    )
    return BootstrapHTTPServer((host, port), handler)


def main() -> int:
    server = make_server(evidence.Collector())
    print(
        f"{SERVICE_NAME}: serving read-only status on {BIND_HOST}:{server.server_port}",
        file=sys.stderr,
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
