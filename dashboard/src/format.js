export function duration(ms) {
  if (ms == null) return "–";
  if (ms === 0) return "0";
  if (ms < 1) return `${ms.toFixed(2)} ms`;
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${parseFloat((ms / 1000).toFixed(2))} s`;
}

export function offset(ms) {
  return ms == null ? "–" : `+${duration(ms)}`;
}

export function when(epochSeconds) {
  if (!epochSeconds) return "";
  return new Date(epochSeconds * 1000).toLocaleString();
}

export function count(n) {
  return n.toLocaleString();
}

/** ok / client / server: drives the status colour, icon and label together. */
export function statusKind(status, exception, cancelled) {
  if (exception || status >= 500) return "server";
  if (cancelled) return "client";
  if (status >= 400) return "client";
  return "ok";
}

export const STATUS = {
  ok: { icon: "✓", label: "OK" },
  client: { icon: "!", label: "Client error" },
  server: { icon: "✕", label: "Server error" },
};
