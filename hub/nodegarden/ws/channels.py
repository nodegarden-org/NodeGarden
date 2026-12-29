"""
WebSocket channel validation.

Eight channel types (from api_endpoints.md):
  nodes                  — global, node lifecycle
  gardens                — global, garden/system topology lifecycle
  alerts                 — global, alert events
  data:{node_id}         — per-node sensor readings
  commands:{node_id}     — per-node command status
  calibration:{node_id}  — per-node calibration session
  camera:{node_id}       — per-node camera events
  flash:{session_id}     — per flash session

Exact-match subscriptions only — no wildcards in Phase 1.
"""

import re

# Global channels (no scope suffix)
GLOBAL_CHANNELS = {"nodes", "gardens", "alerts"}

# Scoped channel prefixes (require :id suffix)
SCOPED_PREFIXES = {"data", "commands", "calibration", "camera", "flash"}

# Valid ID pattern: alphanumeric + underscore, reasonable length
_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_]{1,64}$")


def validate_channel(channel: str) -> bool:
    """Check if a channel name is valid.

    Returns True for valid channels, False for invalid.
    Invalid channels are silently ignored per spec.
    """
    if not isinstance(channel, str) or not channel:
        return False

    if channel in GLOBAL_CHANNELS:
        return True

    if ":" not in channel:
        return False

    prefix, _, scope_id = channel.partition(":")
    if prefix not in SCOPED_PREFIXES:
        return False

    return bool(_ID_PATTERN.match(scope_id))
