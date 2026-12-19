/* Benchmark: the evaluation. Runs a suite of scenarios end to end (record in the Lab, then the full
   pipeline) and measures reduction, reliability and time. Everything happens live, case by case. */
import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { CountUp, Lines, Reveal } from "../motion.jsx";
import { Link, sessionPath } from "../router.jsx";

const APP_NAME = { shop: "Shop", tickets: "Cinema tickets" };
const SCALES = [[0.5, "×0.5"], [1, "×1"], [2, "×2"]];
// Validated with the dataviz palette checker for the dark card surface (#071a1c).
const SERIES = { recorded: "#1aa6aa", minimal: "#e85a25" };

function niceMax(v) {
  const step = 10 ** Math.floor(Math.log10(Math.max(v, 1)));
  return Math.ceil(v / step) * step;
}

export default function Benchmark({ info, refresh }) {
  const [suite, setSuite] = useState(null);
  const [presets, setPresets] = useState({});
  const [scale, setScale] = useState(1);
  const [rows, setRows] = useState([]);
  const [running, setRunning] = useState(false);
  const [bugs, setBugs] = useState(null);
  const [error, setError] = useState(null);
  const stop = useRef(false);

  const available = info && info.plugins?.includes("/api/lab") && info.can_analyze;

  useEffect(() => {
    if (!available) return;
    api.lab.scenarios().then((d) => {
      setSuite(d.benchmark);
      setPresets(Object.fromEntries(d.presets.map((p) => [p.id, p])));
    }, (e) => setError(e.message));
    api.lab.bugs().then(setBugs, () => {});
  }, [available]);

  const cases = (suite ?? []).map((c, i) => {
    const p = presets[c.preset];
    return { id: i, preset: p, noise: Math.round(c.noise * scale), expectCrash: p?.bug !== "none" };
  });

  async function runAll() {
    stop.current = false;
    setRunning(true);
    setError(null);
    const fresh = cases.map((c) => ({ ...c, state: "queued" }));
    setRows(fresh);
    const set = (i, patch) => setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...patch } : r)));
    for (let i = 0; i < fresh.length; i++) {
      if (stop.current) { set(i, { state: "skipped" }); continue; }
      const c = fresh[i];
      const t0 = performance.now();
      try {
        set(i, { state: "recording" });
        const p = c.preset;
        const run = await api.lab.run({ app: p.app, name: p.name, steps: p.steps, noise: c.noise, seed: p.seed, slow_inventory: p.slow_inventory });
        set(i, { run });
        if (!run.crashed) {
          set(i, { state: "done", seconds: (performance.now() - t0) / 1000 });
          continue;
        }
        set(i, { state: "investigating" });
        const a = await api.analyze(run.file, run.session);
        set(i, { state: "done", analysis: a, seconds: (performance.now() - t0) / 1000 });
      } catch (e) {
        set(i, { state: "error", error: e.message, seconds: (performance.now() - t0) / 1000 });
      }
    }
    setRunning(false);
    refresh();
  }

  // ?run=1 starts the suite on open (for live demos).
  const [autoRan, setAutoRan] = useState(false);
  useEffect(() => {
    if (suite && !autoRan && new URLSearchParams(location.search).has("run")) {
      setAutoRan(true);
      runAll();
    }
  }, [suite, autoRan]);

  const done = rows.filter((r) => r.state === "done");
  const analysed = done.filter((r) => r.analysis);
  const correct = done.filter((r) => verdict(r) === "pass").length;
  const meanReduction = analysed.length ? analysed.reduce((n, r) => n + r.analysis.reduction, 0) / analysed.length : 0;
  const meanTime = done.length ? done.reduce((n, r) => n + r.seconds, 0) / done.length : 0;
  const allReliable = analysed.filter((r) => r.analysis.verification?.rate === 1).length;
  const needOrder = analysed.filter((r) => !r.analysis.recorded_order_fails).length;

  function csv() {
    const head = ["app", "case", "bug", "noise", "requests_recorded", "crashed", "recorded_order_fails", "orders_tried", "found_at_order", "ddmin_from", "minimal_requests", "replays", "reduction_pct", "reproduced", "verify_runs", "seconds", "verdict"];
    const lines = rows.map((r) => {
      const a = r.analysis;
      return [r.preset.app, r.preset.name, r.preset.bug, r.noise, r.run?.requests ?? "", r.run?.crashed ?? "", a?.recorded_order_fails ?? "", a?.ordering?.tries ?? 0, a?.ordering?.found_at ?? "",
        a?.ddmin.from ?? "", a?.minimal.length ?? "", a?.ddmin.replays ?? "", a ? (a.reduction * 100).toFixed(1) : "",
        a?.verification?.reproduced ?? "", a?.verification?.runs ?? "", r.seconds?.toFixed(2) ?? "", verdict(r)]
        .map((v) => `"${String(v).replace(/"/g, '""')}"`).join(",");
    });
    const blob = new Blob([[head.join(","), ...lines].join("\n")], { type: "text/csv" });
    const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: "ghostbug-benchmark.csv" });
    a.click();
    URL.revokeObjectURL(a.href);
  }

  if (info && !available) {
    return (
      <main className="wrap page-head">
        <div className="eyebrow">(01) · Benchmark needs the Lab and --app</div>
        <h1 className="display page-title"><span className="accent-word">Benchmark</span></h1>
        <p className="lead">The benchmark records scenarios in the Bug Lab and analyzes them, so it needs both. Start the dashboard with:</p>
        <pre className="code">ghostbug dashboard --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear --app-for "tickets*.jsonl" examples.ticket_app:replay_app --lab examples.lab</pre>
      </main>
    );
  }

  const bugsOff = bugs && Object.values(bugs).some((v) => !v);

  return (
    <main className="wrap">
      <section className="page-head" id="top">
        <div className="eyebrow">(01) · evaluation</div>
        <h1 className="display page-title"><Lines lines={[<>How well does it <span className="accent-word">work?</span></>]} /></h1>
        <p className="lead">
          Each case records a known bug scenario in one of two unrelated demo apps, a shop and a cinema on SQLite,
          buried in background traffic, then runs the full pipeline on it.
          A case <strong>passes</strong> when GhostBug finds a minimal sequence that crashes in every verification
          replay, or, for the healthy scenario, when nothing crashes.
        </p>
      </section>

      <div className="glass bench-controls">
        <div>
          <div className="mono small muted">SUITE</div>
          <strong>{cases.length} cases</strong> in {new Set(cases.map((c) => c.preset?.app)).size} apps · {cases.reduce((n, c) => n + c.noise + (c.preset?.steps.length ?? 0), 0)} requests to record · {info?.verify_runs ?? 20} verification replays each
        </div>
        <div className="row">
          <span className="mono small muted">TRAFFIC</span>
          <div className="segmented" role="group" aria-label="Background traffic scale">
            {SCALES.map(([v, label]) => (
              <button key={v} className={scale === v ? "on" : ""} disabled={running} onClick={() => setScale(v)}>{label}</button>
            ))}
          </div>
          {running ? (
            <button className="btn btn-ghost" onClick={() => (stop.current = true)}>■ Stop after this case</button>
          ) : (
            <button className="btn btn-primary shine" onClick={runAll} disabled={!suite}>▶ Run benchmark</button>
          )}
          <button className="btn btn-ghost" onClick={csv} disabled={!done.length}>⤓ CSV</button>
        </div>
      </div>
      {bugsOff && <div className="notice">Some bug switches are off in the <Link to="/lab">Bug Lab</Link>, so the cases for those bugs will not crash.</div>}
      {error && <div className="notice notice-error">{error}</div>}

      <div className="stats bench-stats">
        <Tile value={correct} suffix={`/${rows.length || cases.length}`} label="Cases passed" tone={rows.length && correct === done.length ? "good" : null} />
        <Tile value={Math.round(meanReduction * 100)} suffix="%" label="Mean reduction (requests removed)" tone="hot" />
        <Tile value={allReliable} suffix={`/${analysed.length}`} label="Minimal sequences that crash every replay" />
        <Tile value={needOrder} suffix={`/${analysed.length}`} label="Crashes that needed a reordering" />
      </div>
      {done.length > 0 && <p className="muted small bench-note mono">Mean time per case, recording included: {meanTime.toFixed(1)} s</p>}

      {rows.length > 0 && (
        <>
          <Reveal className="glass bench-chart-card">
            <div className="card-head">
              <h2 className="lab-h">Recorded vs minimal requests</h2>
              <div className="legend">
                <span className="legend-item"><i className="swatch" style={{ background: SERIES.recorded }} /> Recorded (the failing session)</span>
                <span className="legend-item"><i className="swatch" style={{ background: SERIES.minimal }} /> Minimal (GhostBug's answer)</span>
              </div>
            </div>
            <BarChart rows={rows} />
          </Reveal>

          <div className="glass table-card">
            <table className="table bench-table">
              <thead>
                <tr>
                  <th>Case</th><th>Noise</th><th>Recorded</th><th>Recorded order</th><th>Orders tried</th>
                  <th>Minimal</th><th>Replays</th><th>Reduction</th><th>Reliability</th><th>Time</th><th>Result</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => <Row key={r.id} r={r} />)}
              </tbody>
            </table>
          </div>
        </>
      )}

      {rows.length === 0 && (
        <div className="bench-preview">
          {cases.map((c, i) => (
            <Reveal key={i} delay={(i % 4) * 70} className="glass spot tilt bench-case">
              <span className="mono small muted">Case {i + 1} · {APP_NAME[c.preset?.app]}</span>
              <strong>{c.preset?.name}</strong>
              <span className="muted small">{c.preset?.steps.length} steps + {c.noise} background requests</span>
              <span className={`tag ${c.expectCrash ? "tag-overlap" : ""}`}>{c.expectCrash ? `bug: ${c.preset?.bug}` : "no bug expected"}</span>
            </Reveal>
          ))}
        </div>
      )}
    </main>
  );
}

