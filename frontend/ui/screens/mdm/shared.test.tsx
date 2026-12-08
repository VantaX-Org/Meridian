import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { codeText, DEFAULT_DOMAIN, domainLabel, domainOptions, DomainSelect, keyText, pct, show, statusLabel } from "./shared";

describe("master data formatters", () => {
  it("formats shares, values and keys", () => {
    expect(pct(0.456)).toBe("46%");
    expect(pct(46, false)).toBe("46%");
    expect(pct(null)).toBe("n/a");
    expect(show(null)).toBe("");
    expect(show("")).toBe("");
    expect(show(0)).toBe("0");
    expect(show({ a: 1 })).toBe('{"a":1}');
    expect(keyText("MATNR=000123")).toBe("123");
    expect(keyText("0")).toBe("0");
  });

  it("names statuses and codes, and keeps unknown ones as they came", () => {
    expect(statusLabel("golden")).toBe("Golden");
    expect(statusLabel("pending_review")).toBe("Pending review");
    expect(statusLabel("odd")).toBe("odd");
    expect(codeText("applied")).toBe("Written to SAP");
    expect(codeText("do_not_match")).toBe("Cannot link");
    expect(codeText("odd_code")).toBe("odd_code");
    expect(codeText(null)).toBe("");
  });

  it("lists the objects and labels them", () => {
    expect(domainOptions().map((o) => o.value)).toContain(DEFAULT_DOMAIN);
    expect(domainLabel("sd_customer_master")).toBe("Customer master");
    expect(domainLabel("other")).toBe("other");
  });

  it("reports the chosen object", () => {
    const onChange = vi.fn();
    render(<DomainSelect value={DEFAULT_DOMAIN} onChange={onChange} />);
    fireEvent.change(screen.getByLabelText("Object"), { target: { value: "employee_central" } });
    expect(onChange).toHaveBeenCalledWith("employee_central");
  });
});
