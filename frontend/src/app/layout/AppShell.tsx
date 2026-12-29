import { useCallback, useEffect, useRef, useState, type MouseEvent } from "react";
import { BookOpen, Cpu, House, Settings } from "lucide-react";
import { Outlet, useLocation, useNavigate } from "react-router-dom";
import { DesignSystemRoot } from "../../design-system/DesignSystemRoot";
// Preserve the P5 cascade. The responsive layout refines the product defaults.
import "../../design-system/primitives/primitives.css";
import "../../design-system/product/product.css";
import { AppShell as Shell, UtilityCapsule } from "../../design-system/layout/AppShell";
import { LivingAttentionPanel } from "../../features/alerts/LivingAttentionPanel";
import { RuleScopeDialog } from "../../features/alerts/RuleScopeDialog";
import { useAttention } from "../../features/alerts/useAttention";
import { useTheme } from "../../hooks/useTheme";
import { JournalEditorProvider } from "../../features/journal/JournalComposer";
import { useDraftProtection } from "../../hooks/useDraftGuard";
import { OverviewEntryGate } from "../../features/dashboard/OverviewEntryGate";
import { isOverviewEntryRoute } from "../../features/dashboard/entryStateModel";
import { useChannel, useConnectionStatus } from "../../providers/useWebSocket";
import { usePageReturn } from "./usePageReturn";
import "./AppShell.css";

export function AppShell() {
  const location = useLocation();
  const themeState = useTheme();
  useDraftProtection();
  const frame = <AppShellFrame themeState={themeState} />;
  if (isOverviewEntryRoute(location.pathname)) {
    return <OverviewEntryGate shell={frame} />;
  }
  return frame;
}

function AppShellFrame({ themeState }: { themeState: ReturnType<typeof useTheme> }) {
  const { theme, toggleTheme } = themeState;
  const { pathname, key } = useLocation();
  const navigate = useNavigate();
  const [panel, setPanel] = useState<string | null>(null);
  const open = panel === key;
  const [rules, setRules] = useState<string | null>(null);
  const dismissRules = useCallback(() => setRules(null), []);
  const bell = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  usePageReturn();
  useChannel("gardens");
  useChannel("alerts");
  const connected = useConnectionStatus() === "connected";
  const hub = connected ? "connected" : "unavailable";
  useChannel("nodes");
  const { summary, view, prepareOpen } = useAttention(open);
  const close = useCallback(() => {
    setPanel(null);
    bell.current?.focus({ preventScroll: true });
  }, []);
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

  // DS links remain actual links, including for modified clicks and new tabs.
  function follow(event: MouseEvent) {
    if (event.defaultPrevented || event.button || event.metaKey || event.altKey || event.ctrlKey || event.shiftKey) return;
    const link = (event.target as Element).closest<HTMLAnchorElement>("a[href^='/']");
    if (!link || link.target || link.hasAttribute("download") || link.origin !== window.location.origin
      || !/^\/(?:$|gardens\/|nodes(?:\/|$)|journal$|settings(?:\/|$)|firmware(?:\/|$)|onboarding(?:\/|$))/.test(link.pathname)) return;
    event.preventDefault();
    if (open) close();
    navigate(link.pathname + link.search + link.hash, { state: open ? { fromAttention: true } : null });
  }

  const home = pathname === "/";
  const settings = pathname === "/settings" || pathname.startsWith("/settings/");
  const hardwareFlow = /^\/nodes\/[^/]+\/config\/(?:hardware|wiring|interpret)(?:\/|$)/.test(pathname);
  const onboarding = pathname === "/onboarding" || pathname.startsWith("/onboarding/");
  const detail = pathname.startsWith("/gardens/") || (pathname.startsWith("/nodes/") && !hardwareFlow);
  const outlet = <JournalEditorProvider><Outlet context={{ panelOpen: open, connected }} /></JournalEditorProvider>;
  return (
    <DesignSystemRoot theme={theme}>
      <div onClick={follow}>
        <Shell brandHref="/" dock={[
          { id: "home", label: "Home", icon: <House aria-hidden />, href: "/", current: home, section: detail },
          { id: "journal", label: "Journal", icon: <BookOpen aria-hidden />, href: "/journal", current: pathname === "/journal" },
          { id: "hardware", label: "Hardware", icon: <Cpu aria-hidden />, href: "/nodes", current: onboarding || hardwareFlow || pathname === "/nodes" || pathname === "/firmware" || pathname.startsWith("/firmware/") },
          { id: "settings", label: "Settings", icon: <Settings aria-hidden />, href: "/settings", dividerBefore: true, current: settings },
        ]}
          utility={<UtilityCapsule ref={bell} hub={hub} hubName={window.location.hostname}
            attention={summary} panelId="attention-panel" panelOpen={open}
            onBell={() => { if (open) close(); else { prepareOpen(); setPanel(key); } }} theme={theme} onTheme={toggleTheme} />}
          overlay={<LivingAttentionPanel view={view} onClose={close} headingRef={heading}
            onRules={() => { close(); setRules(key); }} />}
        >
          {home || detail || settings || onboarding || hardwareFlow || pathname === "/journal" ? outlet : <div className="app-content">{outlet}</div>}
        </Shell>
        {rules === key && <RuleScopeDialog context={{ scopeType: "global", scopeId: null, label: "Everywhere" }}
          returnFocusRef={bell} onClose={dismissRules} />}
      </div>
    </DesignSystemRoot>
  );
}
