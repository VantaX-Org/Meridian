"""Manual and Auto cleansing modes, steward routing of held fixes, and allocation to a steward's team.

Each object (module), and optionally each rule inside it, runs in Manual or Auto mode (cleansing_modes,
migration 188). A rule row overrides its module row; with neither, the mode is manual.

Auto accepts only rule proposals with a value whose confidence score (high 0.9, medium 0.6, low 0.3, the scores
fix_calibration fits) reaches the threshold set for the rule or object (cleansing_modes.threshold, migration 193;
empty = 0.9, a high rating). The accepted items move to a batch of their own that Meridian made (created_by empty,
AUTO_LABEL), so a single steward approves it in one click; everything else stays in the drafted batch, held and
routed to the steward for its data type. Auto never approves a batch, exports it or loads it: those stay with people,
and Meridian never posts to SAP.

A steward can allocate held fixes to the people who report to them (users.manager_id, any depth), and only
to them. A manager above the current holder can re-allocate too.

The SQL strings here serve both the sync session (store_batch, workers) and the async routes.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.services.remediation import has_value_sql

MODES = ("manual", "auto")
AUTO_LABEL = "Meridian auto mode"

# Mode for an item: its rule row first, then its module row, else manual.
MODE_OF = """COALESCE(
    (SELECT cm.mode FROM cleansing_modes cm WHERE cm.tenant_id = {t}.tenant_id AND cm.module = {t}.module
        AND cm.rule_id = {t}.check_id),
    (SELECT cm.mode FROM cleansing_modes cm WHERE cm.tenant_id = {t}.tenant_id AND cm.module = {t}.module
        AND cm.rule_id IS NULL),
    'manual')"""

# Steward for an item, in triage order: the issue's assignee, the rule's steward or owner, the steward named
# for the record's org slice (BUKRS/WERKS/VKORG/EKORG in the key), the object's whole-scope steward, then the
# object's steward or owner. Only active users route.
STEWARD_OF = """(SELECT s.u FROM (
    SELECT 1 AS o, ri.assigned_to AS u FROM record_issues ri WHERE ri.id = {t}.issue_id
    UNION ALL
    SELECT 2, COALESCE(d.steward_user_id, d.owner_user_id) FROM data_owners d
     WHERE d.tenant_id = {t}.tenant_id AND d.kind = 'rule' AND d.ref = {t}.check_id
    UNION ALL
    (SELECT 3, sa.steward_user_id FROM steward_assignments sa
      WHERE sa.tenant_id = {t}.tenant_id AND sa.module = {t}.module AND sa.steward_user_id IS NOT NULL
        AND (sa.slice_value = '*' OR ('|' || COALESCE({t}.record_key, '') || '|') LIKE ('%|' || CASE sa.slice_kind
             WHEN 'company_code' THEN 'BUKRS' WHEN 'plant' THEN 'WERKS' WHEN 'sales_org' THEN 'VKORG'
             WHEN 'purchasing_org' THEN 'EKORG' END || '=' || sa.slice_value || '|%'))
      ORDER BY sa.slice_value = '*', sa.slice_value LIMIT 1)
    UNION ALL
    SELECT 4, COALESCE(d.steward_user_id, d.owner_user_id) FROM data_owners d
     WHERE d.tenant_id = {t}.tenant_id AND d.kind = 'object' AND d.ref = {t}.module
    ) s JOIN users u ON u.id = s.u AND u.is_active
  ORDER BY s.o LIMIT 1)"""

DEFAULT_THRESHOLD = 0.9

# The bar a duplicate, golden-record or steward-bulk match must reach when its object sets none. 0.85 is what these
# call sites always used (not the 0.9 auto-accept default above), so an object with no threshold behaves as before.
MATCH_THRESHOLD = 0.85


async def object_threshold(db: AsyncSession, tenant_id: str, module: str) -> float:
    """The module's own threshold (cleansing_modes row with no rule), else MATCH_THRESHOLD."""
    row = (await db.execute(
        text("SELECT threshold FROM cleansing_modes WHERE tenant_id = :t AND module = :m AND rule_id IS NULL"),
        {"t": str(tenant_id), "m": module})).fetchone()
    return float(row[0]) if row is not None and row[0] is not None else MATCH_THRESHOLD

