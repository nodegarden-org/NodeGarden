import { SlidersHorizontal } from "lucide-react";
import { Button } from "../../design-system/primitives/Button";
import { SelectField } from "../../design-system/primitives/Field";
import type { JournalFilterOption, JournalFilterOptionsResponse } from "../../api/journal";
import { EVENT_FILTER_OPTIONS, TYPE_FILTER_OPTIONS } from "./journalOptions";
import { initial, scopes, type Filters } from "./journalWindow";
import { contextTarget, type Topology } from "./journalLinks";

export function JournalFilters({ filters, change, options, topology, open, setOpen }: {
  topology?: Topology;
  open: boolean;
  setOpen: (open: boolean) => void;
  filters: Filters; change: (next: Filters) => void; options?: Pick<JournalFilterOptionsResponse, "gardens" | "systems" | "nodes">;
}) {
  const labelFor = (entity_type: typeof scopes[number], option: JournalFilterOption) =>
    topology ? contextTarget(topology, { ...option, entity_type }).label : option.snapshot_name || option.entity_id;
  const valueOf = (o: JournalFilterOption) => JSON.stringify([o.entity_id, o.registration_id ?? null]);
  function choicesFor(key: typeof scopes[number]) {
    const selected = filters[key];
    const optionsHere = options?.[`${key}s`] ?? [];
    const visible = selected && !optionsHere.some(o => valueOf(o) === valueOf(selected))
      ? [selected, ...optionsHere] : optionsHere;
    const labels = visible.map(o => labelFor(key, o));
    return visible.map((option, index) => {
      const label = labels[index];
      const duplicate = labels.indexOf(label) !== labels.lastIndexOf(label);
      return {
        option, value: valueOf(option),
        label: duplicate ? label + " · " + (option.registration_id?.slice(0, 8) ?? option.entity_id) : label,
      };
    });
  }
  const active = [
    filters.subtype !== "all" && TYPE_FILTER_OPTIONS.find(([key]) => key === filters.subtype)?.[1],
    ...scopes.map(key => {
      const selected = filters[key];
      return selected && choicesFor(key).find(o => o.value === valueOf(selected))?.label;
    }),
  ].filter(Boolean);
  return (
    <>
      <div className="jn-bar jn-filterbar">
        <div className="jn-viewswitch" role="group" aria-label="Event type">
          {EVENT_FILTER_OPTIONS.map(([eventType, label]) => (
            <button key={eventType} type="button" aria-pressed={filters.eventType === eventType}
              onClick={() => change({ ...filters, eventType, subtype: eventType === "manual" ? filters.subtype : "all" })}>
              {eventType === "all" ? "All" : label}
            </button>
          ))}
        </div>
        <Button variant="ghost" aria-controls="jn-filters" aria-expanded={open}
          icon={<SlidersHorizontal aria-hidden="true" />} onClick={() => setOpen(!open)}>Filters</Button>
      </div>
      <div id="jn-filters" hidden={!open}>
        <div className="jn-fields">
          <SelectField label="Entry type" value={filters.subtype}
            options={TYPE_FILTER_OPTIONS.map(([value, label]) => ({ value, label }))}
            onChange={e => {
              const subtype = TYPE_FILTER_OPTIONS.find(([v]) => v === e.target.value)?.[0] ?? "all";
              change({ ...filters, subtype, eventType: subtype === "all" ? filters.eventType : "manual" });
            }} />
          {scopes.map(key => {
            const selected = filters[key];
            const choices = choicesFor(key);
            return <SelectField key={key} label={key[0].toUpperCase() + key.slice(1)} value={selected ? valueOf(selected) : ""}
              options={[{ value: "", label: "All " + key + "s" }, ...choices]}
              onChange={e => change({
                ...filters, ...(key === "garden" && { system: undefined }), ...(key !== "node" && { node: undefined }),
                [key]: choices.find(o => o.value === e.target.value)?.option,
              })} />;
          })}
        </div>
      </div>
      {active.length > 0 && <div className="jn-bar jn-muted">
        <span>{active.join(" · ")}</span><Button variant="ghost" onClick={() => change(initial)}>Clear filters</Button>
      </div>}
    </>
  );
}
