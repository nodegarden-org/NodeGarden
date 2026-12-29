/**
 * Living Bootstrap (UX W09A, DS-M02). Independent of the Hub and of the
 * app shell: in the product this page is served by the appliance status
 * service on 8090; here it reads the status FIXTURE adapter only.
 *
 * Actual state, copy and actions render from the first frame; the growth
 * art may catch up on entry, purely decoratively. Readiness is shown as a
 * point-in-time record, never as live hub health and never delayed.
 *
 * Owner revision P3-OE1 (presentation only): ordinary states show the
 * growth anchor, one headline, one supporting line and a discreet update
 * line; their guidance, startup history and fixture counters live in
 * Technical details. Failures and states that need the person keep the
 * actionable reason, a prominent "What to do", retry, the data-safety
 * caution and stale evidence visible.
 */
import { Brand } from "../../../src/design-system/layout/Brand";
import { useEffect, useState } from "react";
import { ChevronDown, Copy, Moon, Sun } from "lucide-react";
import { Button, ButtonLink, Disclosure, GrowthAnchor, StateNotice, type DsTheme } from "../../../src/design-system";
import { bootstrapScenario } from "../fixtures/bootstrap";
import { NEXT_EVENT } from "../params";
import {
  REASON_TEXT,
  bootReceive,
  bootstrapView,
  diagnosticsText,
  growthFor,
  isStale,
  manualRetryOffered,
  retryNote,
  startBoot,
  type BootSession,
} from "../model/bootstrap";
import { PACE_MS } from "../session";

const time = (iso: string | undefined) => (iso ? `${iso.slice(11, 16)} UTC` : "not known");

/**
 * Mounted once per scenario (keyed by the caller): a scenario change starts
 * a new polling session, and answers tagged with an earlier scenario are
 * ignored by `bootReceive`.
 */
