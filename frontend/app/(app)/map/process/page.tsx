import type { Metadata } from "next";
import { Process } from "@/ui/screens/move/Process";

export const metadata: Metadata = {
  title: "Process",
  description: "The discovered procure-to-pay flow with the data quality of every step on it",
};

export default function Page() {
  return <Process />;
}
