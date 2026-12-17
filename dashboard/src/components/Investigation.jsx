import { useEffect, useState } from "react";
import { count, duration } from "../format.js";
import { SectionTitle } from "./Crash.jsx";

const STEPS = ["Capture", "Replay", "Reorder", "Shrink", "Verify"];

/** The five steps, told in plain language, revealed one after another when the results arrive. */
export default function Investigation({ session, analysis, running, runError, seconds, info, investigate, onOpen }) {
  // How many steps are shown as finished. Capture is done as soon as there is a recording.
  const [shown, setShown] = useState(analysis ? 5 : 1);
  useEffect(() => {
    if (!analysis) return setShown(1);
    let n = 1;
    const timer = setInterval(() => {
      n += 1;
      setShown(n);
      if (n >= 5) clearInterval(timer);
    }, 450);
    return () => clearInterval(timer);
  }, [analysis]);

  const a = analysis;
  const label = (i) => `#${i + 1} ${session.request_list[i].path}`;
  const state = (i) => (i < shown ? "done" : running && i === shown ? "active" : "pending");

  return (
    <section className="section wrap" id="investigation">
      <SectionTitle n="03" plain="The" accent="investigation" />
      <div className="story">
        <ol className="story-list">
          <Step name="Capture" state={state(0)} title="Record everything">
            <p>
              While the app was running, GhostBug's recorder saw <strong>{count(session.requests)} requests</strong> and
              logged <strong>{count(session.events)} events</strong>: each request, each answer, each crash, and the
              changes the app made inside each request.
            </p>
          </Step>

          <Step name="Replay" state={state(1)} title="Run it again, exactly as recorded">
            <p>
              Start a fresh copy of the app and send it the same requests, in the order they arrived. If it crashes
              the same way, the bug is reproducible as it stands.
            </p>
            {a && (
              <Result bad={a.recorded_order_fails}>
                {a.recorded_order_fails
                  ? "It crashed again: the recorded order is enough to reproduce it."
                  : "No crash. Replayed in the recorded order, the bug hides."}
              </Result>
            )}
          </Step>

          <Step name="Reorder" state={state(2)} title="Try the other orders that could have happened">
            <p>
              {session.concurrent.length} pair{session.concurrent.length === 1 ? "" : "s"} of requests ran at the same
              time, so the server could have handled them in either order. GhostBug only tries orders that were
              really possible, closest to the recording first.
            </p>
            {a && !a.ordering && <Result>Not needed: the recorded order already crashes.</Result>}
            {a?.ordering && (
              <>
                <Result bad>
                  Tried {a.ordering.tries} possible orders. The crash appears {a.ordering.distance === 1 ? "after a single swap" : `after ${a.ordering.distance} swaps`}.
                </Result>
                {a.ordering.triggers.map((t) => (
                  <div className="swap" key={`${t.first}-${t.second}`}>
                    <div className="swap-row">
                      <span className="swap-tag">As recorded</span>
                      <Chip onClick={() => onOpen(t.second)}>{label(t.second)}</Chip>
                      <span className="arrow">→</span>
                      <Chip onClick={() => onOpen(t.first)}>{label(t.first)}</Chip>
                      <span className="status status-ok">✓ no crash</span>
                    </div>
                    <div className="swap-row">
                      <span className="swap-tag">Swapped</span>
                      <Chip hot onClick={() => onOpen(t.first)}>{label(t.first)}</Chip>
                      <span className="arrow">→</span>
                      <Chip hot onClick={() => onOpen(t.second)}>{label(t.second)}</Chip>
                      <span className="status status-server">✕ crash</span>
                    </div>
                  </div>
                ))}
              </>
            )}
          </Step>

          <Step name="Shrink" state={state(3)} title="Throw away everything that doesn't matter">
            <p>
              <strong>Delta debugging</strong> removes requests in halves, then quarters, then one by one, replaying
              after each cut. Any cut that still crashes is kept. It stops when removing any single request makes the
              crash go away.
            </p>
            {a && (
              <>
                <Funnel
                  rows={[
                    ["Events recorded", a.event_count],
                    ["Requests", a.request_count],
                    ["Requests up to the crash", a.ddmin.from],
                    ["Requests that matter", a.ddmin.to],
                  ]}
                />
                <Result>
                  {a.ddmin.from} → {a.ddmin.to} requests in {a.ddmin.replays} replays ({duration(a.ddmin.seconds * 1000)}).
                </Result>
              </>
            )}
          </Step>

          <Step name="Verify" state={state(4)} title="Make sure the short version really crashes">
            <p>Replay only the remaining requests many times, each on a brand-new copy of the app.</p>
            {a?.verification && (
              <>
                <div className="dots" role="img" aria-label={`${a.verification.reproduced} of ${a.verification.runs} runs crashed`}>
                  {Array.from({ length: a.verification.runs }, (_, i) => (
                    <span key={i} className={`dot ${i < a.verification.reproduced ? "dot-bad" : "dot-good"}`}>
                      {i < a.verification.reproduced ? "✕" : "✓"}
                    </span>
                  ))}
                </div>
                <Result bad>
                  Crashed in {a.verification.reproduced} of {a.verification.runs} runs ({Math.round(a.verification.rate * 100)}%). Reliable enough to debug.
                </Result>
              </>
            )}
          </Step>
        </ol>

        <aside className="glass progress-card">
          <div className="progress-top mono">
            <span>Investigation</span>
            <span className="accent">{String(Math.min(shown, 5)).padStart(2, "0")} / 05</span>
          </div>
          <Ring value={shown / 5} label={running ? "…" : STEPS[Math.min(shown, 5) - 1]} />
          {!a && (
            <>
              <p className="muted small">
                {running
                  ? "Replaying the recording against a fresh copy of the app…"
                  : "Steps 2 to 5 replay the recording against the real app. It takes a few seconds."}
              </p>
              <button className="btn btn-primary wide" onClick={investigate} disabled={!info?.can_analyze || running}>
                {running ? <><span className="spinner" /> Investigating…</> : "▶ Start the investigation"}
              </button>
            </>
          )}
          {a && shown >= 5 && (
            <>
              <p className="small">Done{seconds ? ` in ${seconds.toFixed(1)} s` : ""}.</p>
              <a className="btn btn-primary wide" href="#answer">See the answer ↓</a>
            </>
          )}
          {runError && <p className="notice notice-error small">{runError}</p>}
          <div className="progress-bars" aria-hidden="true">
            {STEPS.map((s, i) => <span key={s} className={i < shown ? "on" : ""} />)}
          </div>
        </aside>
      </div>
    </section>
  );
}

