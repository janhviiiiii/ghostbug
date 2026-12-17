/* A little bug robot that walks along the bottom of the screen as you scroll.
   Its position is the reading progress; its legs move only while the page moves; it turns round
   when you scroll back up; at the bottom it catches the ghost. Click it to go back to the top.
   Everything is updated in place, once per animation frame, so scrolling never re-renders React. */
import { useRef } from "react";
import { Ghost } from "./Ghost.jsx";
import { useScrollFrame } from "../motion.jsx";

const LINES = {
  start: "Scroll down, I'll hunt the ghost →",
  end: "Caught it! Click me to go up ↑",
  up: "Back to the top!",
};

export default function ScrollBug() {
  const root = useRef(null);
  const stopTimer = useRef(0);

  useScrollFrame(({ progress, max, dy }) => {
    const el = root.current;
    if (!el) return;
    el.style.setProperty("--p", progress.toFixed(4));
    el.classList.toggle("is-short", max < 80); // nothing to scroll: stay out of the way
    if (dy !== 0) {
      el.classList.add("is-walking");
      el.classList.toggle("is-back", dy < 0);
      clearTimeout(stopTimer.current);
      stopTimer.current = setTimeout(() => el.classList.remove("is-walking"), 160);
    }
    // start · mid · end · up. CSS shows the matching speech bubble.
    const phase = progress > 0.985 ? "end" : progress < 0.02 ? (dy < 0 ? "up" : el.dataset.phase === "up" ? "up" : "start") : "mid";
    if (el.dataset.phase !== phase) el.dataset.phase = phase;
  });

  return (
    <div ref={root} className="scrollbug">
      <div className="sb-track" aria-hidden="true"><div className="sb-trail" /></div>
      <div className="sb-ghost" aria-hidden="true"><Ghost size={30} /></div>
      <div className="sb-runner">
        {Object.entries(LINES).map(([phase, line]) => (
          <div key={phase} className={`sb-bubble sb-say-${phase} mono`}>{line}</div>
        ))}
        <button
          className="sb-bot"
          onClick={() => window.scrollTo({ top: 0, behavior: "smooth" })}
          aria-label="Back to top"
          title="Back to top"
        >
          <BugBot />
        </button>
      </div>
    </div>
  );
}

/** The robot, facing right. Legs are in two sets that swing in turn (a tripod gait). */
function BugBot() {
  const near = [
    ["40,28 45,34 48,42", "a"],
    ["30,29 31,35 30,42", "b"],
    ["20,28 15,34 12,42", "a"],
  ];
  return (
    <svg className="sb-svg" width="66" height="46" viewBox="0 0 66 46">
      <g className="sb-legs sb-far">
        {near.map(([pts, set], i) => (
          <polyline key={i} className={`sb-leg sb-leg-${set === "a" ? "b" : "a"}`} points={pts} transform="translate(3 -1)" />
        ))}
      </g>
      <g className="sb-body">
        <path className="sb-antenna" d="M48 11 43 3M53 11l4-8" />
        <circle className="sb-tip" cx="43" cy="3" r="2" />
        <circle className="sb-tip" cx="57" cy="3" r="2" />
        <ellipse className="sb-shell" cx="29" cy="22" rx="19" ry="11" />
        <path className="sb-stripe" d="M14 18q15-9 30 0" />
        <path className="sb-seam" d="M29 11v22" />
        <circle className="sb-rivet" cx="21" cy="24" r="1.3" />
        <circle className="sb-rivet" cx="37" cy="24" r="1.3" />
        <circle className="sb-light" cx="11" cy="21" r="2" />
        <circle className="sb-head" cx="50" cy="19" r="8.5" />
        <rect className="sb-visor" x="50" y="15.5" width="8" height="6" rx="3" />
        <rect className="sb-eye" x="53.5" y="16.8" width="3" height="3.4" rx="1.5" />
      </g>
      <g className="sb-legs">
        {near.map(([pts, set], i) => (
          <polyline key={i} className={`sb-leg sb-leg-${set}`} points={pts} />
        ))}
      </g>
    </svg>
  );
}
