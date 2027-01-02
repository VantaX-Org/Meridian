import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { renderScreen } from "./test-utils";
import { stubLayout } from "@/ui/testing/layout-stub";
import { CockpitLoad } from "./CockpitLoad";
import { setLang } from "@/lib/v2/i18n";
import { registerMoveTexts } from "@/lib/v2/i18n/move";
import moveDe from "@/lib/v2/i18n/move/de.json";
import moveJa from "@/lib/v2/i18n/move/ja.json";

vi.mock("next/navigation", async () => (await import("@/ui/testing/nav-store")).navigationMock);

const can = vi.hoisted(() => ({ allow: true }));
vi.mock("@/lib/permissions", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));
vi.mock("@/ui/screens/admin/common", async (orig) => ({ ...(await orig<Record<string, unknown>>()), useCan: () => () => can.allow }));

let undo: () => void = () => undefined;
beforeEach(() => {
  can.allow = true;
  undo = stubLayout();
  window.history.replaceState(null, "", "/load/runs/mig-0002?fixture=1");
});
afterEach(() => { undo(); setLang("en"); });
/** The live SQL path: the dry run of the run's cleaned tables against the target's staging tables. */
const pickSql = async () => {
  await waitFor(() => expect(document.querySelector("input[name='staging-path'][value='hana_sql']")).toBeTruthy());
  fireEvent.click(document.querySelector("input[name='staging-path'][value='hana_sql']") as HTMLInputElement);
};

