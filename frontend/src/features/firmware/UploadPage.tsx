import { useEffect, useRef, useState } from "react";
import { Check, ChevronDown, FileUp, Info, Upload } from "lucide-react";
import { ApiClientError } from "../../api/client";
import type { OtaUploadResponse } from "../../api/firmware";
import { useUploadFirmware } from "../../hooks/useFirmware";
import { Button } from "../../design-system/primitives/Button";
import { TextAreaField, TextField } from "../../design-system/primitives/Field";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import { BoardIllustration } from "../illustrations/Illustration";
import { BlockLink } from "./FirmwarePrimitives";
import type { OtaRead } from "./firmwareMemory";
import { sizeWords } from "./library";
import { UploadVerdict } from "./UploadVerdict";
import { firmwareLabel, presentArtifactVerdict } from "./otaPresentation";

const BASE = "/firmware";

type UploadPhase = "form" | "sending" | "accepted" | "refused" | "lost" | "uncertain";

/** A publication can move the current pointer without confirming durability.
 * A lost transport can conceal either outcome. Neither means "refused". */
export function UploadPage({ read, onPublished }: { read: OtaRead; onPublished: () => void }) {
  const upload = useUploadFirmware();
  const fileRef = useRef<HTMLInputElement>(null);
  const sending = useRef(false);
  const [chosen, setChosen] = useState<File | null>(null);
  const [version, setVersion] = useState("");
  const [build, setBuild] = useState("");
  const [notes, setNotes] = useState("");
  const [tried, setTried] = useState(false);
  const [phase, setPhase] = useState<UploadPhase>("form");
  const [accepted, setAccepted] = useState<OtaUploadResponse | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => { if (phase !== "sending") titleRef.current?.focus(); }, [phase]);
  const versionError = tried && !version.trim() ? "Enter the firmware's version." : undefined;
  const buildError = tried && !build.trim() ? "Enter the firmware's build." : undefined;
  const fileError = tried && !chosen;
  const current = read.status?.current_firmware ?? null;

  const send = () => {
    setTried(true);
    if (sending.current || !read.live || !chosen || !version.trim() || !build.trim()) return;
    sending.current = true;
    setPhase("sending");
    upload.mutate({
      file: chosen,
      metadata: { version: version.trim(), build_hash: build.trim(), changelog: notes.trim() || undefined },
    }, {
      onSuccess: (answer) => {
        setAccepted(answer);
        setPhase("accepted");
        onPublished();
      },
      onError: (error) => {
        if (error instanceof ApiClientError && error.code === "firmware_publication_uncertain") {
          const sha = error.detail?.sha256;
          setRefusal(typeof sha === "string" ? `${error.message} SHA-256 ${sha}` : error.message);
          setPhase("uncertain");
          onPublished();
        } else if (error instanceof ApiClientError && (
          error.kind === "validation" || error.kind === "conflict" || error.kind === "bad_request"
          || error.code === "firmware_integrity_failed" || error.code === "firmware_store_unverified"
        )) {
          setRefusal(error.message);
          setPhase("refused");
        } else {
          setPhase("lost");
        }
      },
      onSettled: () => { sending.current = false; },
    });
  };
  const again = () => {
    setPhase("form");
    setChosen(null);
    setTried(false);
    setRefusal(null);
  };

  const hero = (
    <div className="hw-hero hw-fwintro__hero hw-fwupload__hero" data-tone="firmware" aria-hidden="true">
      <span className="hw-hero__art"><BoardIllustration /></span>
      <span className="hw-fwintro__badge">{phase === "accepted" ? <Check /> : <Upload />}</span>
    </div>
  );

  if (phase === "accepted" && accepted) {
    const verdict = presentArtifactVerdict(accepted.ota_v1);
    return (
      <div className="hw-workspace hw-narrow hw-fwupload" data-firmware="upload" data-upload="accepted" data-verdict={verdict.kind}>
        {hero}
        <div className="hw-title hw-fwupload__title">
          <h1 id="page-title" ref={titleRef} tabIndex={-1} className="hw-title__h">Added to your hub.</h1>
          <p className="hw-title__lead">Firmware {accepted.version} is now your hub's current firmware. Nodes keep the firmware they run until you update them.</p>
        </div>
        <UploadVerdict uploaded={accepted} />
        <details className="hw-more hw-more--center">
          <summary><Info aria-hidden="true" className="hw-more__icon" /> Technical details <ChevronDown aria-hidden="true" className="hw-more__chev" /></summary>
          <dl className="hw-dl" data-technical>
            <dt>SHA-256</dt><dd className="hw-mono hw-fwsha" data-sha>{accepted.sha256}</dd>
            <dt>Size</dt><dd>{sizeWords(accepted.file_size)}</dd>
            <dt>Before this upload</dt><dd>{accepted.previous_version ?? "No firmware"}</dd>
            <dt>Nodes on other firmware</dt><dd>{accepted.nodes_outdated}</dd>
            <dt>Over-the-air check</dt><dd>{verdict.kind === "ota" ? "Compatible" : `${verdict.label ?? "Not checked"} · ${accepted.ota_v1.reason_code ?? "no reason given"}`} · the upload's early check</dd>
          </dl>
        </details>
        <div className="hw-done__actions">
          <BlockLink variant="primary" href={BASE}>Back to firmware</BlockLink>
        </div>
      </div>
    );
  }

  return (
    <div className="hw-workspace hw-narrow hw-fwupload" data-firmware="upload" data-upload={phase}>
      {hero}
      <div className="hw-title hw-fwupload__title">
        <h1 id="page-title" ref={titleRef} tabIndex={-1} className="hw-title__h">{phase === "refused" ? "Your hub didn't add this file." : phase === "lost" ? "No confirmed answer." : phase === "uncertain" ? "Check your hub’s storage." : "Add firmware to your hub."}</h1>
        <p className="hw-title__lead">
          {phase === "refused"
            ? "Nothing changed on your hub."
            : phase === "uncertain"
              ? "The file became current. Your hub couldn't confirm that it will survive a restart."
            : phase === "lost"
              ? "The file may or may not have arrived. The firmware page shows what your hub has now."
              : "Your hub checks the file, keeps it, and makes it the firmware it offers. Nodes keep what they run until you update them."}
        </p>
      </div>

      {(phase === "refused" || phase === "uncertain") && refusal && (
        <StateNotice kind="error" title="Your hub's answer" live={false}>{refusal}</StateNotice>
      )}
      {phase === "lost" && (
        <StateNotice kind="unavailable" title="No answer from your hub" live={false}>Check which firmware is current before uploading again. The same file with the same labels and notes is kept once.</StateNotice>
      )}

      {(phase === "form" || phase === "sending") && (
        <form className="hw-fwupload__form" onSubmit={(e) => { e.preventDefault(); send(); }} noValidate>
          <div className="hw-fwupload__file" data-chosen={chosen ? "" : undefined} data-error={fileError || undefined}>
            <input
              hidden type="file" accept=".bin" aria-label="Firmware .bin file" ref={fileRef}
              onChange={(event) => setChosen(event.target.files?.[0] ?? null)}
            />
            {chosen
              ? (
                  <p className="hw-fwupload__filename"><FileUp aria-hidden="true" /> <span className="hw-mono">{chosen.name}</span></p>
                )
              : (
                  <p className="hw-fwupload__filename hw-fwupload__filename--none"><FileUp aria-hidden="true" /> No file chosen</p>
                )}
            <Button variant="secondary" disabled={phase === "sending" || !read.live} onClick={() => fileRef.current?.click()}>{chosen ? "Choose another file" : "Choose a file"}</Button>
            {fileError && <p className="ngds-field__error" role="alert">Choose the firmware file to add.</p>}
          </div>
          <div className="hw-fwupload__labels">
            <TextField disabled={phase === "sending"} label="Version" value={version} onChange={(e) => setVersion(e.target.value)} error={versionError} autoComplete="off" spellCheck={false} />
            <TextField disabled={phase === "sending"} label="Build" value={build} onChange={(e) => setBuild(e.target.value)} error={buildError} autoComplete="off" spellCheck={false} helper="As your build names it. Your hub checks the file against both." />
          </div>
          <TextAreaField disabled={phase === "sending"} label="Release notes (optional)" value={notes} onChange={(e) => setNotes(e.target.value)} rows={3} helper="Shown under What's new." />
          {read.loading && <StateNotice kind="loading" title="Checking firmware…" />}
          {!read.live && !read.loading && <StateNotice kind="unavailable" title="Your hub isn't answering" live={false}>You can upload once it answers again.</StateNotice>}
          {current && <p className="ngds-helper">Your hub's current firmware is {firmwareLabel(current.version, current.build_hash)}. An accepted file replaces it as the firmware your hub offers; updates already started keep the firmware they named.</p>}
          <div className="hw-done__actions">
            <Button type="submit" variant="primary" block disabled={phase === "sending" || !read.live} loading={phase === "sending"} loadingLabel="Uploading…">Upload and check</Button>
            {phase !== "sending" && <BlockLink variant="secondary" href={BASE}>Not now</BlockLink>}
          </div>
        </form>
      )}

      {phase === "uncertain" && <BlockLink variant="primary" href={BASE}>Back to firmware</BlockLink>}
      {(phase === "refused" || phase === "lost") && (
        <div className="hw-done__actions">
          <Button variant="primary" block onClick={again}>Choose another file</Button>
          <BlockLink variant="secondary" href={BASE}>Back to firmware</BlockLink>
        </div>
      )}
    </div>
  );
}
