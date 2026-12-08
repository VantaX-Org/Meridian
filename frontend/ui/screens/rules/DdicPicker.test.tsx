import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { DdicPicker } from "./DdicPicker";

const s = vi.hoisted(() => ({ q: {} as Record<string, unknown>, asked: [] as string[][] }));
vi.mock("./queries", () => ({ useDdicFields: (a: string[]) => { s.asked.push(a); return s.q; } }));

const field = { table: "MARA", field: "MTART", description: "Material type", data_element: "MTART", check_table: "T134", check_table_description: "Material types", type: "CHAR", length: 4, missing: false };

beforeEach(() => { s.asked = []; s.q = { isError: false, isFetching: false, data: undefined }; });

describe("DdicPicker", () => {
  it("looks up the typed fields and hands the picked one to the rule builder", () => {
    const onPick = vi.fn();
    render(<DdicPicker suggestion="mara.mtart, marc.werks" onPick={onPick} />);
    fireEvent.click(screen.getByRole("button", { name: "Look up" }));
    expect(s.asked.at(-1)).toEqual(["MARA.MTART", "MARC.WERKS"]);
    s.q = { isError: false, isFetching: false, data: { fields: [field] } };
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "MARA.MTART" } });
    expect(screen.getByText("MARA.MTART")).toBeTruthy();
    expect(screen.getByText("CHAR 4")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Use this field" }));
    expect(onPick).toHaveBeenCalledWith("MTART", "Material type");
  });

  it("shows no fields and keeps Look up off while the box is empty", () => {
    render(<DdicPicker suggestion="" onPick={vi.fn()} />);
    expect(screen.queryByRole("button", { name: "Use this field" })).toBeNull();
    expect((screen.getByRole("button", { name: "Look up" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("says the dictionary could not be read on a failed read", () => {
    s.q = { isError: true, isFetching: false, data: undefined };
    render(<DdicPicker suggestion="MARA.MTART" onPick={vi.fn()} />);
    expect(screen.getByText("The dictionary could not be read.")).toBeTruthy();
  });

  it("keeps a field that is not in the dictionary from being used", () => {
    s.q = { isError: false, isFetching: false, data: { fields: [{ table: "MARA", field: "ZZX", missing: true }] } };
    render(<DdicPicker suggestion="MARA.ZZX" onPick={vi.fn()} />);
    expect(screen.getByText("Not in the standard dictionary")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Use this field" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
