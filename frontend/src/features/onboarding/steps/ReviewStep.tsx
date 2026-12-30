import { useContext, useLayoutEffect, useRef, useState } from "react";
import { ChevronDown, Layers, Sprout } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { ApiClientError } from "../../../api/client";
import type { NodeSnapshot } from "../../../api/nodeDetail";
import { wiringPlanChanged } from "../../../api/nodeConfig";
import { plannerRefusal } from "../../../api/wiringPlan";
import { Button } from "../../../design-system/primitives/Button";
import { Disclosure } from "../../../design-system/primitives/Disclosure";
import { useGardens } from "../../../hooks/useGardens";
import { buildConfigPayload } from "../../../lib/configBuilder";
import { BoardIllustration } from "../../illustrations/Illustration";
import { gardenLabel } from "../../nodes/configurationModel";
import { sameHardware, sameRegistration } from "../../nodes/HardwareEditModel";
import type { WizardData } from "../OnboardingWizard";
import type { ApplyAttempt } from "../applyModel";
import { Steps, Title } from "../hardware/common";
import { SensorContext, type Draft } from "../hardware/context";
import { ReviewScreen, Fact, Place } from "../hardware/Review";
import { submitSetup } from "../submission";
import { CameraSettingsFields, CameraTiles, CaptureFrequency } from "./CameraConfigStep";
import { SetupStage } from "./ApplyStep";
import "../hardware/hardware.css";
import "../first.css";

type Props = {
  node: NodeSnapshot;
  data: WizardData;
  sensor: Draft | null;
  setSensor: (draft: Draft) => void;
  onUpdate: (patch: Partial<WizardData>) => void;
  onEdit: (step: "identify" | "measure" | "wiring" | "camera") => void;
  onBack: () => void;
  onApplyStarted: (attempt: ApplyAttempt) => void;
  onWiringPlanChanged: () => void;
};