# Confidence score of an item, on the scale fix_calibration fits (SCORE there).
SCORE_OF = "(CASE {t}.confidence WHEN 'high' THEN 0.9 WHEN 'medium' THEN 0.6 WHEN 'low' THEN 0.3 ELSE 0 END)"

# Auto-accept bar for an item: its rule row's threshold, then its module row's, else 0.9 (a high rating).
THRESHOLD_OF = """COALESCE(
    (SELECT cm.threshold FROM cleansing_modes cm WHERE cm.tenant_id = {t}.tenant_id AND cm.module = {t}.module
        AND cm.rule_id = {t}.check_id),
    (SELECT cm.threshold FROM cleansing_modes cm WHERE cm.tenant_id = {t}.tenant_id AND cm.module = {t}.module
        AND cm.rule_id IS NULL),
    0.9)"""

AUTO_ACCEPT_SQL = f"""
    UPDATE remediation_items it SET accepted = true, updated_at = now()
     WHERE it.batch_id = CAST(:bid AS uuid) AND NOT it.accepted
       AND it.proposal_source = 'rule'
       AND {SCORE_OF.format(t="it")} >= {THRESHOLD_OF.format(t="it")}
       AND {has_value_sql("it.proposed_value")}
       AND {MODE_OF.format(t="it")} = 'auto'
    RETURNING it.id"""

# The auto batch: the accepted items leave the drafted batch for one Meridian made, so the person who drafted the
# batch is not its maker and one steward approves it. filter.drafted_by keeps that person out of the approval.
AUTO_BATCH_SQL = """
    INSERT INTO remediation_batches (tenant_id, name, filter, created_by, created_by_label)
    SELECT b.tenant_id, b.name || ' (auto)',
           COALESCE(b.filter, '{}'::jsonb) || jsonb_build_object('auto_from', b.id::text,
                                                                 'drafted_by', b.created_by::text),
           NULL, :label
      FROM remediation_batches b WHERE b.id = CAST(:bid AS uuid)
    RETURNING id"""
MOVE_ITEMS_SQL = "UPDATE remediation_items SET batch_id = CAST(:to AS uuid) WHERE id = ANY(CAST(:ids AS uuid[]))"
MOVE_EVENTS_SQL = "UPDATE remediation_events SET batch_id = CAST(:to AS uuid) WHERE item_id = ANY(CAST(:ids AS uuid[]))"
# Every item accepted: the drafted batch itself becomes the auto batch.
WHOLE_AUTO_SQL = """
    UPDATE remediation_batches SET created_by = NULL, created_by_label = :label,
           filter = COALESCE(filter, '{}'::jsonb) || jsonb_build_object('drafted_by', created_by::text)
     WHERE id = CAST(:bid AS uuid) AND created_by IS NOT NULL"""

ROUTE_HELD_SQL = f"""
    UPDATE remediation_items it SET assigned_to = {STEWARD_OF.format(t="it")}, assigned_at = now()
     WHERE it.batch_id = CAST(:bid AS uuid) AND NOT it.accepted AND it.assigned_to IS NULL
    RETURNING it.id, it.assigned_to"""

EVENT_SQL = """
    INSERT INTO remediation_events (tenant_id, batch_id, item_id, user_id, user_label, action, to_value)
    SELECT it.tenant_id, it.batch_id, it.id, CAST(:uid AS uuid), :label, :action, {to}
      FROM remediation_items it WHERE it.id = ANY(CAST(:ids AS uuid[]))"""

# Everyone reporting to :actor, directly or through others. UNION stops on a manager cycle.
TEAM_CTE = """WITH RECURSIVE team(id) AS (
        SELECT u.id FROM users u WHERE u.tenant_id = CAST(:tid AS uuid) AND u.manager_id = CAST(:actor AS uuid)
        UNION
        SELECT u.id FROM users u JOIN team t ON u.manager_id = t.id WHERE u.tenant_id = CAST(:tid AS uuid))"""

