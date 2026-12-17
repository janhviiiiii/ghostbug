import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api.js";
import Nav from "./components/Nav.jsx";
import Hero from "./components/Hero.jsx";
import Crash from "./components/Crash.jsx";
import Investigation from "./components/Investigation.jsx";
import Answer from "./components/Answer.jsx";
import Timeline from "./components/Timeline.jsx";
import HowItWorks from "./components/HowItWorks.jsx";
import RequestDrawer from "./components/RequestDrawer.jsx";
import Empty from "./components/Empty.jsx";
import { Marquee, usePointerEffects } from "./motion.jsx";

const TICKER = ["Capture", "Replay", "Reorder", "Shrink", "Verify", "Find the ghost"];

/** Show the newest session that crashed first; otherwise the newest session. */
function defaultSelection(recordings) {
  for (const rec of recordings) {
    const failed = [...rec.sessions].reverse().find((s) => s.failure);
    if (failed) return `${rec.file}#${failed.index}`;
  }
  const first = recordings[0];
  return first?.sessions.length ? `${first.file}#${first.sessions.length - 1}` : null;
}

export default function App() {
  const [info, setInfo] = useState(null);
  const [recordings, setRecordings] = useState(null);
  const [selected, setSelected] = useState(null);
  const [error, setError] = useState(null);

  const refresh = useCallback(async () => {
    try {
      const [i, recs] = await Promise.all([api.info(), api.recordings()]);
      setInfo(i);
      setRecordings(recs);
      setError(null);
      setSelected((current) => {
        const keys = recs.flatMap((r) => r.sessions.map((s) => `${r.file}#${s.index}`));
        return keys.includes(current) ? current : defaultSelection(recs);
      });
    } catch (e) {
      setError(e.message);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  usePointerEffects();

  return (
    <>
      <div className="backdrop" aria-hidden="true" />
      <div className="scanlines" aria-hidden="true" />
      <Nav recordings={recordings} selected={selected} onSelect={setSelected} onRefresh={refresh} info={info} />
      {error && (
        <div className="wrap">
          <div className="notice notice-error">Could not reach the GhostBug server: {error}. Is <code>ghostbug dashboard</code> still running?</div>
        </div>
      )}
      {!error && recordings && !selected && <Empty dir={info?.recordings_dir} />}
      {selected && <SessionPage key={selected} id={selected} info={info} />}
      <Marquee words={TICKER} reverse />
      <HowItWorks />
      <footer className="footer wrap">
        <span className="mono">GHOSTBUG</span>
        <span>Capture · Replay · Minimize</span>
        <a href="#top" className="mono">Back to top ↑</a>
      </footer>
    </>
  );
}

function SessionPage({ id, info }) {
  const hash = id.lastIndexOf("#");
  const file = id.slice(0, hash);
  const index = Number(id.slice(hash + 1));

  const [session, setSession] = useState(null);
  const [error, setError] = useState(null);
  const [analysis, setAnalysis] = useState(null);
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState(null);
  const [seconds, setSeconds] = useState(null);
  const [openRequest, setOpenRequest] = useState(null);

  useEffect(() => {
    api.session(file, index).then(setSession, (e) => setError(e.message));
  }, [file, index]);

  const investigate = useCallback(async () => {
    setRunning(true);
    setRunError(null);
    const started = performance.now();
    document.getElementById("investigation")?.scrollIntoView({ behavior: "smooth" });
    try {
      setAnalysis(await api.analyze(file, index));
      setSeconds((performance.now() - started) / 1000);
    } catch (e) {
      setRunError(e.message);
    } finally {
      setRunning(false);
    }
  }, [file, index]);

  // ?analyze=1 in the address bar starts the investigation on open (handy for demos).
  useEffect(() => {
    if (session?.failure && info?.can_analyze && new URLSearchParams(location.search).has("analyze")) {
      investigate();
    }
  }, [session, info, investigate]);

  const overlaps = useMemo(() => {
    const map = new Map();
    for (const [a, b] of session?.concurrent ?? []) {
      map.set(a, [...(map.get(a) ?? []), b]);
      map.set(b, [...(map.get(b) ?? []), a]);
    }
    return map;
  }, [session]);

  if (error) return <div className="wrap"><div className="notice notice-error">{error}</div></div>;
  if (!session) return <div className="wrap loading mono">Loading session…</div>;

  const req = openRequest != null ? session.request_list[openRequest] : null;
  const ctx = { file, index, session, analysis, running, runError, seconds, info, investigate, onOpen: setOpenRequest };

  return (
    <main>
      <Hero {...ctx} />
      <Marquee words={TICKER} />
      {session.failure && <Crash {...ctx} />}
      {session.failure && <Investigation {...ctx} />}
      {session.failure && <Answer {...ctx} />}
      <Timeline session={session} overlaps={overlaps} analysis={analysis} selected={openRequest} onOpen={setOpenRequest} />
      {req && (
        <RequestDrawer
          request={req}
          overlaps={overlaps.get(req.index) ?? []}
          inMinimal={analysis?.minimal.includes(req.index)}
          onOpen={setOpenRequest}
          onClose={() => setOpenRequest(null)}
        />
      )}
    </main>
  );
}
