import { useEffect, useState } from "react";
import { Ghost } from "./Ghost.jsx";

const LINKS = [
  ["top", "Overview"],
  ["crash", "The crash"],
  ["investigation", "Investigation"],
  ["answer", "Answer"],
  ["requests", "Requests"],
  ["how", "How it works"],
];

export default function Nav({ recordings, selected, onSelect, onRefresh }) {
  const [progress, setProgress] = useState(0);
  const [active, setActive] = useState("top");
  const [spinning, setSpinning] = useState(false);

  // Reading progress bar.
  useEffect(() => {
    const onScroll = () => {
      const max = document.documentElement.scrollHeight - window.innerHeight;
      setProgress(max > 0 ? window.scrollY / max : 0);
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  // Highlight the section on screen.
  useEffect(() => {
    const io = new IntersectionObserver(
      (entries) => entries.forEach((e) => e.isIntersecting && setActive(e.target.id)),
      { rootMargin: "-45% 0px -50% 0px" }
    );
    const observe = () => LINKS.forEach(([id]) => { const el = document.getElementById(id); if (el) io.observe(el); });
    observe();
    const again = setTimeout(observe, 800); // sections that render after data arrives
    return () => { clearTimeout(again); io.disconnect(); };
  }, [selected]);

  const refresh = async () => {
    setSpinning(true);
    await onRefresh();
    setTimeout(() => setSpinning(false), 500);
  };

  return (
    <header className="nav">
      <a href="#top" className="nav-brand">
        <Ghost size={28} />
        <span>GHOST<span className="accent">BUG</span></span>
      </a>
      <nav className="nav-links" aria-label="Sections">
        {LINKS.map(([id, label]) => (
          <a key={id} href={`#${id}`} className={active === id ? "on" : ""}>{label}</a>
        ))}
      </nav>
      <div className="nav-right">
        {recordings?.length > 0 && (
          <label className="picker">
            <span className="sr-only">Recording session</span>
            <select value={selected ?? ""} onChange={(e) => onSelect(e.target.value)}>
              {recordings.map((rec) => (
                <optgroup key={rec.file} label={rec.file}>
                  {[...rec.sessions].reverse().map((s) => (
                    <option key={s.index} value={`${rec.file}#${s.index}`}>
                      Session {s.index + 1} · {s.requests} requests · {s.failure ? `✕ ${s.failure.exception_type || "crash"}` : "✓ no crash"}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
          </label>
        )}
        <button className="btn btn-pill" onClick={refresh} title="Look for new recordings">
          <span className={spinning ? "spin-once" : ""}>↻</span> Refresh
        </button>
      </div>
      <div className="nav-progress" style={{ transform: `scaleX(${progress})` }} aria-hidden="true" />
    </header>
  );
}
