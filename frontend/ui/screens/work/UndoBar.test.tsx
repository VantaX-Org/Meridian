import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { ToastHost } from "@/ui/kit";
import { UndoBar } from "./UndoBar";

const m = vi.hoisted(() => ({ postUndo: vi.fn() }));
vi.mock("@/lib/api/v2/work", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/work")>()), postUndo: m.postUndo }));
afterEach(() => vi.clearAllMocks());

describe("UndoBar", () => {
  it("renders nothing without a change to undo", () => {
    const { container } = renderWithQuery(<ToastHost><UndoBar message="Accepted" actionId={null} onDone={() => undefined} /></ToastHost>);
    expect(container.querySelector(".mx-undo")).toBeNull();
  });

  it("undoes the last change and reports back", async () => {
    m.postUndo.mockResolvedValue({ undone: 1 });
    const onDone = vi.fn();
    renderWithQuery(<ToastHost><UndoBar message="3 fixes accepted" actionId="act-1" onDone={onDone} /></ToastHost>);
    expect(screen.getByText("3 fixes accepted")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    expect(m.postUndo).toHaveBeenCalledWith("act-1");
  });

  it("keeps the bar when the undo fails", async () => {
    m.postUndo.mockRejectedValue(new Error("no"));
    const onDone = vi.fn();
    renderWithQuery(<ToastHost><UndoBar message="3 fixes accepted" actionId="act-1" onDone={onDone} /></ToastHost>);
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(m.postUndo).toHaveBeenCalled());
    expect(onDone).not.toHaveBeenCalled();
  });
});
