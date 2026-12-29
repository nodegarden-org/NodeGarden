import type { ApplyAttempt } from "./applyModel";

// Only an address for a Hub read. Never persist answers, device settings or a verdict here.
const key = (node: string, registration: string) => `ng.setup.request:${node}:${registration}`;
const tab = new Map<string, string>();

export function rememberRequest(node: string, registration: string, request: string) {
  const id = key(node, registration);
  tab.set(id, request);
  try { sessionStorage.setItem(id, request); } catch { /* memory and Apply URL remain available */ }
}

export function getReceipt(node: string, registration: string): ApplyAttempt | null {
  const id = key(node, registration);
  let requestId = tab.get(id);
  try { requestId ??= sessionStorage.getItem(id) ?? undefined; } catch { /* memory only */ }
  return requestId && /^[a-f0-9]{32}$/.test(requestId) ? { requestId, commandId: "", configVersion: 0 } : null;
}

export function releaseRequest(node: string, registration: string, request?: string | null) {
  if (!request || getReceipt(node, registration)?.requestId !== request) return;
  const id = key(node, registration);
  tab.delete(id);
  try { sessionStorage.removeItem(id); } catch { /* memory only */ }
}

export function newRequestId() {
  // crypto.randomUUID is unavailable on private HTTP.
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
}
