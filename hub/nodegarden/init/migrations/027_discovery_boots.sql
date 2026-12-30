-- The current report lives in nodes. Keep the IDs it replaces, including
-- boots during setup that never opened their own registration.
CREATE TABLE node_discovery_boots (
    node_id       TEXT NOT NULL REFERENCES nodes(node_id) ON DELETE CASCADE,
    discovery_id  TEXT NOT NULL CHECK (
        length(discovery_id) = 16 AND discovery_id NOT GLOB '*[^0-9a-f]*'
    ),
    PRIMARY KEY (node_id, discovery_id)
) STRICT;

-- Import only valid IDs still visible on upgrade. A registration snapshot
-- can also be the current report, so the handler checks the latter first.
INSERT OR IGNORE INTO node_discovery_boots (node_id, discovery_id)
SELECT node_id, json_extract(hardware_json, '$.discovery_id')
FROM node_lifecycle_history
WHERE CASE WHEN json_valid(hardware_json)
           THEN json_type(hardware_json, '$.discovery_id') = 'text' END;

-- This covers rediscovery, reinstall and reassociation in the same write
-- as the report change. A rollback leaves the next boot free to retry.
CREATE TRIGGER node_remember_discovery_boot
AFTER UPDATE OF discovered_hardware_json ON nodes
WHEN json_valid(OLD.discovered_hardware_json)
BEGIN
    INSERT OR IGNORE INTO node_discovery_boots (node_id, discovery_id)
    SELECT OLD.node_id, json_extract(OLD.discovered_hardware_json, '$.discovery_id')
    WHERE json_type(OLD.discovered_hardware_json, '$.discovery_id') = 'text';
END;
