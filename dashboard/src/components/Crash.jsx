import { offset } from "../format.js";
import { Reveal, useInView } from "../motion.jsx";

export default function Crash({ session, analysis, onOpen }) {
  const f = session.failure;
  const r = session.request_list[f.index];
  const hidden = analysis && !analysis.recorded_order_fails;

  return (
    <section className="section wrap" id="crash">
      <SectionTitle n="02" plain="What went" accent="wrong" />
      <div className="crash-grid">
        <Reveal className="glass spot crash-card">
          <div className="eyebrow eyebrow-bad"><span className="live-dot live-dot-bad" aria-hidden="true" /> {f.check ? "The app gave a wrong answer" : "The app crashed"}</div>
          <div className="crash-endpoint mono glitch" data-text={`${r.method} ${r.path}`}>
            <span className="method">{r.method}</span> {r.path}
          </div>
          <div className="crash-code">
            returned <strong>HTTP {f.status}</strong> · {f.exception_type || (f.check ? `rejected by ${f.label}` : "server error")}
          </div>
          {f.message && <p className="crash-message mono">“{f.message}”</p>}
          {f.where && <p className="muted small">in <code>{f.where}</code></p>}
          <p className="muted">
            Request <strong>#{f.index + 1}</strong> of {session.requests}, {offset(r.start_ms)} into the session.
          </p>
          <div className="row">
            <button className="btn btn-ghost" onClick={() => onOpen(f.index)}>Open this request →</button>
          </div>
          {f.traceback && (
            <details className="trace">
              <summary>Show the Python traceback</summary>
              <pre className="code">{f.traceback}</pre>
            </details>
          )}
        </Reveal>

        <Reveal className="glass spot explain-card" delay={120}>
          <div className="eyebrow">Why bugs like this are hard</div>
          <p>
            A crash log tells you <em>where</em> the app failed, not <em>why</em>. The real cause is usually an
            earlier request that left the app in a bad state, buried among hundreds of others.
          </p>
          <p>
            Worse, when two requests arrive at almost the same moment, the server may handle them in either order.
            Replay the log exactly as written and the crash may simply not happen: the bug vanishes when you look
            for it. That is a <strong>ghost bug</strong>.
          </p>
          {hidden && (
            <p className="callout">
              This crash is one of them: replayed in the recorded order, it does <strong>not</strong> happen.
            </p>
          )}
        </Reveal>
      </div>
    </section>
  );
}

/** Big section heading: a solid word, an accent word, and a small section number. Slides in on scroll. */
export function SectionTitle({ n, plain, accent, after }) {
  const [ref, inView] = useInView({ threshold: 0.3 });
  return (
    <h2 ref={ref} className={`section-title ${inView ? "in" : ""}`}>
      {plain && <span className="line-mask"><span className="line display">{plain}</span></span>}{" "}
      <span className="line-mask"><span className="line accent-word" style={{ animationDelay: "120ms" }}>{accent}</span></span>
      {after && <>{" "}<span className="line-mask"><span className="line display" style={{ animationDelay: "220ms" }}>{after}</span></span></>}
      <sup className="mono">({n})</sup>
    </h2>
  );
}
