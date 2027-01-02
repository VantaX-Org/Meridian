"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { formatInt } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { roleReason, useCan } from "@/lib/permissions";
import { useFixture } from "@/lib/api/v2/fixture";
import { errorSentence } from "@/lib/api/v2/client";
import {
  decideLoad, downloadStagingTemplate, draftStagingUndo, generateStagingRules, getLoadApproval, getMappingPacks, getMoveOrder, getStagingReconcile,
  reconcileStaging, type MappingPackEntry, type MoveOrderObject, type MovePrerequisite, type MoveReconcile, type MoveReconcilePart, type StagingReconcile, type StagingRulesOut,
} from "@/lib/api/v2/migration";
import { Button, Card, CitedText, DataTable, EmptyState, Field, FieldChip, FileDrop, Input, Select, StatTile, Stepper, useToast } from "@/ui/kit";
import { useMoveText, type moveText } from "@/lib/v2/i18n/move";
import { Gate, when } from "./common";
import { invalidateLoad } from "./hooks";
import { StagingLoad } from "./RunExtras";
import { StagingPathChooser, pathName, usePaths } from "./StagingPaths";
import type { StagingPath } from "@/lib/api/v2/migration";

const GAPS_SHOWN = 5;
const ROWS_SHOWN = 100;

/** The canonical models a mapping pack maps into, as the pack picker groups them. */
function modelLabel(m: string): string {
  switch (m) {
    case "hr": return t("People (HR)");
    case "business_partner": return t("Business partners, customers and suppliers");
    case "material": return t("Material master");
    case "finance": return t("Finance master data and open items");
    case "documents": return t("Open purchasing and sales documents");
    case "operations": return t("Maintenance, production, quality and projects");
    default: return m;
  }
}

/** A Migration Cockpit object's name in the reader's language by its ref (target:key). */
const objectName = (mt: typeof moveText, ref: string, name: string) => mt(`object.${ref}`, name);
/** The names of a prerequisite's objects (any one of them carries it), in the reader's language. */
const preNames = (mt: typeof moveText, p: MovePrerequisite) => p.names.map((n, i) => objectName(mt, p.objects[i] ?? "", n)).join(", ");

/** Packs grouped by their canonical model, in the order the move slices load. */
function packGroups(packs: MappingPackEntry[], mt: typeof moveText) {
  const order = ["business_partner", "material", "finance", "documents", "operations", "hr"];
  const models = [...new Set(packs.map((p) => p.canonical || "hr"))].sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99));
  return models.map((m) => ({ label: modelLabel(m), options: packs.filter((p) => (p.canonical || "hr") === m).map((p) => ({ value: p.pack, label: p.title ? mt(`pack.${p.pack}`, p.title) : p.pack })) }));
}

/**
 * The cross-object load order of the chosen pack: each Migration Cockpit object with its wave, the objects it needs
 * first, and whether Meridian has loaded it into this target's staging tables. The chosen object is marked, and a
 * missing prerequisite of it is said in words.
 */
