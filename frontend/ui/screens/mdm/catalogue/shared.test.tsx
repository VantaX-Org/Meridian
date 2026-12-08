import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import * as runs from "@/lib/api/v2/runs";
import { Async, num, sevText, useSystemPick, when } from "./shared";

vi.mock("@/lib/api/v2/runs", async (orig) => ({ ...(await orig<typeof runs>()), getSystemsExtended: vi.fn() }));

beforeEach(() => {
  window.history.replaceState(null, "", "/x?fixture=1");
  vi.mocked(runs.getSystemsExtended).mockReset().mockResolvedValue([]);
});

const q = (over: Partial<{ isLoading: boolean; isError: boolean; data: string | undefined }>) => ({ isLoading: false, isError: false, data: "body" as string | undefined, refetch: vi.fn(), ...over });

describe("catalogue formatters", () => {
  it("formats dates, counts and severities", () => {
    expect(when(null)).toBe("n/a");
    expect(when("2026-12-01T00:00:00Z")).not.toBe("n/a");
    expect(num(undefined)).toBe("n/a");
    expect(num(1200)).toBe("1,200");
    expect(sevText("critical")).toBe("Critical");
    expect(sevText("low")).toBe("Low");
    expect(sevText("other")).toBe("Info");
  });
});

describe("Async", () => {
  it("shows the body once loaded", () => {
    render(<Async q={q({})}>{(d) => <p>{d}</p>}</Async>);
    expect(screen.getByText("body")).toBeTruthy();
  });

  it("shows a skeleton while loading", () => {
    render(<Async q={q({ isLoading: true })}>{(d) => <p>{d}</p>}</Async>);
    expect(screen.queryByText("body")).toBeNull();
  });

  it("shows an error with a retry when the read fails", () => {
    const state = q({ isError: true, data: undefined });
    render(<Async q={state}>{(d) => <p>{d}</p>}</Async>);
    expect(screen.getByText("This could not be loaded")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(state.refetch).toHaveBeenCalled();
  });
});

function Pick() {
  const s = useSystemPick();
  return s.control;
}

describe("useSystemPick", () => {
  it("says so when no system is connected", async () => {
    renderWithQuery(<Pick />);
    expect(await screen.findByRole("option", { name: "No system connected" })).toBeTruthy();
  });
});
