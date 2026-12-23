"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { errorSentence } from "@/lib/api/v2/client";
import { roleReason, useCan } from "@/lib/permissions";
import { Badge, Button, useSheet, useToast } from "@/ui/kit";
import { startReview, type StartableSource } from "@/lib/api/v2/rule-gate";
import { t } from "@/lib/v2/i18n";
import type { GateReview } from "@/lib/api/v2/rule-gate";
import { gateTone, gateWord } from "./gateText";

/** The sample review of one rule as a chip; it opens the review sheet when a review exists. */
export function GateChip({ review }: { review: GateReview | null }) {
  const sheet = useSheet();
  const chip = <Badge tone={review ? gateTone(review.status) : "neutral"}>{gateWord(review)}</Badge>;
  return review ? <Button variant="ghost" title={t("Open the sample review")} onClick={() => sheet.open("rule-gate-review", { id: review.id })}>{chip}</Button> : chip;
}

/** The Sample review cell: the chip when a review exists, else "Review a sample", which starts one and opens it. */
export function GateCell({ review, source, sourceRef }: { review: GateReview | null; source: StartableSource; sourceRef: string }) {
  const sheet = useSheet();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const go = useMutation({
    mutationFn: () => startReview(source, sourceRef),
    onSuccess: (r) => { void qc.invalidateQueries({ queryKey: ["rules", "gate"] }); sheet.open("rule-gate-review", { id: r.id }); },
    onError: (e) => toast(errorSentence(e, t("The sample review could not start.")), "bad"),
  });
  if (review) return <GateChip review={review} />;
  const ok = can("manage_rules");
  return <span><GateChip review={null} /> <Button variant="ghost" disabled={!ok || go.isPending} title={ok ? undefined : roleReason("manage_rules")} onClick={() => go.mutate()}>{t("Review a sample")}</Button></span>;
}
