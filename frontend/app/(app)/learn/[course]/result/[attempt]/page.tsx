import { ExamResult } from "@/ui/screens/learn/ExamResult";

export default async function Page({ params }: { params: Promise<{ course: string; attempt: string }> }) {
  const { course, attempt } = await params;
  return <ExamResult code={course.toUpperCase()} attemptId={attempt} />;
}