function MoveOrderPanel({ id, pack, object }: { id: string; pack: string; object: string }) {
  const fx = useFixture();
  const q = useQuery({ queryKey: ["load", fx, "move-order", id, pack, object], queryFn: () => getMoveOrder(id, pack, object || undefined), retry: false });
  const mt = useMoveText();
  const d = q.data;
  const loaded = new Set(d?.loaded ?? []);
  const state = (o: MoveOrderObject) => (loaded.has(o.ref) ? t("Loaded") : o.missing.length ? t("Waiting on {o}", { o: o.missing.map((m) => preNames(mt, m)).join("; ") }) : t("Ready to load"));
  const chosen = d?.objects.find((x) => x.ref === d.object);
  return (
    <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the load order")}>
      {d ? (
        <>
          {d.object && d.missing.length ? (
            <p role="alert" className="mx-muted">{t("{o} needs {n, plural, one {# object} other {# objects}} loaded first: {list}.", { o: chosen ? objectName(mt, chosen.ref, chosen.name) : d.object, n: d.missing.length, list: d.missing.map((m) => preNames(mt, m)).join("; ") })}</p>
          ) : d.object ? <p className="mx-muted">{t("Every prerequisite of the chosen object is loaded into this target.")}</p> : null}
          {d.objects.length ? (
            <DataTable<MoveOrderObject>
              label={t("Load order of the pack's objects")}
              rows={d.objects}
              rowKey={(o) => o.ref}
              selected={d.object}
              columns={[
                { key: "w", label: t("Wave"), align: "end", sort: (o) => o.wave, render: (o) => formatInt(o.wave) },
                { key: "o", label: t("Migration object"), render: (o) => <span title={o.name}>{objectName(mt, o.ref, o.name)}</span> },
                { key: "s", label: t("Slice"), render: (o) => o.slice },
                { key: "p", label: t("Needs first"), render: (o) => o.prerequisites.map((p) => preNames(mt, p)).join("; ") || t("Nothing") },
                { key: "l", label: t("In this target"), render: (o) => state(o) },
              ]}
            />
          ) : <EmptyState heading={t("No objects in this pack's order")} body={t("The pack's target map names no Migration Cockpit object.")} />}
        </>
      ) : null}
    </Gate>
  );
}

/** A move slice's read-back of the target's own tables: per-record masters or totals per part. */
function MoveReconcileView({ move }: { move: MoveReconcile }) {
  return (
    <>
      <h3 className="mx-part-h">{t("The target's own tables after the Cockpit's Execute")}</h3>
      <p className="mx-muted">{move.ok ? t("The target's own tables hold what the pack sent.") : t("The target's own tables differ from what the pack sent.")}</p>
      {move.parts.map((p) => (
        <section key={p.name} className="mx-col" aria-labelledby={`mrv-${p.name}`}>
          <h3 id={`mrv-${p.name}`} className="mx-part-h">{p.kind === "totals" ? t("Totals read back") : t("Records read back")}</h3>
          <dl className="mx-tiles">
            <StatTile label={p.kind === "totals" ? t("Totals compared") : t("Records compared")} value={formatInt(p.records)} note={`${t("Missing")}: ${formatInt(p.missing)}`} />
            <StatTile label={t("That differ")} value={formatInt(p.differ)} note={p.kind === "totals" ? t("By company code, account or document type, and currency") : t("By the table's key")} />
          </dl>
          {Object.entries(p.unreadable).map(([tb, why]) => <p key={tb} className="mx-muted"><FieldChip code={tb} description={why} /></p>)}
          {p.notes.map((n) => <p key={n} className="mx-muted">{n}</p>)}
          {p.rows.length ? (
            <DataTable<MoveReconcilePart["rows"][number]>
              label={p.kind === "totals" ? t("Totals missing or different") : t("Records missing or different")}
              rows={p.rows}
              rowKey={(x) => `${x.entity}|${x.key}`}
              columns={[
                { key: "e", label: t("Table"), render: (x) => <FieldChip code={x.entity} /> },
                { key: "k", label: p.kind === "totals" ? t("Group") : t("Record"), render: (x) => <code className="mx-code">{x.key}</code> },
                { key: "f", label: t("Found"), render: (x) => (x.found ? t("Yes") : t("No")) },
                { key: "d", label: t("What differs"), render: (x) => x.diff.join(", ") },
              ]}
            />
          ) : null}
        </section>
      ))}
    </>
  );
}

/** The reasons a refused undo carries (`detail.reasons`), else its sentence. */
function undoRefusal(e: unknown): string {
  const d = (e as { response?: { data?: { detail?: unknown } } } | null)?.response?.data?.detail as { message?: string; reasons?: string[] } | string | undefined;
  if (d && typeof d === "object") return [d.message, ...(d.reasons ?? [])].filter(Boolean).join(" ");
  return errorSentence(e, t("The undo could not be drafted"));
}

