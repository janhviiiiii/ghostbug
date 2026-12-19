import { useMemo, useState } from "react";
import { STATUS, duration, offset, statusKind } from "../format.js";
import { SectionTitle } from "./Crash.jsx";
import { Reveal, useInView } from "../motion.jsx";

const VIEWS = [
  { id: "all", label: "All" },
  { id: "overlap", label: "Overlapping" },
  { id: "failed", label: "Errors" },
  { id: "minimal", label: "Minimal reproduction" },
];

/** Tick values for a time axis: steps of 1, 2 or 5 × 10^k, about five ticks. */
function ticks(max) {
  if (!max) return [0];
  const rough = max / 5;
  const pow = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].map((m) => m * pow).find((s) => s >= rough);
  const out = [];
  for (let t = 0; t <= max + 1e-9; t += step) out.push(t);
  return out;
}

export default function Timeline({ session, overlaps, analysis, selected, onOpen }) {
  const [view, setView] = useState("all");
  const [query, setQuery] = useState("");
  const [tip, setTip] = useState(null);
  const [listRef, listIn] = useInView({ threshold: 0.05 });

  const total = Math.max(session.duration_ms || 0, 1);
  const minimal = useMemo(() => new Set(analysis?.minimal ?? []), [analysis]);
  const triggers = useMemo(
    () => new Set((analysis?.ordering?.triggers ?? []).flatMap((t) => [t.first, t.second])),
    [analysis]
  );

  const rows = session.request_list.filter((r) => {
    if (query && !`${r.method} ${r.path} ${r.body}`.toLowerCase().includes(query.toLowerCase())) return false;
    if (view === "overlap") return overlaps.has(r.index);
    if (view === "failed") return statusKind(r.status, r.exception, r.cancelled) !== "ok";
    if (view === "minimal") return minimal.has(r.index);
    return true;
  });

  const pct = (ms) => `${(Math.max(0, ms) / total) * 100}%`;

  return (
    <section className="section wrap" id="requests">
      <SectionTitle n="05" plain="Every" accent="request" />
      <Reveal as="p" className="lead">
        Each bar is one request: where it starts is when it arrived, its length is how long the app took to answer.
        Bars that overlap ran at the same time. Click any row to see exactly what was sent.
      </Reveal>
      <div className="glass">
      <div className="card-head">
        <span className="muted mono small">Showing {rows.length} of {session.request_list.length} requests</span>
      </div>

      <div className="filters">
        <div className="segmented" role="tablist" aria-label="Show">
          {VIEWS.map((v) => (
            <button
              key={v.id}
              role="tab"
              aria-selected={view === v.id}
              disabled={v.id === "minimal" && !analysis}
              title={v.id === "minimal" && !analysis ? "Run 'Find minimal reproduction' first" : ""}
              className={view === v.id ? "on" : ""}
              onClick={() => setView(v.id)}
            >
              {v.label}
            </button>
          ))}
        </div>
        <input
          className="search"
          type="search"
          placeholder="Filter by path or body…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <div className="legend" aria-label="Legend">
          {Object.entries(STATUS).map(([kind, s]) => (
            <span key={kind} className="legend-item">
              <span className={`swatch swatch-${kind}`} /> {s.label}
            </span>
          ))}
          {analysis && <span className="legend-item"><span className="swatch swatch-minimal" /> In minimal reproduction</span>}
        </div>
      </div>

      <div ref={listRef} className={`timeline ${listIn ? "rows-in" : ""}`} role="table" aria-label="Requests over time">
        <div className="tl-row tl-header" role="row">
          <span role="columnheader">#</span>
          <span role="columnheader">Arrived</span>
          <span role="columnheader">Request</span>
          <span role="columnheader">Status</span>
          <span role="columnheader" className="tl-axis">
            {ticks(total).map((t) => (
              <span key={t} className="tick" style={{ left: pct(t) }}>{duration(t)}</span>
            ))}
          </span>
        </div>

        {rows.map((r) => {
          const kind = statusKind(r.status, r.exception, r.cancelled);
          const start = r.start_ms ?? 0;
          const end = r.end_ms ?? start;
          const classes = [
            "tl-row",
            minimal.has(r.index) && "is-minimal",
            selected === r.index && "is-selected",
            kind === "server" && "is-failed",
          ].filter(Boolean).join(" ");
          return (
            <div key={r.index} role="row" className={classes} onClick={() => onOpen(r.index)} style={{ "--d": `${Math.min(r.index, 30) * 25}ms` }}>
              <span className="tl-index" role="cell">{r.index + 1}</span>
              <span className="tl-time" role="cell">{offset(start)}</span>
              <span className="tl-req" role="cell">
                <span className="method">{r.method}</span>
                <span className="path">{r.path}</span>
                {overlaps.has(r.index) && (
                  <span className="tag tag-overlap" title={`Ran at the same time as ${overlaps.get(r.index).map((i) => `#${i + 1}`).join(", ")}`}>
                    ⇄ overlaps {overlaps.get(r.index).map((i) => `#${i + 1}`).join(", ")}
                  </span>
                )}
                {triggers.has(r.index) && <span className="tag tag-trigger">trigger</span>}
              </span>
              <span role="cell">
                <span className={`status status-${kind}`}>
                  <span aria-hidden="true">{STATUS[kind].icon}</span> {r.cancelled ? "cancelled" : r.status ?? "–"}
                </span>
              </span>
              <span className="tl-track" role="cell">
                <span
                  className={`bar bar-${kind}`}
                  style={{ left: pct(start), width: pct(end - start) }}
                  onMouseMove={(e) => setTip({ r, x: e.clientX, y: e.clientY })}
                  onMouseLeave={() => setTip(null)}
                />
              </span>
            </div>
          );
        })}
        {rows.length === 0 && <div className="muted pad">No requests match.</div>}
      </div>
      </div>

      {tip && (
        <div className="tooltip" style={{ left: tip.x + 14, top: tip.y + 14 }} role="tooltip">
          <div className="tooltip-title">#{tip.r.index + 1} {tip.r.method} {tip.r.path}</div>
          <div>Arrived {offset(tip.r.start_ms)}</div>
          <div>Took {duration((tip.r.end_ms ?? tip.r.start_ms) - tip.r.start_ms)}</div>
          <div>Status {tip.r.cancelled ? "cancelled" : tip.r.status}{tip.r.exception ? ` · ${tip.r.exception}` : ""}</div>
        </div>
      )}
    </section>
  );
}
