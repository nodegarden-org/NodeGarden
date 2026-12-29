import { Link, Navigate, useLocation } from "react-router-dom";
import { useContext } from "react";
import {
  Bell, ChevronDown, ChevronLeft, ChevronRight, Database, Film, Layers, Monitor, Moon,
  Palette, Plus, SlidersHorizontal, Sprout, Sun,
} from "lucide-react";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import { useGardens } from "../../hooks/useGardens";
import { useNodes } from "../../hooks/useNodes";
import { useTheme } from "../../hooks/useTheme";
import { livingCurrent } from "../../hooks/useLivingCurrent";
import { WSContext } from "../../providers/WebSocketContext";
import { useChannel, useConnectionStatus } from "../../providers/useWebSocket";
import { AlertRulesButton } from "../alerts/RuleScopeDialog";
import { gardenLabel } from "../nodes/configurationModel";
import { Title } from "../onboarding/hardware/common";
import { TileToggle } from "../onboarding/hardware/TileToggle";
import "./SettingsPage.css";
import { AdvancedSettings } from "./AdvancedSettings";
import { MediaSettings } from "./MediaSettings";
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
      <Link key={id} to={pathFor(id)} className="st-category" aria-current={current === id ? "page" : undefined}>
        <span className="st-icon"><Icon aria-hidden="true" /></span>
        <span><strong>{name}</strong><span className="st-description">{description}</span></span>
        <ChevronRight aria-hidden="true" />
      </Link>)}
    <Link className="st-advanced" to={current === "advanced" ? "/settings" : pathFor("advanced")}
      aria-expanded={current === "advanced"}>
      <SlidersHorizontal aria-hidden="true" />Advanced settings<ChevronDown aria-hidden="true" />
    </Link>
  </nav>;
}

const themes = [
  { choice: "light", label: "Light", icon: Sun },
  { choice: "dark", label: "Dark", icon: Moon },
  { choice: "system", label: "Match system", icon: Monitor },
] as const;

