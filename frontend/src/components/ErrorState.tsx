import { ApiClientError } from "../api/client";

type Props = {
  error: Error;
  onRetry?: () => void;
};

/**
 * Displays a user-friendly error message based on the error kind.
 * If the error is an ApiClientError, the message is tailored to
 * the specific failure mode (hub unreachable, restarting, etc.).
 */
export function ErrorState({ error, onRetry }: Props) {
  const { title, detail } = describeError(error);

  return (
    <div className="state-message state-message--error">
      <p><strong>{title}</strong></p>
      {detail && <p>{detail}</p>}
      {onRetry && (
        <button className="retry-button" onClick={onRetry}>
          Retry
        </button>
      )}
    </div>
  );
}

function describeError(error: Error): { title: string; detail?: string } {
  if (!(error instanceof ApiClientError)) {
    return { title: "Something went wrong", detail: error.message };
  }

  switch (error.kind) {
    case "network":
      return {
        title: "Hub not reachable",
        detail: "Check that your NodeGarden hub is powered on and connected to the network.",
      };
    case "gateway":
      return {
        title: error.status === 502 ? "Hub is restarting" : "Hub is busy",
        detail: "The hub service is temporarily unavailable. This usually resolves within a few seconds.",
      };
    case "service_unavailable":
      return {
        title: "Telemetry unavailable",
        detail: "Sensor data storage is temporarily down. Hub state and commands still work.",
      };
    case "not_found":
      return { title: "Not found" };
    case "server_error":
      return {
        title: "Hub error",
        detail: "An unexpected error occurred on the hub. Check the hub logs for details.",
      };
    default:
      return { title: "Error", detail: error.message };
  }
}
