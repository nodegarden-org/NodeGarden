import type { JournalItemDetail, JournalScope } from "../../api/journal";
import type { GardenListItem, NodeListItem } from "../../api/types";
import { gardenLabel } from "../nodes/configurationModel";
import { editEntry, scopeKey } from "./journalAuthor";

export function destinations(gardens: GardenListItem[], nodes: NodeListItem[], base?: JournalItemDetail) {
  const choices = new Map<string, { label: string; scope: JournalScope }>();
  const add = (scope: JournalScope, label: string) => choices.set(scopeKey(scope), { scope, label });
  const names = gardens.map(({ garden_id: id, name }) => ({ id, name }));
  add({ type: "global" }, "Global journal");
  for (const garden of names) add({ type: "garden", id: garden.id }, "Garden · " + gardenLabel(garden, names));
  for (const garden of gardens) {
    const parent = gardenLabel({ id: garden.garden_id, name: garden.name }, names);
    for (const system of garden.systems) {
      add({ type: "system", id: system.system_id }, "System · " + system.name + " · " + parent);
    }
  }
  for (const node of nodes) {
    if (!node.registration_id || node.provisioning_state !== "provisioned") continue;
    add({ type: "node", id: node.node_id, expected_registration_id: node.registration_id },
      "Node · " + (node.name ? node.name + " · " : "") + node.node_id);
  }
  if (base) {
    const entity = base.context.node ?? base.context.system ?? base.context.garden;
    if (entity) {
      const scope = editEntry(base).scope;
      const current = choices.get(scopeKey(scope));
      const name = entity.snapshot_name || entity.current_name || entity.entity_id;
      if (entity.availability === "deleted" || !current || name !== entity.current_name) {
        const prefix = entity.entity_type[0].toUpperCase() + entity.entity_type.slice(1);
        const suffix = entity.availability === "deleted" ? " (deleted)" :
          entity.current_name && name !== entity.current_name ? " (now " + entity.current_name + ")" : "";
        add(scope, prefix + " · " + name + suffix);
      }
    }
  }
  return choices;
}
