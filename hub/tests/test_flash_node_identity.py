"""node_id derived from a MAC, bound to the firmware that derives it.

The flash page reads the MAC during esptool's connect handshake so it can wait
for *that* node afterwards rather than for whichever node turns up next. The
rule for turning a MAC into a node id belongs to the firmware; this is a
mirror of it, and a mirror that is allowed to drift is worse than no mirror —
the page would wait forever for a node that never existed under that id.

So the rule is pinned to firmware/src/core/node_identity.cpp directly, the
same way the NVS schema is pinned to nvs_store.cpp.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from nodegarden.flash.node_identity import NODE_ID_MAC_BYTES, derive_node_id

REPO_ROOT = Path(__file__).resolve().parents[2]
NODE_IDENTITY_CPP = (
    REPO_ROOT / "firmware" / "src" / "core" / "node_identity.cpp")


@pytest.mark.parametrize("mac,node_id", [
    # The real test hardware.
    ("5c:cf:7f:90:72:3c", "90723c"),
    ("5C:CF:7F:90:72:3C", "90723c"),
    ("5ccf7f90723c", "90723c"),
    ("5c-cf-7f-90-72-3c", "90723c"),
    ("00:00:00:00:00:00", "000000"),
    ("ff:ff:ff:ab:cd:ef", "abcdef"),
])
def test_node_id_is_the_last_three_mac_bytes(mac, node_id):
    assert derive_node_id(mac) == node_id


@pytest.mark.parametrize("value", [
    None, "", "not-a-mac", "5c:cf:7f:90:72", "5c:cf:7f:90:72:3c:ff",
    "zz:cf:7f:90:72:3c", 12345,
])
def test_anything_that_is_not_a_mac_yields_nothing(value):
    """Better no id than a plausible one built out of garbage."""
    assert derive_node_id(value) is None


@pytest.mark.skipif(not NODE_IDENTITY_CPP.exists(),
                    reason="firmware checkout not present")
def test_the_rule_matches_the_firmware_that_owns_it():
    """Bind this mirror to node_identity.cpp rather than to a memory of it."""
    source = NODE_IDENTITY_CPP.read_text()

    fmt = re.search(r'snprintf\(idbuf,\s*sizeof\(idbuf\),\s*"([^"]+)"'
                    r'([^;]*)\);', source)
    assert fmt is not None, "could not find the node id derivation in firmware"

    specifier, arguments = fmt.group(1), fmt.group(2)
    assert specifier == "%02x" * NODE_ID_MAC_BYTES, (
        f"firmware formats the node id as {specifier!r}; the hub mirror "
        f"assumes {NODE_ID_MAC_BYTES} lower-case hex bytes")

    indices = [int(i) for i in re.findall(r"mac\[(\d+)\]", arguments)]
    assert indices == [3, 4, 5], (
        f"firmware builds the node id from mac{indices}; the hub mirror takes "
        "the last three bytes")

    assert "ESP_MAC_WIFI_STA" in source, (
        "the id comes from the factory WiFi station MAC, which is what "
        "esptool reads during the flash handshake")
