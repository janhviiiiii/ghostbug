/* Explanatory content shared by the Home and Docs pages: one place that says what each part does. */

/** The pipeline, in the order data flows through it. */
export const PIPELINE = [
  {
    id: "app",
    name: "App",
    title: "Your web app runs as usual",
    what: "Real users (or the Bug Lab) send requests to a FastAPI app. There are two demo apps: a small shop, and a cinema that books seats in an SQLite database. Two bugs are planted in each.",
    input: "HTTP requests from users",
    output: "requests passing through GhostBug's middleware",
    files: ["examples/shop_app.py", "examples/ticket_app.py"],
    page: ["Bug Lab", "/lab"],
  },
  {
    id: "capture",
    name: "Capture",
    title: "Middleware writes everything down",
    what: "GhostBugMiddleware wraps the app. For each request it records the method, path, headers, query and body (passwords, tokens and other secrets removed first), then the response status or the exception and its traceback. The app can add its own events too (cart.add, checkout.total). Every event gets a gap-free sequence number and a high-resolution timestamp.",
    input: "requests, responses, exceptions",
    output: "Event objects: seq · kind · name · trace_id · time · payload",
    files: ["src/ghostbug/integrations/fastapi.py", "src/ghostbug/recorder.py", "src/ghostbug/events.py"],
    page: ["Investigate · Overview", null],
  },
  {
    id: "record",
    name: "Recording",
    title: "One JSON line per event",
    what: "The Recorder appends each event to a .jsonl file under a lock, so the file order is the true order. Each time the app starts it begins a new session in the same file (its sequence numbers restart at 1); GhostBug splits sessions where the numbering stops increasing.",
    input: "events",
    output: "recordings/*.jsonl, split into sessions",
    files: ["src/ghostbug/recorder.py"],
    page: ["Sessions", "/sessions"],
  },
  {
    id: "replay",
    name: "Replay",
    title: "Send the requests again, in-process",
    what: "The recorded requests are fed straight into a fresh copy of the app through ASGI, with no network, one after another. GhostBug checks whether the same crash comes back: the same request failing with the same exception, the same message (ids, dates and numbers aside) from the same place in the app's code. Repeating it gives a reproduction rate.",
    input: "a session's requests and its crash",
    output: "reproduced or not · reproduction rate",
    files: ["src/ghostbug/replay.py", "src/ghostbug/failure.py"],
    page: ["Investigate · step 1", null],
  },
  {
    id: "reorder",
    name: "Reorder",
    title: "Try the orders that could have happened",
    what: "Two requests that overlapped in time could have been handled in either order. From the timestamps GhostBug builds a happens-before relation, then tries the valid orders. Pairs of requests that touched the same data are swapped first; orders close to the recording and random ones are mixed in, in case the clues are wrong. The pair whose swap makes the crash appear is the trigger.",
    input: "requests with start/end times",
    output: "a failing order · the trigger pair",
    files: ["src/ghostbug/ordering.py", "src/ghostbug/evidence.py"],
    page: ["Investigate · step 2", null],
  },
  {
    id: "shrink",
    name: "Shrink",
    title: "Delta debugging cuts the noise",
    what: "ddmin (Zeller & Hildebrandt, 2002) removes chunks of requests and keeps any smaller set that still crashes, halving the chunk size until no single request can be removed. The failing request is always kept. Results are cached so no subset is replayed twice.",
    input: "the failing order (often hundreds of requests)",
    output: "a 1-minimal sequence (often 1–5 requests)",
    files: ["src/ghostbug/minimize.py"],
    page: ["Investigate · step 3", null],
  },
  {
    id: "verify",
    name: "Verify & test",
    title: "Prove it, then keep it as a test",
    what: "The minimal sequence is replayed many times (20 by default) to measure how reliably it crashes. GhostBug then writes a pytest regression test that replays exactly those requests, so the bug can never come back unnoticed.",
    input: "the minimal sequence",
    output: "reliability (e.g. 20/20) · a pytest file",
    files: ["src/ghostbug/minimize.py"],
    page: ["Investigate · Answer", null],
  },
];

