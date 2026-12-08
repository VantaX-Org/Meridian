import { ModulePlayer } from "@/ui/screens/learn/ModulePlayer";

export default async function Page({ params }: { params: Promise<{ course: string; module: string }> }) {
  const { course, module } = await params;
  return <ModulePlayer code={course.toUpperCase()} moduleKey={module} />;
}
