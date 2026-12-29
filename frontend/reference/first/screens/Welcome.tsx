/**
 * First-run Welcome (UX W09B.1–2). Shellless and warm; two illustrated
 * choices. Owner revision P3-OE1 (PROVISIONAL): a landing-like hero with
 * the two choices side by side on wide screens, and two compact
 * horizontal rows (art left, text and affordance right) on phones. Shown because the fixture hub reports first run AND an empty
 * topology, never because of browser storage. Exact copy is OPEN.
 */
import { Brand } from "../../../src/design-system/layout/Brand";
import { ArrowRight, CloudOff, Moon, Sun, Wifi } from "lucide-react";
import { SchematicArt, type DsTheme } from "../../../src/design-system";
import { Title } from "./common";

export function WelcomeScreen({
  hub,
  theme,
  onTheme,
  onExplore,
  onStart,
  firstRun,
}: {
  hub: "connected" | "unavailable";
  theme: DsTheme;
  onTheme: () => void;
  onExplore: () => void;
  onStart: () => void;
  firstRun: boolean;
}) {
  return (
    <div className="ref-welcome">
      <header className="ref-boot__top">
        <span className="ngds-brand" aria-label="NodeGarden">
          <Brand />
        </span>
        <div className="ref-boot__tools">
          <span className="ref-welcome__hub" data-hub={hub}>
            {hub === "connected" ? <Wifi aria-hidden="true" /> : <CloudOff aria-hidden="true" />}
            {hub === "connected" ? "Hub connected" : "Hub unavailable"}
          </span>
          <button type="button" className="ngds-capsule__button" aria-label={theme === "light" ? "Switch to dark theme" : "Switch to light theme"} onClick={onTheme}>
            {theme === "light" ? <Moon aria-hidden="true" /> : <Sun aria-hidden="true" />}
          </button>
        </div>
      </header>
      <main className="ref-welcome__main" id="ngds-main" tabIndex={-1}>
        <div className="ref-welcome__hero">
          <Title lead={hub === "connected" ? "Your hub is ready. Look around first, or start with your own plants." : "Explore the demo or prepare your setup. Reconnect to save changes."}>Welcome to <span className="ref-welcome__name">NodeGarden</span></Title>
        </div>
        <div className="ref-welcome__choices">
          <button type="button" className="ref-choice" onClick={onExplore}>
            <span className="ref-choice__art"><SchematicArt art="garden_hydro" decorative /></span>
            <span className="ref-choice__text">
              <span className="ref-choice__title">Explore NodeGarden</span>
              <span className="ref-choice__body">Two example gardens with sample readings. Nothing there touches your hub.</span>
            </span>
            <span className="ref-choice__go" aria-hidden="true"><span className="ref-choice__go-label">Look around</span><ArrowRight /></span>
          </button>
          <button type="button" className="ref-choice" data-primary="true" onClick={onStart}>
            <span className="ref-choice__art"><SchematicArt art="growth_young" decorative /></span>
            <span className="ref-choice__text">
              <span className="ref-choice__title">Start growing</span>
              <span className="ref-choice__body">Set up your first node and garden, guided step by step.</span>
            </span>
            <span className="ref-choice__go" aria-hidden="true"><span className="ref-choice__go-label">Get started</span><ArrowRight /></span>
          </button>
        </div>
        {!firstRun && <p className="ngds-helper ref-welcome__more"><a className="ref-link" href="#/">Go to your gardens</a></p>}
      </main>
    </div>
  );
}