function Step({ name, title, state, children }) {
  return (
    <li className={`story-step is-${state}`}>
      <div className="story-name display">{name}</div>
      <div className="story-dot" aria-hidden="true">{state === "active" && <span className="spinner small" />}</div>
      <div className="story-body">
        <h3>{title}</h3>
        {children}
        {state === "active" && <p className="mono muted small">working…</p>}
      </div>
    </li>
  );
}

function Result({ bad, children }) {
  return <div className={`result ${bad ? "result-bad" : "result-good"}`}>{children}</div>;
}

function Chip({ hot, onClick, children }) {
  return <button className={`chip ${hot ? "chip-hot" : ""}`} onClick={onClick}>{children}</button>;
}

/** Bars on one shared scale, labelled directly. */
function Funnel({ rows }) {
  const max = Math.max(...rows.map(([, v]) => v));
  return (
    <div className="funnel">
      {rows.map(([name, value], i) => (
        <div className="funnel-row" key={name}>
          <span className="funnel-name">{name}</span>
          <span className="funnel-track">
            <span
              className={`funnel-bar ${i === rows.length - 1 ? "funnel-last" : ""}`}
              style={{ width: `${Math.max((value / max) * 100, 1.2)}%` }}
            />
          </span>
          <span className="funnel-value mono">{count(value)}</span>
        </div>
      ))}
    </div>
  );
}

function Ring({ value, label }) {
  const r = 52;
  const c = 2 * Math.PI * r;
  return (
    <div className="ring">
      <svg viewBox="0 0 120 120" aria-hidden="true">
        <circle cx="60" cy="60" r={r} className="ring-track" />
        <circle cx="60" cy="60" r={r} className="ring-fill" strokeDasharray={c} strokeDashoffset={c * (1 - value)} />
      </svg>
      <span className="ring-label display">{label}</span>
    </div>
  );
}
