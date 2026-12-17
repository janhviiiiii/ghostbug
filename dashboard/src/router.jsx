/* A tiny client-side router: real URLs (/lab, /sessions/x.jsonl/0) without a page reload.
   The dashboard server answers every non-API path with index.html, so these URLs also work
   when typed, bookmarked or refreshed. */
import { useEffect, useState } from "react";

const listeners = new Set();

const current = () => ({ path: location.pathname.replace(/\/+$/, "") || "/", search: location.search });

export function navigate(to, { replace = false } = {}) {
  history[replace ? "replaceState" : "pushState"](null, "", to);
  listeners.forEach((f) => f());
  if (!to.includes("#")) window.scrollTo({ top: 0, behavior: "instant" });
}

export function useRoute() {
  const [loc, setLoc] = useState(current);
  useEffect(() => {
    const update = () => setLoc(current());
    listeners.add(update);
    window.addEventListener("popstate", update);
    return () => {
      listeners.delete(update);
      window.removeEventListener("popstate", update);
    };
  }, []);
  return loc;
}

/** An <a> that changes page without reloading. Ctrl/Cmd-click still opens a new tab. */
export function Link({ to, onClick, children, ...rest }) {
  return (
    <a
      href={to}
      onClick={(e) => {
        onClick?.(e);
        if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        e.preventDefault();
        navigate(to);
      }}
      {...rest}
    >
      {children}
    </a>
  );
}

export const sessionPath = (file, n, analyze = false) =>
  `/sessions/${encodeURIComponent(file)}/${n}${analyze ? "?analyze=1" : ""}`;

/** The session a visitor most likely wants: the newest crash, else the newest session. */
export function latestSession(recordings) {
  for (const rec of recordings ?? []) {
    const failed = [...rec.sessions].reverse().find((s) => s.failure);
    if (failed) return { file: rec.file, index: failed.index };
  }
  const first = recordings?.[0];
  return first?.sessions.length ? { file: first.file, index: first.sessions.length - 1 } : null;
}