/**
 * The four-eyes approval of the run's last checked filled workbook, read from the server so the approver, on another
 * browser, sees which file they approve: its name, the start of its sha256, its rows per table and its dry-run
 * findings. The approval names those bytes; the server refuses to load any other file with it.
 */
export function WorkbookApproval({ id, records = false, staging = false }: { id: string; records?: boolean; staging?: boolean }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const ok = useCan()("approve");
  const [comment, setComment] = useState("");
  const q = useQuery({ queryKey: ["ui", "load", fx, "approval", id], queryFn: () => getLoadApproval(id) });
  const w = q.data?.workbook ?? null;
  const decide = useMutation({
    mutationFn: (d: "approved" | "rejected") => decideLoad(id, d, comment || undefined, w?.sha256),
    onSuccess: (_r, d) => { toast(d === "approved" ? t("Workbook approved") : t("Workbook rejected"), "good"); setComment(""); },
    onError: (e) => toast(errorSentence(e, t("The decision could not be saved. The user who sent the workbook cannot decide it.")), "bad"),
    onSettled: () => void invalidateLoad(qc),
  });
  const title = !ok ? roleReason("approve") : decide.isPending ? t("Working…") : undefined;
  return (
    <Gate loading={q.isLoading} error={q.isError} retry={() => void q.refetch()} what={t("the workbook approval")}>
      {w ? (
        <>
          <dl className="mx-tiles">
            <StatTile label={records ? t("Records") : t("Workbook")} value={<span title={w.name}>{w.name}</span>} note={t("Checked {d} by {who}", { d: when(w.uploaded_at), who: w.uploaded_by_label || t("Unknown") })} />
            <StatTile label={records ? t("Records fingerprint") : t("File fingerprint")} value={<code className="mx-code" title={w.sha256}>{w.sha256.slice(0, 12)}</code>} note={records ? t("SHA-256 of the records as checked") : t("SHA-256 of the file's bytes")} />
            <StatTile label={t("Dry-run findings")} value={w.ok ? t("Ready") : t("Not ready")}
              note={t("{f, plural, one {# table fails} other {# tables fail}}; {e, plural, one {# blocking finding} other {# blocking findings}}, {n, plural, one {# warning} other {# warnings}}", { f: w.checks_failed, e: w.target_errors, n: w.target_warnings })} />
            <StatTile label={t("Approval of this file")} value={w.decision === "approved" ? (w.decided_by_label || t("Approved")) : w.decision === "rejected" ? t("Rejected") : t("Waiting")} note={when(w.decided_at)} />
          </dl>
          <DataTable<[string, number]>
            label={records ? (staging ? t("Records per staging table") : t("Records per entity set")) : t("Rows per table in the workbook")}
            rows={Object.entries(w.tables)}
            rowKey={([tb]) => tb}
            columns={[
              { key: "t", label: records ? (staging ? t("Staging table") : t("Entity set")) : t("Table"), render: ([tb]) => <FieldChip code={tb} /> },
              { key: "r", label: t("Rows"), align: "end", sort: ([, n]) => n, render: ([, n]) => formatInt(n) },
            ]}
          />
          {w.comment ? <p className="mx-muted">{w.comment}</p> : null}
          {!w.decision ? (
            <div className="mx-links">
              <Input aria-label={t("Comment")} placeholder={t("Comment")} value={comment} onChange={(e) => setComment(e.target.value)} />
              <Button variant="primary" onClick={() => decide.mutate("approved")} disabled={!ok || decide.isPending} title={title}>{records ? t("Approve these records") : t("Approve this workbook")}</Button>
              <Button onClick={() => decide.mutate("rejected")} disabled={!ok || decide.isPending} title={title}>{records ? t("Reject these records") : t("Reject this workbook")}</Button>
            </div>
          ) : null}
        </>
      ) : records ? <EmptyState heading={t("No records checked yet")} body={t("Run the dry run on the records. A second user then approves those exact records.")} />
        : <EmptyState heading={t("No workbook checked yet")} body={t("Drop the filled workbook and let its dry run finish. A second user then approves that exact file.")} />}
    </Gate>
  );
}