export function ReviewStep({node,data,sensor,setSensor,onUpdate,onEdit,onApplyStarted,onWiringPlanChanged}: Props) {
  const catalog = useContext(SensorContext);
  const navigate = useNavigate();
  const gardens = useGardens().data?.items ?? [];
  const labels = gardens.map(g => ({id:g.garden_id, name:g.name}));
  const garden = labels.find(g => g.id === data.gardenId);
  const place = garden ? gardenLabel(garden, labels) : "";
  const sending = useRef(false);
  const epoch = useRef(0);
  const mounted = useRef(false);
  useLayoutEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const [status, show] = useState<"review" | "preparing" | "failed" | "changed">("review");
  const [reason, explain] = useState("");
  const plan = sensor?.plan;
  const camera = !sensor && data.hardware.sensorFreeChoice && node.camera_capable === true &&
    node.board_profile_id === "bp_esp32cam";
  const devices = sensor && catalog?.sensors.plannerRequest(sensor.resolution, sensor.intervals);
  const ready = !!(data.name.trim() && garden && (camera || (
    sensor && devices?.length && catalog && plan && sameRegistration(node, sensor.node) &&
    plan.board.board_profile_id === node.board_profile_id && sameHardware(devices, plan) &&
    catalog.sensors.resolutionComplete(sensor.resolution).complete &&
    catalog.wiring.reviewComplete(sensor.review, plan, node.node_id)
  )));
  const identity = JSON.stringify([node.registration_id, node.board_profile_id, node.board_identity_source,
    node.config?.desired_version, node.config?.applied_version, data, ready, devices, plan?.plan_fingerprint]);
  useLayoutEffect(() => () => { epoch.current++; }, [identity]);

  async function submit() {
    if (sending.current || status !== "review" || !ready || !garden) return;
    const token = epoch.current;
    sending.current = true;
    show("preparing");
    try {
      const payload = buildConfigPayload(data, camera, devices ? {
        devices, power_policy:"wired", preserve_existing:false,
      } : null, plan?.plan_fingerprint);
      const attempt = await submitSetup({
        node, payload, retryOf:data.retryOf, placement:{power_marker:sensor?.review?.powerMarker ?? null, name:data.name.trim(), garden_id:garden.id, system_id:data.systemId},
        current:fresh => token === epoch.current && (!sensor || catalog?.sensors.revalidate(
          sensor.resolution, fresh.discovered_hardware ?? {i2c:[],onewire:{}},
        ) === sensor.resolution),
      });
      if (mounted.current) onApplyStarted(attempt);
    } catch (err) {
      if (err instanceof ApiClientError && err.status === 409 && err.code === "config_pending") {
        // A concurrent command might have entirely different settings.
        // Open its Hardware card. Only a deliberate continuation follows it.
        if (mounted.current) navigate("/nodes", {replace:true});
        return;
      }
      const changed = wiringPlanChanged(err);
      const refusal = plannerRefusal(err);
      explain(changed ? "The connections changed. Check the new plan before continuing." :
        refusal?.map(problem => problem.message).join(" ") ||
        (err instanceof Error ? err.message : "The hub could not check these settings."));
      show(changed ? "changed" : "failed");
    } finally {
      sending.current = false;
    }
  }
  if (status !== "review") return <SetupStage node={node} name={data.name} garden={place} system={data.systemName}
    phase={status === "preparing" ? {kind:"preparing"} : status === "changed" ?
      {kind:"plan_changed", plan:null} : {kind:"failed", message:reason}}
    onReviewSetup={() => show("review")} onReviewWiring={onWiringPlanChanged} />;

  const edit = () => onEdit("identify");
  if (sensor) return <ReviewScreen draft={{...sensor, name:data.name, node:{...node, garden_name:place,
    garden_id:data.gardenId, system_id:data.systemId, system_name:data.systemName}}}
    setupPlace={{label:place, edit}} setDraft={next => setSensor({...next,node})}
    onMeasure={() => onEdit("measure")} onWiring={() => onEdit("wiring")}
    submit={() => void submit()} busy={false} live={ready} unchanged={false} />;

  return <div className="fe-workspace fe-wizard fe-rv">
    <Steps current="review" />
    <div className="fe-hero" data-tone="neutral">
      <span className="fe-hero__art" aria-hidden="true"><BoardIllustration node={node} large /></span>
    </div>
    <Title lead={`${data.name.trim()} is almost ready.`}>Ready to grow.</Title>
    <p className="fe-rv__board">{node.board_display_name}</p>
    <section className="fe-rv__section" aria-label="Place">
      <Place label="Garden" icon={<Sprout />} edit={edit}>{place}</Place>
      {data.systemName && <Place label="System" icon={<Layers />} edit={edit}>{data.systemName}</Place>}
    </section>
    <section className="fe-rv__section" aria-labelledby="rv-camera">
      <div className="fe-rv__head"><h2 id="rv-camera" className="fe-rv__title">Your camera</h2>
        <button type="button" className="fe-link" onClick={() => onEdit("camera")} aria-label="Change camera">Change</button>
      </div>
      <CameraTiles data={data} />
    </section>
    <section className="fe-rv__section" aria-labelledby="rv-capture">
      <h2 id="rv-capture" className="fe-rv__title">Capture frequency</h2>
      <div className="fe-freq">
        <CaptureFrequency seconds={data.snapshotInterval} />
        <details className="fe-freq__adjust">
          <summary>Adjust camera settings <ChevronDown aria-hidden="true" className="fe-more__chev" /></summary>
          <CameraSettingsFields data={data} onUpdate={onUpdate} />
        </details>
      </div>
    </section>
    <Disclosure summary="Technical details">
      <dl className="sw-review">
        <Fact label="Node">{data.name} · {node.node_id} · {node.board_display_name}</Fact>
        <Fact label="Place">{place} {data.systemName}</Fact>
        <Fact label="Camera">{node.camera_state === "ready" ? "Reported started" : node.camera_state === "failed" ?
          `Reported failed (${node.camera_failure_code})` : "Not reported yet"}. Setup saves the settings. Runtime and stored images are checked separately.</Fact>
        <Fact label="What will be sent">Snapshots {data.snapshotResolution.toUpperCase()} every {data.snapshotInterval} s · Hub storage · Live view {data.streamResolution.toUpperCase()}</Fact>
      </dl>
    </Disclosure>
    <Button block variant="primary" disabled={!ready} onClick={() => void submit()}>Set up my node</Button>
  </div>;
}
