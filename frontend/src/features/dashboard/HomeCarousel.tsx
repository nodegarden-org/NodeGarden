import { AlertTriangle, OctagonAlert } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useDsEnvironment } from "../../design-system/context";
import { SpatialLayout } from "../../design-system/layout/AppShell";
import { ArrivalOverlay } from "../../design-system/layout/ArrivalOverlay";
import { LivingWelcome } from "../../design-system/layout/LivingWelcome";
import { useShowcase } from "../../design-system/layout/useShowcase";
import { useSwipe } from "../../design-system/layout/useSwipe";
import { VisualAnchor } from "../../design-system/product/ObjectViews";
import type { AssessmentPresentation, WelcomeGardenPresentation } from "../../design-system/product/types";
import { Illustration } from "../illustrations/Artwork";

// Keep the timer stable across Hub refreshes that leave order unchanged.
function useOrder(order: string): string[] {
  return useMemo(() => JSON.parse(order), [order]);
}

export function HomeCarousel({ ranked, initial, current, autoplay, greeting, imageFor, onChoose }: {
  ranked: readonly { garden: WelcomeGardenPresentation; assessment: AssessmentPresentation }[];
  initial?: string;
  current: boolean;
  autoplay: boolean;
  greeting: string;
  imageFor: (id: string) => string | null | undefined;
  onChoose: (id: string) => void;
}) {
  const { reducedMotion } = useDsEnvironment();
  const [chosen, setChosen] = useState(initial);
  const [arrival, setArrival] = useState(!initial);
  const [slide, setSlide] = useState<"prev" | "next">();
  const headline = useRef(false);
  const ordered = ranked.map(row => row.garden);
  const selected = ordered.find(g => g.id === chosen) ?? ordered[0];
  const imageId = imageFor(selected.id);
  const ids = useOrder(JSON.stringify(ordered.map(g => g.id)));
  const advance = useCallback((id: string) => {
    setSlide("next");
    setChosen(id);
  }, []);
  const showcase = useShowcase({
    orderedIds: ids, selectedId: selected.id, onSelect: advance,
    autoplay, reducedMotion,
  });
  const { stop } = showcase;
  useEffect(() => { if (initial) stop(); }, [initial, stop]);
  useEffect(() => {
    if (!current && !chosen) return;
    onChoose(selected.id);
  }, [onChoose, current, chosen, selected.id]);

  function select(id: string, focus = false) {
    headline.current = focus;
    showcase.select(id);
    setSlide(ids.indexOf(id) > ids.indexOf(selected.id) ? "next" : "prev");
  }
  const swipe = useSwipe(direction => {
    const next = ids[ids.indexOf(selected.id) + (direction === "next" ? 1 : -1)];
    if (next) select(next);
  });
  useLayoutEffect(() => {
    if (!headline.current) return;
    headline.current = false;
    document.getElementById("page-title")?.focus();
  });
  const other = ranked.find(({ garden, assessment }) => garden.id !== selected.id
    && (assessment.state === "critical" || assessment.state === "attention"));
  const critical = other?.assessment.state === "critical";
  return (
    <>
      <SpatialLayout mode="welcome" anchorKey={"garden:" + selected.id} slide={slide}
        {...showcase.pauseHandlers} {...swipe}
        anchor={<VisualAnchor name={selected.name} art={selected.art} assessment={selected.assessment}
          illustration={<Illustration kind="garden" imageId={imageId} large />}
          size="hero" href={selected.href} showAssessment={false} headingLevel={2} historical={!current} />}>
        <LivingWelcome headingId="page-title" gardens={ordered} selected={selected} onSelect={select}
          slide={slide} showcase={showcase}
          hint={other && <button type="button" className="garden-hint" data-severity={current ? other.assessment.state : undefined}
            onClick={() => select(other.garden.id, true)}>
            {critical ? <OctagonAlert aria-hidden /> : <AlertTriangle aria-hidden />}
            {!current && "Last known · "}{critical ? "Critical finding in" : "Attention needed in"} {other.garden.name}
          </button>} />
      </SpatialLayout>
      {arrival && <ArrivalOverlay message={greeting} onDone={() => setArrival(false)} />}
    </>
  );
}
