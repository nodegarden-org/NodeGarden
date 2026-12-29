import { useState } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";
import { Link } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { useGardens, useCreateGarden, useReorderGardens } from "../../hooks/useGardens";
import { gardenHealthKeys } from "../../hooks/useGardenHealth";
import { useDraftGuard } from "../../hooks/useDraftGuard";
import { useEntryState } from "../../hooks/useEntryState";
import { Illustration } from "../illustrations/Illustration";

export function GardenManagement() {
  const gardens = useGardens();
  const add = useCreateGarden();
  const order = useReorderGardens();
  const client = useQueryClient();
  const [name, setName] = useState("");
  const [open, setOpen] = useEntryState<boolean>("gardensOpen", false);
  useDraftGuard(!!name);
  const items = gardens.data?.items ?? [];
  const busy = order.isPending || add.isPending || gardens.isFetching;
  const error = add.error ?? order.error ?? gardens.error;

  function move(index: number, to: number) {
    const ids = items.map(g => g.garden_id);
    [ids[index], ids[to]] = [ids[to], ids[index]];
    order.mutate(ids, { onSuccess: () => client.invalidateQueries({ queryKey: gardenHealthKeys.detail() }) });
  }
  return (
    <details
      className="garden-management"
      open={open}
      aria-busy={gardens.isFetching || undefined}
      onToggle={event => setOpen(event.currentTarget.open)}
    >
      <summary>Gardens · Add Garden</summary>
      <form onSubmit={event => {
        event.preventDefault();
        if (name.trim() && !busy) add.mutate({ name: name.trim() }, { onSuccess: () => setName("") });
      }}>
        <input className="ng-input" aria-label="Garden name" placeholder="Garden name" value={name}
          onChange={e => setName(e.target.value)} required disabled={add.isPending} />
        <button className="ng-btn ng-btn--primary" disabled={busy || !name.trim()}>Add Garden</button>
      </form>
      {error && <p role="alert">{error.message}</p>}
      {items.map((g, i) => (
        <div key={g.garden_id}>
          <Link
            to={"/gardens/" + encodeURIComponent(g.garden_id)}
            data-return-id={"garden-management:" + g.garden_id}
          >
            <Illustration kind="garden" imageId={g.image_id} />{g.name}
          </Link>
          <button className="ng-btn" disabled={busy || i === 0} aria-label={"Move up " + g.name}
            onClick={() => move(i, i - 1)}><ArrowUp size={16} /></button>
          <button className="ng-btn" disabled={busy || i === items.length - 1} aria-label={"Move down " + g.name}
            onClick={() => move(i, i + 1)}><ArrowDown size={16} /></button>
        </div>
      ))}
    </details>
  );
}
