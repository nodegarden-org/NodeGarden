"""
MQTT topic parser and router.

Parses incoming MQTT topics into structured route information.
Determines whether a message is a measurement, status ack,
camera notification, or discovery/onboarding message.

Topic patterns (from HUB_CONTRACT_EXTRACTION.md):
  nodegarden/{node_id}/{measurement_id}          → measurement/error/calibration/bare
  nodegarden/{node_id}/status                     → command ack
  nodegarden/{node_id}/camera                     → camera notification
  nodegarden/{node_id}/runtime_status             → provisioned runtime status
  nodegarden/unprovisioned/{node_id}/hardware_info → discovery
  nodegarden/unprovisioned/{node_id}/status        → onboarding ack
"""

from dataclasses import dataclass
from enum import Enum


class TopicType(Enum):
    MEASUREMENT = "measurement"
    STATUS = "status"
    CAMERA = "camera"
    RUNTIME_STATUS = "runtime_status"
    DISCOVERY = "discovery"
    ONBOARDING_STATUS = "onboarding_status"
    UNKNOWN = "unknown"


# Reserved topic suffixes — not measurement_ids
_RESERVED_SUFFIXES = {"status", "camera", "runtime_status", "cmd"}


@dataclass(frozen=True)
class ParsedTopic:
    topic_type: TopicType
    node_id: str
    measurement_id: str | None = None
    is_unprovisioned: bool = False


def parse_topic(topic: str) -> ParsedTopic | None:
    """Parse an MQTT topic into structured route information.

    Returns None for topics that don't match any known pattern
    (Level 1 envelope failure — log and skip).
    """
    parts = topic.split("/")

    if not parts or parts[0] != "nodegarden":
        return None

    # 4-segment: nodegarden/unprovisioned/{node_id}/{suffix}
    if len(parts) == 4 and parts[1] == "unprovisioned":
        node_id = parts[2]
        suffix = parts[3]

        if suffix == "hardware_info":
            return ParsedTopic(
                topic_type=TopicType.DISCOVERY,
                node_id=node_id,
                is_unprovisioned=True,
            )
        if suffix == "status":
            return ParsedTopic(
                topic_type=TopicType.ONBOARDING_STATUS,
                node_id=node_id,
                is_unprovisioned=True,
            )
        return None

    # 3-segment: nodegarden/{node_id}/{suffix}
    if len(parts) == 3:
        node_id = parts[1]
        suffix = parts[2]

        # Skip if node_id looks like "unprovisioned" — handled above
        if node_id == "unprovisioned":
            return None

        if suffix == "status":
            return ParsedTopic(
                topic_type=TopicType.STATUS,
                node_id=node_id,
            )
        if suffix == "camera":
            return ParsedTopic(
                topic_type=TopicType.CAMERA,
                node_id=node_id,
            )
        if suffix == "runtime_status":
            return ParsedTopic(
                topic_type=TopicType.RUNTIME_STATUS,
                node_id=node_id,
            )
        if suffix in _RESERVED_SUFFIXES:
            return None

        # Everything else is a measurement topic
        return ParsedTopic(
            topic_type=TopicType.MEASUREMENT,
            node_id=node_id,
            measurement_id=suffix,
        )

    return None
