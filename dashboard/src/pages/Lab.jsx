/* Bug Lab: write a scenario for one of the two demo apps, run it (recorded by GhostBug), then investigate it.
   Talks to the Lab plugin (examples/lab.py) at /api/lab. */
import { useEffect, useState } from "react";
import { api } from "../api.js";
import { Lines, Reveal } from "../motion.jsx";
import { Link, sessionPath } from "../router.jsx";
import { STATUS, statusKind } from "../format.js";

const ACTIONS = {
  add: { label: "add item", path: "add", item: true, qty: true },
  remove: { label: "remove item", path: "remove", item: true },
  coupon: { label: "apply coupon", path: "coupon", code: true },
  qty: { label: "set quantity", path: "qty", item: true, qty: true },
  checkout: { label: "check out", path: "checkout" },
  select: { label: "select seat", path: "select", seat: true },
  confirm: { label: "confirm & pay", path: "confirm" },
  cancel: { label: "cancel booking", path: "cancel" },
  receipt: { label: "open receipt", path: "receipt", method: "GET" },
};
const ITEMS = { pen: 20, notebook: 60, bag: 500 };
const SEATS = ["A1", "A2", "A3", "B1", "B2"];

const APPS = {
  shop: {
    name: "Shop", store: "data kept in memory", path: "cart", users: ["ravi", "meera", "sam"],
    actions: ["add", "remove", "coupon", "qty", "checkout"], bugs: ["coupon", "qty"], start: "coupon-race",
    who: "shopper", noise: "Other shoppers (asha, bilal, chen…) browsing at random around your steps.",
    slow: "Slow inventory", slowNote: "Removing an item waits 250 ms on inventory, so steps sent at the same time can overtake it.",
  },
  tickets: {
    name: "Cinema tickets", store: "data kept in SQLite", path: "tickets", users: ["priya", "karan", "sam"],
    actions: ["select", "confirm", "cancel", "receipt"], bugs: ["seat", "receipt"], start: "seat-race",
    who: "customer", noise: "Other customers (asha, bilal, chen…) booking seats in other rows around your steps.",
    slow: "Slow payment", slowNote: "Confirming waits 250 ms on the payment, so steps sent at the same time can overtake it.",
  },
};

const BUG_INFO = {
  coupon: {
    name: "Frozen coupon discount",
    error: "AssertionError: negative total",
    story: "The 50% discount is worked out when the coupon is applied and never updated. Remove an item afterwards and the total goes below zero.",
    buggy: 'discount = subtotal × rate  # frozen',
    fixed: 'discount = subtotal × rate  # at checkout',
  },
  qty: {
    name: "Quantity of a missing item",
    error: "KeyError",
    story: "Setting the quantity reads the old quantity first, assuming the item is in the cart. If it was removed (or never added) the lookup crashes.",
    buggy: 'old = items[item]      # KeyError',
    fixed: 'old = items.get(item)  # → 404',
  },
  seat: {
    name: "Seat booked twice",
    error: "IntegrityError: UNIQUE constraint failed",
    story: "Selecting a seat checks that it is free; confirming does not check again. If two people selected it, the second confirm breaks the database's UNIQUE rule.",
    buggy: "INSERT INTO bookings    -- UNIQUE fails",
    fixed: "SELECT … then INSERT    -- taken → 409",
  },
  receipt: {
    name: "Receipt of a cancelled booking",
    error: "TypeError: 'NoneType' object",
    story: "Cancelling deletes the booking but keeps the payment. The receipt starts from the payment and assumes the booking is still there.",
    buggy: 'booking["seat"]         # None',
    fixed: "if booking is None: …   # “cancelled”",
  },
};

const blank = (app = "shop") => ({
  user: APPS[app].users[0], action: APPS[app].actions[0], item: "bag", qty: 1, code: "SAVE50", seat: "A1", together: false,
});

