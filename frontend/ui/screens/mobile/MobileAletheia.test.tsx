import { describe, expect, it, vi } from "vitest";
import { fireEvent, screen } from "@testing-library/react";
import { renderWithQuery } from "@/__tests__/render";
import { AletheiaProvider } from "@/ui/kit";
import type { ChatMessage } from "@/ui/kit/AletheiaSheet";
import { MobileAletheia } from "./MobileAletheia";

const wrap = (ui: React.ReactElement) => renderWithQuery(<AletheiaProvider>{ui}</AletheiaProvider>);

describe("MobileAletheia", () => {
  it("draws the thread and the scope label", () => {
    const thread = [{ id: "1", role: "user", text: "Why is material low?" }, { id: "2", role: "aletheia", text: "Base unit is blank on 40 records." }] as ChatMessage[];
    wrap(<MobileAletheia label="Asking about material" thread={thread} suggestions={[]} onAsk={vi.fn()} />);
    expect(screen.getByText("Asking about material")).toBeTruthy();
    expect(screen.getByText("Base unit is blank on 40 records.")).toBeTruthy();
    expect(screen.queryByText("Nothing asked yet")).toBeNull();
  });

  it("says nothing was asked yet and keeps Ask disabled with a reason until a question is typed", () => {
    const onAsk = vi.fn();
    wrap(<MobileAletheia label="All" thread={[]} suggestions={["What needs me first?"]} onAsk={onAsk} />);
    expect(screen.getByText("Nothing asked yet")).toBeTruthy();
    const ask = screen.getByRole("button", { name: "Ask" });
    expect(ask.hasAttribute("disabled")).toBe(true);
    expect(ask.getAttribute("title")).toBe("Type a question first.");
    fireEvent.change(screen.getByLabelText("Your question"), { target: { value: "Why?" } });
    expect(ask.getAttribute("title")).toBe("Send the question to Aletheia");
    fireEvent.click(ask);
    expect(onAsk).toHaveBeenCalledWith("Why?");
  });
});
