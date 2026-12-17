async function call(path, options) {
  const res = await fetch(path, options);
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new Error(body?.detail || `HTTP ${res.status}`);
  return body;
}

const session = (file, n) => `/api/recordings/${encodeURIComponent(file)}/sessions/${n}`;

export const api = {
  info: () => call("/api/info"),
  recordings: () => call("/api/recordings"),
  session: (file, n) => call(session(file, n)),
  analyze: (file, n) => call(`${session(file, n)}/analyze`, { method: "POST" }),
};
