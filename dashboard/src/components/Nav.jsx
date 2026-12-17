import { useEffect, useState } from "react";
import { Ghost } from "./Ghost.jsx";
import { Link, latestSession, sessionPath } from "../router.jsx";

export const PAGES = [
  { to: "/", label: "Home", match: (p) => p === "/" },
  { to: "/sessions", label: "Sessions", match: (p) => p === "/sessions" },
  { to: null, label: "Investigate", match: (p) => p.startsWith("/sessions/") },
  { to: "/lab", label: "Bug Lab", match: (p) => p === "/lab" },
  { to: "/benchmark", label: "Benchmark", match: (p) => p === "/benchmark" },
  { to: "/docs", label: "Docs", match: (p) => p === "/docs" },
];

export default function Nav({ path, recordings, onRefresh }) {
  const [progress, setProgress] = useState(0);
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
  }, [path]);

  const refresh = async () => {
    setSpinning(true);
    await onRefresh();
    setTimeout(() => setSpinning(false), 500);
  };

  const latest = latestSession(recordings);
  const investigate = latest ? sessionPath(latest.file, latest.index) : "/sessions";

  return (
    <header className="nav">
      <Link to="/" className="nav-brand">
        <Ghost size={28} />
        <span>GHOST<span className="accent">BUG</span></span>
      </Link>
      <nav className="nav-links" aria-label="Pages">
        {PAGES.map((p) => (
          <Link key={p.label} to={p.to ?? investigate} className={p.match(path) ? "on" : ""} aria-current={p.match(path) ? "page" : undefined}>
            {p.label}
          </Link>
        ))}
      </nav>
      <div className="nav-right">
        <button className="btn btn-pill" onClick={refresh} title="Reload the list of recordings">
          <span className={spinning ? "spin-once" : ""}>↻</span> Refresh
        </button>
      </div>
      <div className="nav-progress" style={{ transform: `scaleX(${progress})` }} aria-hidden="true" />
    </header>
  );
}
