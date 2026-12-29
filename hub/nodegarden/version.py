"""NodeGarden Hub application version.

One source of truth: the release version the installer pinned. install.sh
reads the repository's root VERSION file, writes NODEGARDEN_VERSION into
.env, and Compose hands it to this container — so the version the Hub
reports is the version that was installed.

This is the Hub (application) version. It is NOT the ESP32 firmware version:
that one is carried by the firmware manifest and reported per node.
"""

import os

UNKNOWN_VERSION = "unknown"


def hub_version() -> str:
    """The running Hub's release version, or "unknown" if it was not pinned."""
    return (os.environ.get("NODEGARDEN_VERSION") or "").strip() or UNKNOWN_VERSION
