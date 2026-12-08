import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import type { User } from "@/lib/api/v2/admin";
import { canAny, day, Facts, isAdminRole, isLastAdmin, Num, removeBlock, useSync } from "./common";

const u = (id: string, role: string, is_active = true) => ({ id, role, is_active }) as unknown as User;

describe("admin common helpers", () => {
  it("day shows Never for a missing or bad date", () => {
    expect(day(null)).toBe("Never");
    expect(day("not a date")).toBe("Never");
    expect(day("2026-03-04T10:00:00Z")).not.toBe("Never");
  });

  it("treats admin and platform_admin as administrators", () => {
    expect(isAdminRole(u("1", "admin"))).toBe(true);
    expect(isAdminRole(u("1", "platform_admin"))).toBe(true);
    expect(isAdminRole(u("1", "viewer"))).toBe(false);
  });

  it("blocks removing yourself and the last active administrator", () => {
    const a = u("a", "admin");
    const off = u("b", "admin", false);
    const s = u("c", "data_steward");
    expect(isLastAdmin(a, [a, off, s])).toBe(true);
    expect(removeBlock(a, [a, off, s], "c")).toBe("last-admin");
    expect(removeBlock(s, [a, s], "c")).toBe("self");
    expect(removeBlock(a, [a, u("d", "platform_admin")], "c")).toBeNull();
  });

  it("canAny is true when one permission is held", () => {
    const can = (p: string) => p === "export";
    expect(canAny(can, ["manage_users", "export"])).toBe(true);
    expect(canAny(can, ["manage_users"])).toBe(false);
  });

  it("Facts lists labels with values and Num reports numbers", () => {
    const onChange = vi.fn();
    render(<><Facts items={[["Owner", "Demo Admin"]]} /><Num label="Days" value={3} onChange={onChange} /></>);
    expect(screen.getByText("Owner")).toBeTruthy();
    expect(screen.getByText("Demo Admin")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Days"), { target: { value: "7" } });
    expect(onChange).toHaveBeenCalledWith(7);
  });

  it("useSync copies a new source once and skips null", () => {
    function Probe({ src }: { src: string | null }) {
      const [v, setV] = useState("empty");
      useSync(src, setV);
      return <p>{v}</p>;
    }
    const { rerender } = render(<Probe src={null} />);
    expect(screen.getByText("empty")).toBeTruthy();
    rerender(<Probe src="loaded" />);
    expect(screen.getByText("loaded")).toBeTruthy();
  });
});
