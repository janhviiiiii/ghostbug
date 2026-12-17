import { Ghost } from "./Ghost.jsx";

export default function Empty({ dir }) {
  return (
    <section className="hero wrap empty">
      <div className="hero-text">
        <div className="eyebrow">(01) · no recordings yet</div>
        <h1 className="display">Nothing <span className="accent-word">recorded</span> yet.</h1>
        <p className="lead">
          GhostBug looks for recordings (<code>.jsonl</code> files) in <code>{dir}</code>. The quickest way to make
          one is the demo launcher: close this window and double-click <code>run-demo.bat</code> in the project folder.
        </p>
      </div>
      <div className="hero-art" aria-hidden="true">
        <div className="hero-glow" />
        <Ghost size={200} className="float" />
      </div>
    </section>
  );
}
