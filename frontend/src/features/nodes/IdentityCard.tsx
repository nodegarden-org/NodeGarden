import { useRef, useState } from "react";
import { Tag } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import type { NodeSnapshot, NodeActionAvailabilityMap } from "../../api/nodeDetail";
import { ApiClientError } from "../../api/client";
import { getNode, patchNode } from "../../api/nodes";
import { TextField, SelectField } from "../../design-system/primitives/Field";
import { useGardens, gardenKeys } from "../../hooks/useGardens";
import { gardenHealthKeys } from "../../hooks/useGardenHealth";
import { nodeKeys } from "../../hooks/useNodes";
import { alertKeys } from "../../hooks/useAlerts";
import { fleetKeys } from "../../hooks/fleetKeys";
import { useDraftGuard } from "../../hooks/useDraftGuard";
import { Card } from "./ConfigurationCard";
import { Actions, Rows } from "./ConfigurationFields";
import { gardenLabel, identityOf, sameIdentity } from "./configurationModel";

export function IdentityCard({node, actions, live}: {node: NodeSnapshot; actions: NodeActionAvailabilityMap | null; live: boolean}) {
  const {data, isError} = useGardens();
  const client = useQueryClient();
  const current = identityOf(node);
  type Identity = typeof current;
  const [base, begin] = useState(current);
  const [draft, edit] = useState<Identity | null>(null);
  const [status, report] = useState("");
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const moving = !!draft && (draft.garden_id !== base.garden_id || draft.system_id !== base.system_id);
  const renamed = !!draft && draft.name.trim() !== base.name;
  useDraftGuard(!!draft && (moving || draft.name !== base.name));
  const gardens = data?.items ?? [];
  const selected = gardens.find(g=>g.garden_id === (draft ?? current).garden_id);
  const systems = selected?.systems ?? [];
  const choices = gardens.map(g => ({id:g.garden_id,name:g.name}));
  const places = systems.map(s => ({id:s.system_id,name:s.name}));
  const rename = actions?.rename_node, move = actions?.move_node;
  const canRename = rename?.availability === "immediate";
  const canMove = move?.availability === "immediate" && !isError && !!gardens.length;
  const conflict = !!draft && !sameIdentity(base,current);
  const blocked = !live || busy || (!canRename && !canMove);
  const valid = !!draft && !blocked && !conflict && !!draft.name.trim() && draft.name.trim().length <= 100 &&
    (!renamed || canRename) && (!moving || (canMove && !!selected && (!draft.system_id || places.some(s => s.id === draft.system_id)))) && (renamed || moving);
  const finish = () => {
    edit(null);
    requestAnimationFrame(() => trigger.current?.focus({preventScroll:true}));
  };
  async function submit() {
    if (!draft || !valid || sending.current) return;
    const next = {...draft,name:draft.name.trim()};
    const matches = (saved:NodeSnapshot) => saved.node_id === node.node_id && saved.registration_id === node.registration_id && sameIdentity(next,saved);
    sending.current = true;
    setBusy(true);
    report("Saving on the hub…");
    try {
      const saved = await patchNode(node.node_id, {
        expected_registration_id: node.registration_id, expected_identity: base,
        ...(renamed ? {name:next.name} : {}), ...(moving ? {garden_id:next.garden_id!,system_id:next.system_id} : {}),
      });
      if (matches(saved)) { report("Saved on the hub."); finish(); }
      else report("Registration or assignment changed. Check the current details.");
    } catch (e) {
      if (e instanceof ApiClientError && e.status && e.status < 500) {
        report("The hub refused this change. " + e.message);
      } else {
        report("No answer from the hub. Checking the saved details before you can edit again.");
        const latest = await getNode(node.node_id).catch(()=>null);
        if (latest && matches(latest)) { report("Saved details confirmed on the hub."); finish(); }
        else report(latest ? "The hub reports different details. Review the node before saving." : "Save outcome unknown. Check the node before saving again.");
      }
    } finally {
      await Promise.all([nodeKeys.detail(node.node_id), nodeKeys.lists(), gardenKeys.all, gardenHealthKeys.detail(),
        fleetKeys.all, alertKeys.rules(), alertKeys.impactPreviews()].map(queryKey=>client.invalidateQueries({queryKey})));
      sending.current=false;
      setBusy(false);
    }
  }
  const garden = choices.find(g => g.id === current.garden_id);
  const system = places.find(s => s.id === current.system_id);
  return <Card title="Identity & placement" icon={<Tag aria-hidden="true" />} action={!draft &&
    <button type="button" className="nc-sectionaction" ref={trigger} aria-disabled={blocked}
      onClick={()=>{ if(!blocked){ report(""); begin(current); edit(current); } }}>Edit</button>}>
    {draft ? <form onSubmit={e=>{ e.preventDefault(); void submit(); }}>
      <TextField label="Name" autoFocus required maxLength={100} disabled={busy || !canRename}
        value={draft.name} onChange={e=>edit({...draft,name:e.target.value})} error={draft.name.trim()?undefined:"Give the node a name."} />
      <SelectField label="Garden" value={draft.garden_id ?? ""} disabled={busy || !canMove}
        options={choices.map(g=>({value:g.id,label:gardenLabel(g,choices)}))}
        onChange={e=>edit({...draft,garden_id:e.target.value,system_id:null})} />
      <SelectField label="System" value={draft.system_id ?? ""} disabled={busy || !canMove}
        options={[{value:"", label:"Garden-wide · no System"}, ...places.map(s=>({value:s.id,label:gardenLabel(s,places)}))]}
        onChange={e=>edit({...draft,system_id:e.target.value || null})}/>
      {moving && <p className="ngds-helper">The hub moves this node immediately. It keeps running and its history moves with it.</p>}
      {conflict && <p role="alert">Node details changed. Cancel and reopen to review the latest values.</p>}
      <Actions disabled={!valid} cancel={finish} busy={busy} />
    </form> : <Rows rows={[{label:"Name",value:node.name},
      {label:"Garden", value:garden ? gardenLabel(garden,choices) : node.garden_name ?? node.garden_id ?? "Unknown"},
      {label:"System",value:system ? gardenLabel(system,places) : node.system_name ?? node.system_id ?? "None · direct Garden node"}]} />}
    {rename?.reason_message && <p>{rename.reason_message}</p>}
    {move?.reason_message && <p>{move.reason_message}</p>}
    <div role="status" className="nc-nc__feedback">{status}</div>
  </Card>;
}
