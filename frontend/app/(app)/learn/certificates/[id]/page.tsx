import { CertificateView } from "@/ui/screens/learn/CertificateView";

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <CertificateView id={id} />;
}
