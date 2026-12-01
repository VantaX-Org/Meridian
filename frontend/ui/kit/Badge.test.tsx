import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Badge } from "./Badge";

describe("Badge", () => {
  it("is a plain count without a tone", () => {
    const { container } = render(<Badge>12</Badge>);
    expect(container.querySelector(".mx-badge")?.hasAttribute("data-tone")).toBe(false);
    expect(container.querySelector("svg")).toBeNull();
  });
  it("carries a hidden icon beside the word for every tone", () => {
    for (const tone of ["go", "watch", "stop", "info", "neutral", "aletheia"] as const) {
      const { container, unmount } = render(<Badge tone={tone}>Word</Badge>);
      const svg = container.querySelector("svg.mx-badge-i");
      expect(svg?.getAttribute("aria-hidden"), tone).toBe("true");
      expect(container.textContent).toBe("Word");
      unmount();
    }
  });
  it("reads the older names as go and stop", () => {
    const { container } = render(<><Badge tone="good">a</Badge><Badge tone="bad">b</Badge></>);
    expect([...container.querySelectorAll(".mx-badge")].map((b) => b.getAttribute("data-tone"))).toEqual(["go", "stop"]);
  });
});
