"use client";

import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { addTeamGrant, getTeam, getTeamOptions, removeTeamGrant, type TeamMember, type TeamOptions, type TeamRole } from "@/lib/api/v2/roles";
import { formatModuleName } from "@/lib/format";
import { t } from "@/lib/v2/i18n";
import { roleWord } from "@/lib/v2/people";
import { useLandscape } from "@/lib/v2/queries";
import { ActionMenu, Button, Confirm, EmptyState, Field, Select, useToast } from "@/ui/kit";
import { ObjChip } from "../work/ObjChip";
import { Gate, day, refreshV2, useQ } from "./common";

/** Where the caller may add people. Only stewards and enhancers delegate, so an empty list hides My team. */
export const useTeamOptions = () => useQ(["team-options"], () => getTeamOptions());

/** Objects and roles the form offers: a scope with module null (an unscoped steward) covers every object. */
export function teamChoices(scopes: TeamOptions["scopes"], allModules: string[]): Map<string, TeamRole[]> {
  const out = new Map<string, Set<TeamRole>>();
  for (const s of scopes) {
    for (const m of s.module ? [s.module] : allModules) {
      const set = out.get(m) ?? new Set<TeamRole>();
      s.roles.forEach((r) => set.add(r));
      out.set(m, set);
    }
  }
  return new Map([...out].sort(([a], [b]) => a.localeCompare(b)).map(([m, r]) => [m, [...r].sort().reverse()]));
}

/** My team: the enhancers and capturers on the objects you look after, by object, with add and remove. */
export function TeamAccessSheet() {
  const qc = useQueryClient();
  const toast = useToast();
  const opts = useTeamOptions();
  const team = useQ(["team"], () => getTeam());
  const unscoped = (opts.data?.scopes ?? []).some((s) => !s.module);
  const land = useLandscape(null);
  const allModules = unscoped ? [...new Set((land.data?.objects ?? []).map((o) => o.module))] : [];
  const choices = teamChoices(opts.data?.scopes ?? [], allModules);
  const people = opts.data?.people ?? [];
  const [who, setWho] = useState("");
  const [obj, setObj] = useState("");
  const [role, setRole] = useState<TeamRole | "">("");
  const [gone, setGone] = useState<TeamMember | null>(null);
  const mod = obj || [...choices.keys()][0] || "";
  const roles = choices.get(mod) ?? [];
  const pick = role && roles.includes(role) ? role : roles[0];
  const person = who || people[0]?.id || "";
  const fail = (e: unknown) => toast((e as { response?: { data?: { detail?: string } } }).response?.data?.detail ?? t("That did not work. Try again."), "bad");
  const add = useMutation({
    mutationFn: () => addTeamGrant({ user_id: person, role_key: pick as TeamRole, module: mod }),
    onSuccess: () => { toast(t("Added to your team"), "good"); void refreshV2(qc); },
    onError: fail,
  });
  const drop = useMutation({
    mutationFn: (id: string) => removeTeamGrant(id),
    onSuccess: () => { toast(t("Removed from your team"), "good"); void refreshV2(qc); },
    onError: fail,
  });

  return (
    <div className="mx-col">
      <p className="mx-muted">{t("Stewards add enhancers and capturers, enhancers add capturers, only on the objects they look after.")}</p>
      <Gate q={opts} label={t("Loading your team")}>
        {() => choices.size === 0 ? <EmptyState heading={t("No objects to staff")} body={t("You need a steward or enhancer role on an object to add people to it.")} /> : (
          <>
            <Field label={t("Person")}>
              <Select value={person} onChange={(e) => setWho(e.target.value)} options={people.map((p) => ({ value: p.id, label: p.name ? `${p.name}, ${p.email}` : p.email }))} />
            </Field>
            <Field label={t("Object")}>
              <Select value={mod} onChange={(e) => setObj(e.target.value)} options={[...choices.keys()].map((m) => ({ value: m, label: `${m}, ${formatModuleName(m)}` }))} />
            </Field>
            <Field label={t("Role")}>
              <Select value={pick ?? ""} onChange={(e) => setRole(e.target.value as TeamRole)} options={roles.map((r) => ({ value: r, label: roleWord(r) }))} />
            </Field>
            <Button variant="primary" disabled={add.isPending || !person || !mod || !pick} title={!person || !mod || !pick ? t("Pick a person, an object and a role first.") : add.isPending ? t("Wait for the last action to finish.") : undefined} onClick={() => add.mutate()}>{t("Add to team")}</Button>
          </>
        )}
      </Gate>
      <Gate q={team} label={t("Loading your team")}>
        {(rows) => rows.length === 0 ? <EmptyState heading={t("Nobody on your team yet")} body={t("Add a person above to give them a role on one object.")} /> : (
          <>{byModule(rows).map(([m, members]) => (
            <section key={m} className="mx-col" aria-label={formatModuleName(m)}>
              <h3 className="mx-card-t"><ObjChip code={m} /></h3>
              <ul className="mx-list">
                {members.map((x) => (
                  <li key={x.grant_id} className="mx-row-end">
                    <span>{x.name ?? x.email ?? x.user_id} <span className="mx-muted">{roleWord(x.role_key)}{x.expires_at ? `, ${t("until {d}", { d: day(x.expires_at) })}` : ""}</span></span>
                    <ActionMenu label={t("More actions")} items={[{ id: "del", label: t("Remove"), danger: true, disabled: drop.isPending, title: drop.isPending ? t("Wait for the last action to finish.") : undefined, onClick: () => setGone(x) }]} />
                  </li>
                ))}
              </ul>
            </section>
          ))}</>
        )}
      </Gate>
      <Confirm open={gone !== null} danger title={t("Remove {name} from your team", { name: gone?.name ?? gone?.email ?? gone?.user_id ?? "" })}
        confirmLabel={t("Remove from team")} cancelLabel={t("Cancel")}
        onConfirm={() => { const g = gone; setGone(null); if (g) drop.mutate(g.grant_id); }} onCancel={() => setGone(null)}>
        {gone ? t("They lose the {role} role on {object}.", { role: roleWord(gone.role_key), object: `${gone.module}, ${formatModuleName(gone.module)}` }) : null}
      </Confirm>
    </div>
  );
}

const byModule = (rows: TeamMember[]): [string, TeamMember[]][] => {
  const m = new Map<string, TeamMember[]>();
  for (const r of rows) m.set(r.module, [...(m.get(r.module) ?? []), r]);
  return [...m].sort(([a], [b]) => a.localeCompare(b));
};

export const renderTeamAccess = () => <TeamAccessSheet />;
