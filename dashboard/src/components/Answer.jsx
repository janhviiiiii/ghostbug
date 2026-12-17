import { useState } from "react";
import { SectionTitle } from "./Crash.jsx";
import { Reveal } from "../motion.jsx";
import { api } from "../api.js";

function shortBody(body) {
  if (!body) return null;
  try {
    const data = JSON.parse(body);
    return Object.entries(data).map(([k, v]) => `${k}: ${JSON.stringify(v)}`).join(", ");
  } catch {
    return body.length > 60 ? `${body.slice(0, 57)}…` : body;
  }
}

export default function Answer({ session, analysis, running, investigate, info, onOpen, file, index }) {
  if (!analysis) {
    return (
      <section className="section wrap" id="answer">
        <SectionTitle n="04" plain="The" accent="answer" />
        <div className="glass spot placeholder">
          <p>The answer appears here after the investigation: the few requests that cause the crash, and a test you can keep.</p>
          <button className="btn btn-primary" onClick={investigate} disabled={!info?.can_analyze || running}>
            {running ? <><span className="spinner" /> Investigating…</> : "▶ Start the investigation"}
          </button>
        </div>
      </section>
    );
  }

  const a = analysis;
  const f = session.failure;
  const trigger = a.ordering?.triggers[0];

  return (
    <section className="section wrap" id="answer">
      <SectionTitle n="04" plain="" accent={`${a.minimal.length} steps`} after="to the crash" />
      <Reveal as="p" className="lead">
        Out of {a.request_count} requests, only these {a.minimal.length} are needed. Send them to the app in this
        order and it crashes, {a.verification ? `${a.verification.reproduced} times out of ${a.verification.runs}` : "every time"}.
        Leave any one out and it doesn't.
      </Reveal>

      <ol className="steps-flow">
        {a.minimal.map((i, k) => {
          const r = session.request_list[i];
          const last = k === a.minimal.length - 1;
          const isTrigger = trigger && (i === trigger.first || i === trigger.second);
          return (
            <li key={i} className={`flow-card glass spot tilt ${last ? "flow-crash" : ""}`} style={{ animationDelay: `${k * 120}ms` }}>
              <button className="flow-inner" onClick={() => onOpen(i)}>
                <span className="flow-n mono">{String(k + 1).padStart(2, "0")}</span>
                <span className="flow-method mono">{r.method}</span>
                <span className="flow-path mono">{r.path}</span>
                {shortBody(r.body) && <span className="flow-body mono">{shortBody(r.body)}</span>}
                <span className="flow-foot">
                  {last ? (
                    <span className="status status-server">✕ crash · {f.exception_type || `HTTP ${f.status}`}</span>
                  ) : isTrigger ? (
                    <span className="tag tag-trigger">order matters</span>
                  ) : (
                    <span className="muted small">request #{i + 1}</span>
                  )}
                </span>
              </button>
            </li>
          );
        })}
      </ol>

      {trigger && (
        <Reveal as="p" className="callout">
          <strong>Order matters:</strong> request #{trigger.first + 1} must be handled before #{trigger.second + 1}. They
          arrived the other way round, which is why the plain replay missed it.
        </Reveal>
      )}

      <RegressionTest source={a.regression_test} file={file} />

      {a.saved && (
        <Reveal className="glass spot report-card">
          <div>
            <div className="eyebrow">Investigation report</div>
            <h3>Take the finding with you</h3>
            <p className="muted small">
              Summary, crash, ordering, minimal steps and the regression test in one file, for a bug ticket or a
              project report. Saved {new Date(a.saved.analyzed_at * 1000).toLocaleString()}.
            </p>
          </div>
          <div className="row">
            <a className="btn btn-ghost" href={api.reportUrl(file, index, "md")}>⤓ Markdown</a>
            <a className="btn btn-primary" href={api.reportUrl(file, index, "html")}>⤓ HTML report</a>
          </div>
        </Reveal>
      )}
    </section>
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
    Object.assign(document.createElement("a"), { href: url, download: name }).click();
    URL.revokeObjectURL(url);
  };

  return (
    <Reveal className="glass spot test-card">
      <div className="test-head">
        <div>
          <div className="eyebrow">A test you can keep</div>
          <h3>GhostBug wrote a regression test for this crash</h3>
          <p className="muted small">
            It fails while the bug is there and passes once it is fixed. Save it in <code>tests/</code> and run{" "}
            <code>pytest</code>, so this bug can never come back unnoticed.
          </p>
        </div>
        <div className="row">
          <button className="btn btn-ghost" onClick={copy}>{copied ? "Copied ✓" : "Copy"}</button>
          <button className="btn btn-primary" onClick={download}>Download {name}</button>
        </div>
      </div>
      <pre className="code code-scroll">{source}</pre>
    </Reveal>
  );
}
