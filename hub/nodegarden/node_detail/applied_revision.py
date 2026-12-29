"""One canonical interpretation of Applied Revision identity."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Mapping


AppliedRevisionStatus = Literal["known", "absent", "unknown"]


@dataclass(frozen=True)
class AppliedRevisionIdentity:
    status: AppliedRevisionStatus
    version: int | None

    def __post_init__(self) -> None:
        if self.status == "known" and self.version is None:
            raise ValueError("A known Applied Revision requires a version")
        if self.status != "known" and self.version is not None:
            raise ValueError("Only a known Applied Revision may carry a version")

    @classmethod
    def from_config_state(
        cls,
        config_state: Mapping[str, object] | None,
    ) -> "AppliedRevisionIdentity":
        if config_state is None:
            return cls("absent", None)

        version = config_state.get("last_applied_config_version")
        if isinstance(version, int) and not isinstance(version, bool):
            return cls("known", version)

        # A state row whose own lifecycle is unknown does not prove absence.
        if config_state.get("sync_status") == "unknown":
            return cls("unknown", None)
        return cls("absent", None)

    @property
    def revision_present(self) -> bool | None:
        if self.status == "known":
            return True
        if self.status == "absent":
            return False
        return None
