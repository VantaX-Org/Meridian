import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { JourneyMap } from "./JourneyMap";

describe("JourneyMap", () => {
  it("every stop is a real link with a tooltip", () => {
    render(<JourneyMap />);
    const links = screen.getAllByRole("link");
    expect(links.length).toBeGreaterThan(10);
    for (const l of links) {
      expect(l.getAttribute("href")).toMatch(/^\//);
      expect(l.getAttribute("title")).toBeTruthy();
    }
  });
});
