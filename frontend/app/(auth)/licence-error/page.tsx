"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import { AuthFrame, AuthNote } from "@/ui/auth/AuthFrame";
import { Button, Skeleton } from "@/ui/kit";
import { getLicenceStatus, type LicenceStatus } from "@/lib/api/licence";
import { formatDate } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { labelText } from "@/lib/v2/labels";

/** Meridian HQ's address comes from the deployment's environment; without it there is no button, only the id to quote. */
const HQ_URL = process.env.NEXT_PUBLIC_MERIDIAN_HQ_URL;

/** Locks that mean Meridian HQ did not answer, not that it refused the licence (api/middleware/licence.py). */
const UNREACHABLE = new Set(["licence_unverified", "licence_server_cutoff"]);

/** The lock the API answered with (lib/api/client.ts sends it as ?reason=); none while prerendering. */
const readReason = () => new URLSearchParams(window.location.search).get("reason") ?? "";
const noSubscribe = () => () => {};

/**
 * Retry reloads the app from the root, which re-checks the licence and returns here if still invalid.
 * The licence status endpoint needs no sign-in, so the page says which licence it read and the id to quote.
 */
export default function LicenceErrorPage() {
  const [licence, setLicence] = useState<LicenceStatus | null>(null);
  // An unreachable HQ is not an invalid licence: the page says which of the two locked the app.
  const unreachable = UNREACHABLE.has(useSyncExternalStore(noSubscribe, readReason, () => ""));
  useEffect(() => {
    let live = true;
    void getLicenceStatus().then((l) => { if (live) setLicence(l ?? { valid: null, status: "checking" }); });
    return () => { live = false; };
  }, []);

  return (
    <AuthFrame title={t("Licence needed")} lead={t("Meridian is locked until the licence is renewed.")}>
      {unreachable ? (
        <AuthNote tone="danger" title={t("Meridian HQ could not be reached to validate the licence")}>
          {t("The server cannot reach the licence server, so features stay locked until it can. Ask your administrator to check the server's outbound access to Meridian HQ, then retry.")}
        </AuthNote>
      ) : (
        <AuthNote tone="danger" title={t("This licence is invalid or has expired")}>
          {t("Ask your administrator to renew it in Meridian HQ. Sign in again once it is renewed.")}
        </AuthNote>
      )}
      {licence === null ? (
        <Skeleton lines={3} label={t("Loading")} />
      ) : (
        <dl className="mx-auth-facts" aria-label={t("Licence")}>
          <dt>{t("Status")}</dt>
          <dd>{licence.status === "checking" ? t("Not validated yet") : labelText(licence.status)}</dd>
          <dt>{t("Expiry")}</dt>
          <dd>{licence.expiry_date ? formatDate(licence.expiry_date) : t("Not known")}</dd>
          <dt>{t("Deployment")}</dt>
          <dd>{licence.tenant_id ? <code className="mx-code">{licence.tenant_id}</code> : t("Not known yet")}</dd>
        </dl>
      )}
      {licence?.tenant_id ? <p className="mx-auth-meta">{t("Contact Meridian with this id.")}</p> : null}
      <div className="mx-auth-row">
        {HQ_URL ? (
          <a className="mx-btn" data-variant="secondary" href={HQ_URL} target="_blank" rel="noopener noreferrer">
            {t("Open Meridian HQ")}
          </a>
        ) : null}
        <Button variant="primary" onClick={() => window.location.replace(window.location.origin)}>
          {t("Retry")}
        </Button>
      </div>
    </AuthFrame>
  );
}
