/* Sessions: every recording file and the sessions in it. Upload a recording, delete one, open one. */
import { useMemo, useRef, useState } from "react";
import { api } from "../api.js";
import { count, when } from "../format.js";
import { Lines, Reveal } from "../motion.jsx";
import { Link, sessionPath } from "../router.jsx";

const FILTERS = [["all", "All"], ["crashed", "✕ Crashed"], ["healthy", "✓ No crash"]];

/** Make a browser file name acceptable to the server (letters, digits, . _ -, ending .jsonl). */
function safeName(name) {
  const base = name.replace(/\.jsonl$/i, "").replace(/[^\w.-]+/g, "-").replace(/^[-.]+/, "").slice(0, 60) || "upload";
  return `${base}.jsonl`;
}

export default function Sessions({ recordings, info, refresh }) {
  const [filter, setFilter] = useState("all");
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState("newest");
  const [drag, setDrag] = useState(false);
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);
  const input = useRef(null);

  const files = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (recordings ?? [])
      .map((rec) => {
        let sessions = rec.sessions.filter((s) =>
          filter === "all" ? true : filter === "crashed" ? !!s.failure : !s.failure
        );
        if (q) {
          sessions = sessions.filter((s) =>
            [rec.file, s.failure?.request_name, s.failure?.label].some((x) => x?.toLowerCase().includes(q))
          );
        }
        sessions = [...sessions].sort((a, b) =>
          sort === "requests" ? b.requests - a.requests : (b.started_at ?? 0) - (a.started_at ?? 0)
        );
        return { ...rec, shown: sessions };
      })
      .filter((rec) => rec.shown.length > 0
        // a file nothing could be read from has no sessions to match, but must not just vanish
        || (filter === "all" && rec.sessions.length === 0 && rec.file.toLowerCase().includes(q)));
  }, [recordings, filter, query, sort]);

  const all = (recordings ?? []).flatMap((r) => r.sessions);
  const crashed = all.filter((s) => s.failure).length;
  const biggest = Math.max(1, ...all.map((s) => s.requests));

  async function upload(file) {
    if (!file) return;
    setBusy(true);
    setMessage(null);
    try {
      const text = await file.text();
      let name = safeName(file.name);
      for (let i = 2; ; i++) {
        try {
          const res = await api.upload(name, text);
          setMessage({ ok: true, text: `Uploaded ${res.file}: ${res.events} events in ${res.sessions} session(s).` });
          break;
        } catch (e) {
          if (!/already exists/.test(e.message) || i > 9) throw e;
          name = safeName(`${file.name.replace(/\.jsonl$/i, "")}-${i}`);
        }
      }
      await refresh();
    } catch (e) {
      setMessage({ ok: false, text: `Upload refused: ${e.message}` });
    } finally {
      setBusy(false);
    }
  }

  async function remove(file) {
    if (!confirm(`Delete ${file}? This removes the file from ${info?.recordings_dir ?? "the recordings folder"}.`)) return;
    try {
      await api.remove(file);
      setMessage({ ok: true, text: `Deleted ${file}.` });
      await refresh();
    } catch (e) {
      setMessage({ ok: false, text: e.message });
    }
  }

  return (
    <main className="wrap">
      <section className="page-head" id="top">
        <div className="eyebrow">(01) · recordings in {info?.recordings_dir ?? "…"}</div>
        <h1 className="display page-title"><Lines lines={[<>All <span className="accent-word">sessions</span></>]} /></h1>
        <p className="lead">
          Each <code>.jsonl</code> file is a recording; each time the app starts, a new <strong>session</strong> begins
          in it. {all.length} sessions so far, <strong>{crashed}</strong> with a crash. Open one to investigate it, or
          bring your own recording.
        </p>
      </section>

      <div className="sessions-top">
        <div
          className={`dropzone glass ${drag ? "drag" : ""} ${busy ? "busy" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => { e.preventDefault(); setDrag(false); upload(e.dataTransfer.files[0]); }}
          onClick={() => input.current?.click()}
          role="button"
          tabIndex={0}
          onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && input.current?.click()}
        >
          <input ref={input} type="file" accept=".jsonl,application/x-ndjson,text/plain" hidden onChange={(e) => { upload(e.target.files[0]); e.target.value = ""; }} />
          <div className="drop-icon" aria-hidden="true">{busy ? <span className="spinner small" /> : "⤒"}</div>
          <div>
            <strong>Upload a recording</strong>
            <div className="muted small">Drop a <code>.jsonl</code> file here or click to choose. The server checks every line is a GhostBug event.</div>
          </div>
        </div>
        <Link className="glass spot dropzone lab-cta" to="/lab">
          <div className="drop-icon hot" aria-hidden="true">⚗</div>
          <div>
            <strong>Make one in the Bug Lab</strong>
            <div className="muted small">Design a scenario for the shop or the cinema, run it, and it appears here.</div>
          </div>
        </Link>
      </div>
      {message && <div className={`notice ${message.ok ? "notice-ok" : "notice-error"}`}>{message.text}</div>}

      <div className="filters sessions-filters">
        <div className="segmented" role="group" aria-label="Filter sessions">
          {FILTERS.map(([id, label]) => (
            <button key={id} className={filter === id ? "on" : ""} onClick={() => setFilter(id)}>{label}</button>
          ))}
        </div>
        <input className="search" type="search" placeholder="Search file, endpoint or error…" value={query} onChange={(e) => setQuery(e.target.value)} />
        <div className="segmented" role="group" aria-label="Sort">
          <button className={sort === "newest" ? "on" : ""} onClick={() => setSort("newest")}>Newest</button>
          <button className={sort === "requests" ? "on" : ""} onClick={() => setSort("requests")}>Most requests</button>
        </div>
      </div>

      {recordings && files.length === 0 && (
        <div className="glass empty-card">
          <p>{all.length ? "No session matches these filters." : "No recordings yet. Run a scenario in the Bug Lab or upload a file."}</p>
        </div>
      )}

      {files.map((rec) => (
        <section key={rec.file} className="file-group">
          <header className="file-head">
            <div>
              <h2 className="mono">{rec.file}</h2>
              <span className="muted small">{rec.sessions.length} session(s) · changed {when(rec.modified)}{rec.app && <> · replayed against <code>{rec.app.split(":")[0]}</code></>}{rec.sessions.at(-1)?.app?.name && <> · recorded by {rec.sessions.at(-1).app.name} {rec.sessions.at(-1).app.version}</>}</span>
            </div>
            <div className="row">
              <button className="btn btn-pill btn-danger" onClick={() => remove(rec.file)}>✕ Delete file</button>
            </div>
          </header>
          {rec.error && <div className="notice notice-error" style={{ marginBottom: 14 }}>{rec.error}</div>}
          {rec.unreadable_lines > 0 && (
            <div className="notice notice-error" style={{ marginBottom: 14 }}>{rec.unreadable_lines} line(s) of this file could not be read and were skipped. This happens when the app is stopped in the middle of writing.</div>
          )}
          <div className="session-grid">
            {rec.shown.map((s, i) => (
              <Reveal key={s.index} delay={(i % 4) * 70} className={`glass spot tilt session-card ${s.failure ? "is-crash" : ""}`}>
                <div className="session-top">
                  <span className="mono muted small">Session {s.index + 1}</span>
                  {s.failure ? (
                    <span className="status status-server"><span aria-hidden="true">✕</span> {s.failure.label}</span>
                  ) : (
                    <span className="status status-ok"><span aria-hidden="true">✓</span> No crash</span>
                  )}
                </div>
                <div className="session-nums">
                  <div><b className="display">{count(s.requests)}</b><span>requests</span></div>
                  <div><b className="display">{count(s.events)}</b><span>events</span></div>
                </div>
                <Meter value={s.requests} max={biggest} />
                <div className="session-where mono small">{s.failure ? s.failure.request_name : s.cancelled ? `no crash · ${s.cancelled} request(s) cancelled` : "every request answered"}</div>
                {s.investigated && (
                  <div className="investigated small" title={`Investigated ${new Date(s.investigated.at * 1000).toLocaleString()}`}>
                    <span className="status status-ok">✓ Investigated</span>
                    <span className="mono">{s.investigated.from} → <b className="hot">{s.investigated.to}</b> requests</span>
                  </div>
                )}
                <div className="muted small">{when(s.started_at)}</div>
                <div className="row session-actions">
                  <Link className="btn btn-pill" to={sessionPath(rec.file, s.index)}>Open →</Link>
                  {s.failure && info?.can_analyze && !s.investigated && (
                    <Link className="btn btn-pill btn-pill-hot" to={sessionPath(rec.file, s.index, true)}>▶ Investigate</Link>
                  )}
                </div>
              </Reveal>
            ))}
          </div>
        </section>
      ))}
    </main>
  );
}

/** Size of this session relative to the biggest one. */
function Meter({ value, max }) {
  return (
    <div className="meter" title={`${value} of ${max} requests (largest session)`}>
      <div style={{ width: `${Math.max(2, (value / max) * 100)}%` }} />
    </div>
  );
}

