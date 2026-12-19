/* Investigate: one recorded session, told as a story.
   (01) Hero: what was captured   (02) The crash   (03) The investigation (replay, reorder, shrink, verify)
   (04) The answer and its regression test   (05) Every request on a timeline */
import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api.js";
import Hero from "../components/Hero.jsx";
import Crash from "../components/Crash.jsx";
import Investigation from "../components/Investigation.jsx";
import Answer from "../components/Answer.jsx";
import Timeline from "../components/Timeline.jsx";
import RequestDrawer from "../components/RequestDrawer.jsx";
import { Marquee } from "../motion.jsx";
import { Link, navigate, sessionPath } from "../router.jsx";

const TICKER = ["Capture", "Replay", "Reorder", "Shrink", "Verify", "Find the ghost"];
const SECTIONS = [
  ["top", "Overview"],
  ["crash", "The crash"],
  ["investigation", "Investigation"],
  ["answer", "Answer"],
  ["requests", "Requests"],
];

export default function Investigate({ file, index, autoAnalyze, info, recordings }) {
  const [session, setSession] = useState(null);
  const [error, setError] = useState(null);
  const [analysis, setAnalysis] = useState(null);
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState(null);
  const [seconds, setSeconds] = useState(null);
  const [openRequest, setOpenRequest] = useState(null);
  const [savedChecked, setSavedChecked] = useState(false);
  // How hard the investigation tries; see the settings panel in section (03).
  const [settings, setSettings] = useState({ verify_runs: null, max_orders: 100, runs_per_test: 1, min_hits: 1, match: "strict", strategy: "guided" });

  useEffect(() => {
    api.session(file, index).then(setSession, (e) => setError(e.message));
    // A saved investigation of this session is shown straight away.
    api.analysis(file, index).then((a) => { setAnalysis(a); setSeconds(null); }, () => {}).finally(() => setSavedChecked(true));
  }, [file, index]);

  const investigate = useCallback(async () => {
    setRunning(true);
    setRunError(null);
    const started = performance.now();
    document.getElementById("investigation")?.scrollIntoView({ behavior: "smooth" });
    try {
      const cfg = { ...settings, verify_runs: settings.verify_runs ?? info?.verify_runs ?? 20 };
      setAnalysis(await api.analyze(file, index, cfg));
      setSeconds((performance.now() - started) / 1000);
    } catch (e) {
      setRunError(e.message);
    } finally {
      setRunning(false);
    }
  }, [file, index, settings, info]);

  // ?analyze=1 starts the investigation on open (the Bug Lab links here with it).
  const [autoDone, setAutoDone] = useState(false);
  useEffect(() => {
    if (autoAnalyze && !autoDone && savedChecked && !analysis && session?.failure && info?.can_analyze) {
      setAutoDone(true);
      investigate();
    }
  }, [autoAnalyze, autoDone, savedChecked, analysis, session, info, investigate]);

  const overlaps = useMemo(() => {
    const map = new Map();
    for (const [a, b] of session?.concurrent ?? []) {
      map.set(a, [...(map.get(a) ?? []), b]);
      map.set(b, [...(map.get(b) ?? []), a]);
    }
    return map;
  }, [session]);

  if (error) {
    return (
      <section className="wrap page-head">
        <div className="eyebrow eyebrow-bad">Session not found</div>
        <h1 className="display page-title">No such <span className="accent-word">session</span></h1>
        <p className="lead">{error}</p>
        <Link className="btn btn-primary" to="/sessions">← All sessions</Link>
      </section>
    );
  }
  if (!session) return <div className="wrap loading mono">Loading session…</div>;

  const req = openRequest != null ? session.request_list[openRequest] : null;
  const ctx = { file, index, session, analysis, running, runError, seconds, info, investigate, settings, setSettings, onOpen: setOpenRequest };

  return (
    <main>
      <SubNav file={file} index={index} recordings={recordings} crashed={!!session.failure} />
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

/** Second bar under the main nav: where am I, jump to a section, switch session. */
function SubNav({ file, index, recordings, crashed }) {
  const [active, setActive] = useState("top");
  useEffect(() => {
    const io = new IntersectionObserver(
      (entries) => entries.forEach((e) => e.isIntersecting && setActive(e.target.id)),
      { rootMargin: "-45% 0px -50% 0px" }
    );
    const observe = () => SECTIONS.forEach(([id]) => { const el = document.getElementById(id); if (el) io.observe(el); });
    observe();
    const again = setTimeout(observe, 800); // sections that render after data arrives
    return () => { clearTimeout(again); io.disconnect(); };
  }, [file, index]);

  const all = (recordings ?? []).flatMap((r) => r.sessions.map((s) => ({ file: r.file, ...s })));
  const at = all.findIndex((s) => s.file === file && s.index === index);
  const prev = at > 0 ? all[at - 1] : null;
  const next = at >= 0 && at < all.length - 1 ? all[at + 1] : null;
  const sections = crashed ? SECTIONS : SECTIONS.filter(([id]) => id === "top" || id === "requests");

  return (
    <div className="subnav">
      <div className="wrap subnav-inner">
        <nav className="crumbs mono" aria-label="Breadcrumb">
          <Link to="/sessions">Sessions</Link><span>/</span>{file}<span>/</span>
          <strong>Session {index + 1}</strong>
        </nav>
        <nav className="subnav-links" aria-label="Sections">
          {sections.map(([id, label]) => (
            <a key={id} href={`#${id}`} className={active === id ? "on" : ""}>{label}</a>
          ))}
        </nav>
        <div className="row subnav-right">
          <button className="btn btn-pill" disabled={!prev} onClick={() => navigate(sessionPath(prev.file, prev.index))} title="Previous session">←</button>
          {all.length > 0 && (
            <label className="picker">
              <span className="sr-only">Recording session</span>
              <select value={`${file}#${index}`} onChange={(e) => {
                const s = all.find((x) => `${x.file}#${x.index}` === e.target.value);
                navigate(sessionPath(s.file, s.index));
              }}>
                {recordings.map((rec) => (
                  <optgroup key={rec.file} label={rec.file}>
                    {[...rec.sessions].reverse().map((s) => (
                      <option key={s.index} value={`${rec.file}#${s.index}`}>
                        Session {s.index + 1} · {s.requests} requests · {s.failure ? `✕ ${s.failure.label}` : "✓ no crash"}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </select>
            </label>
          )}
          <button className="btn btn-pill" disabled={!next} onClick={() => navigate(sessionPath(next.file, next.index))} title="Next session">→</button>
        </div>
      </div>
    </div>
  );
}
