import { useConnectionStatus } from "../providers/useWebSocket";
import "./ConnectionBanner.css";

/**
 * Thin banner at the top of the content area when the
 * WebSocket connection is not healthy. Hidden when connected.
 */
export function ConnectionBanner() {
  const status = useConnectionStatus();

  if (status === "connected") return null;

  const messages: Record<string, string> = {
    connecting: "Connecting to hub...",
    reconnecting: "Reconnecting to hub...",
    disconnected: "Disconnected from hub",
  };

  return (
    <div className={`conn-banner conn-banner--${status}`}>
      {status === "reconnecting" && (
        <span className="conn-banner-spinner" />
      )}
      {messages[status]}
    </div>
  );
}
