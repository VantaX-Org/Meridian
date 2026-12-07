import type { Metadata } from "next";
import { JourneyMap } from "@/ui/screens/map/JourneyMap";

export const metadata: Metadata = {
  title: "Journey map",
  description: "Every screen in Meridian, grouped by who comes in and why, each one step from the clean cycle",
};

export default function Page() {
  return <JourneyMap />;
}
