/** Value behaviour fixtures, shaped like api/routes/value_behaviour.py. */
export const NONE_BEHAVIOUR = Symbol("not a value behaviour path");

export function behaviourRead(path: string): unknown {
  if (/^\/value-behaviour\/[^/]+$/.test(path)) {
    return {
      target: { system_id: "sys-s4", label: "S/4HANA 2023", baseline: false }, observed: false,
      items: [
        { field: "VBAK.AUART", source_value: "ZOR", target_value: "ZSTD", basis: "behaviour", behaviour_score: 0.91, attributes_compared: 12, conflict: false, detail: { agree: ["Delivery type", "Billing type"], differ: ["Pricing procedure"], observed: false, features: [] } },
        { field: "VBAK.AUART", source_value: "OR", target_value: "OR", basis: "name", behaviour_score: 0.31, attributes_compared: 9, conflict: true, detail: { agree: ["Delivery type"], differ: ["Billing type", "Pricing procedure", "Credit check"], observed: false, features: [] } },
      ],
    };
  }
  return NONE_BEHAVIOUR;
}
export function behaviourWrite(method: string, path: string): unknown {
  if (method === "POST" && /^\/value-behaviour\/[^/]+\/propose$/.test(path)) return { proposed: 3, skipped: 1, conflicts: 1 };
  return NONE_BEHAVIOUR;
}
