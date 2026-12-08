import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { Comments } from "./Comments";

const m = vi.hoisted(() => ({ getComments: vi.fn(), addComment: vi.fn() }));
vi.mock("@/lib/api/v2/roles", async (orig) => ({ ...(await orig<typeof import("@/lib/api/v2/roles")>()), getComments: m.getComments, addComment: m.addComment }));

beforeEach(() => { window.history.replaceState(null, "", "/work"); });
afterEach(() => vi.clearAllMocks());

const one = { id: "c1", target_kind: "rule", target_id: "MM142", body: "Check the unit first.", author_id: "u1", author_label: "Demo Steward", mentions: [], created_at: "2026-08-02T14:40:00Z", mine: false };

describe("Comments", () => {
  it("lists the discussion and posts a new comment", async () => {
    m.getComments.mockResolvedValue({ target_kind: "rule", target_id: "MM142", comments: [one] });
    m.addComment.mockResolvedValue({ ...one, id: "c2" });
    renderWithQuery(<Comments kind="rule" id="MM142" />);
    expect(await screen.findByText("Check the unit first.")).toBeTruthy();
    expect(screen.getByText(/Demo Steward/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Add a comment"), { target: { value: "Agreed" } });
    fireEvent.click(screen.getByRole("button", { name: "Comment" }));
    await waitFor(() => expect(m.addComment).toHaveBeenCalledWith("rule", "MM142", "Agreed", []));
  });

  it("invites the first comment when there is none", async () => {
    m.getComments.mockResolvedValue({ target_kind: "rule", target_id: "MM142", comments: [] });
    renderWithQuery(<Comments kind="rule" id="MM142" />);
    expect(await screen.findByText("No comments yet")).toBeTruthy();
    expect(screen.getByText("Start the discussion for this item.")).toBeTruthy();
  });

  it("says the discussion is not available and blocks the composer on error", async () => {
    m.getComments.mockRejectedValue(new Error("down"));
    renderWithQuery(<Comments kind="rule" id="MM142" />);
    expect(await screen.findByText("The discussion is not available here.")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Add a comment"), { target: { value: "Hello" } });
    expect((screen.getByRole("button", { name: "Comment" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
