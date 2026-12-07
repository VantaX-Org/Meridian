import { describe, expect, it } from "vitest";
import { fixtureResponse } from "./index";
import type { Profile } from "../profile";

const RUN = "d3229ded-0708-4967-9dfb-1b7f4fada953";

describe("per-run profile fixture", () => {
  it("answers the system-scoped route the same as the plain route", () => {
    const plain = fixtureResponse<Profile>(`/versions/${RUN}/profile`, { object: "material_master" });
    const scoped = fixtureResponse<Profile>(`/systems/sys-x/versions/${RUN}/profile`, { object: "material_master" });
    expect(scoped.tables.length).toBeGreaterThan(0);
    expect(scoped.tables.map((x) => x.table)).toEqual(plain.tables.map((x) => x.table));
  });
});
