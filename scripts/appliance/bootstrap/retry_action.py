"""The first-boot page's "Try again" action -- D4.4.2.1, presentation only.

Everything the port-8090 page knows about asking for a retry lives here, and
none of it is authority:

* ADVISORY ELIGIBILITY. Whether to show the button is decided by the qualified
  D4.3.1 helper's own PURE predicates, ``status_decision`` and
  ``unit_decision``, loaded from the installed helper by explicit sibling path
  (``<root>/recovery/``, beside ``<root>/bootstrap/``). They are applied to the
  evidence the page already collected. Nothing else of the helper is ever
  called: not ``authorize``, ``dispatch``, ``run`` or anything that reads the
  limiter or asks systemd for anything. The helper's bytes are not changed by this.
  If the helper cannot be loaded, the button is never shown.

  Advisory only: the page's evidence may be seconds old, and the helper
  re-decides from fresh evidence when the request arrives. A button that is
  shown is a hint, never a promise; a button that is hidden costs nothing,
  because automatic retry continues either way.

* THE BRIDGE ORIGIN. The page talks to the separate retry bridge on port 8091
  of the host it was itself reached through. This module turns an already
  validated page hostname into that one origin, for the CSP and the script.

* THE BUTTON AND ITS SCRIPT. A second inline script, pinned by hash like the
  first. It POSTs the empty JSON object with the bridge's fixed header, reports
  only what the bridge answered, and asks the page to re-read its own
  authoritative status. It never renders a state of its own.

This module runs no command, reads no file other than the helper source it
loads, and changes nothing on disk.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

# The installed layout mirrors the repository: <root>/bootstrap/ beside
# <root>/recovery/, where the D4.3.1 helper lives.
HELPER_PATH = Path(__file__).resolve().parent.parent / "recovery" / "retry_convergence.py"
HELPER_MODULE_NAME = "nodegarden_appliance_bootstrap_retry_predicates"

# The only helper names this module may touch. Tests hold the source to it.
PURE_PREDICATES = ("status_decision", "unit_decision", "UnitState")

PAGE_PORT = 8090
BRIDGE_PORT = 8091
BRIDGE_PATH = "/api/retry"
REQUEST_HEADER = "X-NodeGarden-Request"
REQUEST_HEADER_VALUE = "retry-convergence"

# What the evidence must say before the helper's predicates are even asked.
RESOLVED_FROM_RECORD = "status_record"
ORIGIN_VOLATILE = "volatile"

BUTTON_TEXT = "Try again"
ACCEPTED_TEXT = "Trying again…"
LIMITED_TEXT = "NodeGarden is already trying again."
FAILED_TEXT = (
    "Couldn't request a retry right now. NodeGarden will still try again automatically."
)


def _load_helper() -> Any:
    """The D4.3.1 helper module, by explicit path. Raises on failure.

    Importing it only defines functions and constants; it reads nothing and
    runs nothing at import time.
    """
    spec = importlib.util.spec_from_file_location(HELPER_MODULE_NAME, HELPER_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {HELPER_PATH}")
    module = importlib.util.module_from_spec(spec)
    # Registered before exec_module: @dataclass resolves annotations through
    # sys.modules[cls.__module__].
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
        for name in PURE_PREDICATES:
            if not hasattr(module, name):
                raise ImportError(f"helper lacks {name}")
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    return module


try:
    _helper: Any = _load_helper()
except Exception:
    _helper = None


def available() -> bool:
    return _helper is not None


def eligible(document: dict[str, Any]) -> bool:
    """Would the helper, given this page's evidence, currently ALLOW?

    Only a current-boot volatile record can say so -- the one tier the helper
    reads -- and only while the convergence unit is waiting for its automatic
    retry. Any doubt is False.
    """
    if _helper is None:
        return False
    try:
        if document.get("resolved_from") != RESOLVED_FROM_RECORD:
            return False
        appliance = document["appliance"]
        boot_id = document.get("boot_id")
        # status.resolve takes a volatile record only when its BOOT_ID is the
        # live boot id, so the record's boot id is this one.
        if appliance.get("origin") != ORIGIN_VOLATILE or not boot_id:
            return False
        record = SimpleNamespace(
            boot_id=boot_id,
            state=appliance["state"],
            retryable=appliance["retryable"],
            source=appliance["source"],
            reason=appliance["reason"],
            action_required=appliance["action_required"],
        )
        if not _helper.status_decision(record, boot_id).allow:
            return False
        unit = document["evidence"]["converge_unit"]
        if unit is None:
            return False
        state = _helper.UnitState(
            load_state=unit["load_state"],
            active_state=unit["active_state"],
            sub_state=unit["sub_state"],
            result=unit["result"],
            exec_main_status=unit["exec_main_status"],
        )
        return bool(_helper.unit_decision(state).allow)
    except Exception:
        return False


def bridge_origin(page_hostname: str) -> str:
    """The retry bridge on the host the page was reached through.

    ``page_hostname`` must already be the bootstrap service's validated,
    lower-cased hostname; this adds only the fixed scheme and port.
    """
    return f"http://{page_hostname}:{BRIDGE_PORT}"


BUTTON = f'<button type="button" class="retry" id="ng-retry">{BUTTON_TEXT}</button>'
# Outside the swapped verdict region, so an in-place refresh does not erase
# what the bridge answered. tabindex=-1: focus can land here when the button
# it replaced disappears.
NOTE = '<p class="notice" id="ng-retry-note" role="status" tabindex="-1" hidden></p>'


def _js_string(text: str) -> str:
    """A single-quoted ASCII JavaScript literal for fixed copy."""
    out = []
    for char in text:
        if char in "\\'":
            out.append("\\" + char)
        elif " " <= char <= "~":
            out.append(char)
        else:
            out.append(f"\\u{ord(char):04x}")
    return "'" + "".join(out) + "'"


# The retry script. Progressive enhancement: without fetch it does nothing,
# and the button stays hidden (CSS shows .retry only under .ng-can-retry).
# Clicks are delegated from <main> because the in-place refresh replaces the
# verdict region, button included. Every outcome ends in the page re-reading
# its own authoritative status or in a short note; none renders a state.
SCRIPT = (
    "(function(){'use strict';"
    "var d=document,main=d.querySelector('main'),note=d.getElementById('ng-retry-note');"
    "if(!window.fetch||!window.Promise||!main||!note||!Element.prototype.closest)return;"
    f"var URL='http://'+location.hostname+':{BRIDGE_PORT}{BRIDGE_PATH}',"
    f"BUSY={_js_string(ACCEPTED_TEXT)},LIMITED={_js_string(LIMITED_TEXT)},"
    f"FAILED={_js_string(FAILED_TEXT)},"
    "inflight=false,accepted='',restore=0,focused=false,seen=verdict();"
    "function verdict(){return d.getElementById('ng-verdict');}"
    "function state(){var v=verdict();return v?v.getAttribute('data-state')||'':'';}"
    "function say(text){note.textContent=text;note.hidden=!text;}"
    "function refresh(){try{d.dispatchEvent(new CustomEvent('ng-refresh'));}catch(e){}}"
    "function release(button){clearTimeout(restore);restore=0;"
    "if(d.contains(button)){button.disabled=false;button.removeAttribute('aria-busy');}}"
    "function settle(button,status){inflight=false;"
    "if(status===202){accepted=state();say(BUSY);"
    "restore=setTimeout(function(){accepted='';say('');release(button);},60000);refresh();return;}"
    "release(button);"
    "if(status===409){say('');refresh();}"
    "else if(status===429){say(LIMITED);}"
    "else{say(FAILED);}}"
    "d.documentElement.classList.add('ng-can-retry');"
    "main.addEventListener('click',function(event){"
    "var button=event.target&&event.target.closest?event.target.closest('#ng-retry'):null;"
    "if(!button||button.disabled||inflight)return;"
    "inflight=true;focused=d.activeElement===button;"
    "button.disabled=true;button.setAttribute('aria-busy','true');say('');"
    "var abort=window.AbortController?new AbortController():null,"
    "guard=abort?setTimeout(function(){abort.abort();},45000):0;"
    "fetch(URL,{method:'POST',mode:'cors',cache:'no-store',credentials:'omit',"
    "redirect:'error',referrerPolicy:'no-referrer',"
    f"headers:{{'Content-Type':'application/json','{REQUEST_HEADER}':'{REQUEST_HEADER_VALUE}'}},"
    "body:'{}',signal:abort?abort.signal:undefined})"
    ".then(function(response){return response.status;},function(){return 0;})"
    ".then(function(status){clearTimeout(guard);settle(button,status);});});"
    "if(window.MutationObserver)new MutationObserver(function(){"
    "var now=verdict();if(now===seen)return;seen=now;"
    "if(focused&&!note.hidden&&(!d.activeElement||d.activeElement===d.body))note.focus();"
    "focused=false;"
    "if(accepted&&now&&now.getAttribute('data-state')===accepted&&!now.querySelector('#ng-retry'))return;"
    "if(accepted||!inflight){accepted='';clearTimeout(restore);restore=0;say('');}"
    "}).observe(main,{childList:true});"
    "})();"
)
SCRIPT_HASH = base64.b64encode(hashlib.sha256(SCRIPT.encode("utf-8")).digest()).decode("ascii")
