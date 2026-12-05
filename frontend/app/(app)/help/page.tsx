import type { Metadata } from "next";
import { Help } from "@/ui/screens/help/Help";

export const metadata: Metadata = {
  title: "Help",
  description: "The Meridian guide: chapters, training recordings, what is new and whether the platform is working",
};

export default function Page() {
  return <Help />;
}
