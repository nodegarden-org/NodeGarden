"""Optional preconditions for revision-bound interpretation procedures."""
from fastapi import HTTPException
from pydantic import BaseModel

from ..node_detail.registration import registration_id
from ..ota.operations import unresolved_operation


class ProcedureRequest(BaseModel):
    expected_registration_id: str | None = None
    expected_applied_version: int | None = None

    @property
    def guarded(self):
        return self.expected_registration_id is not None or self.expected_applied_version is not None


def check_target(conn, node_id, registration, version):
    row = conn.execute(
        """SELECT n.registration_generation, c.last_applied_config_version
           FROM nodes n JOIN node_config_state c USING(node_id)
           JOIN node_config_revisions r ON r.node_id=n.node_id
             AND r.config_version=c.last_applied_config_version
           JOIN node_config_revision_lifecycles l ON l.node_id=r.node_id AND l.config_version=r.config_version
           WHERE n.node_id=? AND n.removed_at IS NULL
             AND c.generation_id=n.registration_generation AND l.generation_id=n.registration_generation
             AND n.provisioning_state='provisioned' AND c.sync_status='in_sync'
             AND c.last_applied_config_version=c.desired_config_version""",
        (node_id,),
    ).fetchone()
    if not (row and registration_id(row["registration_generation"]) == registration
            and row["last_applied_config_version"] == version):
        raise HTTPException(409, detail="The registration or applied configuration changed.")
    if unresolved_operation(conn, node_id) is not None:
        raise HTTPException(409, detail="An update is still open for this node.")
