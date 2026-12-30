import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import type { GardenListItem, ListResponse } from "../../../api/types";
import { ApiClientError } from "../../../api/client";
import { Button } from "../../../design-system/primitives/Button";
import { TextField } from "../../../design-system/primitives/Field";
import { gardenKeys, useCreateGarden, useCreateSystem } from "../../../hooks/useGardens";
import { Illustration } from "../../illustrations/Illustration";
import { gardenLabel } from "../../nodes/configurationModel";
import { PickGrid } from "../FirstPieces";
import { resolveOnboardingContext } from "../onboardingContext";
import type { WizardData } from "../OnboardingWizard";

const NEW = "__new__";
const PLUS = <Plus aria-hidden="true" />;
type Gardens = ListResponse<GardenListItem>;

type Props = {
  data: WizardData;
  gardens: GardenListItem[];
  onUpdate: (patch: Partial<WizardData>) => void;
  addingSystem: boolean;
  chooseNewSystem: (value: boolean) => void;
  connected: boolean;
};

/** Both creations are deliberate, immediate Hub writes. The mutation response
 * may arrive before the invalidated list. Keep its ID selected in either order. */
export function AssignStep({data, gardens, onUpdate, addingSystem, chooseNewSystem, connected}: Props) {
  const cache = useQueryClient();
  const [gardenName, setGardenName] = useState("");
  const [systemName, setSystemName] = useState("");
  const garden = gardens.find(item => item.garden_id === data.gardenId);
  const systems = garden?.systems ?? [];
  const createGarden = useCreateGarden();
  const createSystem = useCreateSystem();
  const writing = useRef(false);
  const busy = createGarden.isPending || createSystem.isPending;
  const gardenChoices = gardens.map(g => ({id:g.garden_id, name:g.name, imageId:g.image_id}));
  const systemChoices = systems.map(s => ({id:s.system_id, name:s.name, imageId:s.image_id}));

  function saveGarden() {
    if (writing.current || busy || !connected || !navigator.onLine || !gardenName.trim()) return;
    writing.current = true;
    createGarden.mutate({name:gardenName.trim()}, {
      onSuccess: created => {
        cache.setQueryData<Gardens>(gardenKeys.list(), list =>
          !list || list.items.some(g => g.garden_id === created.garden_id)
            ? list : {items:[...list.items, created]});
        onUpdate(resolveOnboardingContext(created.garden_id, null, [created]));
        setGardenName("");
        chooseNewSystem(false);
      },
      onSettled: () => { writing.current = false; },
    });
  }
  function saveSystem() {
    if (writing.current || busy || !connected || !navigator.onLine || !garden || !systemName.trim()) return;
    writing.current = true;
    createSystem.mutate({gardenId:garden.garden_id, name:systemName.trim()}, {
      onSuccess: created => {
        cache.setQueryData<Gardens>(gardenKeys.list(), list => list && ({items:list.items.map(g =>
          g.garden_id !== garden.garden_id || g.systems.some(s => s.system_id === created.system_id)
            ? g : {...g, systems:[...g.systems, created]})}));
        onUpdate({systemId:created.system_id, systemName:created.name});
        chooseNewSystem(false);
        setSystemName("");
      },
      onSettled: () => { writing.current = false; },
    });
  }
  function selectGarden(value: string) {
    if (busy) return;
    chooseNewSystem(false);
    setSystemName("");
    createSystem.reset();
    createGarden.reset();
    onUpdate(resolveOnboardingContext(value, null, gardens));
  }
  function selectSystem(value: string) {
    if (busy || !garden) return;
    chooseNewSystem(value === NEW);
    createSystem.reset();
    onUpdate(resolveOnboardingContext(garden.garden_id, value, gardens));
  }

  return <>
    <section className="fe-place" aria-labelledby={gardens.length ? undefined : "first-garden"} inert={busy}>
      {!gardens.length
        ? <h2 id="first-garden" className="fe-place__title">Where does it belong?</h2>
        : <PickGrid
          legend={<span className="fe-place__title">Where does it belong?</span>}
          name="garden"
          value={data.gardenId ?? NEW}
          onChange={selectGarden}
          options={[...gardenChoices.map(g => ({value:g.id, label:gardenLabel(g, gardenChoices),
            artwork:<Illustration kind="garden" imageId={g.imageId}/>})),
            {value:NEW, label:"Create a garden", icon:PLUS}]}
        />}
      {!garden && <InlineCreate connected={connected} label={gardens.length ? "New garden name" : "Name your garden"}
        placeholder="Kitchen Garden" value={gardenName} onChange={setGardenName}
        action="Create garden" onCreate={saveGarden} busy={busy} error={createGarden.error}/>}
    </section>
    {garden && <section className="fe-place fe-place--systems" data-systems={systems.length} inert={busy}>
      <PickGrid
        legend={<span className="fe-place__subtitle">Choose a system <span className="fe-optional">(optional)</span></span>}
        name="system" size="compact" clearable
        value={addingSystem ? NEW : data.systemId ?? ""}
        onChange={selectSystem}
        options={[...systemChoices.map(s => ({value:s.id, label:gardenLabel(s, systemChoices),
          artwork:<Illustration kind="system" imageId={s.imageId}/>})),
          {value:NEW, label:"Create a system", icon:PLUS}]}
      />
      {(addingSystem || data.systemId) && (
        <button type="button" className="fe-textbutton fe-place__clear" onClick={event => {
          event.currentTarget.closest("section")?.querySelector<HTMLInputElement>('input[name="system"]:checked')?.focus();
          selectSystem("");
        }}>{addingSystem ? "Cancel" : "Clear selection"}</button>
      )}
      {addingSystem && <InlineCreate connected={connected} label="New system name" placeholder="Raised Bed"
        value={systemName} onChange={setSystemName} action="Create system" onCreate={saveSystem}
        busy={busy} error={createSystem.error}/>}
    </section>}
  </>;
}

function InlineCreate({ connected, label, placeholder, value, onChange, action, onCreate, busy, error }: {
  connected:boolean; label:string; placeholder:string; value:string; onChange:(name:string) => void;
  action:string; onCreate:() => void; busy:boolean; error:Error|null;
}) {
  const failure = error instanceof ApiClientError && error.status === 409
    ? "A system with this name already exists in this garden."
    : "Save not confirmed. Check the list before trying again.";
  return (
    <div className="fe-inline-create">
      <TextField label={label} value={value} maxLength={100} onChange={e => onChange(e.target.value)} placeholder={placeholder}
        error={error ? failure : undefined}
        helper={connected ? "Saved to your hub right away." : <span role="status">Not sent. Reconnect, then choose {action}.</span>} />
      <Button variant="secondary" disabled={busy || !connected || !value.trim()} onClick={onCreate}>{action}</Button>
    </div>
  );
}
