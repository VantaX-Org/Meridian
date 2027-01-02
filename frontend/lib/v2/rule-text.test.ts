import { afterEach, describe, expect, it } from "vitest";
import { setLang } from "@/lib/v2/i18n";
import { ruleText } from "./rule-text";

const rule = { message: "MARA.MATNR is longer than 40 characters", message_key: "{field} is longer than {n} characters", message_params: { field: "MARA.MATNR", n: "40" } };
const layout = { message: "Users (UPS v4): dateOfBirth is not a date YYYY-MM-DD", message_key: "{object}: {field} is not {format}",
  message_params: { object: "Users (UPS v4)", field: "dateOfBirth", format: "a date YYYY-MM-DD" }, message_texts: ["format"] };

describe("ruleText", () => {
  afterEach(() => setLang("en"));
  it("keeps the server's English in English", () => {
    expect(ruleText(rule)).toBe("MARA.MATNR is longer than 40 characters");
    expect(ruleText({ ...rule, message: "Curated wording" })).toBe("Curated wording");
  });
  it("renders the key in German and Japanese, with no English left", () => {
    setLang("de");
    expect(ruleText(rule)).toBe("MARA.MATNR ist länger als 40 Zeichen");
    expect(ruleText(layout)).toBe("Users (UPS v4): dateOfBirth erfüllt nicht die Vorgabe: ein Datum JJJJ-MM-TT");
    setLang("ja");
    expect(ruleText(rule)).toBe("MARA.MATNR が 40 文字を超えています");
  });
  it("reads a text with no key as sent", () => {
    setLang("de");
    expect(ruleText({ message: "old stored rule" })).toBe("old stored rule");
    expect(ruleText(null)).toBe("");
  });
});