export default function Lab({ info, refresh }) {
  const [app, setApp] = useState(() => (new URLSearchParams(location.search).get("app") === "tickets" ? "tickets" : "shop"));
  const [presets, setPresets] = useState([]);
  const [presetId, setPresetId] = useState(null);
  const [steps, setSteps] = useState(() => [blank(app)]);
  const [noise, setNoise] = useState(30);
  const [seed, setSeed] = useState(1);
  const [slow, setSlow] = useState(true);
  const [bugs, setBugs] = useState(null);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const [history, setHistory] = useState([]);

  const available = info && info.plugins?.includes("/api/lab");

  useEffect(() => {
    if (!available) return;
    api.lab.scenarios().then((d) => {
      setPresets(d.presets);
      load(d.presets.find((p) => p.id === APPS[app].start) ?? d.presets[0]);
    }, (e) => setError(e.message));
    api.lab.bugs().then(setBugs, () => {});
  }, [available]);

  function load(p) {
    setApp(p.app);
    setPresetId(p.id);
    setSteps(p.steps.map((s) => ({ ...blank(p.app), ...s })));
    setNoise(p.noise);
    setSeed(p.seed);
    setSlow(p.slow_inventory);
    setResult(null);
  }

  function pickApp(name) {
    const p = presets.find((x) => x.id === APPS[name].start);
    if (p) return load(p);
    setApp(name);
    setSteps([blank(name)]);
    setResult(null);
  }

  const edit = (i, patch) => { setPresetId(null); setSteps((ss) => ss.map((s, j) => (j === i ? { ...s, ...patch } : s))); };
  const move = (i, d) => { setPresetId(null); setSteps((ss) => { const c = [...ss]; [c[i], c[i + d]] = [c[i + d], c[i]]; c[0] = { ...c[0], together: false }; return c; }); };
  const drop = (i) => { setPresetId(null); setSteps((ss) => { const c = ss.filter((_, j) => j !== i); if (c[0]) c[0] = { ...c[0], together: false }; return c; }); };
  const add = () => { setPresetId(null); setSteps((ss) => [...ss, { ...blank(app), user: ss.at(-1)?.user ?? APPS[app].users[0] }]); };

  async function toggleBug(name) {
    const next = { ...bugs, [name]: !bugs[name] };
    setBugs(next);
    try { setBugs(await api.lab.setBugs(next)); } catch (e) { setError(e.message); }
  }

  async function run() {
    setRunning(true);
    setError(null);
    setResult(null);
    const preset = presets.find((p) => p.id === presetId);
    try {
      const res = await api.lab.run({ app, name: preset?.name ?? "Custom scenario", steps, noise, seed, slow_inventory: slow });
      setResult({ ...res, steps: steps.map((s) => ({ ...s })) });
      setHistory((h) => [{ ...res, name: preset?.name ?? "Custom scenario", at: new Date() }, ...h].slice(0, 8));
      refresh();
    } catch (e) {
      setError(e.message);
    } finally {
      setRunning(false);
    }
  }

  if (info && !available) {
    return (
      <main className="wrap page-head">
        <div className="eyebrow">(01) · Bug Lab is off</div>
        <h1 className="display page-title">Bug <span className="accent-word">Lab</span></h1>
        <p className="lead">The Lab is a plugin for the demo apps. Start the dashboard with it:</p>
        <pre className="code">ghostbug dashboard --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear --app-for "tickets*.jsonl" examples.ticket_app:replay_app --lab examples.lab</pre>
        <p className="muted">run-demo.bat does this for you.</p>
      </main>
    );
  }

  const A = APPS[app];
  const groups = [];
  steps.forEach((s, i) => (s.together && groups.length ? groups.at(-1).push(i) : groups.push([i])));

  return (
    <main className="wrap">
      <section className="page-head" id="top">
        <div className="eyebrow"><span className="live-dot" aria-hidden="true" />(01) · dynamic input</div>
        <h1 className="display page-title"><Lines lines={[<>Bug <span className="accent-word">Lab</span></>]} /></h1>
        <p className="lead">
          Pick a demo app and write what its users do, step by step. GhostBug records it while it runs, buried in as
          much background traffic as you like. If it crashes, <strong>investigate it</strong> and see whether
          GhostBug can dig your steps back out.
        </p>
      </section>

      <div className="preset-row app-row">
        <span className="mono muted small">APP</span>
        <div className="segmented" role="group" aria-label="Demo app">
          {Object.entries(APPS).map(([k, v]) => (
            <button key={k} className={app === k ? "on" : ""} aria-pressed={app === k} onClick={() => app !== k && pickApp(k)}>{v.name}</button>
          ))}
        </div>
        <span className="muted small">{A.store}</span>
      </div>
      <div className="preset-row">
        <span className="mono muted small">START FROM</span>
        {presets.filter((p) => p.app === app).map((p) => (
          <button key={p.id} className={`chip ${presetId === p.id ? "chip-on" : ""}`} onClick={() => load(p)} title={p.description}>
            {p.name}
          </button>
        ))}
      </div>
      {presetId && <p className="muted small preset-desc">{presets.find((p) => p.id === presetId)?.description}</p>}

      <div className="lab-grid">
        <div className="glass lab-editor">
          <div className="card-head">
            <h2 className="lab-h">Scenario <span className="muted small mono">{steps.length} step(s)</span></h2>
            <button className="btn btn-pill" onClick={add} disabled={steps.length >= 40}>＋ Add step</button>
          </div>
          <ol className="steps">
            {steps.map((s, i) => {
              const a = ACTIONS[s.action];
              return (
                <li key={i} className={`step-row ${s.together ? "is-together" : ""}`}>
                  <span className="step-n mono">{i + 1}</span>
                  <input className="field field-user" list="lab-users" value={s.user} aria-label={`Step ${i + 1} ${A.who}`}
                    onChange={(e) => edit(i, { user: e.target.value.toLowerCase().replace(/[^a-z0-9_-]/g, "").slice(0, 20) })} />
                  <select className="field" value={s.action} aria-label={`Step ${i + 1} action`} onChange={(e) => edit(i, { action: e.target.value })}>
                    {A.actions.map((k) => <option key={k} value={k}>{ACTIONS[k].label}</option>)}
                  </select>
                  {a.item ? (
                    <select className="field" value={s.item} aria-label={`Step ${i + 1} item`} onChange={(e) => edit(i, { item: e.target.value })}>
                      {Object.entries(ITEMS).map(([k, v]) => <option key={k} value={k}>{k} (₹{v})</option>)}
                    </select>
                  ) : a.seat ? (
                    <select className="field" value={s.seat} aria-label={`Step ${i + 1} seat`} onChange={(e) => edit(i, { seat: e.target.value })}>
                      {SEATS.map((k) => <option key={k} value={k}>seat {k} (₹200)</option>)}
                    </select>
                  ) : a.code ? (
                    <select className="field" value={s.code} aria-label={`Step ${i + 1} coupon`} onChange={(e) => edit(i, { code: e.target.value })}>
                      <option value="SAVE50">SAVE50 (50% off)</option>
                      <option value="BOGUS">BOGUS (invalid)</option>
                    </select>
                  ) : <span />}
                  {a.qty ? (
                    <input className="field field-qty" type="number" min={1} max={20} value={s.qty} aria-label={`Step ${i + 1} quantity`}
                      onChange={(e) => edit(i, { qty: Math.min(20, Math.max(1, Number(e.target.value) || 1)) })} />
                  ) : <span />}
                  <label className={`together ${i === 0 ? "disabled" : ""}`} title="Send this step at the same moment as the step above">
                    <input type="checkbox" checked={s.together} disabled={i === 0} onChange={(e) => edit(i, { together: e.target.checked })} />
                    <span>same time as ↑</span>
                  </label>
                  <span className="step-tools">
                    <button className="icon-btn" disabled={i === 0} onClick={() => move(i, -1)} aria-label="Move up">↑</button>
                    <button className="icon-btn" disabled={i === steps.length - 1} onClick={() => move(i, 1)} aria-label="Move down">↓</button>
                    <button className="icon-btn" disabled={steps.length === 1} onClick={() => drop(i)} aria-label="Remove step">✕</button>
                  </span>
                  <code className="step-req">{a.method ?? "POST"} /{A.path}/{s.user || "?"}/{a.path}</code>
                  {result?.statuses?.[i] != null && <StepStatus status={result.statuses[i]} />}
                </li>
              );
            })}
          </ol>
          <datalist id="lab-users">{A.users.map((u) => <option key={u} value={u} />)}</datalist>

          <h3 className="lab-sub mono">How it will be sent</h3>
          <div className="lanes">
            {groups.map((g, gi) => (
              <div key={gi} className={`lane-col ${g.length > 1 ? "lane-race" : ""}`}>
                {g.length > 1 && <span className="lane-tag mono">same time</span>}
                {g.map((i) => (
                  <div key={i} className="lane-step" style={{ "--d": `${gi * 60}ms` }}>
                    <span className="mono small">{i + 1}</span> {steps[i].user} · {ACTIONS[steps[i].action].label}
                    {ACTIONS[steps[i].action].item && <> {steps[i].item}</>}{ACTIONS[steps[i].action].seat && <> {steps[i].seat}</>}
                  </div>
                ))}
              </div>
            ))}
          </div>
        </div>

        <aside className="lab-side">
          <div className="glass">
            <h2 className="lab-h">Traffic</h2>
            <label className="slider">
              <span>Background requests <b className="mono">{noise}</b></span>
              <input type="range" min={0} max={400} step={10} value={noise} onChange={(e) => { setNoise(Number(e.target.value)); setPresetId(null); }} />
              <span className="muted small">{A.noise}</span>
            </label>
            <div className="seed-row">
              <label>Seed <input className="field field-qty" type="number" min={0} value={seed} onChange={(e) => setSeed(Math.max(0, Number(e.target.value) || 0))} /></label>
              <button className="btn btn-pill" onClick={() => setSeed(Math.floor(Math.random() * 100000))}>⚄ Random</button>
            </div>
            <Switch on={slow} onChange={setSlow} label={A.slow} note={A.slowNote} />
          </div>

          <div className="glass">
            <h2 className="lab-h">Bug switches</h2>
            <p className="muted small">Off runs the fixed code. Record with a bug on, then switch it off and investigate again: the crash no longer reproduces.</p>
            {bugs && A.bugs.map((k) => [k, BUG_INFO[k]]).map(([k, b]) => (
              <div key={k} className={`bug-card ${bugs[k] ? "bug-on" : "bug-off"}`}>
                <Switch on={bugs[k]} onChange={() => toggleBug(k)} label={b.name} note={b.story} />
                <pre className="bug-code mono">{bugs[k] ? b.buggy : b.fixed}</pre>
              </div>
            ))}
          </div>

          <button className="btn btn-primary shine wide run-btn" onClick={run} disabled={running || !steps.length}>
            {running ? <><span className="spinner" /> Running {steps.length + noise} requests…</> : <>▶ Run and record</>}
          </button>
        </aside>
      </div>

      {error && <div className="notice notice-error">{error}</div>}

      {result && (
        <Reveal className={`glass result-card ${result.crashed ? "is-crash" : "is-ok"}`}>
          <div>
            <div className={`eyebrow ${result.crashed ? "eyebrow-bad" : ""}`}>
              <span className={`live-dot ${result.crashed ? "live-dot-bad" : ""}`} aria-hidden="true" />
              Recorded as {result.file} · session {result.session + 1}
            </div>
            <h2 className="display result-title">{result.crashed ? <>It <span className="hot">crashed.</span></> : <>No <span className="accent">crash.</span></>}</h2>
            <p className="muted">
              {result.requests} requests ({result.events} events) in {result.seconds.toFixed(2)} s.{" "}
              {result.crashed
                ? `Your ${steps.length} steps are hidden among ${result.requests - steps.length} other requests. Can GhostBug find them?`
                : "Every request got an answer. Try another order, a step at the same time, or switch a bug on."}
            </p>
          </div>
          <div className="row">
            {result.crashed && info?.can_analyze && (
              <Link className="btn btn-primary shine" to={sessionPath(result.file, result.session, true)}>▶ Investigate this crash</Link>
            )}
            <Link className="btn btn-ghost" to={sessionPath(result.file, result.session)}>Open the session</Link>
          </div>
        </Reveal>
      )}

      {history.length > 0 && (
        <section className="lab-history">
          <h3 className="lab-sub mono">This visit's runs</h3>
          <table className="table">
            <thead><tr><th>Time</th><th>Scenario</th><th>Requests</th><th>Outcome</th><th /></tr></thead>
            <tbody>
              {history.map((h) => (
                <tr key={`${h.file}${h.session}`}>
                  <td className="mono small">{h.at.toLocaleTimeString()}</td>
                  <td>{h.name} <span className="muted small">· {APPS[h.app].name}</span></td>
                  <td className="mono">{h.requests}</td>
                  <td>{h.crashed ? <span className="status status-server">✕ Crashed</span> : <span className="status status-ok">✓ No crash</span>}</td>
                  <td><Link to={sessionPath(h.file, h.session)}>Session {h.session + 1} →</Link></td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </main>
  );
}

function StepStatus({ status }) {
  const kind = statusKind(status);
  return (
    <span className={`status status-${kind} step-status`}>
      <span aria-hidden="true">{STATUS[kind].icon}</span> {status}
    </span>
  );
}

export function Switch({ on, onChange, label, note }) {
  return (
    <div className="switch-row">
      <button className={`switch ${on ? "on" : ""}`} role="switch" aria-checked={on} onClick={() => onChange(!on)}>
        <span className="switch-knob" />
      </button>
      <div>
        <div className="switch-label">{label} <span className="mono small muted">{on ? "ON" : "OFF"}</span></div>
        {note && <div className="muted small">{note}</div>}
      </div>
    </div>
  );
}
