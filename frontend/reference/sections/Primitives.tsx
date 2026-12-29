import { useRef, useState, type FormEvent } from "react";
import { Info } from "lucide-react";
import {
  Button,
  ButtonLink,
  Checkbox,
  ConfirmDialog,
  ContextHelp,
  Disclosure,
  IconButton,
  NumberField,
  RadioGroup,
  SelectField,
  SelectionCardGroup,
  StateNotice,
  SwitchField,
  Tabs,
  TextAreaField,
  TextField,
  type ContentStateKind,
} from "../../src/design-system";

const STATES: Array<[ContentStateKind, string, string]> = [
  ["loading", "Loading measurements…", "Waiting for the hub response."],
  ["empty", "Nothing here yet", "No journal entries exist for this day."],
  ["waiting", "Waiting for first reading", "Expected channels exist; no reading received yet."],
  ["stale", "Showing last known values", "Current readings are overdue; values below are historical."],
  ["unavailable", "Hub unavailable", "Current assessment cannot be confirmed."],
  ["error", "Could not load data", "The request failed. Nothing was replaced with empty data."],
  ["success", "Saved", "The hub confirmed the new value."],
  ["info", "Setup in progress", "Information is a process role, not an assessment."],
];

export function PrimitivesSection() {
  const [pressed, setPressed] = useState("No example action pressed.");
  const [name, setName] = useState("Reservoir Node");
  const [nameError, setNameError] = useState<string>();
  const [formResult, setFormResult] = useState("Gallery only: nothing is sent to a hub.");
  const [ecLimit, setEcLimit] = useState("1.7");
  const [interval, setIntervalValue] = useState("30");
  const [notes, setNotes] = useState("");
  const [delivery, setDelivery] = useState(true);
  const [reviewed, setReviewed] = useState(false);
  const [density, setDensity] = useState("auto");
  const [hardware, setHardware] = useState("capacitive");
  const [retention, setRetention] = useState("90 days");
  const [dialogOpen, setDialogOpen] = useState(false);
  const [dialogResult, setDialogResult] = useState("No change.");
  const nameRef = useRef<HTMLDivElement>(null);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim()) {
      setNameError("Enter a name before continuing.");
      setFormResult("Not valid. Your other entries are kept.");
      nameRef.current?.querySelector("input")?.focus();
      return;
    }
    setNameError(undefined);
    setFormResult(`Valid: “${name.trim()}”. Gallery only, not saved to a hub.`);
  }

  return (
    <section className="gallery-section" id="primitives" aria-labelledby="primitives-title">
      <div className="gallery-section__head">
        <span className="ngds-eyebrow">DS-P01–P04 · A4.2</span>
        <h2 id="primitives-title" className="gallery-section__title">Shared primitives</h2>
        <p className="ngds-helper">Interactive specimens. Outcomes are labelled gallery-only; no hardware command, delivery or deletion happens.</p>
      </div>

      <div className="gallery-grid">
        <article className="ngds-panel gallery-panel">
          <h3 className="ngds-panel__title">Actions</h3>
          <p className="ngds-helper">One primary action per task. Destructive actions use an explicit verb.</p>
          <div className="ngds-row">
            <Button variant="primary" onClick={() => setPressed("Pressed: Set up my node (gallery only).")}>Set up my node</Button>
            <Button onClick={() => setPressed("Pressed: Back (gallery only).")}>Back</Button>
            <Button variant="ghost" onClick={() => setPressed("Pressed: View details (gallery only).")}>View details</Button>
          </div>
          <div className="ngds-row">
            <Button variant="destructive" onClick={() => setPressed("Pressed: Remove node (gallery only, nothing removed).")}>Remove node</Button>
            <Button disabled>Unavailable</Button>
            <Button variant="primary" loading loadingLabel="Saving…">Save</Button>
            <IconButton label="More information" onClick={() => setPressed("Pressed: More information (gallery only).")}><Info aria-hidden="true" /></IconButton>
          </div>
          <div className="ngds-row">
            <ButtonLink href="#instruments">Go to Living Instruments (link)</ButtonLink>
          </div>
          <p className="ngds-helper" role="status">{pressed}</p>
          <p className="ngds-helper">“Saving…” is a static loading specimen: busy, focusable and not clickable twice.</p>
        </article>

        <article className="ngds-panel gallery-panel">
          <h3 className="ngds-panel__title">Inputs and validation</h3>
          <form className="gallery-form" noValidate onSubmit={submit}>
            <div ref={nameRef}>
              <TextField label="Node name" value={name} maxLength={80} required
                helper="Give this device a recognisable name." error={nameError}
                onChange={(e) => { setName(e.target.value); if (nameError && e.target.value.trim()) setNameError(undefined); }} />
            </div>
            <NumberField label="Upper EC limit" unit="mS/cm" value={ecLimit} step="0.1" min="0"
              helper="Applies to this channel only." onChange={(e) => setEcLimit(e.target.value)} />
            <SelectField label="Measurement interval" value={interval} onChange={(e) => setIntervalValue(e.target.value)}
              options={[{ value: "10", label: "10 seconds" }, { value: "30", label: "30 seconds" }, { value: "60", label: "1 minute" }, { value: "300", label: "5 minutes" }]} />
            <TextAreaField label="Notes (optional)" value={notes} placeholder="Anything you want to remember?" onChange={(e) => setNotes(e.target.value)} />
            <div className="ngds-row">
              <Button variant="primary" type="submit">Validate example</Button>
              <Button onClick={() => { setName(""); setNameError("Enter a name before continuing."); }}>Try empty name</Button>
            </div>
            <p className="ngds-helper" role="status">{formResult}</p>
          </form>
        </article>

        <article className="ngds-panel gallery-panel">
          <h3 className="ngds-panel__title">Switch, checkbox and radio</h3>
          <SwitchField label="Send notifications" description="External delivery only; alerts remain active."
            checked={delivery} onChange={setDelivery} />
          <Checkbox label="I reviewed the wiring plan." checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} />
          <RadioGroup legend="Board display" name="gallery-density" value={density} onChange={setDensity}
            options={[{ value: "auto", label: "Auto (recommended)" }, { value: "compact", label: "Compact" }, { value: "standard", label: "Standard" }]} />
          <p className="ngds-helper" role="status">
            Delivery {delivery ? "on" : "off"} · Display {density} · Wiring {reviewed ? "reviewed by you" : "not reviewed"}. A
            checkbox records your statement, not a physical verification.
          </p>
        </article>

        <article className="ngds-panel gallery-panel">
          <h3 className="ngds-panel__title">Selection cards</h3>
          <SelectionCardGroup legend="Example hardware match" name="gallery-hardware" value={hardware} onChange={setHardware}
            options={[
              { value: "capacitive", label: "Capacitive probe", description: "Analog · example supported class" },
              { value: "unresolved", label: "Mine looks different", description: "Stop and identify the hardware" },
            ]} />
          <p className="ngds-helper" role="status">
            {hardware === "unresolved" ? "No safe match. Return to identification." : "Example match selected. Selection is not verification."}
          </p>
        </article>

        <article className="ngds-panel gallery-panel">
          <h3 className="ngds-panel__title">Tabs, disclosure and contextual help</h3>
          <Tabs label="Node detail preview" tabs={[
            { id: "overview", label: "Overview", content: <p><strong>Reservoir Node</strong><br /><span className="ngds-helper">Online · connectivity is not an assessment.</span></p> },
            { id: "measurements", label: "Measurements", content: <p className="ngds-helper">Measurements open in the shared board.</p> },
            { id: "configuration", label: "Configuration", content: <p className="ngds-helper">Default interval: 30 seconds.</p> },
          ]} />
          <Disclosure summary="Technical details"><p className="ngds-helper">Example node ID: 90723C.</p></Disclosure>
          <p className="gallery-help-row">
            <span>What does EC mean?</span>
            <ContextHelp topic="EC">Electrical conductivity describes how well a solution conducts electricity. It is not a plant-health verdict.</ContextHelp>
          </p>
        </article>

        <article className="ngds-panel gallery-panel">
          <h3 className="ngds-panel__title">Dialog and confirmation</h3>
          <p className="ngds-helper">Risk decides confirmation. Shortening retention can permanently remove media at the next cleanup.</p>
          <p className="gallery-kv"><span>Snapshot retention</span><strong>{retention}</strong></p>
          <Button onClick={() => setDialogOpen(true)}>Shorten retention to 30 days</Button>
          <p className="ngds-helper" role="status">{dialogResult}</p>
          {dialogOpen && (
            <ConfirmDialog
              title="Shorten snapshot retention?"
              description="Snapshots older than 30 days may be permanently deleted during the next scheduled cleanup."
              confirmLabel="Keep 30 days"
              destructive
              onCancel={() => { setDialogOpen(false); setDialogResult("Cancelled. Retention unchanged."); }}
              onConfirm={() => { setDialogOpen(false); setRetention("30 days"); setDialogResult("Gallery only: the example value changed; no setting or media was touched."); }}
            >
              <p className="ngds-helper">This gallery has no hub. Nothing is deleted.</p>
            </ConfirmDialog>
          )}
        </article>
      </div>

      <article className="ngds-panel gallery-panel">
        <h3 className="ngds-panel__title">Loading, empty, error and feedback states</h3>
        <div className="gallery-grid gallery-grid--states">
          {STATES.map(([kind, title, body]) => (
            <StateNotice key={kind} kind={kind} title={title} live={false}
              action={kind === "error" ? <Button onClick={() => setPressed("Pressed: Retry (gallery only, no request sent).")}>Retry</Button> : undefined}>
              {body}
            </StateNotice>
          ))}
        </div>
      </article>
    </section>
  );
}
