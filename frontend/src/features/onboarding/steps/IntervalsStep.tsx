import type { WizardData } from "../OnboardingWizard";
import type { OnboardingHardwareState, PhysicalInstance } from "../hardwareModel";

type Props = {
  data: WizardData;
  /** One entry per PHYSICAL device — not per measurement. */
  instances: PhysicalInstance[];
  onUpdate: (patch: Partial<WizardData>) => void;
  onUpdateHardware: (next: OnboardingHardwareState) => void;
  onNext: () => void;
  onBack: () => void;
};

const INTERVAL_PRESETS = [
  { value: 10, label: "10s", desc: "Fast — testing and debugging" },
  { value: 30, label: "30s", desc: "Default — good for most sensors" },
  { value: 60, label: "1 min", desc: "Standard monitoring" },
  { value: 300, label: "5 min", desc: "Low frequency" },
  { value: 900, label: "15 min", desc: "Minimal" },
];

/**
 * Step: reading intervals.
 *
 * Intervals are per PHYSICAL device, which is the seam this step had to move
 * across. A BME280 is read once and reports three measurements from that one
 * read, so "air temperature every 30s, humidity every 5 min" is not a setting
 * the hardware can honour — it is two contradictory values for one sample. One
 * device, one interval.
 *
 * The value travels as `operational_settings.interval_seconds` on the planner
 * request, and the hub projects it onto the device id it allocates. Nothing
 * here needs to know that id, which is why changing an interval cannot
 * accidentally rename a device.
 */
export function IntervalsStep({
  data,
  instances,
  onUpdate,
  onUpdateHardware,
  onNext,
  onBack,
}: Props) {
  const deviceCount = instances.length;

  function setInstanceInterval(instanceKey: string, seconds: number) {
    onUpdateHardware({
      ...data.hardware,
      instanceIntervals: {
        ...data.hardware.instanceIntervals,
        [instanceKey]: seconds,
      },
    });
  }

  return (
    <div className="ob-step-content">
      <h2>How often should it check?</h2>
      <p className="ob-step-desc">
        {deviceCount === 0
          ? "No sensors are being set up on this node."
          : "NodeGarden reads every sensor on this schedule."}
      </p>

      {deviceCount > 0 && (
        <>
          <div className="ob-field-group">
            <div className="ob-option-list">
              <button
                className={`ob-option ${data.intervalMode === "standard" ? "ob-option--selected" : ""}`}
                onClick={() => onUpdate({ intervalMode: "standard" })}
              >
                Same for all
              </button>
              <button
                className={`ob-option ${data.intervalMode === "custom" ? "ob-option--selected" : ""}`}
                onClick={() => onUpdate({ intervalMode: "custom" })}
              >
                Per sensor
              </button>
            </div>
          </div>

          {data.intervalMode === "standard" ? (
            <div className="ob-field-group">
              <label className="ob-label">
                Interval for all {deviceCount} sensor{deviceCount !== 1 ? "s" : ""}
              </label>
              <div className="ob-option-list ob-option-list--vertical">
                {INTERVAL_PRESETS.map((preset) => (
                  <button
                    key={preset.value}
                    className={`ob-option ob-option--wide ${data.standardInterval === preset.value ? "ob-option--selected" : ""}`}
                    onClick={() => onUpdate({ standardInterval: preset.value })}
                  >
                    <span className="ob-option-label">{preset.label}</span>
                    <span className="ob-option-desc">{preset.desc}</span>
                  </button>
                ))}
              </div>

              <div className="ob-interval-custom">
                <span className="ob-hint">Or enter a custom value:</span>
                <div className="ob-interval-input-row">
                  <input
                    type="number"
                    className="ob-input ob-input--narrow"
                    value={data.standardInterval}
                    min={5}
                    max={3600}
                    aria-label="Interval in seconds"
                    onChange={(e) => {
                      const v = parseInt(e.target.value);
                      if (!isNaN(v) && v >= 5) onUpdate({ standardInterval: v });
                    }}
                  />
                  <span className="ob-interval-unit">seconds</span>
                </div>
              </div>
            </div>
          ) : (
            <div className="ob-field-group">
              <p className="ob-hint" style={{ marginBottom: 10 }}>
                Read fast-changing sensors more often than slow ones. Defaults to{" "}
                {data.standardInterval}s where unset.
              </p>
              <div className="ob-interval-device-list">
                {instances.map((instance) => {
                  const current =
                    data.hardware.instanceIntervals[instance.instance_key] ??
                    data.standardInterval;
                  return (
                    <div key={instance.instance_key} className="ob-interval-device-row">
                      <div className="ob-interval-device-info">
                        {/* The beginner label, never the instance key — that is
                            internal identity, not something to edit or read. */}
                        <span className="ob-interval-device-name">
                          {instance.device.beginner_label}
                        </span>
                      </div>
                      <div className="ob-interval-input-row">
                        <input
                          type="number"
                          className="ob-input ob-input--narrow"
                          value={current}
                          min={5}
                          max={3600}
                          aria-label={`${instance.device.beginner_label} interval in seconds`}
                          onChange={(e) => {
                            const v = parseInt(e.target.value);
                            if (!isNaN(v) && v >= 5) {
                              setInstanceInterval(instance.instance_key, v);
                            }
                          }}
                        />
                        <span className="ob-interval-unit">s</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </>
      )}

      <div className="ob-nav">
        <button className="ob-btn ob-btn--secondary" onClick={onBack}>Back</button>
        <button className="ob-btn ob-btn--primary" onClick={onNext}>Next</button>
      </div>
    </div>
  );
}
