import { afterEach, describe, expect, it } from "vitest";
import { setLang } from "../index";
import { moveText, registerMoveTexts } from "./index";
import en from "./en.json";
import de from "./de.json";
import ja from "./ja.json";

const EN = en as Record<string, string>;
const placeholders = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
const citations = (s: string) => [...s.matchAll(/\[[A-Z]+\]/g)].map((m) => m[0]).sort();

describe("the move text catalogues", () => {
  for (const [lang, cat] of [["de", de], ["ja", ja]] as const) {
    const C = cat as Record<string, string>;
    it(`${lang} translates every id of en.json and nothing else`, () => {
      expect(Object.keys(C).sort()).toEqual(Object.keys(EN).sort());
      expect(Object.entries(C).filter(([, v]) => !v.trim()).map(([k]) => k)).toEqual([]);
    });
    it(`${lang} keeps every placeholder and citation token, and no middle dot`, () => {
      const bad = Object.keys(EN).filter((k) => placeholders(C[k]).join() !== placeholders(EN[k]).join() || citations(C[k]).join() !== citations(EN[k]).join() || C[k].includes(String.fromCharCode(183)));
      expect(bad).toEqual([]);
    });
  }
});

describe("moveText", () => {
  afterEach(() => setLang("en"));
  registerMoveTexts("de", de);
  registerMoveTexts("ja", ja);
  const id = "pack.sap_finance";

  it("reads the server's English in English", () => {
    setLang("en");
    expect(moveText(id, EN[id])).toBe(EN[id]);
  });
  it("reads the translation when the server's English is the catalogue's", () => {
    setLang("de");
    expect(moveText(id, EN[id])).toBe((de as Record<string, string>)[id]);
    setLang("ja");
    expect(moveText(id, EN[id])).toBe((ja as Record<string, string>)[id]);
  });
  it("never shows a stale translation: changed English on the server reads as sent", () => {
    setLang("de");
    expect(moveText(id, "A retitled pack")).toBe("A retitled pack");
    expect(moveText("pack.not_a_pack", "A tenant's own pack")).toBe("A tenant's own pack");
    expect(moveText(undefined, "No id")).toBe("No id");
  });
  it("fills a message built from values in the reader's language", () => {
    setLang("de");
    const mid = "check.documents.DOC-PO-EXPIRED.message";
    expect(moveText(mid, "Ended before the cutover date 2027-01-01", { date: "2027-01-01" })).toContain("2027-01-01");
    expect(moveText(mid, "Ended before the cutover date 2027-01-01", { date: "2027-01-01" })).not.toContain("Ended");
  });
});
