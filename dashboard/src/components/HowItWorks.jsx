import { SectionTitle } from "./Crash.jsx";
import { Reveal } from "../motion.jsx";

const PARTS = [
  {
    n: "01",
    name: "Capture",
    plain: "A small piece of middleware sits in front of the app and writes down every request, every answer and every crash, in order, to a file.",
    tech: "ASGI middleware · JSON Lines · gap-free sequence numbers · secrets removed before saving",
  },
  {
    n: "02",
    name: "Replay",
    plain: "The recorded requests are sent straight into a fresh copy of the app, with no network, so a replay takes milliseconds and nothing else can interfere.",
    tech: "in-process ASGI driver · fresh app per run · reproduction rate",
  },
  {
    n: "03",
    name: "Reorder",
    plain: "Requests that overlapped in time could have been handled in either order. GhostBug tries the possible orders and finds the swap that causes the crash.",
    tech: "happens-before relation · breadth-first search over swaps · trigger pairs",
  },
  {
    n: "04",
    name: "Shrink",
    plain: "Delta debugging cuts the recording down to the smallest set of requests that still crashes, then GhostBug writes it out as a test.",
    tech: "ddmin (Zeller & Hildebrandt, 2002) · 1-minimal result · pytest output",
  },
];

export default function HowItWorks({ n = "06" }) {
  return (
    <section className="section wrap" id="how">
      <SectionTitle n={n} plain="How it" accent="works" />
      <div className="how-grid">
        {PARTS.map((p, i) => (
          <Reveal as="article" key={p.n} className="glass spot tilt how-card" delay={i * 110}>
            <div className="how-n" aria-hidden="true">{p.n}</div>
            <h3 className="display">{p.name}</h3>
            <p>{p.plain}</p>
            <p className="how-tech mono">{p.tech}</p>
          </Reveal>
        ))}
      </div>
    </section>
  );
}
