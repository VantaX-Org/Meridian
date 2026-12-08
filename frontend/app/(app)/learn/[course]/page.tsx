import { CourseOverview } from "@/ui/screens/learn/CourseOverview";

export default async function Page({ params }: { params: Promise<{ course: string }> }) {
  const { course } = await params;
  return <CourseOverview code={course.toUpperCase()} />;
}
