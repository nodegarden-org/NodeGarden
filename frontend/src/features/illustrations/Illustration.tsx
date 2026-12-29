import { useLayoutEffect, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Pencil } from "lucide-react";
import { useSwipe } from "../../design-system/layout/useSwipe";
import { Button } from "../../design-system/primitives/Button";
import { SelectionCardGroup } from "../../design-system/primitives/Choice";
import { Dialog } from "../../design-system/primitives/Dialog";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import { gardens, motif, systems, type Motif } from "./catalog";
import { imageMutation } from "./imageMutation";
import { Artwork } from "./Artwork";
export { BoardIllustration, BoardProfileIllustration, Illustration } from "./Artwork";

type PickerProps = {
  gardenId: string;
  systemId?: string;
  imageId?: string | null;
  onError: (message: string | null) => void;
};

export function IllustrationPicker(props: PickerProps) {
  return <Picker key={JSON.stringify([props.gardenId, props.systemId])} {...props} />;
}

function Picker({ gardenId, systemId, imageId, onError }: PickerProps) {
  const [open, setOpen] = useState(false);
  const save = useMutation(imageMutation(useQueryClient(), gardenId, systemId));
  const kind = systemId ? "system" : "garden";
  const current = motif(kind, save.isPending ? save.variables : imageId);
  const label = `Change ${kind} illustration`;
  return (
    <>
      <button
        type="button"
        className="ng-illustration-edit"
        aria-label={`${label} · ${current.label}`}
        aria-haspopup="dialog"
        aria-busy={save.isPending}
        onClick={(event) => {
          event.currentTarget.focus({ preventScroll: true });
          setOpen(true);
        }}
      >
        <Artwork item={current} large detail />
        <span><Pencil className="ngds-icon" aria-hidden="true" /></span>
      </button>
      {open && (
        <PickerDialog
          title={label}
          choices={systemId ? systems : gardens}
          current={save.isPending ? save.variables : imageId ?? current.id}
          error={save.error?.message}
          onClose={() => setOpen(false)}
          onChoose={(id) => {
            onError(null);
            if (id !== (save.isPending ? save.variables : imageId) || save.isError) {
              save.mutate(id, { onError: (error) => onError(error.message) });
            }
          }}
        />
      )}
    </>
  );
}

function PickerDialog({ title, choices, current, error, onChoose, onClose }: {
  title: string;
  choices: Motif[];
  current: string;
  error?: string;
  onChoose: (id: string) => void;
  onClose: () => void;
}) {
  const [form, setForm] = useState<Motif>();
  const previous = useRef<Motif>(undefined);
  const swipe = useSwipe(onClose);
  const grid = useRef<HTMLDivElement>(null);
  const options = form?.plants ?? choices;
  useLayoutEffect(() => {
    // Keep the optional follow-up in view even for the last form on a phone.
    grid.current?.closest(".ng-modal")?.scrollTo(0, 0);
    if (form || previous.current) {
      grid.current?.querySelector("button")?.focus({ preventScroll: true });
    }
    previous.current = form;
  }, [form]);

  return (
    <div className="ng-illustration-picker" {...swipe} onFocus={(event) => event.stopPropagation()}>
      <Dialog title={title} onClose={onClose}>
        <div ref={grid}>
          {error && <StateNotice kind="error" title={error} />}
          <SelectionCardGroup
            immediate
            name="illustration"
            legend={form ? `${form.label} · Optional plant` : "Each choice is saved immediately."}
            options={options.map((item) => ({
              value: item.id, label: <><Artwork item={item} />{item.label}</>,
            }))}
            value={options.find((option) => option.plants?.some((p) => p.id === current))?.id ?? current}
            onChange={(id) => {
              onChoose(id);
              const choice = options.find((option) => option.id === id);
              if (choice?.plants) setForm(choice);
              else onClose();
            }}
          />
          {form && (
            <Button variant="ghost" onClick={() => setForm(undefined)}>Choose another form</Button>
          )}
        </div>
      </Dialog>
    </div>
  );
}
