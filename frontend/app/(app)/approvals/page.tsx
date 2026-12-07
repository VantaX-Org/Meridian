import { Approvals } from "@/ui/screens/work/Approvals";
import { StewardshipHub } from "@/ui/screens/people/StewardshipHub";

/** The batch list and its detail are the default; the stewardship hub opens with ?view=stewardship. */
export default async function Page({ searchParams }: { searchParams: Promise<Record<string, string | undefined>> }) {
  return (await searchParams).view === "stewardship" ? <StewardshipHub /> : <Approvals />;
}
