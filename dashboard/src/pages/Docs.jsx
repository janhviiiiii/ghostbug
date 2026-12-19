/* Docs: how GhostBug is built. Architecture, data flow, the algorithm, which file and which page does what. */
import { useEffect, useState } from "react";
import { Lines, Reveal } from "../motion.jsx";
import { Link } from "../router.jsx";
import { Pipeline } from "./Home.jsx";
import { API_ROUTES, CODE_MAP, GLOSSARY, PAGE_GUIDE, SAMPLE_EVENTS } from "../content.js";

const TOC = [
  ["overview", "Overview"],
  ["architecture", "Architecture"],
  ["flow", "Data flow"],
  ["algorithm", "The algorithm"],
  ["pages", "Pages"],
  ["code", "Code map"],
  ["format", "Recording format"],
  ["api", "REST API"],
  ["run", "Running it"],
  ["glossary", "Glossary"],
];

const ALGORITHM = `find_minimal(recording):                       # src/ghostbug/minimize.py
    requests = requests_from_events(session)        # pair each request with its response / exception
    crash    = the first request that raised or returned 5xx

    # 1. Replay — does the crash come back in the recorded order?
    if replay(requests) crashes the same way:       # same request, exception, message and place in the code
        failing = requests
    else:
    # 2. Reorder — try the orders the timestamps allow, the promising ones first
        hb = happens_before(requests)               # A ended before B started  ⇒  A stays before B
        clues = pair_scores(requests)               # who touched the same data as the crash?
        for order in guided_orders(hb, clues):      # in turn: nearest, best clue, random
            if replay(order) crashes: failing = order; break
        else: raise NotReproducible

    failing = failing[: index of crash + 1]         # later requests never run anyway
    prefix, pinned = failing[:-1], failing[-1]      # the crashing request is always kept

    # 3. Shrink — delta debugging (Zeller & Hildebrandt 2002)
    minimal = ddmin(prefix, test=lambda subset: replay(subset + [pinned]) crashes) + [pinned]

    # 4. Verify — how reliably does the minimal sequence crash?
    rate = reproduce(minimal, runs=20)

    # 5. Keep it — write a pytest regression test that replays exactly these requests
    return minimal, rate, regression_test_source(minimal)`;

const DDMIN = `ddmin(items, test):            # test(subset) is True when the subset still crashes
    if test([]): return []                  # the crashing request alone is enough
    n = 2
    while len(items) >= 2:
        chunks = split items into n parts
        if some chunk alone crashes:          items, n = that chunk, 2
        elif some complement crashes:         items, n = items without that chunk, max(n-1, 2)
        elif n < len(items):                  n = min(2n, len(items))     # finer pieces
        else: break                           # no single item can go: 1-minimal
    return items`;

const COMMANDS = [
  ["One click (Windows)", "run-demo.bat", "Creates the virtual environment the first time, records a demo crash, opens this dashboard with the Bug Lab."],
  ["Same, by hand", "python -m examples.demo", "Options: --no-record, --no-browser, --port 8001"],
  ["Dashboard only", "ghostbug dashboard --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear --app-for \"tickets*.jsonl\" examples.ticket_app:replay_app --lab examples.lab", "--app-for picks another app by recording name. Without an app it only browses; without --lab there is no Bug Lab or Benchmark."],
  ["Replay from the terminal", "ghostbug replay recordings/shop.jsonl --app examples.shop_app:replay_app --runs 20", "Reproduction rate in the recorded order."],
  ["Search orders", "ghostbug orders recordings/shop.jsonl --app examples.shop_app:replay_app", "--strategy random, --max-orders N, --all-orders"],
  ["Minimize + write a test", "ghostbug minimize recordings/shop.jsonl --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear --emit-test tests/test_bug.py", "The full pipeline, as the dashboard runs it."],
  ["Tests", "python -m pytest -q", "The whole suite (about a minute)."],
  ["Rebuild this page", "cd dashboard && npm install && npm run build", "Only needed after changing the React code. The built page is committed."],
];

