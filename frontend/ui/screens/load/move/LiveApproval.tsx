"use client";

import { useState } from "react";
import { useCurrentUser } from "@/context/auth-context";
import { apiDetail, liveBlock, useDecideLiveApproval, useLiveApproval } from "@/lib/api/next/move";
import { RoleNote, useCan } from "@/lib/permissions";
import { t } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";
import { Button, Card, Input, StatTile } from "@/ui/kit";
import { when } from "../common";

/** Why the live buttons are off for this plan (null when they may be used), and the approval it came from. */
export function useLiveGate(planId: string) {
  const q = useLiveApproval(planId);
  const me = useCurrentUser()?.id;
  return { reason: q.isError ? t("The approval could not be read. Try again in a moment.") : liveBlock(q.data, me), query: q };
}

/** Four-eyes approval of a live move: the current decision, and Approve or Reject for a second user. */
export function LiveApprovalCard({ planId }: { planId: string }) {
  const { query: q } = useLiveGate(planId);
  const decide = useDecideLiveApproval(planId);
  const may = useCan()("approve");
  const me = useCurrentUser()?.id;
  const [comment, setComment] = useState("");
  const a = q.data;
  const preparer = !!a && !!me && a.prepared_by === me;
  const open = !!a && !a.decision;
  const byLine = a?.decision ? t("{who} on {when}", { who: a.decided_by_label ?? t("Unknown"), when: when(a.decided_at) }) : undefined;
  const status = !a ? t("Checking") : a.decision ? labelText(a.decision) : t("Waiting");
  const err = decide.error ? (apiDetail(decide.error) ?? t("The decision could not be saved. Nothing was changed.")) : null;
  const rejectNeedsComment = !comment.trim();
  return (
    <Card title={t("Second approval for the live load")} sub={t("A live load needs a second user to approve this plan and its current pre-flight. A new plan or pre-flight needs a new decision.")}>
      <div className="mx-col">
        <dl className="mx-tiles">
          <StatTile label={t("Prepared by")} value={a?.prepared_by_label || t("Unknown")} />
          <StatTile label={t("Decision on the current plan")} value={status} note={byLine ?? (open ? t("No decision matches the current plan and pre-flight") : undefined)} />
        </dl>
        {a?.comment ? <p className="mx-muted">{a.comment}</p> : null}
        {open && !preparer && may ? (
          <div className="mx-actions">
            <Input aria-label={t("Comment")} placeholder={t("Comment (needed to reject)")} value={comment} onChange={(e) => setComment(e.target.value)} />
            <Button variant="primary" disabled={decide.isPending} title={decide.isPending ? t("Working…") : undefined} onClick={() => decide.mutate({ decision: "approved", comment })}>{t("Approve live load")}</Button>
            <Button disabled={decide.isPending || rejectNeedsComment} title={rejectNeedsComment ? t("Write a comment to reject.") : decide.isPending ? t("Working…") : undefined} onClick={() => decide.mutate({ decision: "rejected", comment })}>{t("Reject live load")}</Button>
          </div>
        ) : null}
        {open && preparer ? <p className="mx-muted" role="status">{t("You prepared this plan, so a different user with approval rights must decide it.")}</p> : null}
        {open && !preparer && !may ? <RoleNote may={false} action="approve" /> : null}
        {open && !preparer && !may ? <p className="mx-muted">{t("Ask a user who can approve, other than {name}, to open this plan and decide.", { name: a?.prepared_by_label || t("the preparer") })}</p> : null}
        {err ? <p className="mx-field-e" role="alert">{err}</p> : null}
      </div>
    </Card>
  );
}

