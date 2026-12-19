import { duration, when } from "../format.js";
import { CountUp, Lines, Scramble } from "../motion.jsx";
import Radar from "./Radar.jsx";
import { Link } from "../router.jsx";

export default function Hero({ file, index, session, analysis, running, info, investigate, onOpen }) {
  const crashed = !!session.failure;
  const n = session.events.toLocaleString();
  return (
    <section className="hero wrap" id="top">
      <div className="hero-text">
        <div className="eyebrow">
          <span className="live-dot" aria-hidden="true" />
          <Scramble text={`(01) · ${file} · session ${index + 1} · ${when(session.started_at)}`} />
        </div>
        <h1 className="display hero-title">
          {crashed ? (
            <Lines lines={["One crash.", <><span className="accent-word">{n}</span> events.</>, <>Find the <span className="hot">ghost.</span></>]} />
          ) : (
            <Lines lines={[<><span className="accent-word">{n}</span> events.</>, "No crash."]} />
          )}
        </h1>
        <p className="lead fade-up" style={{ animationDelay: "450ms" }}>
          <strong>GhostBug is a debugging tool for web apps.</strong> It records every request an app receives.
          When the app crashes, GhostBug replays the recording on a fresh copy of the app, works out which
          order of events caused the crash, and cuts it down to the few steps a developer needs to fix it.
        </p>
        <div className="hero-actions fade-up" style={{ animationDelay: "600ms" }}>
          {crashed && (analysis ? (
            <a className="btn btn-primary shine" href="#answer">See the {analysis.minimal.length} steps that cause it <span className="arrow-bob">↓</span></a>
          ) : (
            <button className="btn btn-primary shine" onClick={investigate} disabled={!info?.can_analyze || running}>
              {running ? <><span className="spinner" /> Investigating…</> : <>▶ Start the investigation</>}
            </button>
          ))}
          <Link className="btn btn-ghost" to="/docs">How does it work?</Link>
        </div>
        {!crashed && <p className="muted">Nothing to investigate in this session. Pick a session marked ✕ in the menu above, or make one in the <Link to="/lab">Bug Lab</Link>.</p>}
        {crashed && !info?.can_analyze && (
          <p className="notice">Investigation is off: start the dashboard with <code>--app</code> and <code>--reset</code> (run-demo.bat does this for you).</p>
        )}
      </div>

      <div className="hero-art fade-in" style={{ animationDelay: "200ms" }}>
        <Radar session={session} onOpen={onOpen} />
      </div>

      <div className="stats">
        <Stat value={session.events} label="Events captured" />
        <Stat value={session.requests} label="Requests to the app" />
        <Stat value={session.concurrent.length} label="Pairs that ran at the same time" tone="hot" />
        <Stat
          value={crashed ? 1 : 0}
          label={crashed ? `${session.failure.check ? "Wrong answer" : "Crash"} · ${session.failure.label}` : "Crashes"}
          tone={crashed ? "bad" : "good"}
          mark={crashed ? "✕" : "✓"}
        />
      </div>
      <div className="hero-foot mono">Session length {duration(session.duration_ms)} · scroll ↓</div>
    </section>
  );
}

function Stat({ value, label, tone, mark }) {
  return (
    <div className="stat spot">
      <div className={`stat-value ${tone ? `stat-${tone}` : ""}`}>
        <CountUp value={value} />
        {mark && <span className="stat-mark" aria-hidden="true">{mark}</span>}
      </div>
      <div className="stat-label">{label}</div>
    </div>
  );
}
