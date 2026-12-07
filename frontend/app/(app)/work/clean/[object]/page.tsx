import { CleanCycle } from "@/ui/screens/clean/CleanCycle";

export default async function Page({ params }: { params: Promise<{ object: string }> }) {
  const { object } = await params;
  return <CleanCycle object={object} />;
}
