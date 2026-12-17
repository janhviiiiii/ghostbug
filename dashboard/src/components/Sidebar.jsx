import { count, when } from "../format.js";

export default function Sidebar({ recordings, selected, onSelect, dir }) {
  return (
    <nav className="sidebar" aria-label="Recordings">
      <div className="sidebar-title">Recordings</div>
      {!recordings && <div className="muted pad">Loading…</div>}
      {recordings?.map((rec) => (
        <section key={rec.file} className="rec">
          <div className="rec-file" title={`${dir}/${rec.file}`}>{rec.file}</div>
          {[...rec.sessions].reverse().map((s) => {
            const active = selected?.file === rec.file && selected?.index === s.index;
            return (
              <button
                key={s.index}
                className={`session ${active ? "session-active" : ""}`}
                onClick={() => onSelect({ file: rec.file, index: s.index })}
                aria-current={active ? "true" : undefined}
              >
                <div className="session-top">
                  <span>Session {s.index + 1}</span>
                  {s.failure ? (
                    <span className="status status-server">
                      <span aria-hidden="true">✕</span> {s.failure.exception_type || `HTTP ${s.failure.status}`}
                    </span>
                  ) : (
                    <span className="status status-ok"><span aria-hidden="true">✓</span> No failure</span>
                  )}
                </div>
                <div className="session-meta">
                  {count(s.requests)} requests · {count(s.events)} events
                </div>
                <div className="session-meta">{when(s.started_at)}</div>
              </button>
            );
          })}
        </section>
      ))}
    </nav>
  );
}
