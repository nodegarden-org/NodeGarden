import { Brand } from "../../design-system/layout/Brand";
import { ArrowRight, CloudOff, Moon, Sun, Wifi } from "lucide-react";
import { DesignSystemRoot } from "../../design-system/DesignSystemRoot";
import { Illustration } from "../illustrations/Artwork";
import type { ThemeMode } from "../../hooks/useTheme";
import "../onboarding/first.css";
import { Title } from "../onboarding/FirstPieces";

export function FirstRunPage({
  hub,
  theme,
  onTheme,
  onExplore,
  onStart,
}: {
  hub: "connected" | "unavailable";
  theme: ThemeMode;
  onTheme: () => void;
  onExplore: () => void;
  onStart: () => void;
}) {
  return (
    <DesignSystemRoot theme={theme}>
    <div className="fe-welcome">
      <header className="fe-boot__top">
        <span className="ngds-brand" aria-label="NodeGarden">
          <Brand />
        </span>
        <div className="fe-boot__tools">
          <span className="fe-welcome__hub" data-hub={hub}>
            {hub === "connected" ? <Wifi aria-hidden="true" /> : <CloudOff aria-hidden="true" />}
            {hub === "connected" ? "Hub connected" : "Hub unavailable"}
          </span>
          <button type="button" className="ngds-capsule__button" aria-label={theme === "light" ? "Switch to dark theme" : "Switch to light theme"} onClick={onTheme}>
            {theme === "light" ? <Moon aria-hidden="true" /> : <Sun aria-hidden="true" />}
          </button>
        </div>
      </header>
      <main className="fe-welcome__main" id="ngds-main" tabIndex={-1}>
        <div className="fe-welcome__hero">
          <Title lead={hub === "connected" ? "Your hub is ready. Look around first, or start with your own plants." : "Reconnect to your hub to start growing."}>Welcome to <span className="fe-welcome__name">NodeGarden</span></Title>
        </div>
        <div className="fe-welcome__choices">
          <button type="button" className="fe-choice" onClick={onExplore}>
            <span className="fe-choice__art"><Illustration kind="system" imageId="system.grow-tower.strawberry" large /></span>
            <span className="fe-choice__text">
              <span className="fe-choice__title">Explore NodeGarden</span>
              <span className="fe-choice__body">See how NodeGarden works without changing your hub.</span>
            </span>
            <span className="fe-choice__go" aria-hidden="true"><span className="fe-choice__go-label">Look around</span><ArrowRight /></span>
          </button>
          <button type="button" className="fe-choice" data-primary="true" onClick={onStart}>
            <span className="fe-choice__art"><Illustration kind="system" imageId="system.pot.herbs" large /></span>
            <span className="fe-choice__text">
              <span className="fe-choice__title">Start growing</span>
              <span className="fe-choice__body">Set up your first node and garden, guided step by step.</span>
            </span>
            <span className="fe-choice__go" aria-hidden="true"><span className="fe-choice__go-label">Get started</span><ArrowRight /></span>
          </button>
        </div>
      </main>
    </div>
    </DesignSystemRoot>
  );
}
