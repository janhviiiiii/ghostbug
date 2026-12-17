/* Small animation helpers. Everything respects "reduce motion" in the OS settings. */
import { useEffect, useRef, useState } from "react";

export const reducedMotion = () =>
  typeof window !== "undefined" &&
  (window.matchMedia("(prefers-reduced-motion: reduce)").matches || document.documentElement.hasAttribute("data-still"));

/** [ref, inView]: true once the element scrolls into view (or every time, with once=false). */
export function useInView({ threshold = 0.15, rootMargin = "0px", once = true } = {}) {
  const ref = useRef(null);
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (reducedMotion()) return setInView(true); // no motion: show everything in its final state
    const io = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setInView(true);
          if (once) io.disconnect();
        } else if (!once) setInView(false);
      },
      { threshold, rootMargin }
    );
    io.observe(el);
    return () => io.disconnect();
  }, [threshold, rootMargin, once]);
  return [ref, inView];
}

/** Fades and slides its children in when they scroll into view. */
export function Reveal({ as: Tag = "div", className = "", delay = 0, children, ...rest }) {
  const [ref, inView] = useInView();
  return (
    <Tag ref={ref} className={`reveal ${inView ? "in" : ""} ${className}`} style={{ "--delay": `${delay}ms` }} {...rest}>
      {children}
    </Tag>
  );
}

/** A number that counts up from 0 when it comes into view. */
export function CountUp({ value, duration = 1400 }) {
  const [ref, inView] = useInView({ threshold: 0.4 });
  const [shown, setShown] = useState(0);
  useEffect(() => {
    if (!inView) return;
    if (reducedMotion()) return setShown(value);
    let raf;
    const start = performance.now();
    const tick = (now) => {
      const p = Math.min((now - start) / duration, 1);
      setShown(Math.round(value * (1 - Math.pow(1 - p, 3))));
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [inView, value, duration]);
  return <span ref={ref}>{shown.toLocaleString()}</span>;
}

const GLYPHS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789#%&*+<>/";

/** Text that "decodes" from random characters, left to right, when it comes into view. */
export function Scramble({ text, className = "", duration = 900 }) {
  const [ref, inView] = useInView({ threshold: 0.5 });
  const [out, setOut] = useState(text);
  useEffect(() => {
    if (!inView || reducedMotion()) return setOut(text);
    let raf;
    const start = performance.now();
    const tick = (now) => {
      const p = Math.min((now - start) / duration, 1);
      const fixed = Math.floor(text.length * p);
      setOut(
        text.slice(0, fixed) +
          text.slice(fixed).replace(/[^\s·:,./()]/g, () => GLYPHS[Math.floor(Math.random() * GLYPHS.length)])
      );
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [inView, text, duration]);
  return <span ref={ref} className={className} aria-label={text}>{out}</span>;
}

/** Each line slides up from behind a mask, one after another. */
export function Lines({ lines, className = "", start = 0 }) {
  return (
    <span className={className}>
      {lines.map((line, i) => (
        <span className="line-mask" key={i}>
          <span className="line" style={{ animationDelay: `${start + i * 110}ms` }}>{line}</span>
        </span>
      ))}
    </span>
  );
}

/** An endless band of scrolling words. */
export function Marquee({ words, reverse = false }) {
  const row = words.flatMap((w, i) => [<span key={`w${i}`}>{w}</span>, <span key={`s${i}`} className="marquee-star">✦</span>]);
  return (
    <div className={`marquee ${reverse ? "marquee-rev" : ""}`} aria-hidden="true">
      <div className="marquee-track">
        <div className="marquee-group">{row}</div>
        <div className="marquee-group">{row}</div>
      </div>
    </div>
  );
}

/**
 * Pointer effects for the whole page, from one listener:
 * - elements with class "spot" get --mx/--my (a glow that follows the cursor);
 * - elements with class "tilt" lean towards the cursor.
 */
export function usePointerEffects() {
  useEffect(() => {
    if (reducedMotion()) return;
    let tilted = null;
    const onMove = (e) => {
      const spot = e.target.closest?.(".spot");
      if (spot) {
        const r = spot.getBoundingClientRect();
        spot.style.setProperty("--mx", `${e.clientX - r.left}px`);
        spot.style.setProperty("--my", `${e.clientY - r.top}px`);
      }
      const tilt = e.target.closest?.(".tilt");
      if (tilted && tilted !== tilt) tilted.style.transform = "";
      if (tilt) {
        const r = tilt.getBoundingClientRect();
        const x = (e.clientX - r.left) / r.width - 0.5;
        const y = (e.clientY - r.top) / r.height - 0.5;
        tilt.style.transform = `perspective(700px) rotateX(${-y * 8}deg) rotateY(${x * 10}deg) translateY(-4px)`;
      }
      tilted = tilt;
    };
    const onLeave = () => {
      if (tilted) tilted.style.transform = "";
      tilted = null;
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    document.addEventListener("pointerleave", onLeave);
    return () => {
      window.removeEventListener("pointermove", onMove);
      document.removeEventListener("pointerleave", onLeave);
    };
  }, []);
}
