import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AletheiaInline, CountryCell, PrevLatestMap, ScoreGateBar, ScreenTabs } from "./index";

describe("D exact kit", () => {
  it("ScreenTabs links other tabs, marks the active one and disables a tab with no target", () => {
    render(<ScreenTabs label="Views" active="a" tabs={[
      { id: "a", label: "All", href: "/o", title: "All" },
      { id: "b", label: "Detail", href: "/o/x", title: "Open detail" },
      { id: "c", label: "Paired", href: null, title: "No pair yet" },
    ]} />);
    expect(screen.getByText("All").getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("link", { name: "Detail" }).getAttribute("href")).toBe("/o/x");
    expect(screen.getByText("Paired").getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByText("Paired").getAttribute("title")).toBe("No pair yet");
  });

  it("PrevLatestMap draws one row per object, best first, with a link", () => {
    render(<PrevLatestMap ariaLabel="Map" axis={{ held: "70", ready: "85" }} items={[
      { id: "1", label: "Low", previous: 50, latest: 55 },
      { id: "2", label: "High", previous: null, latest: 90, href: "/o/high" },
    ]} />);
    expect(screen.getByRole("img", { name: "Map" })).toBeTruthy();
    expect(screen.getByRole("link", { name: /High/ }).getAttribute("href")).toBe("/o/high");
    expect(screen.getByText("Low")).toBeTruthy();
  });

  it("AletheiaInline shows the answer, evidence and actions, and asks through onAsk", () => {
    const onAsk = vi.fn();
    const onClick = vi.fn();
    render(<AletheiaInline title="Aletheia" scope="Scope" question="Why?" answer={["Because."]} empty="Nothing" evidenceLabel="Evidence"
      evidence={[{ id: "e", label: "Rule 1" }]} actions={[{ id: "a", label: "Do it", title: "Do it now", onClick }]} askLabel="Ask" askPlaceholder="Ask here" askButton="Go" onAsk={onAsk} />);
    expect(screen.getByText("Because.")).toBeTruthy();
    expect(screen.getByText("Rule 1")).toBeTruthy();
    fireEvent.click(screen.getByTitle("Do it now"));
    expect(onClick).toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Ask"), { target: { value: " hello " } });
    fireEvent.click(screen.getByRole("button", { name: "Go" }));
    expect(onAsk).toHaveBeenCalledWith("hello");
  });

  it("AletheiaInline says there is nothing to answer when the answer is empty", () => {
    render(<AletheiaInline title="A" scope="S" question={null} answer={[]} empty="Nothing yet" evidenceLabel="E" evidence={[]} actions={[]} askLabel="Ask" askPlaceholder="p" askButton="Go" onAsk={() => undefined} />);
    expect(screen.getByText("Nothing yet")).toBeTruthy();
  });

  it("ScoreGateBar and CountryCell show a dash for no score", () => {
    render(<><ScoreGateBar score={null} empty="none" label="bar" /><CountryCell score={undefined} empty="n/a" title="t" /><CountryCell score={72} empty="n/a" title="t" /></>);
    expect(screen.getByText("none")).toBeTruthy();
    expect(screen.getByText("n/a")).toBeTruthy();
    expect(screen.getByText("72")).toBeTruthy();
  });
});
