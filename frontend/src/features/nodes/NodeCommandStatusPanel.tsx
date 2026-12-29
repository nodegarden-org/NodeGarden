import { StatusBadge } from "../../components/StatusBadge";
import type { NodeCommand } from "../../api/commands";
import { useNodeCommands, useRetryCommand } from "../../hooks/useCommands";
import { formatRelativeTime } from "../../lib/formatters";
import { isActionActivatable } from "./nodeDetailModel";

export function NodeCommandStatusPanel({ nodeId, types }: { nodeId: string; types: string[] }) {
  const { data, isLoading } = useNodeCommands(nodeId, { limit: 8 });
  const retry = useRetryCommand(nodeId);

  if (isLoading) {
    return (
      <CommandCard>
        <p className="nd-empty-inline">Loading command status...</p>
      </CommandCard>
    );
  }

  const commands = (data?.items ?? []).filter((command) => types.includes(command.cmd_type));
  const active = commands.filter((command) => command.delivery_status === "pending" || command.delivery_status === "sent");
  const visible = active.length > 0 ? active : commands.slice(0, 4);

  return (
    <CommandCard>
      {visible.length === 0 ? (
        <p className="nd-empty-inline">No recent matching commands.</p>
      ) : (
        <div className="nd-command-list">
          {visible.map((command) => (
            <CommandRow
              key={command.command_id}
              command={command}
              onRetry={() => retry.mutate(command.command_id)}
              retrying={retry.isPending}
            />
          ))}
        </div>
      )}
    </CommandCard>
  );
}

function CommandCard({ children }: { children: React.ReactNode }) {
  return (
    <div className="nd-info-card">
      <h3 className="nd-info-card-title">Command Status</h3>
      <div className="nd-info-card-body">{children}</div>
    </div>
  );
}

function CommandRow({ command, onRetry, retrying }: { command: NodeCommand; onRetry: () => void; retrying: boolean }) {
  const retryable = isActionActivatable(command.retry);

  return (
    <div className="nd-command-row">
      <div>
        <strong>{commandCopy(command)}</strong>
        <span>
          {niceCommandType(command.cmd_type)} · {formatRelativeTime(command.created_at)}
          {command.restart_expected ? " · restart expected" : ""}
        </span>
        {command.ack_reason && <em>{command.ack_reason}</em>}
        {command.failure_reason && <em>{command.failure_reason}</em>}
        {!retryable && command.retry.reason_message && <em>{command.retry.reason_message}</em>}
      </div>
      <div className="nd-command-actions">
        <StatusBadge status={command.delivery_status} />
        {command.ack_status && <StatusBadge status={command.ack_status} />}
        {retryable && (
          <button className="nd-scaling-btn" onClick={onRetry} disabled={retrying}>
            {retrying ? "Retrying..." : "Retry"}
          </button>
        )}
      </div>
    </div>
  );
}

function commandCopy(command: NodeCommand) {
  if (command.cmd_type === "config") {
    if (command.delivery_status === "pending") return "Configuration pending delivery";
    if (command.delivery_status === "sent") return "Configuration sent. Waiting for node confirmation";
    if (command.ack_status === "applied") return "Configuration confirmed";
    if (command.ack_status === "rejected") return "Configuration rejected";
  }
  if (command.cmd_type === "ota") {
    if (command.delivery_status === "pending") return "OTA update queued";
    if (command.delivery_status === "sent") return "OTA command sent. Waiting for firmware report";
    if (command.ack_status === "applied") return "OTA accepted by node";
    if (command.ack_status === "already_current") return "Already current";
    if (command.ack_status === "rejected") return "OTA rejected";
  }
  if (command.cmd_type === "calibrate_save") {
    if (command.delivery_status === "pending") return "Calibration candidate pending delivery";
    if (command.delivery_status === "sent") return "Calibration candidate sent. Waiting for node confirmation";
    if (command.ack_status === "applied") return "Calibration apply confirmed";
    if (command.ack_status === "rejected") return "Calibration candidate rejected";
  }
  if (command.cmd_type === "calibrate") {
    if (command.delivery_status === "pending") return "Calibration session command pending";
    if (command.ack_status === "started") return "Calibration stream requested";
  }
  if (command.cmd_type === "calibrate_abort") return "Calibration abort command";
  return `${niceCommandType(command.cmd_type)} ${command.delivery_status}`;
}

function niceCommandType(value: string) {
  return value.replace(/_/g, " ").replace(/\b\w/g, (match) => match.toUpperCase());
}