export default function Docs() {
  const [active, setActive] = useState("overview");
  useEffect(() => {
    const io = new IntersectionObserver(
      (entries) => entries.forEach((e) => e.isIntersecting && setActive(e.target.id)),
      { rootMargin: "-20% 0px -70% 0px" }
    );
    TOC.forEach(([id]) => { const el = document.getElementById(id); if (el) io.observe(el); });
    return () => io.disconnect();
  }, []);

  return (
    <main className="wrap">
      <section className="page-head" id="top">
        <div className="eyebrow">(01) · documentation</div>
        <h1 className="display page-title"><Lines lines={[<>How it is <span className="accent-word">built</span></>]} /></h1>
        <p className="lead">Everything about GhostBug in one place: what each part does, how data moves through it, and which file and which page is responsible for what.</p>
      </section>

      <div className="docs">
        <nav className="docs-toc" aria-label="On this page">
          {TOC.map(([id, label], i) => (
            <a key={id} href={`#${id}`} className={active === id ? "on" : ""}><span className="mono">{String(i + 1).padStart(2, "0")}</span> {label}</a>
          ))}
        </nav>

        <div className="docs-body">
          <Doc id="overview" title="Overview">
            <p>
              GhostBug is a Python library plus this web dashboard. It finds the cause of crashes in web APIs that are
              hard to reproduce, especially ones that depend on the order in which concurrent requests are handled.
            </p>
            <div className="three">
              <div className="glass"><b className="accent">Record</b><p>Middleware writes every request, response and crash of a running app to a <code>.jsonl</code> file.</p></div>
              <div className="glass"><b className="accent">Analyze</b><p>Replay the file on a fresh app, search request orders, shrink to the minimal crashing sequence, verify it.</p></div>
              <div className="glass"><b className="accent">Report</b><p>Show it all in this dashboard and emit a pytest regression test.</p></div>
            </div>
          </Doc>

          <Doc id="architecture" title="Architecture">
            <div className="arch">
              <div className="arch-col">
                <div className="arch-head mono">1 · while the app runs</div>
                <div className="arch-box">Users / Bug Lab<small>HTTP requests</small></div>
                <div className="arch-arrow">↓</div>
                <div className="arch-box arch-ghost">GhostBugMiddleware<small>integrations/fastapi.py</small></div>
                <div className="arch-arrow">↓ ↑</div>
                <div className="arch-box">Your FastAPI app<small>shop_app.py · ticket_app.py</small></div>
                <div className="arch-arrow">↓ events</div>
                <div className="arch-box arch-ghost">Recorder<small>recorder.py · events.py</small></div>
              </div>
              <div className="arch-link"><span>recordings/*.jsonl</span></div>
              <div className="arch-col">
                <div className="arch-head mono">2 · when you investigate</div>
                <div className="arch-box arch-ghost">Replayer<small>replay.py · fresh app over ASGI</small></div>
                <div className="arch-arrow">↓ no crash in recorded order?</div>
                <div className="arch-box arch-ghost">Order search<small>ordering.py · happens-before</small></div>
                <div className="arch-arrow">↓ failing order</div>
                <div className="arch-box arch-ghost">ddmin + verify<small>minimize.py</small></div>
                <div className="arch-arrow">↓</div>
                <div className="arch-box arch-out">Minimal steps · reliability · pytest file</div>
              </div>
              <div className="arch-link"><span>JSON API</span></div>
              <div className="arch-col">
                <div className="arch-head mono">3 · what you see</div>
                <div className="arch-box arch-ghost">Dashboard server<small>dashboard/server.py · FastAPI</small></div>
                <div className="arch-arrow">↓ ↑ /api/…</div>
                <div className="arch-box">React pages<small>dashboard/src · Vite build</small></div>
                <div className="arch-arrow">+ plugin</div>
                <div className="arch-box">Bug Lab router<small>examples/lab.py · /api/lab</small></div>
                <div className="arch-arrow">↓ also usable without the web page</div>
                <div className="arch-box">ghostbug CLI<small>cli.py</small></div>
              </div>
            </div>
            <p className="muted small">Highlighted boxes are GhostBug itself; the rest is the demo or the user's own app.</p>
          </Doc>

          <Doc id="flow" title="Data flow, stage by stage">
            <Pipeline compact />
          </Doc>

          <Doc id="algorithm" title="The algorithm">
            <p>The dashboard's “Start the investigation” button and <code>ghostbug minimize</code> both run <code>find_minimal</code>:</p>
            <pre className="code">{ALGORITHM}</pre>
            <p>Delta debugging, the shrinking step:</p>
            <pre className="code">{DDMIN}</pre>
            <div className="three">
              <div className="glass"><b className="accent">Why a fresh app each replay</b><p>Every replay starts from the same empty state (the reset hook clears the shop's carts; the cinema gets a new in-memory database), so results don't leak between attempts.</p></div>
              <div className="glass"><b className="accent">Why guided orders</b><p>If two requests used different data, their order does not matter. So pairs that share data with the crash are swapped first. Clues can be wrong, so every third try comes from the plain nearest-first search, and no order is ever left out.</p></div>
              <div className="glass"><b className="accent">Why it's cached</b><p>ddmin often asks about the same subset twice; each answer is remembered, so the number of real replays stays small.</p></div>
            </div>
          </Doc>

          <Doc id="pages" title="Which page does what">
            <div className="doc-pages">
              {PAGE_GUIDE.map((p) => (
                <div key={p.name} className="glass">
                  <div className="row"><b className="display doc-page-name">{p.name}</b>{p.to && <Link className="small" to={p.to}>open →</Link>}</div>
                  <p className="muted">{p.does}</p>
                  <ul>{p.parts.map((x) => <li key={x}>{x}</li>)}</ul>
                </div>
              ))}
            </div>
          </Doc>

          <Doc id="code" title="Code map">
            <table className="table">
              <thead><tr><th>Part</th><th>File</th><th>What it does</th></tr></thead>
              <tbody>
                {CODE_MAP.map(([part, file, what]) => (
                  <tr key={file}><td className="muted small">{part}</td><td><code>{file}</code></td><td>{what}</td></tr>
                ))}
              </tbody>
            </table>
          </Doc>

          <Doc id="format" title="Recording format">
            <p>
              A recording is a text file with one JSON object per line. Events of one request share a <code>trace_id</code>.
              <code>seq</code> numbers have no gaps; when they restart at 1, a new session (app start) begins.
              <code>mono_ns</code> is a high-resolution clock used for timing and overlap.
            </p>
            <pre className="code code-wrap">{SAMPLE_EVENTS}</pre>
            <table className="table">
              <thead><tr><th>kind</th><th>written when</th><th>payload</th></tr></thead>
              <tbody>
                <tr><td><code>request</code></td><td>a request arrives</td><td>method, path, query, headers, body (secrets removed), and the names of what was removed</td></tr>
                <tr><td><code>response</code></td><td>the app answers</td><td>status, duration_ms</td></tr>
                <tr><td><code>exception</code></td><td>the app raises</td><td>type, message, traceback</td></tr>
                <tr><td><code>custom</code></td><td>the app calls <code>record_event()</code></td><td>anything the app wants to note</td></tr>
              </tbody>
            </table>
          </Doc>

          <Doc id="api" title="REST API">
            <p>The dashboard page uses only these routes. Interactive docs: <a href="/api/docs" target="_blank" rel="noreferrer">/api/docs ↗</a></p>
            <table className="table">
              <thead><tr><th>Method</th><th>Route</th><th>What it does</th></tr></thead>
              <tbody>
                {API_ROUTES.map(([m, route, what]) => (
                  <tr key={m + route}><td className="method">{m}</td><td><code>{route}</code></td><td>{what}</td></tr>
                ))}
              </tbody>
            </table>
          </Doc>

          <Doc id="run" title="Running it">
            <div className="cmds">
              {COMMANDS.map(([what, cmd, note]) => (
                <div key={what} className="cmd">
                  <div className="cmd-what">{what}</div>
                  <pre className="code">{cmd}</pre>
                  <div className="muted small">{note}</div>
                </div>
              ))}
            </div>
          </Doc>

          <Doc id="glossary" title="Glossary">
            <dl className="glossary">
              {GLOSSARY.map(([term, def]) => (
                <div key={term}><dt>{term}</dt><dd>{def}</dd></div>
              ))}
            </dl>
          </Doc>
        </div>
      </div>
    </main>
  );
}

function Doc({ id, title, children }) {
  return (
    <Reveal as="section" id={id} className="doc-section">
      <h2 className="doc-title"><span className="display">{title}</span></h2>
      {children}
    </Reveal>
  );
}
