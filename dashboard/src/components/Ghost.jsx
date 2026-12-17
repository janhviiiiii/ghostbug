/** The GhostBug mark: a ghost with a bug's antennae. */
export function Ghost({ size = 24, className = "" }) {
  return (
    <svg className={className} width={size} height={size} viewBox="0 0 64 64" aria-hidden="true">
      <path d="M24 9 18 2M40 9l6-7" stroke="var(--accent)" strokeWidth="3" strokeLinecap="round" fill="none" />
      <path
        d="M32 8C19.8 8 12 17.2 12 29v27l6.6-5.2L25.3 56l6.7-5.2 6.7 5.2 6.7-5.2L52 56V29C52 17.2 44.2 8 32 8z"
        fill="var(--accent)"
      />
      <circle cx="24.5" cy="29" r="4.6" fill="var(--bg)" />
      <circle cx="39.5" cy="29" r="4.6" fill="var(--bg)" />
      <path d="M26 41h12" stroke="var(--bg)" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}
