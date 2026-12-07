import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Brand } from "./Brand";

describe("Brand spec", () => {
  it("shows the mark at six sizes on light and on dark", () => {
    const { container } = render(<Brand />);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toContain("One disc");
    expect(container.querySelectorAll(".mx-brand-sizes figure")).toHaveLength(12);
    expect(container.querySelector('.mx-brand-stage[data-dark]')).toBeTruthy();
  });

  it("links each brand file for download", () => {
    render(<Brand />);
    const a = screen.getByTitle("Download favicon.svg") as HTMLAnchorElement;
    expect(a.getAttribute("href")).toBe("/brand/d/favicon.svg");
  });
});
