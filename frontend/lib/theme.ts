/**
 * The one theme default and the first-paint script built from it. Type-only imports, so the server root
 * layout, the client global-error page, hooks/use-theme.ts and lib/preferences.ts can all share it.
 */
import type { Theme } from "./preferences";

/** The theme a user who never chose one sees: the light Canvas (DESIGN.md, section 1). */
export const DEFAULT_THEME: Theme = "light";

/** The whole preferences document lib/preferences.ts writes. */
export const PREFS_STORAGE_KEY = "meridian:prefs";
/** The per-key mirror lib/preferences.ts writes beside the document. */
export const THEME_STORAGE_KEY = "meridian:theme";

/**
 * Sets data-theme on <html> before first paint from the same keys lib/preferences.ts reads (the document's
 * theme, then the mirror). "dark" gives dark; "system" (Follow the device) leaves data-theme unset so ui/tokens.css
 * follows prefers-color-scheme; nothing chosen, an unknown value or the pre-rename key gives the light default, except on the signed-out pages, where nothing chosen follows the device.
 */
export function themeBootScript(): string {
  const prefs = JSON.stringify(PREFS_STORAGE_KEY);
  const mirror = JSON.stringify(THEME_STORAGE_KEY);
  const fallback = JSON.stringify(DEFAULT_THEME);
  return (
    `try{var s=localStorage,t=null;try{var d=JSON.parse(s.getItem(${prefs})||"{}");if(d&&typeof d.theme==="string")t=d.theme}catch(e){}` +
    `t=t||s.getItem(${mirror});if(!t&&/^\\/(sign-in|login|sign-up|forgot-password|reset-password|accept-invite|licence-error)/.test(location.pathname))t="system";var h=document.documentElement;if(t==="system")delete h.dataset.theme;` +
    `else h.dataset.theme=t==="dark"?t:${fallback}}catch(e){}`
  );
}
