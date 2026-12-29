"""Named OTA operation policy values.

Every timeout and bound the OTA operation model uses is defined here, once.
The SQL schema (migration 018) carries only structural rules — which state
needs which evidence — and never one of these numbers, so changing a policy
value never needs a migration.

The timeout defaults are **provisional** (approved for H3-B as defaults, not
qualified): they come from the H3-B0 design review and have not been measured
against real nodes. ``OtaPolicy`` is a frozen dataclass so tests, and later a
qualified configuration, can pass other values without editing module state.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OtaPolicy:
    # A queued operation may wait this long for its first dispatch and the
    # node's acceptance. It is the transport row's expires_at.
    queued_dispatch_ttl_seconds: int = 24 * 60 * 60
    # From the node's acceptance to its report that the new image is written,
    # verified and selected for boot.
    download_install_seconds: int = 15 * 60
    # From that report to the new image confirming itself after reboot.
    reboot_confirm_seconds: int = 10 * 60
    # The confirmed boot must stay observably healthy at least this long ...
    health_minimum_seconds: int = 60
    # ... within this window after confirmation, or the outcome is unknown.
    health_observation_window_seconds: int = 10 * 60
    # Repeated observations of the confirmed boot running the bound identity
    # (one timestamped version value is not health evidence).
    health_minimum_observations: int = 2
    # After a hub restart the hub was not listening; it does not let a phase
    # deadline fire until it has had this long to receive late evidence.
    post_restart_grace_seconds: int = 5 * 60

    # The application slot of the current partition table (ota_0/ota_1 are
    # 0x140000 each, firmware/partitions.csv). An artifact larger than this
    # cannot be installed by any node of the current target.
    app_slot_max_bytes: int = 0x140000

    # The firmware target the hub's firmware store holds the release line of
    # (firmware_targets/esp32, seed_firmware_store's default). A policy fact
    # about this hub's release contract — uploaded artifacts carry no target.
    store_release_target: str = "esp32"

    # Evidence bounds: the size of one event's stored detail, and how many
    # events that changed nothing (duplicates, out-of-order, late) one
    # operation keeps. Events that change state are always recorded.
    event_detail_max_bytes: int = 1024
    events_per_operation_max: int = 64


DEFAULT_POLICY = OtaPolicy()
