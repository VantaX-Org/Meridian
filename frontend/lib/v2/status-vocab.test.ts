import { describe, expect, it } from "vitest";
import { en } from "./i18n/en";
import { STATUS, statusBadge, statusOf } from "./status-vocab";

const TONES = new Set(["go", "watch", "stop", "info", "neutral", "aletheia"]);

describe("status vocabulary", () => {
  it("gives every mapped value a known tone and a catalogue word", () => {
    for (const [value, [tone, key]] of Object.entries(STATUS)) {
      expect(TONES.has(tone), value).toBe(true);
      expect(key in en, value).toBe(true);
    }
  });
  it("maps the backend unions the screens show", () => {
    for (const v of ["go", "amber", "red", "no_go", "running", "queued", "failed", "completed", "draft", "pending_approval", "open", "acknowledged", "blocked", "degraded", "suggested", "not_computed"]) {
      expect(STATUS[v], v).toBeDefined();
    }
    expect(statusOf("red")).toEqual({ tone: "stop", word: "No-go" });
    expect(statusOf("suggested").tone).toBe("aletheia");
    expect(statusOf("running").tone).toBe("info");
  });
  it("shows healthy and delivered states in the go tone, never the blue severity", () => {
    for (const v of ["healthy", "delivered", "active", "sent", "up", "ok", "passing", "go"]) expect(statusOf(v).tone, v).toBe("go");
    for (const v of ["unreachable", "auth_failed", "revoked", "locked", "down", "fail", "no-go"]) expect(statusOf(v).tone, v).toBe("stop");
    for (const v of ["degraded", "at-risk", "suspended", "invite_expired", "no_backend", "warn"]) expect(statusOf(v).tone, v).toBe("watch");
    expect(statusOf("not_tested").tone).toBe("neutral");
  });
  it("reads an unknown value as its label in the neutral tone", () => {
    const s = statusOf("some_new_state");
    expect(s.tone).toBe("neutral");
    expect(s.word.length).toBeGreaterThan(0);
    expect(statusOf(null).tone).toBe("neutral");
    expect(statusBadge("failed")).toEqual({ tone: "stop", children: "Failed" });
  });
});
