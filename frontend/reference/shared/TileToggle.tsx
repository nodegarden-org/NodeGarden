import type { ComponentPropsWithoutRef } from "react";
import { Check } from "lucide-react";

/** The P3 measurement tile's primary action, independent of hardware resolution. */
export function TileToggle({ selected, children, ...button }: ComponentPropsWithoutRef<"button"> & { selected: boolean }) {
  return <button type="button" className="ref-mtile__toggle" aria-pressed={selected} {...button}>
    {children}
    <TileCheck selected={selected} />
  </button>;
}

export function TileCheck({ selected }: { selected: boolean }) {
  return <span className="ref-mtile__check" aria-hidden="true">{selected && <Check />}</span>;
}