function verdict(r) {
  if (r.state === "error") return "error";
  if (r.state !== "done") return "";
  if (!r.expectCrash) return r.run?.crashed ? "fail" : "pass";
  if (!r.run?.crashed || !r.analysis) return "fail";
  return r.analysis.verification?.rate === 1 ? "pass" : "fail";
}

const STATE_LABEL = { queued: "Queued", recording: "Recording…", investigating: "Investigating…", skipped: "Skipped" };

function Row({ r }) {
  const a = r.analysis;
  const v = verdict(r);
  const busy = r.state === "recording" || r.state === "investigating";
  return (
    <tr className={busy ? "is-busy" : ""}>
      <td><strong>{r.preset.name}</strong><div className="muted small">{APP_NAME[r.preset.app]} · bug: {r.preset.bug}</div></td>
      <td className="mono">{r.noise}</td>
      <td className="mono">{r.run?.requests ?? "–"}</td>
      <td>{a ? (a.recorded_order_fails ? "crashes" : <span className="hot">hides it</span>) : r.run && !r.run.crashed ? "no crash" : "–"}</td>
      <td className="mono">{a ? (a.ordering?.tries ?? 0) : "–"}</td>
      <td className="mono">{a ? <b className="hot">{a.minimal.length}</b> : "–"}</td>
      <td className="mono">{a?.ddmin.replays ?? "–"}</td>
      <td className="mono">{a ? `${(a.reduction * 100).toFixed(1)}%` : "–"}</td>
      <td className="mono">{a?.verification ? `${a.verification.reproduced}/${a.verification.runs}` : "–"}</td>
      <td className="mono">{r.seconds ? `${r.seconds.toFixed(1)} s` : "–"}</td>
      <td>
        {busy || r.state === "queued" || r.state === "skipped" ? (
          <span className="muted small">{busy && <span className="spinner small" />} {STATE_LABEL[r.state]}</span>
        ) : v === "pass" ? (
          <span className="status status-ok">✓ Pass</span>
        ) : v === "error" ? (
          <span className="status status-server" title={r.error}>✕ Error</span>
        ) : (
          <span className="status status-server">✕ Fail</span>
        )}
        {r.run && <div><Link className="small" to={sessionPath(r.run.file, r.run.session)}>session {r.run.session + 1} →</Link></div>}
      </td>
    </tr>
  );
}

