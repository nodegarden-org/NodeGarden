// Decide once per document, before even evaluating routes (router creation),
// query clients, WebSocket providers, editor recovery or the example book.
export const exploring = /^\/explore(?:\/|$)/.test(window.location.pathname);

// A nested Explore address is still local, including old setup links.
if (exploring && window.location.pathname !== "/explore") {
  const path = window.location.pathname.slice("/explore".length);
  window.history.replaceState(null, "", "/explore" + (window.location.hash || "#" + path));
}
