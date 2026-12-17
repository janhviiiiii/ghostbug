/* Small animation helpers. Everything respects "reduce motion" in the OS settings. */
import { useEffect, useRef, useState } from "react";

export const reducedMotion = () =>
  typeof window !== "undefined" &&
  (window.matchMedia("(prefers-reduced-motion: reduce)").matches || document.documentElement.hasAttribute("data-still"));

/* One IntersectionObserver per option set, shared by every element that uses it
   (a page can have a hundred Reveal/CountUp elements; one observer each would be wasteful). */
const pools = new Map();
function observe(el, options, onEntry) {
  const key = `${options.threshold}|${options.rootMargin}`;
  let pool = pools.get(key);
  if (!pool) {
    const handlers = new Map();
    const io = new IntersectionObserver((entries) => entries.forEach((e) => handlers.get(e.target)?.(e)), options);
    pool = { io, handlers };
    pools.set(key, pool);
  }
  pool.handlers.set(el, onEntry);
  pool.io.observe(el);
  return () => {
    pool.handlers.delete(el);
    pool.io.unobserve(el);
  };
}

/** [ref, inView]: true once the element scrolls into view (or every time, with once=false). */
export function useInView({ threshold = 0.15, rootMargin = "0px", once = true } = {}) {
  const ref = useRef(null);
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (reducedMotion()) return setInView(true); // no motion: show everything in its final state
    const stop = observe(el, { threshold, rootMargin }, (entry) => {
      if (entry.isIntersecting) {
        setInView(true);
        if (once) stop();
      } else if (!once) setInView(false);
    });
    return stop;
  }, [threshold, rootMargin, once]);
  return [ref, inView];
}

/* One scroll listener for the whole page, run at most once per animation frame.
   Subscribers get { y, max, progress, dy } and update the DOM directly, without re-rendering React. */
const scrollSubs = new Set();
let scrollFrame = 0;
let lastY = 0;
let resizeWatch = null;
function readScroll() {
  const max = document.documentElement.scrollHeight - window.innerHeight;
  const y = window.scrollY;
  const state = { y, max, progress: max > 0 ? Math.min(1, Math.max(0, y / max)) : 0, dy: y - lastY };
  lastY = y;
  return state;
}
function flushScroll() {
  scrollFrame = 0;
  const state = readScroll();
  scrollSubs.forEach((f) => f(state));
}
function scheduleScroll() {
  if (!scrollFrame) scrollFrame = requestAnimationFrame(flushScroll);
}

export function useScrollFrame(callback) {
  const cb = useRef(callback);
  cb.current = callback;
  useEffect(() => {
    const f = (state) => cb.current(state);
    if (!scrollSubs.size) {
      window.addEventListener("scroll", scheduleScroll, { passive: true });
      window.addEventListener("resize", scheduleScroll);
      resizeWatch = new ResizeObserver(scheduleScroll); // page height changes (new page, data loaded)
      resizeWatch.observe(document.body);
    }
    scrollSubs.add(f);
    f(readScroll());
    return () => {
      scrollSubs.delete(f);
      if (!scrollSubs.size) {
        window.removeEventListener("scroll", scheduleScroll);
        window.removeEventListener("resize", scheduleScroll);
        resizeWatch?.disconnect();
      }
    };
  }, []);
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
    let frame = 0;
    let last = null;
    // Layout reads happen once per frame at most, however fast the pointer moves.
    const apply = () => {
      frame = 0;
      const e = last;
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
    const onMove = (e) => {
      last = e;
      if (!frame) frame = requestAnimationFrame(apply);
    };
    const onLeave = () => {
      if (tilted) tilted.style.transform = "";
      tilted = null;
    };
    window.addEventListener("pointermove", onMove, { passive: true });
    document.addEventListener("pointerleave", onLeave);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("pointermove", onMove);
      document.removeEventListener("pointerleave", onLeave);
    };
  }, []);
}
