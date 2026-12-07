import type { Metadata } from "next";
import { Brand } from "@/ui/screens/brand/Brand";

export const metadata: Metadata = {
  title: "Brand",
  description: "The Meridian mark, lockup, construction, favicon and colours",
};

export default function Page() {
  return <Brand />;
}
