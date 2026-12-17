import { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import Sidebar from "./components/Sidebar.jsx";
import SessionView from "./components/SessionView.jsx";

/** Pick what to show first: the newest session that failed, else the newest session. */
function defaultSelection(recordings) {
  for (const rec of recordings) {
    const failed = [...rec.sessions].reverse().find((s) => s.failure);
    if (failed) return { file: rec.file, index: failed.index };
  }
  const first = recordings[0];
  return first?.sessions.length ? { file: first.file, index: first.sessions.length - 1 } : null;
}

export default function App() {
  const [info, setInfo] = useState(null);
  const [recordings, setRecordings] = useState(null);
  const [selected, setSelected] = useState(null);
  const [error, setError] = useState(null);

  const refresh = useCallback(async () => {
    try {
      const [i, recs] = await Promise.all([api.info(), api.recordings()]);
      setInfo(i);
      setRecordings(recs);
      setError(null);
      setSelected((current) => {
        const stillThere = current && recs.some(
          (r) => r.file === current.file && r.sessions.some((s) => s.index === current.index)
        );
        return stillThere ? current : defaultSelection(recs);
      });
    } catch (e) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <Logo />
          <span>GhostBug</span>
        </div>
        <span className="topbar-sub">capture · replay · minimize</span>
        <div className="topbar-right">
          {info && (
            <span className={`pill ${info.can_analyze ? "pill-on" : ""}`} title={info.app || ""}>
              {info.can_analyze ? `Replaying against ${info.app}` : "Browse only (start with --app to analyze)"}
            </span>
          )}
          <button className="btn btn-ghost" onClick={refresh}>Refresh</button>
        </div>
      </header>

      <div className="layout">
        <Sidebar recordings={recordings} selected={selected} onSelect={setSelected} dir={info?.recordings_dir} />
        <main className="main">
          {error && <div className="notice notice-error">Could not reach the GhostBug API: {error}</div>}
          {!error && recordings && recordings.length === 0 && <Empty dir={info?.recordings_dir} />}
          {selected && <SessionView key={`${selected.file}#${selected.index}`} {...selected} info={info} />}
        </main>
      </div>
    </div>
  );
}

function Empty({ dir }) {
  return (
    <div className="empty">
      <h2>No recordings yet</h2>
      <p>GhostBug looks for <code>.jsonl</code> files in <code>{dir}</code>.</p>
      <p>Start the demo shop, send it some traffic, then press Refresh:</p>
      <pre>{`uvicorn examples.shop_app:app\npython -m examples.busy_client`}</pre>
    </div>
  );
}

export function Logo({ size = 22 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <path d="M16 3C9.9 3 6 7.6 6 13.5V28l3.3-2.6L12.7 28l3.3-2.6 3.3 2.6 3.4-2.6L26 28V13.5C26 7.6 22.1 3 16 3z" fill="var(--accent)" />
      <circle cx="12" cy="14" r="2.2" fill="var(--surface-1)" />
      <circle cx="20" cy="14" r="2.2" fill="var(--surface-1)" />
    </svg>
  );
}
