"use client";

import { ReadingTextCard } from "@/ui/screens/object-tabs/AttributesCard";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import {
  askFactGraph, getEngineDrivers, getEngineRecord, getFactForesight, getRecordSends, getStanding, getToLearn, searchFacts, teachTerm,
  type EngineFeature, type EngineOffReason, type EngineStatus, type FactGraph, type FactProof, type StandingStatus,
} from "@/lib/api/v2/aletheia-engine";
import { useFixture } from "@/lib/api/v2/fixture";
import { formatInt } from "@/lib/format";
import { useEngineStatus } from "@/lib/v2/admin-queries";
import { t } from "@/lib/v2/i18n";
import { moduleText } from "@/lib/v2/labels";
import { Button, Card, Code, DataTable, Field, Input, StatTile } from "@/ui/kit";
import { useCan } from "@/ui/screens/admin/common";
import { Row, Sec, day, when, useAct } from "./shared";

const off = (r?: EngineOffReason) => ({
  too_few_runs: t("Too few runs to learn from yet."), not_configured: t("The engine is not set up."), unreachable: t("The engine cannot be reached."),
  no_token: t("The engine has no access token."), licence_invalid: t("The engine licence is not valid."), engine_error: t("The engine returned an error."),
  engine_upgrade_needed: t("This needs a newer engine than the one installed."), not_applicable: t("The engine has no reading for this."),
}[r ?? "engine_error"]);

const FEATURE: Record<EngineFeature, () => string> = {
  standing: () => t("Standing answers, checked again on each extract"),
  foresight: () => t("Answers likely to change"),
  to_learn: () => t("Terms to teach"),
  teach: () => t("Teaching the engine a term"),
  record: () => t("The engine's record of what it said"),
  calibration: () => t("Confidence backed by the engine's track record"),
  model_proposals: () => t("Surprises checked against the data and kept as facts"),
};

/** Which engine features this install can use: the ones added after engine 1.8.0 light up once a newer engine runs. */
function Features({ s }: { s?: EngineStatus }) {
  const rows = Object.entries(s?.features ?? {}) as [EngineFeature, boolean | null][];
  if (!s?.live || rows.length === 0) return null;
  const note = s.contract === "next" ? t("The engine offers every feature Meridian uses.")
    : s.contract === "1.8.0" ? t("The engine runs 1.8.0. The features marked below light up once a newer engine is installed.")
      : t("The engine did not say which features it offers.");
  return (
    <Card title={t("Engine features")} sub={note}>
      <DataTable label={t("Engine features")} rows={rows} rowKey={([k]) => k} height={240}
        columns={[
          { key: "f", label: t("Feature"), render: ([k]) => FEATURE[k]?.() ?? k },
          { key: "s", label: t("State"), render: ([, v]) => v === true ? t("Offered") : v === false ? t("Needs a newer engine") : t("Unknown") },
        ]} />
    </Card>
  );
}

/** Confidence and coverage of one answer, and the engine's track record for answers of its kind when it has one. */
export function proofLine(p: FactProof): string {
  const parts = [t("Confidence {c}%, coverage {v}%", { c: Math.round((p.confidence ?? 0) * 100), v: Math.round((p.epistemic_coverage?.ratio ?? 0) * 100) })];
  const tr = p.calibration?.track_record;
  if (tr && tr.confirmed + tr.falsified > 0) parts.push(t("Answers of this kind were right {n} of {m} times", { n: tr.confirmed, m: tr.confirmed + tr.falsified }));
  if (p.shelf_life?.expected_days != null) parts.push(t("Expected to hold about {d} days.", { d: p.shelf_life.expected_days }));
  return parts.join(". ");
}

