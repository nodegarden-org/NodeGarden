"""Camera media ownership for a logical node.

Camera media belongs to the logical node, across every generation in its
reinstall lineage — that is what makes a repaired node keep its pictures. The
same fact decides what deleting that node has to take with it: all of it, not
just whatever the current generation happened to capture.

Three lifecycle events are deliberately different here, and this module exists
so they cannot quietly become the same one:

    reinstall       same logical node, repaired. Media follows the lineage.
                    Nothing is deleted.
    reassociation   same board, different logical node. The previous node
                    keeps its media; the new one must never see it, and
                    nothing is deleted merely because the board was reused.
    delete node     an explicit destructive act by a person, warned about
                    first. THIS module, and only this module, removes media.

The deletion order is the one the rest of the Camera code already uses, for
the reason it already uses it: a file that still occupies storage is not
deleted, so the row that accounts for it must survive. Claim the row, unlink
the file, and only then drop the row. A failed unlink restores the claim and
fails the request rather than leaving bytes on disk that no product surface
can see, count, or ever prune again.
"""

from __future__ import annotations

import logging
import os

from ..db.sqlite import SQLiteManager
from ..lifecycle import lineage_sql_filter

log = logging.getLogger(__name__)


class MediaPurgeFailed(RuntimeError):
    """Storage refused to give a file up, so the node was not deleted."""

    def __init__(self, snapshots_removed: int, timelapses_removed: int):
        super().__init__("camera media could not be removed from storage")
        self.snapshots_removed = snapshots_removed
        self.timelapses_removed = timelapses_removed


def _unlink(path: str | None) -> bool:
    """Remove one file. True once the path is genuinely gone."""
    if not path:
        return True
    try:
        os.unlink(path)
    except FileNotFoundError:
        # An absent file and a deleted row agree. Nothing occupies storage.
        return True
    except OSError as error:
        log.warning(
            "Camera media file could not be removed: %s", type(error).__name__
        )
        return False
    return True


def purge_node_camera_media(db: SQLiteManager, node_id: str, node) -> dict:
    """Permanently delete every Camera snapshot and Timelapse this node owns.

    Scoped by the node's reinstall lineage, so a node repaired three times
    still loses all of its own media and none of anyone else's — a
    reassociation boundary in that chain stops the walk, which is what keeps a
    previous logical node's pictures out of this deletion.

    Returns the counts and the exact byte total removed, so a caller can prove
    hub-wide storage dropped by what was taken and by nothing more.

    Raises MediaPurgeFailed if any file survived its unlink. Whatever was
    already removed stays removed and its rows are dropped, because those
    bytes are genuinely gone; everything still on disk keeps its row and its
    accounting. The node is not deleted, and the operation can be retried.
    """
    conn = db.get_connection()
    lineage_clause, lineage_params = lineage_sql_filter(conn, node)

    timelapses = conn.execute(
        f"SELECT timelapse_id, file_path, file_size, render_status "
        f"FROM timelapse_assets WHERE node_id = ? AND {lineage_clause}",
        [node_id, *lineage_params],
    ).fetchall()
    snapshots = conn.execute(
        f"SELECT snapshot_id, file_path, file_size, fetch_status "
        f"FROM camera_snapshots WHERE node_id = ? AND {lineage_clause}",
        [node_id, *lineage_params],
    ).fetchall()

    removed_bytes = 0
    failed = False

    # Timelapses first: their leases reference snapshots ON DELETE RESTRICT,
    # so the clips have to let the frames go before the frames can be dropped.
    timelapse_ids: list[str] = []
    for row in timelapses:
        if _unlink(row["file_path"]):
            timelapse_ids.append(row["timelapse_id"])
            if row["render_status"] == "completed" and row["file_size"]:
                removed_bytes += row["file_size"]
        else:
            failed = True
    if timelapse_ids:
        with db.transaction() as tx:
            # Leases cascade with the asset; deleting them explicitly first
            # keeps the intent visible and the RESTRICT below satisfiable.
            tx.executemany(
                "DELETE FROM timelapse_snapshot_leases WHERE timelapse_id = ?",
                [(tl_id,) for tl_id in timelapse_ids],
            )
            tx.executemany(
                "DELETE FROM timelapse_assets WHERE timelapse_id = ?",
                [(tl_id,) for tl_id in timelapse_ids],
            )

    snapshot_ids: list[str] = []
    for row in snapshots:
        if _unlink(row["file_path"]):
            snapshot_ids.append(row["snapshot_id"])
            if row["fetch_status"] == "stored" and row["file_size"]:
                removed_bytes += row["file_size"]
        else:
            failed = True
    if snapshot_ids:
        with db.transaction() as tx:
            tx.executemany(
                "DELETE FROM camera_snapshots WHERE snapshot_id = ?",
                [(snap_id,) for snap_id in snapshot_ids],
            )

    if failed:
        raise MediaPurgeFailed(len(snapshot_ids), len(timelapse_ids))

    if snapshot_ids or timelapse_ids:
        log.info(
            "Deleted Camera media for %s: %d snapshot(s), %d timelapse(s), %d bytes",
            node_id, len(snapshot_ids), len(timelapse_ids), removed_bytes,
        )
    return {
        "snapshots_removed": len(snapshot_ids),
        "timelapses_removed": len(timelapse_ids),
        "bytes_removed": removed_bytes,
    }
