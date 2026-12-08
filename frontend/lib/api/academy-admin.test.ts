import { describe, expect, it } from "vitest";
import { cellStatus, cellText, matrixCsv, type Matrix } from "./academy-admin";

const NOW = Date.parse("2026-12-09T10:00:00Z");
const past = "2026-12-04T10:00:00Z";
const future = "2026-12-20T10:00:00Z";

describe("cellStatus precedence", () => {
  it("passed beats overdue", () => expect(cellStatus({ status: "passed", required: true, due_at: past }, NOW)).toBe("passed"));
  it("overdue beats failed and in progress", () => {
    expect(cellStatus({ status: "failed", required: true, due_at: past }, NOW)).toBe("overdue");
    expect(cellStatus({ status: "in_progress", required: true, due_at: past }, NOW)).toBe("overdue");
  });
  it("overdue needs required and a past due date", () => {
    expect(cellStatus({ status: "not_started", required: false, due_at: past }, NOW)).toBe("not_started");
    expect(cellStatus({ status: "not_started", required: true, due_at: future }, NOW)).toBe("not_started");
    expect(cellStatus({ status: "not_started", required: true, due_at: null }, NOW)).toBe("not_started");
  });
  it("failed beats in progress, which beats not started", () => {
    expect(cellStatus({ status: "failed", required: true, due_at: future }, NOW)).toBe("failed");
    expect(cellStatus({ status: "in_progress", required: true, due_at: future }, NOW)).toBe("in_progress");
    expect(cellStatus({ status: "enrolled", required: true, due_at: future }, NOW)).toBe("not_started");
  });
});

const cell = (status: string, extra: object = {}) => ({ status, required: true, score_pct: null, attempts: 0, due_at: null, completed_at: null, modules_done: 0, modules_total: 7, ...extra });
const matrix: Matrix = {
  courses: [{ code: "STW-101", title: "Data steward basics", kind: "path" }, { code: "STW-201", title: "Cleaning data, with commas", kind: "path" }],
  totals: { users: 2, required_cells: 4, passed: 1, in_progress: 1, not_started: 1, failed: 0, overdue: 1, fully_certified_users: 0 },
  rows: [
    { user_id: "u1", name: "Demo Steward", email: "steward@demo.test", role: "steward", role_label: "Data steward", last_activity_at: null, required_total: 2, required_passed: 1, cells: { "STW-101": cell("passed", { score_pct: 93 }), "STW-201": cell("in_progress", { modules_done: 3 }) } },
    { user_id: "u2", name: "Demo Owner", email: "owner@demo.test", role: "owner", role_label: "Data owner", last_activity_at: null, required_total: 1, required_passed: 0, cells: { "STW-101": cell("overdue", { due_at: past }) } },
  ],
};

describe("cell text and CSV", () => {
  it("writes the cell words", () => {
    expect(cellText(matrix.rows[0].cells["STW-101"], NOW)).toBe("Passed 93");
    expect(cellText(matrix.rows[0].cells["STW-201"], NOW)).toBe("In progress 3/7");
    expect(cellText(matrix.rows[1].cells["STW-101"], NOW)).toBe("Overdue 5 d");
    expect(cellText(cell("not_started"), NOW)).toBe("Not started");
    expect(cellText(cell("failed", { score_pct: 67 }), NOW)).toBe("Failed 67");
  });
  it("has a header with codes and titles, and one row per user", () => {
    const lines = matrixCsv(matrix, NOW).split("\n");
    expect(lines).toHaveLength(3);
    expect(lines[0]).toContain("STW-101 Data steward basics");
    expect(lines[0]).toContain('"STW-201 Cleaning data, with commas"');
    expect(lines[1]).toContain("Demo Steward");
    expect(lines[1]).toContain("Passed 93");
    expect(lines[2]).toContain("Overdue 5 d");
  });
});
