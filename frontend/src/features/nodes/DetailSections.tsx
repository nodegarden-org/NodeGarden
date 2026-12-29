import type { ReactNode } from "react";
import { MeasurementCard } from "../../design-system/product/MeasurementCard";
import type { MeasurementPresentation } from "../../design-system/product/types";
import "./DetailViews.css";

export function Section({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <section className="detail-section" aria-label={title}>
      <h2 className="detail-section__title">{title}</h2>
      {note && <p className="ngds-helper">{note}</p>}
      {children}
    </section>
  );
}

export function ReadingSummary({ node, measurements, href, children }: {
  node: boolean;
  measurements: readonly MeasurementPresentation[];
  href: (id: string) => string;
  children?: ReactNode;
}) {
  return (
    <Section title={node ? "Readings" : "Key readings"} note={node
      ? "Select a reading to open it in Measurements, where you can also compare two."
      : "Each channel shown separately with its source; select one to open it in Measurements."}>
      {children}
      <div className="detail-readings">
        {measurements.map(m => <MeasurementCard key={m.id} measurement={m}
          density="compact" treatment="instrument" openHref={href(m.id)} />)}
      </div>
    </Section>
  );
}
