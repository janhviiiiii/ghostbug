import { useEffect, useMemo, useState } from "react";
import { count, duration } from "../format.js";
import { useInView } from "../motion.jsx";
import { SectionTitle } from "./Crash.jsx";

const STEPS = ["Capture", "Replay", "Reorder", "Shrink", "Verify"];

/** The five steps, told in plain language, revealed one after another when the results arrive. */
export default function Investigation({ session, analysis, running, runError, seconds, info, investigate, settings, setSettings, onOpen }) {
  // How many steps are finished. Capture is done as soon as there is a recording.
  const [shown, setShown] = useState(analysis ? 5 : 1);
  useEffect(() => {
    if (!analysis) return setShown(1);
    let n = 1;
    const timer = setInterval(() => {
      n += 1;
      setShown(n);
      if (n >= 5) clearInterval(timer);
    }, 700);
    return () => clearInterval(timer);
  }, [analysis]);

  const a = analysis;
  const short = (i) => `#${i + 1} ${session.request_list[i].path.split("/").pop()}`;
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
            {a && shown > 1 && (
              <Result bad={a.recorded_order_fails}>
                {a.recorded_order_fails
                  ? "✕ It crashed again: the recorded order is enough to reproduce it."
                  : "✓ No crash. Replayed in the recorded order, the bug hides."}
              </Result>
            )}
          </Step>

          <Step name="Reorder" state={state(2)} title="Try the other orders that could have happened">
            <p>
              {session.concurrent.length} pair{session.concurrent.length === 1 ? "" : "s"} of requests ran at the same
              time, so the server could have handled them in either order. GhostBug only tries orders that were
              really possible, closest to the recording first.
            </p>
            {a && shown > 2 && !a.ordering && <Result>Not needed: the recorded order already crashes.</Result>}
            {a?.ordering && shown > 2 && (
              <>
                <Result bad>
                  ✕ Tried {a.ordering.tries} possible order{a.ordering.tries === 1 ? "" : "s"}{a.ordering.found_at ? `; number ${a.ordering.found_at} was the first to crash` : ""}. The crash appears {a.ordering.distance === 1 ? "after a single swap" : `after ${a.ordering.distance} swaps`}.
                </Result>
                {a.ordering.triggers.map((t) => (
                  <div key={`${t.first}-${t.second}`}>
                    <SwapViz first={short(t.second)} second={short(t.first)} />
                    <div className="swap">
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
            {a && shown > 3 && (
              <>
                <Dissolve total={a.request_count} keep={a.minimal} onOpen={onOpen} />
                <Result>
                  {a.request_count} → {a.ddmin.to} requests · {a.ddmin.replays} replays in {duration(a.ddmin.seconds * 1000)}
                </Result>
              </>
            )}
          </Step>

          <Step name="Verify" state={state(4)} title="Make sure the short version really crashes">
            <p>Replay only the remaining requests many times, each on a brand-new copy of the app.</p>
            {a?.verification && shown > 4 && (
              <>
                <div className="dots" role="img" aria-label={`${a.verification.reproduced} of ${a.verification.runs} runs crashed`}>
                  {Array.from({ length: a.verification.runs }, (_, i) => (
                    <span key={i} className={`dot ${i < a.verification.reproduced ? "dot-bad" : "dot-good"}`} style={{ animationDelay: `${i * 45}ms` }}>
                      {i < a.verification.reproduced ? "✕" : "✓"}
                    </span>
                  ))}
                </div>
                <Result bad>
                  ✕ Crashed in {a.verification.reproduced} of {a.verification.runs} runs ({Math.round(a.verification.rate * 100)}%). Reliable enough to debug.
                </Result>
                {a.crash?.message && a.crash.message !== session.failure.message && (
                  <p className="muted small">The short version says <code>{a.crash.message}</code>; the recording said <code>{session.failure.message}</code>. Same bug, other numbers.</p>
                )}
                {!a.match && (
                  <p className="muted small">This result was saved before GhostBug compared messages and code locations. Run it again to check that it is the same bug.</p>
                )}
              </>
            )}
          </Step>
        </ol>

        <aside className="glass progress-card">
          <div className="progress-top mono">
            <span>Investigation</span>
            <span className="accent">{String(Math.min(shown, 5)).padStart(2, "0")} / 05</span>
          </div>
          <Ring value={shown / 5} label={running ? "…" : STEPS[Math.min(shown, 5) - 1]} spinning={running} />
          <Terminal session={session} analysis={a} shown={shown} running={running} />
          <Settings settings={settings} setSettings={setSettings} info={info} disabled={running} />
          {!a && (
            <button className="btn btn-primary wide shine" onClick={investigate} disabled={!info?.can_analyze || running}>
              {running ? <><span className="spinner" /> Investigating…</> : "▶ Start the investigation"}
            </button>
          )}
          {a?.saved && !running && (
            <div className="saved-note small">
              <span className="status status-ok">✓ Saved</span>{" "}
              <span className="muted">{new Date(a.saved.analyzed_at * 1000).toLocaleString()} · {a.saved.settings.verify_runs} checks · up to {a.saved.settings.max_orders} orders{a.saved.settings.runs_per_test > 1 ? ` · ${a.saved.settings.min_hits}/${a.saved.settings.runs_per_test} hits` : ""}</span>
              <button className="btn-link" onClick={investigate} disabled={!info?.can_analyze}>↻ Run again</button>
              {a.app_changed_to && <p className="muted small">The app has changed since (was <code>{a.saved.app_version}</code>, now <code>{a.app_changed_to}</code>), so this may be out of date.</p>}
            </div>
          )}
          {a && shown >= 5 && (
            <a className="btn btn-primary wide shine" href="#answer">
              Done{seconds >= 0.2 ? ` in ${seconds.toFixed(1)} s` : ""} · see the answer <span className="arrow-bob">↓</span>
            </a>
          )}
          {runError && <p className="notice notice-error small">{runError}</p>}
        </aside>
      </div>
    </section>
  );
}

/** How hard the investigation tries. The same knobs as `ghostbug minimize` on the command line. */
function Settings({ settings, setSettings, info, disabled }) {
  const verify = settings.verify_runs ?? info?.verify_runs ?? 20;
  const set = (k, v, lo, hi) => {
    const n = Math.min(hi, Math.max(lo, Math.round(Number(v) || lo)));
    setSettings((s) => {
      const next = { ...s, [k]: n };
      if (next.min_hits > next.runs_per_test) next.min_hits = next.runs_per_test;
      return next;
    });
  };
  const field = (k, label, value, lo, hi, help) => (
    <label className="setting" title={help}>
      <span>{label}</span>
      <input className="field field-qty" type="number" min={lo} max={hi} value={value} disabled={disabled}
        onChange={(e) => set(k, e.target.value, lo, hi)} />
    </label>
  );
  return (
    <details className="settings">
      <summary className="mono">⚙ Settings</summary>
      {field("verify_runs", "Verification replays", verify, 0, 200, "How many times the minimal sequence is replayed to measure reliability")}
      {field("max_orders", "Max orders to try", settings.max_orders, 1, 2000, "Upper limit for the ordering search when the recorded order does not crash")}
      {field("runs_per_test", "Replays per candidate", settings.runs_per_test, 1, 20, "For flaky bugs: replay each candidate several times")}
      {field("min_hits", "Crashes needed", settings.min_hits, 1, settings.runs_per_test, "How many of those replays must crash to count it as crashing")}
      <label className="setting" title="When a crash counts as the recorded bug. Strict: same error, message and place in the code. Flexible: the message may differ. Legacy: same error type on the same request.">
        <span>Same bug means</span>
        <select className="field" style={{ width: 112 }} value={settings.match} disabled={disabled}
          onChange={(e) => setSettings((s) => ({ ...s, match: e.target.value }))}>
          <option value="strict">strict</option>
          <option value="flexible">flexible</option>
          <option value="legacy">legacy</option>
        </select>
      </label>
      <label className="setting" title="Which request orders are tried first. Guided: swap requests that touched the same data, mixed with the other two. Nearest: closest to the recording. Random: any possible order.">
        <span>Order search</span>
        <select className="field" style={{ width: 112 }} value={settings.strategy} disabled={disabled}
          onChange={(e) => setSettings((s) => ({ ...s, strategy: e.target.value }))}>
          <option value="guided">guided</option>
          <option value="nearest">nearest</option>
          <option value="random">random</option>
        </select>
      </label>
      <p className="muted small">Raise replays per candidate for bugs that only crash some of the time.</p>
    </details>
  );
}

function Step({ name, title, state, children }) {
  // The step's big name lights up as it scrolls into the middle of the screen.
  const [ref, inView] = useInView({ rootMargin: "-25% 0px -35% 0px", threshold: 0 });
  return (
    <li ref={ref} className={`story-step is-${state} ${inView ? "in-view" : ""}`}>
      <div className="story-name display">{name}</div>
      <div className="story-dot" aria-hidden="true">{state === "active" && <span className="spinner small" />}</div>
      <div className="story-body">
        <h3>{title}</h3>
        {children}
        {state === "active" && <p className="mono muted small typing">working</p>}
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

/** Two blocks that keep swapping places: recorded order passes, swapped order crashes. */
function SwapViz({ first, second }) {
  return (
    <div className="swapviz" aria-hidden="true">
      <div className="sv-track">
        <span className="sv-block sv-a">{first}</span>
        <span className="sv-block sv-b">{second}</span>
        <span className="sv-check">checkout</span>
      </div>
      <div className="sv-result">
        <span className="sv-ok">✓ no crash</span>
        <span className="sv-bad">✕ crash</span>
      </div>
    </div>
  );
}

/** Every request as a cell; all but the minimal ones dissolve away. */
function Dissolve({ total, keep, onOpen }) {
  const kept = useMemo(() => new Set(keep), [keep]);
  const [ref, inView] = useInView({ threshold: 0.3 });
  const delays = useMemo(() => Array.from({ length: total }, (_, i) => ((i * 7919) % 97) / 97), [total]);
  return (
    <div ref={ref} className={`dissolve ${inView ? "go" : ""}`}>
      <div className="dissolve-grid">
        {Array.from({ length: total }, (_, i) => (
          <button
            key={i}
            className={`cell ${kept.has(i) ? "cell-keep" : ""}`}
            style={{ transitionDelay: kept.has(i) ? "1.9s" : `${delays[i] * 1.6}s` }}
            onClick={() => onOpen(i)}
            title={`Request #${i + 1}`}
            tabIndex={kept.has(i) ? 0 : -1}
          />
        ))}
      </div>
      <div className="dissolve-legend mono small">
        <span><i className="cell cell-keep" /> needed for the crash ({keep.length})</span>
        <span><i className="cell cell-gone" /> removed ({total - keep.length})</span>
      </div>
    </div>
  );
}

/** A small console that prints what each step found. */
function Terminal({ session, analysis: a, shown, running }) {
  const lines = [`capture   ${count(session.events)} events, ${count(session.requests)} requests`];
  if (a) {
    lines.push(`replay    ${a.recorded_order_fails ? "✕ crash" : "✓ no crash (bug hides)"}`);
    lines.push(a.ordering ? `reorder   ${a.ordering.tries} tried${a.ordering.found_at ? `, found at ${a.ordering.found_at}` : ""}, ${a.ordering.distance} swap → ✕` : "reorder   not needed");
    lines.push(`shrink    ${a.request_count} → ${a.ddmin.to} requests`);
    if (a.verification) lines.push(`verify    ✕ ${a.verification.reproduced}/${a.verification.runs} runs crashed`);
  }
  const visible = lines.slice(0, shown);
  return (
    <div className="terminal mono" aria-live="polite">
      {visible.map((l, i) => (
        <div key={i} className="term-line"><span className="term-prompt">$</span> {l}</div>
      ))}
      <div className="term-line">
        <span className="term-prompt">$</span> {running ? "replaying" : a && shown >= 5 ? "done" : "ready"}
        <span className="caret" />
      </div>
    </div>
  );
}

function Ring({ value, label, spinning }) {
  const r = 52;
  const c = 2 * Math.PI * r;
  return (
    <div className={`ring ${spinning ? "ring-spin" : ""}`}>
      <svg viewBox="0 0 120 120" aria-hidden="true">
        <circle cx="60" cy="60" r={r} className="ring-track" />
        <circle cx="60" cy="60" r={r} className="ring-fill" strokeDasharray={c} strokeDashoffset={c * (1 - value)} />
      </svg>
      <span className="ring-label display">{label}</span>
    </div>
  );
}
