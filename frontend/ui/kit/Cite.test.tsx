import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CitedText, citedPlain } from "./Cite";

describe("CitedText", () => {
  it("reads a citation token out as its source, with the reference as the tooltip and a link to the guide", () => {
    render(<p><CitedText text="the open item object needs the Customer object ([MO] p.70, p.178)" /></p>);
    const a = screen.getByRole("link", { name: "SAP Migration Objects guide, p. 70, 178" });
    expect(a.getAttribute("href")).toContain("help.sap.com");
    expect(a.getAttribute("title")).toContain("Migration Objects for SAP S/4HANA");
    expect(screen.getByText(/the open item object needs the Customer object/).textContent).not.toContain("[MO]");
  });
  it("reads a note and the dictionary as text with their reference as the title", () => {
    render(<p><CitedText text="[CVI]; MARA in [DDIC]" /></p>);
    expect(screen.getByText("SAP Note 2265093").getAttribute("title")).toContain("Business Partner");
    expect(screen.getByText("SAP ECC 6.0 data dictionary")).toBeTruthy();
  });
  it("gives the same reading as plain text, and leaves text without a token alone", () => {
    expect(citedPlain("balance ([MO] p.111-115, p.177-184)")).toBe("balance (SAP Migration Objects guide, p. 111-115, 177-184)");
    expect(citedPlain("no citation here")).toBe("no citation here");
    expect(citedPlain("needs the Customer object (SAP, Migration Objects for SAP S/4HANA (on-premise 1909) [MO] p.70, p.178)")).toBe("needs the Customer object (SAP Migration Objects guide, p. 70, 178)");
  });
});
