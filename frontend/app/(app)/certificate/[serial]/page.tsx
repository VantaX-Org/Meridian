import { CertificateVerify } from "@/ui/screens/learn/CertificateVerify";

export default async function Page({ params }: { params: Promise<{ serial: string }> }) {
  const { serial } = await params;
  return <CertificateVerify serial={decodeURIComponent(serial)} />;
}
