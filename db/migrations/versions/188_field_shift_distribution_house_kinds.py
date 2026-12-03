"""field_shift_anomalies distribution_shift kind; learned_rule_proposals required and unique kinds

Revision ID: 188
Revises: 187
Create Date: 2026-12-03

api/services/anomaly_shifts.py now reports code-mix drift (Population Stability Index over the codes two runs
both hold) as kind 'distribution_shift'. The kind CHECK from migration 127 is widened to allow it.
checks/house_rules.py now mines 'required' (null_check) and 'unique' (uniqueness_check) house rules; the kind CHECK
from migration 109 is widened to allow them.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "188"
down_revision: Union[str, None] = "187"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE field_shift_anomalies DROP CONSTRAINT IF EXISTS field_shift_anomalies_kind_check")
    op.execute("ALTER TABLE field_shift_anomalies ADD CONSTRAINT field_shift_anomalies_kind_check "
               "CHECK (kind IN ('null_spike', 'unexpected_code', 'distribution_shift'))")
    op.drop_constraint("ck_learned_rule_kind", "learned_rule_proposals", type_="check")
    op.create_check_constraint("ck_learned_rule_kind", "learned_rule_proposals",
                               "kind IN ('dependency', 'value_set', 'format', 'range', 'null', 'invalid_value', "
                               "'required', 'unique')")


def downgrade() -> None:
    op.execute("DELETE FROM learned_rule_proposals WHERE kind IN ('required', 'unique')")
    op.drop_constraint("ck_learned_rule_kind", "learned_rule_proposals", type_="check")
    op.create_check_constraint("ck_learned_rule_kind", "learned_rule_proposals",
                               "kind IN ('dependency', 'value_set', 'format', 'range', 'null', 'invalid_value')")
    op.execute("DELETE FROM field_shift_anomalies WHERE kind = 'distribution_shift'")
    op.execute("ALTER TABLE field_shift_anomalies DROP CONSTRAINT IF EXISTS field_shift_anomalies_kind_check")
    op.execute("ALTER TABLE field_shift_anomalies ADD CONSTRAINT field_shift_anomalies_kind_check "
               "CHECK (kind IN ('null_spike', 'unexpected_code'))")
