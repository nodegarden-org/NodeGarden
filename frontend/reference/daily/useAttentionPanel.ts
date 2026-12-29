import { createContext, useCallback, useEffect, useRef, useState } from "react";

export type AttentionControls = {
  open: boolean;
  headingRef: React.RefObject<HTMLHeadingElement | null>;
  bellRef: React.RefObject<HTMLButtonElement | null>;
  onClose: () => void;
  onEvidence: (href: string) => void;
};

export const AttentionContext = createContext<AttentionControls | null>(null);

/** Shared by the installation shell and its guided setup routes. */
export function useAttentionPanel() {
  const [panelOpen, setPanelOpen] = useState(false);
  const bellRef = useRef<HTMLButtonElement>(null);
  const panelHeadingRef = useRef<HTMLHeadingElement>(null);
  const openPanel = () => setPanelOpen(true);
  const closePanel = useCallback(() => {
    setPanelOpen(false);
    bellRef.current?.focus();
  }, []);
  useEffect(() => {
    if (!panelOpen) return;
    const heading = panelHeadingRef.current;
    heading?.focus();
    const panel = heading?.closest("#attention-panel");
    if (!panel) return;

    // The panel is non-modal. Let Tab and Shift+Tab keep their destination.
    // Escape and explicit Close still use closePanel to restore the bell.
    const leave = (event: FocusEvent) => {
      const target = event.target;
      if (target instanceof Node && !panel.contains(target) && !bellRef.current?.contains(target)) {
        setPanelOpen(false);
      }
    };
    document.addEventListener("focusin", leave);
    return () => document.removeEventListener("focusin", leave);
  }, [panelOpen]);
  return { panelOpen, bellRef, panelHeadingRef, openPanel, closePanel, setPanelOpen };
}
