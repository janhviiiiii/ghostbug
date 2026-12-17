import { count, duration, when } from "../format.js";
import { Ghost } from "./Ghost.jsx";

export default function Hero({ file, index, session, analysis, running, info, investigate }) {
  const crashed = !!session.failure;
  return (
    <section className="hero wrap">
      <div className="hero-text">
        <div className="eyebrow">(01) · {file} · session {index + 1} · recorded {when(session.started_at)}</div>
        {crashed ? (
          <h1 className="display">
            One crash.<br />
            <span className="accent-word">{count(session.events)}</span> events.<br />
            Find what matters.
          </h1>
        ) : (
          <h1 className="display">
            <span className="accent-word">{count(session.events)}</span> events.<br />
            No crash.
          </h1>
        )}
        <p className="lead">
          <strong>GhostBug is a debugging tool for web apps.</strong> It records every request an app receives.
          When the app crashes, GhostBug replays the recording on a fresh copy of the app, works out which
          order of events caused the crash, and cuts the recording down to the few steps a developer needs to fix it.
        </p>
        {crashed ? (
          <div className="hero-actions">
            {analysis ? (
              <a className="btn btn-primary" href="#answer">See the {analysis.minimal.length} steps that cause it ↓</a>
            ) : (
              <button className="btn btn-primary" onClick={investigate} disabled={!info?.can_analyze || running}>
                {running ? <><span className="spinner" /> Investigating…</> : "▶ Start the investigation"}
              </button>
            )}
            <a className="btn btn-ghost" href="#how">How does it work?</a>
          </div>
        ) : (
          <p className="lead muted">This session finished without errors, so there is nothing to investigate. Pick a session marked ✕ in the menu at the top.</p>
        )}
        {crashed && !info?.can_analyze && (
          <p className="notice">Investigation is off: start the dashboard with <code>--app</code> and <code>--reset</code> (the launcher does this for you).</p>
        )}
      </div>
      <div className="hero-art" aria-hidden="true">
        <div className="hero-glow" />
        <Ghost size={220} className="float" />
      </div>

      <div className="stats">
        <Stat value={count(session.events)} label="Events captured" />
        <Stat value={count(session.requests)} label="Requests to the app" />
        <Stat value={count(session.concurrent.length)} label="Pairs that ran at the same time" />
        <Stat
          value={crashed ? "1" : "0"}
          label={crashed ? `Crash · ${session.failure.exception_type || `HTTP ${session.failure.status}`}` : "Crashes"}
          tone={crashed ? "bad" : "good"}
        />
      </div>
      <div className="hero-foot mono muted">Session length {duration(session.duration_ms)}</div>
    </section>
  );
}

function Stat({ value, label, tone }) {
  return (
    <div className="stat">
      <div className={`stat-value ${tone ? `stat-${tone}` : ""}`}>
        {value}
        {tone && <span className="stat-mark" aria-hidden="true">{tone === "bad" ? "✕" : "✓"}</span>}
      </div>
      <div className="stat-label">{label}</div>
    </div>
  );
}
