"use client";

/** The key that signs evidence packs: its fingerprint, when it was made, and Rotate. Packs signed before a rotation still verify with the retired key. */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { errorSentence } from "@/lib/api/v2/client";
import { useFixture } from "@/lib/api/v2/fixture";
import { downloadPublicKey, listKeys, rotateKey } from "@/lib/api/v2/evidence";
import { t } from "@/lib/v2/i18n";
import { Button, Card, Code, Confirm, EmptyState, ErrorState, Skeleton, useToast } from "@/ui/kit";
import { Facts, day, useCan } from "../common";

export function SigningKey() {
  const fx = useFixture();
  const can = useCan();
  const qc = useQueryClient();
  const toast = useToast();
  const [ask, setAsk] = useState(false);
  const q = useQuery({ queryKey: ["v2", "admin", fx, "signing-keys"], queryFn: listKeys, retry: false });
  const rotate = useMutation({ mutationFn: rotateKey, onSuccess: () => { toast(t("A new signing key is active."), "good"); void qc.invalidateQueries({ queryKey: ["v2", "admin"] }); void qc.invalidateQueries({ queryKey: ["ui", "load"] }); }, onError: (e) => toast(errorSentence(e, t("The key could not be rotated.")), "bad") });
  const dl = useMutation({ mutationFn: (id: string) => downloadPublicKey(id), onError: (e) => toast(errorSentence(e, t("The public key could not be downloaded.")), "bad") });
  const key = q.data?.items.find((k) => k.active);
  const edit = can("manage_settings");
  return (
    <Card title={t("Signing key")} sub={t("Signs the evidence pack of each load file")}>
      {q.isLoading ? <Skeleton lines={3} label={t("Loading the signing key")} /> : q.isError ? <ErrorState heading={t("The signing key could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} /> : !key ? (
        <EmptyState heading={t("No signing key yet")} body={t("A key is made the first time an evidence pack is signed.")} />
      ) : (
        <>
          <Facts items={[
            [t("Fingerprint"), <Code key="f" wrap code={key.fingerprint} description={t("Record this somewhere outside this system")} />],
            [t("Algorithm"), key.algorithm],
            [t("Created"), day(key.created_at)],
            [t("Retired keys"), String(q.data?.items.filter((k) => !k.active).length ?? 0)],
          ]} />
          <div className="mx-links">
            <Button variant="secondary" disabled={dl.isPending} title={dl.isPending ? t("Working…") : undefined} onClick={() => dl.mutate(key.id)}>{t("Download public key")}</Button>
            <Button variant="primary" disabled={!edit || rotate.isPending} title={edit ? undefined : t("Your role cannot change settings.")} onClick={() => setAsk(true)}>{t("Rotate")}</Button>
          </div>
        </>
      )}
      <Confirm open={ask} title={t("Rotate the signing key?")} confirmLabel={t("Rotate")} cancelLabel={t("Cancel")} onCancel={() => setAsk(false)} onConfirm={() => { setAsk(false); rotate.mutate(); }}>
        {t("Packs signed before the rotation still verify with the retired key.")}
      </Confirm>
    </Card>
  );
}
