import { Brand } from "../../design-system/layout/Brand";
import { BookOpenText, type LucideIcon } from "lucide-react";
import { NavLink } from "react-router-dom";
import { useGardens } from "../../hooks/useGardens";
import "./Sidebar.css";

type NavItem = {
  to: string;
  label: string;
  icon: string | LucideIcon;
  end?: boolean;
};

const NAV: NavItem[] = [
  { to: "/", label: "Overview", icon: "⌂", end: true },
  { to: "/journal", label: "Journal", icon: BookOpenText },
  { to: "/nodes", label: "Nodes", icon: "✣" },
  { to: "/firmware", label: "Firmware", icon: "⇩" },
  { to: "/settings", label: "Settings", icon: "⚙" },
];

export function Sidebar() {
  const gardens = useGardens();

  const gardenList = gardens.data?.items ?? [];

  return (
    <aside className="sidebar">
      <div className="sidebar-header">
        <Brand />
      </div>

      <nav className="sidebar-nav">
        {NAV.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink key={item.to} to={item.to} end={item.end} className={navLinkClass}>
              <span className="sidebar-link-main">
                <span className="sidebar-link-icon">
                  {typeof Icon === "string" ? Icon : (
                    <Icon size={17} strokeWidth={1.8} aria-hidden="true" />
                  )}
                </span>
                {item.label}
              </span>
            </NavLink>
          );
        })}

        <div className="sidebar-section">
          <span className="sidebar-section-label">Gardens</span>
          {gardenList.length > 0 ? (
            gardenList.slice(0, 4).map((g) => (
              <NavLink key={g.garden_id} to={`/gardens/${g.garden_id}`} className={navLinkClass}>
                <span className="sidebar-link-main">
                  {/* Honest status dot. Per-garden health is not cleanly available
                      in the sidebar's data (useGardens() carries no health field;
                      useGardenHealth() is a hub-wide aggregate, not per-garden), so
                      we render a neutral "unknown" dot rather than a fake-green one. */}
                  <span className="sidebar-garden-dot sidebar-garden-dot--unknown" aria-hidden="true" />
                  {g.name}
                </span>
              </NavLink>
            ))
          ) : (
            <span className="sidebar-section-hint">No gardens yet</span>
          )}
        </div>
      </nav>
    </aside>
  );
}

function navLinkClass({ isActive }: { isActive: boolean }): string {
  return `sidebar-link ${isActive ? "sidebar-link--active" : ""}`;
}
