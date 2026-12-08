import { describe, expect, it } from "vitest";
import { render } from "@testing-library/react";
import { formatModuleName } from "@/lib/format";
import { ObjChip } from "./ObjChip";

describe("ObjChip", () => {
  it("shows the plain name of the object", () => {
    const { container } = render(<ObjChip code="material_master" />);
    expect(container.textContent).toContain(formatModuleName("material_master"));
  });

  it("keeps the code beside the name when they differ", () => {
    const { container } = render(<ObjChip code="fi_gl" />);
    expect(container.querySelector("code")?.textContent).toContain("fi_gl");
  });
});
