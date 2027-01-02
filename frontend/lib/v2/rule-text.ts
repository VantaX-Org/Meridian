import { currentLang, hasMessage, tx } from "@/lib/v2/i18n";

/** A text the server keyed for the catalogues (sap/rule_text.py): a generated target rule's message and the finding
 * that carries it. */
export type KeyedText = {
  message?: string | null;
  message_key?: string | null;
  message_params?: Record<string, string> | null;
  /** params that are English text themselves, looked up in the catalogues before they are filled in */
  message_texts?: string[] | null;
};

/**
 * The rule's message in the reader's language: its key through the catalogues (en, de, ja), with its values filled
 * in. English keeps the server's own text, which a curated rule may have reworded; a text with no key (rules stored
 * before keys existed) reads as sent. tests/test_rule_text_catalogue.py holds every key the server writes in all
 * three catalogues, so German and Japanese never fall back to English.
 */
export function ruleText(x: KeyedText | null | undefined): string {
  if (!x) return "";
  const key = x.message_key;
  if (!key || !hasMessage(key) || (currentLang() === "en" && x.message)) return x.message ?? "";
  const params: Record<string, string> = { ...(x.message_params ?? {}) };
  for (const k of x.message_texts ?? []) if (params[k] && hasMessage(params[k])) params[k] = tx(params[k]);
  return tx(key, params);
}
