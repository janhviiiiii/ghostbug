/* Live monitor: watch a recording grow while the app runs. Requests stream in over server-sent
   events (/api/live/<file>); a crash raises an alert with a link straight to its investigation.
   With the Bug Lab plugin it can also start slow-paced demo traffic into live.jsonl (shop) or tickets-live.jsonl (cinema). */
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api.js";
import { duration, STATUS, statusKind } from "../format.js";
import { Lines } from "../motion.jsx";
import { Link, sessionPath } from "../router.jsx";

const WINDOW = 60; // seconds shown in the rate chart
const FEED = 80; // rows kept in the feed

function newModel() {
  return { rows: new Map(), order: [], total: 0, errors: 0, client: 0, crashes: [], users: new Map(), perSecond: new Map(), session: null };
}

/** Fold one streamed event into the model (plain objects, mutated in place, flushed to React on a timer). */
function apply(m, e) {
  if (e.kind === "request") {
    const [method, path] = e.name.split(" ");
    const user = path?.split("/")[2];
    const row = { id: e.trace_id, seq: e.seq, method, path, user, t: e.t, session: e.session, status: null, ms: null, error: null };
    m.rows.set(e.trace_id, row);
    m.order.push(e.trace_id);
    if (m.order.length > FEED) m.rows.delete(m.order.shift());
    m.total += 1;
    if (user) m.users.set(user, (m.users.get(user) ?? 0) + 1);
    const sec = Math.floor(e.t);
    const b = m.perSecond.get(sec) ?? { n: 0, err: 0 };
    b.n += 1;
    m.perSecond.set(sec, b);
    m.session = e.session;
  } else if (e.kind === "response") {
    const row = m.rows.get(e.trace_id);
    if (row) Object.assign(row, { status: e.cancelled ? "cancelled" : e.status, ms: e.duration_ms });
    if (e.status >= 500) m.errors += 1;
    else if (e.status >= 400) m.client += 1;
    if (e.failed_check) problem(m, e, `check ${e.failed_check.name}`, e.failed_check.message);
  } else if (e.kind === "exception") {
    problem(m, e, e.type, e.message);
  }
}

/** A crash, or an answer that one of the app's checks rejected. */
function problem(m, e, type, message) {
  const row = m.rows.get(e.trace_id);
  if (row) row.error = type;
  const b = m.perSecond.get(Math.floor(e.t));
  if (b) b.err += 1;
  m.crashes.unshift({ id: e.trace_id, type, message, name: e.name, session: e.session, t: e.t });
}