describe("CockpitLoad", () => {
  it("walks the target rules, the checks with the target's findings, the reconcile and a refused undo", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    await pickSql();
    expect(await screen.findByText("Not reconciled yet")).toBeTruthy();
    // before a reconcile the tile says so too, instead of another reconciliation's count
    expect(await screen.findByText("Reconcile the load below to read the staging tables back")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Draft an undo" }) as HTMLButtonElement).disabled).toBe(true);
    // the staging checks carry the target rules' findings and the rule that found them, with its text
    expect(await screen.findByText("DDT-FIX-MARA-MTART")).toBeTruthy();
    expect(screen.getByText("MARA.MTART is not a material type of the target (T134)")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 3, name: "Target rule findings" })).toBeTruthy();
    expect(screen.getByText("12 warnings")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Generate the target rules" }));
    expect(await screen.findByText(/2 staging tables read/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Reconcile the load" }));
    expect(await screen.findByText("MATNR=000000000000004711")).toBeTruthy();
    // one reconciliation on the screen: the check and load tile reads the same read-back as the Reconcile card
    expect(screen.getAllByText("Found in staging")).toHaveLength(2);
    expect(screen.queryByText("Not reconciled yet")).toBeNull();
    expect(screen.queryByText("Reconciliation")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Draft an undo" }));
    expect(await screen.findByText("Nothing of this load can be undone through SAP.")).toBeTruthy();
  });

  it("a filled workbook is checked in place of the run's tables", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    await pickSql();
    const input = screen.getByLabelText("The filled collection workbook") as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["x"], "filled.xlsx")] } });
    expect(await screen.findByText("SQL into the SAP HANA staging schema: checks and loads the filled workbook")).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("button", { name: "Load the run's cleaned tables instead" })).toBeTruthy());
  });

  it("shows the approver which workbook they approve and binds the decision to it", async () => {
    renderScreen(<CockpitLoad id="mig-0003" />);
    expect(await screen.findByText("No workbook checked yet")).toBeTruthy();
    await pickSql();
    fireEvent.change(screen.getByLabelText("The filled collection workbook"), { target: { files: [new File(["x"], "plant_1000_filled.xlsx")] } });
    expect(await screen.findByText("3f9a1c0e7b2d")).toBeTruthy();
    expect(screen.getByText(/^plant_1000_filled\.xlsx, 0\.1\skB$/)).toBeTruthy(); // the drop zone: name and size
    expect(screen.getByText("plant_1000_filled.xlsx")).toBeTruthy(); // the approval panel
    expect(screen.getByRole("group", { name: "Rows per table in the workbook" })).toBeTruthy();
    expect(screen.getByText("0 tables fail; 0 blocking findings, 12 warnings")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Approve this workbook" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Approve this workbook" })).toBeNull());
    expect(screen.getByText("Alex Example")).toBeTruthy();
  });

  it("says why a role cannot generate, download or reconcile", async () => {
    can.allow = false;
    renderScreen(<CockpitLoad id="mig-0002" />);
    const gen = await screen.findByRole("button", { name: "Generate the target rules" }) as HTMLButtonElement;
    expect(gen.disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Download the template" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Reconcile the load" }) as HTMLButtonElement).title).toBe("Your role cannot change master data.");
  });
  it("a move pack groups by model, picks an object, shows its load order, gaps and blocking consistency, and reads the target back", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    await pickSql();
    const packSel = (await screen.findByLabelText("Mapping pack")) as HTMLSelectElement;
    await waitFor(() => expect(packSel.querySelector("optgroup[label='Finance master data and open items']")).toBeTruthy());
    expect((screen.getByLabelText("Object of the pack") as HTMLSelectElement).disabled).toBe(true);
    fireEvent.change(packSel, { target: { value: "sap_finance" } });
    fireEvent.change(screen.getByLabelText("Object of the pack"), { target: { value: "ar_open_item" } });
    // the load order warns: the open items come before the Customer object is in this target
    expect(await screen.findByText(/FI - Accounts receivable open item needs 1 object loaded first: Customer/)).toBeTruthy();
    expect(screen.getByRole("group", { name: "Load order of the pack's objects" })).toBeTruthy();
    expect(screen.getByText("What this pack does not move")).toBeTruthy();
    // a written gap reads as text, its citation as a readable source, and no internal key in the code face
    expect(screen.queryByText("house_bank")).toBeNull();
    expect(screen.getByText(/lists no file or staging Cockpit object for house banks/)).toBeTruthy();
    // the dry run carries the pack's consistency findings; an error blocks the load
    expect(await screen.findByText("not_balanced")).toBeTruthy();
    // ... as the finding card every finding takes: severity, reach over the rows checked, why, fix, source, keys
    const card = screen.getByRole("article", { name: /^not_balanced / });
    expect(within(card).getByText("Critical")).toBeTruthy();
    expect(within(card).getByText("Blocks the load")).toBeTruthy();
    expect(within(card).getByText("1 of 2 rows fail (50% pass)")).toBeTruthy();
    expect(within(card).getByText(/migration clearing accounts would not total zero after the load/)).toBeTruthy();
    expect(within(card).getByText(/name the migration clearing accounts in the pack parameters/)).toBeTruthy();
    const src = within(card).getAllByRole("link", { name: "SAP Migration Objects guide, p. 180" });
    expect(src[0].getAttribute("title")).toMatch(/Migration Objects for SAP S\/4HANA/);
    expect(within(card).queryByText(/\[MO\]/)).toBeNull();
    expect(within(card).getByText("Company code")).toBeTruthy(); // the canonical table in words, not a code
    // a canonical table the model describes reads by its description, the table key on hover
    expect(screen.getByTitle("gl_balance").textContent).toBe("G/L account balance at the migration key date");
    expect(within(card).getByText("1000|EUR")).toBeTruthy();
    expect(within(screen.getByRole("article", { name: /^balance_from_items / })).getByText("Warning")).toBeTruthy();
    expect(screen.getByText(/4 failing records are kept as record issues of the source run/)).toBeTruthy();
    expect(screen.getByText(/1 prerequisite is not loaded into this target yet/)).toBeTruthy();
    expect(screen.getByRole("heading", { level: 3, name: "Consistency findings of the pack" })).toBeTruthy();
    await waitFor(() => expect((screen.getByRole("button", { name: "Load into staging" }) as HTMLButtonElement).disabled).toBe(true));
    // the reason the load is held is said on the screen, not only in a tooltip
    expect(screen.getByText(/The pack's consistency checks block the load: 1 record fails/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Reconcile the load" }));
    expect(await screen.findByText("The target's own tables differ from what the pack sent.")).toBeTruthy();
    // a reconcile does not mark the load done: nothing was written to staging
    expect(screen.getAllByText("Check and load")[0].closest("li")?.getAttribute("data-state")).not.toBe("done");
    expect(screen.getByText("BUKRS=1000|HKONT=0000140000|WAERS=EUR")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 3, name: "Totals read back" })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 3, name: "The staging tables read back" })).toBeTruthy();
  });

  it("every step of the stepper jumps to its card and gives it the focus", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    await screen.findByRole("button", { name: "Reconcile the load" });
    await pickSql();
    const stepper = screen.getAllByRole("list", { name: "Load through the Migration Cockpit" })[0];
    for (const [step, card] of [["Target rules", "ck-rules"], ["Collection template", "ck-template"], ["Filled workbook", "ck-filled"], ["Check and load", "ck-load"], ["Reconcile", "ck-recon"]]) {
      fireEvent.click(within(stepper).getByRole("button", { name: new RegExp(`^${step}`) }));
      expect(document.activeElement?.id).toBe(card);
    }
  });

  for (const [lang, cat, pack, object, title] of [
    ["de", moveDe, "SAP-Finanzstammdaten und offene Posten in das kanonische Finanzmodell", "FI - Offener Posten Debitoren", /^Soll und Haben weichen in einem Buchungskreis voneinander ab/],
    ["ja", moveJa, "SAP の財務マスタデータと未決済明細から正規財務モデルへ", "FI - 売掛金未決済明細", /^会社コードで借方と貸方が一致しない/],
  ] as const) {
    it(`reads the server's pack, object and finding text in ${lang} by their ids`, async () => {
      registerMoveTexts(lang, cat);
      setLang(lang);
      renderScreen(<CockpitLoad id="mig-0002" />);
      await pickSql();
      const packSel = (await screen.findByLabelText(lang === "de" ? "Mapping-Paket" : "マッピングパック")) as HTMLSelectElement;
      await waitFor(() => expect(packSel.querySelector("option[value='sap_finance']")?.textContent).toBe(pack));
      fireEvent.change(packSel, { target: { value: "sap_finance" } });
      const objSel = packSel.closest(".mx-links")?.querySelectorAll("select")[1] as HTMLSelectElement;
      expect(objSel.querySelector("option[value='ar_open_item']")?.textContent).toBe(object);
      const card = await screen.findByRole("article", { name: /^not_balanced / });
      expect(card.querySelector(".mx-finding-t")?.textContent).toMatch(title);
      expect(document.body.textContent).not.toContain("Debit and credit differ");
    });
  }

  it("a pack without Cockpit objects keeps the object picker off and shows no load order", async () => {
    renderScreen(<CockpitLoad id="mig-0002" />);
    const packSel = (await screen.findByLabelText("Mapping pack")) as HTMLSelectElement;
    await waitFor(() => expect(packSel.querySelector("option[value='sap_hcm_infotypes']")).toBeTruthy());
    fireEvent.change(packSel, { target: { value: "sap_hcm_infotypes" } });
    expect((screen.getByLabelText("Object of the pack") as HTMLSelectElement).disabled).toBe(true);
    expect(screen.queryByText("Load order")).toBeNull();
  });
});
