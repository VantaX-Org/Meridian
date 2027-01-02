import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FindingCard } from "./FindingCard";

describe("FindingCard", () => {
  it("shows severity, id, what fails, reach, the filled facts and the keys, and drops an empty fact", () => {
    render(<FindingCard id="CVI-CUST-BP" sev="critical" sevLabel="Critical" title="A customer with no partner"
      reach="3 of 40 rows fail" flag={<span>Blocks the load</span>}
      facts={[{ label: "Why it matters", value: "CVI rejects it." }, { label: "Fix", value: "" }, { label: "Source", value: "SAP Note 2265093" }]}
      keys={{ label: "Failing keys", shown: ["C-1", "C-2"], more: "and 1 more" }} />);
    const card = screen.getByRole("article", { name: "CVI-CUST-BP A customer with no partner" });
    expect(card.querySelector("[data-sev='critical']")?.textContent).toBe("Critical");
    expect(screen.getByText("3 of 40 rows fail")).toBeTruthy();
    expect(screen.getByText("CVI rejects it.")).toBeTruthy();
    expect(screen.queryByText("Fix")).toBeNull();
    expect(screen.getByText("C-1, C-2")).toBeTruthy();
    expect(screen.getByText("and 1 more")).toBeTruthy();
  });
});
