import { useState } from "react";
import { count, duration } from "../format.js";

/** The four-step pipeline: replay, ordering search, delta debugging, verification. */
export default function Analysis({ canAnalyze, analysis, analyzing, error, onRun, requests, onOpen, file }) {
  if (!analysis) {
    return (
      <section className="card analysis-cta">
        <div>
          <h2>Find the minimal reproduction</h2>
          <p className="muted">
            GhostBug replays this session against a fresh copy of the app, searches the possible orders
            of overlapping requests, and cuts the recording down with delta debugging.
          </p>
          {!canAnalyze && (
            <p className="notice">
              Analysis is off. Restart the dashboard with <code>--app</code> and <code>--reset</code>, for example:
              <br />
              <code>ghostbug dashboard --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear</code>
            </p>
          )}
          {error && <p className="notice notice-error">{error}</p>}
        </div>
        <button className="btn btn-primary" disabled={!canAnalyze || analyzing} onClick={onRun}>
          {analyzing ? <><span className="spinner" aria-hidden="true" /> Replaying…</> : "Find minimal reproduction"}
        </button>
      </section>
    );
  }

  const a = analysis;
  const o = a.ordering;
  const v = a.verification;
  const label = (i) => `#${i + 1} ${requests[i].method} ${requests[i].path}`;

  return (
    <section className="card analysis">
      <div className="hero">
        <div className="hero-numbers">
          <span className="hero-from">{count(a.event_count)} events</span>
          <span className="hero-arrow" aria-hidden="true">→</span>
          <span className="hero-to">{a.minimal.length} requests</span>
        </div>
        <div className="muted">
          {count(a.request_count)} recorded requests cut to {a.minimal.length} ({(a.reduction * 100).toFixed(1)}% fewer)
          {v && <> · reproduced in <strong>{v.reproduced} of {v.runs}</strong> runs</>}
        </div>
      </div>

      <ol className="pipeline">
        <Step n={1} title="Replay in recorded order" ok={a.recorded_order_fails}
          result={a.recorded_order_fails ? "Reproduces" : "Does not reproduce"}
          note={a.recorded_order_fails ? "The arrival order already fails." : "The order requests arrived in hides the bug."} />
        <Step n={2} title="Ordering search" ok={!!o} skipped={!o}
          result={o ? `Found after ${o.tries} ${o.tries === 1 ? "try" : "tries"}` : "Not needed"}
          note={o ? (
            <>
              {o.distance} swap{o.distance === 1 ? "" : "s"} from the recording.
              {o.triggers.map((t) => (
                <span key={`${t.first}-${t.second}`} className="trigger">
                  Trigger: <button className="btn-link" onClick={() => onOpen(t.first)}>{label(t.first)}</button>
                  {" "}runs before{" "}
                  <button className="btn-link" onClick={() => onOpen(t.second)}>{label(t.second)}</button>
                </span>
              ))}
            </>
          ) : "Recorded order already fails."} />
        <Step n={3} title="Delta debugging" ok
          result={`${a.ddmin.from} → ${a.ddmin.to} requests`}
          note={`${a.ddmin.replays} replays in ${duration(a.ddmin.seconds * 1000)}; removing any one request makes the bug disappear.`} />
        <Step n={4} title="Verify" ok={v && v.reproduced === v.runs}
          result={v ? `${v.reproduced} of ${v.runs} runs` : "Skipped"}
          note={v ? `${Math.round(v.rate * 100)}% reproduction rate on a fresh app each run.` : ""} />
      </ol>

      <div className="split">
        <div>
          <div className="code-head"><h3>Minimal reproduction</h3></div>
          <p className="muted small">Click a step to see the full request.</p>
          <ol className="minimal">
            {a.minimal.map((i) => (
              <li key={i}>
                <button className="minimal-row" onClick={() => onOpen(i)}>
                  <span className="method">{requests[i].method}</span>
                  <span className="path">{requests[i].path}</span>
                  {requests[i].body && <code className="body-preview">{requests[i].body}</code>}
                  <span className="muted">#{i + 1}</span>
                </button>
              </li>
            ))}
          </ol>
        </div>
        <RegressionTest source={a.regression_test} file={file} />
      </div>
    </section>
  );
}

function Step({ n, title, result, note, ok, skipped }) {
  const tone = skipped ? "skip" : ok ? "done" : "miss";
  return (
    <li className={`step step-${tone}`}>
      <div className="step-n" aria-hidden="true">{n}</div>
      <div>
        <div className="step-title">{title}</div>
        <div className="step-result">{result}</div>
        {note && <div className="step-note">{note}</div>}
      </div>
    </li>
  );
}

function RegressionTest({ source, file }) {
  const [copied, setCopied] = useState(false);
  const name = `test_${file.replace(/\.jsonl$/, "").replace(/\W+/g, "_")}_regression.py`;

  const copy = async () => {
    await navigator.clipboard.writeText(source);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob([source], { type: "text/x-python" }));
    const link = Object.assign(document.createElement("a"), { href: url, download: name });
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div>
      <div className="code-head">
        <h3>Regression test</h3>
        <div className="code-actions">
          <button className="btn btn-ghost" onClick={copy}>{copied ? "Copied" : "Copy"}</button>
          <button className="btn btn-ghost" onClick={download}>Download</button>
        </div>
      </div>
      <p className="muted small">Fails while the bug is present, passes once it is fixed. Save it in <code>tests/</code>.</p>
      <pre className="code code-scroll">{source}</pre>
    </div>
  );
}