export default function Live({ info, recordings, refresh }) {
  const hasLab = info?.plugins?.includes("/api/lab");
  const [file, setFile] = useState("live.jsonl");
  const [status, setStatus] = useState("connecting");
  const [view, setView] = useState(() => snapshot(newModel()));
  const model = useRef(newModel());
  const dirty = useRef(false);

  // One EventSource per watched file. Events land in a ref; React re-renders 4 times a second at most.
  useEffect(() => {
    model.current = newModel();
    setView(snapshot(model.current));
    setStatus("connecting");
    const es = new EventSource(api.liveUrl(file));
    es.addEventListener("hello", () => setStatus("live"));
    es.onmessage = (msg) => {
      apply(model.current, JSON.parse(msg.data));
      dirty.current = true;
    };
    es.onerror = () => setStatus("reconnecting");
    es.onopen = () => setStatus("live");
    const flush = setInterval(() => {
      if (dirty.current) {
        dirty.current = false;
        setView(snapshot(model.current));
      }
    }, 250);
    // keep the rate chart moving even when nothing arrives
    const tick = setInterval(() => setView((v) => ({ ...v, now: Date.now() / 1000 })), 1000);
    return () => { es.close(); clearInterval(flush); clearInterval(tick); };
  }, [file]);

  const files = useMemo(() => {
    const names = new Set(["live.jsonl", "tickets-live.jsonl", ...(recordings ?? []).map((r) => r.file)]);
    return [...names];
  }, [recordings]);

  const recent = view.series.slice(-5).reduce((n, b) => n + b.n, 0) / 5;

  return (
    <main className="wrap">
      <section className="page-head" id="top">
        <div className="eyebrow"><span className={`live-dot ${status !== "live" ? "live-dot-off" : ""}`} aria-hidden="true" />(01) · real time</div>
        <h1 className="display page-title"><Lines lines={[<>Live <span className="accent-word">monitor</span></>]} /></h1>
        <p className="lead">
          Watch a recording grow while the app runs: every request appears the moment GhostBug writes it down. When
          something crashes, an alert links straight to its investigation.
        </p>
      </section>

      <div className="live-top">
        <div className="glass live-source">
          <label className="mono small muted" htmlFor="live-file">WATCHING</label>
          <div className="row">
            <select id="live-file" className="field live-select" value={file} onChange={(e) => setFile(e.target.value)}>
              {files.map((f) => <option key={f} value={f}>{f}</option>)}
            </select>
            <span className={`live-state live-state-${status}`}>
              <span className="live-dot" aria-hidden="true" /> {status === "live" ? "Connected" : status === "connecting" ? "Connecting…" : "Reconnecting…"}
            </span>
            <button className="btn btn-pill" onClick={() => { model.current = newModel(); setView(snapshot(model.current)); }}>Clear</button>
          </div>
          <p className="muted small">
            Only new events are shown. To watch your own run of a demo app: <code>uvicorn examples.shop_app:app</code> writes <code>shop.jsonl</code>, <code>uvicorn examples.ticket_app:app</code> writes <code>tickets.jsonl</code>.
          </p>
        </div>
        {hasLab && <DemoTraffic watching={file} onWatch={setFile} refresh={refresh} />}
      </div>

      {view.crashes.length > 0 && (
        <div className="live-alerts">
          {view.crashes.slice(0, 3).map((c) => (
            <div key={c.id} className="live-alert">
              <span className="live-dot live-dot-bad" aria-hidden="true" />
              <span className="status status-server">✕ {c.type}</span>
              <span className="mono small">{c.name}</span>
              {c.message && <span className="muted small live-msg">“{c.message}”</span>}
              <span className="muted small mono">session {c.session + 1} · {new Date(c.t * 1000).toLocaleTimeString()}</span>
              {info?.can_analyze && (
                <Link className="btn btn-pill btn-pill-hot" to={sessionPath(file, c.session, true)} onClick={() => refresh()}>▶ Investigate now</Link>
              )}
            </div>
          ))}
        </div>
      )}

      <div className="stats live-stats">
        <Tile value={view.total} label="Requests seen" />
        <Tile value={recent.toFixed(1)} label="Requests per second (last 5 s)" tone="hot" />
        <Tile value={view.client} label="Refused (4xx)" mark={view.client ? "!" : null} tone={view.client ? "warn" : null} />
        <Tile value={view.errors} label="Crashes (5xx)" mark={view.errors ? "✕" : "✓"} tone={view.errors ? "bad" : "good"} />
      </div>

      <div className="live-grid">
        <div className="glass live-feed-card">
          <div className="card-head"><h2 className="lab-h">Requests as they arrive</h2><span className="muted small mono">newest first · last {FEED}</span></div>
          {view.rows.length === 0 ? (
            <div className="live-empty">
              <div className="radar-mini" aria-hidden="true"><span /></div>
              <p className="muted">Waiting for requests to {file}…{hasLab ? " Start the live demo, or run the app." : " Run the app to see them."}</p>
            </div>
          ) : (
            <ol className="live-feed">
              {view.rows.map((r) => {
                const kind = r.status == null ? null : statusKind(r.status, r.error, r.status === "cancelled");
                return (
                  <li key={r.id} className={`live-row ${r.error ? "is-crash" : ""}`}>
                    <span className="mono small muted">{new Date(r.t * 1000).toLocaleTimeString()}</span>
                    <span className="method">{r.method}</span>
                    <span className="path">{r.path}</span>
                    <span className="mono small muted">{r.ms != null ? duration(r.ms) : "…"}</span>
                    {kind ? (
                      <span className={`status status-${kind}`}><span aria-hidden="true">{STATUS[kind].icon}</span> {r.status}{r.error ? ` ${r.error}` : ""}</span>
                    ) : <span className="muted small"><span className="spinner small" /></span>}
                  </li>
                );
              })}
            </ol>
          )}
        </div>

        <aside className="live-side">
          <div className="glass">
            <h2 className="lab-h">Requests per second</h2>
            <RateChart series={view.series} />
          </div>
          <div className="glass">
            <h2 className="lab-h">Who is active</h2>
            {view.users.length === 0 ? <p className="muted small">Nobody yet.</p> : (
              <div className="users">
                {view.users.map(([u, n]) => (
                  <span key={u} className={`user-chip ${view.crashUsers.has(u) ? "is-crash" : ""}`}>
                    <b>{u}</b> <span className="mono small">{n}</span>
                  </span>
                ))}
              </div>
            )}
          </div>
        </aside>
      </div>
    </main>
  );
}

/** Immutable view of the model for rendering. */
function snapshot(m) {
  const now = Date.now() / 1000;
  return {
    now,
    total: m.total,
    errors: m.errors,
    client: m.client,
    crashes: [...m.crashes],
    rows: m.order.slice().reverse().map((id) => ({ ...m.rows.get(id) })),
    users: [...m.users.entries()].sort((a, b) => b[1] - a[1]).slice(0, 14),
    crashUsers: new Set(m.order.map((id) => m.rows.get(id)).filter((r) => r?.error).map((r) => r.user)),
    series: series(m.perSecond, now),
  };
}

function series(perSecond, now) {
  const end = Math.floor(now);
  return Array.from({ length: WINDOW }, (_, i) => {
    const sec = end - WINDOW + 1 + i;
    return { sec, ...(perSecond.get(sec) ?? { n: 0, err: 0 }) };
  });
}

