import { ObjectFlowboard } from "@/ui/screens/object/ObjectFlowboard";

export default async function Page({ params }: { params: Promise<{ system: string; module: string }> }) {
  const { system, module } = await params;
  return <ObjectFlowboard system={system} module={module} />;
}
