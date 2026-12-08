import { describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import type { Question } from "@/lib/api/v2/academy";
import { ExamTimer, timerTone } from "./ExamTimer";
import { QuestionCard, isAnswered, move, orderedIds } from "./QuestionCard";

const opts = [{ id: "a", text: "Alpha" }, { id: "b", text: "Bravo" }, { id: "c", text: "Charlie" }];
const q = (kind: Question["kind"]): Question => ({ key: "k1", kind, module_key: null, prompt: "Pick well", options: opts });

describe("timerTone", () => {
  it("is calm above 5 minutes, watch to 1 minute, stop under", () => {
    expect(timerTone(301)).toBe("go");
    expect(timerTone(300)).toBe("watch");
    expect(timerTone(61)).toBe("watch");
    expect(timerTone(60)).toBe("stop");
    expect(timerTone(0)).toBe("stop");
  });
});

describe("ExamTimer", () => {
  it("shows the clock, speaks once at 5 minutes, and fires onExpire once at zero", () => {
    vi.useFakeTimers();
    let nowMs = 1_000_000;
    const onExpire = vi.fn();
    render(<ExamTimer expiresAt={new Date(nowMs + 301_000).toISOString()} onExpire={onExpire} now={() => nowMs} />);
    const timer = screen.getByRole("timer");
    expect(timer.getAttribute("data-tone")).toBe("go");
    act(() => { nowMs += 2_000; vi.advanceTimersByTime(1000); });
    expect(timer.getAttribute("data-tone")).toBe("watch");
    expect(screen.getByRole("status").textContent).toBe("Five minutes left.");
    act(() => { nowMs += 400_000; vi.advanceTimersByTime(1000); });
    expect(onExpire).toHaveBeenCalledTimes(1);
    act(() => { vi.advanceTimersByTime(3000); });
    expect(onExpire).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });
  it("renders nothing without a deadline", () => {
    const { container } = render(<ExamTimer expiresAt={null} />);
    expect(container.firstChild).toBeNull();
  });
});

describe("question helpers", () => {
  it("isAnswered by kind", () => {
    expect(isAnswered(q("single"), "a")).toBe(true);
    expect(isAnswered(q("single"), "")).toBe(false);
    expect(isAnswered(q("multi"), [])).toBe(false);
    expect(isAnswered(q("multi"), ["a"])).toBe(true);
    expect(isAnswered(q("order"), undefined)).toBe(false);
  });
  it("orderedIds keeps the learner order then unplaced options", () => {
    expect(orderedIds(q("order"), ["c", "zz"])).toEqual(["c", "a", "b"]);
    expect(orderedIds(q("order"), undefined)).toEqual(["a", "b", "c"]);
  });
  it("move swaps one place and ignores the edges", () => {
    expect(move(["a", "b", "c"], 1, -1)).toEqual(["b", "a", "c"]);
    expect(move(["a", "b", "c"], 0, -1)).toEqual(["a", "b", "c"]);
    expect(move(["a", "b", "c"], 2, 1)).toEqual(["a", "b", "c"]);
  });
});

describe("QuestionCard", () => {
  const setup = (kind: Question["kind"], value?: string | string[]) => {
    const onChange = vi.fn();
    render(<QuestionCard question={q(kind)} value={value} onChange={onChange} number={1} total={3} />);
    return onChange;
  };
  it.each(["single", "scenario"] as const)("%s is a radio group that answers with one id", (kind) => {
    const onChange = setup(kind);
    expect(screen.getAllByRole("radio")).toHaveLength(3);
    fireEvent.click(screen.getByRole("radio", { name: /Bravo/ }));
    expect(onChange).toHaveBeenCalledWith("b");
  });
  it("multi is a checkbox group that adds and removes ids", () => {
    const onChange = setup("multi", ["a"]);
    expect(screen.getAllByRole("checkbox")).toHaveLength(3);
    fireEvent.click(screen.getByRole("checkbox", { name: /Bravo/ }));
    expect(onChange).toHaveBeenLastCalledWith(["a", "b"]);
    fireEvent.click(screen.getByRole("checkbox", { name: /Alpha/ }));
    expect(onChange).toHaveBeenLastCalledWith([]);
  });
  it("order moves by button, in reading order, and every button has a title", () => {
    const onChange = setup("order", ["a", "b", "c"]);
    const btns = screen.getAllByRole("button");
    expect(btns.length).toBeGreaterThan(0);
    for (const b of btns) expect(b.getAttribute("title")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Move down: Alpha/ }));
    expect(onChange).toHaveBeenCalledWith(["b", "a", "c"]);
  });
});
