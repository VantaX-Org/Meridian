import { CompareRoute } from "@/ui/screens/runs/CompareRoute";

export default async function Page({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const q = await searchParams;
  const one = (v: string | string[] | undefined) => (typeof v === "string" && v ? v : null);
  const list = (v: string | string[] | undefined) => (typeof v === "string" ? v.split(",").filter(Boolean) : undefined);
  return <CompareRoute a={one(q.a)} b={one(q.b)} runs={list(q.runs)} objects={list(q.objects)} />;
}
