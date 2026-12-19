import { useEffect } from "react";
import { STATUS, duration, offset, statusKind } from "../format.js";

function pretty(body) {
  if (!body) return "";
  try {
    return JSON.stringify(JSON.parse(body), null, 2);
  } catch {
    return body;
  }
}

export default function RequestDrawer({ request: r, overlaps, inMinimal, onOpen, onClose }) {
  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const kind = statusKind(r.status, r.problem, r.cancelled);

  return (
    <aside className="drawer" aria-label={`Request ${r.index + 1}`}>
      <div className="drawer-head">
        <div>
          <div className="muted small">Request #{r.index + 1} · seq {r.seq}</div>
          <h2><span className="method">{r.method}</span> {r.path}{r.query ? `?${r.query}` : ""}</h2>
        </div>
        <button className="btn btn-ghost" onClick={onClose} aria-label="Close">✕</button>
      </div>

      <dl className="facts">
        <dt>Status</dt>
        <dd>
          <span className={`status status-${kind}`}>
            <span aria-hidden="true">{STATUS[kind].icon}</span> {r.status ?? "–"} {r.cancelled ? "Cancelled" : r.failed_check ? "Wrong answer" : STATUS[kind].label}
          </span>
          {r.problem && <> · <code>{r.problem}</code></>}
          {r.failed_check && <>: {r.failed_check.message}</>}
        </dd>
        <dt>Arrived</dt><dd>{offset(r.start_ms)}</dd>
        <dt>Took</dt><dd>{duration((r.end_ms ?? r.start_ms) - r.start_ms)}</dd>
        <dt>Trace</dt><dd><code>{r.trace_id}</code></dd>
        {inMinimal && <><dt>Minimal</dt><dd>Part of the minimal reproduction</dd></>}
        {overlaps.length > 0 && (
          <>
            <dt>Overlapped</dt>
            <dd>
              {overlaps.map((i) => (
                <button key={i} className="btn-link" onClick={() => onOpen(i)}>#{i + 1}</button>
              ))}
            </dd>
          </>
        )}
      </dl>

      <h3>Body</h3>
      {r.body ? <pre className="code">{pretty(r.body)}</pre> : <p className="muted">Empty</p>}

      <h3>Events inside this request</h3>
      {r.events.length ? (
        <ul className="events">
          {r.events.map((e, k) => (
            <li key={k}>
              <code>{e.name}</code> <span className="muted">{offset(e.t_ms)}</span>
              <pre className="code small">{JSON.stringify(e.payload, null, 2)}</pre>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">None recorded</p>
      )}

      <h3>Headers</h3>
      <table className="headers">
        <tbody>
          {Object.entries(r.headers).map(([k, v]) => (
            <tr key={k}><th>{k}</th><td>{v}</td></tr>
          ))}
        </tbody>
      </table>
      {r.redacted?.length > 0 && (
        <p className="muted small">Removed as secret before saving: {r.redacted.map((x, k) => <span key={x}>{k > 0 && ", "}<code>{x}</code></span>)}</p>
      )}
    </aside>
  );
}
