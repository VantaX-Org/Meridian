"use client";

import { useSyncExternalStore } from "react";

const Q = "(max-width: 720px)";

/** True while the layout is on a phone (the 720px breakpoint of kit.css). False without matchMedia. */
export function usePhone(): boolean {
  return useSyncExternalStore(
    (cb) => {
      if (typeof window.matchMedia !== "function") return () => {};
      const m = window.matchMedia(Q);
      m.addEventListener("change", cb);
      return () => m.removeEventListener("change", cb);
    },
    () => typeof window.matchMedia === "function" && window.matchMedia(Q).matches,
    () => false,
  );
}
