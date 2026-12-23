/** Exposure fixtures, shaped like api/routes/exposure.py. */
export const NONE_EXPOSURE = Symbol("not an exposure path");

export function exposureRead(path: string): unknown {
  if (path === "/insights/exposure") {
    return {
      evidence: { run_id: "ev-1", date: "2026-12-21", purged: false },
      rows: [
        { metric: "exposure_open_payables", label: "Open payables of vendors with failing records", kind: "ap_open_item", documents: 214, by_currency: { EUR: 188_400.75, ZAR: 2_400_000 }, amount: null, currency: null, check_ids: ["BP-BANK-001", "BP-ADDR-004"], reason: null },
        { metric: "exposure_open_receivables", label: "Open receivables of customers with failing records", kind: "ar_open_item", documents: 0, by_currency: {}, amount: null, currency: null, check_ids: [], reason: "not_read" },
        { metric: "exposure_open_purchase_orders", label: "Open purchase orders of vendors with failing records", kind: "po_open_item", documents: 90, by_currency: { EUR: 61_000 }, amount: 61_000, currency: "EUR", check_ids: ["MM-BUOM-001"], reason: null },
      ],
    };
  }
  if (/^\/insights\/exposure\/[^/]+\/documents$/.test(path)) return { items: [{ doc_key: "5100000007", master_key: "LIFNR=0000100001", amount: 4_200.25, currency: "EUR", date: "2026-10-03", check_ids: ["BP-BANK-001"], cursor: "5100000007\u001fLIFNR=0000100001" }], next: null };
  return NONE_EXPOSURE;
}
