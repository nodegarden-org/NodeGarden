import type { ReactElement } from "react";
import { ChevronRight } from "lucide-react";
import { HardwareStatusAnchor, type HardwareStatus } from "./HardwareStatus";
import type { ArtKind } from "./types";
import "./product.css";

export type HardwareCardPresentation = {
  id: string;
  name: string;
  /** The stable fallback label of an unnamed node: shown as an identifier. */
  nameMono?: boolean;
  art: ArtKind | ReactElement;
  /** Garden, or "Not placed". */
  garden: string;
  /** System, "Garden-wide", or nothing. */
  place?: string | null;
  /** The hub's technical status for the node (always present, never a garden verdict). */
  status: HardwareStatus;
  /** Facts the hub keeps; `null` is said as not reported, never guessed. */
  firmware?: string | null;
  power?: string | null;
  contact?: string | null;
  /** Board family as the setup names it, e.g. "ESP32 DevKit · 30-pin". */
  model?: string | null;
};

/** Gallery: recognition at a glance. List: the same card with its technical facts. */
export type HardwareCardLayout = "gallery" | "list";

/**
 * Technical hardware card (UX W08.1, P4.1-OE1). One component and one
 * DOM for both layouts, so switching keeps each card, its focus and its
 * place; the layout only changes what is visible and where. The whole
 * card is one link to the node. It carries no assessment and no aura:
 * technical facts are not a garden verdict (UX S02, FLEET_CONTRACT.md §3).
 */
export function HardwareCard({
  card,
  href,
  layout = "gallery",
  historical = false,
  headingLevel = 3,
  returnId,
}: {
  card: HardwareCardPresentation;
  href: string;
  returnId?: string;
  layout?: HardwareCardLayout;
  /** Last known only (hub unavailable): dimmed, never presented as current. */
  historical?: boolean;
  headingLevel?: 2 | 3 | 4;
}) {
  const Heading = `h${headingLevel}` as const;
  const { status } = card;
  const more = status.more ?? 0;
  return (
    <article className="ngds-hwcard" data-layout={layout} data-tone={status.tone} data-historical={historical || undefined} data-node={card.id}>
      <div className="ngds-hwcard__grid">
        <span className="ngds-hwcard__anchor"><HardwareStatusAnchor art={card.art} status={status} historical={historical} /></span>
        <div className="ngds-hwcard__main">
          <Heading className="ngds-hwcard__name">
            <a className="ngds-hwcard__link" href={href} data-return-id={returnId}>
              <span className={card.nameMono ? "ngds-hwcard__mono" : undefined}>{card.name}</span>
            </a>
          </Heading>
          <p className="ngds-hwcard__garden">{card.garden}</p>
          <p className="ngds-hwcard__place" aria-hidden={card.place ? undefined : true}>{card.place}</p>
          <p className="ngds-hwcard__status">
            <span className="ngds-hwcard__state">{status.text}</span>
            {more > 0 && (
              <span className="ngds-hwcard__more">
                <span aria-hidden="true">+{more} {more === 1 ? "issue" : "issues"}</span>
                <span className="ngds-sr-only">and {more} more technical {more === 1 ? "reason" : "reasons"}</span>
              </span>
            )}
          </p>
        </div>
        <dl className="ngds-hwcard__facts">
          <div><dt>Firmware</dt><dd data-missing={card.firmware ? undefined : true}>{card.firmware ?? "Not reported"}</dd></div>
          <div><dt>Power</dt><dd data-missing={card.power ? undefined : true}>{card.power ?? "Not reported"}</dd></div>
        </dl>
        <p className="ngds-hwcard__foot">
          <span>{card.contact ?? "Contact time unavailable"}</span>
          {card.model && <span>{card.model}</span>}
        </p>
        <ChevronRight className="ngds-hwcard__chev" aria-hidden="true" />
      </div>
    </article>
  );
}
