import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { stubLayout } from "@/ui/testing/layout-stub";
import { PullMode, usePullMode } from "./PullMode";

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/runs?fixture=1"); });
afterEach(() => undo());

function Harness({ objects, initial = null, compact = false }: { objects: string[]; initial?: boolean | null; compact?: boolean }) {
  const pull = usePullMode("sys-1", objects, {}, initial);
  return <><PullMode pull={pull} compact={compact} /><output data-testid="mode">{pull.delta ? "delta" : "full"}</output></>;
}

describe("PullMode", () => {
  it("asks for an object before it plans", () => {
    renderWithQuery(<Harness objects={[]} />);
    expect(screen.getByText("Pick an object to see what the pull reads.")).toBeTruthy();
    expect((screen.getByRole("radio", { name: "Changes since last pull" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("defaults to changes only when an earlier pull exists and shows the since time", async () => {
    renderWithQuery(<Harness objects={["material_master"]} />);
    await waitFor(() => expect(screen.getByTestId("mode").textContent).toBe("delta"));
    expect(screen.getByRole("radio", { name: "Changes since last pull" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByTestId("pull-says").textContent).toMatch(/^Changes since /);
    fireEvent.click(screen.getByRole("radio", { name: "Full pull" }));
    expect(screen.getByTestId("mode").textContent).toBe("full");
    expect(screen.getByTestId("pull-says").textContent).toBe("Reads every record of the chosen objects.");
  });

  it("falls back to a full pull and says why when there is no base", async () => {
    renderWithQuery(<Harness objects={["customer_master"]} />);
    expect(await screen.findByText("No earlier download of these objects with this scope to build on.")).toBeTruthy();
    expect((screen.getByRole("radio", { name: "Changes since last pull" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByRole("radio", { name: "Full pull" }).getAttribute("aria-checked")).toBe("true");
    expect(screen.getByTestId("mode").textContent).toBe("full");
    expect(screen.getByTestId("pull-base-hint").textContent).toBe("Run a full pull first. A changes-only pull builds on it.");
    expect(screen.getByRole("radio", { name: "Changes since last pull" }).getAttribute("title")).toMatch(/Run a full pull first/);
  });

  it("keeps a saved full choice even when a base exists, and shows the count when compact", async () => {
    renderWithQuery(<Harness objects={["material_master"]} initial={false} compact />);
    await waitFor(() => expect((screen.getByRole("radio", { name: "Changes since last pull" }) as HTMLButtonElement).disabled).toBe(false));
    expect(screen.getByTestId("mode").textContent).toBe("full");
    expect(screen.getByTestId("pull-says").textContent).toMatch(/^Full pull of [\d,]+ rows, about /);
    expect(screen.getByRole("radio", { name: "Full pull" }).getAttribute("title")).toBeTruthy();
  });
});
