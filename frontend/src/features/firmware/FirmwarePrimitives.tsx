import type { ReactNode } from "react";
import { ArrowRight } from "lucide-react";
import { buttonClass } from "../../design-system/primitives/buttonClass";
import type { FirmwareNode } from "./firmwareModel";

// The production shell handles page entry focus and Browser Back.
export function Title({ children, lead }: { children: ReactNode; lead?: ReactNode }) {
  return (
    <div className="hw-title">
      <h1 id="page-title" tabIndex={-1} className="hw-title__h">{children}</h1>
      {lead && <p className="hw-title__lead">{lead}</p>}
    </div>
  );
}

/** A full-width link styled as a button (the Living Apply action column). */
export function BlockLink({ variant, href, children, onClick }: { variant: "primary" | "secondary"; href: string; children: ReactNode; onClick?: () => void }) {
  return <a className={buttonClass(variant, { block: true })} href={href} onClick={onClick}>{children}</a>;
}

export function Place({ node }: { node: FirmwareNode }) {
  return node.garden ? <span className="hw-fwcard__place">{node.garden}{node.system ? ` · ${node.system}` : ""}</span> : null;
}

export function Versions({ node, id }: { node: FirmwareNode; id?: string }) {
  return (
    <span className="hw-fwcard__versions" id={id}>
      <span>{node.from}</span>
      {node.to && <><ArrowRight aria-hidden="true" /><span className="ngds-sr-only"> to </span><span className="hw-fwcard__to">{node.to}</span></>}
    </span>
  );
}
