/* Home: what GhostBug is, the problem it solves, the pipeline, and which page does what. */
import { useEffect, useState } from "react";
import { Ghost } from "../components/Ghost.jsx";
import { SectionTitle } from "../components/Crash.jsx";
import HowItWorks from "../components/HowItWorks.jsx";
import { CountUp, Lines, Marquee, Reveal, Scramble, reducedMotion } from "../motion.jsx";
import { Link, latestSession, sessionPath } from "../router.jsx";
import { PAGE_GUIDE, PIPELINE } from "../content.js";

const TICKER = ["Capture", "Replay", "Reorder", "Shrink", "Verify", "Find the ghost"];

export default function Home({ recordings, info }) {
  const latest = latestSession(recordings);
  const sessions = (recordings ?? []).flatMap((r) => r.sessions);
  const totals = {
    files: recordings?.length ?? 0,
    sessions: sessions.length,
    events: sessions.reduce((n, s) => n + s.events, 0),
    crashes: sessions.filter((s) => s.failure).length,
  };
  const hasLab = info?.plugins?.includes("/api/lab");

  return (
    <main>
      <section className="hero wrap home-hero" id="top">
        <div className="hero-text">
          <div className="eyebrow"><span className="live-dot" aria-hidden="true" /><Scramble text="(01) · MCA capstone · debugging tool for web apps" /></div>
          <h1 className="display hero-title">
            <Lines lines={["Bugs that", <>vanish when</>, <>you <span className="accent-word">look.</span></>]} />
          </h1>
          <p className="lead fade-up" style={{ animationDelay: "450ms" }}>
            Some crashes only happen when two requests arrive at nearly the same moment. Run the app again and they are
            gone. <strong>GhostBug records every request, replays the recording, finds the order that crashes, and
            shrinks hundreds of requests down to the few that matter</strong>, then hands you a test.
          </p>
          <div className="hero-actions fade-up" style={{ animationDelay: "600ms" }}>
            {latest ? (
              <Link className="btn btn-primary shine" to={sessionPath(latest.file, latest.index)}>▶ Open the latest crash</Link>
            ) : (
              <Link className="btn btn-primary shine" to="/lab">▶ Make a crash in the Bug Lab</Link>
            )}
            {hasLab && latest && <Link className="btn btn-ghost" to="/lab">Try the Bug Lab</Link>}
            <Link className="btn btn-ghost" to="/docs">Read the docs</Link>
          </div>
        </div>
        <div className="hero-art fade-in home-art" style={{ animationDelay: "200ms" }} aria-hidden="true">
          <div className="orbit orbit-1"><i /></div>
          <div className="orbit orbit-2"><i /></div>
          <div className="orbit orbit-3"><i /></div>
          <Ghost size={210} className="float" watch />
        </div>
        <div className="stats">
          <Stat value={totals.files} label="Recording files" />
          <Stat value={totals.sessions} label="Sessions recorded" />
          <Stat value={totals.events} label="Events captured" tone="hot" />
          <Stat value={totals.crashes} label="Sessions with a crash" tone={totals.crashes ? "bad" : "good"} mark={totals.crashes ? "✕" : "✓"} />
        </div>
      </section>

      <Marquee words={TICKER} />

      <section className="section wrap" id="problem">
        <SectionTitle n="02" plain="The" accent="problem" />
        <div className="problem-grid">
          {[
            ["⧖", "Timing", "Two requests overlap. The server handles them in one order today and another tomorrow. Only one order crashes."],
            ["≋", "Noise", "The crash log holds hundreds of requests from other users. The two that matter are buried among them."],
            ["◌", "Vanishing", "Replay the log exactly as written and nothing breaks. Without a reproduction, nobody can fix it."],
          ].map(([icon, name, text], i) => (
            <Reveal key={name} as="article" className="glass spot tilt problem-card" delay={i * 110}>
              <div className="problem-icon" aria-hidden="true">{icon}</div>
              <h3 className="display">{name}</h3>
              <p>{text}</p>
            </Reveal>
          ))}
        </div>
        <Reveal className="callout problem-answer" delay={200}>
          GhostBug answers three questions automatically: <strong>can the crash be reproduced</strong>,{" "}
          <strong>which order of requests causes it</strong>, and <strong>what is the smallest set of requests</strong> that still crashes.
        </Reveal>
      </section>

      <section className="section wrap" id="pipeline">
        <SectionTitle n="03" plain="The" accent="pipeline" />
        <p className="lead">Data flows left to right. Click a stage to see what it does, what goes in and out, and which file does it.</p>
        <Pipeline />
      </section>

      <HowItWorks n="04" />

      <section className="section wrap" id="pages">
        <SectionTitle n="05" plain="Where to" accent="go" />
        <div className="pages-grid">
          {PAGE_GUIDE.map((p, i) => {
            const to = p.to ?? (latest ? sessionPath(latest.file, latest.index) : "/sessions");
            return (
              <Reveal key={p.name} className="glass spot tilt page-card" delay={(i % 3) * 100}>
                <div className="page-card-n mono">0{i + 1}</div>
                <h3 className="display">{p.name}</h3>
                <p>{p.does}</p>
                <ul>{p.parts.map((x) => <li key={x}>{x}</li>)}</ul>
                <Link className="btn btn-pill" to={to}>Open {p.name} →</Link>
              </Reveal>
            );
          })}
        </div>
      </section>
    </main>
  );
}

