import { Camera, ChevronDown, ChevronRight } from "lucide-react";
import { Link } from "react-router-dom";
import type { NodeAvailability, NodeRowModel } from "./gardenDetailModel";

/**
 * Inline node list. This disclosure replaces a system detail route — there is
 * no system page to navigate to.
 *
 * The whole row is one link whose target follows the provisioning state. The
 * camera entry is a separate sibling link, never nested inside the row.
 */
export function NodeDisclosure({ listId, label, count, expanded, onToggle, nodes, availability }: {
  listId: string;
  label: string;
  count: number;
  expanded: boolean;
  onToggle: () => void;
  nodes: NodeRowModel[];
  /** Node-list read state. A failed read is stated as such, never as loading. */
  availability: NodeAvailability;
}) {
  return (
    <>
      <button
        type="button"
        className="gd-disclosure"
        aria-expanded={expanded}
        aria-controls={listId}
        onClick={onToggle}
      >
        {expanded ? <ChevronDown size={15} aria-hidden="true" /> : <ChevronRight size={15} aria-hidden="true" />}
        <span>{label}</span>
      </button>
      <div id={listId} className="gd-node-list" hidden={!expanded}>
        {availability === "pending"
          ? <p className="gd-node-pending">Node details are still loading.</p>
          : availability === "unavailable"
            ? <p className="gd-node-pending">Node details are unavailable right now.</p>
            : count === 0
              ? <p className="gd-node-pending">No nodes in this system.</p>
              : <NodeRows nodes={nodes} />}
      </div>
    </>
  );
}

export function NodeRows({ nodes }: { nodes: NodeRowModel[] }) {
  return (
    <ul className="gd-node-rows">
      {nodes.map((node) => (
        <li key={node.nodeId} className="gd-node-row">
          <Link className="gd-node-link" to={node.href}>
            <span className="gd-node-name">{node.name}</span>
            {node.role && <span className="gd-node-role">{node.role}</span>}
            {node.livingLabel && <span className="gd-node-role">{node.livingLabel}</span>}
            {node.connectivity && (
              <span className={`gd-node-connectivity gd-node-connectivity--${node.connectivity}`}>
                {node.connectivity}
              </span>
            )}
            {node.freshness && <span className="gd-node-freshness">{node.freshness}</span>}
          </Link>
          {node.cameraHref && (
            <Link className="gd-node-camera" to={node.cameraHref} aria-label={`Open ${node.name} camera`}>
              <Camera size={14} aria-hidden="true" />
            </Link>
          )}
        </li>
      ))}
    </ul>
  );
}
