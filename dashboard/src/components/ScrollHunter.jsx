/* A tiny ghost hunter with a flashlight walks along the bottom of the screen as you scroll.
   Its position is the reading progress; it walks only while the page moves and turns round when you
   scroll up. A ghost hides at the end of the track: it starts to shiver when the light gets close
   and is caught at the bottom of the page. Click the hunter to go back to the top.
   Everything is updated in place, once per animation frame: scrolling never re-renders React. */
import { useRef } from "react";
import { Ghost } from "./Ghost.jsx";
import { useScrollFrame } from "../motion.jsx";

const LINES = {
  start: "Lights on. Scroll to find the ghost →",
  end: "Got you! Click me to go back up ↑",
  up: "Back to base!",
};

function phaseFor(progress, dy, previous) {
  if (progress > 0.985) return "end";
  if (progress > 0.82) return "near";
  if (progress < 0.02) return dy < 0 || previous === "up" ? "up" : "start";
  return "mid";
}

export default function ScrollHunter() {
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
    const phase = phaseFor(progress, dy, el.dataset.phase);
    if (el.dataset.phase !== phase) el.dataset.phase = phase; // CSS reacts to the phase
  });

  return (
    <div ref={root} className="hunt">
      <div className="hunt-track" aria-hidden="true"><div className="hunt-trail" /></div>
      <div className="hunt-ghost" aria-hidden="true">
        <span className="hunt-alert mono">!</span>
        <Ghost size={30} />
      </div>
      <div className="hunt-runner">
        {Object.entries(LINES).map(([phase, line]) => (
          <div key={phase} className={`hunt-bubble hunt-say-${phase} mono`}>{line}</div>
        ))}
        <button className="hunt-btn" onClick={() => window.scrollTo({ top: 0, behavior: "smooth" })} aria-label="Back to top" title="Back to top">
          <span className="hunt-figure">
            <span className="hunt-beam" aria-hidden="true" />
            <span className="hunt-pool" aria-hidden="true" />
            <Hunter />
          </span>
        </button>
      </div>
    </div>
  );
}

/** The hunter, facing right: helmet, backpack, flashlight held out in front. */
function Hunter() {
  return (
    <svg className="hunt-svg" width="54" height="60" viewBox="0 0 54 60" aria-hidden="true">
      <g className="hunt-leg hunt-leg-b"><path d="M25 43v12" /><ellipse cx="27" cy="56.5" rx="4" ry="2.2" /></g>
      <g className="hunt-body">
        <rect className="hunt-pack" x="6" y="24" width="10" height="17" rx="3" />
        <circle className="hunt-pack-light" cx="11" cy="29" r="1.8" />
        <path className="hunt-pack-hose" d="M11 41q2 6 10 2" />
        <rect className="hunt-torso" x="14" y="25" width="19" height="19" rx="6" />
        <rect className="hunt-stripe" x="14" y="33" width="19" height="3" />
        <circle className="hunt-head" cx="26" cy="15" r="9.5" />
        <path className="hunt-helmet" d="M16.3 14a9.7 9.7 0 0 1 19.4 0z" />
        <path className="hunt-brim" d="M33 13.6h5" />
        <circle className="hunt-lamp" cx="26" cy="7.4" r="1.6" />
        <g className="hunt-face">
          <circle cx="29" cy="17.5" r="1.3" />
          <circle cx="33.4" cy="17.5" r="1.3" />
          <path className="hunt-mouth" d="M30 21.4q2 1.2 3.6 0" />
        </g>
        <g className="hunt-arm">
          <path className="hunt-sleeve" d="M24 30q8 1 15 0" />
          <rect className="hunt-torch" x="37" y="27.5" width="11" height="5.5" rx="1.6" />
          <rect className="hunt-lens" x="47.5" y="26.5" width="3" height="7.5" rx="1" />
        </g>
      </g>
      <g className="hunt-leg hunt-leg-a"><path d="M21 43v12" /><ellipse cx="23" cy="56.5" rx="4" ry="2.2" /></g>
    </svg>
  );
}
