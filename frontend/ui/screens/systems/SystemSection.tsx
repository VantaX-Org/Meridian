"use client";

import { Component, type ReactNode } from "react";
import { t } from "@/lib/v2/i18n";
import { CardLevel, ErrorState } from "@/ui/kit";

/** Keeps a section that throws while rendering from blanking the other sections of the tab. */
class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed
      ? <ErrorState heading={t("This section could not be shown")} retryLabel={t("Try again")} onRetry={() => this.setState({ failed: false })} />
      : this.props.children;
  }
}

/** One former tab inside a merged tab: an h2 under the page h1, its cards' titles one level down, and a place an old `?tab=` link jumps to. */
export function SystemSection({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section id={`system-section-${id}`} tabIndex={-1} aria-labelledby={`system-section-${id}-h`} className="sy-section">
      <h2 id={`system-section-${id}-h`} className="sy-section-h">{title}</h2>
      <CardLevel.Provider value={3}><Boundary>{children}</Boundary></CardLevel.Provider>
    </section>
  );
}
