import type { ReactNode } from "react";
import { ChevronDown } from "lucide-react";

export function Card({ title, icon, action, children, collapsed }: {
  title: string; icon: ReactNode; action?: ReactNode; children: ReactNode; collapsed?: boolean;
}) {
  const heading = <h2>{icon}{title}</h2>;
  if (collapsed) return (
    <details className="nc-nc__card nc-freq__adjust">
      <summary>{heading}<ChevronDown className="nc-more__chev" aria-hidden="true" /></summary>
      {children}
    </details>
  );
  return (
    <section className="nc-nc__card" aria-label={title}>
      <div className="nc-nc__head">{heading}{action}</div>
      {children}
    </section>
  );
}
