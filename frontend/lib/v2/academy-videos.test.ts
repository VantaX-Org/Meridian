import { existsSync, readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

const ROOT = path.join(__dirname, "..", "..");
const VIDEOS = path.join(ROOT, "docs", "help-videos");
const COURSES = path.join(ROOT, "docs", "academy", "courses");

type Mod = { key: string; video_key: string; duration_s: number; chapters?: { t: number; title: string }[] };
const modules: Mod[] = readdirSync(COURSES).filter((f) => f.endsWith(".json")).flatMap((f) => JSON.parse(readFileSync(path.join(COURSES, f), "utf8")).modules as Mod[]);
const tours = JSON.parse(readFileSync(path.join(ROOT, "docs", "academy", "tours.json"), "utf8")).tours as { video: string; steps: { caption: string }[] }[];
const manifest = JSON.parse(readFileSync(path.join(VIDEOS, "manifest.json"), "utf8")).videos as Record<string, { seconds: number }>;

describe("academy course videos", () => {
  it("has 91 modules and one tour per module", () => {
    expect(modules).toHaveLength(91);
    expect(tours.map((t) => t.video).sort()).toEqual(modules.map((m) => m.video_key).sort());
    expect(new Set(tours.map((t) => t.video)).size).toBe(tours.length);
  });

  it.each(modules.map((m) => [m.key, m] as const))("%s has its files, length and chapters", (_k, m) => {
    for (const ext of ["mp4", "jpg", "vtt"]) expect(existsSync(path.join(VIDEOS, `${m.video_key}.${ext}`)), `${m.video_key}.${ext}`).toBe(true);
    expect(m.duration_s).toBeGreaterThanOrEqual(120);
    expect(m.duration_s).toBeLessThanOrEqual(420);
    expect(Math.abs(m.duration_s - manifest[m.video_key].seconds)).toBeLessThanOrEqual(2);
    expect(m.chapters?.length).toBeGreaterThan(0);
    expect(m.chapters?.[0].t).toBe(0);
    const vtt = readFileSync(path.join(VIDEOS, `${m.video_key}.vtt`), "utf8").split("\n");
    for (const line of vtt) if (line && !line.includes("-->") && line !== "WEBVTT" && !/^\d+$/.test(line)) expect(line.length).toBeLessThanOrEqual(110);
  });

  it("keeps every tour caption within 110 characters", () => {
    for (const t of tours) for (const s of t.steps) expect(s.caption.length, `${t.video}: ${s.caption}`).toBeLessThanOrEqual(110);
  });
});
