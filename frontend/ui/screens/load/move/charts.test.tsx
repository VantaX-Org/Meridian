import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import type { MoveWaveRun, ReconEntity } from "@/lib/api/next/move";
import { CountsChart, WaveProgress } from "./charts";

describe("move charts", () => {
  it("WaveProgress shows loaded of planned per wave", () => {
    const waves = [{ wave: 1, status: "done", steps: [{ entity: "MARA", ok: 8, failed: 2, sent: 10 }] }] as unknown as MoveWaveRun[];
    render(<WaveProgress waves={waves} planned={{ MARA: 10 }} label="Waves" />);
    expect(screen.getByLabelText("Waves")).toBeTruthy();
    expect(screen.getByText("8 / 10")).toBeTruthy();
    expect(screen.getByRole("img").getAttribute("aria-label")).toBe("8 loaded, 2 failed of 10");
  });
  it("CountsChart shows source against target rows", () => {
    const rows = [{ entity: "MARA", source_rows: 100, target_rows: 90 }] as unknown as ReconEntity[];
    render(<CountsChart rows={rows} label="Counts" />);
    expect(screen.getByText("100 / 90")).toBeTruthy();
  });
});
