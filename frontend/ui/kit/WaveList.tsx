export type WaveStatus = "loaded" | "ready" | "held";
export interface Wave { id: string; name: string; status: WaveStatus; depends_on: string[]; records?: number }

/** Load waves in order. Status is a word, never colour alone; the dependency line names what the wave waits on. */
export function WaveList({ waves, statusLabel, dependsLabel, noDeps, recordsLabel, label }: { waves: Wave[]; statusLabel: Record<WaveStatus, string>; dependsLabel: (names: string) => string; noDeps: string; recordsLabel?: (n: number) => string; label: string }) {
  const name = (id: string) => waves.find((w) => w.id === id)?.name ?? id;
  return (
    <ol className="mx-waves" aria-label={label}>
      {waves.map((w, i) => (
        <li key={w.id} className="mx-wave" data-status={w.status}>
          <span className="mx-wave-n mx-num">{i + 1}</span>
          <span className="mx-wave-t">{w.name}</span>
          <span className="mx-wave-s" data-status={w.status}>{statusLabel[w.status]}</span>
          {w.records !== undefined && recordsLabel ? <span className="mx-muted mx-num">{recordsLabel(w.records)}</span> : null}
          <span className="mx-wave-d mx-muted">{w.depends_on.length ? dependsLabel(w.depends_on.map(name).join(", ")) : noDeps}</span>
        </li>
      ))}
    </ol>
  );
}
