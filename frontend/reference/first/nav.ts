/** Hash navigation of the reference (no router dependency, real history entries). */
export function go(hash: string) {
  window.location.hash = hash;
}

/** Same destination without a new history entry. */
export function replace(hash: string) {
  window.location.replace(hash);
}
