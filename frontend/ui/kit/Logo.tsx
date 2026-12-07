/** The Meridian mark: a disc split by the meridian, the bar overshooting the poles. The disc follows --mx-mark-ink and the bar --mx-mark-bar (cobalt on paper, lime on the ink rail). */
export function Mark({ size = 32, title }: { size?: number; title?: string }) {
  return (
    <svg className="mx-mark" viewBox="0 0 40 40" width={size} height={size} role={title ? "img" : undefined} aria-label={title} aria-hidden={title ? undefined : true}>
      <path d="M22 6.2A14 14 0 0 1 22 33.8z" fill="var(--mx-mark-ink)" />
      <path d="M16 4.6A16 16 0 0 0 16 35.4z" fill="var(--mx-mark-ink)" />
      <rect x="17.5" y="0" width="3" height="40" fill="var(--mx-mark-bar, var(--mx-mark-blue))" />
    </svg>
  );
}

/** Mark plus wordmark. Clear space around it is a quarter of the mark width, set by the padding. */
export function Logo({ name, size = 28 }: { name: string; size?: number }) {
  return (
    <span className="mx-logo" style={{ ["--mx-logo-size" as string]: `${size}px` }}>
      <Mark size={size} />
      <span className="mx-logo-w">{name}</span>
    </span>
  );
}
