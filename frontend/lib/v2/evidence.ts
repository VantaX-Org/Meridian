"use client";

import { useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { useFixture } from "@/lib/api/v2/fixture";
import { getSystemsExtended } from "@/lib/api/v2/runs";
import { systemSlug } from "./score";

/** Systems that hold change documents and open items: ABAP systems, not SuccessFactors, Concur or Ariba. */
const ABAP = (type: string) => type !== "successfactors" && type !== "concur" && type !== "ariba";

/** The system the evidence screens read: the one the scope bar chose (`?system=`), else the first connected ABAP system. Empty while unknown. */
export function useEvidenceSystem(): string {
  const fx = useFixture();
  const slug = useSearchParams()?.get("system") ?? "";
  const list = useQuery({ queryKey: ["v2", "evidence-systems", fx], queryFn: getSystemsExtended, staleTime: 60_000, retry: false });
  const all = list.data ?? [];
  return (slug ? all.find((s) => systemSlug(s.name) === slug) : undefined)?.id ?? all.find((s) => ABAP(s.system_type))?.id ?? "";
}
