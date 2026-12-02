import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { FieldChip, fieldCode } from "./FieldChip";
import { Toggle } from "./Field";
import { originLabel } from "@/ui/screens/load/Maps";

describe("FieldChip", () => {
  it("shows code and description, with one TABLE.FIELD separator", () => {
    render(<FieldChip code="MARA-MEINS" description="Base unit of measure" />);
    expect(screen.getByText("MARA.MEINS").tagName).toBe("CODE");
    expect(screen.getByText("Base unit of measure")).toBeTruthy();
  });

  it("leaves codes that are not TABLE-FIELD alone", () => {
    expect(fieldCode("MARA.MATNR")).toBe("MARA.MATNR");
    expect(fieldCode("KMT-ZA-01")).toBe("KMT-ZA-01");
    expect(fieldCode("person-id")).toBe("person-id");
  });
});

describe("copy and casing", () => {
  it("names mapping origins in words with SAP in capitals", () => {
    expect(originLabel("identity")).toBe("Same field");
    expect(originLabel("sap_standard")).toBe("SAP standard");
    expect(originLabel("steward")).toBe("Steward");
    expect(originLabel(null)).toBe("");
  });

  it("a toggle under a column header keeps its label for screen readers only", () => {
    render(<Toggle hideLabel label="Confirmed MARA.MTART" checked={false} onChange={() => undefined} />);
    expect(screen.getByText("Confirmed MARA.MTART").className).toBe("mx-sr");
    expect(screen.getByRole("switch", { name: "Confirmed MARA.MTART" }) ?? null).toBeTruthy();
  });
});
