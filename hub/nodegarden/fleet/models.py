"""Frozen Alpha response models for the Fleet read model."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FleetIdentity(FrozenModel):
    display_name: str | None
    fallback_label: str
    hardware_label: str | None
    board_profile_id: str | None = None
    board_identity_source: Literal["reported", "manual", "unknown"] = "unknown"


class FleetPlacement(FrozenModel):
    scope: Literal["system", "garden_wide", "unplaced"]
    garden_id: str | None
    garden_name: str | None
    system_id: str | None
    system_name: str | None

    @model_validator(mode="after")
    def validate_scope(self):
        if self.scope == "unplaced" and any(
            value is not None
            for value in (
                self.garden_id, self.garden_name, self.system_id, self.system_name
            )
        ):
            raise ValueError("unplaced Fleet items cannot carry placement")
        if self.scope == "garden_wide" and (
            self.garden_id is None or self.system_id is not None
        ):
            raise ValueError("garden_wide requires a garden and no system")
        if self.scope == "system" and (
            self.garden_id is None or self.system_id is None
        ):
            raise ValueError("system placement requires garden and system")
        return self


class ExpectedContact(FrozenModel):
    sleep_schedule: Literal["expected", "not_expected", "unknown"]
    sleep_phase: Literal["awake", "sleeping", "unknown"]


class TechnicalContext(FrozenModel):
    power_policy: Literal["wired", "battery", "backup"] | None
    battery_percent: float | None
    last_contact_at: datetime | None
    connectivity_status: Literal["online", "stale", "offline", "unknown"] | None
    expected_contact: ExpectedContact
    fw_version: str | None = None


class SetupProjection(FrozenModel):
    stage: Literal[
        "discovered",
        "awaiting_configuration",
        "config_sending",
        "config_awaiting_confirmation",
        "config_rejected",
        "awaiting_placement",
    ]
    severity: Literal["info", "warning"]
    title: str
    detail: str


class FleetReason(FrozenModel):
    code: Literal[
        "safe_mode",
        "no_contact",
        "all_measurements_failed",
        "config_rejected",
        "contact_stale",
        "applied_coverage_unknown",
        "expected_measurements_unavailable",
        "assessment_unavailable",
        "connectivity_unknown",
        "awaiting_first_readings",
        "firmware_unknown",
        "firmware_outdated",
    ]
    severity: Literal["info", "warning", "error"]
    title: str
    detail: str
    count: int | None = Field(default=None, ge=0)
    evidence_tab: Literal["readings", "config", "node-info"] | None


class OperatorVerdict(FrozenModel):
    needs_attention: bool
    primary_reason: FleetReason | None
    secondary_reasons: list[FleetReason]

    @model_validator(mode="after")
    def validate_verdict(self):
        if self.needs_attention and self.primary_reason is None:
            raise ValueError("attention requires a primary reason")
        if self.primary_reason is None and self.secondary_reasons:
            raise ValueError("secondary reasons require a primary reason")
        codes = [reason.code for reason in self.secondary_reasons]
        if len(codes) != len(set(codes)):
            raise ValueError("secondary reasons must be unique")
        if self.primary_reason is not None and self.primary_reason.code in codes:
            raise ValueError("primary reason cannot be secondary")
        return self


class FleetItem(FrozenModel):
    node_id: str
    section: Literal["setup", "operational"]
    identity: FleetIdentity
    placement: FleetPlacement
    technical_context: TechnicalContext
    setup: SetupProjection | None
    operator: OperatorVerdict | None

    @model_validator(mode="after")
    def validate_section(self):
        if self.section == "setup":
            if self.setup is None or self.operator is not None:
                raise ValueError("setup items require setup and forbid operator")
            if self.technical_context.connectivity_status is not None:
                raise ValueError("setup connectivity is not authoritative")
        else:
            if self.operator is None or self.setup is not None:
                raise ValueError(
                    "operational items require operator and forbid setup"
                )
            if self.placement.scope == "unplaced":
                raise ValueError("operational items cannot be unplaced")
        return self


class FleetEvidence(FrozenModel):
    measurements: Literal["available", "unavailable"]
    firmware_artifact: Literal["present", "absent"]


class FleetCounts(FrozenModel):
    setup: int = Field(ge=0)
    operational: int = Field(ge=0)
    needs_attention: int = Field(ge=0)


class FleetResponse(FrozenModel):
    generated_at: datetime
    evidence: FleetEvidence
    counts: FleetCounts
    items: list[FleetItem]