/** Every page of the dashboard and what each part of it does. */
export const PAGE_GUIDE = [
  {
    to: "/",
    name: "Home",
    does: "Explains the project: the problem, the pipeline and where to go next.",
    parts: ["Live totals of everything recorded", "The problem ghost bugs cause", "Interactive pipeline: click a stage to see its file, input and output", "How it works, in four steps"],
  },
  {
    to: "/sessions",
    name: "Sessions",
    does: "Every recording and every session in it. Upload your own .jsonl recording or delete old ones.",
    parts: ["Search and filter (crashed / healthy)", "One card per session: requests, events, crash type", "'Investigated' badge with the reduction found", "Drag-and-drop upload, checked line by line on the server", "Delete a recording file"],
  },
  {
    to: null,
    name: "Investigate",
    does: "One session told as a story: what was captured, what crashed, how GhostBug found the cause, and the answer.",
    parts: ["(01) Overview: radar of every request, counts", "(02) The crash: endpoint, error, traceback", "(03) Investigation: replay → reorder → shrink → verify, with adjustable settings", "(04) Answer: the minimal steps, a pytest test, and a downloadable report", "(05) Requests: a timeline of every request, filterable; click for details", "Investigations are saved and reload instantly"],
  },
  {
    to: "/lab",
    name: "Bug Lab",
    does: "Dynamic input: design your own scenario for the shop or the cinema, run it, then investigate the recording.",
    parts: ["Two demo apps, with presets for each", "Step editor: user, action, item or seat, 'at the same time'", "Background traffic (noise) and seed", "Bug switches: run the buggy or the fixed code"],
  },
  {
    to: "/live",
    name: "Live",
    does: "Real-time monitor: requests stream in as the app handles them; a crash raises an alert that links to its investigation.",
    parts: ["Watch any recording file (server-sent events)", "Feed of requests with status and timing", "Requests-per-second chart and active users", "Start paced demo traffic from a Bug Lab scenario"],
  },
  {
    to: "/benchmark",
    name: "Benchmark",
    does: "Evaluation: runs scenarios from two unrelated apps end to end and measures how well GhostBug does.",
    parts: ["Live results table", "Recorded vs minimal requests, per case", "Averages: reduction, time, reliability", "Export the results as CSV"],
  },
  {
    to: "/docs",
    name: "Docs",
    does: "How the project is built: architecture, data flow, which file does what, the API and the file format.",
    parts: ["Architecture diagram", "Code map", "REST API reference", "Recording format and glossary"],
  },
];

/** Which file does what. */
export const CODE_MAP = [
  ["Library", "src/ghostbug/events.py", "The Event record (seq, kind, name, trace_id, times, payload) and its JSON form."],
  ["Library", "src/ghostbug/recorder.py", "Recorder: thread-safe, gap-free sequence numbers, appends JSON lines. load_events, split_sessions, record_event."],
  ["Library", "src/ghostbug/integrations/fastapi.py", "GhostBugMiddleware: captures requests, responses and exceptions; cleans them of secrets."],
  ["Library", "src/ghostbug/config.py", "Reads ghostbug.toml, which describes apps from other projects."],
  ["Library", "src/ghostbug/process.py + worker.py", "Replays such an app in its own process, with its own Python."],
  ["Library", "src/ghostbug/rewrite.py", "Translates ids made by the server and fills in test credentials."],
  ["Library", "src/ghostbug/testing.py", "Writes the regression test, and the checks that it runs."],
  ["Library", "src/ghostbug/privacy.py", "Finds and removes secrets before anything is written."],
  ["Library", "src/ghostbug/replay.py", "Replayer: drives a fresh app in-process over ASGI; reproduction rate."],
  ["Library", "src/ghostbug/failure.py", "Decides whether two failures are the same bug; checks for wrong answers."],
  ["Dashboard", "src/ghostbug/dashboard/guard.py", "Refuses requests from other web pages; token for use from other computers."],
  ["Library", "src/ghostbug/ordering.py", "happens-before relation, guided, nearest and random order search, trigger pairs."],
  ["Library", "src/ghostbug/evidence.py", "What each request touched, and which pairs are worth swapping first."],
  ["Library", "src/ghostbug/interleave.py", "Experiment: races inside handlers, at places the app marks with checkpoint()."],
  ["Library", "src/ghostbug/minimize.py", "ddmin delta debugging, find_minimal (the whole pipeline), verification, pytest generation."],
  ["Library", "src/ghostbug/cli.py", "The ghostbug command: replay, orders, minimize, dashboard."],
  ["Dashboard", "src/ghostbug/dashboard/server.py", "FastAPI JSON API over the recordings folder; runs the pipeline with settings; saves investigations; live event stream; upload and delete; serves the web page."],
  ["Dashboard", "src/ghostbug/dashboard/report.py", "Turns a saved investigation into a Markdown or standalone HTML report."],
  ["Dashboard", "dashboard/src/", "React web page (this one). Built into src/ghostbug/dashboard/static."],
  ["Demo", "examples/shop_app.py", "The demo shop with two planted bugs and on/off switches for them."],
  ["Demo", "examples/ticket_app.py", "A cinema that books seats in SQLite, with two planted bugs. Shares nothing with the shop."],
  ["Demo", "examples/lab.py", "Bug Lab plugin: scenarios, bug switches, runs a scenario and records it."],
  ["Demo", "examples/busy_client.py · ticket_client.py", "Background traffic for each app, used to bury the bug."],
  ["Demo", "examples/demo.py · run-demo.bat", "One-command launcher: records a demo crash and opens this dashboard."],
  ["Tests", "tests/", "pytest suite covering capture, replay, ordering, minimization, dashboard, lab and the second app."],
];

