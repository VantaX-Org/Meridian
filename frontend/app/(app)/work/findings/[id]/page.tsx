import { MobileFinding } from "@/ui/screens/mobile/MobileFinding";

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <MobileFinding id={id} />;
}
