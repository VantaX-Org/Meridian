import type { Metadata } from "next";
import { Lineage } from "@/ui/screens/move/Lineage";

export const metadata: Metadata = {
  title: "Lineage",
  description: "Follow a field from its table to the rules that read it and the processes it feeds",
};

export default function Page() {
  return <Lineage />;
}
