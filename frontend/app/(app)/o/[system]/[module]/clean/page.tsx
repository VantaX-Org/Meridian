import { CleanFlow } from "@/ui/screens/object/CleanFlow";

export default async function Page({ params }: { params: Promise<{ system: string; module: string }> }) {
  const { system, module } = await params;
  return <CleanFlow system={system} module={module} />;
}
