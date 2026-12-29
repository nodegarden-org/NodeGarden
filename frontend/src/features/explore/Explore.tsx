import { BookOpen, Cpu, House, Settings } from "lucide-react";
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type MouseEvent } from "react";
import { DesignSystemRoot } from "../../design-system/DesignSystemRoot";
import "../../design-system/primitives/primitives.css";
import "../../design-system/product/product.css";
import { AppShell, UtilityCapsule } from "../../design-system/layout/AppShell";
import { AttentionPanel } from "../../design-system/layout/AttentionPanel";
import { buttonClass } from "../../design-system/primitives/buttonClass";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import type { AttentionItemPresentation, WelcomeGardenPresentation } from "../../design-system/product/types";
import { useTheme } from "../../hooks/useTheme";
import { HomeCarousel } from "../dashboard/HomeCarousel";
import { alertClosureLabel, alertThresholdLabel } from "../alerts/alertEpisodePresentation";
import { contextText, shortTime } from "../journal/journalUtils";
import { ExampleJournal } from "./ExampleJournal";
import { ExampleObject } from "./ExampleObject";
import { exampleHistory, gardens, nodes, systems } from "./exampleBook";
import { examplePage, type ExamplePage } from "./exampleNavigation";
import "../../app/layout/AppShell.css";
import "./explore.css";

const ranked = gardens.map(({ id, name }) => {
  const assessment = { state: "ok", reason: "Monitored readings are within configured limits." } as const;
  const garden: WelcomeGardenPresentation = {
    id, name, assessment, href: "#/gardens/" + id, tone: "calm",
    art: id === "terrace" ? "garden_hydro" : "garden_soil",
    explanation: assessment.reason,
    pills: [{ state: "ok", label: "Monitoring" }, { label: "Example · 18 Jun 2026 · 16:00 Berlin" }],
  };
  return { garden, assessment };
});

const episodes: AttentionItemPresentation[] = exampleHistory().filter(item => item.item_type === "alert").map(item => {
  const episode = item.alert_episode;
  const unit = episode.binding!.unit;
  const end = shortTime(item.time.end_at!);
  return {
    id: item.item_id, title: item.title, gardenId: item.context.garden!.entity_id,
    severity: "attention", status: "closed", context: contextText(item),
    reason: alertThresholdLabel(episode.threshold_context, unit)!,
    evidence: "Last trigger · " + episode.trigger_value + " " + unit,
    timeLabel: "18 June 2026 · " + shortTime(episode.last_triggered_at) + " – " + end + " Berlin",
    when: end ?? undefined, closure: alertClosureLabel(episode.closure_reason),
    closureKind: episode.closure_reason === "measurement_recovered" ? "recovered" : "rule_disabled",
    evidenceHref: "#/journal?item=" + item.item_id + "&event=alerts",
  };
});

function startGrowing() {
  if (window.confirm("Leave the demo and start setting up your own hub?")) window.location.assign("/onboarding");
}

function ReturnNotice({ page, homeHref }: { page: ExamplePage; homeHref: string }) {
  return <div className="example-return" data-demo-guard>
    <StateNotice kind="info" title="You're exploring the demo" live={false}>
      {page.kind === "guard" ? "Leave the demo to open your own hub. The example gardens stay here."
        : "This view isn’t available in the example gardens."}
    </StateNotice>
    {page.kind === "guard" && <button type="button" className={buttonClass("primary")}
      onClick={() => window.location.assign(page.destination === "start" ? "/onboarding" : "/")}>
      Leave the demo and continue
    </button>}
    <a className={buttonClass("secondary")} href={homeHref}>Back to the demo</a>
  </div>;
}

function readView(selection?: string) {
  const page = examplePage(window.location.hash);
  const garden = page.kind === "garden" ? page.id
    : page.kind === "system" ? systems.find(s => s.id === page.id)?.garden
    : page.kind === "node" ? nodes.find(n => n.id === page.id)?.garden : undefined;
  const remembered = gardens.find(g => g.id === history.state?.exampleGarden);
  const fromHome = page.kind === "home" ? page.garden : undefined;
  return { page, garden: remembered?.id ?? fromHome ?? selection ?? garden, hash: window.location.hash };
}

