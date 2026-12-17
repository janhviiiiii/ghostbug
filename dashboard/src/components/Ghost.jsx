import { useEffect, useRef } from "react";
import { reducedMotion } from "../motion.jsx";

/** The GhostBug mark: a ghost with a bug's antennae. With `watch`, its eyes follow the cursor. */
export function Ghost({ size = 24, className = "", watch = false }) {
  const ref = useRef(null);
  const pupils = useRef(null);

  useEffect(() => {
    if (!watch || reducedMotion()) return;
    let frame = 0;
    let last = null;
    // Move the pupils straight in the DOM, once per frame: no React re-render per mouse move.
    const apply = () => {
      frame = 0;
      const r = ref.current?.getBoundingClientRect();
      if (!r || !pupils.current) return;
      const dx = last.clientX - (r.left + r.width / 2);
      const dy = last.clientY - (r.top + r.height * 0.45);
      const d = Math.hypot(dx, dy) || 1;
      const reach = Math.min(d / 120, 1) * 2.6;
      pupils.current.style.transform = `translate(${(dx / d) * reach}px, ${(dy / d) * reach}px)`;
    };
    const onMove = (e) => {
      last = e;
      if (!frame) frame = requestAnimationFrame(apply);
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("pointermove", onMove);
    };
  }, [watch]);

  return (
    <svg ref={ref} className={className} width={size} height={size} viewBox="0 0 64 64" aria-hidden="true">
      <path d="M24 9 18 2M40 9l6-7" stroke="var(--hot)" strokeWidth="3" strokeLinecap="round" fill="none" />
      <circle cx="18" cy="2" r="2" fill="var(--hot)" />
      <circle cx="46" cy="2" r="2" fill="var(--hot)" />
      <path
        d="M32 8C19.8 8 12 17.2 12 29v27l6.6-5.2L25.3 56l6.7-5.2 6.7 5.2 6.7-5.2L52 56V29C52 17.2 44.2 8 32 8z"
        fill="var(--accent)"
      />
      <circle cx="24.5" cy="29" r="5.2" fill="var(--bg)" />
      <circle cx="39.5" cy="29" r="5.2" fill="var(--bg)" />
      <g ref={pupils} style={{ transition: "transform 0.12s ease-out" }}>
        <circle cx="25.5" cy="28" r="1.8" fill="var(--accent)" />
        <circle cx="40.5" cy="28" r="1.8" fill="var(--accent)" />
      </g>
      <path d="M27 42q5 3 10 0" stroke="var(--bg)" strokeWidth="2.6" strokeLinecap="round" fill="none" />
    </svg>
  );
}
