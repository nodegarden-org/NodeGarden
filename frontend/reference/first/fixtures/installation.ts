/**
 * FIXTURE ADAPTER — first-run context and the actual installation (UX
 * W09B.1, W09C.15–16).
 *
 * The installation is the hub's own state: persisted setup state and
 * topology. It is never the demo: the demo is `../../daily/world.ts`, a
 * separate frozen fixture that this module does not import. First run is
 * decided by the hub's setup state and actual topology, never by browser
 * storage.
 *
 * First-data samples are what a node would report for each catalog
 * measurement; they are delivered only by an explicit fixture event.
 */

export type InstallMeasurementState =
  /** Expected by the applied configuration, never reported. */
  | { state: "never_reported" }
  /** An interpreted reading exists. */
  | { state: "reported"; display: string; value: number; at: string }
  /** A raw signal exists, but values mean nothing until calibration or scaling. */
  | { state: "raw_only"; at: string; needs: "calibration" | "scaling" }
  /** The node reported a sensor error and no reading. */
  | { state: "failed"; error: string; at: string };

/** One measurement an applied configuration expects: `instanceKey|id` is its identity. */
export type ExpectedMeasurement = { id: string; measurement: string; instanceKey: string };

export type InstallChannel = {
  /** Hub measurement id from the applied plan, e.g. `air_temp_1`. */
  id: string;
  measurement: string;
  /** Physical sensor instance that provides it (one BME280 → three channels). */
  instanceKey: string;
  data: InstallMeasurementState;
};

export type SnapshotResource = { id: string; storedAt: string; resolution: string; bytes: number; file: "stored" };

export type InstallNode = {
  /** Stored applied revision only, scoped to one registration. */
  revision?: import("../model/edit").StoredRevision;
  /** P4 only. The hub has returned a new configuration state since seeding. */
  configRejected?: boolean;
  configActive?: boolean;
  nodeId: string;
  name: string;
  gardenId: string;
  systemId: string | null;
  boardProfileId: string;
  provisioning: "discovered" | "onboarding" | "provisioned";
  /** Current registration generation (re-registration starts a new one). */
  generation: number;
  /** Newest configuration revision the hub holds for this registration. */
  desiredVersion: number | null;
  /** Revision the node is known to run, and how that was confirmed. */
  appliedVersion: number | null;
  confirmation: "cmd_ack" | "traffic_observed" | null;
  /**
   * Applied configuration summary, from the hub. `expected`: the
   * measurement identities the applied configuration makes this node
   * report (hub measurement id and providing instance). It is the
   * authority for coverage; `channels` is the inventory reconciled
   * against it, and may lack an expected channel.
   */
  applied: { sensors: number; expected: readonly ExpectedMeasurement[]; camera: { snapshot_resolution: string; stream_resolution: string; snapshot_interval: number; storage_mode: "hub" | "sd" | "both" } | null } | null;
  channels: readonly InstallChannel[];
  /** Validated stored snapshots (file and metadata). A capture ACK never adds one. */
  snapshots: readonly SnapshotResource[];
  contact: "ok" | "no_contact";
};

export type InstallGarden = { id: string; name: string; art: "garden_hydro" | "garden_soil" };
export type InstallSystem = { id: string; name: string; gardenId: string };

export type Installation = {
  setupState: "first_run" | "completed";
  gardens: readonly InstallGarden[];
  systems: readonly InstallSystem[];
  nodes: Readonly<Record<string, InstallNode>>;
};

export const INSTALLATION_SCENARIOS = [
  { id: "first_run", label: "Empty hub (first run)" },
  { id: "populated", label: "Existing Garden with a reporting node" },
] as const;
export type InstallationScenarioId = (typeof INSTALLATION_SCENARIOS)[number]["id"];

export function initialInstallation(id: InstallationScenarioId): Installation {
  if (id === "first_run") return { setupState: "first_run", gardens: [], systems: [], nodes: {} };
  return {
    setupState: "completed",
    gardens: [{ id: "balcony-garden", name: "Balcony Garden", art: "garden_soil" }],
    systems: [],
    nodes: {
      "41D0A3": {
        nodeId: "41D0A3",
        name: "Herb Node",
        gardenId: "balcony-garden",
        systemId: null,
        boardProfileId: "bp_devkit30",
        provisioning: "provisioned",
        generation: 1,
        desiredVersion: 2,
        appliedVersion: 2,
        confirmation: "cmd_ack",
        applied: {
          sensors: 1,
          camera: null,
          expected: [
            { id: "air_temp_1", measurement: "air_temperature", instanceKey: "air_bme280_compatible#1" },
            { id: "humidity_1", measurement: "humidity", instanceKey: "air_bme280_compatible#1" },
            { id: "pressure_1", measurement: "air_pressure", instanceKey: "air_bme280_compatible#1" },
          ],
        },
        contact: "ok",
        snapshots: [],
        channels: [
          { id: "air_temp_1", measurement: "air_temperature", instanceKey: "air_bme280_compatible#1", data: { state: "reported", display: "21.6", value: 21.6, at: "10:34 UTC" } },
          { id: "humidity_1", measurement: "humidity", instanceKey: "air_bme280_compatible#1", data: { state: "reported", display: "54", value: 54, at: "10:34 UTC" } },
          { id: "pressure_1", measurement: "air_pressure", instanceKey: "air_bme280_compatible#1", data: { state: "reported", display: "1012.8", value: 1012.8, at: "10:34 UTC" } },
        ],
      },
    },
  };
}

/** Deterministic first sample per catalog measurement (fixture values). */
export const FIRST_SAMPLE: Record<string, { display: string; value: number } | { raw: "calibration" | "scaling" }> = {
  air_temperature: { display: "22.4", value: 22.4 },
  humidity: { display: "58", value: 58 },
  air_pressure: { display: "1013.2", value: 1013.2 },
  water_temperature: { display: "19.6", value: 19.6 },
  light: { display: "8400", value: 8400 },
  water_level_switch: { display: "Water above switch", value: 1 },
  ph: { raw: "calibration" },
  ec: { raw: "calibration" },
  soil_moisture: { raw: "scaling" },
};