/** One series of bars (requests per second), crash seconds marked with ✕. Hover for the numbers. */
function RateChart({ series }) {
  const [tip, setTip] = useState(null);
  const max = Math.max(5, ...series.map((b) => b.n));
  return (
    <div className="rate" onMouseLeave={() => setTip(null)}>
      <div className="rate-y mono small muted"><span>{max}</span><span>0</span></div>
      <div className="rate-plot">
        {series.map((b) => (
          <div key={b.sec} className="rate-hit" onMouseMove={(e) => setTip({ x: e.clientX, y: e.clientY, b })}>
            {b.err > 0 && <span className="rate-crash" aria-hidden="true">✕</span>}
            <div className={`rate-bar ${b.err ? "has-crash" : ""}`} style={{ height: `${(b.n / max) * 100}%` }} />
          </div>
        ))}
      </div>
      <div className="rate-x mono small muted"><span>60 s ago</span><span>now</span></div>
      {tip && (
        <div className="tooltip" style={{ left: tip.x + 14, top: tip.y - 60 }}>
          <div className="tooltip-title">{new Date(tip.b.sec * 1000).toLocaleTimeString()}</div>
          <div>{tip.b.n} request{tip.b.n === 1 ? "" : "s"}</div>
          {tip.b.err > 0 && <div className="status status-server">✕ {tip.b.err} crash</div>}
        </div>
      )}
    </div>
  );
}

/** Start slow-paced demo traffic (a Bug Lab scenario) into the app's live file. */
function DemoTraffic({ watching, onWatch, refresh }) {
  const [presets, setPresets] = useState([]);
  const [preset, setPreset] = useState("coupon-race");
  const [noise, setNoise] = useState(60);
  const [pace, setPace] = useState(0.15);
  const [state, setState] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    api.lab.scenarios().then((d) => setPresets(d.presets), (e) => setError(e.message));
    api.lab.liveState().then(setState, () => {});
  }, []);

  // While a run is going on, poll its state once a second.
  useEffect(() => {
    if (!state?.running) return;
    const t = setInterval(() => api.lab.liveState().then((s) => {
      setState(s);
      if (!s.running) refresh();
    }, () => {}), 1000);
    return () => clearInterval(t);
  }, [state?.running, refresh]);

  async function start() {
    const p = presets.find((x) => x.id === preset);
    if (!p) return;
    setError(null);
    onWatch(target);
    try {
      await api.lab.live({ app: p.app, name: p.name, steps: p.steps, noise, seed: p.seed, slow_inventory: p.slow_inventory }, pace);
      setState(await api.lab.liveState());
    } catch (e) {
      setError(e.message);
    }
  }

  const chosen = presets.find((x) => x.id === preset);
  const steps = (chosen?.steps.length ?? 0) + noise;
  const target = chosen?.app === "tickets" ? "tickets-live.jsonl" : "live.jsonl";
  return (
    <div className="glass live-demo">
      <div className="mono small muted">LIVE DEMO TRAFFIC</div>
      <div className="row">
        <select className="field live-select" value={preset} onChange={(e) => setPreset(e.target.value)} disabled={state?.running}>
          {[["shop", "Shop"], ["tickets", "Cinema tickets"]].map(([app, label]) => (
            <optgroup key={app} label={label}>
              {presets.filter((p) => p.app === app).map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </optgroup>
          ))}
        </select>
        <button className="btn btn-primary shine" onClick={start} disabled={state?.running || !presets.length}>
          {state?.running ? <><span className="spinner" /> Running…</> : "▶ Start"}
        </button>
      </div>
      <label className="slider">
        <span>Background requests <b className="mono">{noise}</b></span>
        <input type="range" min={0} max={200} step={10} value={noise} onChange={(e) => setNoise(Number(e.target.value))} disabled={state?.running} />
      </label>
      <label className="slider">
        <span>Pause between requests <b className="mono">{Math.round(pace * 1000)} ms</b></span>
        <input type="range" min={0.05} max={0.5} step={0.05} value={pace} onChange={(e) => setPace(Number(e.target.value))} disabled={state?.running} />
      </label>
      <p className="muted small">
        About {Math.round(steps * pace)} s of traffic into <code>{target}</code>.
        {watching !== target && ` Starting switches the monitor to ${target}.`}
        {state?.last && !state.running && <> Last run: {state.last.requests} requests, {state.last.crashed ? "crashed" : "no crash"}.</>}
      </p>
      {error && <p className="notice notice-error small">{error}</p>}
    </div>
  );
}

function Tile({ value, label, tone, mark }) {
  return (
    <div className="stat">
      <div className={`stat-value ${tone ? `stat-${tone}` : ""}`}>
        <span>{value}</span>
        {mark && <span className="stat-mark" aria-hidden="true">{mark}</span>}
      </div>
      <div className="stat-label">{label}</div>
    </div>
  );
}
