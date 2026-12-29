"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { getCleanModes, objectMode, putCleanMode, type CleanModeValue } from "@/lib/api/v2/cleaning";
import { useFixture } from "@/lib/api/v2/fixture";
import { t } from "@/lib/v2/i18n";
import { RoleNote, useCan } from "@/lib/permissions";
import { ModeSwitch, useToast } from "@/ui/kit";

/** Manual or Auto for one object, read and set through /cleansing/modes. Hidden when the modes cannot be read. */
export function ObjectModeSwitch({ module, label }: { module: string; label: string }) {
  const fx = useFixture();
  const qc = useQueryClient();
  const toast = useToast();
  const may = useCan()("manage_settings");
  const key = ["v2", "cleansing-modes", fx];
  const q = useQuery({ queryKey: key, queryFn: getCleanModes, staleTime: 30_000, retry: false });
  const set = useMutation({
    mutationFn: (m: CleanModeValue) => putCleanMode(module, m),
    onSuccess: () => void qc.invalidateQueries({ queryKey: key }),
    onError: () => toast(t("The mode was not changed. Setting Auto needs the manage settings permission."), "bad"),
  });
  if (!q.data) return null;
  return (
    <><RoleNote may={may} action="manage_settings" />
    <ModeSwitch object={label} mode={objectMode(q.data, module)} disabled={!may} onChange={(m) => may && set.mutate(m)}
      labels={{ group: t("Cleaning mode for"), manual: t("Manual"), auto: t("Auto"), confirmTitle: t("Switch {object} to Auto?", { object: label }),
        confirmBody: t("In Auto, Meridian accepts the fixes a rule can decide without waiting for a person. Every change stays in the audit trail and can be rolled back."), confirm: t("Switch to Auto"), cancel: t("Cancel") }} /></>
  );
}
