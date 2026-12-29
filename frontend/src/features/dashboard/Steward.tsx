import {
  AlertTriangle,
  CircleHelp,
  Sprout,
} from "lucide-react";
import type { OverviewStewardModel } from "./dashboardModels";
import "./Steward.css";

export function Steward({ model }: { model: OverviewStewardModel }) {
  const Icon = model.state === "critical" || model.state === "warning"
    ? AlertTriangle
    : model.state === "readings-unavailable"
      ? CircleHelp
      : Sprout;

  return (
    <section
      className={`steward steward--${model.state}`}
      aria-label="Garden steward"
    >
      <span className="steward__icon" aria-hidden="true">
        <Icon size={model.state === "critical" ? 26 : 22} />
      </span>
      <div className="steward__text">
        <div className="steward__headline-row">
          <h2 className="steward__title">{model.headline}</h2>
          {model.pill && (
            <span className={`overview-pill overview-pill--${model.state}`}>
              {model.pill}
            </span>
          )}
        </div>
        <p className="steward__support">{model.supportingCopy}</p>
      </div>
    </section>
  );
}