export function Engine() {
  const q = useEngineStatus();
  const fx = useFixture();
  const drv = useQuery({ queryKey: ["v2", "engine-drivers", fx], queryFn: getEngineDrivers, retry: false });
  const s = q.data;
  const d = drv.data;
  const counters = Object.entries(s?.usage?.counters ?? {});
  return (
    <Sec title={t("Aletheia engine")} scope="engine" q={[q]} context={s?.version ? t("Version {v}", { v: s.version }) : undefined}
      facts={[s?.live ? t("The engine is live.") : t("The engine is not live.")]}>
      <dl className="mx-tiles">
        <StatTile label={t("State")} value={s?.live ? t("Connected") : s?.configured ? t("Not reachable") : t("Not set up")} note={t("Link to the Aletheia engine")} />
        <StatTile label={t("Access token")} value={s?.token_set ? t("Set") : t("Missing")} note={t("Token Meridian sends to the engine")} />
        <StatTile label={t("Licence")} value={s?.licence?.valid ? t("Valid") : s?.licence?.licensed === false ? t("Not configured") : t("Not valid")} note={s?.licence?.expires ? t("Expires {d}", { d: day(s.licence.expires) }) : s?.licence?.reason ?? undefined} />
        <StatTile label={t("Tenant")} value={s?.tenant ?? ""} note={t("Tenant this install uses on the engine")} />
      </dl>
      {counters.length > 0 && (
        <Card title={t("Usage")}>
          <DataTable label={t("Engine usage")} rows={counters} rowKey={([k]) => k} height={200}
            columns={[{ key: "k", label: t("Counter"), render: ([k]) => <Code code={k} /> }, { key: "v", label: t("Count"), align: "end", render: ([, v]) => String(v) }]} />
        </Card>
      )}
      <Card title={t("Normal ranges")} sub={t("Learned from the run history. Only scores and counts reach the engine.")}>
        {!d?.available ? <p className="mx-muted">{off(d?.reason)}</p> : (
          <DataTable label={t("Normal ranges")} rows={d.ranges ?? []} rowKey={(r) => r.metric} height={260}
            columns={[
              { key: "m", label: t("Measure"), render: (r) => <Code code={r.metric} description={d.labels[r.metric]} /> },
              { key: "lo", label: t("Low"), align: "end", render: (r) => String(r.low ?? "") },
              { key: "hi", label: t("High"), align: "end", render: (r) => String(r.high ?? "") },
              { key: "now", label: t("Latest"), align: "end", render: (r) => `${r.latest ?? ""}${r.outside ? ` (${t("outside range")})` : ""}` },
            ]} />
        )}
      </Card>
      {d?.available && (d.links ?? []).length > 0 && (
        <Card title={t("Lead and lag links")}>
          <DataTable label={t("Lead and lag links")} rows={d.links ?? []} rowKey={(r) => `${r.source}>${r.target}`} height={220}
            columns={[
              { key: "s", label: t("Leads"), render: (r) => <Code code={r.source} description={d.labels[r.source]} /> },
              { key: "t", label: t("Follows"), render: (r) => <Code code={r.target} description={d.labels[r.target]} /> },
              { key: "lag", label: t("Lag (runs)"), align: "end", render: (r) => String(r.lag ?? "") },
              { key: "c", label: t("Correlation"), align: "end", render: (r) => String(r.correlation ?? "") },
            ]} />
        </Card>
      )}
      <Features s={s} />
      <ReadingTextCard />
      <FactGraphCards />
    </Sec>
  );
}

const STATUS: Record<StandingStatus, () => string> = {
  stands: () => t("Stands"), revised: () => t("Revised"), withdrawn: () => t("Withdrawn"), live: () => t("Live again"), unchecked: () => t("Not checked"),
};

/** Why a fact-graph card is empty, and how many items were left out because they name an object the caller is not assigned. */
function Note<T>({ r }: { r?: FactGraph<T> }) {
  if (!r) return null;
  if (!r.available) return <p className="mx-muted">{off(r.reason ?? undefined)}</p>;
  return r.withheld > 0 ? <p className="mx-muted">{t("{n} left out: they name an object you are not assigned.", { n: r.withheld })}</p> : null;
}

/**
 * The engine's fact graph over the records each run sends to the self-hosted sidecar. Records never go to an external
 * model; every list is filtered to the objects the caller is assigned (SuccessFactors and HCM only for assigned users).
 */
