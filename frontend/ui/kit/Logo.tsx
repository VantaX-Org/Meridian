/** The Meridian mark: a disc split by the gate line. Colours come from tokens, so it follows light and dark. */
export function Mark({ size = 32, title }: { size?: number; title?: string }) {
  return (
    <svg className="mx-mark" viewBox="0 0 32 32" width={size} height={size} role={title ? "img" : undefined} aria-label={title} aria-hidden={title ? undefined : true}>
      <path d="M19 2.325A14 14 0 1 0 19 29.675Z" fill="var(--mx-mark-ink)" />
      <path d="M21.5 3.126A14 14 0 0 1 21.5 28.874Z" fill="var(--mx-mark-blue)" />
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
