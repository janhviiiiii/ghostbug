import { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";
import { count, duration, when } from "../format.js";
import Analysis from "./Analysis.jsx";
import Timeline from "./Timeline.jsx";
import RequestDrawer from "./RequestDrawer.jsx";

export default function SessionView({ file, index, info }) {
  const [session, setSession] = useState(null);
  const [error, setError] = useState(null);
  const [analysis, setAnalysis] = useState(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [analysisError, setAnalysisError] = useState(null);
  const [openRequest, setOpenRequest] = useState(null);

  useEffect(() => {
    api.session(file, index).then(setSession, (e) => setError(e.message));
  }, [file, index]);

  // ?analyze=1 in the address bar runs the analysis on open (handy for demos).
  useEffect(() => {
    if (session?.failure && info?.can_analyze && new URLSearchParams(location.search).has("analyze")) {
      runAnalysis();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session, info]);

  const runAnalysis = async () => {
    setAnalyzing(true);
    setAnalysisError(null);
    try {
      setAnalysis(await api.analyze(file, index));
    } catch (e) {
      setAnalysisError(e.message);
    } finally {
      setAnalyzing(false);
    }
  };

  // Which other requests each request overlapped with in time.
  const overlaps = useMemo(() => {
    const map = new Map();
    for (const [a, b] of session?.concurrent ?? []) {
      map.set(a, [...(map.get(a) ?? []), b]);
      map.set(b, [...(map.get(b) ?? []), a]);
    }
    return map;
  }, [session]);

  if (error) return <div className="notice notice-error">{error}</div>;
  if (!session) return <div className="muted pad">Loading session…</div>;

  const f = session.failure;
  const req = openRequest != null ? session.request_list[openRequest] : null;

  return (
    <div className="session-view">
      <div className="page-head">
        <div>
          <h1>{file} <span className="muted">· session {index + 1}</span></h1>
          <div className="muted">Recorded {when(session.started_at)} · spans {duration(session.duration_ms)}</div>
        </div>
      </div>

      <div className="tiles">
        <Tile label="Events captured" value={count(session.events)} />
        <Tile label="HTTP requests" value={count(session.requests)} />
        <Tile
          label="Overlapping pairs"
          value={count(session.concurrent.length)}
          note={session.concurrent.length ? "order could have differed" : "all requests in sequence"}
        />
        <Tile
          label="Failure"
          value={f ? f.exception_type || `HTTP ${f.status}` : "None"}
          note={f ? `on ${f.request_name}` : "every request succeeded"}
          tone={f ? "server" : "ok"}
        />
      </div>

      {f && (
        <section className="card failure-card">
          <div className="card-head">
            <span className="status status-server"><span aria-hidden="true">✕</span> Server error</span>
            <h2>{f.exception_type || `HTTP ${f.status}`} on <code>{f.request_name}</code></h2>
            <button className="btn btn-link" onClick={() => setOpenRequest(f.index)}>Open request #{f.index + 1}</button>
          </div>
          {f.message && <p className="failure-message">{f.message}</p>}
          {f.traceback && (
            <details>
              <summary>Traceback</summary>
              <pre className="code">{f.traceback}</pre>
            </details>
          )}
        </section>
      )}

      {f && (
        <Analysis
          canAnalyze={info?.can_analyze}
          analysis={analysis}
          analyzing={analyzing}
          error={analysisError}
          onRun={runAnalysis}
          requests={session.request_list}
          onOpen={setOpenRequest}
          file={file}
        />
      )}

      <Timeline
        session={session}
        overlaps={overlaps}
        analysis={analysis}
        selected={openRequest}
        onOpen={setOpenRequest}
      />

      {req && (
        <RequestDrawer
          request={req}
          overlaps={overlaps.get(req.index) ?? []}
          inMinimal={analysis?.minimal.includes(req.index)}
          onOpen={setOpenRequest}
          onClose={() => setOpenRequest(null)}
        />
      )}
    </div>
  );
}

function Tile({ label, value, note, tone }) {
  return (
    <div className="tile">
      <div className="tile-label">{label}</div>
      <div className={`tile-value ${tone ? `tile-${tone}` : ""}`}>
        {tone && <span aria-hidden="true" className="tile-icon">{tone === "server" ? "✕" : "✓"}</span>}
        {value}
      </div>
      {note && <div className="tile-note">{note}</div>}
    </div>
  );
}