TEAM_SQL = TEAM_CTE + """
    SELECT u.id::text AS id, u.name, u.email, u.manager_id::text AS manager_id, u.is_active,
           (SELECT COUNT(*) FROM remediation_items it JOIN remediation_batches b ON b.id = it.batch_id
             WHERE it.assigned_to = u.id AND NOT it.accepted AND b.status = 'draft') AS open_fixes
      FROM users u JOIN team t ON t.id = u.id ORDER BY u.name"""

# Items :actor may allocate: held by them or by someone in their team.
ALLOCATABLE_SQL = TEAM_CTE + """
    SELECT it.id::text FROM remediation_items it
     WHERE it.tenant_id = CAST(:tid AS uuid) AND it.id = ANY(CAST(:ids AS uuid[])) AND NOT it.accepted
       AND (it.assigned_to = CAST(:actor AS uuid) OR it.assigned_to IN (SELECT id FROM team))"""

ALLOCATE_SQL = """
    UPDATE remediation_items SET assigned_to = CAST(:to AS uuid), assigned_at = now(),
           assigned_by = CAST(:actor AS uuid), updated_at = now()
     WHERE id = ANY(CAST(:ids AS uuid[]))"""

TARGET_OK_SQL = TEAM_CTE + """
    SELECT CAST(:to AS uuid) = CAST(:actor AS uuid)
        OR EXISTS (SELECT 1 FROM team t JOIN users u ON u.id = t.id WHERE t.id = CAST(:to AS uuid) AND u.is_active)"""

# Why auto mode held an item, by the same tests AUTO_ACCEPT_SQL applies, first failing test wins. not_applied: the item
# passes every test now but was not accepted (auto acceptance undone, or the mode switched on after the batch).
HELD_REASON_OF = f"""CASE WHEN {MODE_OF.format(t="it")} <> 'auto' THEN 'manual_mode'
         WHEN it.proposal_source IS DISTINCT FROM 'rule' THEN 'not_rule_proposal'
         WHEN {SCORE_OF.format(t="it")} < {THRESHOLD_OF.format(t="it")} THEN 'low_confidence'
         WHEN NOT {has_value_sql("it.proposed_value")} THEN 'no_value'
         ELSE 'not_applied' END"""

QUEUE_SQL = """
    SELECT it.id, it.batch_id, b.name AS batch_name, it.module, it.check_id, it.record_key, it.field,
           it.current_value, it.proposed_value, it.proposal_source, it.confidence, it.basis, it.assigned_to,
           u.email AS assignee_email, it.assigned_at, it.assigned_by, {mode} AS mode, {held} AS held_reason
      FROM remediation_items it
      JOIN remediation_batches b ON b.id = it.batch_id AND b.status = 'draft'
      LEFT JOIN users u ON u.id = it.assigned_to
     WHERE it.tenant_id = CAST(:tid AS uuid) AND NOT it.accepted AND {who}
     ORDER BY it.module, it.check_id, it.record_key LIMIT :limit""".replace("{mode}", MODE_OF.format(t="it")) \
    .replace("{held}", HELD_REASON_OF)

# Accept the proposed values in one steward's own queue (draft batches, assigned to :actor, a value to write). Four
# eyes: never in a batch the actor created, same as the batch accept.
ACCEPT_QUEUE_SQL = f"""
    UPDATE remediation_items it SET accepted = true, updated_at = now()
      FROM remediation_batches b
     WHERE b.id = it.batch_id AND b.status = 'draft' AND it.tenant_id = CAST(:tid AS uuid)
       AND it.assigned_to = CAST(:actor AS uuid) AND NOT it.accepted
       AND {has_value_sql("it.proposed_value")}
       AND (b.created_by IS NULL OR b.created_by IS DISTINCT FROM CAST(:actor AS uuid))
       AND (CAST(:ids AS uuid[]) IS NULL OR it.id = ANY(CAST(:ids AS uuid[])))
    RETURNING it.id"""

QUEUE_COLUMNS = ("module", "check_id", "record_key", "field", "current_value", "proposed_value", "proposal_source",
                 "confidence", "basis", "batch_name")


