import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { AletheiaInline } from "./AletheiaInline";
import { AppShell } from "./AppShell";
import { MobileTabBar } from "./MobileTabBar";
import { PageHeader } from "./PageHeader";
import { ScoreWaterfall } from "./ScoreWaterfall";
import { DeniedState, EmptyState, ErrorState, LoadingState } from "./states";

const shell = (mentions: number) => (
  <AppShell brand="Meridian" navLabel="Places" skipLabel="Skip" skipNavLabel="Skip links" userMenuLabel="Account" user={{ name: "Demo Admin" }} sections={[]} menu={[]}
    rail={{
      groups: [
        { id: "u", label: "Understand", items: [{ id: "h", label: "Home", href: "/", icon: "home", active: true }] },
        { id: "c", label: "Clean", items: [{ id: "w", label: "Clean", href: "/work", icon: "wand", count: 1234 }] },
      ],
      mentions: { label: "Mentions", href: "/me/notifications", count: mentions },
    }}>
    <p>Body</p>
  </AppShell>
);

describe("ink rail", () => {
  it("draws groups, marks the current place and shows counts", () => {
    render(shell(3));
    expect(screen.getByRole("group", { name: "Understand" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Home" }).getAttribute("aria-current")).toBe("page");
    expect(within(screen.getByRole("link", { name: /Clean/ })).getByText("1,234")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Mentions" }).textContent).toBe("3");
  });
  it("caps the mentions badge at 99+ and hides it at zero", () => {
    const { unmount } = render(shell(150));
    expect(screen.getByRole("link", { name: "Mentions" }).textContent).toBe("99+");
    unmount();
    render(shell(0));
    expect(screen.getByRole("link", { name: "Mentions" }).textContent).toBe("");
  });
});

describe("stage header and strip", () => {
  it("marks the stage variant and renders the visual slot", () => {
    render(<PageHeader title="Material" variant="stage" visual={<span>Ring</span>} />);
    expect(screen.getByRole("heading", { name: "Material" }).closest("header")?.getAttribute("data-variant")).toBe("stage");
    expect(screen.getByText("Ring")).toBeTruthy();
  });
  it("renders the Aletheia strip with the first answer line", () => {
    render(<AletheiaInline variant="strip" title="Aletheia" answer={["First line", "Second"]} empty="None" actions={[{ id: "a", label: "Open", title: "Open it", href: "/x" }]} scope="Material" question={null} evidenceLabel="Evidence" evidence={[]} askLabel="Ask" askPlaceholder="Ask" askButton="Ask" onAsk={() => {}} />);
    const el = screen.getByRole("complementary", { name: "Aletheia" });
    expect(el.getAttribute("data-variant")).toBe("strip");
    expect(el.textContent).toContain("First line");
    expect(el.textContent).not.toContain("Second");
  });
});

describe("states", () => {
  it("empty, error, denied and loading carry their tone and an icon", () => {
    const { container } = render(<><EmptyState heading="Nothing" /><ErrorState heading="Failed" /><DeniedState /><LoadingState /></>);
    const tones = Array.from(container.querySelectorAll(".mx-state")).map((n) => n.getAttribute("data-tone"));
    expect(tones).toEqual(["empty", "error", "denied", "loading"]);
    expect(container.querySelectorAll(".mx-state-i svg").length).toBe(4);
    expect(screen.getByText("You do not have access to this")).toBeTruthy();
  });
});

describe("ScoreWaterfall", () => {
  it("labels the chart and prints every value", () => {
    render(<ScoreWaterfall start={70} steps={[{ label: "Fixes", delta: 8 }, { label: "Drift", delta: -3 }]} label="Score by step" />);
    const svg = screen.getByRole("img", { name: "Score by step" });
    expect(svg.textContent).toContain("70");
    expect(svg.textContent).toContain("+8");
    expect(svg.textContent).toContain("-3");
    expect(svg.textContent).toContain("75");
  });
});

describe("MobileTabBar", () => {
  it("lists the tabs and marks the current one", () => {
    render(<MobileTabBar label="Main" tabs={[{ id: "h", label: "Home", href: "/", icon: "home", active: true }, { id: "f", label: "Findings", href: "/work", icon: "flag", count: 120 }]} />);
    expect(screen.getByRole("link", { name: "Home" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("navigation", { name: "Main" }).textContent).toContain("99+");
  });
});
