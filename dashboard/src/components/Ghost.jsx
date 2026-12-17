import { useEffect, useRef, useState } from "react";
import { reducedMotion } from "../motion.jsx";

/** The GhostBug mark: a ghost with a bug's antennae. With `watch`, its eyes follow the cursor. */
export function Ghost({ size = 24, className = "", watch = false }) {
  const ref = useRef(null);
  const [look, setLook] = useState({ x: 0, y: 0 });

  useEffect(() => {
    if (!watch || reducedMotion()) return;
    const onMove = (e) => {
      const r = ref.current?.getBoundingClientRect();
      if (!r) return;
      const dx = e.clientX - (r.left + r.width / 2);
      const dy = e.clientY - (r.top + r.height * 0.45);
      const d = Math.hypot(dx, dy) || 1;
      const reach = Math.min(d / 120, 1) * 2.6;
      setLook({ x: (dx / d) * reach, y: (dy / d) * reach });
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    return () => window.removeEventListener("pointermove", onMove);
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
      <g style={{ transform: `translate(${look.x}px, ${look.y}px)`, transition: "transform 0.12s ease-out" }}>
        <circle cx="25.5" cy="28" r="1.8" fill="var(--accent)" />
        <circle cx="40.5" cy="28" r="1.8" fill="var(--accent)" />
      </g>
      <path d="M27 42q5 3 10 0" stroke="var(--bg)" strokeWidth="2.6" strokeLinecap="round" fill="none" />
    </svg>
  );
}
