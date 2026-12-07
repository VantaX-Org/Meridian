import { MobileApprove } from "@/ui/screens/mobile/MobileApprove";

export default async function Page({ params }: { params: Promise<{ batch: string }> }) {
  const { batch } = await params;
  return <MobileApprove batch={batch} />;
}
