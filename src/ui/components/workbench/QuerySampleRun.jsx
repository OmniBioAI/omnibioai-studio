import React, { useId, useState } from "react";
import { Panel, PanelBody, PanelHeader } from "../UI";
import { csrfToken, pluginSampleRunUrl } from "../../lib/pluginApi";

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

// "Run sample" for a query page. A panel of its own, above the query: starting a sample run adds
// the run's id and nothing else, so the search form, its results and any open detail all stay
// exactly where they were. There is no form to fill here and no input to paste -- the sample is
// the plugin's own, and the server stages it -- so this is one button and one line of outcome,
// not the run form's SampleDataPanel.
export default function QuerySampleRun({ slug, sample }) {
  const reasonId = useId();
  const [busy, setBusy] = useState(false);
  const [runId, setRunId] = useState("");
  const [error, setError] = useState("");

  async function run() {
    setBusy(true); setError(""); setRunId("");
    try {
      const response = await fetch(pluginSampleRunUrl(slug), {
        method: "POST",
        credentials: "same-origin",
        headers: { Accept: "application/json", "X-CSRFToken": csrfToken() },
      });
      let payload = {};
      try { payload = await response.json(); } catch { /* handled below */ }
      if (!response.ok) throw new Error(payload.error || `Unable to start the sample run (${response.status}).`);
      if (!payload.run_id) throw new Error("Workbench did not return a run ID.");
      setRunId(payload.run_id);
    } catch (failure) {
      // The refusals this route answers with are written to be read -- "Sign in to run the
      // sample", "Too many sample runs; try again later", a reason why the sample cannot run on
      // this server. The same strings already appear on this page, as sample.reason, and on the
      // run form's own "Use sample data". So the message is shown as the native renderer shows
      // it, with a fallback for anything that arrives without one.
      setError(failure.message || "Unable to start the sample run.");
    } finally {
      setBusy(false);
    }
  }

  return <Panel>
    <PanelHeader title="Sample run" />
    <PanelBody>
      <p className="query-sample__description">
        {sample.description || "Run this application on its own bundled sample data."}
      </p>
      <p className="query-sample__meta">
        {sample.provenance ? <span>Provenance: {sample.provenance}. </span> : null}
        {sample.licence ? <span>Licence: {sample.licence}. </span> : null}
        <span>Size: {formatBytes(sample.total_bytes)}.</span>
      </p>
      {sample.runtime_restrictions.length ? (
        <div className="query-sample__restrictions">
          <strong>Runtime restrictions</strong>
          <ul>{sample.runtime_restrictions.map(item => <li key={item}>{item}</li>)}</ul>
        </div>
      ) : null}
      {sample.requires.gpu ? <p>Runs on a GPU.</p> : null}
      <button
        type="button"
        className="omni-btn omni-btn--secondary omni-btn--md"
        onClick={run}
        disabled={!sample.available || busy}
        aria-describedby={sample.available ? undefined : reasonId}
      >
        {busy ? "Starting…" : "Run sample"}
      </button>
      {sample.available ? null : <p id={reasonId} className="query-sample__reason">{sample.reason}</p>}
      {runId ? (
        <p role="status" className="query-sample__started">
          Sample run started. Run ID <code>{runId}</code> — follow it under Jobs.
        </p>
      ) : null}
      {error ? <p role="alert" className="plugin-error">{error}</p> : null}
    </PanelBody>
  </Panel>;
}
