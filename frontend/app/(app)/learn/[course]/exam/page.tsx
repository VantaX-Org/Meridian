import { Exam } from "@/ui/screens/learn/Exam";

export default async function Page({ params }: { params: Promise<{ course: string }> }) {
  const { course } = await params;
  return <Exam code={course.toUpperCase()} />;
}
