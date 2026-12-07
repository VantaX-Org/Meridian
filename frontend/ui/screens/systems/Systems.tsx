"use client";

import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useFixture, withFixture } from "@/lib/api/v2/fixture";
import { deleteSystem } from "@/lib/api/v2/sys";
import { runKeys, useSystemsExtended } from "@/lib/v2/runs-queries";
import { useV2Session } from "@/lib/v2/hooks";
import { t, useInterfaceLang } from "@/lib/v2/i18n";
import type { SAPSystemExtended } from "@/types/api";
import { Button, Confirm, EmptyState, ErrorState, KpiStrip, Search, Skeleton, useAletheiaScope, useToast } from "@/ui/kit";
import { SetupHead } from "@/ui/screens/setup/SetupHead";
import { NoMatch } from "@/ui/kit/DStates";
import "./systems.css";
import { SystemCards } from "./SystemCards";
import { ConfigLandscapeCard } from "./LandscapeConfig";
import { errMsg, staleSync, when } from "./shared";

/** Counts above the system list: how many are connected, how many answer, which need attention and when data last arrived. */
export function SystemTiles({ systems }: { systems: SAPSystemExtended[] }) {
  const targets = systems.filter((s) => s.role === "target").length;
  const healthy = systems.filter((s) => s.health_status === "healthy" && !staleSync(s.health_status, s.last_sync_at)).length;
  const attention = systems.filter((s) => (s.health_status && s.health_status !== "healthy" && s.health_status !== "unknown") || staleSync(s.health_status, s.last_sync_at));
  const last = systems.map((s) => s.last_sync_at).filter((d): d is string => !!d).sort().at(-1) ?? null;
  return (
    <KpiStrip label={t("System summary")} cells={[
      { label: t("Connected systems"), value: systems.length, note: t("{s} sources and {t} targets", { s: systems.length - targets, t: targets }) },
      { label: t("Healthy systems"), value: healthy, note: t("Answered their last connection test") },
      { label: t("Systems that need attention"), value: attention.length, note: attention.length ? attention.map((s) => s.name).join(", ") : t("No system is failing or behind on sync") },
      { label: t("Latest sync"), value: when(last), note: t("Most recent extraction across all systems") },
    ]} />
  );
}

export function Systems() {
  useInterfaceLang();
  const fx = useFixture();
  const href = (p: string) => withFixture(p, fx);
  const q = useSystemsExtended();
  const qc = useQueryClient();
  const toast = useToast();
  const me = useV2Session();
  const [find, setFind] = useState("");
  const [drop, setDrop] = useState<SAPSystemExtended | null>(null);
  const systems = useMemo(() => q.data ?? [], [q.data]);
  const rows = useMemo(() => systems.filter((s) => `${s.name} ${s.host ?? ""} ${s.system_type}`.toLowerCase().includes(find.trim().toLowerCase())), [systems, find]);
  const manage = me.can("manage_systems");
  const attention = systems.filter((x) => (x.health_status && x.health_status !== "healthy" && x.health_status !== "unknown") || staleSync(x.health_status, x.last_sync_at));

  useAletheiaScope({
    key: "systems",
    label: t("Asking about your systems"),
    suggestions: [t("Which system needs attention?"), t("When did each system last sync?")],
    answer: (prompt) => {
      const bad = systems.filter((s) => s.health_status && s.health_status !== "healthy" && s.health_status !== "unknown");
      if (prompt === t("Which system needs attention?")) {
        return { text: bad.length ? t("{n} systems need attention: {names}.", { n: bad.length, names: bad.map((s) => s.name).join(", ") }) : t("Every tested system is healthy.") };
      }
      return { text: systems.map((s) => `${s.name}: ${when(s.last_sync_at)}`).join("; ") || t("No system is connected yet.") };
    },
  });

  const remove = async () => {
    const s = drop;
    if (!s) return;
    setDrop(null);
    try {
      await deleteSystem(s.id);
      toast(t("{name} was removed.", { name: s.name }), "good");
      await qc.invalidateQueries({ queryKey: runKeys.systems(fx) });
    } catch (e) { toast(errMsg(e), "bad"); }
  };

  if (q.isLoading) return <Skeleton lines={8} label={t("Loading your systems")} />;
  if (q.isError) return <ErrorState heading={t("Your systems could not be loaded")} retryLabel={t("Try again")} onRetry={() => void q.refetch()} />;

  return (
    <>
      <SetupHead at="systems" crumb={t("Systems and connectivity")}
        headline={systems.length === 0 ? t("No system is connected yet.") : attention.length === 0 ? t("{n} systems connected, and every one answers.", { n: systems.length }) : t("{n} systems connected, {m} need attention.", { n: systems.length, m: attention.length })}
        lead={t("Each system is read by Meridian through its own connection. Test it, sync it, or pair it as a target here.")}
        actions={manage ? <Button variant="primary" href={href("/s/new")} title={t("Connect a new SAP or SuccessFactors system")}>{t("Connect a system")}</Button> : null}
      />
      {systems.length === 0 ? (
        <EmptyState heading={t("No system is connected")} body={t("Connect your first SAP system to extract data and measure its quality.")} action={manage ? <Button variant="primary" href={href("/s/new")}>{t("Connect a system")}</Button> : undefined} />
      ) : (
        <div className="mx-col">
          <SystemTiles systems={systems} />
          <div className="sy-find"><Search value={find} onChange={setFind} label={t("Search systems")} clearLabel={t("Clear search")} placeholder={t("Name, host or type")} /></div>
          {rows.length ? <SystemCards systems={rows} onRemove={setDrop} /> : <NoMatch onClear={() => setFind("")} />}
          <ConfigLandscapeCard />
        </div>
      )}
      <Confirm open={drop !== null} danger title={t("Remove {name}?", { name: drop?.name ?? "" })} confirmLabel={t("Remove system")} cancelLabel={t("Cancel")} onConfirm={() => void remove()} onCancel={() => setDrop(null)}>
        <p>{t("Its credentials and schedules are deleted. Extracted runs and findings stay.")}</p>
      </Confirm>
    </>
  );
}
