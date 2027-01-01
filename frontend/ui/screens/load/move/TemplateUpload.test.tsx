import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { uploadApiClient } from "@/lib/api/client";
import { ToastHost } from "@/ui/kit";
import { stubLayout } from "@/ui/testing/layout-stub";
import { renderScreen } from "../test-utils";
import { TemplateUpload } from "./TemplateUpload";
import { route } from "./move-fixture";

const perm = vi.hoisted(() => ({ may: true }));
vi.mock("@/lib/permissions", async (orig) => ({ ...(await orig<typeof import("@/lib/permissions")>()), useCan: () => () => perm.may }));
vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);
vi.mock("@/lib/api/client", async (orig) => {
  const m = await orig<typeof import("@/lib/api/client")>();
  const mk = () => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() });
  return { ...m, default: mk(), uploadApiClient: mk() };
});

const UP = { id: "u1", file_name: "filled.xlsx", sha256: "a".repeat(64), uploaded_by: "preparer", uploaded_at: "2027-01-01T09:00:00Z", report: { rows: 3 } };
const FAIL = {
  verdict: "fail", rows: 2, files: 1, refused_total: 1, warnings_total: 0, notes: [], skipped: {}, warnings: [],
  refused: [{ sheet: "Attachment", row: 4, field: "fileContent", reason: "The file docs/x.pdf is not in the uploaded zip." }],
};
const MERGE = { inserted: 1, filled: 2, replaced: 0, kept: 1, conflicts_total: 1, conflicts: [{ entity: "EmpJob", key: "userId=u1", property: "company", policy: "fill_blanks", kept: "source", upload: "u1" }] };

let undo: () => void = () => undefined;
beforeEach(() => { undo = stubLayout(); window.history.replaceState(null, "", "/load/move"); });
afterEach(() => { undo(); vi.clearAllMocks(); });
const card = () => renderScreen(<ToastHost><TemplateUpload planId="p1" merge={MERGE} /></ToastHost>);
const choose = (label: string, name: string) => fireEvent.change(screen.getByLabelText(label), { target: { files: [new File(["x"], name)] } });

describe("TemplateUpload", () => {
  it("shows an empty list, then refused cells by sheet, row and column, and holds the add until the refused are left out", async () => {
    route({ "GET /api/v1/migration/move/plans/p1/templates": [] });
    vi.mocked(uploadApiClient.post).mockResolvedValue({ data: FAIL } as never);
    card();
    expect(await screen.findByText("No template in this move yet")).toBeTruthy();
    const add = screen.getByRole("button", { name: "Add to the move" }) as HTMLButtonElement;
    expect(add.disabled).toBe(true);
    choose("Choose the filled template", "filled.xlsx");
    choose("Choose the zip of files (optional)", "files.zip");
    fireEvent.click(screen.getByRole("button", { name: "Check the file" }));
    const table = await screen.findByRole("group", { name: "Refused cells" });
    expect(within(table).getByText("Attachment")).toBeTruthy();
    expect(within(table).getByText("4")).toBeTruthy();
    expect(within(table).getByText(/not in the uploaded zip/)).toBeTruthy();
    const form = vi.mocked(uploadApiClient.post).mock.calls[0][1] as FormData;
    expect(form.get("check_only")).toBe("true");
    expect((form.get("files") as File).name).toBe("files.zip");
    expect(add.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("Keep the rest of the file; leave out the refused cells"));
    await waitFor(() => expect(add.disabled).toBe(false));
    fireEvent.click(add);
    await waitFor(() => expect(vi.mocked(uploadApiClient.post).mock.calls.length).toBe(2));
    const sent = vi.mocked(uploadApiClient.post).mock.calls[1][1] as FormData;
    expect([sent.get("check_only"), sent.get("skip_flagged")]).toEqual(["false", "true"]);
  });

  it("lists accepted templates with conflicts and withdraws one after a confirm", async () => {
    const calls = route({ "GET /api/v1/migration/move/plans/p1/templates": [UP], "DELETE /api/v1/migration/move/plans/p1/templates/u1": { id: "u1", withdrawn: true } });
    card();
    expect(await screen.findByText("filled.xlsx")).toBeTruthy();
    expect(screen.getByRole("group", { name: "Conflicts" })).toBeTruthy();
    fireEvent.click(screen.getAllByRole("button", { name: "Withdraw" })[0]);
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Withdraw" }));
    await waitFor(() => expect(calls.some((c) => c.key.startsWith("DELETE"))).toBe(true));
    expect(document.body.textContent ?? "").not.toContain(String.fromCharCode(0xb7));
  });

  it("holds every action for a role that may not upload", async () => {
    perm.may = false;
    route({ "GET /api/v1/migration/move/plans/p1/templates": [UP] });
    card();
    expect(await screen.findByText("filled.xlsx")).toBeTruthy();
    expect((screen.getAllByRole("button", { name: "Withdraw" })[0] as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Add to the move" }) as HTMLButtonElement).disabled).toBe(true);
    perm.may = true;
  });

  it("says when the list cannot be loaded", async () => {
    route({});
    card();
    expect(await screen.findByText("The templates could not be loaded")).toBeTruthy();
  });
});