function AppearanceChoices() {
  const appearance = useTheme();
  return <section aria-labelledby="st-theme">
    <h2 id="st-theme">Theme</h2>
    <ul className="sw-mgrid st-themes">
      {themes.map(({ choice, label, icon: Icon }) => {
        const selected = appearance.choice === choice;
        return <li className="sw-mtile" key={choice} data-selected={selected || undefined}>
          <TileToggle selected={selected} onClick={() => appearance.setChoice(choice)}>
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

// A production ID occupies one path segment. Preserve case, underscores and
// other real IDs even when they differ from the generated ID format.
function segment(id: string) {
  return typeof id === "string" && id.trim() && id !== "." && id !== ".." && !/[/\\]/.test(id)
    ? encodeURIComponent(id) : null;
}

function Spaces() {
  const { status, reconnectedAt } = useContext(WSContext)!;
  const query = useGardens();
  const gardens = query.data?.items;
  const current = livingCurrent(status, reconnectedAt, [query]);
  const names = gardens?.map(({ garden_id: id, name }) => ({ id, name })) ?? [];
  // /gardens nests systems under their owning garden. Ambiguous membership
  // cannot establish a safe destination, even if the names match.
  const owners = new Map<string, string | null>();
  for (const garden of gardens ?? []) {
    for (const system of garden.systems) {
      const id = system.system_id;
      const mismatch = "garden_id" in system && system.garden_id !== garden.garden_id;
      owners.set(id, owners.has(id) || mismatch ? null : garden.garden_id);
    }
  }

  return <div className="st-spaces" aria-busy={query.isFetching}>
    {!current && <StateNotice kind="unavailable" title={status !== "connected" ? "Hub disconnected" :
      query.isFetching ? "Checking gardens and systems…" : "Growing spaces unavailable"}>
      {gardens?.length ? "Showing last known gardens and systems." :
        gardens ? "No gardens at the last check." : "Growing spaces are unavailable."}
    </StateNotice>}
    {current && gardens?.length === 0 && <StateNotice kind="empty" title="No gardens yet">
      Create your first garden to organise your growing spaces.
    </StateNotice>}
    {gardens?.map(garden => {
      const id = segment(garden.garden_id);
      if (!id) return <p key={garden.garden_id}>{garden.name} · Garden unavailable</p>;
      const path = "/gardens/" + id;
      const count = garden.systems.length;
      return <section className="st-garden" key={id}>
        <Link className="st-space" to={path} data-return-id={path}>
          <Sprout aria-hidden="true" />
          <span><strong>{gardenLabel({ id: garden.garden_id, name: garden.name }, names)}</strong>
            <span className="st-description">{count ? count + (count === 1 ? " system" : " systems") : "No systems"}</span>
          </span>
          <ChevronRight aria-hidden="true" />
        </Link>
        {garden.systems.map(system => {
          const child = segment(system.system_id);
          if (!child || owners.get(system.system_id) !== garden.garden_id) {
            return <p key={system.system_id} className="ngds-helper">System unavailable</p>;
          }
          const target = path + "/systems/" + child;
          return <Link key={child} to={target} data-return-id={target} className="st-space">
            <Layers aria-hidden="true" /><span>{system.name}</span><ChevronRight aria-hidden="true" />
          </Link>;
        })}
      </section>;
    })}
    {current && <Link className="st-create" to="/onboarding?path=garden"><Plus aria-hidden="true" />Create garden</Link>}
  </div>;
}

function CameraEvents({ id }: { id: string }) {
  useChannel("camera:" + id);
  return null;
}

// Camera events are per node. Listen only while the aggregate is visible.
function MediaEvents() {
  useChannel("nodes");
  const nodes = useNodes();
  return nodes.data?.items.map(node => node.camera_capable || node.has_camera
    ? <CameraEvents key={node.node_id} id={node.node_id} /> : null);
}

export default function SettingsPage() {
  const { pathname, search, hash } = useLocation();
  const offline = useConnectionStatus() !== "connected";
  const path = pathname.replace(/\/+$/, "");
  const overview = path === "/settings";
  if (overview && hash) {
    const section = hash.slice(1).replace(/-title$/, "");
    const target = categories.find(c => c.id === section)?.id ??
      (["advanced", "node-connectivity", "calibration", "network-security"].includes(section) ? "advanced" : null);
    if (target) return <Navigate replace to={pathFor(target) + search} />;
  }
  const category = categories.find(c => pathFor(c.id) === path);
  const notifications = path === pathFor("notifications") || path.startsWith(pathFor("notifications") + "/");
  const current = notifications ? "notifications" : path === pathFor("advanced") ? "advanced" : category?.id;
  const name = current === "advanced" ? "Advanced settings" : category?.name;
  return <div className="fe-workspace living-settings" data-overview={overview || undefined}>
    {overview && <Title>Settings</Title>}
    <Categories current={current} />
    {!overview && <div className="st-content">
      {notifications ? <Notifications path={path} offline={offline} rules={
        <AlertRulesButton context={{ scopeType: "global", scopeId: null, label: "every node" }}
          className="nc-sectionaction" label="Manage global rules…" />
      } /> : <>
        <Link className="st-back" to="/settings"><ChevronLeft aria-hidden="true" />Settings</Link>
        <Title key={path}>{name ?? "Category unavailable"}</Title>
        {current === "appearance" ? <AppearanceChoices />
          : current === "gardens-systems" ? <Spaces />
          : current === "advanced" ? <AdvancedSettings offline={offline} />
          : current === "data-storage" || current === "timelapse"
            ? <>
              {current === "data-storage" && <MediaEvents />}
              <MediaSettings key={current} offline={offline} video={current === "timelapse"} />
            </>
          : <StateNotice kind="info" title="Unknown Settings link">Return to Settings to choose a category.</StateNotice>}
      </>}
    </div>}
  </div>;
}
