/**
 * WebSocket endpoint. Same host as the page, /ws path.
 * Nginx proxies this to FastAPI.
 */
export const WS_URL =
  `${window.location.protocol === "https:" ? "wss:" : "ws:"}//${window.location.host}/ws`;

/** Debounce delay for high-frequency WebSocket invalidations (ms). */
export const WS_SENSOR_DEBOUNCE_MS = 1_000;

/** WebSocket reconnect backoff parameters. */
export const WS_RECONNECT_BASE_MS = 1_000;
export const WS_RECONNECT_MAX_MS = 30_000;