/**
 * The whole load into an ECC or S/4HANA target through its Migration Cockpit object: the target's rules from its DDIC,
 * the collection template, the filled workbook, the checked and approved load into the staging tables, then the
 * read-back and the undo draft. Every write keeps the server's guards; this screen only calls them.
 */
export function CockpitLoad({ id }: { id: string }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const can = useCan();
  const mt = useMoveText();
  const [object, setObject] = useState("");
  const [template, setTemplate] = useState<File | null>(null);
  const [filled, setFilled] = useState<File | null>(null);
  const [pack, setPack] = useState("");
  const [moveObject, setMoveObject] = useState("");
  const [rules, setRules] = useState<StagingRulesOut | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [undo, setUndo] = useState("");
  const [picked, setPicked] = useState<StagingPath | null>(null);
  const paths = usePaths(id);
  // the server's default (the Cockpit's own file) until the user picks another path
  const path: StagingPath = picked ?? paths.data?.default ?? "cockpit_file";
  const handoff = path === "cockpit_file";
  const mo = object.trim() || undefined;
  const packs = useQuery({ queryKey: ["ui", "load", fx, "mapping-packs"], queryFn: getMappingPacks, staleTime: 60000 });
  const chosen = (packs.data?.packs ?? []).find((p) => p.pack === pack) ?? null;
  const objects = chosen?.objects ?? [];
  const packGaps = chosen?.gaps ?? [];
  const isMove = objects.length > 0;
  const move = isMove ? { pack, object: moveObject || undefined } : undefined;
  const recon = useQuery({ queryKey: ["load", fx, "staging-recon", id], queryFn: () => getStagingReconcile(id), retry: false });
  const gen = useMutation({
    mutationFn: () => generateStagingRules(id, { template, migrationObject: mo }),
    onSuccess: (r) => { setRules(r); toast(t("Target rules generated"), "good"); void qc.invalidateQueries({ queryKey: ["load", fx, "staging", id] }); },
    onError: (e) => toast(errorSentence(e, t("The target rules could not be generated")), "bad"),
  });
  const tpl = useMutation({
    mutationFn: () => downloadStagingTemplate(id, { template, pack: pack || undefined, migrationObject: mo, moveObject: moveObject || undefined }),
    onSuccess: () => toast(t("Template downloaded"), "good"),
    onError: (e) => toast(errorSentence(e, t("The template could not be built")), "bad"),
  });
  const rec = useMutation({
    mutationFn: () => reconcileStaging(id, filled, isMove ? pack : undefined),
    onSuccess: (r) => { qc.setQueryData(["load", fx, "staging-recon", id], { result: r }); toast(t("Reconciliation finished"), "info"); },
    onError: (e) => toast(errorSentence(e, t("The reconciliation failed")), "bad"),
  });
  const und = useMutation({
    mutationFn: () => draftStagingUndo(id),
    onSuccess: (r) => setUndo(t("Draft undo batch {b} holds {n, plural, one {# change} other {# changes}}. A second person approves and sends it.", { b: r.batch_id, n: r.items })),
    onError: (e) => setUndo(undoRefusal(e)),
  });
  const r: StagingReconcile | null = recon.data?.result ?? null;
  // Each step is done from its own data only; the current step is the first required one not done yet.
  const done = [!!rules, tpl.isSuccess, !!filled, loaded, !!r];
  // the hand-off reads nothing from SAP: the target rules and the read-back stay optional there, the workbook is required
  const required = [!handoff, false, handoff, true, !handoff];
  const at = done.findIndex((d, i) => !d && required[i]);
  const current = at < 0 ? done.length - 1 : at;
  const stateAt = (i: number) => (done[i] ? "done" as const : i === current ? "current" as const : "todo" as const);
  const steps = [
    { id: "rules", label: t("Target rules"), optional: !required[0], state: stateAt(0) },
    { id: "template", label: t("Collection template"), optional: true, state: stateAt(1) },
    { id: "filled", label: t("Filled workbook"), optional: !required[2], state: stateAt(2) },
    { id: "load", label: handoff ? t("Check and hand off") : t("Check and load"), state: stateAt(3) },
    { id: "recon", label: t("Reconcile"), optional: !required[4], state: stateAt(4) },
  ];
  const gaps = rules?.gaps ?? [];
  const objName = (key: string) => { const o = objects.find((x) => x.key === key); return o && chosen?.target ? objectName(mt, `${chosen.target}:${o.key}`, o.name) : o?.name ?? key; };
  // each step jumps to its card, which takes the focus so the keyboard and a screen reader follow
  const jump = (step: string) => {
    const el = document.getElementById(`ck-${step}`);
    if (!el) return;
    el.scrollIntoView?.({ block: "start", behavior: window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    el.focus({ preventScroll: true });
  };
  return (
    <div className="mx-col">
      <Stepper label={t("Load through the Migration Cockpit")} size="compact" current={current} steps={steps} onStep={jump} jump />
      <Field label={t("Migration object")} hint={t("As the Migration Cockpit names it. Leave it blank for every object of the project.")}>
        <Input value={object} onChange={(e) => setObject(e.target.value)} placeholder={t("Every object")} />
      </Field>
      <div className="mx-links">
        <Field label={t("Mapping pack")} hint={packs.isError ? t("The mapping packs could not be loaded, so the template comes without prefill.") : t("Maps the run's cleaned tables to the target's tables; a move pack also runs its consistency checks.")}>
          <Select aria-label={t("Mapping pack")} value={pack} onChange={(e) => { setPack(e.target.value); setMoveObject(""); }} disabled={packs.isError || packs.isLoading}
            options={[{ value: "", label: packs.isLoading ? t("Loading the packs…") : t("The run's cleaned tables as they are") }]}
            groups={packGroups(packs.data?.packs ?? [], mt)} />
        </Field>
        <Field label={t("Object of the pack")} hint={isMove ? t("Only this object's tables are prefilled and paired with its staging tables.") : t("Choose a move pack to pick one of its objects.")}>
          <Select aria-label={t("Object of the pack")} value={moveObject} onChange={(e) => setMoveObject(e.target.value)} disabled={!isMove}
            options={[{ value: "", label: t("Every object of the pack") }, ...objects.map((o) => ({ value: o.key, label: objName(o.key) }))]} />
        </Field>
      </div>

      {isMove ? (
        <Card title={t("Load order")} sub={t("The pack's Migration Cockpit objects in the order they load, with what this target already holds from Meridian's staging loads")}>
          <MoveOrderPanel id={id} pack={pack} object={moveObject} />
        </Card>
      ) : null}

      {chosen && packGaps.length ? (
        <Card title={t("What this pack does not move")} sub={t("Written gaps of the slice: data that comes from the project's template or is loaded another way")}>
          <ul className="mx-muted">
            {packGaps.map((g) => <li key={g.key}><CitedText text={mt(`gap.${chosen.target}.${g.key}`, g.text)} /></li>)}
          </ul>
        </Card>
      ) : null}

      <Card title={t("Staging path")} sub={t("How the records reach the Migration Cockpit's staging tables. Every path needs a second user's approval of exactly what goes to SAP.")}>
        <StagingPathChooser id={id} path={path} onPath={(p) => { setPicked(p); setLoaded(false); }} />
      </Card>

      <Card id="ck-rules" title={t("Target rules")} sub={t("Generated from the target's own dictionary and the object's staging tables; they judge every record before the load")}>
        <FileDrop accept=".xml,.xlsx,.xls" label={t("The project's Cockpit template (optional)")}
          status={t("Drop the template downloaded from the Migration Cockpit, or choose a file. Its Field List marks the mandatory fields.")}
          file={template} onFile={setTemplate} />
        <div className="mx-links">
          <Button onClick={() => gen.mutate()} disabled={!can("manage_systems") || gen.isPending}
            title={!can("manage_systems") ? roleReason("manage_systems") : gen.isPending ? t("Reading the target's staging tables.") : t("Reads the target only. Nothing is written.")}>
            {gen.isPending ? t("Working…") : t("Generate the target rules")}
          </Button>
        </div>
        {rules ? (
          <>
            <p className="mx-muted">{t("{s, plural, one {# staging table} other {# staging tables}} read; {m, plural, one {# mandatory field} other {# mandatory fields}} from the template.", { s: rules.staging_tables, m: rules.mandatory })}</p>
            {gaps.length ? (
              <ul className="mx-muted">
                {gaps.slice(0, GAPS_SHOWN).map((g) => <li key={g}>{g}</li>)}
                {gaps.length > GAPS_SHOWN ? <li>{t("{n} more gaps", { n: gaps.length - GAPS_SHOWN })}</li> : null}
              </ul>
            ) : null}
          </>
        ) : null}
      </Card>

      <Card id="ck-template" title={t("Collection template")} sub={t("The object's layout with help and dropdowns from the target; the run's cleaned records written in")}>
        <p className="mx-muted">{chosen ? t("Prefilled through {p}{o}.", { p: chosen.title ? mt(`pack.${chosen.pack}`, chosen.title) : chosen.pack, o: moveObject ? `: ${objName(moveObject)}` : "" }) : t("Prefilled with the run's cleaned tables as they are.")}</p>
        <div className="mx-links">
          <Button onClick={() => tpl.mutate()} disabled={!can("export") || tpl.isPending}
            title={!can("export") ? roleReason("export") : template ? t("Laid out as the Cockpit template above.") : t("Laid out as the object's staging tables in the target.")}>
            {tpl.isPending ? t("Working…") : t("Download the template")}
          </Button>
        </div>
      </Card>

      <Card id="ck-filled" title={t("Filled workbook")} sub={t("Load the filled collection workbook in place of the run's cleaned tables")}>
        <FileDrop accept=".xlsx" label={t("The filled collection workbook")}
          status={t("Drop the filled workbook of this run here, or choose a file")}
          file={filled} onFile={(f) => { setFilled(f); setLoaded(false); }} />
        {filled ? (
          <div className="mx-links">
            <Button onClick={() => setFilled(null)}>{t("Load the run's cleaned tables instead")}</Button>
          </div>
        ) : null}
      </Card>

      {filled || handoff ? (
        <Card title={t("Workbook approval")} sub={t("A second user approves the exact file checked last; a changed file needs a new approval")}>
          <WorkbookApproval id={id} />
        </Card>
      ) : (
        <Card title={t("Records approval")} sub={t("A second user approves the exact records checked last; changed records need a new approval")}>
          <WorkbookApproval id={id} records staging />
        </Card>
      )}

      <Card id="ck-load" title={handoff ? t("Check and hand off") : t("Check and load")}
        sub={handoff ? t("Checks the filled workbook against the Cockpit template, then builds the Cockpit's own file from it")
          : filled ? t("{p}: checks and loads the filled workbook", { p: pathName(path) }) : t("{p}: checks and loads the run's cleaned tables", { p: pathName(path) })}>
        <StagingLoad key={path} id={id} filled={filled} migrationObject={mo} move={move} path={path} template={template}
          onLoaded={() => setLoaded(true)} staged={r} />
        {handoff ? null : <p className="mx-muted">{t("The Cockpit file stays available: choose it above to hand the approved workbook off instead.")}</p>}
      </Card>

      <Card id="ck-recon" title={t("Reconcile")} sub={isMove ? t("Reads the staging tables back, and the target's own tables after the Cockpit's Execute. Reads only.") : t("Reads the staging tables back by their keys and compares each record with what was sent. Reads only.")}>
        <div className="mx-links">
          <Button onClick={() => rec.mutate()} disabled={!can("apply") || rec.isPending}
            title={!can("apply") ? roleReason("apply") : filled ? t("Compared with the filled workbook.") : t("Compared with the run's cleaned tables.")}>
            {rec.isPending ? t("Working…") : t("Reconcile the load")}
          </Button>
          <Button onClick={() => und.mutate()} disabled={!can("apply") || und.isPending || !r}
            title={!can("apply") ? roleReason("apply") : !r ? t("Reconcile the load first.") : t("Drafts a batch for a second person to approve. Nothing is written here.")}>
            {t("Draft an undo")}
          </Button>
        </div>
        {undo ? <p role="status" className="mx-muted">{undo}</p> : null}
        <Gate loading={recon.isLoading} error={recon.isError} retry={() => void recon.refetch()} what={t("the reconciliation")}>
          {r ? (
            <>
              <dl className="mx-tiles">
                <StatTile label={t("Records sent")} value={formatInt(r.summary.records)} note={r.source === "filled" ? t("From the filled workbook") : t("From the run's cleaned tables")} />
                <StatTile label={t("Found in staging")} value={formatInt(r.summary.found)} note={`${t("Missing")}: ${formatInt(r.summary.missing)}`} />
                <StatTile label={t("Records that differ")} value={formatInt(r.summary.records_with_diffs)} note={t("Reconciled {d}", { d: when(r.at) })} />
                <StatTile label={t("Undoable")} value={formatInt(r.undo.items)} note={`${t("Not undoable")}: ${formatInt(r.undo.not_undoable)}`} />
              </dl>
              {Object.entries(r.summary.unreadable_tables ?? {}).map(([tb, why]) => <p key={tb} className="mx-muted"><FieldChip code={tb} description={why} /></p>)}
              {r.undo.reasons.map((why) => <p key={why} className="mx-muted">{why}</p>)}
              <h3 className="mx-part-h">{t("The staging tables read back")}</h3>
              {r.records.some((x) => x.found === false || x.diff_fields.length) ? (
                <DataTable<StagingReconcile["records"][number]>
                  label={t("Records missing or different")}
                  rows={r.records.filter((x) => x.found === false || x.diff_fields.length).slice(0, ROWS_SHOWN)}
                  rowKey={(x) => `${x.module}|${x.record_key}`}
                  columns={[
                    { key: "s", label: t("Staging table"), render: (x) => <FieldChip code={x.module} /> },
                    { key: "k", label: t("Record"), render: (x) => <code className="mx-code">{x.record_key}</code> },
                    { key: "f", label: t("Found"), render: (x) => (x.found ? t("Yes") : t("No")) },
                    { key: "d", label: t("Fields that differ"), render: (x) => x.diff_fields.join(", ") },
                  ]}
                />
              ) : <EmptyState heading={t("Every record is in staging as sent")} body={t("No record is missing and no field differs.")} />}
              {r.records_truncated ? <p className="mx-muted">{t("The first {n} records are kept; the counts above cover them all.", { n: formatInt(r.records.length) })}</p> : null}
              {r.move ? <MoveReconcileView move={r.move} /> : r.move_note ? <p className="mx-muted">{r.move_note}</p> : null}
            </>
          ) : <EmptyState heading={t("Not reconciled yet")} body={t("After a load into staging, reconcile it to see what the staging tables hold.")} />}
        </Gate>
      </Card>
    </div>
  );
}
