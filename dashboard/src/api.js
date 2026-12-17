async function call(path, options) {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = body?.detail;
    // FastAPI validation errors arrive as a list; show the first one readably.
    const msg = Array.isArray(detail) ? `${detail[0]?.loc?.slice(1).join(" → ")}: ${detail[0]?.msg}` : detail;
    throw new Error(msg || `HTTP ${res.status}`);
  }
  return body;
}

const json = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const recording = (file) => `/api/recordings/${encodeURIComponent(file)}`;
const session = (file, n) => `${recording(file)}/sessions/${n}`;

export const api = {
  info: () => call("/api/info"),
  recordings: () => call("/api/recordings"),
  session: (file, n) => call(session(file, n)),
  analyze: (file, n) => call(`${session(file, n)}/analyze`, { method: "POST" }),
  upload: (file, text) => call(recording(file), { method: "PUT", body: text }),
  remove: (file) => call(recording(file), { method: "DELETE" }),
  lab: {
    scenarios: () => call("/api/lab/scenarios"),
    bugs: () => call("/api/lab/bugs"),
    setBugs: (bugs) => call("/api/lab/bugs", json("PUT", bugs)),
    run: (scenario) => call("/api/lab/run", json("POST", scenario)),
  },
};
