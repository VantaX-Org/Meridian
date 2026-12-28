"use client";

import { useEffect, useRef, type ReactNode } from "react";

/** A modal sheet over a scrim. On a stacked (narrow) layout it rises from the bottom. Escape and the close button dismiss it. */
export function Sheet({ open, onClose, label, closeLabel, children }: { open: boolean; onClose: () => void; label: string; closeLabel: string; children: ReactNode }) {
  useEffect(() => {
    if (!open) return;
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", k);
    return () => document.removeEventListener("keydown", k);
  }, [open, onClose]);
  // Keyboard: focus moves into the sheet when it opens (unless a field inside took it) and goes back to the opener when it closes.
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement as HTMLElement | null;
    if (!ref.current?.contains(opener)) ref.current?.focus();
    return () => opener?.focus?.();
  }, [open]);
  if (!open) return null;
  return (
    <div className="mx-scrim" data-place="bottom" onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <aside ref={ref} tabIndex={-1} className="mx-sheet" data-place="bottom" role="dialog" aria-modal="true" aria-label={label}>
        <div className="mx-sheet-h"><button type="button" className="mx-btn" data-variant="ghost" onClick={onClose}>{closeLabel}</button></div>
        {children}
      </aside>
    </div>
  );
}
