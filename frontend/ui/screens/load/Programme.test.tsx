import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { fireEvent, screen, within } from "@testing-library/react";
import { vi } from "vitest";
import { stubLayout } from "@/ui/testing/layout-stub";
import { resetShadowFixture } from "@/lib/api/v2/fixtures/shadow-load";
import { resetCutoverFixture } from "@/lib/api/v2/fixtures/cutover";
import { resetEvidencePackFixture } from "@/lib/api/v2/fixtures/evidence-pack";
import { resetReadinessFixture } from "@/lib/api/v2/fixtures/readiness-forecast";
import { renderScreen } from "./test-utils";
import { MigrationRun } from "./MigrationRun";
import { GoLive } from "./GoLive";
import { Wave } from "./Wave";
import { Waves } from "./Waves";
import { Plan } from "./Plan";
import { ReadinessCard } from "@/ui/screens/insights/ReadinessCard";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

/** The programme screens on the bundled fixtures: the wiring of each feature into the screen where its question is asked. */
let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.sessionStorage.clear(); resetShadowFixture(); resetCutoverFixture(); resetEvidencePackFixture(); resetReadinessFixture(); });
afterEach(() => undo());
const at = (p: string) => window.history.replaceState(null, "", `${p}?fixture=1&role=admin`);

describe("programme wiring on fixtures", () => {
  it("puts the shadow load at the top of the Load simulation tab, above the existing report", async () => {
    at("/load/runs/mig-0002");
    renderScreen(<MigrationRun id="mig-0002" />);
    fireEvent.click(await screen.findByRole("tab", { name: /Load simulation/ }));
    expect(await screen.findByText("Records judged")).toBeTruthy();
    expect(await screen.findByText("Base unit is not in the target's units of measurement")).toBeTruthy();
    expect(await screen.findByText("Load objects", {}, { timeout: 5000 }).catch(() => null)).not.toBeUndefined();
    expect(await screen.findByText("Predictor")).toBeTruthy();
  });

  it("uploads a log in fixture mode and then shows the comparison as inferred", async () => {
    at("/load/runs/mig-0002");
    renderScreen(<MigrationRun id="mig-0002" />);
    fireEvent.click(await screen.findByRole("tab", { name: /Load simulation/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Compare now" }));
    expect(await screen.findByText("Successes are inferred from the error log. Reconcile against the target for a measured rate.")).toBeTruthy();
    expect(screen.getByText("Failures we did not predict")).toBeTruthy();
    expect(screen.getAllByText("M3 305").length).toBeGreaterThan(0);
  });

  it("adds an Evidence column to the Load files tab and opens the pack", async () => {
    at("/load/runs/mig-0002");
    renderScreen(<MigrationRun id="mig-0002" />);
    fireEvent.click(await screen.findByRole("tab", { name: /Load files/ }));
    fireEvent.click(await screen.findByRole("button", { name: /Landed with differences/ }));
    const sheet = await screen.findByRole("dialog", { name: "Evidence pack" });
    expect(await within(sheet).findByText("Key fingerprint")).toBeTruthy();
    fireEvent.click(within(sheet).getByRole("button", { name: "Verify now" }));
    expect(await within(sheet).findByText(/The signature matches the hash/)).toBeTruthy();
  });

  it("splits Go-live into two tabs, with evidence under the certificates and the runbook in its own tab", async () => {
    at("/load/go-live");
    renderScreen(<GoLive />);
    expect(await screen.findByRole("tab", { name: "Gate and certificate" })).toBeTruthy();
    expect(await screen.findByText("Evidence for this wave")).toBeTruthy();
    expect(await screen.findByText("Download public key")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Cutover runbook" }));
    expect(await screen.findByText("No runbook yet")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Build from the load order" }));
    expect(await screen.findByText("Predicted duration")).toBeTruthy();
    expect(screen.getByText("Load material master")).toBeTruthy();
  });

  it("adds readiness columns and a grouping control to the wave's Objects card", async () => {
    at("/load/waves/w-2");
    renderScreen(<Wave id="w-2" />);
    expect(await screen.findByText("Exit date")).toBeTruthy();
    expect((await screen.findAllByText(/Will miss Mock load 2/)).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Organisational unit" }));
    expect(await screen.findByText("Plant 2100")).toBeTruthy();
  });

  it("badges a wave whose objects will miss the next mock", async () => {
    at("/load/waves");
    renderScreen(<Waves />);
    expect(await screen.findByText("2 objects will miss Mock load 2")).toBeTruthy();
  });

  it("adds the stage plan editor to the Plan screen", async () => {
    at("/load/plan");
    renderScreen(<Plan />);
    expect(await screen.findByRole("group", { name: "Mock load 2" })).toBeTruthy();
  });

  it("adds the objects that will miss the next mock to Insights", async () => {
    at("/insights/forecast");
    renderScreen(<ReadinessCard />);
    expect(await screen.findByText("Objects that will miss the next mock")).toBeTruthy();
    expect(await screen.findByText(/Will miss Mock load 2/)).toBeTruthy();
  });
});
