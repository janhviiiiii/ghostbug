/* The scan bar: GhostBug's pipeline in miniature, driven by scrolling.
   A strip of bars (one per recorded request) runs along the bottom of the screen. A scanner reticle
   moves across it with the reading progress and lights up the requests it has passed. Two orange
   bars are the overlapping pair that triggers the bug; the last, red one is the crash. At the bottom
   of the page the reticle locks onto the crash and the noise fades away, leaving only the requests
   that matter: the same answer GhostBug gives. Click the reticle to go back to the top.
   Everything is updated in place, once per animation frame: scrolling never re-renders React. */
import { useMemo, useRef } from "react";
import { useScrollFrame } from "../motion.jsx";

const BARS = 72;
const TRIGGERS = new Set([44, 45]);
const CRASH = BARS - 1;

function readout(phase, pct, n, total) {
  const req = `REQ ${n.toLocaleString().padStart(total.toLocaleString().length, "0")}/${total.toLocaleString()}`;
  switch (phase) {
    case "end": return `GHOST FOUND ✕ · ${total.toLocaleString()} REQUESTS SCANNED · CLICK ↑`;
    case "near": return `ANOMALY AHEAD · ${req}`;
    case "up": return `REWIND ◂◂ ${pct}%`;
    default: return `SCAN ${String(pct).padStart(3, "0")}% · ${req}`;
  }
}

export default function ScanBar({ recordings }) {
  const root = useRef(null);
  const text = useRef(null);
  const stopTimer = useRef(0);

  // Every request recorded so far, so the readout counts real data.
  const total = useMemo(
    () => (recordings ?? []).reduce((n, r) => n + r.sessions.reduce((m, x) => m + x.requests, 0), 0) || 200,
    [recordings]
  );
  const totalRef = useRef(total);
  totalRef.current = total;

  // A fixed, irregular "signal": bar heights from a small deterministic pattern.
  const bars = useMemo(
    () => Array.from({ length: BARS }, (_, i) => ({
      h: 5 + ((i * 7 + ((i * i) % 13)) % 11),
      kind: i === CRASH ? "crash" : TRIGGERS.has(i) ? "trigger" : "req",
    })),
    []
  );

  useScrollFrame(({ progress, max, dy }) => {
    const el = root.current;
    if (!el) return;
    el.style.setProperty("--p", progress.toFixed(4));
    el.classList.toggle("is-short", max < 80); // nothing to scroll: stay out of the way
    if (dy !== 0) {
      el.classList.add("is-scanning");
      clearTimeout(stopTimer.current);
      stopTimer.current = setTimeout(() => el.classList.remove("is-scanning"), 180);
    }
    const prev = el.dataset.phase;
    const phase = progress > 0.985 ? "end" : dy < 0 && progress < 0.97 ? "up" : progress > 0.82 ? "near" : prev === "up" && dy === 0 ? "up" : "scan";
    if (prev !== phase) el.dataset.phase = phase;
    const t = totalRef.current;
    const line = readout(phase, Math.round(progress * 100), Math.max(1, Math.round(progress * t)), t);
    if (text.current && text.current.textContent !== line) text.current.textContent = line;
  });

  const row = (lit) => (
    <div className={`scan-row ${lit ? "scan-lit" : ""}`} aria-hidden="true">
      {bars.map((b, i) => <i key={i} className={`scan-cell scan-${b.kind}`} style={{ height: b.h }} />)}
    </div>
  );

  return (
    <div ref={root} className="scan" data-phase="scan">
      <div className="scan-strip">
        {row(false)}
        {row(true)}
        <button className="scan-head" onClick={() => window.scrollTo({ top: 0, behavior: "smooth" })} aria-label="Back to top" title="Back to top">
          <span className="scan-laser" />
          <span className="scan-box"><i /><i /><i /><i /></span>
        </button>
        <span ref={text} className="scan-read mono" aria-hidden="true">SCAN 000%</span>
      </div>
    </div>
  );
}
