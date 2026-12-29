"""node_id, derived from a factory MAC.

The firmware owns this rule. `firmware/src/core/node_identity.cpp` builds the
id a node announces itself with from the last three bytes of its WiFi station
factory MAC, lower-case hex, no separators:

    5c:cf:7f:90:72:3c   ->   90723c

The hub normally never has to compute it — the id arrives in the MQTT topic a
node publishes on. Flashing is the one moment it comes up beforehand: esptool
reads the MAC during the connect handshake, which lets the flash page wait for
*that* node afterwards instead of for whichever node happens to appear next.

This is a mirror of firmware truth, and mirrors rot. A test binds it back to
node_identity.cpp, the same way the NVS schema is bound, so the rule cannot be
changed on one side alone.
"""

from __future__ import annotations

import re

# 6 bytes, optionally separated by ':' or '-'.
_MAC = re.compile(
    r"^([0-9a-fA-F]{2})[:-]?([0-9a-fA-F]{2})[:-]?([0-9a-fA-F]{2})[:-]?"
    r"([0-9a-fA-F]{2})[:-]?([0-9a-fA-F]{2})[:-]?([0-9a-fA-F]{2})$"
)

# How many trailing MAC bytes make up the id.
NODE_ID_MAC_BYTES = 3


def derive_node_id(mac: str | None) -> str | None:
    """The node id an ESP32 with this factory MAC will announce.

    Returns None for anything that is not a six-byte MAC, rather than a
    plausible-looking id built from garbage — a wrong id here would make the
    flash page wait forever for a node that never existed.
    """
    if not isinstance(mac, str):
        return None
    match = _MAC.match(mac.strip())
    if match is None:
        return None
    return "".join(match.groups()[-NODE_ID_MAC_BYTES:]).lower()


def valid_target(intent: str | None, node_id: str | None) -> bool:
    """Only a new install may proceed without an expected identity."""
    if intent == "install":
        return node_id is None
    return (intent == "reinstall" and isinstance(node_id, str)
            and re.fullmatch(r"[0-9a-fA-F]{6}", node_id) is not None)


def matches_reinstall(node_id: str | None, mac: str | None) -> bool:
    """Require a real unicast station address and the firmware's exact id.

    The hub stores the node id, not the full factory MAC. USB bridge serial
    numbers are neither that MAC nor evidence of the board behind the bridge.
    """
    if not valid_target("reinstall", node_id):
        return False
    actual = derive_node_id(mac)
    if actual is None or actual != node_id.lower():
        return False
    address = mac.strip().replace(":", "").replace("-", "")
    return address != "000000000000" and not (int(address[:2], 16) & 1)
