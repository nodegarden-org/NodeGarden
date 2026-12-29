import { useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import "./primitives.css";

export type TabItem = { id: string; label: string; content: ReactNode };

/**
 * Views of one object (DS-P03). Roving tab index; arrow keys, Home and End
 * move between tabs and activate them. When a tab must change the route,
 * use real links instead of this component.
 */
export function Tabs({
  label,
  tabs,
  selectedId,
  onSelect,
}: {
  /** Accessible name of the tab list. */
  label: string;
  tabs: readonly TabItem[];
  selectedId?: string;
  onSelect?: (id: string) => void;
}) {
  const baseId = useId();
  const [internal, setInternal] = useState(tabs[0]?.id);
  const current = selectedId ?? internal;
  const refs = useRef<Array<HTMLButtonElement | null>>([]);

  function select(index: number, focus: boolean) {
    const tab = tabs[index];
    if (!tab) return;
    setInternal(tab.id);
    onSelect?.(tab.id);
    if (focus) refs.current[index]?.focus();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    const last = tabs.length - 1;
    const next = {
      ArrowRight: index === last ? 0 : index + 1,
      ArrowLeft: index === 0 ? last : index - 1,
      Home: 0,
      End: last,
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    select(next, true);
  }

  return (
    <div>
      <div className="ngds-tablist" role="tablist" aria-label={label}>
        {tabs.map((tab, index) => {
          const selected = tab.id === current;
          return (
            <button
              key={tab.id}
              ref={(element) => { refs.current[index] = element; }}
              type="button"
              role="tab"
              id={`${baseId}-tab-${tab.id}`}
              aria-controls={`${baseId}-panel-${tab.id}`}
              aria-selected={selected}
              tabIndex={selected ? 0 : -1}
              className="ngds-tab"
              onClick={() => select(index, false)}
              onKeyDown={(event) => handleKeyDown(event, index)}
            >
              {tab.label}
            </button>
          );
        })}
      </div>
      {tabs.map((tab) => (
        <div
          key={tab.id}
          role="tabpanel"
          id={`${baseId}-panel-${tab.id}`}
          aria-labelledby={`${baseId}-tab-${tab.id}`}
          tabIndex={0}
          hidden={tab.id !== current}
          className="ngds-tabpanel"
        >
          {tab.content}
        </div>
      ))}
    </div>
  );
}