export function FactGraphCards() {
  const fx = useFixture();
  const can = useCan()("manage_rules");
  const rec = useQuery({ queryKey: ["v2", "fact-records", fx], queryFn: getRecordSends, retry: false });
  const st = useQuery({ queryKey: ["v2", "fact-standing", fx], queryFn: getStanding, retry: false });
  const fs = useQuery({ queryKey: ["v2", "fact-foresight", fx], queryFn: () => getFactForesight(7), retry: false });
  const ln = useQuery({ queryKey: ["v2", "fact-learn", fx], queryFn: getToLearn, retry: false });
  const rc = useQuery({ queryKey: ["v2", "fact-record", fx], queryFn: () => getEngineRecord(7), retry: false });
  const [q, setQ] = useState("");
  const [asked, setAsked] = useState("");
  const chat = useQuery({ queryKey: ["v2", "fact-chat", asked, fx], queryFn: () => askFactGraph(asked), enabled: asked !== "", retry: false });
  const hits = useQuery({ queryKey: ["v2", "fact-search", asked, fx], queryFn: () => searchFacts(asked), enabled: asked !== "", retry: false });
  const [term, setTerm] = useState("");
  const [attr, setAttr] = useState("");
  const { run, busy } = useAct("engine");
  const teach = async () => {
    const r = await run(() => teachTerm({ term: term.trim(), attribute: attr.trim() }), t("Term taught to the engine."));
    if (r) { setTerm(""); setAttr(""); void ln.refetch(); }
  };
  const recs = rec.data?.result;
  const proof = chat.data?.result;
  return (
    <>
      <Card title={t("Records sent to the engine")} sub={t("Each run sends its records to Meridian's own engine sidecar, never to an external model.")}>
        <Note r={rec.data} />
        {recs && (
          <DataTable label={t("Records sent to the engine")} rows={recs.objects} rowKey={(r) => r.module} height={220}
            columns={[
              { key: "m", label: t("Object"), render: (r) => <Code code={r.module} description={moduleText(r.module)} /> },
              { key: "v", label: t("Run"), render: (r) => <Code code={r.version_id} /> },
              { key: "n", label: t("Records"), align: "end", render: (r) => formatInt(r.records) },
              { key: "d", label: t("Run date"), render: (r) => day(r.run_at) },
              { key: "w", label: t("Sent"), render: (r) => when(r.written_at) },
            ]} />
        )}
        {recs && recs.switched_off.length > 0 && (
          <p className="mx-muted">{t("Switched off: {list}", { list: recs.switched_off.map((m) => moduleText(m)).join(", ") })}</p>
        )}
      </Card>
      <Card title={t("Standing answers")} sub={t("Earlier answers, checked again on each new extract. An answer whose facts moved is revised or withdrawn.")}>
        <Note r={st.data} />
        {st.data?.result && (
          <DataTable label={t("Standing answers")} rows={st.data.result.answers} rowKey={(r) => `${r.query}|${r.said_at}`} height={240}
            columns={[
              { key: "q", label: t("Question"), render: (r) => r.query },
              { key: "s", label: t("Status"), render: (r) => STATUS[r.status]?.() ?? r.status },
              { key: "was", label: t("Was"), render: (r) => r.was ?? "" },
              { key: "now", label: t("Now"), render: (r) => r.answer ?? "" },
              { key: "why", label: t("Facts that moved"), render: (r) => (r.moved ?? []).join(", ") },
            ]} />
        )}
      </Card>
      <Card title={t("Answers at risk")} sub={t("Standing answers likely to change in the next 7 days, from how often their facts moved before.")}>
        <Note r={fs.data} />
        {fs.data?.result && (
          <DataTable label={t("Answers at risk")} rows={fs.data.result.at_risk} rowKey={(r) => r.query} height={200}
            columns={[
              { key: "q", label: t("Question"), render: (r) => r.query },
              { key: "a", label: t("Answer now"), render: (r) => r.answer ?? "" },
              { key: "r", label: t("Chance it changes"), align: "end", render: (r) => `${Math.round(r.risk * 100)}%` },
            ]} />
        )}
        {fs.data?.result && fs.data.result.unrated.length > 0 && (
          <p className="mx-muted">{t("{n} answers are watched for too short a time to rate.", { n: fs.data.result.unrated.length })}</p>
        )}
      </Card>
      <Card title={t("Ask the fact graph")} sub={t("Answers come with the facts they rest on. An answer that rests on an object you are not assigned is withheld.")}>
        <form onSubmit={(e) => { e.preventDefault(); setAsked(q.trim()); }}>
          <Row>
            <Field label={t("Question")}><Input value={q} maxLength={500} onChange={(e) => setQ(e.target.value)} /></Field>
            <div><Button variant="primary" type="submit" disabled={q.trim() === ""} title={q.trim() === "" ? t("Type a question first.") : undefined}>{t("Ask")}</Button></div>
          </Row>
        </form>
        <Note r={chat.data} />
        {proof?.withheld && <p className="mx-muted">{t("The answer is withheld: it rests on an object you are not assigned.")}</p>}
        {proof && !proof.withheld && !proof.answer && proof.calibration?.refused && (
          <p className="mx-muted">{t("The engine declined to answer: answers of this kind have been wrong too often.")}</p>
        )}
        {proof?.answer && (
          <>
            <p>{proof.answer}</p>
            <p className="mx-muted">{proofLine(proof)}</p>
          </>
        )}
        {proof && proof.facts_retrieved.length > 0 && (
          <DataTable label={t("Evidence")} rows={proof.facts_retrieved} rowKey={(f) => f.fact_id} height={200}
            columns={[
              { key: "e", label: t("Entity"), render: (f) => f.entity },
              { key: "a", label: t("Attribute"), render: (f) => <Code code={f.attribute} /> },
              { key: "v", label: t("Value"), align: "end", render: (f) => String(f.value ?? "") },
              { key: "s", label: t("Source"), render: (f) => t("{s} v{v}", { s: f.source, v: f.version ?? "" }) },
              { key: "d", label: t("Verified"), render: (f) => day(f.verified_at) },
            ]} />
        )}
        {hits.data?.result && hits.data.result.results.length > 0 && (
          <DataTable label={t("Matching facts")} rows={hits.data.result.results} rowKey={(h) => h.id} height={160}
            columns={[
              { key: "l", label: t("Matching facts"), render: (h) => h.label ?? h.id },
              { key: "k", label: t("Kind"), render: (h) => h.kind ?? "" },
            ]} />
        )}
      </Card>
      <Card title={t("The engine's record")} sub={t("What the engine stands behind and what it took back when the facts moved. Every entry is in its hash-chained ledger.")}>
        <Note r={rc.data} />
        {rc.data?.result && (
          <>
            <p className="mx-muted">{t("{n} ledger entries, head {h}. Checked again {c} times.", { n: formatInt(rc.data.result.ledger.entries), h: rc.data.result.ledger.head, c: formatInt(rc.data.result.looks.count) })}</p>
            {rc.data.result.retractions.length === 0 ? <p className="mx-muted">{t("Nothing taken back yet.")}</p> : (
            <DataTable label={t("Taken back")} rows={rc.data.result.retractions} rowKey={(r) => String(r.seq)} height={200}
              columns={[
                { key: "q", label: t("Question"), render: (r) => r.query },
                { key: "s", label: t("Status"), render: (r) => STATUS[r.status]?.() ?? r.status },
                { key: "was", label: t("Was"), render: (r) => r.was ?? "" },
                { key: "now", label: t("Now"), render: (r) => r.answer ?? "" },
                { key: "why", label: t("Facts that moved"), render: (r) => r.moved.join(", ") },
              ]} />
            )}
          </>
        )}
      </Card>
      <Card title={t("Terms to teach")} sub={t("Words people asked about that the engine could not answer, and how many questions teaching each would answer.")}>
        <Note r={ln.data} />
        {ln.data?.result && (
          <DataTable label={t("Terms to teach")} rows={ln.data.result.learn} rowKey={(r) => r.term} height={180}
            columns={[
              { key: "t", label: t("Term"), render: (r) => r.term },
              { key: "q", label: t("Questions"), align: "end", render: (r) => String(r.questions) },
              { key: "u", label: t("Would answer"), align: "end", render: (r) => String(r.unlocks ?? "") },
              { key: "x", label: t("Example"), render: (r) => r.example ?? "" },
            ]} />
        )}
        {can && (
          <form onSubmit={(e) => { e.preventDefault(); void teach(); }}>
            <Row>
              <Field label={t("Term")}><Input value={term} maxLength={80} onChange={(e) => setTerm(e.target.value)} /></Field>
              <Field label={t("Attribute it means")} hint={t("A field the engine holds, such as MARC.WERKS.")}><Input value={attr} maxLength={120} onChange={(e) => setAttr(e.target.value)} /></Field>
              <div><Button variant="primary" type="submit" disabled={busy || !term.trim() || !attr.trim()} title={busy ? t("Working…") : !term.trim() || !attr.trim() ? t("Type a term and the attribute it means first.") : undefined}>{t("Teach")}</Button></div>
            </Row>
          </form>
        )}
      </Card>
    </>
  );
}