def queue_xlsx(rows: list[dict]) -> bytes:
    """The queue as an Excel sheet, one row per held fix, with the same columns the screen shows."""
    from io import BytesIO

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "My queue"
    ws.append(list(QUEUE_COLUMNS))
    for r in rows:
        ws.append(["" if r.get(c) is None else str(r.get(c)) for c in QUEUE_COLUMNS])
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


# Batches auto mode acted on (at least one auto acceptance), newest first, with what it accepted and what it held.
# :module keeps batches holding that object's fixes; :vid batches made from that run's findings (filter.version_id).
AUTO_BATCHES_SQL = """
    SELECT b.id, b.name, b.status, b.created_at, b.filter->>'version_id' AS version_id,
           ARRAY_REMOVE(ARRAY_AGG(DISTINCT it.module), NULL) AS modules, COUNT(it.id) AS items,
           COUNT(it.id) FILTER (WHERE it.accepted AND EXISTS (SELECT 1 FROM remediation_events e
                 WHERE e.item_id = it.id AND e.action = 'auto_accepted')) AS auto_accepted,
           COUNT(it.id) FILTER (WHERE NOT it.accepted) AS held,
           COUNT(it.id) FILTER (WHERE NOT it.accepted AND it.assigned_to IS NULL) AS unrouted
      FROM remediation_batches b JOIN remediation_items it ON it.batch_id = b.id
     WHERE b.tenant_id = CAST(:tid AS uuid)
       AND EXISTS (SELECT 1 FROM remediation_events e WHERE e.batch_id = b.id AND e.action = 'auto_accepted')
       AND (CAST(:module AS text) IS NULL OR EXISTS (SELECT 1 FROM remediation_items m
             WHERE m.batch_id = b.id AND m.module = CAST(:module AS text)))
       AND (CAST(:vid AS text) IS NULL OR b.filter->>'version_id' = CAST(:vid AS text))
     GROUP BY b.id ORDER BY b.created_at DESC LIMIT :limit"""

# Objects with fixes or a mode, how many fixes are held without a steward, and whether anyone stewards them.
GAPS_SQL = """
    SELECT m.module, COALESCE((SELECT cm.mode FROM cleansing_modes cm WHERE cm.tenant_id = CAST(:tid AS uuid)
                                AND cm.module = m.module AND cm.rule_id IS NULL), 'manual') AS mode,
           EXISTS (SELECT 1 FROM steward_assignments sa WHERE sa.tenant_id = CAST(:tid AS uuid)
                    AND sa.module = m.module AND sa.steward_user_id IS NOT NULL)
        OR EXISTS (SELECT 1 FROM data_owners d WHERE d.tenant_id = CAST(:tid AS uuid) AND d.kind = 'object'
                    AND d.ref = m.module AND COALESCE(d.steward_user_id, d.owner_user_id) IS NOT NULL) AS has_steward,
           (SELECT COUNT(*) FROM remediation_items it JOIN remediation_batches b ON b.id = it.batch_id
             WHERE it.tenant_id = CAST(:tid AS uuid) AND it.module = m.module AND b.status = 'draft'
               AND NOT it.accepted AND it.assigned_to IS NULL) AS unrouted
      FROM (SELECT DISTINCT module FROM remediation_items WHERE tenant_id = CAST(:tid AS uuid)
            UNION SELECT module FROM cleansing_modes WHERE tenant_id = CAST(:tid AS uuid)) m
     ORDER BY has_steward, unrouted DESC, m.module"""

UNDO_AUTO_SQL = """
    UPDATE remediation_items it SET accepted = false, updated_at = now()
     WHERE it.batch_id = CAST(:bid AS uuid) AND it.accepted
       AND EXISTS (SELECT 1 FROM remediation_events e WHERE e.item_id = it.id AND e.action = 'auto_accepted')
       AND NOT EXISTS (SELECT 1 FROM remediation_events e WHERE e.item_id = it.id AND e.action = 'accepted')
    RETURNING it.id"""

