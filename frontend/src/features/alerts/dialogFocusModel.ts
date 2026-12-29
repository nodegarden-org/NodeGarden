/**
 * Focus-trap decision for a modal dialog whose inner view swaps.
 *
 * Kept free of DOM types so the contract test can exercise it directly:
 * the caller resolves `document.activeElement` to an index and applies the
 * returned index back to the real elements.
 */

/**
 * Which focusable index a Tab press must move to.
 *
 * `activeIndex` is -1 when focus currently sits outside the dialog — the
 * normal state right after a view switch unmounts the focused control and
 * the browser falls back to `<body>`. Returning `null` lets Tab through.
 */
export function nextTrapTarget(
  focusableCount: number,
  activeIndex: number,
  shiftKey: boolean,
): number | null {
  if (focusableCount <= 0) return null;
  const last = focusableCount - 1;
  if (activeIndex < 0 || activeIndex > last) return shiftKey ? last : 0;
  if (shiftKey) return activeIndex === 0 ? last : null;
  return activeIndex === last ? 0 : null;
}
