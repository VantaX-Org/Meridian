"use client";

import { pdfProbe, certificatePdfUrl, type MyCertificate } from "@/lib/api/v2/academy";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import type { Crumb } from "@/ui/kit";
import { useToast } from "@/ui/kit";

/** Home, Learning, then whatever the screen adds. */
export function useLearnCrumbs(): (...tail: Crumb[]) => Crumb[] {
  const fx = useFixture();
  return (...tail) => [{ label: t("Home"), href: withFixture("/", fx) }, { label: t("Learning"), href: withFixture("/learn", fx) }, ...tail];
}

/** The lower-case URL part of a course code. */
export const courseOf = (moduleKey: string): string => moduleKey.split("-").slice(0, 2).join("-");

/** Download and copy-link actions for a certificate. The PDF may answer 501 until it is built: say so, do not fail silently. */
export function useCertActions() {
  const toast = useToast();
  return {
    download: async (c: Pick<MyCertificate, "id">) => {
      try { await pdfProbe(c.id); window.open(certificatePdfUrl(c.id), "_blank", "noopener"); }
      catch { toast(t("The PDF is not ready yet. Try again later."), "bad"); }
    },
    copy: async (c: Pick<MyCertificate, "serial">) => {
      try { await navigator.clipboard.writeText(`${window.location.origin}/certificate/${c.serial}`); toast(t("Link copied."), "good"); }
      catch { toast(t("The link could not be copied."), "bad"); }
    },
  };
}
