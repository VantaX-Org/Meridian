import { describe, expect, it, vi } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { render, screen } from "@testing-library/react";
import { PageHeader } from "./PageHeader";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const css = readFileSync(join(__dirname, "kit.css"), "utf8");

describe("one way back", () => {
  it("a page with a trail shows no Back to link", () => {
    const { container } = render(<PageHeader title="Wave 3" crumbs={[{ label: "Home", href: "/" }, { label: "Waves", href: "/load/waves" }, { label: "Wave 3" }]} back={{ href: "/load/waves", label: "Back to waves" }} />);
    expect(container.querySelector(".mx-back")).toBeNull();
    expect(screen.getByTestId("page-crumbs")).toBeTruthy();
  });

  it("a page with no trail keeps its back link", () => {
    const { container } = render(<PageHeader title="Wave 3" back={{ href: "/load/waves", label: "Back to waves" }} />);
    expect(container.querySelector(".mx-back")).toBeTruthy();
  });

  it("the frame passes no shell trail or top-bar locale, the page trail shows at every width", () => {
    const frame = readFileSync(join(__dirname, "../../app/(app)/Frame.tsx"), "utf8");
    expect(frame).not.toMatch(/\blocale=\{/);
    expect(frame).not.toMatch(/\bcrumbs=\{/);
    expect(frame).not.toContain("mx-narrow-only");
    expect(css).not.toContain(".mx-subbar > .mx-crumbs");
    expect(css).not.toContain(".mx-topbar .mx-locale");
    expect(css).toMatch(/\.mx-root \.mx-page-crumbs \{ display: block;/);
    expect(css).not.toContain(".mx-narrow-only { display: none; }");
  });

  it("the header sits on the 4px grid with at most 16px to the content", () => {
    expect(css).toContain(".mx-root .mx-head { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--mx-s2); margin-block-end: var(--mx-s4); }");
    expect(css).toContain(".mx-root .mx-col > .mx-head { margin-block-end: 0; }");
  });
});