export const API_ROUTES = [
  ["GET", "/api/info", "Server settings: recordings folder, whether analysis is on, plugins."],
  ["GET", "/api/recordings", "Every .jsonl file and a summary of each session."],
  ["PUT", "/api/recordings/{file}", "Upload a recording (body = .jsonl text). Every line is validated."],
  ["DELETE", "/api/recordings/{file}", "Delete a recording."],
  ["GET", "/api/recordings/{file}/sessions/{n}", "One session: requests, timings, crash, overlapping pairs."],
  ["POST", "/api/recordings/{file}/sessions/{n}/analyze", "Run the pipeline: replay, reorder, shrink, verify, test. Optional settings body; the result is saved."],
  ["GET", "/api/recordings/{file}/sessions/{n}/analysis", "The saved investigation of a session."],
  ["GET", "/api/recordings/{file}/sessions/{n}/report?fmt=html|md", "Download the investigation as an HTML or Markdown report."],
  ["GET", "/api/live/{file}", "Server-sent events: new events of a recording as they are written."],
  ["GET", "/api/lab/scenarios", "Bug Lab presets and the benchmark suite."],
  ["GET · PUT", "/api/lab/bugs", "Read or set the demo apps' bug switches."],
  ["POST", "/api/lab/run", "Run a scenario against a demo app and record it into lab.jsonl or tickets-lab.jsonl."],
  ["GET · POST", "/api/lab/live", "Start paced demo traffic into live.jsonl or tickets-live.jsonl in the background, or read its state."],
];

export const GLOSSARY = [
  ["Event", "One line of a recording: a request, response, exception or custom app event."],
  ["Session", "Everything recorded between one start of the app and the next."],
  ["Trace id", "Ties together all events caused by one request."],
  ["Ghost bug", "A crash that depends on timing, so it often disappears when you try to reproduce it."],
  ["Concurrent", "Two requests whose time spans overlap: neither finished before the other started."],
  ["Happens-before", "A finished before B started, so every valid replay order keeps A before B."],
  ["Trigger pair", "The two requests whose swap turns a passing order into a crashing one."],
  ["ddmin", "Delta debugging: repeatedly removes parts of the input while the failure persists."],
  ["1-minimal", "Removing any single remaining request makes the crash go away."],
  ["Reproduction rate", "How many of N replays crashed the same way, e.g. 20/20."],
  ["Noise", "Unrelated requests from other users recorded around the bug."],
];

export const SAMPLE_EVENTS = String.raw`{"seq": 41, "kind": "request", "name": "POST /cart/ravi/coupon", "trace_id": "9c1e04a7d2b3f611", "wall_time": 1797525540.12, "mono_ns": 284719210033100, "payload": {"method": "POST", "path": "/cart/ravi/coupon", "query": "", "headers": {"content-type": "application/json"}, "body": "{\"code\":\"SAVE50\"}", "body_encoding": "utf-8", "body_truncated": false}}
{"seq": 42, "kind": "custom", "name": "cart.coupon", "trace_id": "9c1e04a7d2b3f611", "wall_time": 1797525540.12, "mono_ns": 284719211002300, "payload": {"user": "ravi", "code": "SAVE50", "discount": 250}}
{"seq": 43, "kind": "response", "name": "POST /cart/ravi/coupon", "trace_id": "9c1e04a7d2b3f611", "wall_time": 1797525540.13, "mono_ns": 284719212409800, "payload": {"status": 200, "duration_ms": 2.377}}
{"seq": 57, "kind": "exception", "name": "POST /cart/ravi/checkout", "trace_id": "e17099e86cff4ba3", "wall_time": 1797525545.29, "mono_ns": 284723908330700, "payload": {"type": "AssertionError", "message": "negative total -240 for ravi", "traceback": "Traceback (most recent call last): …"}}`;
