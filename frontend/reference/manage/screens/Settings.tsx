import { gardenLabel } from "../../first/model/gardenLabel";
import { useEffect } from "react";
import {
  Bell, ChevronDown, ChevronLeft, ChevronRight, Database, Film, Layers, Monitor, Moon,
  Palette, Plus, SlidersHorizontal, Sprout, Sun,
} from "lucide-react";
import { StateNotice } from "../../../src/design-system";
import { objectHref, type World } from "../../daily/world";
import { Title } from "../../first/screens/common";
import { TileToggle } from "../../shared/TileToggle";
import type { Appearance } from "../useAppearance";
import type { MediaHub } from "../mediaHub";
import type { AdvancedHub } from "../advancedHub";
import { AdvancedSettings } from "./AdvancedSettings";
import { MediaSettings } from "./MediaSettings";
import "./settings.css";
import type { NotificationHub } from "../notificationHub";
import { Notifications } from "./Notifications";

const categories = [
  { id: "appearance", name: "Appearance", description: "Theme and display", icon: Palette },
  { id: "gardens-systems", name: "Gardens & Systems", description: "Manage your growing spaces", icon: Sprout },
  { id: "data-storage", name: "Data & Storage", description: "Media storage and retention", icon: Database },
  { id: "notifications", name: "Notifications", description: "Delivery and alert channels", icon: Bell },
  { id: "timelapse", name: "Timelapse", description: "Video quality and frame rate", icon: Film },
] as const;

type Category = typeof categories[number]["id"] | "advanced";
const pathFor = (id: Category) => "/settings/" + id;

function Categories({ current }: { current?: Category }) {
  return <nav className="st-categories" aria-label="Settings categories">
    {categories.map(({ id, name, description, icon: Icon }) =>
      <a key={id} href={"#" + pathFor(id)} className="st-category" aria-current={current === id ? "page" : undefined}>
        <span className="st-icon"><Icon aria-hidden="true" /></span>
        <span><strong>{name}</strong><span className="st-description">{description}</span></span>
        <ChevronRight aria-hidden="true" />
      </a>)}
    <a className="st-advanced" href={current === "advanced" ? "#/settings" : "#" + pathFor("advanced")}
      aria-expanded={current === "advanced"}>
      <SlidersHorizontal aria-hidden="true" />Advanced settings<ChevronDown aria-hidden="true" />
    </a>
  </nav>;
}

const themes = [
  { choice: "light", label: "Light", icon: Sun },
  { choice: "dark", label: "Dark", icon: Moon },
  { choice: "system", label: "Match system", icon: Monitor },
] as const;

function AppearanceChoices({ appearance }: { appearance: Appearance }) {
  return <section aria-labelledby="st-theme">
    <h2 id="st-theme">Theme</h2>
    <ul className="ref-mgrid st-themes">
      {themes.map(({ choice, label, icon: Icon }) => {
        const selected = appearance.choice === choice;
        return <li className="ref-mtile" key={choice} data-selected={selected || undefined}>
          <TileToggle selected={selected} onClick={() => appearance.select(choice)}>
            {choice !== "system" && <span className="st-preview" data-ngds="v2" data-ngds-theme={choice} aria-hidden="true">
              <span /><span />
            </span>}
            <span className="st-label"><Icon aria-hidden="true" />{label}</span>
          </TileToggle>
        </li>;
      })}
    </ul>
    <p className="st-description" role="status">{appearance.temporary
      ? "Applied for this visit. Your browser couldn’t save this preference."
      : "Applies to this browser."}</p>
  </section>;
}

const routable = (id: string) => /^[a-z0-9-]+$/.test(id);

function Spaces({ world }: { world: World }) {
  const offline = world.hub !== "connected";
  return <div className="st-spaces">
    {offline && <StateNotice kind="unavailable" title="Hub disconnected">
      {world.gardens.length ? "Showing last known gardens and systems." : "Growing spaces are unavailable."}
    </StateNotice>}
    {!offline && !world.gardens.length && <StateNotice kind="empty" title="No gardens yet">
      Create your first garden to organise your growing spaces.
    </StateNotice>}
    {world.gardens.map(garden => {
      if (!routable(garden.id)) return <p key={garden.id}>{garden.name} · Garden unavailable</p>;
      const count = garden.systemIds.length;
      return <section className="st-garden" key={garden.id}>
        <a className="st-space" href={objectHref("gardens", garden.id)}>
          <Sprout aria-hidden="true" />
          <span><strong>{gardenLabel(garden, world.gardens)}</strong><span className="st-description">
            {count ? count + (count === 1 ? " system" : " systems") : "No systems"}
          </span></span>
          <ChevronRight aria-hidden="true" />
        </a>
        {garden.systemIds.map(id => {
          const system = world.systems.get(id);
          if (!system || system.id !== id || !routable(id) || system.gardenId !== garden.id) {
            return <p key={id} className="ngds-helper">System unavailable</p>;
          }
          return <a key={id} href={objectHref("systems", id)} className="st-space">
            <Layers aria-hidden="true" /><span>{system.name}</span><ChevronRight aria-hidden="true" />
          </a>;
        })}
      </section>;
    })}
    {!offline && <a className="st-create" href="#/start/garden"><Plus aria-hidden="true" />Create garden</a>}
  </div>;
}

export function Settings({ path, world, appearance, media, advanced, notifications }: { path: string; world: World; appearance: Appearance; media: MediaHub; advanced: AdvancedHub; notifications: NotificationHub }) {
  // Start the mobile workspace below the simulation controls. They stay
  // accessible above the shell, without pushing actions under the dock.
  useEffect(() => {
    if (window.matchMedia("(max-width: 849px)").matches) {
      document.querySelector(".ngds-shell__header")?.scrollIntoView({ block: "start" });
    }
  }, [path]);
  const overview = path === "/settings";
  const category = categories.find(c => pathFor(c.id) === path);
  const notificationRoute = path === pathFor("notifications") || path.startsWith(pathFor("notifications") + "/");
  const current = notificationRoute ? "notifications" : path === pathFor("advanced") ? "advanced" : category?.id;
  const name = current === "advanced" ? "Advanced settings" : category?.name;
  return <div className="ref-workspace ref-settings" data-overview={overview || undefined}>
    {overview && <Title>Settings</Title>}
    <Categories current={current} />
    {!overview && <div className="st-content">
      {notificationRoute ? <Notifications path={path} hub={notifications} offline={world.hub !== "connected"} /> : <>
      <a className="st-back" href="#/settings"><ChevronLeft aria-hidden="true" />Settings</a>
      <Title>{name ?? "Category unavailable"}</Title>
      {current === "appearance" ? <AppearanceChoices appearance={appearance} />
        : current === "gardens-systems" ? <Spaces world={world} />
        : current === "advanced" ? <AdvancedSettings hub={advanced} offline={world.hub !== "connected"} />
        : current === "data-storage" || current === "timelapse"
          ? <MediaSettings hub={media} offline={world.hub !== "connected"} video={current === "timelapse"} />
        : <StateNotice kind="info" title={name ? "Unavailable in this reference" : "Unknown Settings link"}>
          {name ? "This category is part of a later Settings release." : "Return to Settings to choose a category."}
        </StateNotice>}
      </>}
    </div>}
  </div>;
}
