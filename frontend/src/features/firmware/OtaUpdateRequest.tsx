import { Chip } from "../../components/Chip";
import type { OtaNodeStatus, OtaUpdateResponse } from "../../api/firmware";
import { nodeNames, presentResult } from "./otaPresentation";
import { countResults } from "./otaRequestFlow";
import "./OtaUpdates.css";

/** Technical record of a mixed request. Installation outcomes remain separate. */
export function OtaRequestOutcome({ response, nodes }: { response: OtaUpdateResponse; nodes: OtaNodeStatus[] }) {
  const names = nodeNames(nodes);
  const counts = countResults(response);
  const summary = [
    counts.created > 0 && `${counts.created} requested`,
    counts.replayed > 0 && `${counts.replayed} already requested`,
    counts.already_current > 0 && `${counts.already_current} already current`,
    counts.rejected > 0 && `${counts.rejected} not requested`,
  ].filter(Boolean).join(" · ");

  return (
    <div className="ota-request" role="status">
      <strong>The hub answered: {summary}.</strong>
      <p className="ota-muted">
        A request is not an installation. Each node's progress and result appear as the node reports them.
      </p>
      <ul className="ota-results">
        {response.results.map((result) => {
          const view = presentResult(result);
          return (
            <li key={result.node_id}>
              <span className="ota-result-node">{names.get(result.node_id) ?? result.node_id}</span>
              <Chip tone={view.tone}>{view.label}</Chip>
              <span className="ota-muted">{view.message}</span>
              {result.reason_code && <code className="ota-code">{result.reason_code}</code>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