function Stat({ value, label, tone, mark }) {
  return (
    <div className="stat spot">
      <div className={`stat-value ${tone ? `stat-${tone}` : ""}`}>
        <CountUp value={value} />
        {mark && <span className="stat-mark" aria-hidden="true">{mark}</span>}
      </div>
      <div className="stat-label">{label}</div>
    </div>
  );
}

/** Seven stages on a rail. Plays through by itself until you click one. */
export function Pipeline({ compact = false }) {
  const [active, setActive] = useState(0);
  const [auto, setAuto] = useState(!reducedMotion());
  useEffect(() => {
    if (!auto) return;
    const t = setInterval(() => setActive((a) => (a + 1) % PIPELINE.length), 3800);
    return () => clearInterval(t);
  }, [auto]);
  const s = PIPELINE[active];

  return (
    <div className={`pipeline ${compact ? "pipeline-compact" : ""}`}>
      <ol className="pipe-rail" style={{ "--n": PIPELINE.length, "--at": active }}>
        <li className="pipe-line" aria-hidden="true"><div className="pipe-fill" /><div className="pipe-packet" /></li>
        {PIPELINE.map((p, i) => (
          <li key={p.id}>
            <button
              className={`pipe-node ${i === active ? "on" : ""} ${i < active ? "done" : ""}`}
              onClick={() => { setActive(i); setAuto(false); }}
              aria-pressed={i === active}
            >
              <span className="pipe-dot mono">{String(i + 1).padStart(2, "0")}</span>
              <span className="pipe-name">{p.name}</span>
              {i === active && auto && <span className="pipe-timer" />}
            </button>
          </li>
        ))}
      </ol>
      <div key={s.id} className="glass pipe-detail">
        <div>
          <div className="eyebrow">Stage {active + 1} of {PIPELINE.length} · {s.name}</div>
          <h3>{s.title}</h3>
          <p className="muted">{s.what}</p>
          <div className="row">
            <button className="btn btn-pill" onClick={() => { setActive((active + PIPELINE.length - 1) % PIPELINE.length); setAuto(false); }}>← Prev</button>
            <button className="btn btn-pill" onClick={() => { setActive((active + 1) % PIPELINE.length); setAuto(false); }}>Next →</button>
            <button className="btn btn-pill" onClick={() => setAuto(!auto)}>{auto ? "❚❚ Pause" : "▶ Play"}</button>
          </div>
        </div>
        <dl className="pipe-io">
          <dt>In</dt><dd>{s.input}</dd>
          <dt>Out</dt><dd>{s.output}</dd>
          <dt>Code</dt><dd>{s.files.map((f) => <code key={f}>{f}</code>)}</dd>
          <dt>Seen on</dt><dd>{s.page[1] ? <Link to={s.page[1]}>{s.page[0]} →</Link> : s.page[0]}</dd>
        </dl>
      </div>
    </div>
  );
}
