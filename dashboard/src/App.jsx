import { Suspense, lazy, useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import Nav from "./components/Nav.jsx";
import Home from "./pages/Home.jsx";
import NotFound from "./pages/NotFound.jsx";
import ScanBar from "./components/ScanBar.jsx";
import { Link, useRoute } from "./router.jsx";
import { usePointerEffects } from "./motion.jsx";

// Home loads with the app; every other page is downloaded the first time it is opened.
const Sessions = lazy(() => import("./pages/Sessions.jsx"));
const Investigate = lazy(() => import("./pages/Investigate.jsx"));
const Lab = lazy(() => import("./pages/Lab.jsx"));
const Benchmark = lazy(() => import("./pages/Benchmark.jsx"));
const Docs = lazy(() => import("./pages/Docs.jsx"));
const Live = lazy(() => import("./pages/Live.jsx"));

/** Which page a URL shows. */
function pageFor(path, search, shared) {
  const m = path.match(/^\/sessions\/([^/]+)\/(\d+)$/);
  if (m) {
    const file = decodeURIComponent(m[1]);
    return <Investigate key={`${file}#${m[2]}`} file={file} index={Number(m[2])} autoAnalyze={new URLSearchParams(search).has("analyze")} {...shared} />;
  }
  switch (path) {
    case "/": return <Home {...shared} />;
    case "/sessions": return <Sessions {...shared} />;
    case "/lab": return <Lab {...shared} />;
    case "/live": return <Live {...shared} />;
    case "/benchmark": return <Benchmark {...shared} />;
    case "/docs": return <Docs {...shared} />;
    default: return <NotFound />;
  }
}

export default function App() {
  const { path, search } = useRoute();
  const [info, setInfo] = useState(null);
  const [recordings, setRecordings] = useState(null);
  const [error, setError] = useState(null);

  // Every page reads the same server info and recordings list; pages call refresh() after changing them.
  const refresh = useCallback(async () => {
    try {
      const [i, recs] = await Promise.all([api.info(), api.recordings()]);
      setInfo(i);
      setRecordings(recs);
      setError(null);
      return recs;
    } catch (e) {
      setError(e.message);
      return null;
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  usePointerEffects();

  const shared = { info, recordings, refresh };

  return (
    <>
      <div className="backdrop" aria-hidden="true" />
      <div className="scanlines" aria-hidden="true" />
      <Nav path={path} recordings={recordings} onRefresh={refresh} />
      {error && (
        <div className="wrap">
          <div className="notice notice-error">
            Could not reach the GhostBug server: {error}. Is <code>ghostbug dashboard</code> still running?
          </div>
        </div>
      )}
      <div key={path} className="page">
        <div className="page-scan" aria-hidden="true" />
        <Suspense fallback={<div className="wrap loading mono">Loading…</div>}>
          {pageFor(path, search, shared)}
        </Suspense>
      </div>
      <footer className="footer wrap">
        <span className="mono">GHOSTBUG · capture · replay · reorder · shrink · verify</span>
        <nav className="footer-links">
          <Link to="/sessions">Sessions</Link>
          <Link to="/lab">Bug Lab</Link>
          <Link to="/live">Live</Link>
          <Link to="/benchmark">Benchmark</Link>
          <Link to="/docs">Docs</Link>
          <a href="/api/docs" target="_blank" rel="noreferrer">API ↗</a>
        </nav>
        <button className="btn-link mono" onClick={() => window.scrollTo({ top: 0, behavior: "smooth" })}>Back to top ↑</button>
      </footer>
      <ScanBar recordings={recordings} />
    </>
  );
}
