import { useMemo, useState } from "react";
import { offset, statusKind } from "../format.js";
import { Ghost } from "./Ghost.jsx";

const SWEEP_S = 6; // one turn of the radar, in seconds

/**
 * The session as a radar screen: every request is a blip, placed clockwise from
 * the top by when it arrived. Blips light up as the sweep passes them.
 * The crash pings red; requests that overlapped glow orange.
 */
export default function Radar({ session, onOpen }) {
  const [hover, setHover] = useState(null);
  const total = Math.max(session.duration_ms || 1, 1);
  const overlapping = useMemo(() => new Set(session.concurrent.flat()), [session]);

  const blips = useMemo(() => {
    return session.request_list.map((r) => {
      const frac = (r.start_ms ?? 0) / total;
      const angle = frac * 2 * Math.PI - Math.PI / 2;
      // The angle carries the meaning (arrival time). The distance only spreads blips out,
      // clear of the ghost in the middle, so neighbours in time do not sit on each other.
      const radius = 92 + ((r.index * 53) % 98);
      const kind = statusKind(r.status, r.exception, r.cancelled);
      return {
        r,
        x: 200 + Math.cos(angle) * radius,
        y: 200 + Math.sin(angle) * radius,
        delay: frac * SWEEP_S,
        tone: kind === "server" ? "crash" : overlapping.has(r.index) ? "overlap" : kind === "client" ? "warn" : "ok",
      };
    });
  }, [session, total, overlapping]);

  return (
    <div className="radar-wrap">
    <div className="radar" style={{ "--sweep": `${SWEEP_S}s` }}>
      <svg viewBox="0 0 400 400" className="radar-svg" role="img" aria-label={`${session.requests} requests plotted around a radar by arrival time`}>
        {[60, 110, 160, 200].map((r) => <circle key={r} cx="200" cy="200" r={r} className="radar-ring" />)}
        <path d="M200 0v400M0 200h400" className="radar-cross" />
        {blips.map((b) => (
          <g key={b.r.index}>
            {b.tone === "crash" && <circle cx={b.x} cy={b.y} r="6" className="radar-ping" />}
            <circle
              cx={b.x}
              cy={b.y}
              r={b.tone === "crash" ? 6 : b.tone === "overlap" ? 4.5 : 3}
              className={`blip blip-${b.tone}`}
              style={{ animationDelay: `${b.delay}s` }}
              onMouseEnter={() => setHover(b)}
              onMouseLeave={() => setHover(null)}
              onClick={() => onOpen(b.r.index)}
            />
          </g>
        ))}
      </svg>
      <div className="radar-sweep" aria-hidden="true" />
      <div className="radar-ghost"><Ghost size={150} watch className="float" /></div>
      {hover && (
        <div className="radar-tip" style={{ left: `${(hover.x / 400) * 100}%`, top: `${(hover.y / 400) * 100}%` }}>
          <strong>#{hover.r.index + 1}</strong> {hover.r.method} {hover.r.path}
          <span>{offset(hover.r.start_ms)} · {hover.r.cancelled ? "cancelled" : hover.r.status}{hover.r.exception ? ` · ${hover.r.exception}` : ""}</span>
        </div>
      )}
    </div>
      <div className="radar-legend mono">
        <span>↻ clockwise = time</span>
        <span><i className="blip-ok" /> request</span>
        <span><i className="blip-overlap" /> ran at the same time</span>
        <span><i className="blip-crash" /> crash</span>
      </div>
    </div>
  );
}
