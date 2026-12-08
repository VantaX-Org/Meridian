import { describe, expect, it } from "vitest";
import { certificateBadge, clock, courseBadge, minutesText } from "./academy-status";

describe("courseBadge", () => {
  it("maps every course status to a tone", () => {
    expect(courseBadge("passed").tone).toBe("go");
    expect(courseBadge("failed").tone).toBe("stop");
    expect(courseBadge("in_progress")).toEqual({ tone: "info", word: "In progress" });
    expect(courseBadge("not_started").tone).toBe("neutral");
    expect(courseBadge("expired").tone).toBe("watch");
  });
  it("says overdue unless the course is passed", () => {
    expect(courseBadge("in_progress", true)).toEqual({ tone: "stop", word: "Overdue" });
    expect(courseBadge("passed", true).tone).toBe("go");
  });
});
describe("certificateBadge", () => {
  it("maps valid, expired and revoked", () => {
    expect(certificateBadge("valid").tone).toBe("go");
    expect(certificateBadge("expired").tone).toBe("watch");
    expect(certificateBadge("revoked").tone).toBe("stop");
  });
});
describe("clock and minutes", () => {
  it("formats m:ss and h:mm:ss", () => {
    expect(clock(65)).toBe("1:05");
    expect(clock(3725)).toBe("1:02:05");
    expect(clock(-3)).toBe("0:00");
  });
  it("formats minutes", () => {
    expect(minutesText(12)).toBe("12 min");
    expect(minutesText(65)).toBe("1 h 5 min");
  });
});
