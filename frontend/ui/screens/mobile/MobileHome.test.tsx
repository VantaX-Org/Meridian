import { describe, expect, it } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { MobileHome } from "./MobileHome";

const objects = [
  { id: "a", name: "Material", score: 62.4, tone: "stop" as const, href: "/o/s1/material-master" },
  { id: "b", name: "Customer", score: null, tone: "none" as const, href: "/o/s1/sd-customer-master" },
];

describe("MobileHome", () => {
  it("shows the next action as the one primary link and lists objects worst first", () => {
    renderWithQuery(<MobileHome title="Good morning, Demo Steward" mean={71} scored={2} field={[]} objects={objects}
      lead={{ title: "Material is below the gate", sub: "40 records fail", cta: "Fix material", href: "/o/s1/material-master/rules", tip: "Open the failing rules" }} />);
    expect(screen.getByText("Good morning, Demo Steward")).toBeTruthy();
    const cta = screen.getByText("Fix material").closest("a") as HTMLAnchorElement;
    expect(cta.getAttribute("href")).toBe("/o/s1/material-master/rules");
    expect(cta.getAttribute("title")).toBe("Open the failing rules");
    const row = screen.getByTitle("Open Material");
    expect(row.getAttribute("href")).toBe("/o/s1/material-master");
    expect(row.textContent).toContain("62");
    expect(row.textContent).toContain("Not ready");
    expect(screen.getByTitle("Open Customer").textContent).toContain("n/a");
  });

  it("says nothing needs the user when there is no lead", () => {
    renderWithQuery(<MobileHome title="Home" mean={null} scored={0} field={[]} objects={[]} lead={null} />);
    expect(screen.getByText("Nothing needs you right now.")).toBeTruthy();
    expect(document.querySelector('.mx-btn[data-variant="primary"]')).toBeNull();
  });
});
