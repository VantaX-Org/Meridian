import { useSyncExternalStore } from "react";
import { currentLang, type Lang } from "../index";
import en from "./en.json";

/**
 * The text the SAP move slices send in English (pack titles, Migration Cockpit object names, written gaps, load order
 * reasons, each consistency check's message, why it matters, fix and source), shown in the reader's language by the
 * stable id the API sends beside it:
 *
 *   pack.<pack>   object.<ref>   gap.<target>.<key>   via_id   <message_id>.message|why|fix|source
 *
 * en.json is written from the server's registries by scripts/export_move_text.py (tests/test_move_text_catalogue.py
 * holds it fresh); de.json and ja.json translate every id (move.test.ts). A translation is shown only while the
 * catalogue's English still equals what the server sent, so a text changed on the server reads in English until it
 * is translated again, never as a stale translation. German and Japanese load once, when first asked for.
 */
type Texts = Readonly<Record<string, string>>;
const EN: Texts = en;
const LOADED: Partial<Record<Lang, Texts>> = { en: EN };
const pending: Partial<Record<Lang, Promise<void>>> = {};
let version = 0;
const listeners = new Set<() => void>();
const subscribe = (cb: () => void) => { listeners.add(cb); return () => { listeners.delete(cb); }; };

function load(lang: Lang): void {
  if (LOADED[lang] || pending[lang]) return;
  pending[lang] = (lang === "de" ? import("./de.json") : import("./ja.json"))
    .then((m) => { LOADED[lang] = m.default as Texts; version += 1; for (const cb of listeners) cb(); })
    .catch(() => { delete pending[lang]; });
}

/** Makes a language's texts available at once (tests). */
export function registerMoveTexts(lang: Lang, texts: Texts): void {
  LOADED[lang] = texts;
  version += 1;
  for (const cb of listeners) cb();
}

const fill = (text: string, vars?: Record<string, string>) => (vars ? text.replace(/\{(\w+)\}/g, (m, k: string) => vars[k] ?? m) : text);

/** The server's English `english` in the active language by its id, with `vars` in its placeholders. */
export function moveText(id: string | null | undefined, english: string, vars?: Record<string, string>): string {
  const lang = currentLang();
  if (!id || lang === "en") return english;
  const source = EN[id];
  if (source === undefined || fill(source, vars) !== english) return english;
  const own = LOADED[lang]?.[id];
  if (own === undefined) { load(lang); return english; }
  return fill(own, vars);
}

/** moveText for a component: it draws again when the language's texts arrive. */
export function useMoveText(): typeof moveText {
  useSyncExternalStore(subscribe, () => version, () => 0);
  const lang = currentLang();
  if (lang !== "en") load(lang);
  return moveText;
}
