"use client";

import { useQuery } from "@tanstack/react-query";
import { getMergeImpact } from "@/lib/api/v2/key-forecast";
import { useFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";

/** In a merge confirmation: where the merge crosses systems and an open key forecast maps the numbers. Nothing shows when it does not, or when the read fails. */
export function MergeImpact({ domain, survivor, merged }: { domain: string; survivor: string; merged: string }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["v2", "merge-impact", domain, survivor, merged, fx], queryFn: () => getMergeImpact({ domain, survivor, merged }), staleTime: 15000, retry: false });
  const hits = q.data?.cross_system ? q.data.scenarios : [];
  if (!hits.length) return null;
  return (
    <ul className="mx-col" role="status">
      {hits.map((s) => <li key={s.id}>{t("This merge maps {source} to {target} in the forecast {name}.", { source: s.source_key, target: s.target_key, name: s.name })}</li>)}
    </ul>
  );
}