UPSERT_MODE_SQL = """
    INSERT INTO cleansing_modes (tenant_id, module, rule_id, mode, threshold, set_by)
    VALUES (CAST(:tid AS uuid), :module, :rule_id, :mode, :threshold, CAST(:uid AS uuid))
    ON CONFLICT (tenant_id, module, COALESCE(rule_id, '')) DO UPDATE
       SET mode = EXCLUDED.mode, threshold = EXCLUDED.threshold, set_by = EXCLUDED.set_by, set_at = now()"""


def event_sql(with_to: bool = False) -> str:
    return EVENT_SQL.format(to=":to" if with_to else "NULL")


def apply_mode(session, tenant_id: str, batch_id: str) -> dict:
    """Auto-accept what Auto mode allows in a new batch, then route every held fix to its steward (sync)."""
    accepted = [str(r[0]) for r in session.execute(text(AUTO_ACCEPT_SQL), {"bid": str(batch_id)})]
    auto_batch = None
    if accepted:
        session.execute(text(event_sql()), {"uid": None, "label": AUTO_LABEL, "action": "auto_accepted",
                                            "ids": accepted})
        total = session.execute(text("SELECT COUNT(*) FROM remediation_items WHERE batch_id = CAST(:bid AS uuid)"),
                                {"bid": str(batch_id)}).scalar() or 0
        if total == len(accepted):
            session.execute(text(WHOLE_AUTO_SQL), {"bid": str(batch_id), "label": AUTO_LABEL})
            auto_batch = str(batch_id)
        else:
            auto_batch = str(session.execute(text(AUTO_BATCH_SQL), {"bid": str(batch_id), "label": AUTO_LABEL})
                             .scalar())
            session.execute(text(MOVE_ITEMS_SQL), {"to": auto_batch, "ids": accepted})
            session.execute(text(MOVE_EVENTS_SQL), {"to": auto_batch, "ids": accepted})
    routed = session.execute(text(ROUTE_HELD_SQL), {"bid": str(batch_id)}).all()
    by_user: dict[str, list[str]] = {}
    for iid, uid in routed:
        if uid:
            by_user.setdefault(str(uid), []).append(str(iid))
    for uid, ids in by_user.items():
        session.execute(text(event_sql(True)), {"uid": None, "label": AUTO_LABEL, "action": "routed",
                                                "ids": ids, "to": uid})
    return {"auto_accepted": len(accepted), "auto_batch_id": auto_batch, "held": len(routed),
            "routed": sum(len(v) for v in by_user.values()),
            "unrouted": len(routed) - sum(len(v) for v in by_user.values())}


def suggest_threshold(curve: Optional[list[dict]], target: float = 0.95, min_n: int = 30) -> dict:
    """The lowest confidence score whose steward-kept share is at least ``target`` with 95% confidence (the Wilson
    lower bound of its isotonic block, fix_calibration.fit), so auto mode accepts only what stewards keep. Too few
    decisions, or no block good enough: the default 0.9 stands and ``reason`` says why."""
    from api.services.fix_calibration import wilson

    blocks = [b for b in (curve or []) if b["n"] >= min_n]
    for b in sorted(blocks, key=lambda x: x["lo"]):
        low = wilson(b["k"], b["n"])[0]
        if low >= target:
            return {"threshold": round(b["lo"], 3), "calibrated": True, "n": b["n"], "kept": b["k"],
                    "low": round(low, 3), "reason": f"stewards kept {b['k']:,} of {b['n']:,} proposals scored "
                                                    f"{b['lo']:.2f} or more; at least {low:.0%} with 95% confidence"}
    n = sum(b["n"] for b in curve or [])
    why = (f"fewer than {min_n} steward decisions in any band ({n} in all)" if not blocks
           else f"no band of proposals was kept at least {target:.0%} of the time with 95% confidence")
    return {"threshold": DEFAULT_THRESHOLD, "calibrated": False, "n": n, "kept": None, "low": None,
            "reason": f"{why}; the default of {DEFAULT_THRESHOLD} (a high rating) stands"}


def check_mode(mode: str) -> Optional[str]:
    """Error text for a bad mode, else None."""
    return None if mode in MODES else f"mode must be one of {', '.join(MODES)}"