// Only this document's own history entry holds return position and selection.
// Same-document history cannot authorize leaving. A real document navigation
// loads its own entry point and does not pass through this listener.
function useExampleView() {
  const [view, setView] = useState(() => readView());
  const { page, garden, hash } = view;
  const home = useRef(garden);
  const choose = useCallback((id: string) => {
    home.current = id;
    history.replaceState({ ...history.state, exampleGarden: id }, "");
  }, []);
  const key = "id" in page ? page.kind + ":" + page.id : page.kind;
  useLayoutEffect(() => {
    function restore() {
      if (location.pathname !== "/explore") history.replaceState(null, "", "/explore#/");
      const next = readView(home.current);
      setView(old => old.hash === next.hash ? old : next);
    }
    window.addEventListener("popstate", restore);
    window.addEventListener("hashchange", restore);
    window.addEventListener("pageshow", restore);
    return () => {
      window.removeEventListener("popstate", restore);
      window.removeEventListener("hashchange", restore);
      window.removeEventListener("pageshow", restore);
    };
  }, []);
  useLayoutEffect(() => {
    if (garden && !history.state?.exampleGarden) history.replaceState({ ...history.state, exampleGarden: garden }, "");
  }, [hash, garden]);
  const focus = "focus" in page && page.focus;
  const previous = useRef("");
  useLayoutEffect(() => {
    if (previous.current === key) return;
    previous.current = key;
    const { returnId, returnHref, scroll, board } = history.state ?? {};
    const main = document.getElementById("ngds-main");
    const back = returnId ? main?.querySelector<HTMLElement>('[data-return-id="' + CSS.escape(returnId) + '"]')
      : returnHref ? main?.querySelector<HTMLElement>('a[href="' + CSS.escape(returnHref) + '"]') : null;
    if (back) {
      window.scrollTo(0, scroll);
      main?.querySelector(".ngds-spatial__board")?.scrollTo(0, board);
      back.focus({ preventScroll: true });
    } else if (!focus) {
      window.scrollTo(0, 0);
      main?.focus({ preventScroll: true });
    }
  }, [key, focus]);

  function capture(event: MouseEvent) {
    const link = (event.target as Element).closest<HTMLAnchorElement>("main a[href^='#/']");
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    history.replaceState({ ...history.state, returnHref: link.hash, returnId: link.dataset.returnId,
      scroll: window.scrollY, board: link.closest(".ngds-spatial__board")?.scrollTop ?? 0 }, "");
  }
  return { page, key, hash, garden, capture, choose };
}

export default function Explore() {
  const { page, key, hash, garden, capture, choose } = useExampleView();
  const { theme, toggleTheme } = useTheme();
  const [panel, setPanel] = useState<string | null>(null);
  const open = panel === hash;
  const bell = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  function close() {
    setPanel(null);
    bell.current?.focus();
  }
  useEffect(() => {
    if (!open) return;
    heading.current?.focus({ preventScroll: true });
    function outside(e: Event) {
      if (e.target instanceof Element && !e.target.closest("#attention-panel, [aria-controls='attention-panel']")) setPanel(null);
    }
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
    };
  }, [open]);

  const homeHref = "#/";
  return <DesignSystemRoot theme={theme}>
    <div onClickCapture={capture}>
      <AppShell brandHref={homeHref} dock={[
        { id: "home", label: "Home", icon: <House aria-hidden />, href: homeHref, current: page.kind === "home", section: "id" in page },
        { id: "journal", label: "Journal", icon: <BookOpen aria-hidden />, href: "#/journal", current: page.kind === "journal" },
        { id: "hardware", label: "Hardware", icon: <Cpu aria-hidden />, unavailableNote: "Unavailable in demo" },
        { id: "settings", label: "Settings", icon: <Settings aria-hidden />, dividerBefore: true, unavailableNote: "Unavailable in demo" },
      ]}
        utility={<UtilityCapsule key={hash} ref={bell} hub={null} theme={theme} onTheme={toggleTheme}
          attention={{ state: "none", label: "Example alert history" }} panelId="attention-panel" panelOpen={open}
          onBell={() => open ? close() : setPanel(hash)}
          mode={{ label: "Demo", description: "Demo mode: example gardens, not your hub",
            content: <div className="example-mode">
              <p className="ngds-capsule__details-state">You're exploring a demo</p>
              <p className="ngds-helper">Terrace Garden and Backyard Garden are examples with made-up readings and alerts. Nothing here reads from or changes your hub, and none of it moves into your own garden.</p>
              <button type="button" className={buttonClass("primary")} onClick={startGrowing}>Start growing</button>
              <button type="button" className={buttonClass("ghost")} onClick={() => window.location.assign("/")}>Leave the demo</button>
            </div> }} />}
        overlay={<AttentionPanel id="attention-panel" open={open} hub={null} items={episodes}
          onClose={close} headingRef={heading} onEvidence={() => setPanel(null)}
          footer={<a className="ngds-attention__link" href="#/journal?event=alerts" onClick={close}>Alert history</a>} />}>
        {page.kind === "home" ? <HomeCarousel key={page.garden} ranked={ranked} initial={garden} current autoplay={!open}
          onChoose={choose} imageFor={id => gardens.find(g => g.id === id)?.imageId} greeting="Good to have you here." />
          : page.kind === "journal" ? <ExampleJournal page={page} />
          : "id" in page ? <ExampleObject key={key} page={page} homeHref={homeHref} />
          : <ReturnNotice page={page} homeHref={homeHref} />}
      </AppShell>
    </div>
  </DesignSystemRoot>;
}
