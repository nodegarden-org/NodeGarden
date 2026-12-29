import { useLayoutEffect, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import { useMutation } from "@tanstack/react-query";
import type { NodeSnapshot } from "../../../api/nodeDetail";
import { plannerRefusal } from "../../../api/wiringPlan";
import { StateNotice } from "../../../design-system/primitives/StateNotice";
import { seedHardware } from "../../nodes/HardwareEditModel";
import type { WizardData } from "../OnboardingWizard";
import type { ApplyAttempt } from "../applyModel";
import { ReviewStep } from "../steps/ReviewStep";
import { type Catalog, type Draft, type SelectionProps, type SetupStep, SensorContext } from "./context";
import { SelectResolveScreen } from "./SelectResolve";
import { WiringScreen } from "./Wiring";
import { useCatalog } from "./useCatalog";
import { currentSensorDraft, previewDraft, sensorStep, updateSensorDraft, type SensorStep } from "./setupPlan";
import "./hardware.css";

type Props = {
  node: NodeSnapshot;
  data: WizardData;
  live: boolean;
  sensor: Draft | null;
  setSensor: (next: Draft) => void;
  step: SensorStep;
  move: (step: SetupStep, replace?: boolean) => void;
  onUpdate: (patch:Partial<WizardData>) => void;
  startApply: (attempt: ApplyAttempt) => void;
};

export function SetupSensors(props: Props) {
  const {catalog, loading} = useCatalog();
  if (!catalog) return <div className="sw-workspace sw-wizard">
    <button type="button" className="sw-link" onClick={() => props.move("identify")}>Back</button>
    <p role="status">{loading ? "Loading measurements…" : "The sensor catalogue is unavailable."}</p>
  </div>;
  return <SensorContext.Provider value={catalog}>
    <Selection {...props} catalog={catalog}/>
  </SensorContext.Provider>;
}

/** Setup shares the Workshop's physical editor, wiring workbench and review.
 * Its navigation is route-backed and submission belongs to the setup receipt. */
function Selection({node, data, live, sensor, setSensor, step:requested, move, onUpdate, startApply, catalog}: Props & {catalog:Catalog}) {
  const {key} = useLocation();
  const [initial] = useState(() => seedHardware(node, null, catalog.sensors)!);
  const [focus, setFocus] = useState<string>();
  const current = currentSensorDraft(sensor ?? initial, node, catalog);
  const draft = {...(current ?? initial), name:data.name, node, evidence:node.discovered_hardware ?? {i2c:[], onewire:{}}};
  const step = sensorStep(requested, draft, catalog);
  const pending = useRef(false);
  const preview = useMutation({
    mutationFn:(next:Draft) => previewDraft(next, catalog),
    retry:false, networkMode:"always",
  });
  const [failure, setFailure] = useState<Error | null>(null);
  const refusal = plannerRefusal(failure);

  // An invalidated match cannot reappear on a later poll. A pending preview
  // also loses its navigation callback on Back, node change or page exit.
  useLayoutEffect(() => {
    if (current && current !== sensor) setSensor(current);
    if (requested !== step) move(step, true);
  }, [current, sensor, setSensor, requested, step, move]);
  const resetPreview = preview.reset;
  useLayoutEffect(() => () => {
    pending.current = false;
    resetPreview();
  }, [key, node.registration_id, node.board_profile_id, resetPreview]);

  function update(next: Draft) {
    if (pending.current) return;
    setFailure(null);
    preview.reset();
    setSensor(updateSensorDraft(draft, next, catalog));
  }
  function request(next: Draft) {
    if (pending.current || !live || !catalog.sensors.resolutionComplete(next.resolution).complete) return;
    pending.current = true;
    setFailure(null);
    preview.mutate(next, {
      onSuccess: result => {
        setSensor(result);
        if (step !== "wiring") move("wiring");
      },
      onError: error => {
        setFailure(error);
        setSensor({...next, plan:null, review:null});
        if (step !== "measure") move("measure");
      },
      onSettled: () => { pending.current = false; },
    });
  }

  if (step === "review") return <ReviewStep node={node} data={data} sensor={draft}
    setSensor={update} onUpdate={onUpdate} onEdit={move} onBack={() => move("wiring")}
    onApplyStarted={startApply}
    onWiringPlanChanged={() => request({...draft, changedFrom:draft.plan, plan:null, review:null})}/>;

  const props:SelectionProps = {
    draft, setDraft:update, live, busy:preview.isPending, refusal,
    onMeasureFocus:focus, onMeasure:id => { setFocus(id); move("measure"); },
    onBoard:() => move("identify"), onPrepare:() => move("wiring"), onPlan:request,
    onReview:next => { update(next); move("review"); },
  };
  return <>
    {(failure && !refusal || !live) && <div className="sw-workspace sw-wizard">
      <StateNotice kind="partial" title="Check before continuing">
        {failure?.message ?? "Reconnect to your hub before continuing."}
      </StateNotice>
    </div>}
    <div inert={preview.isPending}>
      {step === "measure" ? <SelectResolveScreen {...props}/> : <WiringScreen {...props}/>}
    </div>
  </>;
}