/** Grouped horizontal bars on one linear axis, values labelled at the bar ends, tooltip on hover. */
function BarChart({ rows }) {
  const [tip, setTip] = useState(null);
  const data = rows.filter((r) => r.run?.crashed);
  const max = niceMax(Math.max(...data.map((r) => r.run.requests), 10));
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => Math.round(max * f));
  const pct = (v) => `${(v / max) * 100}%`;

  if (!data.length) return <p className="muted">Bars appear as cases crash and get analysed.</p>;

  const show = (e, r, which) => {
    const value = which === "recorded" ? r.run.requests : r.analysis?.minimal.length;
    setTip({ x: e.clientX, y: e.clientY, title: `${r.preset.name} · noise ${r.noise}`, which, value, r });
  };

  return (
    <div className="bars" onMouseLeave={() => setTip(null)}>
      <div className="bars-axis">
        <span />
        <div className="bars-ticks">
          {ticks.map((t) => <span key={t} style={{ left: pct(t) }}>{t}</span>)}
        </div>
      </div>
      {data.map((r) => (
        <div key={r.id} className="bars-row">
          <div className="bars-label"><span>{r.preset.name}</span><span className="muted small mono">noise {r.noise}</span></div>
          <div className="bars-plot">
            {ticks.map((t) => <i key={t} className="bars-grid" style={{ left: pct(t) }} />)}
            <div className="bars-pair">
              <div className="bars-hit" onMouseMove={(e) => show(e, r, "recorded")}>
                <div className="hbar" style={{ width: pct(r.run.requests), background: SERIES.recorded }} />
                <span className="hbar-val mono">{r.run.requests}</span>
              </div>
              <div className="bars-hit" onMouseMove={(e) => show(e, r, "minimal")}>
                {r.analysis ? (
                  <>
                    <div className="hbar" style={{ width: pct(r.analysis.minimal.length), background: SERIES.minimal }} />
                    <span className="hbar-val mono">{r.analysis.minimal.length}</span>
                  </>
                ) : (
                  <span className="hbar-val muted small">analysing…</span>
                )}
              </div>
            </div>
          </div>
        </div>
      ))}
      {tip && (
        <div className="tooltip" style={{ left: tip.x + 14, top: tip.y + 14 }}>
          <div className="tooltip-title">{tip.title}</div>
          <div><i className="swatch" style={{ background: SERIES[tip.which] }} /> {tip.which === "recorded" ? "Recorded" : "Minimal"}: <b>{tip.value ?? "…"}</b> requests</div>
          {tip.r.analysis && <div className="muted small">{(tip.r.analysis.reduction * 100).toFixed(1)}% removed · {tip.r.analysis.ddmin.replays} replays</div>}
        </div>
      )}
    </div>
  );
}

function Tile({ value, suffix, label, tone }) {
  return (
    <div className="stat spot">
      <div className={`stat-value ${tone ? `stat-${tone}` : ""}`}>
        <CountUp value={value} /><span className="stat-suffix">{suffix}</span>
      </div>
      <div className="stat-label">{label}</div>
    </div>
  );
}
