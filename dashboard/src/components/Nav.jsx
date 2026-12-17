import { Ghost } from "./Ghost.jsx";

const LINKS = [
  ["#top", "Overview"],
  ["#crash", "The crash"],
  ["#investigation", "Investigation"],
  ["#answer", "Answer"],
  ["#requests", "Requests"],
  ["#how", "How it works"],
];

export default function Nav({ recordings, selected, onSelect, onRefresh }) {
  return (
    <header className="nav" id="top">
      <a href="#top" className="nav-brand">
        <Ghost size={26} />
        <span>GHOSTBUG</span>
      </a>
      <nav className="nav-links" aria-label="Sections">
        {LINKS.map(([href, label]) => (
          <a key={href} href={href}>{label}</a>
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
                      {rec.file} · session {s.index + 1} · {s.failure ? `✕ ${s.failure.exception_type || "crash"}` : "✓ no crash"}
                    </option>
                  ))}
                </optgroup>
              ))}
            </select>
          </label>
        )}
        <button className="btn btn-pill" onClick={onRefresh} title="Look for new recordings">↻ Refresh</button>
      </div>
    </header>
  );
}
