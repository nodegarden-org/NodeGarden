import { CircleHelp, Package, TriangleAlert, Usb, Wifi } from "lucide-react";
import type { OtaUploadResponse } from "../../api/firmware";
import { presentArtifactVerdict, shortSha } from "./otaPresentation";

/** Publication and the OTA check are separate facts. A read or integrity
 * failure never establishes USB compatibility. */
export function UploadVerdict({ uploaded }: { uploaded: OtaUploadResponse }) {
  const verdict = presentArtifactVerdict(uploaded.ota_v1);
  const ota = verdict.kind === "ota";
  const usb = verdict.kind === "usb_only";
  const Icon = ota ? Wifi : usb ? Usb : verdict.kind === "invalid" ? TriangleAlert : CircleHelp;
  const title = ota ? "Installs over the air" : usb ? "Installs over USB only" : verdict.label ?? "Not checked";
  const message = ota ? "Your hub found its over-the-air identity, and checks the file again before every update."
    : usb ? verdict.reason?.message ?? verdict.message : verdict.message;
  return (
    <div className="hw-fwsel" data-install={verdict.kind} role="status">
      <div className="hw-fwsel__row hw-fwsel__row--main">
        <span className="hw-fwsel__icon" aria-hidden="true"><Package /></span>
        <div className="hw-fwsel__body">
          <p className="hw-fwsel__label">Your hub's current firmware</p>
          <p className="hw-fwsel__version">{uploaded.version}</p>
          <p className="hw-fwsel__context hw-mono">{uploaded.build_hash} · {shortSha(uploaded.sha256)}</p>
        </div>
      </div>
      <div className="hw-fwsel__row" data-row="install" data-kind={verdict.kind}>
        <span className="hw-fwsel__icon" aria-hidden="true"><Icon /></span>
        <div className="hw-fwsel__body">
          <p className="hw-fwsel__title">{title}</p>
          <p className="hw-fwsel__text">{message}</p>
        </div>
      </div>
    </div>
  );
}