export function BootstrapScreen({ scenarioId, pace, theme, onTheme }: { scenarioId: string; pace: "auto" | "step"; theme: DsTheme; onTheme: () => void }) {
  const scenario = bootstrapScenario(scenarioId);
  const [boot, setBoot] = useState<BootSession>(() => startBoot(scenarioId, scenario.polls));
  const [inFlight, setInFlight] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [details, setDetails] = useState(false);
  const [copied, setCopied] = useState<"copied" | "manual" | null>(null);

  // Fixture polling: the next authored answer per poll (compressed time). The last one repeats.
  useEffect(() => {
    const next = () => setBoot((b) => bootReceive(b, scenarioId, b.sequence, Math.min(b.index + 1, b.sequence.length - 1)));
    const timer = pace === "auto" ? setInterval(next, PACE_MS) : undefined;
    window.addEventListener(NEXT_EVENT, next);
    return () => {
      if (timer) clearInterval(timer);
      window.removeEventListener(NEXT_EVENT, next);
    };
  }, [pace, scenarioId]);

  const { poll, index, sequence, count: pollCount } = boot;
  const stale = isStale(poll);
  const status = poll.last?.status ?? null;
  const view = bootstrapView(status, poll.last?.network);
  const growth = growthFor(view.key, boot.lastStage);
  const offerRetry = manualRetryOffered(view, poll.last, inFlight, stale);

  const tryAgain = () => {
    const retry = scenario.retry;
    if (!retry || inFlight) return;
    setInFlight(true);
    // The retry bridge answers; 202 means accepted, not success.
    const answer = retry.response.status;
    setNote(retryNote(answer));
    setBoot((b) => bootReceive(b, scenarioId, retry.after, 0)); // immediate re-read
    setInFlight(false);
  };

  const text = diagnosticsText({ view, poll, stale, extra: { polls_this_page: String(pollCount), scenario: "fixture" } });
  const copy = async () => {
    try {
      if (!window.isSecureContext || !navigator.clipboard) throw new Error("no clipboard");
      await navigator.clipboard.writeText(text);
      setCopied("copied");
    } catch {
      setCopied("manual"); // HTTP fallback (OPEN): select and copy by hand
    }
  };

  return (
    <div className="ref-boot" data-presentation={view.key} data-stale={stale || undefined}>
      <header className="ref-boot__top">
        <span className="ngds-brand" aria-label="NodeGarden">
          <Brand />
        </span>
        <div className="ref-boot__tools">
          <button type="button" className="ref-boot__details-toggle" aria-expanded={details} aria-controls="boot-diagnostics" onClick={() => setDetails((d) => !d)}>
            Technical details <ChevronDown aria-hidden="true" />
          </button>
          <button type="button" className="ngds-capsule__button" aria-label={theme === "light" ? "Switch to dark theme" : "Switch to light theme"} onClick={onTheme}>
            {theme === "light" ? <Moon aria-hidden="true" /> : <Sun aria-hidden="true" />}
          </button>
        </div>
      </header>

      <main className="ref-boot__main" id="ngds-main" tabIndex={-1}>
        <GrowthAnchor stage={growth.stage} pose={growth.pose} tone={stale ? "neutral" : view.tone} frozen={stale} />
        <div className="ref-boot__hero">
          <h1 className="ref-boot__headline" aria-live="polite">{view.headline}</h1>
          {view.explanation && <p className="ref-boot__explanation">{view.explanation}</p>}
        </div>
        {view.key === "ready" && (
          <div className="ref-boot__actions">
            <ButtonLink variant="primary" href="#/">Open NodeGarden</ButtonLink>
          </div>
        )}
        {view.caution && <StateNotice kind="error" title={view.caution} live={false} />}
        {view.intervention && (
          <section className="ref-boot__next" data-tone={view.tone} aria-labelledby="boot-next">
            <h2 id="boot-next" className="ref-boot__next-title">What to do</h2>
            <p>{view.next}</p>
            {view.key === "retryable_failure" && (
              <div className="ref-boot__retry">
                {offerRetry && <Button variant="primary" onClick={tryAgain}>Try again</Button>}
                {!offerRetry && <p className="ngds-helper">NodeGarden retries this by itself. A manual retry isn't available right now.</p>}
              </div>
            )}
          </section>
        )}
        {note && <p className="ngds-helper" role="status">{note}</p>}
        {stale && (
          <StateNotice kind="stale" title="We lost touch with your hub">
            What you see is the last status this page received. Losing touch with this page doesn't mean startup failed. It keeps checking.
          </StateNotice>
        )}

        <section id="boot-diagnostics" className="ref-boot__diagnostics" hidden={!details} aria-label="Technical details">
          <Disclosure summary="Startup assessment">
            <dl className="ref-dl">
              <dt>Presentation</dt><dd>{view.label} ({view.key})</dd>
              {view.history && <><dt>Startup so far</dt><dd>{view.history}</dd></>}
              {!view.intervention && <><dt>Guidance</dt><dd>{view.next}</dd></>}
              <dt>Automatic retry</dt><dd>{view.automaticRetry ? "Handled by systemd (restart on failure). This page can't start it." : "Not stated by the record"}</dd>
              <dt>Manual retry</dt><dd>{offerRetry ? "Offered: the retry helper's own checks allow it" : "Not offered"}</dd>
              <dt>Live check</dt><dd>Not performed. This page shows recorded evidence only.</dd>
            </dl>
          </Disclosure>
          <Disclosure summary="System status">
            <dl className="ref-dl">
              <dt>State</dt><dd>{status?.state ?? "none"}</dd>
              <dt>Reason</dt><dd>{status?.reason ? `${REASON_TEXT[status.reason]} (${status.reason})` : "none"}</dd>
              <dt>Retryable</dt><dd>{status?.retryable ?? "not known"}</dd>
              <dt>Action required</dt><dd>{status?.action_required ?? "not known"}</dd>
              <dt>Data safe</dt><dd>{status?.data_safe ?? "unknown"}</dd>
              <dt>Recorded</dt><dd>{time(status?.updated_utc)} by {status?.source ?? "—"}</dd>
            </dl>
          </Disclosure>
          <Disclosure summary="Startup service">
            <dl className="ref-dl">
              <dt>Unit</dt><dd><code>{poll.last?.service.unit ?? "—"}</code></dd>
              <dt>State</dt><dd>{poll.last ? `${poll.last.service.active_state} (${poll.last.service.result})` : "—"}</dd>
              <dt>Restart policy</dt><dd>{poll.last?.service.restart_policy ?? "—"}</dd>
              <dt>Restarts this boot</dt><dd>{poll.last?.service.restarts_this_boot ?? "—"}</dd>
            </dl>
          </Disclosure>
          <Disclosure summary="Status evidence">
            <dl className="ref-dl">
              <dt>Boot</dt><dd><code>{status?.boot_id ?? "—"}</code></dd>
              <dt>Answers this page received</dt><dd>{pollCount}</dd>
              <dt>Fixture answer</dt><dd>{index + 1} of {sequence.length} (reference fixture)</dd>
              <dt>Failed checks in a row</dt><dd>{poll.consecutiveFailures}</dd>
              <dt>Network observation</dt><dd>{poll.last?.network ? `${poll.last.network.state} (${poll.last.network.reason})` : "none"}</dd>
            </dl>
          </Disclosure>
          <Disclosure summary="Advanced evidence">
            <pre className="ref-pre">{text}</pre>
          </Disclosure>
          <div className="ref-boot__copy">
            <Button variant="secondary" icon={<Copy aria-hidden="true" />} onClick={copy}>Copy diagnostics</Button>
            {copied === "copied" && <span className="ngds-helper" role="status">Copied. Secrets are never included.</span>}
          </div>
          {copied === "manual" && (
            <label className="ref-boot__manual">
              <span className="ngds-helper">This page can't use the clipboard here. Select the text and copy it:</span>
              <textarea readOnly value={text} rows={8} onFocus={(e) => e.currentTarget.select()} />
            </label>
          )}
        </section>
        {!stale && (
          <p className="ngds-helper ref-boot__footer">
            {view.key === "ready" ? "A record from startup, not a live health check." : "This page updates automatically."}
          </p>
        )}
      </main>
    </div>
  );
}
