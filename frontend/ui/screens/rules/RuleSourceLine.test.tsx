import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import { RuleSourceLine } from "./RuleSourceLine";

describe("RuleSourceLine", () => {
  it("names the dictionary object and its check table in mono", () => {
    const { container } = render(<RuleSourceLine source={{ kind: "dictionary", text: "",
      dictionary: { evidence: "check_table", object: "MARA.MEINS", target: "T006.MSEHI" } }} />);
    expect(screen.getByText("SAP dictionary", { exact: false })).toBeTruthy();
    expect([...container.querySelectorAll("code.mx-code")].map((c) => c.textContent)).toEqual(["MARA.MEINS", "T006.MSEHI"]);
  });

  it("keeps the rule's own SAP citation as written", () => {
    render(<RuleSourceLine source={{ kind: "sap_citation", text: "", citation: "SAP Note 2265093" }} />);
    expect(screen.getByText("SAP citation: SAP Note 2265093", { exact: false })).toBeTruthy();
  });

  it("says plainly when a rule is Meridian practice, and when its citation is pending", () => {
    render(<RuleSourceLine source={{ kind: "meridian_practice", text: "", needs_citation: true }} />);
    expect(screen.getByText("Meridian practice")).toBeTruthy();
    expect(screen.getByText(/The reason given is Meridian's own\. Citation pending review\./)).toBeTruthy();
  });

  it("shows nothing for a tenant's own rule", () => {
    const { container } = render(<RuleSourceLine source={null} />);
    expect(container.innerHTML).toBe("");
  });
});
