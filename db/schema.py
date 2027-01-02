"""
Meridian database schema for single-tenant deployments.

ARCHITECTURE: Single-tenant per deployment
  - Each customer gets their own PostgreSQL database instance
  - The tenants table contains ONE row (the customer's tenant record)
  - No multi-tenant isolation logic needed in application code
  - RLS policies exist for defense-in-depth (app.tenant_id session variable)
  
See: docs/ARCHITECTURE.md for detailed design rationale.
"""

import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, relationship
from sqlalchemy import Float


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    """Meridian customer tenant (single row per deployment).
    
    In single-tenant architecture, this table contains exactly one row:
    the customer who owns this deployed instance.
    """
    __tablename__ = "tenants"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(Text, nullable=False)
    licensed_modules = Column(ARRAY(Text), nullable=False, server_default="{}")
    dqs_weights = Column(JSONB, nullable=True)
    alert_thresholds = Column(JSONB, nullable=True)
    cost_model = Column(JSONB, nullable=True)  # overrides of checks/cost_model.yaml
    retention = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))  # api/services/retention.py
    stripe_customer_id = Column(Text, nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    jwt_secret = Column(Text, nullable=True)
    # Migration 197: 32 random bytes keying the decision ledger's key_hash and input hashes. Never rotated.
    ledger_hash_key = Column(LargeBinary, nullable=False,
                             server_default=text("decode(replace(gen_random_uuid()::text || gen_random_uuid()::text, "
                                                 "'-', ''), 'hex')"))
    default_role = Column(Text, nullable=True, server_default="analyst")
    # Sandbox mode (migration 115, api/services/sandbox.py): nothing leaves the deployment while true.
    sandbox = Column(Boolean, nullable=False, server_default=text("false"))
    sandbox_since = Column(DateTime(timezone=True), nullable=True)
    sandbox_by = Column(Text, nullable=True)
    llm_config = Column(JSONB, nullable=True)
    # OIDC sign-in (migration 098; api/services/oidc.py): issuer, client_id, client_secret_encrypted, display_name,
    # allowed_domains, default_role, enforce. NULL until an admin configures it.
    sso_config = Column(JSONB, nullable=True)
    # Session lifetimes and two-step sign-in (migration 261; api/services/local_auth.SessionPolicy).
    session_idle_minutes = Column(Integer, nullable=False, server_default="30")
    session_absolute_hours = Column(Integer, nullable=False, server_default="12")
    mfa_required = Column(Boolean, nullable=False, server_default=text("false"))

    versions = relationship("AnalysisVersion", back_populates="tenant")
    findings = relationship("Finding", back_populates="tenant")
    users = relationship("User", back_populates="tenant")
    notifications = relationship("Notification", back_populates="tenant")


class AnalysisVersion(Base):
    __tablename__ = "analysis_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )
    run_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
    label = Column(Text, nullable=True)
    # 1-based within the lineage (the system, or "upload"), so "run 2" identifies a re-run even when
    # two ran the same day; parent_version_id points at the run this one repeats (migration 093).
    run_number = Column(Integer, nullable=True)
    parent_version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="SET NULL"),
                               nullable=True)
    dqs_summary = Column(JSONB, nullable=True)
    metadata_ = Column("metadata", JSONB, nullable=True)
    # target system + templates chosen at extraction start, and each auto-fill outcome (migration 168)
    extract_target = Column(JSONB, nullable=True)
    status = Column(
        String(20), nullable=False, server_default="pending"
    )

    config_match_summary = Column(JSONB, nullable=True)

    tenant = relationship("Tenant", back_populates="versions")
    findings = relationship("Finding", back_populates="version")
    config_matches = relationship("ConfigMatch", back_populates="version")


class Finding(Base):
    __tablename__ = "findings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_id = Column(
        UUID(as_uuid=True),
        ForeignKey("analysis_versions.id"),
        nullable=False,
    )
    tenant_id = Column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )
    module = Column(Text, nullable=False)
    check_id = Column(Text, nullable=False)
    severity = Column(Text, nullable=False)
    dimension = Column(Text, nullable=False)
    affected_count = Column(Integer, nullable=False, server_default="0")
    total_count = Column(Integer, nullable=False, server_default="0")
    pass_rate = Column(Numeric, nullable=True)
    details = Column(JSONB, nullable=True)
    remediation_text = Column(Text, nullable=True)
    rule_context = Column(JSONB, nullable=True)
    value_fix_map = Column(JSONB, nullable=True)
    record_fixes = Column(JSONB, nullable=True)
    cost_at_risk = Column(Numeric, nullable=True)   # checks/cost.py
    cost_formula = Column(Text, nullable=True)
    impact_score = Column(Numeric, nullable=True)   # $ at risk × blocked features × severity
    finding_type = Column(Text, nullable=False, server_default="rule")  # rule | anomaly (migration 054)
    # Rule result identity (migration 210, api/services/rule_identity.py): the logic that ran, its readable
    # revision, the sealed snapshot it ran on, and whether the rule was advisory in this run.
    rule_hash = Column(Text, nullable=True)
    rule_revision = Column(Integer, nullable=True)
    snapshot_id = Column(UUID(as_uuid=True), nullable=True)
    advisory = Column(Boolean, nullable=False, server_default=text("false"))
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    version = relationship("AnalysisVersion", back_populates="findings")
    tenant = relationship("Tenant", back_populates="findings")

    __table_args__ = (
        UniqueConstraint("version_id", "check_id", "tenant_id", name="uq_findings_version_check_tenant"),
        Index("ix_findings_tenant_version", "tenant_id", "version_id"),
        Index("ix_findings_tenant_check_hash", "tenant_id", "check_id", "rule_hash"),
        Index("ix_findings_tenant_module_severity", "tenant_id", "module", "severity"),
    )


class ConfigMatch(Base):
    __tablename__ = "config_matches"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_id = Column(
        UUID(as_uuid=True),
        ForeignKey("analysis_versions.id"),
        nullable=False,
    )
    tenant_id = Column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )
    module = Column(Text, nullable=False)
    check_id = Column(Text, nullable=False)
    record_key = Column(Text, nullable=True)
    field = Column(Text, nullable=True)
    actual_value = Column(Text, nullable=True)
    std_rule_expectation = Column(Text, nullable=True)
    classification = Column(Text, nullable=False)
    config_evidence = Column(Text, nullable=True)
    recommended_action = Column(Text, nullable=True)
    sap_tcode = Column(Text, nullable=True)
    fix_priority = Column(Integer, nullable=True, server_default="2")
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    version = relationship("AnalysisVersion", back_populates="config_matches")

    __table_args__ = (
        Index("ix_config_matches_version", "version_id", "tenant_id"),
        Index("ix_config_matches_classification", "tenant_id", "classification"),
        Index("ix_config_matches_module", "tenant_id", "module"),
    )


class Report(Base):
    __tablename__ = "reports"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_id = Column(
        UUID(as_uuid=True),
        ForeignKey("analysis_versions.id"),
        nullable=False,
    )
    tenant_id = Column(
        UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False
    )
    report_json = Column(JSONB, nullable=True)
    pdf_path = Column(Text, nullable=True)
    generated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    __table_args__ = (
        Index("ix_reports_tenant_version", "tenant_id", "version_id"),
        # Two callsites (workers/tasks/run_checks.py + agents/orchestrator.py)
        # use INSERT ... ON CONFLICT (version_id, tenant_id) to upsert
        # reports idempotently. Without this unique constraint Postgres
        # rejects with "no unique or exclusion constraint matching the
        # ON CONFLICT specification" — caught when the deterministic
        # report pathway silently lost every write.
        UniqueConstraint("version_id", "tenant_id", name="uq_reports_version_tenant"),
    )


class CleaningRule(Base):
    __tablename__ = "cleaning_rules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    object_type = Column(Text, nullable=False)
    category = Column(Text, nullable=False)  # dedup|standardisation|enrichment|validation|lifecycle
    name = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    detection_logic = Column(Text, nullable=True)
    correction_logic = Column(Text, nullable=True)
    risk_level = Column(Text, nullable=False, server_default="medium")
    automation_level = Column(Text, nullable=False, server_default="single_approval")
    approval_required = Column(Boolean, nullable=False, server_default="true")
    is_active = Column(Boolean, nullable=False, server_default="true")
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class CleaningQueue(Base):
    __tablename__ = "cleaning_queue"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    rule_id = Column(UUID(as_uuid=True), ForeignKey("cleaning_rules.id"), nullable=True)
    object_type = Column(Text, nullable=False)
    status = Column(Text, nullable=False, server_default="detected")
    confidence = Column(Numeric, nullable=True)
    record_key = Column(Text, nullable=False)
    record_data_before = Column(JSONB, nullable=True)
    record_data_after = Column(JSONB, nullable=True)
    survivor_key = Column(Text, nullable=True)
    merge_preview = Column(JSONB, nullable=True)
    priority = Column(Integer, nullable=False, server_default="50")
    assigned_to = Column(UUID(as_uuid=True), nullable=True)
    detected_at = Column(DateTime(timezone=True), server_default=text("now()"))
    approved_by = Column(UUID(as_uuid=True), nullable=True)
    applied_at = Column(DateTime(timezone=True), nullable=True)
    rollback_deadline = Column(DateTime(timezone=True), nullable=True)
    batch_id = Column(UUID(as_uuid=True), nullable=True)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id"), nullable=True)
    golden_record_id = Column(UUID(as_uuid=True), nullable=True)  # migration 020
    golden_field_value = Column(Text, nullable=True)
    check_id = Column(Text, nullable=True)  # the check this proposal fixes (migration 086)
    field = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_cleaning_queue_tenant_status", "tenant_id", "status"),
        Index("ix_cleaning_queue_tenant_object", "tenant_id", "object_type"),
    )


class CleaningAudit(Base):
    __tablename__ = "cleaning_audit"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    queue_id = Column(UUID(as_uuid=True), ForeignKey("cleaning_queue.id"), nullable=False)
    rule_id = Column(UUID(as_uuid=True), nullable=True)
    action = Column(Text, nullable=False)
    actor_id = Column(UUID(as_uuid=True), nullable=True)
    actor_name = Column(Text, nullable=True)
    record_key = Column(Text, nullable=False)
    object_type = Column(Text, nullable=False)
    data_before = Column(JSONB, nullable=True)
    data_after = Column(JSONB, nullable=True)
    metadata_ = Column("metadata", JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_cleaning_audit_tenant_queue", "tenant_id", "queue_id"),
    )


class DedupCandidate(Base):
    __tablename__ = "dedup_candidates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    object_type = Column(Text, nullable=False)
    record_key_a = Column(Text, nullable=False)
    record_key_b = Column(Text, nullable=False)
    match_score = Column(Numeric, nullable=False)
    match_method = Column(Text, nullable=False)
    match_fields = Column(JSONB, nullable=True)
    status = Column(Text, nullable=False, server_default="pending")
    survivor_key = Column(Text, nullable=True)
    merged_at = Column(DateTime(timezone=True), nullable=True)
    merged_by = Column(UUID(as_uuid=True), nullable=True)
    merge_reason = Column(Text, nullable=True)  # the steward's reason for the merge (migration 091)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_dedup_candidates_tenant_object", "tenant_id", "object_type"),
    )


class CleaningMetric(Base):
    __tablename__ = "cleaning_metrics"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    period = Column(Text, nullable=False)
    period_type = Column(Text, nullable=False)
    object_type = Column(Text, nullable=False)
    detected = Column(Integer, nullable=False, server_default="0")
    recommended = Column(Integer, nullable=False, server_default="0")
    approved = Column(Integer, nullable=False, server_default="0")
    rejected = Column(Integer, nullable=False, server_default="0")
    applied = Column(Integer, nullable=False, server_default="0")
    verified = Column(Integer, nullable=False, server_default="0")
    rolled_back = Column(Integer, nullable=False, server_default="0")
    auto_approved = Column(Integer, nullable=False, server_default="0")
    avg_review_hours = Column(Numeric, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("tenant_id", "period", "period_type", "object_type", name="uq_cleaning_metrics_tenant_period"),
    )


class StewardMetric(Base):
    __tablename__ = "steward_metrics"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    user_id = Column(UUID(as_uuid=True), nullable=True)
    period = Column(Text, nullable=False)
    items_processed = Column(Integer, nullable=False, server_default="0")
    items_approved = Column(Integer, nullable=False, server_default="0")
    items_rejected = Column(Integer, nullable=False, server_default="0")
    items_applied = Column(Integer, nullable=False, server_default="0")
    total_review_hours = Column(Numeric, nullable=False, server_default="0")
    exceptions_resolved = Column(Integer, nullable=False, server_default="0")
    dqs_impact = Column(Numeric, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


# ── Phase B: Exception management ────────────────────────────────────────────


class Exception_(Base):
    __tablename__ = "exceptions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    type = Column(Text, nullable=False)
    category = Column(Text, nullable=False)
    severity = Column(Text, nullable=False)
    status = Column(Text, nullable=False, server_default="open")
    title = Column(Text, nullable=False)
    description = Column(Text, nullable=False)
    source_system = Column(Text, nullable=True)
    source_reference = Column(Text, nullable=True)
    affected_records = Column(JSONB, nullable=True)
    estimated_impact_zar = Column(Numeric, nullable=True)
    assigned_to = Column(UUID(as_uuid=True), nullable=True)
    escalation_tier = Column(Integer, nullable=False, server_default="1")
    sla_deadline = Column(DateTime(timezone=True), nullable=True)
    root_cause_category = Column(Text, nullable=True)
    resolution_type = Column(Text, nullable=True)
    resolution_notes = Column(Text, nullable=True)
    linked_finding_id = Column(UUID(as_uuid=True), ForeignKey("findings.id"), nullable=True)
    linked_cleaning_id = Column(UUID(as_uuid=True), ForeignKey("cleaning_queue.id"), nullable=True)
    billing_tier = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    closed_at = Column(DateTime(timezone=True), nullable=True)

    comments = relationship("ExceptionComment", back_populates="exception")

    __table_args__ = (
        Index("ix_exceptions_tenant_status", "tenant_id", "status"),
        Index("ix_exceptions_tenant_type", "tenant_id", "type"),
        Index("ix_exceptions_tenant_severity", "tenant_id", "severity"),
        Index("ix_exceptions_sla_deadline", "sla_deadline"),
        # Scan identity: run_exception_scan upserts on this (migration 061).
        Index("uq_exceptions_scan_identity", "tenant_id", "type", "source_reference", unique=True,
              postgresql_where=text("type IN ('sap_transaction', 'custom_business') "
                                    "AND source_reference IS NOT NULL")),
    )


class ExceptionComment(Base):
    __tablename__ = "exception_comments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    exception_id = Column(UUID(as_uuid=True), ForeignKey("exceptions.id"), nullable=False)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    user_id = Column(UUID(as_uuid=True), nullable=True)
    user_name = Column(Text, nullable=False)
    body = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    exception = relationship("Exception_", back_populates="comments")

    __table_args__ = (
        Index("ix_exception_comments_exception", "exception_id"),
    )


class ExceptionRule(Base):
    __tablename__ = "exception_rules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    name = Column(Text, nullable=False)
    description = Column(Text, nullable=False)
    rule_type = Column(Text, nullable=False)
    object_type = Column(Text, nullable=False)
    condition = Column(Text, nullable=False)
    severity = Column(Text, nullable=False)
    auto_assign_to = Column(UUID(as_uuid=True), nullable=True)
    is_active = Column(Boolean, nullable=False, server_default="false")
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_exception_rules_tenant", "tenant_id"),
    )


class ExceptionBilling(Base):
    __tablename__ = "exception_billing"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    period = Column(Text, nullable=False)
    tier1_count = Column(Integer, nullable=False, server_default="0")
    tier2_count = Column(Integer, nullable=False, server_default="0")
    tier3_count = Column(Integer, nullable=False, server_default="0")
    tier4_count = Column(Integer, nullable=False, server_default="0")
    tier1_amount = Column(Numeric, nullable=False, server_default="0")
    tier2_amount = Column(Numeric, nullable=False, server_default="0")
    tier3_amount = Column(Numeric, nullable=False, server_default="0")
    tier4_amount = Column(Numeric, nullable=False, server_default="0")
    base_fee = Column(Numeric, nullable=False, server_default="8000")
    total_amount = Column(Numeric, nullable=False, server_default="0")
    stripe_invoice_id = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("tenant_id", "period", name="uq_exception_billing_tenant_period"),
    )


# ── Phase C: Analytics ───────────────────────────────────────────────────────


class DqsHistory(Base):
    __tablename__ = "dqs_history"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    system_id = Column(UUID(as_uuid=True), nullable=True)  # NULL = file upload (migration 067)
    module_id = Column(Text, nullable=False)
    dqs_score = Column(Numeric, nullable=False)
    completeness = Column(Numeric, nullable=True)
    accuracy = Column(Numeric, nullable=True)
    consistency = Column(Numeric, nullable=True)
    timeliness = Column(Numeric, nullable=True)
    uniqueness = Column(Numeric, nullable=True)
    validity = Column(Numeric, nullable=True)
    finding_count = Column(Integer, nullable=False, server_default="0")
    recorded_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_dqs_history_tenant_module_recorded", "tenant_id", "module_id", "recorded_at"),
    )


class ImpactRecord(Base):
    __tablename__ = "impact_records"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id"), nullable=False)
    category = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    annual_risk_zar = Column(Numeric, nullable=False, server_default="0")
    mitigated_zar = Column(Numeric, nullable=False, server_default="0")
    finding_count = Column(Integer, nullable=False, server_default="0")
    calculation_method = Column(Text, nullable=True)
    recorded_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_impact_records_tenant_version", "tenant_id", "version_id"),
    )


class CostAvoidance(Base):
    __tablename__ = "cost_avoidance"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    period = Column(Text, nullable=False)
    subscription_cost_zar = Column(Numeric, nullable=False, server_default="0")
    risk_mitigated_zar = Column(Numeric, nullable=False, server_default="0")
    exceptions_value_zar = Column(Numeric, nullable=False, server_default="0")
    cleaning_value_zar = Column(Numeric, nullable=False, server_default="0")
    cumulative_roi_multiple = Column(Numeric, nullable=False, server_default="0")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("tenant_id", "period", name="uq_cost_avoidance_tenant_period"),
    )


# ── Phase D: Contracts ──────────────────────────────────────────────────────


class Contract(Base):
    __tablename__ = "contracts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    name = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    producer = Column(Text, nullable=False)
    consumer = Column(Text, nullable=False)
    schema_contract = Column(JSONB, nullable=True)
    quality_contract = Column(JSONB, nullable=True)
    freshness_contract = Column(JSONB, nullable=True)
    volume_contract = Column(JSONB, nullable=True)
    # migration 110: an enforced contract's breaches block pinning a baseline; thresholds per object
    enforce = Column(Boolean, nullable=False, server_default=text("false"))
    thresholds = Column(JSONB, nullable=True)
    status = Column(Text, nullable=False, server_default="draft")
    created_by = Column(UUID(as_uuid=True), nullable=True)
    approved_by = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    activated_at = Column(DateTime(timezone=True), nullable=True)
    expires_at = Column(DateTime(timezone=True), nullable=True)
    version = Column(Integer, nullable=False, server_default="1")  # the live version; history in contract_versions (104)
    record_contract = Column(JSONB, nullable=True)  # migration 229: per changed-record clauses (W5 section 7.2)

    compliance_history = relationship("ContractComplianceHistory", back_populates="contract")

    __table_args__ = (
        Index("ix_contracts_tenant_status", "tenant_id", "status"),
    )


class ContractComplianceHistory(Base):
    __tablename__ = "contract_compliance_history"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    contract_id = Column(UUID(as_uuid=True), ForeignKey("contracts.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id"), nullable=True)
    completeness_actual = Column(Numeric, nullable=True)
    accuracy_actual = Column(Numeric, nullable=True)
    consistency_actual = Column(Numeric, nullable=True)
    timeliness_actual = Column(Numeric, nullable=True)
    uniqueness_actual = Column(Numeric, nullable=True)
    validity_actual = Column(Numeric, nullable=True)
    overall_compliant = Column(Boolean, nullable=False, server_default="false")
    violations = Column(JSONB, nullable=True)
    recorded_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    contract = relationship("Contract", back_populates="compliance_history")

    __table_args__ = (
        Index("ix_contract_compliance_tenant_contract_recorded", "tenant_id", "contract_id", "recorded_at"),
    )


# ── Phase F: RBAC & Notifications ─────────────────────────────────────────


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("uq_users_tenant_external_subject", "tenant_id", "external_subject", unique=True,
              postgresql_where=text("external_subject IS NOT NULL")),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    clerk_user_id = Column(Text, nullable=True, unique=True)
    email = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    role = Column(Text, nullable=False, server_default="analyst")
    permissions = Column(JSONB, nullable=True)
    password_hash = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, server_default="true")
    # On first login with a default / seeded password, the user must
    # rotate it before anything else works. Forced via
    # `must_change_password` on the login response — the frontend
    # routes to a password-change screen and every other API call
    # returns 409 until rotation completes.
    must_change_password = Column(Boolean, nullable=False, server_default="false")
    # Session revocation (migration 092): access tokens carry it as the `tv` claim and
    # LocalAuthMiddleware rejects a lower one. Password change/reset and deactivation add one.
    token_version = Column(Integer, nullable=False, server_default="0")
    last_login = Column(DateTime(timezone=True), nullable=True)
    # Invite lifecycle and per-account lockout (migration 096). invite_status: queued|sent|failed|accepted.
    invited_at = Column(DateTime(timezone=True), nullable=True)
    invite_sent_at = Column(DateTime(timezone=True), nullable=True)
    invite_status = Column(Text, nullable=True)
    invite_expires_at = Column(DateTime(timezone=True), nullable=True)
    failed_login_count = Column(Integer, nullable=False, server_default="0")
    locked_until = Column(DateTime(timezone=True), nullable=True)
    password_changed_at = Column(DateTime(timezone=True), nullable=True)
    # OIDC `sub` of the linked identity (migration 098); unique per tenant where set.
    external_subject = Column(Text, nullable=True)
    # Two-step sign-in (migration 261; api/routes/auth_mfa.py): the sealed TOTP secret, an enrolment awaiting its
    # first code, when it was confirmed, the last time step accepted and the Argon2id hashes of unused recovery codes.
    mfa_secret = Column(Text, nullable=True)
    mfa_pending_secret = Column(Text, nullable=True)
    mfa_enabled_at = Column(DateTime(timezone=True), nullable=True)
    mfa_last_step = Column(BigInteger, nullable=True)
    mfa_recovery_hashes = Column(ARRAY(Text), nullable=True)
    # Validated by api/routes/preferences.py (theme, density, locale, saved views, ...).
    preferences = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    # The person this user reports to, for the workflow assignee rule "requester's manager" (migration 119).
    manager_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    tenant = relationship("Tenant", back_populates="users")
    notifications = relationship("Notification", back_populates="user")


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    type = Column(Text, nullable=False)  # finding|cleaning|exception|approval|digest|warning
    title = Column(Text, nullable=False)
    body = Column(Text, nullable=False)
    link = Column(Text, nullable=True)
    is_read = Column(Boolean, nullable=False, server_default="false")
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )

    tenant = relationship("Tenant", back_populates="notifications")
    user = relationship("User", back_populates="notifications")

    __table_args__ = (
        Index("ix_notifications_tenant_user_read_created", "tenant_id", "user_id", "is_read", "created_at"),
    )


# ── Phase H: MDM Sync Engine & AI Foundation ────────────────────────────────


class SAPSystem(Base):
    __tablename__ = "sap_systems"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    name = Column(Text, nullable=False)
    # RFC fields (nullable for cloud-only systems)
    host = Column(Text, nullable=True)
    client = Column(Text, nullable=True)
    sysnr = Column(Text, nullable=True)
    # RFC: per-system override of SAP_RFC_USER (falls back to the env var when
    # unset). Cloud: the basic-auth username (e.g. SuccessFactors username@company_id).
    username = Column(Text, nullable=True)
    description = Column(Text, nullable=True)
    environment = Column(Text, nullable=False, server_default="DEV")
    is_active = Column(Boolean, nullable=False, server_default="true")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    # Multi-system type support
    system_type = Column(Text, nullable=False, server_default="ecc")
    # Values: ecc, s4hana_onprem, s4hana_cloud, successfactors, concur, ariba, ewm, fieldglass, btp

    # Cloud-specific connection fields
    base_url = Column(Text, nullable=True)
    company_id = Column(Text, nullable=True)
    auth_type = Column(Text, nullable=True)  # basic, oauth2_client_credentials, oauth2_saml, oauth2_saml_idp, api_key
    client_id_encrypted = Column(Text, nullable=True)
    client_secret_encrypted = Column(Text, nullable=True)
    token_url = Column(Text, nullable=True)
    api_key_encrypted = Column(Text, nullable=True)
    private_key_encrypted = Column(Text, nullable=True)  # SF SAML bearer: OAuth client's X.509 key (migration 237)

    # Health tracking
    last_health_check = Column(DateTime(timezone=True), nullable=True)
    health_status = Column(Text, server_default="unknown")  # healthy, degraded, unreachable, auth_failed, unknown
    health_message = Column(Text, nullable=True)
    consecutive_failures = Column(Integer, server_default="0")

    # Config sync tracking
    config_last_synced_at = Column(DateTime(timezone=True), nullable=True)
    config_sync_status = Column(Text, server_default="never")  # never, syncing, synced, partial, failed
    # Source-design discovery (migration 047)
    discovery_status = Column(Text, nullable=True)  # running, complete, partial, failed
    discovered_at = Column(DateTime(timezone=True), nullable=True)
    sap_release = Column(Text, nullable=True)
    sap_product = Column(Text, nullable=True)  # ecc6 | s4hana | successfactors | …
    last_snapshot_id = Column(UUID(as_uuid=True), nullable=True)
    # Instance move (migration 185): nothing is written to a system until this is set
    migration_target = Column(Boolean, nullable=False, server_default="false")
    # a production system an administrator opened to write-back and moves (migration 259; live_write_gate)
    production_writes_allowed = Column(Boolean, nullable=False, server_default="false")

    # Source/target pairing (migration 075)
    role = Column(Text, nullable=False, server_default="source")  # source | target
    target_system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="SET NULL"), nullable=True)
    timezone = Column(Text, nullable=True)  # IANA zone for SAP dates (migration 079); NULL = Africa/Johannesburg
    # How an ABAP system's tables are read (migration 118, sap/extraction_plan.py EXTRACTION_PATHS):
    # table_reader | odp | odata | auto; and the table reader itself (NULL = MERIDIAN_RFC_READ_FUNCTION)
    extraction_path = Column(Text, nullable=False, server_default="table_reader")
    read_function = Column(Text, nullable=True)
    # RFC routing and Secure Network Communication (migration 150). Not secrets; SNC_LIB stays a deployment setting.
    saprouter = Column(Text, nullable=True)
    snc_mode = Column(Boolean, nullable=False, server_default="false")
    snc_partnername = Column(Text, nullable=True)
    snc_qop = Column(Text, nullable=True)
    snc_myname = Column(Text, nullable=True)
    # Clean-core interface policy (migration 258, sap/interface_register.py): released | classic | any;
    # NULL = MERIDIAN_INTERFACE_POLICY, else any
    interface_policy = Column(Text, nullable=True)
    # The Migration Cockpit's remote SAP HANA staging schema (migration 263, api/services/migration/staging_hana.py):
    # host, port, user, schema, encrypt, validate_certificate, and password_encrypted (credential_store)
    staging_db = Column(JSONB, nullable=True)

    credentials = relationship("SystemCredential", back_populates="system", cascade="all, delete-orphan")
    sync_profiles = relationship("SyncProfile", back_populates="system", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_sap_systems_tenant", "tenant_id"),
    )


class SystemCredential(Base):
    __tablename__ = "system_credentials"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)
    encrypted_password = Column(Text, nullable=False)
    key_version = Column(Integer, nullable=False, server_default="1")

    system = relationship("SAPSystem", back_populates="credentials")

    __table_args__ = (
        Index("ix_system_credentials_system", "system_id", unique=True),
    )


class SystemWriteCredential(Base):
    """The separate SAP write user of a system (migration 268); the read credential above never writes."""
    __tablename__ = "system_write_credentials"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False,
                       unique=True)
    username = Column(Text, nullable=False, server_default="")
    staging_user = Column(Text, nullable=True)
    secret_sealed = Column(Text, nullable=False)  # MERIDIAN_DATA_KEY (api/services/crypto.py)
    set_by = Column(UUID(as_uuid=True), nullable=True)
    set_by_email = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    rotated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class SyncProfile(Base):
    __tablename__ = "sync_profiles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)
    domain = Column(Text, nullable=False)
    tables = Column(ARRAY(Text), nullable=False, server_default="{}")
    schedule_cron = Column(Text, nullable=True)
    active = Column(Boolean, nullable=False, server_default="true")
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    next_run_at = Column(DateTime(timezone=True), nullable=True)
    ai_anomaly_baseline = Column(JSONB, nullable=True)

    # Module-aware sync (Phase 033)
    modules = Column(ARRAY(Text), server_default="{}", nullable=True)
    sync_type = Column(Text, server_default="data", nullable=True)  # data, config, both
    extraction_mode = Column(Text, server_default="full", nullable=True)  # full, delta, sample
    max_rows = Column(Integer, server_default="0", nullable=True)  # 0 = unlimited

    # Run schedule (migration 102): a label, the cadence preset chosen (NULL: custom cron) and the extraction scope
    name = Column(Text, nullable=True)
    preset = Column(Text, nullable=True)
    scope = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))

    system = relationship("SAPSystem", back_populates="sync_profiles")
    runs = relationship("SyncRun", back_populates="profile", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_sync_profiles_tenant", "tenant_id"),
        Index("ix_sync_profiles_system", "system_id"),
    )


class MigrationWave(Base):
    __tablename__ = "migration_waves"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    name = Column(Text, nullable=False)
    source_system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="SET NULL"), nullable=True)
    target_system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="SET NULL"), nullable=True)
    target_release = Column(Text, nullable=False, server_default="s4hana")
    modules = Column(ARRAY(Text), nullable=False, server_default="{}")
    target_date = Column(Date, nullable=True)
    stage = Column(Text, nullable=False, server_default="plan")  # plan|mock1|mock2|dress|cutover
    min_readiness = Column(Float, nullable=False, server_default="95")
    min_dqs = Column(Float, nullable=True)
    signed_off_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    signed_off_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("stage IN ('plan', 'mock1', 'mock2', 'dress', 'cutover')", name="ck_migration_waves_stage"),
        UniqueConstraint("tenant_id", "name", name="uq_migration_waves_tenant_name"),
        Index("ix_migration_waves_source", "tenant_id", "source_system_id"),
    )


class MigrationRun(Base):
    __tablename__ = "migration_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    mode = Column(Text, nullable=False)  # source_to_source | source_to_destination
    source_system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id"), nullable=True)
    dest_system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id"), nullable=True)
    wave_id = Column(UUID(as_uuid=True), ForeignKey("migration_waves.id", ondelete="SET NULL"), nullable=True)
    source_version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id"), nullable=True)
    target_release = Column(Text, nullable=True)  # s4hana (standard) when no target system is connected
    target_connected = Column(Boolean, server_default="false")
    records_total = Column(Integer, server_default="0")
    records_blocked = Column(Integer, server_default="0")
    modules = Column(ARRAY(Text), server_default="{}")
    status = Column(Text, server_default="queued")  # queued|running|analysed|exported|failed
    readiness_verdict = Column(Text, nullable=True)  # go|conditional|no-go
    readiness_score = Column(Float, nullable=True)
    critical_count = Column(Integer, server_default="0")
    gap_summary = Column(JSONB, nullable=True)
    task_id = Column(Text, nullable=True)
    error_detail = Column(Text, nullable=True)
    requested_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))
    stage = Column(Text, nullable=True)  # the wave's stage when the run was made, stamped by trigger (migration 223)
    staging_reconcile = Column(JSONB, nullable=True)  # the last staging reconciliation (migration 251)
    staging_filled = Column(JSONB, nullable=True)  # the last filled workbook dry-run: sha256, counts (migration 252)

    findings = relationship("MigrationGapFinding", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_migration_runs_tenant_status", "tenant_id", "status"),
        Index("ix_migration_runs_wave", "wave_id", "completed_at"),
    )


class MigrationGapFinding(Base):
    __tablename__ = "migration_gap_findings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    run_id = Column(UUID(as_uuid=True), ForeignKey("migration_runs.id", ondelete="CASCADE"), nullable=False)
    module = Column(Text, nullable=False)
    object_type = Column(Text, nullable=True)
    record_key = Column(Text, nullable=True)
    dest_table = Column(Text, nullable=True)
    field = Column(Text, nullable=True)
    gap_type = Column(Text, nullable=False)  # field_mapping|target_mandatory|value_domain|type_mismatch
    severity = Column(Text, server_default="medium")
    detail = Column(Text, nullable=True)
    status_source = Column(Text, nullable=True)
    domain_provenance = Column(Text, nullable=True)
    transfer_ready = Column(Boolean, server_default="false")
    source_table = Column(Text, nullable=True)
    source_field = Column(Text, nullable=True)
    source_value = Column(Text, nullable=True)
    target_value = Column(Text, nullable=True)
    provenance = Column(Text, nullable=True)
    grounded = Column(Boolean, server_default="true")
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (
        Index("ix_migration_gap_findings_run", "run_id"),
        Index("ix_migration_gap_findings_run_ready", "run_id", "transfer_ready"),
        Index("ix_migration_gap_findings_tenant", "tenant_id"),
    )


class MigrationExportFile(Base):
    __tablename__ = "migration_export_files"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    run_id = Column(UUID(as_uuid=True), ForeignKey("migration_runs.id", ondelete="CASCADE"), nullable=False)
    export_format = Column(Text, nullable=False)
    object_type = Column(Text, nullable=True)
    record_count = Column(Integer, server_default="0")
    record_keys = Column(ARRAY(Text), server_default="{}")
    filename = Column(Text, nullable=False)
    exported_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    snapshot_prefix = Column(Text, nullable=True)  # parquet of what was handed over (load + held back)
    snapshot_sha256 = Column(Text, nullable=True)
    snapshot_at = Column(DateTime(timezone=True), nullable=True)
    snapshot_error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (
        Index("ix_migration_export_files_run", "run_id"),
        Index("ix_migration_export_files_tenant", "tenant_id"),
    )


class TransferFieldMapping(Base):
    __tablename__ = "transfer_field_mappings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    module = Column(Text, nullable=False)
    source_field = Column(Text, nullable=False)
    source_data_type = Column(Text, nullable=True)
    dest_system_type = Column(Text, nullable=False)
    dest_table = Column(Text, nullable=True)
    dest_field = Column(Text, nullable=True)  # NULL ⇒ explicitly unmapped/skipped
    transform_note = Column(Text, nullable=True)
    is_confirmed = Column(Boolean, server_default="false")
    value_map = Column(Boolean, server_default="false")  # target value comes from transfer_value_mappings
    origin = Column(Text, server_default="steward")      # identity | sap_standard | steward
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=True)

    # unique (tenant, module, source_field, dest_system_type, dest_table, dest_field)
    # NULLS NOT DISTINCT — created in migration 048 (one source field may feed
    # several targets, e.g. LFA1.NAME1 → LFA1.NAME1 and BUT000.NAME_ORG1)
    __table_args__ = (
        Index("ix_transfer_field_mappings_tenant", "tenant_id"),
        Index("ix_transfer_field_mappings_lookup", "tenant_id", "module", "dest_system_type"),
    )


class FindingRecord(Base):
    """Every failing record key per (version, check) — see migration 049."""
    __tablename__ = "finding_records"

    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), primary_key=True)
    check_id = Column(Text, primary_key=True)
    module = Column(Text, nullable=False)
    grain = Column(Text, nullable=True)
    record_key = Column(Text, primary_key=True)
    field_values = Column(JSONB, nullable=True)  # rule columns, sensitive ones masked (migration 054)
    context = Column(JSONB, nullable=True)  # classification codes, checks/record_context.py (migration 122)
    input_hash = Column(LargeBinary, nullable=True)  # keyed digest of the judged values (migration 197)

    __table_args__ = (Index("ix_finding_records_tenant_record", "tenant_id", "record_key"),)


class SavedView(Base):
    """A user's named filter set for one page (migration 054)."""
    __tablename__ = "saved_views"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    user_id = Column(Text, nullable=False)
    route = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    filters = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    columns = Column(JSONB, nullable=True)   # column keys in order; NULL = the page's default (migration 101)
    density = Column(Text, nullable=True)    # compact|comfortable; NULL = the page's default (migration 101)
    shared = Column(Boolean, nullable=False, server_default=text("false"))  # every user sees it (migration 104)

    __table_args__ = (UniqueConstraint("tenant_id", "user_id", "route", "name", name="uq_saved_views_user_route_name"),)


class UndoAction(Base):
    """One mutating work decision with the inverse that reverts it within ten minutes (migration 100)."""
    __tablename__ = "undo_actions"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)
    payload = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    inverse = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    undone_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_undo_actions_tenant_user", "tenant_id", "user_id", text("created_at DESC")),)


class RecordIssue(Base):
    """One failing (scope, check, record) tracked across runs."""
    __tablename__ = "record_issues"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    scope = Column(Text, nullable=False)  # source system id, or 'upload'
    module = Column(Text, nullable=False)
    check_id = Column(Text, nullable=False)
    record_key = Column(Text, nullable=False)
    grain = Column(Text, nullable=True)
    severity = Column(Text, nullable=False)
    status = Column(Text, nullable=False, server_default="open")  # open|in_progress|accepted|resolved
    resolution = Column(Text, nullable=True)  # verified_fixed|accepted_risk|false_positive
    steward_verdict = Column(Text, nullable=True)  # real|false_positive — survives a re-open (migration 053)
    context = Column(JSONB, nullable=True)  # classification codes, set on every flag (migration 122)
    assigned_to = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    first_seen_version = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id"), nullable=False)
    last_seen_version = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id"), nullable=False)
    resolved_version = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id"), nullable=True)
    first_seen_at = Column(DateTime(timezone=True), server_default=text("now()"))
    last_seen_at = Column(DateTime(timezone=True), server_default=text("now()"))
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    reopened_count = Column(Integer, nullable=False, server_default="0")
    updated_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("tenant_id", "scope", "check_id", "record_key", name="uq_record_issues"),
        Index("ix_record_issues_queue", "tenant_id", "status", "module", "severity"),
        Index("ix_record_issues_assignee", "tenant_id", "assigned_to", "status"),
        Index("ix_record_issues_record", "tenant_id", "module", "record_key"),  # migration 116: record history
    )


class RecordIssueEvent(Base):
    __tablename__ = "record_issue_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    issue_id = Column(UUID(as_uuid=True), ForeignKey("record_issues.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), nullable=True)
    user_label = Column(Text, nullable=True)
    action = Column(Text, nullable=False)  # status|assign|comment|auto_resolved|reopened
    from_value = Column(Text, nullable=True)
    to_value = Column(Text, nullable=True)
    note = Column(Text, nullable=True)
    version_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (Index("ix_record_issue_events_issue", "issue_id", "created_at"),)


class WorkGroup(Base):
    """Steward work list: one row per (run, check) — api/services/worklist.py, migration 086."""
    __tablename__ = "work_groups"

    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), primary_key=True)
    check_id = Column(Text, primary_key=True)
    module = Column(Text, nullable=False)
    severity = Column(Text, nullable=False)
    sev_rank = Column(SmallInteger, nullable=False)
    dimension = Column(Text, nullable=True)
    message = Column(Text, nullable=True)
    field = Column(Text, nullable=True)
    records = Column(Integer, nullable=False, server_default="0")
    population = Column(Integer, nullable=True)
    proposed = Column(Integer, nullable=False, server_default="0")
    truncated = Column(Boolean, nullable=False, server_default=text("false"))
    statuses = Column(JSONB, nullable=False, server_default="{}")
    built_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (Index("ix_work_groups_rank", "tenant_id", "version_id", "sev_rank", "records"),)


class WorkRecord(Base):
    """Steward work list: one row per (run, object, record) — api/services/worklist.py, migration 086."""
    __tablename__ = "work_records"

    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), primary_key=True)
    scope = Column(Text, nullable=False)
    module = Column(Text, primary_key=True)
    record_key = Column(Text, primary_key=True)
    name = Column(Text, nullable=True)
    issues = Column(Integer, nullable=False)
    sev_rank = Column(SmallInteger, nullable=False)
    checks = Column(ARRAY(Text), nullable=False)
    proposed = Column(Integer, nullable=False, server_default="0")
    status = Column(Text, nullable=False, server_default="to_fix")  # worklist.STATUSES
    assigned_to = Column(UUID(as_uuid=True), nullable=True)
    due_at = Column(DateTime(timezone=True), nullable=True)  # earliest SLA due date of its open issues
    updated_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (
        Index("ix_work_records_rank", "tenant_id", "version_id", "module", "sev_rank", "record_key"),
        Index("ix_work_records_all", "tenant_id", "version_id", "sev_rank", "module", "record_key"),
        Index("ix_work_records_assignee", "tenant_id", "version_id", "assigned_to", "status"),
        # Migration 103 (v2 load test): the current-scope Fix work page in order, and index-only open-work counts.
        Index("ix_work_records_tenant_rank", "tenant_id", "sev_rank", "module", "record_key"),
        Index("ix_work_records_status_cover", "tenant_id", "version_id", "module", "status",
              postgresql_include=["sev_rank", "issues", "proposed", "due_at"]),
        # Migration 108: overdue records (due_at < now()) without reading the run's other rows.
        Index("ix_work_records_due", "tenant_id", "version_id", "module", "due_at",
              postgresql_include=["status", "scope", "sev_rank", "assigned_to"],
              postgresql_where=text("due_at IS NOT NULL")),
        # Migration 116: one record across every run (GET /work/records/{module}/{key}/history).
        Index("ix_work_records_history", "tenant_id", "module", "record_key"),
    )


class WorkCount(Base):
    """Open work pre-aggregated: work_records counted per (run, object, work status, system, severity, assignee),
    kept exact by statement triggers on work_records in the same transaction — migration 108,
    api/services/work_counts.py."""
    __tablename__ = "work_counts"

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), nullable=False)
    module = Column(Text, nullable=False)
    status = Column(Text, nullable=False)       # worklist.STATUSES
    system_id = Column(Text, nullable=False)    # work_records.scope: source system id, or 'upload'
    severity = Column(Text, nullable=False)     # work_records.sev_rank by name: critical, high, medium, low, info
    assigned_to = Column(UUID(as_uuid=True), nullable=True)
    count = Column(BigInteger, nullable=False, server_default="0")
    issues_sum = Column(BigInteger, nullable=False, server_default="0")
    proposed_count = Column(BigInteger, nullable=False, server_default="0")   # records with proposed > 0
    value_at_risk_sum = Column(Numeric, nullable=False, server_default="0")
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("uq_work_counts_slice", "tenant_id", "version_id", "module", "status", "system_id", "severity",
              "assigned_to", unique=True, postgresql_nulls_not_distinct=True),
        Index("ix_work_counts_status", "tenant_id", "version_id", "status", "module"),
    )


class RemediationBatch(Base):
    """Fix batch exported as a file for a human-controlled SAP load — see migration 054."""
    __tablename__ = "remediation_batches"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    name = Column(Text, nullable=False)
    # draft|approved|awaiting_load (load file exported, waiting for the SAP load)|exported (sent to SAP: written by
    # BAPI, or the load confirmed); migration 121
    status = Column(Text, nullable=False, server_default="draft")
    filter = Column(JSONB, nullable=False, server_default="{}")
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_by_label = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))
    approved_by = Column(UUID(as_uuid=True), nullable=True)
    approved_by_label = Column(Text, nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    exported_at = Column(DateTime(timezone=True), nullable=True)
    exported_by = Column(UUID(as_uuid=True), nullable=True)
    exported_by_label = Column(Text, nullable=True)
    loaded_at = Column(DateTime(timezone=True), nullable=True)
    loaded_by = Column(UUID(as_uuid=True), nullable=True)
    loaded_by_label = Column(Text, nullable=True)
    load_note = Column(Text, nullable=True)
    # {system id: fingerprint} of the targets as they were at approval (api/services/live_write_gate.py; migration 259)
    bound_targets = Column(JSONB, nullable=True)


class RemediationBatchVerification(Base):
    """What the first run after a batch's export found for its records (migration 121): one row per batch and run."""
    __tablename__ = "remediation_batch_verifications"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("remediation_batches.id", ondelete="CASCADE"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), nullable=False)
    run_at = Column(DateTime(timezone=True), nullable=True)
    records = Column(Integer, nullable=False, server_default="0")
    fixed = Column(Integer, nullable=False, server_default="0")
    still_failing = Column(Integer, nullable=False, server_default="0")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (UniqueConstraint("batch_id", "version_id", name="uq_remediation_batch_verifications"),
                      Index("ix_remediation_batch_verifications_batch", "tenant_id", "batch_id", "created_at"))


class RemediationItem(Base):
    __tablename__ = "remediation_items"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("remediation_batches.id", ondelete="CASCADE"), nullable=False)
    issue_id = Column(UUID(as_uuid=True), ForeignKey("record_issues.id", ondelete="SET NULL"), nullable=True)
    scope = Column(Text, nullable=False)
    module = Column(Text, nullable=False)
    check_id = Column(Text, nullable=False)
    record_key = Column(Text, nullable=False)
    grain = Column(Text, nullable=True)
    field = Column(Text, nullable=True)
    current_value = Column(Text, nullable=True)
    proposed_value = Column(Text, nullable=True)
    proposal_source = Column(Text, nullable=False, server_default="manual")  # rule|steward|manual|cleaning|simulation
    confidence = Column(Text, nullable=True)  # auto_fix confidence of a rule proposal: high|medium|low
    accepted = Column(Boolean, nullable=False, server_default=text("false"))  # proposal accepted by a second person
    recon_status = Column(Text, nullable=True)  # fixed|still_failing after the next extraction
    recon_version = Column(UUID(as_uuid=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=text("now()"))
    # held fix handed to a member of the steward's team (migration 188)
    assigned_to = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    assigned_at = Column(DateTime(timezone=True), nullable=True)
    assigned_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    basis = Column(Text, nullable=True)  # evidence behind the proposed value, e.g. a peer imputation (migration 189)
    origin_source = Column(Text, nullable=True)  # proposal_source as drafted; edits leave it (migration 189)
    origin_confidence = Column(Text, nullable=True)  # confidence as drafted; edits leave it (migration 189)
    # fix offered to a sibling extension or merged duplicate, from this approved item (migration 193)
    parent_item_id = Column(UUID(as_uuid=True), ForeignKey("remediation_items.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (UniqueConstraint("batch_id", "check_id", "record_key", name="uq_remediation_items"),
                      Index("ix_remediation_items_record", "tenant_id", "module", "record_key"))  # migration 116


class RemediationEvent(Base):
    __tablename__ = "remediation_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("remediation_batches.id", ondelete="CASCADE"), nullable=False)
    item_id = Column(UUID(as_uuid=True), ForeignKey("remediation_items.id", ondelete="CASCADE"), nullable=True)
    user_id = Column(UUID(as_uuid=True), nullable=True)
    user_label = Column(Text, nullable=True)
    action = Column(Text, nullable=False)  # created|proposed|approved|exported|reconciled
    from_value = Column(Text, nullable=True)
    to_value = Column(Text, nullable=True)
    version_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))


class ExportPackage(Base):
    """One row per downloaded correction package — see migration 072."""
    __tablename__ = "export_packages"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("remediation_batches.id", ondelete="CASCADE"), nullable=False)
    format = Column(Text, nullable=False)
    filename = Column(Text, nullable=False)
    sha256 = Column(Text, nullable=False)
    size_bytes = Column(BigInteger, nullable=False)
    item_count = Column(Integer, nullable=False)
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_by_label = Column(Text, nullable=True)
    approved_by_label = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (Index("ix_export_packages_batch", "tenant_id", "batch_id"),)


class ProcessModel(Base):
    """Named, versioned process model (L1-L5 with BPMN diagrams) — see migration 062."""
    __tablename__ = "process_models"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    name = Column(Text, nullable=False)
    status = Column(Text, nullable=False, server_default="draft")  # draft|published
    current_version = Column(Integer, nullable=False, server_default="0")
    created_by = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_process_models_name"),)


class ProcessModelVersion(Base):
    __tablename__ = "process_model_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    model_id = Column(UUID(as_uuid=True), ForeignKey("process_models.id", ondelete="CASCADE"), nullable=False)
    version_no = Column(Integer, nullable=False)
    document = Column(JSONB, nullable=False)
    note = Column(Text, nullable=True)
    created_by = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (UniqueConstraint("model_id", "version_no", name="uq_process_model_versions"),)


PD_STATUSES: tuple[str, ...] = ("queued", "waiting", "extracting", "building", "mining", "completed", "failed")
PD_COVERAGE: tuple[str, ...] = ("discovered", "partial", "reference")


class ProcessDiscoverySchedule(Base):
    """A cron schedule for incremental process discovery of one (system, L1) — migration 097,
    workers/tasks/process_schedules.py."""
    __tablename__ = "process_discovery_schedules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)
    l1 = Column(Text, nullable=False)
    schedule_cron = Column(Text, nullable=False)
    active = Column(Boolean, nullable=False, server_default=text("true"))
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    next_run_at = Column(DateTime(timezone=True), nullable=True)
    mode = Column(Text, nullable=False, server_default="incremental")
    coverage = Column(JSONB, nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("tenant_id", "system_id", "l1", name="uq_process_discovery_schedules_l1"),
        Index("ix_process_discovery_schedules_due", "tenant_id", "next_run_at", postgresql_where=text("active")),
    )


class ApiKey(Base):
    """A key for a service account — migration 099, api/routes/api_keys.py. ``key_prefix`` is the public part of
    ``mk_<prefix>.<secret>``; ``key_hash`` is the SHA-256 of the secret (the secret itself is never stored)."""
    __tablename__ = "api_keys"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name = Column(Text, nullable=False)
    key_prefix = Column(Text, nullable=False, unique=True)
    key_hash = Column(Text, nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    expires_at = Column(DateTime(timezone=True), nullable=True)
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_api_keys_tenant_id", "tenant_id"),
        Index("ix_api_keys_user_id", "user_id"),
    )


class ProcessDiscoveryRun(Base):
    """One process-discovery run per (system, L1) — migration 079, spec §2.1."""
    __tablename__ = "process_discovery_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)
    l1 = Column(String(8), nullable=False)
    mode = Column(String(12), nullable=False)
    status = Column(String(16), nullable=False)
    coverage = Column(String(12), nullable=False, server_default="reference")
    window_from = Column(Date, nullable=True)
    window_to = Column(Date, nullable=True)
    watermark = Column(DateTime(timezone=True), nullable=True)
    extraction_version_id = Column(UUID(as_uuid=True), nullable=True)  # analysis_versions.id, no FK (spec §2.1)
    job_id = Column(String(64), nullable=True)
    filters = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    stats = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    model = Column(JSONB, nullable=True)
    error = Column(Text, nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    finished_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_pdr_tenant_system_l1", "tenant_id", "system_id", "l1", text("started_at DESC")),
    )


class ProcessEvent(Base):
    """One event in a case — migration 079, spec §2.1. HTR/SFX case_id and resource are hashed."""
    __tablename__ = "process_events"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id = Column(UUID(as_uuid=True), nullable=False)
    system_id = Column(UUID(as_uuid=True), nullable=False)
    l1 = Column(String(8), nullable=False)
    case_type = Column(String(32), nullable=False)
    case_id = Column(String(160), nullable=False)
    activity = Column(String(64), nullable=False)
    l5_id = Column(String(120), nullable=True)
    ts = Column(DateTime(timezone=True), nullable=False)
    ts_precision = Column(String(6), nullable=False)
    seq = Column(SmallInteger, nullable=False, server_default="0")
    resource = Column(String(64), nullable=True)
    automated = Column(Boolean, nullable=True)
    doc_type = Column(String(16), nullable=True)
    org = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    object_refs = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    attributes = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    source_table = Column(String(40), nullable=False)
    run_id = Column(UUID(as_uuid=True), ForeignKey("process_discovery_runs.id", ondelete="CASCADE"), nullable=False)

    __table_args__ = (
        Index("ix_pe_case", "tenant_id", "system_id", "l1", "case_type", "case_id", "ts", "seq", "id"),
        Index("ix_pe_activity", "tenant_id", "system_id", "l1", "activity"),
        Index("ix_pe_ts", "tenant_id", "system_id", "l1", "ts"),
        Index("ix_pe_run", "run_id"),
    )


class ProcessDiscoveryVariant(Base):
    """Mined variant per (run, case type) — migration 079. Spec calls it process_variants; renamed (clash)."""
    __tablename__ = "process_discovery_variants"

    run_id = Column(UUID(as_uuid=True), ForeignKey("process_discovery_runs.id", ondelete="CASCADE"),
                    primary_key=True)
    tenant_id = Column(UUID(as_uuid=True), nullable=False)
    case_type = Column(String(32), primary_key=True)
    variant_hash = Column(String(32), primary_key=True)  # char(32) in DDL
    activities = Column(ARRAY(Text), nullable=False)
    case_count = Column(Integer, nullable=False)
    share = Column(Numeric(7, 6), nullable=False)
    median_seconds = Column(BigInteger, nullable=True)
    p90_seconds = Column(BigInteger, nullable=True)
    fitness = Column(Numeric(5, 4), nullable=True)
    sample_case_ids = Column(ARRAY(Text), nullable=False)


class ProcessVariant(Base):
    """Discovery output: counts and dates per (table, field, value), never record values."""
    __tablename__ = "process_variants"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), nullable=False)
    process_id = Column(Text, nullable=False)
    l4_id = Column(Text, nullable=True)
    sap_table = Column(Text, nullable=False)
    sap_field = Column(Text, nullable=False)
    value = Column(Text, nullable=False)
    doc_count = Column(BigInteger, nullable=False)
    first_seen = Column(Date, nullable=True)
    last_seen = Column(Date, nullable=True)
    classification = Column(Text, nullable=False)  # implemented|dormant|configured_not_used|customer_specific
    config_table = Column(Text, nullable=True)
    evidence = Column(Text, nullable=False, server_default="extracted")  # extracted|not_extracted
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("tenant_id", "version_id", "sap_table", "sap_field", "value", name="uq_process_variants"),
    )


class FieldProfile(Base):
    """Profile of one TABLE.FIELD in one analysed version and object — see migration 051."""
    __tablename__ = "field_profiles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), nullable=False)
    module = Column(Text, nullable=False)
    table_name = Column(Text, nullable=False)
    field = Column(Text, nullable=False)
    stats = Column(JSONB, nullable=False, server_default="{}")  # checks/profiling.py:profile_series
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("version_id", "module", "table_name", "field", name="uq_field_profiles"),
        Index("ix_field_profiles_tenant_version_module", "tenant_id", "version_id", "module"),
    )


class FieldShiftAnomaly(Base):
    """Null spike or unexpected code on one TABLE.FIELD versus an earlier run (migration 127)."""
    __tablename__ = "field_shift_anomalies"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), nullable=False)
    prev_version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="SET NULL"), nullable=True)
    module = Column(Text, nullable=False)
    table_name = Column(Text, nullable=False)
    field = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)  # null_spike | unexpected_code | distribution_shift (migration 188)
    severity = Column(Text, nullable=False)
    current = Column(JSONB, nullable=False, server_default="{}")
    previous = Column(JSONB, nullable=False, server_default="{}")
    codes = Column(JSONB, nullable=False, server_default="[]")
    detected_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("version_id", "module", "table_name", "field", "kind", name="uq_field_shift_anomalies"),
        Index("ix_field_shift_anomalies_tenant_version", "tenant_id", "version_id"),
    )


class LearnedMonitorBreak(Base):
    """A break from the baseline learned from the system's own run history (migration 132)."""
    __tablename__ = "learned_monitor_breaks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), nullable=False)
    module = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)  # volume_drop | volume_spike | fail_rate_jump | score_drop | field_emptied | cardinality_shift (142) | pattern_shift | format_break | range_shift (145)
    metric = Column(Text, nullable=False)  # records | score | fail_rate | blank_pct | distinct_pct (142) | pattern_pct | unparse_pct | num_mean | num_max | num_min | date_max | date_min (145)
    subject_code = Column(Text, nullable=False, server_default="")  # rule id, TABLE.FIELD, or empty for the object
    severity = Column(Text, nullable=False)
    expected_low = Column(Float, nullable=True)
    expected_high = Column(Float, nullable=True)
    median = Column(Float, nullable=True)
    observed = Column(Float, nullable=False)
    baseline_runs = Column(Integer, nullable=False)
    baseline_run_ids = Column(JSONB, nullable=False, server_default="[]")
    method = Column(Text, nullable=False)
    status = Column(Text, nullable=False, server_default="open")  # open | acknowledged | expected | snoozed | below_minimum (142)
    baseline_effect = Column(Text, nullable=True)  # exclude | accept (status expected)
    snoozed_until = Column(DateTime(timezone=True), nullable=True)
    decided_by = Column(Text, nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    note = Column(Text, nullable=True)
    explanation = Column(JSONB, nullable=True)
    source = Column(Text, nullable=False, server_default="run")  # run | interim (migration 136)
    detected_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("version_id", "module", "kind", "subject_code", name="uq_learned_monitor_breaks"),
        Index("ix_learned_monitor_breaks_tenant_version", "tenant_id", "version_id"),
    )


class SubjectRequest(Base):
    """One data-subject access export, erasure dry run or erasure (migration 134). Holds no personal value."""
    __tablename__ = "subject_requests"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    kind = Column(Text, nullable=False)  # access | erasure
    dry_run = Column(Boolean, nullable=False)
    subject_hmac = Column(Text, nullable=False)  # HMAC of the subject as typed, keyed by the tenant secret
    key_set_hmac = Column(Text, nullable=False)  # HMAC of the sorted record keys the subject resolved to
    key_count = Column(Integer, nullable=False, server_default="0")
    rows_by_table = Column(JSONB, nullable=False, server_default="{}")
    storage = Column(JSONB, nullable=False, server_default="{}")
    dry_run_id = Column(UUID(as_uuid=True), nullable=True)
    reason = Column(Text, nullable=True)
    status = Column(Text, nullable=False, server_default="done")  # done | incomplete
    actor_user_id = Column(Text, nullable=True)
    actor_email = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_subject_requests_tenant_created", "tenant_id", "created_at"),
        Index("ux_subject_requests_executed", "tenant_id", "dry_run_id", unique=True,
              postgresql_where=text("dry_run = false")),
    )


class MigrationReconciliation(Base):
    """Post-load reconciliation of one migration run against the target system's extraction (migration 140)."""
    __tablename__ = "migration_reconciliations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    run_id = Column(UUID(as_uuid=True), ForeignKey("migration_runs.id", ondelete="CASCADE"), nullable=False)
    status = Column(Text, nullable=False, server_default="queued")  # queued | running | done | failed
    target_system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="SET NULL"), nullable=True)
    target_version_id = Column(UUID(as_uuid=True), nullable=True)
    target_synced_at = Column(DateTime(timezone=True), nullable=True)
    summary = Column(JSONB, nullable=False, server_default="{}")
    tables = Column(JSONB, nullable=False, server_default="[]")
    records = Column(JSONB, nullable=False, server_default="{}")
    scores = Column(JSONB, nullable=True)
    record_cap = Column(Integer, nullable=True)
    error_detail = Column(Text, nullable=True)
    task_id = Column(Text, nullable=True)
    requested_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    accepted_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)   # four-eyes sign-off (166)
    accepted_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    completed_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_migration_reconciliations_run", "tenant_id", "run_id", text("created_at DESC")),)




class SubjectSuppression(Base):
    """A record key erased on request, dropped from every later extract (migration 138). Holds the keyed hash only."""
    __tablename__ = "subject_suppressions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    key_hmac = Column(Text, nullable=False)  # HMAC-SHA256 of the key under the tenant secret, label "suppress"
    key_fields = Column(Text, nullable=False)  # field names of the key joined by "|", never values
    request_id = Column(UUID(as_uuid=True), nullable=True)
    dropped_count = Column(BigInteger, nullable=False, server_default="0")
    last_dropped_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_by = Column(Text, nullable=True)
    lifted_at = Column(DateTime(timezone=True), nullable=True)
    lifted_by = Column(Text, nullable=True)
    lift_reason = Column(Text, nullable=True)

    __table_args__ = (
        Index("ux_subject_suppressions_active", "tenant_id", "key_hmac", unique=True,
              postgresql_where=text("lifted_at IS NULL")),
    )


class TableProfile(Base):
    """Profile of one extracted table in one version — the anomaly baseline (migration 054)."""
    __tablename__ = "table_profiles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), nullable=False)
    system_id = Column(Text, nullable=True)
    table_name = Column(Text, nullable=False)
    row_count = Column(BigInteger, nullable=False)
    profile = Column(JSONB, nullable=False, server_default="{}")  # checks/anomaly.py:profile_table
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("version_id", "table_name", name="uq_table_profiles"),
        Index("ix_table_profiles_baseline", "tenant_id", "system_id", "table_name", "created_at"),
    )


class KnownIssue(Base):
    """A record the customer's stewards know is wrong — recall of the pilot scorecard (migration 052)."""
    __tablename__ = "known_issues"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    scope = Column(Text, nullable=False)
    module = Column(Text, nullable=False, server_default="")
    record_ref = Column(Text, nullable=False)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (UniqueConstraint("tenant_id", "scope", "module", "record_ref", name="uq_known_issues"),
                      Index("ix_known_issues_tenant_scope", "tenant_id", "scope"))


class RuleVersion(Base):
    """A tenant's version of a rule: draft → in_review → active → retired (migration 054)."""
    __tablename__ = "rule_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    rule_id = Column(Text, nullable=False)
    version = Column(Integer, nullable=False)
    body = Column(JSONB, nullable=False)
    state = Column(Text, nullable=False, server_default="draft")
    note = Column(Text, nullable=True)
    created_by = Column(Text, nullable=True)
    approved_by = Column(Text, nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (UniqueConstraint("tenant_id", "rule_id", "version", name="uq_rule_versions"),)


class RuleSuppression(Base):
    """A rule, or one record of it, kept out of the score until expires_at (migration 054)."""
    __tablename__ = "rule_suppressions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    check_id = Column(Text, nullable=False)
    record_key = Column(Text, nullable=True)
    reason = Column(Text, nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_by = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))


class AlertChannel(Base):
    """Outbound alert target — webhook | slack | teams | email (migration 054)."""
    __tablename__ = "alert_channels"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    kind = Column(Text, nullable=False)
    target = Column(Text, nullable=False)
    secret = Column(Text, nullable=True)
    digest = Column(Text, nullable=False, server_default="daily")
    immediate_critical = Column(Boolean, nullable=False, server_default=text("false"))
    enabled = Column(Boolean, nullable=False, server_default=text("true"))
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))
    #: off | weekly | monthly: board pack + analyst workbook by email (migration 085, email channels only)
    report_pack = Column(Text, nullable=False, server_default="off")
    #: idempotency key of the last pack sent: <cadence>:<period>:<run id>
    report_pack_key = Column(Text, nullable=True)


class NotificationDelivery(Base):
    """One outbound attempt of a per-user notification (migration 083): email or in-app, for a
    critical alert, a digest or a test. user_id is NULL for the tenant-level "no email backend" row."""
    __tablename__ = "notification_deliveries"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    channel = Column(Text, nullable=False)  # email | in_app
    kind = Column(Text, nullable=False)  # critical | digest | test | event (a hand-off notice, migration 121)
    status = Column(Text, nullable=False)  # pending | sent | failed | no_backend | skipped
    error = Column(Text, nullable=True)
    #: idempotency key claimed before sending: version id, daily:<date>, weekly:<year>-W<week>, test:<uuid>
    delivery_key = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_notification_deliveries_tenant_user_created", "tenant_id", "user_id", "created_at"),
        Index("uq_notification_deliveries_key", "tenant_id", "user_id", "channel", "delivery_key", unique=True),
    )


class FieldDependency(Base):
    """Candidate hidden rule A → B (≥ 99 %, < 100 % of records) — see migration 051."""
    __tablename__ = "field_dependencies"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), nullable=False)
    module = Column(Text, nullable=False)
    table_name = Column(Text, nullable=False)
    determinant = Column(Text, nullable=False)  # TABLE.FIELD
    dependent = Column(Text, nullable=False)    # TABLE.FIELD
    support = Column(Float, nullable=False)
    populated_rows = Column(Integer, nullable=False)  # records with the determinant populated
    violations = Column(Integer, nullable=False)
    sample_keys = Column(JSONB, nullable=False, server_default="[]")
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("version_id", "module", "determinant", "dependent", name="uq_field_dependencies"),
        Index("ix_field_dependencies_tenant_version_module", "tenant_id", "version_id", "module"),
    )


class LearnedRuleProposal(Base):
    """House rule the tenant's own data follows, awaiting a steward decision — see migration 071."""
    __tablename__ = "learned_rule_proposals"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="SET NULL"), nullable=True)
    module = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)
    table_name = Column(Text, nullable=False)
    determinant = Column(Text, nullable=True)  # TABLE.FIELD
    field = Column(Text, nullable=False)       # TABLE.FIELD
    fingerprint = Column(Text, nullable=False)
    body = Column(JSONB, nullable=False)
    confidence = Column(Float, nullable=False)
    support_rows = Column(BigInteger, nullable=False)
    violations = Column(BigInteger, nullable=False)
    sample_keys = Column(JSONB, nullable=False, server_default="[]")
    status = Column(Text, nullable=False, server_default="pending")
    source = Column(Text, nullable=False, server_default="data")  # data | fixes (migration 109)
    evidence = Column(JSONB, nullable=True)  # mined from fixes: count, sample keys, time span, who
    rule_id = Column(Text, nullable=True)
    decided_by = Column(Text, nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("tenant_id", "module", "fingerprint", name="uq_learned_rule_proposals_fp"),
        Index("ix_learned_rule_proposals_status", "tenant_id", "status"),
    )


class TransferValueMapping(Base):
    """Steward-maintained source → target value mapping (migration 048)."""

    __tablename__ = "transfer_value_mappings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    module = Column(Text, nullable=False)
    target_field = Column(Text, nullable=False)
    source_value = Column(Text, nullable=False)
    target_value = Column(Text, nullable=False)
    note = Column(Text, nullable=True)
    updated_by = Column(UUID(as_uuid=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=text("now()"))

    # Pair scope and steward status (migration 075); NULL scope = global
    source_system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=True)
    target_system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=True)
    status = Column(Text, nullable=False, server_default="confirmed")  # proposed | confirmed | rejected
    # Maker-checker (migration 130): who proposed, who approved or rejected, and when
    proposed_by = Column(UUID(as_uuid=True), nullable=True)
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    # How the pair was found (migration 219): key | name | behaviour | manual; NULL reads as manual
    match_basis = Column(Text, nullable=True)
    evidence = Column(JSONB, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "module", "target_field", "source_value", "source_system_id",
                         "target_system_id", name="uq_transfer_value_mappings_scope",
                         postgresql_nulls_not_distinct=True),
    )


class SyncRun(Base):
    __tablename__ = "sync_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    profile_id = Column(UUID(as_uuid=True), ForeignKey("sync_profiles.id", ondelete="CASCADE"), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    completed_at = Column(DateTime(timezone=True), nullable=True)
    rows_extracted = Column(Integer, nullable=False, server_default="0")
    findings_delta = Column(Integer, nullable=False, server_default="0")
    golden_records_updated = Column(Integer, nullable=False, server_default="0")
    status = Column(Text, nullable=False, server_default="running")
    error_detail = Column(Text, nullable=True)
    ai_quality_score = Column(Float, nullable=True)
    anomaly_flags = Column(JSONB, nullable=True)

    profile = relationship("SyncProfile", back_populates="runs")

    __table_args__ = (
        Index("ix_sync_runs_tenant", "tenant_id"),
        Index("ix_sync_runs_profile", "profile_id"),
        Index("ix_sync_runs_tenant_status", "tenant_id", "status"),
    )


class AnalysisRunStep(Base):
    """One step of one analysis or sync run — durable counterpart to the Redis-only
    task_progress mechanism in api/services/task_progress.py. Written by
    workers/tasks/run_checks.py and workers/tasks/run_sync.py, read by
    GET /api/v1/runs/{id}/steps."""

    __tablename__ = "analysis_run_steps"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), nullable=False)
    step_number = Column(Integer, nullable=False)
    step_name = Column(Text, nullable=False)
    status = Column(Text, nullable=False, server_default="running")
    started_at = Column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Integer, nullable=True)
    error_detail = Column(Text, nullable=True)

    __table_args__ = (
        Index("ix_analysis_run_steps_tenant_version_step", "tenant_id", "version_id", "step_number"),
    )


class AIFeedbackLog(Base):
    __tablename__ = "ai_feedback_log"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    queue_item_id = Column(UUID(as_uuid=True), nullable=False)
    steward_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    ai_recommendation = Column(Text, nullable=False)
    steward_decision = Column(Text, nullable=False)
    correction_reason = Column(Text, nullable=True)
    domain = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_ai_feedback_log_tenant", "tenant_id"),
    )


class AIProposedRule(Base):
    __tablename__ = "ai_proposed_rules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    domain = Column(Text, nullable=False)
    proposed_rule = Column(JSONB, nullable=False)
    rationale = Column(Text, nullable=False)
    supporting_correction_count = Column(Integer, nullable=False, server_default="0")
    status = Column(Text, nullable=False, server_default="pending")
    reviewed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_ai_proposed_rules_tenant", "tenant_id"),
        Index("ix_ai_proposed_rules_tenant_status", "tenant_id", "status"),
    )


# ── Phase I: Golden Records ──────────────────────────────────────────────────


class MasterRecord(Base):
    __tablename__ = "master_records"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    domain = Column(Text, nullable=False)
    sap_object_key = Column(Text, nullable=False)
    golden_fields = Column(JSONB, nullable=False, server_default="{}")
    source_contributions = Column(JSONB, nullable=False, server_default="{}")
    overall_confidence = Column(Float, nullable=False, server_default="0.0")
    status = Column(Text, nullable=False, server_default="candidate")
    promoted_at = Column(DateTime(timezone=True), nullable=True)
    promoted_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    merged_into = Column(UUID(as_uuid=True), ForeignKey("master_records.id"), nullable=True)
    own_fields = Column(JSONB, nullable=True)
    # The record's own pre-merge source_contributions, each tagged with its source system (migration 091).
    own_contributions = Column(JSONB, nullable=True)
    steward_overrides = Column(JSONB, nullable=False, server_default="{}")
    survivorship_explanation = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    history = relationship("MasterRecordHistory", back_populates="master_record", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_master_records_tenant_domain_key", "tenant_id", "domain", "sap_object_key", unique=True),
        Index("ix_master_records_tenant_status", "tenant_id", "status"),
    )


class MasterRecordHistory(Base):
    __tablename__ = "master_record_history"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    master_record_id = Column(UUID(as_uuid=True), ForeignKey("master_records.id", ondelete="CASCADE"), nullable=False)
    changed_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    changed_by = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    change_type = Column(Text, nullable=False)
    previous_fields = Column(JSONB, nullable=True)
    new_fields = Column(JSONB, nullable=True)
    ai_was_involved = Column(Boolean, nullable=False, server_default="false")
    ai_recommendation_accepted = Column(Boolean, nullable=True)

    master_record = relationship("MasterRecord", back_populates="history")

    __table_args__ = (
        Index("ix_master_record_history_tenant", "tenant_id"),
        Index("ix_master_record_history_record", "master_record_id"),
    )


class GoldenWritebackRequest(Base):
    """Four-eyes write-back of a golden record to its SAP source systems (migration 090)."""

    __tablename__ = "golden_writeback_requests"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    master_record_id = Column(UUID(as_uuid=True), ForeignKey("master_records.id", ondelete="CASCADE"), nullable=False)
    status = Column(Text, nullable=False, server_default="simulating")
    requested_by = Column(Text, nullable=False)
    approved_by = Column(Text, nullable=True)
    rejected_by = Column(Text, nullable=True)
    golden_snapshot = Column(JSONB, nullable=False, server_default="{}")
    targets = Column(JSONB, nullable=False, server_default="[]")
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    simulated_at = Column(DateTime(timezone=True), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    applied_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    # what the approver approved and the targets as they were then (api/services/live_write_gate.py; migration 259)
    approved_sha256 = Column(Text, nullable=True)
    bound_targets = Column(JSONB, nullable=True)

    __table_args__ = (
        Index("ix_golden_writeback_record", "tenant_id", "master_record_id", "created_at"),
        Index("uq_golden_writeback_open", "tenant_id", "master_record_id", unique=True,
              postgresql_where=text("status IN ('pending_approval', 'approved', 'applying')")),
    )


class WritebackRun(Base):
    """A live write-back of an approved batch, executed by a worker in chunks (migration 146)."""

    __tablename__ = "writeback_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("remediation_batches.id", ondelete="CASCADE"), nullable=False)
    # queued|running|paused|cancelling are open; completed|completed_with_errors|cancelled are closed
    status = Column(Text, nullable=False, server_default="queued")
    pause_reason = Column(Text, nullable=True)
    requested_by = Column(Text, nullable=False)
    requested_label = Column(Text, nullable=True)
    export_only = Column(Integer, nullable=False, server_default="0")
    errors = Column(JSONB, nullable=False, server_default="[]")
    conn_failures = Column(Integer, nullable=False, server_default="0")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    started_at = Column(DateTime(timezone=True), nullable=True)
    heartbeat_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    finished_at = Column(DateTime(timezone=True), nullable=True)
    exported_at = Column(DateTime(timezone=True), nullable=True)
    # sha256 of the run's records as the send created them; the worker checks it before every slice (migration 259)
    records_sha256 = Column(Text, nullable=True)

    __table_args__ = (
        Index("ix_writeback_runs_batch", "tenant_id", "batch_id", "created_at"),
        Index("uq_writeback_runs_open", "tenant_id", "batch_id", unique=True,
              postgresql_where=text("status IN ('queued', 'running', 'paused', 'cancelling')")),
    )


class WritebackRunRecord(Base):
    """One record of a write-back run: the values to write, its state and SAP's answer (migration 146)."""

    __tablename__ = "writeback_run_records"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    run_id = Column(UUID(as_uuid=True), ForeignKey("writeback_runs.id", ondelete="CASCADE"), nullable=False)
    seq = Column(Integer, nullable=False)
    system_id = Column(Text, nullable=False)
    module = Column(Text, nullable=False)
    record_key = Column(Text, nullable=False)
    changes = Column(JSONB, nullable=False)
    # pending|sending|committed|failed|needs_check (left 'sending' by a crash: not resent)|export_only
    state = Column(Text, nullable=False, server_default="pending")
    result = Column(JSONB, nullable=True)
    error = Column(Text, nullable=True)
    attempts = Column(Integer, nullable=False, server_default="0")
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("run_id", "system_id", "module", "record_key", name="uq_writeback_run_records_key"),
        Index("ix_writeback_run_records_state", "tenant_id", "run_id", "state", "seq"),
    )


class SurvivorshipRule(Base):
    __tablename__ = "survivorship_rules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    domain = Column(Text, nullable=False)
    field = Column(Text, nullable=False)
    rule_type = Column(Text, nullable=False, server_default="most_recent")
    trusted_sources = Column(ARRAY(Text), nullable=True)
    weight = Column(Integer, nullable=False, server_default="50")
    active = Column(Boolean, nullable=False, server_default="true")
    ai_inferred = Column(Boolean, nullable=False, server_default="false")

    __table_args__ = (
        Index("ix_survivorship_rules_tenant_domain", "tenant_id", "domain"),
    )


class AuditLog(Base):
    """General-purpose mutation audit log. Every state-changing API call is
    appended here by api.middleware.audit so admins can trace who did what.
    Separate from llm_audit_log (which is LLM-specific)."""

    __tablename__ = "audit_log"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    actor_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    actor_email = Column(Text, nullable=True)
    action = Column(Text, nullable=False)
    entity_type = Column(Text, nullable=True)
    entity_id = Column(Text, nullable=True)
    method = Column(Text, nullable=False)
    path = Column(Text, nullable=False)
    status_code = Column(Integer, nullable=False)
    ip = Column(Text, nullable=True)
    user_agent = Column(Text, nullable=True)
    before_json = Column(JSONB, nullable=True)
    after_json = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    # Hash chain (migration 175): set by the audit_log_chain trigger, never by the app.
    chain_seq = Column(BigInteger, nullable=True)
    prev_hash = Column(Text, nullable=True)
    row_hash = Column(Text, nullable=True)
    payload_hash = Column(Text, nullable=True)

    __table_args__ = (
        Index("ux_audit_log_chain", "tenant_id", "chain_seq", unique=True),
        Index("ix_audit_log_tenant_created", "tenant_id", text("created_at DESC")),
        Index("ix_audit_log_entity", "tenant_id", "entity_type", "entity_id"),
        Index("ix_audit_log_actor", "tenant_id", "actor_user_id"),
    )


class AuditChainHead(Base):
    """Last chain_seq and row_hash of each tenant's audit_log chain; the insert trigger locks and advances it."""

    __tablename__ = "audit_chain_head"

    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    last_seq = Column(BigInteger, nullable=False)
    last_hash = Column(Text, nullable=False)


class SystemUpdateLog(Base):
    """Audit trail for one-click platform self-update (api/routes/system_update.py).
    Complements audit_log's generic "who clicked POST /trigger" row with the
    async multi-phase outcome (done / failed / rolled_back)."""

    __tablename__ = "system_update_log"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    triggered_by_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    triggered_by_email = Column(Text, nullable=True)
    from_version = Column(Text, nullable=False)
    to_version_requested = Column(Text, nullable=False)
    to_version_actual = Column(Text, nullable=True)
    status = Column(Text, nullable=False, server_default="started")
    error_detail = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    finished_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_system_update_log_tenant_started", "tenant_id", text("started_at DESC")),
    )


class LLMAuditLog(Base):
    __tablename__ = "llm_audit_log"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    service_name = Column(Text, nullable=False)
    called_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    model_version = Column(Text, nullable=False)
    prompt_hash = Column(Text, nullable=False)
    token_count = Column(Integer, nullable=False, server_default="0")
    latency_ms = Column(Integer, nullable=False, server_default="0")
    success = Column(Boolean, nullable=False, server_default="true")
    deterministic_hit = Column(Boolean, nullable=False, server_default="false")
    skip_reason = Column(Text, nullable=True)

    __table_args__ = (
        Index("ix_llm_audit_log_tenant", "tenant_id"),
        Index("ix_llm_audit_log_tenant_service", "tenant_id", "service_name"),
    )


class LLMDecisionCache(Base):
    """Persistent cross-service LLM decision cache (survives Redis flushes)."""

    __tablename__ = "llm_decision_cache"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    service_name = Column(Text, nullable=False)
    input_hash = Column(Text, nullable=False)
    decision = Column(JSONB, nullable=False)
    deterministic_hit = Column(Boolean, nullable=False, server_default="false")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    expires_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "service_name", "input_hash", name="uq_llm_decision_cache_key"),
    )


class DataDuplicate(Base):
    """Mining output: potential duplicate record pair per module/version."""

    __tablename__ = "data_duplicates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id"), nullable=False)
    module_id = Column(Text, nullable=False)
    record_a = Column(Text, nullable=False)
    record_b = Column(Text, nullable=False)
    match_score = Column(Float, nullable=False)
    blocking_key = Column(Text, nullable=True)
    id_field = Column(Text, nullable=True)
    matched_fields = Column(JSONB, nullable=True)
    detected_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_data_duplicates_tenant_version", "tenant_id", "version_id"),
        Index("ix_data_duplicates_module_score", "module_id", "match_score"),
        UniqueConstraint(
            "tenant_id", "version_id", "module_id", "record_a", "record_b",
            name="uq_data_duplicates_pair",
        ),
    )


class DataAnomaly(Base):
    """Mining output: statistical outlier on a numeric field."""

    __tablename__ = "data_anomalies"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id"), nullable=False)
    module_id = Column(Text, nullable=False)
    field_name = Column(Text, nullable=False)
    field_value = Column(Float, nullable=True)
    record_index = Column(Integer, nullable=True)
    record_key = Column(Text, nullable=True)  # the record as the check engine keys it (DDIC key fields); NULL before 095
    detection_method = Column(Text, nullable=False)
    z_score = Column(Float, nullable=True)
    severity = Column(Text, nullable=False)
    bounds_json = Column(JSONB, nullable=True)
    detected_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_data_anomalies_tenant_version", "tenant_id", "version_id"),
        Index("ix_data_anomalies_severity", "module_id", "severity"),
    )


class DataRelationship(Base):
    """Mining output: detected foreign-key-like relationship between two fields."""

    __tablename__ = "data_relationships"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id"), nullable=False)
    module_id = Column(Text, nullable=False)
    field_a = Column(Text, nullable=False)
    field_b = Column(Text, nullable=False)
    relationship_type = Column(Text, nullable=False)
    cardinality_json = Column(JSONB, nullable=True)
    strength_score = Column(Float, nullable=False)
    detected_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_data_relationships_tenant_version", "tenant_id", "version_id"),
        Index("ix_data_relationships_strength", "module_id", "strength_score"),
        UniqueConstraint(
            "tenant_id", "version_id", "module_id", "field_a", "field_b",
            name="uq_data_relationships_fields",
        ),
    )


# ── Phase J: Match & Merge Engine ────────────────────────────────────────────


class MatchRule(Base):
    __tablename__ = "match_rules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    domain = Column(Text, nullable=False)
    field = Column(Text, nullable=False)
    match_type = Column(Text, nullable=False)
    weight = Column(Integer, nullable=False, server_default="50")
    threshold = Column(Float, nullable=False, server_default="0.8")
    active = Column(Boolean, nullable=False, server_default="true")

    __table_args__ = (
        Index("ix_match_rules_tenant_domain", "tenant_id", "domain"),
    )


class MatchScore(Base):
    __tablename__ = "match_scores"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    candidate_a_key = Column(Text, nullable=False)
    candidate_b_key = Column(Text, nullable=False)
    domain = Column(Text, nullable=False)
    total_score = Column(Float, nullable=False)
    field_scores = Column(JSONB, nullable=False, server_default="{}")
    ai_semantic_score = Column(Float, nullable=True)
    auto_action = Column(Text, nullable=False)
    reviewed_by = Column(UUID(as_uuid=True), nullable=True)
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    explanation = Column(JSONB, nullable=True)
    steward_decision = Column(Text, nullable=True)
    steward_reason = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("ix_match_scores_tenant_domain", "tenant_id", "domain"),
        Index("ix_match_scores_tenant_action", "tenant_id", "auto_action"),
        Index("uq_match_scores_pair", "tenant_id", "domain",
              text("LEAST(candidate_a_key, candidate_b_key)"),
              text("GREATEST(candidate_a_key, candidate_b_key)"), unique=True),
    )


class MdmMergeEvent(Base):
    """Append-only merge / unmerge / undo / override / pair-decision log (migration 060)."""
    __tablename__ = "mdm_merge_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    domain = Column(Text, nullable=False)
    event_type = Column(Text, nullable=False)
    golden_record_id = Column(UUID(as_uuid=True), ForeignKey("master_records.id", ondelete="SET NULL"), nullable=True)
    member_keys = Column(ARRAY(Text), nullable=False, server_default="{}")
    actor = Column(UUID(as_uuid=True), nullable=True)
    reason = Column(Text, nullable=True)
    before = Column(JSONB, nullable=True)
    after = Column(JSONB, nullable=True)
    reverses_event_id = Column(UUID(as_uuid=True), ForeignKey("mdm_merge_events.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class MdmPairConstraint(Base):
    """do_not_match / always_match pair, key_lo < key_hi (migration 060)."""
    __tablename__ = "mdm_pair_constraints"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    domain = Column(Text, nullable=False)
    key_lo = Column(Text, nullable=False)
    key_hi = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)
    reason = Column(Text, nullable=True)
    created_by = Column(UUID(as_uuid=True), nullable=True)
    event_id = Column(UUID(as_uuid=True), ForeignKey("mdm_merge_events.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("tenant_id", "domain", "key_lo", "key_hi", name="uq_mdm_pair_constraints_pair"),
    )


# ── Phase K: Business Glossary ──────────────────────────────────────────────


class GlossaryTerm(Base):
    __tablename__ = "glossary_terms"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    domain = Column(Text, nullable=False)
    sap_table = Column(Text, nullable=False)
    sap_field = Column(Text, nullable=False)
    technical_name = Column(Text, nullable=False)
    business_name = Column(Text, nullable=False)
    business_definition = Column(Text, nullable=True)
    why_it_matters = Column(Text, nullable=True)
    sap_impact = Column(Text, nullable=True)
    approved_values = Column(JSONB, nullable=True)
    mandatory_for_s4hana = Column(Boolean, nullable=False, server_default="false")
    rule_authority = Column(Text, nullable=True)
    data_steward_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    review_cycle_days = Column(Integer, nullable=False, server_default="90")
    last_reviewed_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(Text, nullable=False, server_default="active")
    ai_drafted = Column(Boolean, nullable=False, server_default="false")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    term_rules = relationship("GlossaryTermRule", back_populates="term", cascade="all, delete-orphan")
    change_logs = relationship("GlossaryChangeLog", back_populates="term", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("tenant_id", "sap_table", "sap_field", name="uq_glossary_terms_tenant_table_field"),
        Index("ix_glossary_terms_tenant_domain", "tenant_id", "domain"),
    )


class GlossaryTermRule(Base):
    __tablename__ = "glossary_term_rules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    term_id = Column(UUID(as_uuid=True), ForeignKey("glossary_terms.id", ondelete="CASCADE"), nullable=False)
    rule_id = Column(Text, nullable=False)
    domain = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    term = relationship("GlossaryTerm", back_populates="term_rules")

    __table_args__ = (
        UniqueConstraint("tenant_id", "term_id", "rule_id", name="uq_glossary_term_rules_tenant_term_rule"),
        Index("ix_glossary_term_rules_tenant_term", "tenant_id", "term_id"),
    )


class DataOwner(Base):
    """Owner and steward of an object (module id), a rule (check id) or a system.
    Field ownership stays on GlossaryTerm.data_steward_id."""
    __tablename__ = "data_owners"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    kind = Column(Text, nullable=False)
    ref = Column(Text, nullable=False)
    owner_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    steward_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("kind IN ('object', 'rule', 'system')", name="ck_data_owners_kind"),
        UniqueConstraint("tenant_id", "kind", "ref", name="uq_data_owners_kind_ref"),
    )


class Role(Base):
    """Custom role (key 'custom:<slug>') or per-tenant override of a built-in. Built-ins live in code."""
    __tablename__ = "roles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    key = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    built_in = Column(Boolean, nullable=False, server_default="false")
    cloned_from = Column(Text, nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_roles_tenant_key"),)


class RolePermission(Base):
    __tablename__ = "role_permissions"

    role_id = Column(UUID(as_uuid=True), ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    resource = Column(Text, primary_key=True)
    action = Column(Text, primary_key=True)


class UserRoleScope(Base):
    """A grant: user holds role_key on system_id (null = all) and module (null = all)."""
    __tablename__ = "user_role_scopes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role_key = Column(Text, nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=True)
    module = Column(Text, nullable=True)
    granted_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    # Migration 096: the grant stops authorising at this instant; the nightly purge deletes it. NULL = no expiry.
    expires_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("user_id", "role_key", "system_id", "module", name="uq_user_role_scopes_grant"),
        Index("ix_user_role_scopes_user", "tenant_id", "user_id"),
        Index("ix_user_role_scopes_expires", "tenant_id", "expires_at"),
        # The plain constraint treats NULLs as distinct; this one does not (migration 077).
        Index("uq_user_role_scopes_nullsafe", "user_id", "role_key",
              text("COALESCE(system_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
              text("COALESCE(module, '')"), unique=True),
    )


class AccessRequest(Base):
    __tablename__ = "access_requests"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    resource = Column(Text, nullable=False)
    action = Column(Text, nullable=False)
    system_id = Column(UUID(as_uuid=True), nullable=True)
    module = Column(Text, nullable=True)
    reason = Column(Text, nullable=True)
    permission = Column(Text, nullable=True)  # the action asked for by name, e.g. manage_digests (migration 121)
    status = Column(Text, nullable=False, server_default="open")
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("status IN ('open', 'granted', 'declined')", name="ck_access_requests_status"),
    )


class StewardshipQueueItem(Base):
    __tablename__ = "stewardship_queue"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    item_type = Column(Text, nullable=False)
    source_id = Column(UUID(as_uuid=True), nullable=False)
    domain = Column(Text, nullable=False)
    priority = Column(Integer, nullable=False, server_default="3")
    due_at = Column(DateTime(timezone=True), nullable=True)
    assigned_to = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status = Column(Text, nullable=False, server_default="open")
    sla_hours = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    ai_recommendation = Column(Text, nullable=True)
    ai_confidence = Column(Float, nullable=True)

    __table_args__ = (
        Index("ix_stewardship_queue_priority", "tenant_id", "status", "priority", "due_at"),
    )


class GlossaryChangeLog(Base):
    __tablename__ = "glossary_change_log"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    term_id = Column(UUID(as_uuid=True), ForeignKey("glossary_terms.id", ondelete="CASCADE"), nullable=False)
    changed_by = Column(Text, nullable=False)
    changed_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    field_changed = Column(Text, nullable=False)
    old_value = Column(Text, nullable=True)
    new_value = Column(Text, nullable=True)
    change_reason = Column(Text, nullable=True)

    term = relationship("GlossaryTerm", back_populates="change_logs")

    __table_args__ = (
        Index("ix_glossary_change_log_tenant", "tenant_id"),
        Index("ix_glossary_change_log_term", "term_id"),
    )


# ── Phase N: MDM Governance Metrics ──────────────────────────────────────────


class MdmMetric(Base):
    """Daily MDM health snapshot per tenant. RLS on tenant_id."""
    __tablename__ = "mdm_metrics"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    snapshot_date = Column(Date, nullable=False)
    domain = Column(Text, nullable=True)
    golden_record_count = Column(Integer, nullable=False, server_default="0")
    golden_record_coverage_pct = Column(Float, nullable=False, server_default="0.0")
    avg_match_confidence = Column(Float, nullable=False, server_default="0.0")
    steward_sla_compliance_pct = Column(Float, nullable=False, server_default="0.0")
    source_consistency_pct = Column(Float, nullable=False, server_default="0.0")
    mdm_health_score = Column(Float, nullable=False, server_default="0.0")
    backlog_count = Column(Integer, nullable=False, server_default="0")
    sync_coverage_pct = Column(Float, nullable=False, server_default="0.0")
    ai_narrative = Column(Text, nullable=True)
    ai_projected_score = Column(Float, nullable=True)
    ai_risk_flags = Column(JSONB, nullable=True)

    __table_args__ = (
        Index("ix_mdm_metrics_tenant_date", "tenant_id", "snapshot_date"),
        Index("uq_mdm_metrics_tenant_date_domain", "tenant_id", "snapshot_date", "domain",
              unique=True, postgresql_nulls_not_distinct=True),
    )


class RelationshipType(Base):
    """Reference table of known SAP cross-domain relationship types. No RLS — shared data."""
    __tablename__ = "relationship_types"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    from_table = Column(Text, nullable=False)
    to_table = Column(Text, nullable=False)
    relationship_type = Column(Text, nullable=False, unique=True)
    description = Column(Text, nullable=True)


class RecordRelationship(Base):
    """Cross-domain relationships between master records. RLS on tenant_id."""
    __tablename__ = "record_relationships"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    from_domain = Column(Text, nullable=False)
    from_key = Column(Text, nullable=False)
    to_domain = Column(Text, nullable=False)
    to_key = Column(Text, nullable=False)
    relationship_type = Column(Text, nullable=False)
    sap_link_table = Column(Text, nullable=True)
    discovered_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    active = Column(Boolean, nullable=False, server_default="true")
    ai_inferred = Column(Boolean, nullable=False, server_default="false")
    ai_confidence = Column(Float, nullable=True)
    impact_score = Column(Float, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "from_domain", "from_key", "to_domain", "to_key", "relationship_type",
            name="uq_record_relationships_pair",
        ),
        Index("ix_record_relationships_tenant", "tenant_id"),
        Index("ix_record_relationships_from", "tenant_id", "from_domain", "from_key"),
        Index("ix_record_relationships_to", "tenant_id", "to_domain", "to_key"),
    )


# ── Connectivity & Config Impact ──────────────────────────────────────────────


class ConfigImpactResult(Base):
    __tablename__ = "config_impact_results"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id"), nullable=False)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    feature = Column(Text, nullable=False)
    system = Column(Text, nullable=False)
    status = Column(Text, nullable=False)  # blocked, degraded, ok
    blocking_findings = Column(JSONB, server_default="[]")
    total_affected_records = Column(Integer, server_default="0")
    blocked_transactions = Column(JSONB, server_default="[]")
    opportunity_cost_summary = Column(Text, nullable=True)
    cross_system_dependencies = Column(JSONB, server_default="{}")
    spro_context = Column(JSONB, server_default="{}")
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("version_id", "tenant_id", "feature", name="uq_config_impact_version_feature"),
        Index("ix_config_impact_results_tenant", "tenant_id"),
        Index("ix_config_impact_results_version", "version_id", "tenant_id"),
    )


class ConfigSnapshot(Base):
    __tablename__ = "config_snapshots"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)
    module = Column(Text, nullable=False)
    config_table = Column(Text, nullable=False)
    config_data = Column(JSONB, nullable=False, server_default="[]")
    record_count = Column(Integer, server_default="0")
    source = Column(Text, nullable=False, server_default="live")  # live or baseline
    synced_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("tenant_id", "system_id", "module", "config_table", name="uq_config_snapshots_key"),
        Index("ix_config_snapshots_tenant_system", "tenant_id", "system_id"),
        Index("ix_config_snapshots_module", "tenant_id", "module"),
    )


class DdicSnapshot(Base):
    """One discovery run of a connected system's data dictionary (migration 047)."""

    __tablename__ = "ddic_snapshots"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)
    status = Column(Text, nullable=False, server_default="running")
    source = Column(Text, nullable=False)
    system_info = Column(JSONB, nullable=True)
    coverage = Column(JSONB, nullable=True)
    table_count = Column(Integer, server_default="0")
    customer_table_count = Column(Integer, server_default="0")
    customer_field_count = Column(Integer, server_default="0")
    error_detail = Column(Text, nullable=True)
    task_id = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), server_default=text("now()"))
    completed_at = Column(DateTime(timezone=True), nullable=True)


class DdicTable(Base):
    __tablename__ = "ddic_tables"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    snapshot_id = Column(UUID(as_uuid=True), ForeignKey("ddic_snapshots.id", ondelete="CASCADE"), nullable=False)
    table_name = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    category = Column(Text, nullable=True)
    delivery_class = Column(Text, nullable=True)
    customer_table = Column(Boolean, server_default="false")
    field_count = Column(Integer, server_default="0")
    definition = Column(JSONB, nullable=False)

    __table_args__ = (UniqueConstraint("snapshot_id", "table_name", name="uq_ddic_tables_snapshot_table"),)


class SfGeneratedTable(Base):
    """A table definition generated from a SuccessFactors tenant's $metadata, per system (migration 238)."""

    __tablename__ = "sf_generated_tables"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)
    set_name = Column(Text, nullable=False)
    definition = Column(JSONB, nullable=False)
    generated_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (UniqueConstraint("system_id", "set_name", name="sf_generated_tables_system_id_set_name_key"),)


class SfTargetRuleSet(Base):
    """Rules generated from a load destination's catalogue, per system and set or table: a SuccessFactors
    destination's $metadata and live values (sap/sf_target_rules.py, migration 243), an ABAP destination's DDIC
    (sap/ddic_target_rules.py)."""

    __tablename__ = "sf_target_rules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)
    set_name = Column(Text, nullable=False)
    rules = Column(JSONB, nullable=False)
    metadata_hash = Column(Text)
    params = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    gaps = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    generated_at = Column(DateTime(timezone=True), server_default=text("now()"))

    __table_args__ = (UniqueConstraint("system_id", "set_name", name="sf_target_rules_system_id_set_name_key"),)


class S4ServiceDocument(Base):
    """The $metadata of one released OData service of an S/4HANA Cloud destination, with its communication scenario
    (sap/s4_catalogue.py, migration 252). Schema only."""

    __tablename__ = "s4_service_documents"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)
    service = Column(Text, nullable=False)
    scenario = Column(Text)
    service_path = Column(Text)
    edmx = Column(Text)
    metadata_hash = Column(Text)
    fetched_at = Column(DateTime(timezone=True))
    target_values = Column(Text)  # value lists read for its value_list rules (sap/s4_load.py, migration 254)
    target_values_at = Column(DateTime(timezone=True))

    __table_args__ = (UniqueConstraint("system_id", "service", name="s4_service_documents_system_id_service_key"),)


class FieldglassConnector(Base):
    """A Fieldglass system's own settings for one library connector (sap/fieldglass.py, migration 256): its upload
    and download connector names, version type, Type header and downloaded template (header rows only)."""

    __tablename__ = "fieldglass_connectors"

    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), primary_key=True)
    object = Column(Text, primary_key=True)
    connector_name = Column(Text)
    download_name = Column(Text)
    version = Column(Text)
    type_header = Column(Text)
    template = Column(Text)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class LoadRecord(Base):
    """One record Meridian wrote to a destination of the load contract (api/services/migration/destinations.py,
    migration 264), per run and destination: operation, status, HTTP code, message, the destination's key, a Concur
    provision id, the approved payload's sha256, the upload file (Fieldglass) and the job. No field value. The old
    s4_load_records, cloud_load_records and fieldglass_uploads are views of it for one release."""

    __tablename__ = "load_records"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    run_id = Column(UUID(as_uuid=True), ForeignKey("migration_runs.id", ondelete="CASCADE"), nullable=False)
    destination = Column(Text, nullable=False)
    object = Column(Text, nullable=False)
    record_key = Column(Text, nullable=False)
    operation = Column(Text)
    status = Column(Text, nullable=False)
    http_code = Column(Integer)
    message = Column(Text)
    target_key = Column(Text)
    provision_id = Column(Text)
    payload_sha256 = Column(Text)
    file_sha256 = Column(Text)
    job_id = Column(UUID(as_uuid=True))
    detail = Column(JSONB)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (UniqueConstraint("run_id", "destination", "object", "record_key",
                                       name="load_records_run_id_destination_object_record_key_key"),
                      Index("ix_load_records_run", "tenant_id", "run_id", "destination", "status"))


class LoadPayload(Base):
    """The records a dry run checked, content-addressed by their sha256 (what a second user approves); pinned by the
    approval (migration 264)."""

    __tablename__ = "load_payloads"

    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), primary_key=True)
    sha256 = Column(Text, primary_key=True)
    run_id = Column(UUID(as_uuid=True), ForeignKey("migration_runs.id", ondelete="CASCADE"), nullable=False)
    destination = Column(Text, nullable=False)
    body = Column(Text, nullable=False)
    records = Column(Integer, nullable=False)
    created_by = Column(UUID(as_uuid=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    approved_by = Column(UUID(as_uuid=True))
    approved_at = Column(DateTime(timezone=True))

    __table_args__ = (Index("ix_load_payloads_run", "tenant_id", "run_id", "destination"),)


class LoadReconciliation(Base):
    """One reconciliation of a destination, kept per run and destination (migration 264)."""

    __tablename__ = "load_reconciliations"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    run_id = Column(UUID(as_uuid=True), ForeignKey("migration_runs.id", ondelete="CASCADE"), nullable=False)
    destination = Column(Text, nullable=False)
    payload_sha256 = Column(Text)
    result = Column(JSONB, nullable=False)
    reconciled_by = Column(Text)
    reconciled_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class LoadJob(Base):
    """A load the Celery worker runs (workers/tasks/run_destination_load.py, migration 264); at most one queued or
    running per run and destination."""

    __tablename__ = "load_jobs"

    id = Column(UUID(as_uuid=True), primary_key=True)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    run_id = Column(UUID(as_uuid=True), ForeignKey("migration_runs.id", ondelete="CASCADE"), nullable=False)
    destination = Column(Text, nullable=False)
    payload_sha256 = Column(Text, nullable=False)
    options = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    status = Column(Text, nullable=False)
    result = Column(JSONB)
    error = Column(Text)
    error_status = Column(Integer)
    started_by = Column(UUID(as_uuid=True))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    started_at = Column(DateTime(timezone=True))
    finished_at = Column(DateTime(timezone=True))


class SapInterfaceCall(Base):
    """Per run, how often each SAP interface was called, refused by the system's interface policy or failed
    (sap/interface_register.py, api/services/interface_ledger.py, migration 258). No parameter, key or value."""

    __tablename__ = "sap_interface_calls"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"))
    run_kind = Column(Text, nullable=False)
    run_id = Column(Text, nullable=False)
    interface = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)
    method = Column(Text, nullable=False)
    state = Column(Text, nullable=False)
    policy = Column(Text, nullable=False)
    system_type = Column(Text, nullable=False, server_default="")
    technical_user = Column(Text, nullable=False, server_default="")
    calls = Column(Integer, nullable=False, server_default="0")
    refused = Column(Integer, nullable=False, server_default="0")
    errors = Column(Integer, nullable=False, server_default="0")
    first_at = Column(DateTime(timezone=True))
    last_at = Column(DateTime(timezone=True))
    recorded_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (CheckConstraint("kind IN ('rfc', 'http')", name="sap_interface_calls_kind_check"),
                      UniqueConstraint("tenant_id", "run_kind", "run_id", "interface", "method", "system_type",
                                       "technical_user", "policy", name="sap_interface_calls_run_key"),
                      Index("ix_sap_interface_calls_system", "tenant_id", "system_id", "recorded_at"))


class ConcurUserRoute(Base):
    """Which route provisions a user of a Concur destination, UPS v4 or the 305/350 file: never both (docs/load/gaps.md R13,
    migration 257)."""

    __tablename__ = "concur_user_routes"

    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), primary_key=True)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), primary_key=True)
    user_key = Column(Text, primary_key=True)
    route = Column(Text, nullable=False)
    run_id = Column(UUID(as_uuid=True))
    claimed_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (CheckConstraint("route IN ('ups', 'flat_file')", name="concur_user_routes_route_check"),)

class DdicDomain(Base):
    __tablename__ = "ddic_domains"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    snapshot_id = Column(UUID(as_uuid=True), ForeignKey("ddic_snapshots.id", ondelete="CASCADE"), nullable=False)
    domain = Column(Text, nullable=False)
    fixed_values = Column(JSONB, nullable=False)

    __table_args__ = (UniqueConstraint("snapshot_id", "domain", name="uq_ddic_domains_snapshot_domain"),)


class SystemModuleMap(Base):
    __tablename__ = "system_module_map"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)
    module = Column(Text, nullable=False)
    enabled = Column(Boolean, server_default="true")
    last_synced_at = Column(DateTime(timezone=True), nullable=True)
    last_sync_status = Column(Text, nullable=True)
    row_count = Column(Integer, server_default="0")
    config_synced = Column(Boolean, server_default="false")

    __table_args__ = (
        UniqueConstraint("tenant_id", "system_id", "module", name="uq_system_module_map_key"),
        Index("ix_system_module_map_tenant", "tenant_id"),
        Index("ix_system_module_map_system", "tenant_id", "system_id"),
    )


class RecordHash(Base):
    __tablename__ = "record_hashes"

    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False, primary_key=True)
    module = Column(Text, nullable=False, primary_key=True)
    record_key = Column(Text, nullable=False, primary_key=True)
    # migration 234: the system and scope (delta_extraction.scope_key, '' unscoped) whose extraction wrote the hash;
    # last in the key so a lookup by tenant, module and record key still uses it
    system_id = Column(Text, nullable=False, primary_key=True, server_default=text("''"))
    scope_key = Column(Text, nullable=False, primary_key=True, server_default=text("''"))
    row_hash = Column(Text, nullable=False)
    version_id = Column(UUID(as_uuid=True), nullable=False)

    __table_args__ = (
        Index("ix_record_hashes_version", "tenant_id", "version_id"),
    )


class RecordFix(Base):
    """Dedicated table for per-record fix tracking.
    
    Replaces the JSONB record_fixes array on findings rows.
    One row per failing SAP record with status tracking,
    assignment, and fix metadata.
    """
    __tablename__ = "record_fixes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id"), nullable=False)
    check_id = Column(Text, nullable=False)
    module = Column(Text, nullable=False)
    record_id = Column(Text, nullable=False)
    id_field = Column(Text, nullable=True)
    field = Column(Text, nullable=True)
    invalid_value = Column(Text, nullable=True)
    suggested_value = Column(Text, nullable=True)
    fix_instruction = Column(Text, nullable=True)
    sql_statement = Column(Text, nullable=True)
    severity = Column(Text, server_default="medium")
    status = Column(Text, server_default="open")  # open, in_progress, fixed, rejected
    assigned_to = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=True)
    fixed_at = Column(DateTime(timezone=True), nullable=True)

    version = relationship("AnalysisVersion")
    tenant = relationship("Tenant")

    __table_args__ = (
        Index("ix_record_fixes_version_check", "version_id", "check_id"),
        Index("ix_record_fixes_version_status", "version_id", "status"),
        Index("ix_record_fixes_tenant", "tenant_id"),
    )


class InsightFeedback(Base):
    """Thumbs up/down on the AI summary in the insight header."""
    __tablename__ = "insight_feedback"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), nullable=True)
    surface = Column(Text, nullable=False)
    run_id = Column(Text, nullable=True)
    vote = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("vote IN ('up', 'down')", name="ck_insight_feedback_vote"),
        Index("ix_insight_feedback_tenant", "tenant_id", "created_at"),
    )


class AletheiaAction(Base):
    """A finding a person acted on from the Aletheia band, with its baseline (migration 123)."""
    __tablename__ = "aletheia_actions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    module = Column(Text, nullable=False)
    check_id = Column(Text, nullable=False)
    action = Column(Text, nullable=False)
    version_id = Column(UUID(as_uuid=True), nullable=False)
    affected_before = Column(Integer, nullable=True)
    score_before = Column(Numeric, nullable=True)
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (UniqueConstraint("tenant_id", "module", "check_id", "action", "version_id",
                                       name="uq_aletheia_actions"),)


class PurgeLog(Base):
    """One row per purge, dry run or real (api/services/purge.py, migration 082)."""
    __tablename__ = "purge_log"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    kind = Column(Text, nullable=False)  # version | reports | audit | tenant
    target_id = Column(UUID(as_uuid=True), nullable=True)
    dry_run = Column(Boolean, nullable=False, server_default=text("false"))
    source = Column(Text, nullable=False, server_default="manual")  # nightly | preview | manual | tenant
    rows_by_table = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    bytes_freed = Column(BigInteger, nullable=False, server_default="0")
    blocked_reason = Column(Text, nullable=True)
    actor_user_id = Column(UUID(as_uuid=True), nullable=True)
    actor_email = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("kind IN ('version', 'reports', 'audit', 'tenant')", name="ck_purge_log_kind"),
        CheckConstraint("source IN ('nightly', 'preview', 'manual', 'tenant')", name="ck_purge_log_source"),
        Index("ix_purge_log_tenant_created", "tenant_id", "created_at"),
    )


class ReportSchedule(Base):
    """A report generated on a cadence and sent to users and alert channels (migration 089,
    api/services/report_history.py, workers/tasks/report_schedules.py)."""
    __tablename__ = "report_schedules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    name = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)  # report_history.REPORT_TYPES
    format = Column(Text, nullable=False)  # pdf | xlsx | json
    params = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))  # scope, module
    cadence = Column(Text, nullable=False)  # daily | weekly | monthly
    time_of_day = Column(Time, nullable=False, server_default="07:00")
    weekday = Column(SmallInteger, nullable=True)  # 0 = Monday, weekly only
    day_of_month = Column(SmallInteger, nullable=True)  # 1-31 (clamped to the month's last day), monthly only
    timezone = Column(Text, nullable=False, server_default="UTC")
    recipient_user_ids = Column(ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}")
    recipient_channel_ids = Column(ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}")
    enabled = Column(Boolean, nullable=False, server_default=text("true"))
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    last_status = Column(Text, nullable=True)
    next_run_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("cadence IN ('daily', 'weekly', 'monthly')", name="ck_report_schedules_cadence"),
        CheckConstraint("format IN ('pdf', 'xlsx', 'json')", name="ck_report_schedules_format"),
        CheckConstraint("weekday IS NULL OR weekday BETWEEN 0 AND 6", name="ck_report_schedules_weekday"),
        CheckConstraint("day_of_month IS NULL OR day_of_month BETWEEN 1 AND 31", name="ck_report_schedules_day_of_month"),
        Index("ix_report_schedules_due", "tenant_id", "next_run_at", postgresql_where=text("enabled")),
    )


class ReportFile(Base):
    """One generated report file: a download from /api/v1/reports/* or a scheduled run (migration 089).
    Bytes in the object store under ``storage_key``; ``content`` only as the capped fallback."""
    __tablename__ = "report_files"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    kind = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="SET NULL"), nullable=True)
    format = Column(Text, nullable=False)
    file_name = Column(Text, nullable=False)
    content_type = Column(Text, nullable=False)
    size_bytes = Column(BigInteger, nullable=False)
    sha256 = Column(Text, nullable=False)
    storage_key = Column(Text, nullable=True)
    content = Column(LargeBinary, nullable=True)
    params = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    source = Column(Text, nullable=False, server_default="download")  # download | schedule | run_now
    schedule_id = Column(UUID(as_uuid=True), ForeignKey("report_schedules.id", ondelete="SET NULL"), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_by_email = Column(Text, nullable=True)
    # Provenance of a stored run report (migration 199): the snapshot digest, ledger position and rule set.
    manifest_sha256 = Column(Text, nullable=True)
    ledger_seq = Column(BigInteger, nullable=True)
    rule_set = Column(Text, nullable=True)
    # What the file was rendered from (migration 231): the render clock, input digests and the renderer.
    render_at = Column(DateTime(timezone=True), nullable=True)
    render_inputs = Column(JSONB, nullable=True)
    renderer = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("format IN ('pdf', 'xlsx', 'json')", name="ck_report_files_format"),
        CheckConstraint("source IN ('download', 'schedule', 'run_now')", name="ck_report_files_source"),
        CheckConstraint("storage_key IS NOT NULL OR content IS NOT NULL", name="ck_report_files_stored"),
        Index("ix_report_files_tenant_created", "tenant_id", "created_at"),
        Index("ix_report_files_kind_created", "tenant_id", "kind", "created_at"),
    )


class ReportScheduleRun(Base):
    """One slot of a schedule: claimed with ON CONFLICT (schedule_id, due_at) DO NOTHING (migration 089)."""
    __tablename__ = "report_schedule_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False)
    schedule_id = Column(UUID(as_uuid=True), ForeignKey("report_schedules.id", ondelete="CASCADE"), nullable=False)
    due_at = Column(DateTime(timezone=True), nullable=False)
    manual = Column(Boolean, nullable=False, server_default=text("false"))
    status = Column(Text, nullable=False, server_default="running")  # running | sent | partial | failed | skipped
    report_file_id = Column(UUID(as_uuid=True), ForeignKey("report_files.id", ondelete="SET NULL"), nullable=True)
    delivered = Column(Integer, nullable=False, server_default="0")
    failed = Column(Integer, nullable=False, server_default="0")
    detail = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    finished_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("schedule_id", "due_at", name="uq_report_schedule_runs_slot"),
        CheckConstraint("status IN ('running', 'sent', 'partial', 'failed', 'skipped')",
                        name="ck_report_schedule_runs_status"),
        Index("ix_report_schedule_runs_schedule", "tenant_id", "schedule_id", "due_at"),
    )


# ── Enterprise readiness (migration 103) ──────────────────────────────────────


class ScimToken(Base):
    """The tenant's SCIM bearer token (api/routes/scim_admin.py). Only the SHA-256 of the secret is stored."""
    __tablename__ = "scim_tokens"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    token_prefix = Column(Text, nullable=False, unique=True)
    token_hash = Column(Text, nullable=False)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("uq_scim_tokens_live", "tenant_id", unique=True, postgresql_where=text("revoked_at IS NULL")),
    )


class ScimUser(Base):
    """SCIM attributes of a users row; ``managed_roles`` are the grants the group-to-role map made."""
    __tablename__ = "scim_users"

    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    external_id = Column(Text, nullable=True)
    user_name = Column(Text, nullable=False)
    given_name = Column(Text, nullable=True)
    family_name = Column(Text, nullable=True)
    display_name = Column(Text, nullable=True)
    managed_roles = Column(ARRAY(Text), nullable=False, server_default="{}")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        Index("uq_scim_users_user_name", "tenant_id", text("lower(user_name)"), unique=True),
        Index("uq_scim_users_external_id", "tenant_id", "external_id", unique=True,
              postgresql_where=text("external_id IS NOT NULL")),
    )


class ScimGroup(Base):
    __tablename__ = "scim_groups"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    display_name = Column(Text, nullable=False)
    external_id = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (Index("uq_scim_groups_name", "tenant_id", text("lower(display_name)"), unique=True),)


class ScimGroupMember(Base):
    __tablename__ = "scim_group_members"

    group_id = Column(UUID(as_uuid=True), ForeignKey("scim_groups.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)

    __table_args__ = (Index("ix_scim_group_members_user", "tenant_id", "user_id"),)


class ScimGroupRoleMap(Base):
    """SCIM group displayName (lower-cased in ``group_key``) -> role key."""
    __tablename__ = "scim_group_role_map"

    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    group_key = Column(Text, primary_key=True)
    display_name = Column(Text, nullable=False)
    role_key = Column(Text, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class TenantSetting(Base):
    """One JSON value per (tenant, key): ``theme``, ``maintenance`` (api/services/tenant_settings.py)."""
    __tablename__ = "tenant_settings"

    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    key = Column(Text, primary_key=True)
    value = Column(JSONB, nullable=False)
    updated_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class HealthSample(Base):
    """One component's health every 5 minutes (workers/tasks/health_samples.py); the status page's uptime."""
    __tablename__ = "health_samples"

    id = Column(BigInteger, primary_key=True)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    sampled_at = Column(DateTime(timezone=True), nullable=False)
    component = Column(Text, nullable=False)
    status = Column(Text, nullable=False)  # up | degraded | down | not_configured
    latency_ms = Column(Integer, nullable=True)
    detail = Column(JSONB, nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('up', 'degraded', 'down', 'not_configured')", name="ck_health_samples_status"),
        UniqueConstraint("tenant_id", "sampled_at", "component", name="uq_health_samples_slot"),
        Index("ix_health_samples_tenant_time", "tenant_id", "sampled_at"),
    )
# ── Role capabilities (migration 104, docs/roles-and-features.md) ─────────


class Comment(Base):
    """A comment on a record, rule, batch, contract, wave or object; ``mentions`` are user ids notified."""
    __tablename__ = "comments"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    target_kind = Column(Text, nullable=False)
    target_id = Column(Text, nullable=False)
    body = Column(Text, nullable=False)
    author_id = Column(Text, nullable=False)
    author_label = Column(Text, nullable=False)
    mentions = Column(ARRAY(Text), nullable=False, server_default="{}")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    deleted_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_comments_target", "tenant_id", "target_kind", "target_id", "created_at"),)


class Watch(Base):
    """A user watching one target for the listed events."""
    __tablename__ = "watches"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(Text, nullable=False)
    target_kind = Column(Text, nullable=False)
    target_id = Column(Text, nullable=False)
    events = Column(ARRAY(Text), nullable=False, server_default="{}")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (UniqueConstraint("tenant_id", "user_id", "target_kind", "target_id", name="uq_watches_user_target"),)


class NotificationSubscription(Base):
    """A user's choice for one event kind; no row means the event's default."""
    __tablename__ = "notification_subscriptions"

    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    user_id = Column(Text, primary_key=True)
    event = Column(Text, primary_key=True)
    enabled = Column(Boolean, nullable=False)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class Delegation(Base):
    """Out of office: approvals and assigned work of ``from_user_id`` go to ``to_user_id`` between two dates."""
    __tablename__ = "delegations"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    from_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    to_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    starts_on = Column(Date, nullable=False)
    ends_on = Column(Date, nullable=False)
    reason = Column(Text, nullable=True)
    created_by = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    revoked_at = Column(DateTime(timezone=True), nullable=True)


class EscalationStep(Base):
    """One level of the escalation chain after an SLA breach."""
    __tablename__ = "escalation_steps"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    level = Column(SmallInteger, nullable=False)
    after_minutes = Column(Integer, nullable=False)
    target = Column(Text, nullable=False)  # team_lead | fallback | user
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (UniqueConstraint("tenant_id", "level", name="uq_escalation_steps_level"),)


class ContractVersion(Base):
    """A snapshot of a data contract, written each time it is revised."""
    __tablename__ = "contract_versions"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    contract_id = Column(UUID(as_uuid=True), ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False)
    version = Column(Integer, nullable=False)
    snapshot = Column(JSONB, nullable=False)
    note = Column(Text, nullable=True)
    created_by = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (UniqueConstraint("contract_id", "version", name="uq_contract_versions"),)


class WaveGate(Base):
    """The gate a migration wave passes before it moves."""
    __tablename__ = "wave_gates"

    wave_id = Column(UUID(as_uuid=True), ForeignKey("migration_waves.id", ondelete="CASCADE"), primary_key=True)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    min_score = Column(Float, nullable=True)
    zero_criticals = Column(Boolean, nullable=False, server_default=text("true"))
    contracts_met = Column(Boolean, nullable=False, server_default=text("false"))
    updated_by = Column(Text, nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ShareLink(Base):
    """A read-only link to one canvas state, opened under the viewer role until it expires or is revoked."""
    __tablename__ = "share_links"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    token_hash = Column(Text, nullable=False, unique=True)
    route = Column(Text, nullable=False)
    state = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    role = Column(Text, nullable=False, server_default="viewer")
    label = Column(Text, nullable=True)
    created_by = Column(Text, nullable=False)
    created_by_label = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    expires_at = Column(DateTime(timezone=True), nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    last_opened_at = Column(DateTime(timezone=True), nullable=True)
    open_count = Column(Integer, nullable=False, server_default="0")


class AssignmentTemplate(Base):
    """The tenant's saved steward assignment template (migration 105); no row = sap/steward_template.yaml."""
    __tablename__ = "assignment_templates"

    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    template = Column(JSONB, nullable=False)
    updated_by = Column(Text, nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class StewardAssignment(Base):
    """One steward per (object, slice kind, slice value) (migration 105); the owner stays in data_owners."""
    __tablename__ = "steward_assignments"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    module = Column(Text, nullable=False)
    slice_kind = Column(Text, nullable=False)
    slice_value = Column(Text, nullable=False)
    steward_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    deputy_user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    source = Column(Text, nullable=False, server_default="manual")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (UniqueConstraint("tenant_id", "module", "slice_kind", "slice_value",
                                       name="uq_steward_assignments_slice"),)


class CleansingMode(Base):
    """Manual or Auto cleansing per object, optionally per rule (migration 188). No row = manual."""
    __tablename__ = "cleansing_modes"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    module = Column(Text, nullable=False)
    rule_id = Column(Text, nullable=True)
    mode = Column(Text, nullable=False)
    set_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    set_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    threshold = Column(Numeric(4, 3), nullable=True)  # auto-accept bar, 0-1; empty = 0.9 (migration 193)

    __table_args__ = (CheckConstraint("mode IN ('manual','auto')", name="ck_cleansing_modes_mode"),
                      CheckConstraint("threshold IS NULL OR (threshold >= 0 AND threshold <= 1)",
                                      name="ck_cleansing_modes_threshold"))


# ── Step 9: certificates, drift alerts, webhooks, contract enforcement, delta extraction (migrations 106-111) ──


class WaveCertificate(Base):
    """One issued readiness certificate of a migration wave, numbered per wave (migration 106,
    api/services/readiness_certificate.py). The PDF is a report_files row of kind ``readiness_certificate``."""
    __tablename__ = "wave_certificates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    wave_id = Column(UUID(as_uuid=True), ForeignKey("migration_waves.id", ondelete="CASCADE"), nullable=False)
    version = Column(Integer, nullable=False)
    status = Column(Text, nullable=False, server_default="issued")  # issued | signed
    content = Column(JSONB, nullable=False)
    content_sha256 = Column(Text, nullable=False)
    report_file_id = Column(UUID(as_uuid=True), ForeignKey("report_files.id", ondelete="SET NULL"), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_by_label = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    signature = Column(LargeBinary, nullable=True)  # Ed25519 over content_sha256 (migration 225)
    key_id = Column(UUID(as_uuid=True), nullable=True)
    key_fingerprint = Column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('issued', 'signed')", name="ck_wave_certificates_status"),
        UniqueConstraint("wave_id", "version", name="uq_wave_certificates_version"),
        Index("ix_wave_certificates_wave", "tenant_id", "wave_id", "version"),
    )


class WaveCertificateSignature(Base):
    """One owner's signature of a readiness certificate: who, when and the statement signed (migration 106)."""
    __tablename__ = "wave_certificate_signatures"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    certificate_id = Column(UUID(as_uuid=True), ForeignKey("wave_certificates.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    user_label = Column(Text, nullable=False)
    statement = Column(Text, nullable=False)
    signed_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("certificate_id", "user_id", name="uq_wave_certificate_signatures_user"),
        Index("ix_wave_certificate_signatures_cert", "tenant_id", "certificate_id"),
    )


class Webhook(Base):
    """An outbound webhook subscription (migration 107, api/routes/webhooks.py). ``secret`` signs every delivery
    (X-Meridian-Signature, HMAC-SHA256) and is never returned by the API."""
    __tablename__ = "webhooks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    url = Column(Text, nullable=False)
    secret = Column(Text, nullable=False)
    events = Column(ARRAY(Text), nullable=False, server_default="{}")
    active = Column(Boolean, nullable=False, server_default=text("true"))
    description = Column(Text, nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (Index("ix_webhooks_tenant", "tenant_id"),)


class WebhookDelivery(Base):
    """One event for one webhook and its delivery attempts (migration 107, workers/tasks/webhooks.py)."""
    __tablename__ = "webhook_deliveries"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    webhook_id = Column(UUID(as_uuid=True), ForeignKey("webhooks.id", ondelete="CASCADE"), nullable=False)
    event = Column(Text, nullable=False)
    event_id = Column(UUID(as_uuid=True), nullable=False)
    payload = Column(JSONB, nullable=False)
    status = Column(Text, nullable=False, server_default="pending")  # pending | retrying | delivered | failed
    attempts = Column(Integer, nullable=False, server_default="0")
    next_attempt_at = Column(DateTime(timezone=True), nullable=True, server_default=text("now()"))
    last_attempt_at = Column(DateTime(timezone=True), nullable=True)
    response_code = Column(Integer, nullable=True)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    delivered_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'retrying', 'delivered', 'failed')", name="ck_webhook_deliveries_status"),
        UniqueConstraint("webhook_id", "event_id", name="uq_webhook_deliveries_event"),
        Index("ix_webhook_deliveries_webhook", "tenant_id", "webhook_id", "created_at"),
        Index("ix_webhook_deliveries_due", "next_attempt_at", postgresql_where=text("status IN ('pending', 'retrying')")),
    )


class ConfigDriftAlert(Base):
    """One config load or sync that changed what rules depend on (migration 108, api/services/drift_alerts.py)."""
    __tablename__ = "config_drift_alerts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)
    source = Column(Text, nullable=False)  # config_load | config_sync
    run_id = Column(UUID(as_uuid=True), nullable=False)
    areas = Column(JSONB, nullable=False, server_default="[]")
    rules = Column(ARRAY(Text), nullable=False, server_default="{}")
    objects = Column(ARRAY(Text), nullable=False, server_default="{}")
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="SET NULL"), nullable=True)
    notified = Column(Integer, nullable=False, server_default="0")
    rescore_queued = Column(Boolean, nullable=False, server_default=text("false"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("source IN ('config_load', 'config_sync')", name="ck_config_drift_alerts_source"),
        UniqueConstraint("tenant_id", "run_id", name="uq_config_drift_alerts_run"),
        Index("ix_config_drift_alerts_tenant_created", "tenant_id", "created_at"),
    )


class ContractBreach(Base):
    """One object of a finished run below a contract's threshold (migration 110, api/services/contract_enforcement.py)."""
    __tablename__ = "contract_breaches"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    contract_id = Column(UUID(as_uuid=True), ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), nullable=False)
    module = Column(Text, nullable=False)
    metric = Column(Text, nullable=False)  # score | critical_breaches | <dimension>
    threshold = Column(Float, nullable=True)
    actual = Column(Float, nullable=True)
    enforced = Column(Boolean, nullable=False, server_default=text("false"))
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("contract_id", "version_id", "module", "metric", name="uq_contract_breaches_metric"),
        Index("ix_contract_breaches_contract", "tenant_id", "contract_id", "created_at"),
        Index("ix_contract_breaches_version", "tenant_id", "version_id"),
    )


class ExtractionChange(Base):
    """How one data table of an extraction was read and what changed since the previous one (migration 111,
    api/services/delta_extraction.py)."""
    __tablename__ = "extraction_changes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    version_id = Column(UUID(as_uuid=True), ForeignKey("analysis_versions.id", ondelete="CASCADE"), nullable=False)
    table_name = Column(Text, nullable=False)
    mode = Column(Text, nullable=False)  # full | change_documents | change_date
    rows_read = Column(BigInteger, nullable=False, server_default="0")
    rows_total = Column(BigInteger, nullable=True)
    inserted = Column(BigInteger, nullable=True)
    updated = Column(BigInteger, nullable=True)
    deleted = Column(BigInteger, nullable=True)
    unchanged = Column(BigInteger, nullable=True)
    duration_s = Column(Float, nullable=True)
    method = Column(Text, nullable=True)  # migration 229: NULL or 'hash' (record_hashes), 'columnar' (DuckDB md5)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("mode IN ('full', 'change_documents', 'change_date')", name="ck_extraction_changes_mode"),
        UniqueConstraint("version_id", "table_name", name="uq_extraction_changes_table"),
        Index("ix_extraction_changes_version", "tenant_id", "version_id"),
    )


# ── Step 10: policy packs, digests, sandbox, record history (migrations 113-116) ──


class PolicyPack(Base):
    """A pack of sap/policy_packs.yaml as one tenant applied it (migration 113, api/services/policy_packs.py)."""
    __tablename__ = "policy_packs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    pack_id = Column(Text, nullable=False)
    applied = Column(Boolean, nullable=False, server_default=text("false"))
    applied_at = Column(DateTime(timezone=True), nullable=True)
    applied_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    applied_by_label = Column(Text, nullable=True)
    unapplied_at = Column(DateTime(timezone=True), nullable=True)
    unapplied_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    unapplied_by_label = Column(Text, nullable=True)

    __table_args__ = (UniqueConstraint("tenant_id", "pack_id", name="uq_policy_packs_pack"),)


class PolicyFieldClass(Base):
    """One field class of an applied pack, materialised at apply time (migration 113)."""
    __tablename__ = "policy_field_classes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    pack_id = Column(Text, nullable=False)
    class_id = Column(Text, nullable=False)
    label = Column(Text, nullable=False)
    authority = Column(Text, nullable=False)
    fields = Column(ARRAY(Text), nullable=False, server_default="{}")
    rules = Column(ARRAY(Text), nullable=False, server_default="{}")
    materialised_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("tenant_id", "pack_id", "class_id", name="uq_policy_field_classes_class"),
        Index("ix_policy_field_classes_rules", "rules", postgresql_using="gin"),
    )


class DigestSchedule(Base):
    """A scheduled digest for a role or a migration wave (migration 114, workers/tasks/digests.py)."""
    __tablename__ = "digest_schedules"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    name = Column(Text, nullable=False)
    audience = Column(Text, nullable=False)  # role | wave
    role = Column(Text, nullable=True)
    wave_id = Column(UUID(as_uuid=True), ForeignKey("migration_waves.id", ondelete="CASCADE"), nullable=True)
    cron = Column(Text, nullable=False)
    timezone = Column(Text, nullable=False, server_default="UTC")
    channel = Column(Text, nullable=False)  # email | webhook | alert_channel
    recipients = Column(ARRAY(Text), nullable=False, server_default="{}")
    recipient_user_ids = Column(ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}")
    alert_channel_id = Column(UUID(as_uuid=True), ForeignKey("alert_channels.id", ondelete="SET NULL"), nullable=True)
    attach_pdf = Column(Boolean, nullable=False, server_default=text("true"))
    enabled = Column(Boolean, nullable=False, server_default=text("true"))
    last_sent_at = Column(DateTime(timezone=True), nullable=True)
    next_run_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("audience IN ('role', 'wave')", name="ck_digest_schedules_audience"),
        CheckConstraint("channel IN ('email', 'webhook', 'alert_channel')", name="ck_digest_schedules_channel"),
        CheckConstraint("(audience = 'role' AND role IS NOT NULL) OR (audience = 'wave' AND wave_id IS NOT NULL)",
                        name="ck_digest_schedules_target"),
        Index("ix_digest_schedules_due", "tenant_id", "next_run_at", postgresql_where=text("enabled")),
    )


class DigestDelivery(Base):
    """One claimed slot of a digest schedule and what came of it (migration 114)."""
    __tablename__ = "digest_deliveries"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    schedule_id = Column(UUID(as_uuid=True), ForeignKey("digest_schedules.id", ondelete="CASCADE"), nullable=False)
    due_at = Column(DateTime(timezone=True), nullable=False)
    manual = Column(Boolean, nullable=False, server_default=text("false"))
    status = Column(Text, nullable=False, server_default="sending")  # sending | sent | failed | skipped
    reason = Column(Text, nullable=True)
    delivered = Column(Integer, nullable=False, server_default="0")
    failed = Column(Integer, nullable=False, server_default="0")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    finished_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('sending', 'sent', 'failed', 'skipped')", name="ck_digest_deliveries_status"),
        UniqueConstraint("schedule_id", "due_at", name="uq_digest_deliveries_slot"),
        Index("ix_digest_deliveries_schedule", "tenant_id", "schedule_id", "created_at"),
    )


class SkippedDelivery(Base):
    """A delivery a sender held back, e.g. while the tenant is in sandbox mode (migration 115)."""
    __tablename__ = "skipped_deliveries"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    channel = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)
    ref = Column(Text, nullable=True)
    reason = Column(Text, nullable=False, server_default="sandbox")
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (Index("ix_skipped_deliveries_tenant", "tenant_id", "created_at"),)


# ── Configurable approval workflows (migration 119) ──────────────────────────


class WorkflowDefinition(Base):
    """One version of a tenant's approval workflow for one object kind; steps as JSON (api/services/workflow.py)."""
    __tablename__ = "workflow_definitions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    key = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    object_kind = Column(Text, nullable=False)  # fix_batch | change_request
    version = Column(Integer, nullable=False)
    active = Column(Boolean, nullable=False, server_default=text("false"))
    definition = Column(JSONB, nullable=False)
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_by_label = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    activated_at = Column(DateTime(timezone=True), nullable=True)
    activated_by_label = Column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("object_kind IN ('fix_batch', 'change_request', 'merge')", name="ck_workflow_definitions_kind"),
        UniqueConstraint("tenant_id", "key", "version", name="uq_workflow_definitions_version"),
        Index("uq_workflow_definitions_active", "tenant_id", "object_kind", unique=True,
              postgresql_where=text("active")),
    )


class WorkflowInstance(Base):
    """One run of a definition version over one object, with the facts its conditions were evaluated against."""
    __tablename__ = "workflow_instances"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    definition_id = Column(UUID(as_uuid=True), ForeignKey("workflow_definitions.id"), nullable=False)
    definition_key = Column(Text, nullable=False)
    definition_version = Column(Integer, nullable=False)
    object_kind = Column(Text, nullable=False)
    object_id = Column(Text, nullable=False)
    status = Column(Text, nullable=False, server_default="in_progress")
    requester_id = Column(UUID(as_uuid=True), nullable=True)
    requester_label = Column(Text, nullable=True)
    facts = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    started_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    completed_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('in_progress', 'approved', 'rejected', 'cancelled', 'withdrawn')",
                        name="ck_workflow_instances_status"),
        Index("ix_workflow_instances_object", "tenant_id", "object_kind", "object_id"),
        Index("uq_workflow_instances_open", "tenant_id", "object_kind", "object_id", unique=True,
              postgresql_where=text("status = 'in_progress'")),
    )


class WorkflowTask(Base):
    """One step of an instance: who may decide, quorum, due time, votes and the decision."""
    __tablename__ = "workflow_tasks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    instance_id = Column(UUID(as_uuid=True), ForeignKey("workflow_instances.id", ondelete="CASCADE"), nullable=False)
    step_index = Column(SmallInteger, nullable=False)
    step_name = Column(Text, nullable=False)
    assignee_rule = Column(JSONB, nullable=False)
    assigned_users = Column(ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}")
    assignee_note = Column(Text, nullable=True)
    quorum = Column(Text, nullable=False, server_default="any")
    requester_may_approve = Column(Boolean, nullable=False, server_default=text("false"))
    status = Column(Text, nullable=False, server_default="waiting")
    skip_reason = Column(Text, nullable=True)
    sla_hours = Column(Float, nullable=True)
    escalate = Column(Boolean, nullable=False, server_default=text("true"))
    due_at = Column(DateTime(timezone=True), nullable=True)
    escalation_level = Column(SmallInteger, nullable=False, server_default="0")
    escalated_to = Column(ARRAY(UUID(as_uuid=True)), nullable=False, server_default="{}")
    overdue_notified_at = Column(DateTime(timezone=True), nullable=True)
    votes = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    decided_by_label = Column(Text, nullable=True)
    on_behalf_of = Column(UUID(as_uuid=True), nullable=True)
    decision = Column(Text, nullable=True)
    comment = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    activated_at = Column(DateTime(timezone=True), nullable=True)
    notified_at = Column(DateTime(timezone=True), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('waiting', 'pending', 'approved', 'rejected', 'skipped', 'cancelled')",
                        name="ck_workflow_tasks_status"),
        CheckConstraint("quorum IN ('any', 'all')", name="ck_workflow_tasks_quorum"),
        UniqueConstraint("instance_id", "step_index", name="uq_workflow_tasks_step"),
        Index("ix_workflow_tasks_pending", "tenant_id", "status", "due_at"),
    )


class WorkflowEvent(Base):
    """Append-only trail of every workflow and change request transition, with the actor."""
    __tablename__ = "workflow_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    object_kind = Column(Text, nullable=False)
    object_id = Column(Text, nullable=False)
    instance_id = Column(UUID(as_uuid=True), ForeignKey("workflow_instances.id", ondelete="CASCADE"), nullable=True)
    task_id = Column(UUID(as_uuid=True), ForeignKey("workflow_tasks.id", ondelete="CASCADE"), nullable=True)
    action = Column(Text, nullable=False)
    from_status = Column(Text, nullable=True)
    to_status = Column(Text, nullable=True)
    actor_id = Column(UUID(as_uuid=True), nullable=True)
    actor_label = Column(Text, nullable=True)
    detail = Column(JSONB, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (Index("ix_workflow_events_object", "tenant_id", "object_kind", "object_id", "created_at"),)


# ── Master data change requests (migration 120) ──────────────────────────────


class ChangeRequest(Base):
    """A proposed create or change of a material, customer, vendor or business partner (api/services/change_requests.py)."""
    __tablename__ = "change_requests"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    kind = Column(Text, nullable=False)  # create | change
    object = Column(Text, nullable=False)  # material | customer | vendor | business_partner
    target_system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="SET NULL"), nullable=True)
    object_key = Column(Text, nullable=True)
    title = Column(Text, nullable=True)
    payload = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    status = Column(Text, nullable=False, server_default="draft")
    requester_id = Column(UUID(as_uuid=True), nullable=True)
    requester_label = Column(Text, nullable=True)
    workflow_instance_id = Column(UUID(as_uuid=True), ForeignKey("workflow_instances.id", ondelete="SET NULL"),
                                  nullable=True)
    precheck = Column(JSONB, nullable=True)
    validated_at = Column(DateTime(timezone=True), nullable=True)
    sap_key = Column(Text, nullable=True)
    sap_result = Column(JSONB, nullable=True)
    sap_phase = Column(Text, nullable=True)
    sap_attempts = Column(Integer, nullable=False, server_default="0")
    delivery = Column(Text, nullable=True)  # sap | export
    export = Column(JSONB, nullable=True)
    reason = Column(Text, nullable=True)
    record_keys = Column(JSONB, nullable=True)  # mass_change: the SAP keys of the records (migration 125)
    entry_fingerprint = Column(Text, nullable=True)  # opened from the entry gate: HMAC of module and candidate (136)
    entry_released_at = Column(DateTime(timezone=True), nullable=True)  # approved candidate released to the SAP save (141)
    export_downloaded_at = Column(DateTime(timezone=True), nullable=True)  # the export load file was taken (141)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("kind IN ('create', 'change', 'mass_change')", name="ck_change_requests_kind"),
        CheckConstraint("object IN ('material', 'customer', 'vendor', 'business_partner')",
                        name="ck_change_requests_object"),
        CheckConstraint("status IN ('draft', 'submitted', 'in_approval', 'approved', 'rejected', 'creating', "
                        "'created', 'failed', 'cancelled')", name="ck_change_requests_status"),
        CheckConstraint("kind IN ('create', 'mass_change') OR object_key IS NOT NULL",
                        name="ck_change_requests_change_key"),
        Index("ix_change_requests_status", "tenant_id", "status", "created_at"),
        Index("ix_change_requests_requester", "tenant_id", "requester_id", "created_at"),
        Index("uq_change_requests_entry_open", "tenant_id", "entry_fingerprint", unique=True,
              postgresql_where=text("entry_fingerprint IS NOT NULL AND entry_released_at IS NULL AND status IN "
                                    "('draft', 'submitted', 'in_approval', 'approved', 'creating', 'failed')")),
        Index("ix_change_requests_entry_latest", "tenant_id", "entry_fingerprint", text("created_at DESC"),
              postgresql_where=text("entry_fingerprint IS NOT NULL")),
        Index("ix_change_requests_entry", "tenant_id", text("created_at DESC"),
              postgresql_where=text("entry_fingerprint IS NOT NULL")),
    )


class ChangeRequestFieldChange(Base):
    """One field of a draft set, changed, removed or defaulted, with old and new value (migration 124)."""
    __tablename__ = "change_request_field_changes"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    request_id = Column(UUID(as_uuid=True), ForeignKey("change_requests.id", ondelete="CASCADE"), nullable=False)
    field = Column(Text, nullable=False)
    record_key = Column(Text, nullable=True)  # mass_change: the record this row belongs to (migration 125)
    action = Column(Text, nullable=False)  # set | changed | removed | defaulted | derived
    old_value = Column(Text, nullable=True)
    new_value = Column(Text, nullable=True)
    actor_id = Column(UUID(as_uuid=True), nullable=True)
    actor_label = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (Index("ix_cr_field_changes_request", "tenant_id", "request_id", "created_at"),)


class RequestDefault(Base):
    """A tenant value filled into an empty field of a create request (migration 124)."""
    __tablename__ = "request_defaults"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    object = Column(Text, nullable=False)
    field = Column(Text, nullable=False)
    value = Column(Text, nullable=False)
    updated_by = Column(UUID(as_uuid=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (UniqueConstraint("tenant_id", "object", "field", name="uq_request_defaults"),)


class RequestDerivation(Base):
    """When ``when_field`` of a request is one of ``when_values``, set ``target_field`` to ``value`` (migration 126)."""
    __tablename__ = "request_derivations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    object = Column(Text, nullable=False)
    when_field = Column(Text, nullable=False)
    when_values = Column(JSONB, nullable=False)
    target_field = Column(Text, nullable=False)
    value = Column(Text, nullable=True)  # constant; exactly one of value and source_field (migration 128)
    source_field = Column(Text, nullable=True)  # copy this field of the request into target_field
    updated_by = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (UniqueConstraint("tenant_id", "object", "when_field", "when_values", "target_field",
                                       name="uq_request_derivations"),
                      CheckConstraint("(value IS NULL) <> (source_field IS NULL)", name="ck_request_derivations_one_action"))


class RequestCriticalField(Base):
    """A TABLE.FIELD whose change needs an extra approval step (migration 126)."""
    __tablename__ = "request_critical_fields"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    object = Column(Text, nullable=False)
    field = Column(Text, nullable=False)
    updated_by = Column(UUID(as_uuid=True), nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (UniqueConstraint("tenant_id", "object", "field", name="uq_request_critical_fields"),)


class ChangeRequestAttachment(Base):
    """Metadata of a file attached to a change request."""
    __tablename__ = "change_request_attachments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    request_id = Column(UUID(as_uuid=True), ForeignKey("change_requests.id", ondelete="CASCADE"), nullable=False)
    filename = Column(Text, nullable=False)
    content_type = Column(Text, nullable=True)
    size_bytes = Column(BigInteger, nullable=True)
    sha256 = Column(Text, nullable=True)
    storage_key = Column(Text, nullable=True)
    uploaded_by = Column(UUID(as_uuid=True), nullable=True)
    uploaded_by_label = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (Index("ix_change_request_attachments_request", "tenant_id", "request_id"),)


class ChangeRequestComment(Base):
    """One comment on a change request."""
    __tablename__ = "change_request_comments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    request_id = Column(UUID(as_uuid=True), ForeignKey("change_requests.id", ondelete="CASCADE"), nullable=False)
    author_id = Column(UUID(as_uuid=True), nullable=True)
    author_label = Column(Text, nullable=True)
    body = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (Index("ix_change_request_comments_request", "tenant_id", "request_id", "created_at"),)


class ExternalDbConnection(Base):
    """A read-only connection to a non-SAP SQL database (migration 147). The password is encrypted, never returned."""

    __tablename__ = "external_db_connections"

    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()"))
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)
    name = Column(Text, nullable=False)
    engine = Column(Text, nullable=False, server_default="postgres")
    host = Column(Text, nullable=False)
    port = Column(Integer, nullable=False, server_default="5432")
    database = Column(Text, nullable=False)
    username = Column(Text, nullable=False)
    encrypted_password = Column(Text, nullable=False)
    ssl_mode = Column(Text, nullable=False, server_default="require")
    created_by = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    last_tested_at = Column(DateTime(timezone=True), nullable=True)
    last_test_ok = Column(Integer, nullable=True)
    last_loaded_at = Column(DateTime(timezone=True), nullable=True)
    key_version = Column(Integer, nullable=False, server_default="1")

    __table_args__ = (UniqueConstraint("tenant_id", "name"),)


# --- NXT Meridian Academy (migration 195, api/services/academy.py) ---------------------------------------------
# The five catalogue tables are global (no tenant, no RLS; written by the content sync only). The five after them
# are tenant tables under row-level security.

def _uuid_pk():
    return Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))


def _tenant_col():
    return Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False)


def _now_col(nullable=False):
    return Column(DateTime(timezone=True), nullable=nullable, server_default=text("now()") if not nullable else None)


class AcademyCourse(Base):
    __tablename__ = "academy_courses"
    id = _uuid_pk()
    code = Column(Text, nullable=False)
    title = Column(Text, nullable=False)
    summary = Column(Text, nullable=False, server_default="")
    kind = Column(Text, nullable=False)  # foundation | role | elective
    sort = Column(Integer, nullable=False, server_default="0")
    retired_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _now_col()
    __table_args__ = (
        UniqueConstraint("code", name="uq_academy_courses_code"),
        CheckConstraint("kind IN ('foundation','role','elective')", name="ck_academy_courses_kind"),
    )


class AcademyCourseVersion(Base):
    __tablename__ = "academy_course_versions"
    id = _uuid_pk()
    course_id = Column(UUID(as_uuid=True), ForeignKey("academy_courses.id", ondelete="CASCADE"), nullable=False)
    version = Column(Integer, nullable=False)
    change_kind = Column(Text, nullable=False, server_default="major")  # major | minor
    changed_modules = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    content_sha256 = Column(Text, nullable=False)
    pass_mark = Column(Integer, nullable=False, server_default="80")
    questions_per_attempt = Column(Integer, nullable=False, server_default="15")
    time_limit_min = Column(Integer, nullable=False, server_default="30")
    validity_months = Column(Integer, nullable=False, server_default="24")
    published_at = _now_col()
    __table_args__ = (
        UniqueConstraint("course_id", "version", name="uq_academy_course_versions"),
        CheckConstraint("change_kind IN ('major','minor')", name="ck_academy_cv_change"),
        CheckConstraint("pass_mark BETWEEN 1 AND 100", name="ck_academy_cv_pass"),
    )


class AcademyModule(Base):
    __tablename__ = "academy_modules"
    id = _uuid_pk()
    course_version_id = Column(UUID(as_uuid=True), ForeignKey("academy_course_versions.id", ondelete="CASCADE"), nullable=False)
    key = Column(Text, nullable=False)
    position = Column(Integer, nullable=False)
    title = Column(Text, nullable=False)
    objectives = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    video_key = Column(Text, nullable=False)
    duration_s = Column(Integer, nullable=False)
    transcript_md = Column(Text, nullable=False, server_default="")
    task = Column(JSONB, nullable=False)
    legacy_video = Column(Text, nullable=True)
    __table_args__ = (UniqueConstraint("course_version_id", "key", name="uq_academy_modules"),)


class AcademyQuestion(Base):
    __tablename__ = "academy_questions"
    id = _uuid_pk()
    course_version_id = Column(UUID(as_uuid=True), ForeignKey("academy_course_versions.id", ondelete="CASCADE"), nullable=False)
    module_key = Column(Text, nullable=False)
    key = Column(Text, nullable=False)
    pool = Column(Text, nullable=False)  # check | exam
    kind = Column(Text, nullable=False)  # single | multi | scenario | order
    prompt = Column(Text, nullable=False)
    options = Column(JSONB, nullable=False)
    answer = Column(JSONB, nullable=False)
    explanation = Column(Text, nullable=False, server_default="")
    __table_args__ = (
        UniqueConstraint("course_version_id", "key", name="uq_academy_questions"),
        CheckConstraint("pool IN ('check','exam')", name="ck_academy_q_pool"),
        CheckConstraint("kind IN ('single','multi','scenario','order')", name="ck_academy_q_kind"),
    )


class AcademyPathCourse(Base):
    __tablename__ = "academy_path_courses"
    id = _uuid_pk()
    role_key = Column(Text, nullable=False)
    course_id = Column(UUID(as_uuid=True), ForeignKey("academy_courses.id", ondelete="CASCADE"), nullable=False)
    required = Column(Boolean, nullable=False, server_default=text("true"))
    position = Column(Integer, nullable=False)
    __table_args__ = (UniqueConstraint("role_key", "course_id", name="uq_academy_path_courses"),)


class AcademyAssignment(Base):
    __tablename__ = "academy_assignments"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    course_id = Column(UUID(as_uuid=True), ForeignKey("academy_courses.id"), nullable=False)
    target_kind = Column(Text, nullable=False)  # role | user
    role_key = Column(Text, nullable=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    required = Column(Boolean, nullable=False, server_default=text("true"))
    due_at = Column(DateTime(timezone=True), nullable=True)
    due_days = Column(Integer, nullable=True)
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        CheckConstraint(
            "(target_kind = 'role' AND role_key IS NOT NULL AND user_id IS NULL) OR "
            "(target_kind = 'user' AND user_id IS NOT NULL AND role_key IS NULL)", name="ck_academy_assign_target"),
    )


class AcademyEnrollment(Base):
    __tablename__ = "academy_enrollments"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    course_id = Column(UUID(as_uuid=True), ForeignKey("academy_courses.id"), nullable=False)
    course_version_id = Column(UUID(as_uuid=True), ForeignKey("academy_course_versions.id"), nullable=False)
    source = Column(Text, nullable=False)  # path | assignment | self
    assignment_id = Column(UUID(as_uuid=True), ForeignKey("academy_assignments.id", ondelete="SET NULL"), nullable=True)
    required = Column(Boolean, nullable=False, server_default=text("false"))
    due_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(Text, nullable=False, server_default="not_started")
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    last_activity_at = Column(DateTime(timezone=True), nullable=True)
    exam_fails = Column(Integer, nullable=False, server_default="0")
    exam_locked_until = Column(DateTime(timezone=True), nullable=True)
    reminded_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _now_col()
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", "course_id", name="uq_academy_enrollments"),
        CheckConstraint("status IN ('not_started','in_progress','failed','passed','expired')", name="ck_academy_enr_status"),
        CheckConstraint("source IN ('path','assignment','self')", name="ck_academy_enr_source"),
        Index("ix_academy_enrollments_user", "tenant_id", "user_id"),
    )


class AcademyModuleProgress(Base):
    __tablename__ = "academy_module_progress"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    enrollment_id = Column(UUID(as_uuid=True), ForeignKey("academy_enrollments.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    course_version_id = Column(UUID(as_uuid=True), ForeignKey("academy_course_versions.id"), nullable=False)
    module_key = Column(Text, nullable=False)
    video_watched_s = Column(Integer, nullable=False, server_default="0")
    video_done_at = Column(DateTime(timezone=True), nullable=True)
    task_opened_at = Column(DateTime(timezone=True), nullable=True)
    task_done_at = Column(DateTime(timezone=True), nullable=True)
    task_evidence = Column(JSONB, nullable=True)
    check_passed_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        UniqueConstraint("enrollment_id", "course_version_id", "module_key", name="uq_academy_module_progress"),
    )


class AcademyAttempt(Base):
    __tablename__ = "academy_attempts"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    enrollment_id = Column(UUID(as_uuid=True), ForeignKey("academy_enrollments.id", ondelete="CASCADE"), nullable=False)
    course_version_id = Column(UUID(as_uuid=True), ForeignKey("academy_course_versions.id"), nullable=False)
    kind = Column(Text, nullable=False)  # check | task | exam
    module_key = Column(Text, nullable=True)
    attempt_no = Column(Integer, nullable=False)
    started_at = _now_col()
    expires_at = Column(DateTime(timezone=True), nullable=True)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    duration_s = Column(Integer, nullable=True)
    question_ids = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    option_order = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    answers = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    correct = Column(Integer, nullable=True)
    total = Column(Integer, nullable=True)
    score_pct = Column(Integer, nullable=True)
    module_scores = Column(JSONB, nullable=True)
    passed = Column(Boolean, nullable=True)
    status = Column(Text, nullable=False, server_default="open")
    __table_args__ = (
        CheckConstraint("kind IN ('check','task','exam')", name="ck_academy_att_kind"),
        CheckConstraint("status IN ('open','submitted','expired','abandoned')", name="ck_academy_att_status"),
        Index("ix_academy_attempts_user", "tenant_id", "user_id", text("started_at DESC")),
        Index("uq_academy_attempts_open_exam", "enrollment_id", unique=True,
              postgresql_where=text("kind = 'exam' AND status = 'open'")),
    )


class AcademyCertificate(Base):
    __tablename__ = "academy_certificates"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    user_label = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)  # course | path
    course_id = Column(UUID(as_uuid=True), ForeignKey("academy_courses.id"), nullable=True)
    course_version_id = Column(UUID(as_uuid=True), ForeignKey("academy_course_versions.id"), nullable=True)
    path_role = Column(Text, nullable=True)
    attempt_id = Column(UUID(as_uuid=True), ForeignKey("academy_attempts.id"), nullable=True)
    score_pct = Column(Integer, nullable=True)
    serial = Column(Text, nullable=False)
    content = Column(JSONB, nullable=False)
    content_sha256 = Column(Text, nullable=False)
    report_file_id = Column(UUID(as_uuid=True), ForeignKey("report_files.id", ondelete="SET NULL"), nullable=True)
    issued_at = _now_col()
    expires_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(Text, nullable=False, server_default="valid")
    revoked_by = Column(UUID(as_uuid=True), nullable=True)
    revoked_by_label = Column(Text, nullable=True)
    revoked_reason = Column(Text, nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        UniqueConstraint("serial", name="uq_academy_certificates_serial"),
        CheckConstraint("(kind = 'course' AND course_id IS NOT NULL) OR (kind = 'path' AND path_role IS NOT NULL)",
                        name="ck_academy_cert_kind"),
        CheckConstraint("status IN ('valid','superseded','expired','revoked')", name="ck_academy_cert_status"),
        Index("ix_academy_certificates_user", "tenant_id", "user_id"),
    )


# ── Phase 2 wave 1 (migrations 196-199, docs/phase2/W1-foundation-spec.md) ──


class SnapshotManifest(Base):
    """The sealed manifest of one extraction version. Write-once (migration 196, api/services/snapshot_store.py)."""
    __tablename__ = "snapshot_manifests"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    version_id = Column(UUID(as_uuid=True), nullable=False)  # no foreign key: outlives a purged version
    system_id = Column(Text, nullable=True)
    system_type = Column(Text, nullable=True)
    source_label = Column(Text, nullable=True)
    baseline_version_id = Column(UUID(as_uuid=True), nullable=True)
    extraction_mode = Column(Text, nullable=False)
    prefix = Column(Text, nullable=False)
    table_count = Column(Integer, nullable=False)
    row_count = Column(BigInteger, nullable=False)
    bytes = Column(BigInteger, nullable=False)
    manifest_sha256 = Column(Text, nullable=False)
    sealed_by = Column(Text, nullable=False)
    engine_version = Column(Text, nullable=True)
    sealed_at = _now_col()
    __table_args__ = (
        CheckConstraint("extraction_mode IN ('full', 'delta', 'upload')", name="ck_snapshot_manifests_mode"),
        CheckConstraint("sealed_by IN ('extraction', 'backfill')", name="ck_snapshot_manifests_sealed_by"),
        UniqueConstraint("tenant_id", "version_id", name="uq_snapshot_manifests_version"),
    )


class SnapshotObject(Base):
    """One stored object generation of a manifest. Write-once; an erasure rewrite appends generation + 1."""
    __tablename__ = "snapshot_objects"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    manifest_id = Column(UUID(as_uuid=True), ForeignKey("snapshot_manifests.id"), nullable=False)
    kind = Column(Text, nullable=False)  # table | delta | changedocs
    table_name = Column(Text, nullable=False)
    object_key = Column(Text, nullable=False)
    generation = Column(Integer, nullable=False, server_default="1")
    row_count = Column(BigInteger, nullable=False)
    bytes = Column(BigInteger, nullable=False)
    sha256 = Column(Text, nullable=False)
    schema_hash = Column(Text, nullable=False)
    supersedes = Column(UUID(as_uuid=True), nullable=True)
    reason = Column(Text, nullable=True)  # erasure
    created_at = _now_col()
    __table_args__ = (
        CheckConstraint("kind IN ('table', 'delta', 'changedocs')", name="ck_snapshot_objects_kind"),
        CheckConstraint("reason IS NULL OR reason = 'erasure'", name="ck_snapshot_objects_reason"),
        UniqueConstraint("manifest_id", "kind", "table_name", "generation", name="uq_snapshot_objects_generation"),
        Index("ix_snapshot_objects_manifest", "tenant_id", "manifest_id"),
    )


class SnapshotEvent(Base):
    """Append-only history of a sealed snapshot. Counts and digests only, never a record key or value."""
    __tablename__ = "snapshot_events"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    manifest_id = Column(UUID(as_uuid=True), ForeignKey("snapshot_manifests.id"), nullable=False)
    event = Column(Text, nullable=False)  # tombstone | compacted | verified | verify_failed | purged
    table_name = Column(Text, nullable=True)
    detail = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    actor_label = Column(Text, nullable=True)
    created_at = _now_col()
    __table_args__ = (
        CheckConstraint("event IN ('tombstone', 'compacted', 'verified', 'verify_failed', 'purged')",
                        name="ck_snapshot_events_event"),
        Index("ix_snapshot_events_manifest", "tenant_id", "manifest_id", "created_at"),
    )


class DecisionLedger(Base):
    """Append-only, hash-chained record of every steward decision (migration 197, api/services/ledger.py).
    ledger_seq, prev_hash, row_hash, payload_hash, key_hash and supersedes are set by the BEFORE INSERT trigger."""
    __tablename__ = "decision_ledger"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    ledger_seq = Column(BigInteger, nullable=False)
    prev_hash = Column(Text, nullable=False)
    row_hash = Column(Text, nullable=False)
    payload_hash = Column(Text, nullable=False)
    scope = Column(Text, nullable=False)
    module = Column(Text, nullable=False)
    check_id = Column(Text, nullable=False)
    grain = Column(Text, nullable=True)
    record_key = Column(Text, nullable=True)  # nulled by a subject erasure
    key_hash = Column(LargeBinary, nullable=False)
    field_set = Column(ARRAY(Text), nullable=False, server_default="{}")
    input_hash = Column(LargeBinary, nullable=True)
    snapshot_version_id = Column(UUID(as_uuid=True), nullable=True)
    decision = Column(Text, nullable=False)
    origin = Column(Text, nullable=False)
    reason = Column(Text, nullable=True)
    note = Column(Text, nullable=True)
    value_before = Column(Text, nullable=True)
    value_after = Column(Text, nullable=True)
    field = Column(Text, nullable=True)
    judged_values = Column(JSONB, nullable=True)
    rule_hash = Column(Text, nullable=True)
    rule_set = Column(Text, nullable=True)
    actor_user_id = Column(UUID(as_uuid=True), nullable=True)
    actor_label = Column(Text, nullable=False)
    approver_user_id = Column(UUID(as_uuid=True), nullable=True)
    approver_label = Column(Text, nullable=True)
    source_table = Column(Text, nullable=False)
    source_id = Column(UUID(as_uuid=True), nullable=True)
    issue_id = Column(UUID(as_uuid=True), nullable=True)
    batch_id = Column(UUID(as_uuid=True), nullable=True)
    supersedes = Column(UUID(as_uuid=True), nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=False)
    created_at = _now_col()
    __table_args__ = (
        CheckConstraint("decision IN ('accept', 'fix_value', 'reject', 'waive', 'withdraw', 'reopen')",
                        name="ck_decision_ledger_decision"),
        CheckConstraint("origin IN ('steward', 'approval', 'carry', 'input_changed', 'review', 'undo', "
                        "'backfill', 'anchor')", name="ck_decision_ledger_origin"),
        UniqueConstraint("tenant_id", "ledger_seq", name="uq_decision_ledger_seq"),
        Index("ix_decision_ledger_key", "tenant_id", "scope", "check_id", "key_hash", text("ledger_seq DESC")),
        Index("ix_decision_ledger_module", "tenant_id", "module", "decided_at"),
        Index("uq_decision_ledger_source", "tenant_id", "source_table", "source_id", "decision", "origin",
              unique=True, postgresql_where=text("source_id IS NOT NULL")),
    )


class LedgerChainHead(Base):
    """Last seq and hash of a tenant's ledger chain (migration 197). Moved only by the chain trigger."""
    __tablename__ = "ledger_chain_head"
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    last_seq = Column(BigInteger, nullable=False)
    last_hash = Column(Text, nullable=False)


class DecisionCurrent(Base):
    """The newest ledger row per (scope, check_id, key_hash); rebuilt from the ledger at any time (migration 197)."""
    __tablename__ = "decision_current"
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    scope = Column(Text, primary_key=True)
    check_id = Column(Text, primary_key=True)
    key_hash = Column(LargeBinary, primary_key=True)
    record_key = Column(Text, nullable=True)
    module = Column(Text, nullable=False)
    grain = Column(Text, nullable=True)
    ledger_id = Column(UUID(as_uuid=True), nullable=False)
    ledger_seq = Column(BigInteger, nullable=False)
    decision = Column(Text, nullable=False)
    origin = Column(Text, nullable=False)
    reason = Column(Text, nullable=True)
    input_hash = Column(LargeBinary, nullable=True)
    snapshot_version_id = Column(UUID(as_uuid=True), nullable=True)
    issue_id = Column(UUID(as_uuid=True), nullable=True)
    actor_user_id = Column(UUID(as_uuid=True), nullable=True)
    actor_label = Column(Text, nullable=False)
    decided_at = Column(DateTime(timezone=True), nullable=False)
    __table_args__ = (Index("ix_decision_current_active", "tenant_id", "scope", "decision"),)


class DecisionReview(Base):
    """A standing decision that needs a second look: values changed (input_changed) or the record was edited in
    SAP (source_edit). Migration 198, api/services/decision_reviews.py."""
    __tablename__ = "decision_reviews"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    ledger_id = Column(UUID(as_uuid=True), ForeignKey("decision_ledger.id"), nullable=False)
    scope = Column(Text, nullable=False)
    module = Column(Text, nullable=False)
    check_id = Column(Text, nullable=False)
    grain = Column(Text, nullable=True)
    record_key = Column(Text, nullable=True)
    key_hash = Column(LargeBinary, nullable=False)
    kind = Column(Text, nullable=False)
    status = Column(Text, nullable=False, server_default="open")
    version_id = Column(UUID(as_uuid=True), nullable=False)
    before_values = Column(JSONB, nullable=True)
    after_values = Column(JSONB, nullable=True)
    changed_fields = Column(ARRAY(Text), nullable=False, server_default="{}")
    timing = Column(Text, nullable=True)
    match = Column(Text, nullable=True)
    changed_by = Column(Text, nullable=True)
    changed_tcode = Column(Text, nullable=True)
    changed_at = Column(DateTime(timezone=True), nullable=True)
    change_number = Column(Text, nullable=True)
    change_count = Column(Integer, nullable=True)
    judged_field_changed = Column(Boolean, nullable=True)
    issue_id = Column(UUID(as_uuid=True), nullable=True)
    item_id = Column(UUID(as_uuid=True), nullable=True)
    assigned_to = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    resolved_by = Column(UUID(as_uuid=True), nullable=True)
    resolved_by_label = Column(Text, nullable=True)
    resolution_note = Column(Text, nullable=True)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _now_col()
    updated_at = _now_col()
    __table_args__ = (
        CheckConstraint("kind IN ('input_changed', 'source_edit')", name="ck_decision_reviews_kind"),
        CheckConstraint("status IN ('open', 'shadow', 'confirmed', 'revised', 'dismissed', 'superseded')",
                        name="ck_decision_reviews_status"),
        CheckConstraint("timing IS NULL OR timing IN ('after_decision', 'before_decision', 'unknown')",
                        name="ck_decision_reviews_timing"),
        CheckConstraint("\"match\" IS NULL OR \"match\" IN ('record', 'object')", name="ck_decision_reviews_match"),
        Index("uq_decision_reviews_live", "tenant_id", "ledger_id", unique=True,
              postgresql_where=text("status IN ('open', 'shadow')")),
        Index("ix_decision_reviews_status", "tenant_id", "status", "kind", "module"),
        Index("ix_decision_reviews_assignee", "tenant_id", "assigned_to", "status"),
    )


class CarryForwardRun(Base):
    """What carry-forward did in one run (migration 198, api/services/ledger_carry.py)."""
    __tablename__ = "carry_forward_runs"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    version_id = Column(UUID(as_uuid=True), nullable=False)
    scope = Column(Text, nullable=False)
    mode = Column(Text, nullable=False)
    ledger_seq_at = Column(BigInteger, nullable=True)
    considered = Column(Integer, nullable=False, server_default="0")
    carried = Column(Integer, nullable=False, server_default="0")
    reapplied = Column(Integer, nullable=False, server_default="0")
    reopened = Column(Integer, nullable=False, server_default="0")
    anchored = Column(Integer, nullable=False, server_default="0")
    unanchored = Column(Integer, nullable=False, server_default="0")
    rule_changed = Column(Integer, nullable=False, server_default="0")
    duration_s = Column(Float, nullable=True)
    created_at = _now_col()
    __table_args__ = (UniqueConstraint("tenant_id", "version_id", name="uq_carry_forward_runs_version"),)


class SourceGuardRun(Base):
    """What the source edit guard checked after one delta extraction (migration 198, api/services/source_guard.py)."""
    __tablename__ = "source_guard_runs"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    version_id = Column(UUID(as_uuid=True), nullable=False)
    baseline_version_id = Column(UUID(as_uuid=True), nullable=True)
    scope = Column(Text, nullable=False)
    status = Column(Text, nullable=False)  # done | skipped | failed
    decisions_checked = Column(Integer, nullable=False, server_default="0")
    flagged = Column(Integer, nullable=False, server_default="0")
    flagged_named = Column(Integer, nullable=False, server_default="0")
    tables_compared = Column(Integer, nullable=False, server_default="0")
    tables_not_compared = Column(ARRAY(Text), nullable=False, server_default="{}")
    changedocs = Column(Boolean, nullable=False, server_default=text("false"))
    field_detail = Column(Text, nullable=False, server_default="none")  # none | partial | full (migration 232)
    flagged_judged = Column(Integer, nullable=False, server_default="0")
    detail = Column(JSONB, nullable=True)
    duration_s = Column(Float, nullable=True)
    created_at = _now_col()
    __table_args__ = (
        CheckConstraint("status IN ('done', 'skipped', 'failed')", name="ck_source_guard_runs_status"),
        CheckConstraint("field_detail IN ('none','partial','full')", name="ck_source_guard_runs_field_detail"),
        UniqueConstraint("tenant_id", "version_id", name="uq_source_guard_runs_version"),
    )


class RunInputBundle(Base):
    """The rule files and inputs a run used, stored once per sha256 (migration 199, api/services/replay_inputs.py)."""
    __tablename__ = "run_input_bundles"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    sha256 = Column(Text, nullable=False)
    object_key = Column(Text, nullable=False)
    bytes = Column(BigInteger, nullable=False)
    rule_set = Column(Text, nullable=True)
    engine_version = Column(Text, nullable=True)
    created_at = _now_col()
    __table_args__ = (UniqueConstraint("tenant_id", "sha256", name="uq_run_input_bundles_sha256"),)


class ReportRebuild(Base):
    """One rebuild check of a stored report file (migration 231, api/services/report_render.py). Append only."""
    __tablename__ = "report_rebuilds"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    file_id = Column(UUID(as_uuid=True), ForeignKey("report_files.id", ondelete="CASCADE"), nullable=False)
    replay_id = Column(UUID(as_uuid=True), nullable=True)
    status = Column(Text, nullable=False)  # match | mismatch | inputs_changed | failed
    original_sha256 = Column(Text, nullable=False)
    sha256 = Column(Text, nullable=True)
    inputs_changed = Column(ARRAY(Text), nullable=False, server_default="{}")
    findings_match = Column(Boolean, nullable=True)
    guarantee = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    error = Column(Text, nullable=True)
    duration_s = Column(Float, nullable=True)
    requested_by = Column(UUID(as_uuid=True), nullable=True)
    requested_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    __table_args__ = (
        CheckConstraint("status IN ('match','mismatch','inputs_changed','failed')", name="ck_report_rebuilds_status"),
        Index("ix_report_rebuilds_file", "tenant_id", "file_id", text("created_at DESC")),
    )


class ReplayRun(Base):
    """An original run's recorded digests, or a replay of it (migration 199, api/services/replay.py)."""
    __tablename__ = "replay_runs"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    version_id = Column(UUID(as_uuid=True), nullable=False)
    kind = Column(Text, nullable=False)  # original | replay
    rules = Column(Text, nullable=False)  # as_run | current
    bundle_sha256 = Column(Text, nullable=True)
    rule_set = Column(Text, nullable=True)
    engine_version = Column(Text, nullable=True)
    manifest_sha256 = Column(Text, nullable=True)
    ledger_seq = Column(BigInteger, nullable=False)
    modules = Column(ARRAY(Text), nullable=False)
    status = Column(Text, nullable=False)
    result_prefix = Column(Text, nullable=True)
    findings_sha256 = Column(Text, nullable=True)
    records_sha256 = Column(Text, nullable=True)
    worklist_sha256 = Column(Text, nullable=True)
    result_sha256 = Column(Text, nullable=True)
    counts = Column(JSONB, nullable=True)
    original_id = Column(UUID(as_uuid=True), nullable=True)
    matches_original = Column(Boolean, nullable=True)
    diff = Column(JSONB, nullable=True)
    guarantee = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    error = Column(Text, nullable=True)
    requested_by = Column(UUID(as_uuid=True), nullable=True)
    requested_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    finished_at = Column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        CheckConstraint("kind IN ('original', 'replay')", name="ck_replay_runs_kind"),
        CheckConstraint("rules IN ('as_run', 'current')", name="ck_replay_runs_rules"),
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="ck_replay_runs_status"),
        Index("ix_replay_runs_version", "tenant_id", "version_id", text("created_at DESC")),
        Index("uq_replay_runs_original", "tenant_id", "version_id", "bundle_sha256", unique=True,
              postgresql_where=text("kind = 'original'")),
    )


# ---------------------------------------------------------------------------
# Phase 2 wave 2: the semantic layer (docs/phase2/W2-semantic-spec.md). Migrations 210 to 213.
# ---------------------------------------------------------------------------


class RuleRevision(Base):
    """One row per tenant, rule and logic hash ever run (migration 210, api/services/rule_identity.py)."""
    __tablename__ = "rule_revisions"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    check_id = Column(Text, nullable=False)
    rule_hash = Column(Text, nullable=False)
    revision = Column(Integer, nullable=False)
    module = Column(Text, nullable=False)
    source = Column(Text, nullable=False)  # shipped | tenant_version | authored | generated
    tenant_version = Column(Integer, nullable=True)
    app_version = Column(Text, nullable=True)
    first_version_id = Column(UUID(as_uuid=True), nullable=False)
    first_seen_at = _now_col()
    last_seen_at = _now_col()
    __table_args__ = (
        CheckConstraint("source IN ('shipped', 'tenant_version', 'authored', 'generated')",
                        name="ck_rule_revisions_source"),
        UniqueConstraint("tenant_id", "check_id", "rule_hash", name="uq_rule_revisions_hash"),
        UniqueConstraint("tenant_id", "check_id", "revision", name="uq_rule_revisions_revision"),
    )


class RulePrecision(Base):
    """Measured precision of one rule revision, rebuilt by the measure step (migration 211,
    api/services/rule_precision.py). rule_hash '' holds decisions made before hashes were tracked."""
    __tablename__ = "rule_precision"
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    check_id = Column(Text, primary_key=True)
    rule_hash = Column(Text, primary_key=True, server_default="")
    revision = Column(Integer, nullable=True)
    module = Column(Text, nullable=False)
    is_current = Column(Boolean, nullable=False, server_default=text("false"))
    real = Column(Integer, nullable=False, server_default="0")
    reject = Column(Integer, nullable=False, server_default="0")
    queue_real = Column(Integer, nullable=False, server_default="0")
    real_eff = Column(Integer, nullable=False, server_default="0")
    reject_eff = Column(Integer, nullable=False, server_default="0")
    actors = Column(Integer, nullable=False, server_default="0")
    precision = Column(Numeric, nullable=True)
    wilson_low = Column(Numeric, nullable=True)
    wilson_high = Column(Numeric, nullable=True)
    open_undecided = Column(Integer, nullable=False, server_default="0")
    ledger_seq_at = Column(BigInteger, nullable=False, server_default="0")
    computed_at = _now_col()


class RuleDemotion(Base):
    """A rule stepping back to advisory: current state and history (migration 211, api/services/rule_tuning.py)."""
    __tablename__ = "rule_demotions"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    check_id = Column(Text, nullable=False)
    rule_hash = Column(Text, nullable=False, server_default="")
    module = Column(Text, nullable=False)
    severity = Column(Text, nullable=True)
    state = Column(Text, nullable=False)  # shadow | proposed | advisory | restored | dismissed
    restore_reason = Column(Text, nullable=True)
    floor = Column(Numeric, nullable=True)
    precision = Column(Numeric, nullable=True)
    wilson_low = Column(Numeric, nullable=True)
    wilson_high = Column(Numeric, nullable=True)
    n_eff = Column(Integer, nullable=True)
    actors = Column(Integer, nullable=True)
    ledger_seq_at = Column(BigInteger, nullable=True)
    proposed_because = Column(Text, nullable=True)
    hold_n = Column(Integer, nullable=True)
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    decided_by_label = Column(Text, nullable=True)
    note = Column(Text, nullable=True)
    notified_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _now_col()
    updated_at = _now_col()
    ended_at = Column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        CheckConstraint("state IN ('shadow', 'proposed', 'advisory', 'restored', 'dismissed')",
                        name="ck_rule_demotions_state"),
        CheckConstraint("restore_reason IS NULL OR restore_reason IN ('rule_changed', 'precision_recovered', 'manual')",
                        name="ck_rule_demotions_restore"),
        CheckConstraint("proposed_because IS NULL OR proposed_because IN ('critical', 'single_actor')",
                        name="ck_rule_demotions_because"),
        Index("uq_rule_demotions_live", "tenant_id", "check_id", unique=True,
              postgresql_where=text("state IN ('shadow', 'proposed', 'advisory')")),
        Index("ix_rule_demotions_state", "tenant_id", "state"),
    )


class RuleReviewQueueItem(Base):
    """One issue a steward is asked to judge so a rule's precision can be measured (migration 211,
    api/services/review_queue.py). The record key is read through the issue and not copied."""
    __tablename__ = "rule_review_queue"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    check_id = Column(Text, nullable=False)
    rule_hash = Column(Text, nullable=False, server_default="")
    module = Column(Text, nullable=False)
    issue_id = Column(UUID(as_uuid=True), ForeignKey("record_issues.id", ondelete="CASCADE"), nullable=False)
    stratum = Column(Text, nullable=True)
    reason = Column(Text, nullable=False)  # unrated | near_floor | stratum | recheck
    priority = Column(Numeric, nullable=False, server_default="0")
    order_key = Column(Text, nullable=False)
    assigned_to = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status = Column(Text, nullable=False, server_default="pending")
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    decided_by_label = Column(Text, nullable=True)
    note = Column(Text, nullable=True)
    created_at = _now_col()
    decided_at = Column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        CheckConstraint("reason IN ('unrated', 'near_floor', 'stratum', 'recheck')", name="ck_rule_review_queue_reason"),
        CheckConstraint("status IN ('pending', 'decided', 'confirmed_real', 'skipped', 'expired')",
                        name="ck_rule_review_queue_status"),
        Index("uq_rule_review_queue_pending", "tenant_id", "issue_id", unique=True,
              postgresql_where=text("status = 'pending'")),
        Index("ix_rule_review_queue_assignee", "tenant_id", "assigned_to", "status", text("priority DESC")),
        Index("ix_rule_review_queue_rule", "tenant_id", "check_id", "status"),
    )


class KeyMergeScenario(Base):
    """What would be merged into what (migration 212, api/services/key_forecast.py)."""
    __tablename__ = "key_merge_scenarios"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    name = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)  # system | company_code | plant
    target_system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)
    target_version_id = Column(UUID(as_uuid=True), nullable=True)
    target_org = Column(Text, nullable=True)
    sources = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    objects = Column(ARRAY(Text), nullable=False, server_default="{}")
    status = Column(Text, nullable=False, server_default="draft")  # draft | forecast | agreed | archived
    agreed_by = Column(UUID(as_uuid=True), nullable=True)
    agreed_by_label = Column(Text, nullable=True)
    agreed_at = Column(DateTime(timezone=True), nullable=True)
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_at = _now_col()
    updated_at = _now_col()
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_key_merge_scenarios_name"),
        CheckConstraint("kind IN ('system', 'company_code', 'plant')", name="ck_key_merge_scenarios_kind"),
        CheckConstraint("status IN ('draft', 'forecast', 'agreed', 'archived')", name="ck_key_merge_scenarios_status"),
    )


class KeyForecastRun(Base):
    """One forecast of a scenario; row-level results are Parquet under staging/<tenant>/_keymaps/<run id>/."""
    __tablename__ = "key_forecast_runs"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    scenario_id = Column(UUID(as_uuid=True), ForeignKey("key_merge_scenarios.id", ondelete="CASCADE"), nullable=False)
    status = Column(Text, nullable=False, server_default="queued")  # queued | running | done | failed
    inputs = Column(JSONB, nullable=True)
    summary = Column(JSONB, nullable=True)
    ranges = Column(JSONB, nullable=True)
    segments = Column(JSONB, nullable=True)
    coverage = Column(JSONB, nullable=True)
    result_prefix = Column(Text, nullable=True)
    result_sha256 = Column(Text, nullable=True)
    task_id = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    requested_by = Column(UUID(as_uuid=True), nullable=True)
    requested_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    finished_at = Column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="ck_key_forecast_runs_status"),
        Index("ix_key_forecast_runs_scenario", "tenant_id", "scenario_id", text("created_at DESC")),
    )


class KeyMappingRule(Base):
    """One strategy per object, source system and group of a scenario (migration 212)."""
    __tablename__ = "key_mapping_rules"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    scenario_id = Column(UUID(as_uuid=True), ForeignKey("key_merge_scenarios.id", ondelete="CASCADE"), nullable=False)
    object = Column(Text, nullable=False)
    source_system_id = Column(UUID(as_uuid=True), nullable=False)
    group_value = Column(Text, nullable=False, server_default="")
    strategy = Column(Text, nullable=False)  # keep | offset | external_range | renumber_internal
    params = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    basis = Column(JSONB, nullable=True)
    status = Column(Text, nullable=False, server_default="proposed")  # proposed | confirmed | rejected
    proposed_by_label = Column(Text, nullable=True)
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    decided_by_label = Column(Text, nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _now_col()
    __table_args__ = (
        UniqueConstraint("scenario_id", "object", "source_system_id", "group_value", name="uq_key_mapping_rules"),
        CheckConstraint("strategy IN ('keep', 'offset', 'external_range', 'renumber_internal')",
                        name="ck_key_mapping_rules_strategy"),
        CheckConstraint("status IN ('proposed', 'confirmed', 'rejected')", name="ck_key_mapping_rules_status"),
    )


class KeyMappingOverride(Base):
    """A per-record exception to a mapping rule (migration 212)."""
    __tablename__ = "key_mapping_overrides"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    scenario_id = Column(UUID(as_uuid=True), ForeignKey("key_merge_scenarios.id", ondelete="CASCADE"), nullable=False)
    object = Column(Text, nullable=False)
    source_system_id = Column(UUID(as_uuid=True), nullable=False)
    source_key = Column(Text, nullable=False)
    action = Column(Text, nullable=False)  # map_to_existing | new_number | keep | exclude
    target_key = Column(Text, nullable=True)
    origin = Column(Text, nullable=False, server_default="steward")  # forecast | steward | merge
    merge_event_id = Column(UUID(as_uuid=True), nullable=True)
    status = Column(Text, nullable=False, server_default="proposed")  # proposed | confirmed | rejected
    note = Column(Text, nullable=True)
    proposed_by = Column(Text, nullable=True)  # migration 214: the proposer's label, apart from who decided
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    decided_by_label = Column(Text, nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _now_col()
    __table_args__ = (
        UniqueConstraint("scenario_id", "object", "source_system_id", "source_key", name="uq_key_mapping_overrides"),
        CheckConstraint("action IN ('map_to_existing', 'new_number', 'keep', 'exclude')",
                        name="ck_key_mapping_overrides_action"),
        CheckConstraint("origin IN ('forecast', 'steward', 'merge')", name="ck_key_mapping_overrides_origin"),
        CheckConstraint("status IN ('proposed', 'confirmed', 'rejected')", name="ck_key_mapping_overrides_status"),
        Index("ix_key_mapping_overrides_merge", "tenant_id", "merge_event_id",
              postgresql_where=text("merge_event_id IS NOT NULL")),
    )


class DescriptionTemplate(Base):
    """A governed material description pattern (migration 213, api/services/normalisation.py)."""
    __tablename__ = "description_templates"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    name = Column(Text, nullable=False)
    material_type = Column(Text, nullable=False, server_default="")
    material_group = Column(Text, nullable=True)
    language = Column(Text, nullable=False, server_default="E")
    version = Column(Integer, nullable=False, server_default="1")
    body = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    state = Column(Text, nullable=False, server_default="draft")  # draft | in_review | active | retired
    note = Column(Text, nullable=True)
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_by_label = Column(Text, nullable=True)
    approved_by = Column(UUID(as_uuid=True), nullable=True)
    approved_by_label = Column(Text, nullable=True)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _now_col()
    updated_at = _now_col()
    __table_args__ = (
        CheckConstraint("state IN ('draft', 'in_review', 'active', 'retired')", name="ck_description_templates_state"),
        Index("uq_description_templates_version", "tenant_id", "material_type", text("COALESCE(material_group, '')"),
              "language", "version", unique=True),
        Index("uq_description_templates_active", "tenant_id", "material_type", text("COALESCE(material_group, '')"),
              "language", unique=True, postgresql_where=text("state = 'active'")),
    )


class NormalisationTerm(Base):
    """The word list: synonyms, abbreviations, nouns, unit words and stopwords (migration 213)."""
    __tablename__ = "normalisation_terms"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    kind = Column(Text, nullable=False)  # synonym | abbreviation | noun | unit | stopword
    language = Column(Text, nullable=False, server_default="E")
    material_type = Column(Text, nullable=False, server_default="")
    term = Column(Text, nullable=False)
    term_key = Column(Text, nullable=False)
    preferred = Column(Text, nullable=True)
    status = Column(Text, nullable=False, server_default="proposed")  # proposed | active | rejected | retired
    origin = Column(Text, nullable=False, server_default="steward")  # seed | steward | learned
    support = Column(Integer, nullable=False, server_default="0")
    against = Column(Integer, nullable=False, server_default="0")
    conflict = Column(Boolean, nullable=False, server_default=text("false"))
    evidence = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    impact_n = Column(Integer, nullable=True)
    impact_at = Column(DateTime(timezone=True), nullable=True)
    proposed_by = Column(UUID(as_uuid=True), nullable=True)
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    proposed_by_label = Column(Text, nullable=True)
    decided_by_label = Column(Text, nullable=True)
    decided_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _now_col()
    updated_at = _now_col()
    __table_args__ = (
        CheckConstraint("kind IN ('synonym', 'abbreviation', 'noun', 'unit', 'stopword')",
                        name="ck_normalisation_terms_kind"),
        CheckConstraint("status IN ('proposed', 'active', 'rejected', 'retired')", name="ck_normalisation_terms_status"),
        CheckConstraint("origin IN ('seed', 'steward', 'learned')", name="ck_normalisation_terms_origin"),
        Index("uq_normalisation_terms_live", "tenant_id", "kind", "language", "material_type", "term_key",
              text("COALESCE(preferred, '')"), unique=True, postgresql_where=text("status IN ('proposed', 'active')")),
        Index("ix_normalisation_terms_status", "tenant_id", "status", "kind"),
    )


class NormalisationRun(Base):
    """Conformance summary of one cleaning run per version and object type (migration 213)."""
    __tablename__ = "normalisation_runs"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    version_id = Column(UUID(as_uuid=True), nullable=False)
    object_type = Column(Text, nullable=False)
    summary = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    learn_seq = Column(BigInteger, nullable=True)
    created_at = _now_col()
    __table_args__ = (UniqueConstraint("tenant_id", "version_id", "object_type", name="uq_normalisation_runs_version"),)


# ---- Phase 2 wave 3: process evidence (migrations 215 to 220; docs/phase2/W3-process-spec.md section 4) ----

def _system_col():
    return Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=False)


def _run_col(pk=False, nullable=False):
    return Column(UUID(as_uuid=True), ForeignKey("process_evidence_runs.id", ondelete="CASCADE"),
                  nullable=nullable, primary_key=pk)


class ProcessEvidenceRun(Base):
    """One read of change documents, documents and open items per system (migration 215)."""
    __tablename__ = "process_evidence_runs"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    system_id = _system_col()
    version_id = Column(UUID(as_uuid=True), nullable=True)
    status = Column(Text, nullable=False, server_default="queued")  # queued | extracting | building | done | partial | failed
    changedoc_from = Column(Date, nullable=True)
    doc_from = Column(Date, nullable=True)
    evidence_date = Column(Date, nullable=True)
    values_mode = Column(Text, nullable=False, server_default="masked")  # masked | off
    coverage = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    stages = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    manifest_sha256 = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    requested_by = Column(UUID(as_uuid=True), nullable=True)
    requested_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    started_at = _now_col(nullable=True)
    finished_at = _now_col(nullable=True)
    __table_args__ = (
        UniqueConstraint("tenant_id", "version_id", name="uq_process_evidence_runs_version"),
        CheckConstraint("status IN ('queued', 'extracting', 'building', 'done', 'partial', 'failed')",
                        name="ck_process_evidence_runs_status"),
        CheckConstraint("values_mode IN ('masked', 'off')", name="ck_process_evidence_runs_values"),
        Index("ix_process_evidence_runs_system", "tenant_id", "system_id", text("finished_at DESC")),
    )


class FieldAction(Base):
    """L6: one transaction wrote one table field (migration 216). No user name is stored."""
    __tablename__ = "field_actions"
    tenant_id = _tenant_col()
    system_id = _system_col()
    evidence_run_id = _run_col(pk=True)
    objectclas = Column(Text, primary_key=True)
    tcode = Column(Text, primary_key=True, server_default="")
    table_name = Column(Text, primary_key=True)
    field = Column(Text, primary_key=True)
    action = Column(Text, primary_key=True)  # create | change | delete
    role_class = Column(Text, primary_key=True, server_default="")
    user_type = Column(Text, primary_key=True, server_default="")
    event_count = Column(BigInteger, nullable=False, server_default="0")
    object_count = Column(BigInteger, nullable=False, server_default="0")
    user_count = Column(Integer, nullable=False, server_default="0")
    first_at = Column(Date, nullable=True)
    last_at = Column(Date, nullable=True)
    l5_id = Column(Text, nullable=True)
    l4_id = Column(Text, nullable=True)
    in_dictionary = Column(Boolean, nullable=False, server_default=text("false"))
    __table_args__ = (
        CheckConstraint("action IN ('create', 'change', 'delete')", name="ck_field_actions_action"),
        Index("ix_field_actions_field", "tenant_id", "system_id", "table_name", "field"),
        Index("ix_field_actions_tcode", "tenant_id", "system_id", "tcode"),
        Index("ix_field_actions_l5", "tenant_id", "system_id", "l5_id"),
    )


class FieldUsage(Base):
    """Per extracted field: who writes it, who reads it, how full it is (migration 216)."""
    __tablename__ = "field_usage"
    tenant_id = _tenant_col()
    system_id = _system_col()
    evidence_run_id = _run_col(pk=True)
    module = Column(Text, nullable=False)
    table_name = Column(Text, primary_key=True)
    field = Column(Text, primary_key=True)
    write_events = Column(BigInteger, nullable=False, server_default="0")
    write_objects = Column(BigInteger, nullable=False, server_default="0")
    write_steps = Column(Integer, nullable=False, server_default="0")
    read_steps = Column(Integer, nullable=False, server_default="0")
    writers = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    readers = Column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    first_write_at = Column(Date, nullable=True)
    last_write_at = Column(Date, nullable=True)
    total_rows = Column(BigInteger, nullable=True)
    filled_rows = Column(BigInteger, nullable=True)
    distinct_values = Column(Integer, nullable=True)
    filled_recent = Column(BigInteger, nullable=True)
    recent_rows = Column(BigInteger, nullable=True)
    master_version_id = Column(UUID(as_uuid=True), nullable=True)
    rule_count = Column(Integer, nullable=False, server_default="0")
    state = Column(Text, nullable=False, server_default="unknown")
    __table_args__ = (
        CheckConstraint("state IN ('used', 'written_not_read', 'filled_never_changed', 'unused', 'unknown')",
                        name="ck_field_usage_state"),
        Index("ix_field_usage_module", "tenant_id", "system_id", "module", "state"),
    )


class FieldExclusionProposal(Base):
    """A field proposed for leaving out; a person decides (migration 216)."""
    __tablename__ = "field_exclusion_proposals"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    system_id = _system_col()
    module = Column(Text, nullable=False)
    table_name = Column(Text, nullable=False)
    field = Column(Text, nullable=False)
    reason = Column(Text, nullable=False)  # never_filled | never_changed_one_value | not_in_any_step
    evidence = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    evidence_run_id = Column(UUID(as_uuid=True), ForeignKey("process_evidence_runs.id", ondelete="SET NULL"),
                             nullable=True)
    fingerprint = Column(Text, nullable=False)
    status = Column(Text, nullable=False, server_default="pending")  # pending | approved | rejected | withdrawn
    owner_user_id = Column(UUID(as_uuid=True), nullable=True)
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    decided_by_label = Column(Text, nullable=True)
    decided_at = _now_col(nullable=True)
    decision_note = Column(Text, nullable=True)
    created_at = _now_col()
    updated_at = _now_col()
    __table_args__ = (
        UniqueConstraint("tenant_id", "system_id", "fingerprint", name="uq_field_exclusion_proposals_fp"),
        CheckConstraint("reason IN ('never_filled', 'never_changed_one_value', 'not_in_any_step')",
                        name="ck_field_exclusion_proposals_reason"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'withdrawn')",
                        name="ck_field_exclusion_proposals_status"),
        Index("ix_field_exclusion_proposals_status", "tenant_id", "system_id", "status"),
    )


class OpenDocumentTotal(Base):
    """Open documents per master key and kind, from the evidence snapshot (migration 217)."""
    __tablename__ = "open_document_totals"
    tenant_id = _tenant_col()
    system_id = _system_col()
    evidence_run_id = _run_col(pk=True)
    object = Column(Text, primary_key=True)
    kind = Column(Text, primary_key=True)
    object_id = Column(Text, primary_key=True)
    org_key = Column(Text, primary_key=True, server_default="")
    doc_count = Column(BigInteger, nullable=False, server_default="0")
    row_count = Column(BigInteger, nullable=False, server_default="0")
    by_currency = Column(JSONB, nullable=True)
    oldest_date = Column(Date, nullable=True)
    newest_date = Column(Date, nullable=True)
    next_due_date = Column(Date, nullable=True)
    flags = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    sample_docs = Column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    __table_args__ = (Index("ix_open_document_totals_object", "tenant_id", "system_id", "object", "object_id"),)


class BlastAssessment(Base):
    """What a fix batch, merge or write-back touches in open documents (migration 217)."""
    __tablename__ = "blast_assessments"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    system_id = Column(UUID(as_uuid=True), ForeignKey("sap_systems.id", ondelete="CASCADE"), nullable=True)
    subject_kind = Column(Text, nullable=False)
    subject_id = Column(Text, nullable=False)
    content_sha256 = Column(Text, nullable=False)
    evidence_run_id = Column(UUID(as_uuid=True), ForeignKey("process_evidence_runs.id", ondelete="SET NULL"),
                             nullable=True)
    evidence_date = Column(Date, nullable=True)
    records = Column(Integer, nullable=False, server_default="0")
    kinds = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    risks = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    level = Column(Text, nullable=False, server_default="none")  # none | info | second_approver | unknown
    gate = Column(Text, nullable=False, server_default="warn")
    computed_at = _now_col()
    computed_by = Column(UUID(as_uuid=True), nullable=True)
    __table_args__ = (
        UniqueConstraint("tenant_id", "subject_kind", "subject_id", "content_sha256", name="uq_blast_assessments_subject"),
        CheckConstraint("subject_kind IN ('fix_batch', 'merge', 'writeback_request', 'golden_writeback', 'dormant', "
                        "'record')", name="ck_blast_assessments_subject_kind"),
        CheckConstraint("level IN ('none', 'info', 'second_approver', 'unknown')", name="ck_blast_assessments_level"),
        Index("ix_blast_assessments_latest", "tenant_id", "subject_kind", "subject_id", text("computed_at DESC")),
    )


class MergeRequest(Base):
    """A risky merge waiting for a second person (migration 217)."""
    __tablename__ = "merge_requests"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    match_score_id = Column(UUID(as_uuid=True), nullable=False)
    domain = Column(Text, nullable=False)
    survivor_key = Column(Text, nullable=False)
    merged_key = Column(Text, nullable=False)
    overrides = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    reason = Column(Text, nullable=True)
    payload_sha256 = Column(Text, nullable=False)
    assessment_id = Column(UUID(as_uuid=True), ForeignKey("blast_assessments.id", ondelete="SET NULL"), nullable=True)
    status = Column(Text, nullable=False, server_default="pending")
    requested_by = Column(UUID(as_uuid=True), nullable=False)
    requested_by_label = Column(Text, nullable=True)
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    decided_by_label = Column(Text, nullable=True)
    decision_note = Column(Text, nullable=True)
    created_at = _now_col()
    decided_at = _now_col(nullable=True)
    expires_at = _now_col(nullable=True)
    __table_args__ = (
        CheckConstraint("status IN ('pending', 'approved', 'rejected', 'expired', 'merged', 'failed')",
                        name="ck_merge_requests_status"),
        Index("uq_merge_requests_pending", "tenant_id", "match_score_id", unique=True,
              postgresql_where=text("status = 'pending'")),
        Index("ix_merge_requests_status", "tenant_id", "status", text("created_at DESC")),
    )


class DormantCandidate(Base):
    """A record, extension or configuration value with no activity (migration 218)."""
    __tablename__ = "dormant_candidates"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    system_id = _system_col()
    evidence_run_id = _run_col()
    object = Column(Text, nullable=False)
    level = Column(Text, nullable=False)  # record | extension | config_value
    table_name = Column(Text, nullable=False)
    object_id = Column(Text, nullable=False)
    org_key = Column(Text, nullable=False, server_default="")
    created_on = Column(Date, nullable=True)
    last_activity_at = Column(Date, nullable=True)
    last_activity_kind = Column(Text, nullable=True)
    open_documents = Column(BigInteger, nullable=False, server_default="0")
    blockers = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    not_checked = Column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    flagged = Column(Boolean, nullable=False, server_default=text("false"))
    eligible = Column(Boolean, nullable=False, server_default=text("false"))
    status = Column(Text, nullable=False, server_default="candidate")  # candidate | proposed | approved | rejected | superseded
    fingerprint = Column(Text, nullable=False)
    owner_user_id = Column(UUID(as_uuid=True), nullable=True)
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    decided_by_label = Column(Text, nullable=True)
    decided_at = _now_col(nullable=True)
    decision_note = Column(Text, nullable=True)
    batch_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = _now_col()
    updated_at = _now_col()
    __table_args__ = (
        UniqueConstraint("tenant_id", "system_id", "fingerprint", name="uq_dormant_candidates_fp"),
        CheckConstraint("level IN ('record', 'extension', 'config_value')", name="ck_dormant_candidates_level"),
        CheckConstraint("status IN ('candidate', 'proposed', 'approved', 'rejected', 'superseded')",
                        name="ck_dormant_candidates_status"),
        Index("ix_dormant_candidates_list", "tenant_id", "system_id", "object", "level", "status", "eligible"),
    )


class ValueBehaviourProfile(Base):
    """How one value of a field behaves in documents (migration 219)."""
    __tablename__ = "value_behaviour_profiles"
    tenant_id = _tenant_col()
    system_id = _system_col()
    evidence_run_id = _run_col(pk=True)
    field = Column(Text, primary_key=True)
    value = Column(Text, primary_key=True)
    documents = Column(BigInteger, nullable=False, server_default="0")
    share = Column(Numeric(7, 6), nullable=False, server_default="0")
    partners = Column(BigInteger, nullable=False, server_default="0")
    first_at = Column(Date, nullable=True)
    last_at = Column(Date, nullable=True)
    features = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    __table_args__ = (Index("ix_value_behaviour_profiles_system", "tenant_id", "system_id", "field"),)


class FixAfterCreatePattern(Base):
    """A field users change in SAP soon after creating the record (migration 220)."""
    __tablename__ = "fix_after_create_patterns"
    tenant_id = _tenant_col()
    system_id = _system_col()
    evidence_run_id = _run_col(pk=True)
    objectclas = Column(Text, nullable=False)
    table_name = Column(Text, primary_key=True)
    field = Column(Text, primary_key=True)
    pattern = Column(Text, primary_key=True)  # blank_then_filled | value_corrected
    value_old = Column(Text, nullable=True)
    value_new = Column(Text, nullable=True)
    value_key = Column(Text, primary_key=True, server_default="")
    records = Column(BigInteger, nullable=False, server_default="0")
    created_in_window = Column(BigInteger, nullable=False, server_default="0")
    left_unfixed = Column(BigInteger, nullable=True)
    median_days = Column(Numeric, nullable=True)
    same_user_share = Column(Numeric, nullable=True)
    by_role = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    tcode_create = Column(Text, nullable=True)
    tcode_change = Column(Text, nullable=True)
    sample_keys = Column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    first_at = Column(Date, nullable=True)  # migration 221
    last_at = Column(Date, nullable=True)
    proposal_id = Column(UUID(as_uuid=True), ForeignKey("learned_rule_proposals.id", ondelete="SET NULL"),
                         nullable=True)
    __table_args__ = (
        CheckConstraint("pattern IN ('blank_then_filled', 'value_corrected')", name="ck_fix_after_create_patterns_pattern"),
        Index("ix_fix_after_create_patterns_field", "tenant_id", "system_id", "table_name", "field"),
    )


# ---------------------------------------------------------------------------
# Phase 2 wave 4: the programme (docs/phase2/W4-programme-spec.md). Migrations 222 to 225.
# ---------------------------------------------------------------------------


def _run_fk(pk=False):
    return Column(UUID(as_uuid=True), ForeignKey("migration_runs.id", ondelete="CASCADE"), nullable=False,
                  primary_key=pk)


def _wave_fk(pk=False):
    return Column(UUID(as_uuid=True), ForeignKey("migration_waves.id", ondelete="CASCADE"), nullable=False,
                  primary_key=pk)


def _zero():
    return Column(BigInteger, nullable=False, server_default="0")


class LoadShadowRun(Base):
    """One shadow load per migration run: where the Parquet of predictions is and what it holds (migration 222)."""
    __tablename__ = "load_shadow_runs"
    run_id = _run_fk(pk=True)
    tenant_id = _tenant_col()
    target_system_id = Column(UUID(as_uuid=True), nullable=True)
    config_basis = Column(Text, nullable=False)  # live | baseline
    catalogue_sha256 = Column(Text, nullable=False)
    object_key = Column(Text, nullable=False)
    sha256 = Column(Text, nullable=False)
    records = _zero()
    predicted_fail = _zero()
    predicted_provisional = _zero()
    not_evaluated = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    created_at = _now_col()
    __table_args__ = (CheckConstraint("config_basis IN ('live', 'baseline')", name="ck_load_shadow_runs_basis"),)


class LoadShadowGroup(Base):
    """The grouped view the screen reads: one row per run, module, predictor, target field and org unit."""
    __tablename__ = "load_shadow_groups"
    run_id = _run_fk(pk=True)
    tenant_id = _tenant_col()
    module = Column(Text, primary_key=True)
    predictor = Column(Text, primary_key=True)
    target_table = Column(Text, primary_key=True)
    target_field = Column(Text, primary_key=True)
    org_unit = Column(Text, primary_key=True)
    severity = Column(Text, primary_key=True)
    basis = Column(Text, nullable=False)
    provisional = Column(Boolean, nullable=False, server_default=text("false"))
    records = _zero()
    msg_class = Column(Text, nullable=True)
    msg_no = Column(Text, nullable=True)
    msg_support = Column(Numeric, nullable=True)
    samples = Column(ARRAY(Text), nullable=False, server_default=text("'{}'"))
    __table_args__ = (Index("ix_load_shadow_groups_run", "tenant_id", "run_id", text("records DESC")),)


class LoadLog(Base):
    """An actual load log of a run: uploaded, from the staging load, or the reconciliation's missing records."""
    __tablename__ = "load_logs"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    run_id = _run_fk()
    export_id = Column(UUID(as_uuid=True), nullable=True)
    wave_id = Column(UUID(as_uuid=True), nullable=True)
    stage = Column(Text, nullable=True)  # stamped by trigger from the wave (migration 223)
    source = Column(Text, nullable=False)  # upload | staging_load | reconciliation
    filename = Column(Text, nullable=True)
    column_map = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    header_key = Column(Text, nullable=True)  # the sorted header names, to remember the column map
    target_table = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    lines = _zero()
    records = _zero()
    failed_records = _zero()
    unresolved_keys = _zero()
    object_key = Column(Text, nullable=True)
    sha256 = Column(Text, nullable=True)
    status = Column(Text, nullable=False, server_default="queued")  # queued | parsed | compared | failed
    error_detail = Column(Text, nullable=True)
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    __table_args__ = (
        CheckConstraint("source IN ('upload', 'staging_load', 'reconciliation')", name="ck_load_logs_source"),
        CheckConstraint("status IN ('queued', 'parsed', 'compared', 'failed')", name="ck_load_logs_status"),
        Index("ix_load_logs_run", "tenant_id", "run_id", text("created_at DESC")),
    )


class LoadShadowMatch(Base):
    """One comparison of predictions with what the target did (migration 222)."""
    __tablename__ = "load_shadow_matches"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    run_id = _run_fk()
    export_id = Column(UUID(as_uuid=True), nullable=True)
    stage = Column(Text, nullable=True)
    log_ids = Column(ARRAY(UUID(as_uuid=True)), nullable=False, server_default=text("'{}'"))
    reconciliation_id = Column(UUID(as_uuid=True), nullable=True)
    successes = Column(Text, nullable=False, server_default="measured")  # measured | inferred
    scope_records = _zero()
    tp = _zero()
    fp = _zero()
    fn = _zero()
    tn = _zero()
    match_rate = Column(Numeric, nullable=True)
    precision = Column(Numeric, nullable=True)
    recall = Column(Numeric, nullable=True)
    by_predictor = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    by_message = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    unpredicted = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    unresolved_keys = _zero()
    held_back_predicted = _zero()
    learned = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at = _now_col()
    __table_args__ = (
        CheckConstraint("successes IN ('measured', 'inferred')", name="ck_load_shadow_matches_successes"),
        Index("ix_load_shadow_matches_run", "tenant_id", "run_id", text("created_at DESC")),
    )


class LoadMessageMap(Base):
    """Learned: which SAP message a predictor's confirmed failures carried. Unique on a NULLS NOT DISTINCT key
    (migration 222), so no primary key; the model keys on the columns that are never NULL."""
    __tablename__ = "load_message_map"
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    target_system_id = Column(UUID(as_uuid=True), nullable=True)
    predictor = Column(Text, primary_key=True)
    target_table = Column(Text, primary_key=True)
    target_field = Column(Text, primary_key=True)
    msg_class = Column(Text, primary_key=True)
    msg_no = Column(Text, primary_key=True)
    msg_text = Column(Text, nullable=True)
    support = _zero()
    of = _zero()
    last_match_id = Column(UUID(as_uuid=True), nullable=True)
    updated_at = _now_col()


class LoadLearnedRule(Base):
    """Learned: a value in a target field the target rejected. value_shown is NULL for a personal field."""
    __tablename__ = "load_learned_rules"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    target_system_id = Column(UUID(as_uuid=True), nullable=True)
    target_table = Column(Text, nullable=False)
    target_field = Column(Text, nullable=False)
    value_digest = Column(LargeBinary, nullable=False)
    value_shown = Column(Text, nullable=True)
    msg_class = Column(Text, nullable=False, server_default="")
    msg_no = Column(Text, nullable=False, server_default="")
    msg_text = Column(Text, nullable=True)
    support = _zero()
    contradicted = _zero()
    status = Column(Text, nullable=False, server_default="active")  # active | withdrawn | dismissed
    first_match_id = Column(UUID(as_uuid=True), nullable=True)
    last_match_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = _now_col()
    updated_at = _now_col()
    __table_args__ = (
        CheckConstraint("status IN ('active', 'withdrawn', 'dismissed')", name="ck_load_learned_rules_status"),
        Index("ix_load_learned_rules_active", "tenant_id", "target_system_id", "status"),
    )


class LoadPredictorStat(Base):
    """Running precision of a predictor against a target: confirmed / predicted."""
    __tablename__ = "load_predictor_stats"
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    target_system_id = Column(UUID(as_uuid=True), nullable=True)
    predictor = Column(Text, primary_key=True)
    predicted = _zero()
    confirmed = _zero()
    matches = Column(Integer, nullable=False, server_default="0")
    updated_at = _now_col()


class WaveStagePlan(Base):
    """Planned start, end, posting date and parallel load cap of one stage of a wave (migration 223)."""
    __tablename__ = "wave_stage_plan"
    tenant_id = _tenant_col()
    wave_id = _wave_fk(pk=True)
    stage = Column(Text, primary_key=True)  # mock1 | mock2 | dress | cutover
    planned_start = Column(DateTime(timezone=True), nullable=True)
    planned_end = Column(DateTime(timezone=True), nullable=True)
    posting_date = Column(Date, nullable=True)
    parallel_loads = Column(Integer, nullable=False, server_default="0")  # 0: no limit
    note = Column(Text, nullable=True)
    updated_by = Column(UUID(as_uuid=True), nullable=True)
    updated_at = _now_col()
    __table_args__ = (
        CheckConstraint("stage IN ('mock1', 'mock2', 'dress', 'cutover')", name="ck_wave_stage_plan_stage"),
        CheckConstraint("planned_end IS NULL OR planned_start IS NULL OR planned_end > planned_start",
                        name="ck_wave_stage_plan_window"),
        CheckConstraint("parallel_loads >= 0", name="ck_wave_stage_plan_parallel"),
    )


class WaveStageEvent(Base):
    """One row per stage change of a wave, written by trigger (migration 223)."""
    __tablename__ = "wave_stage_events"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    wave_id = _wave_fk()
    from_stage = Column(Text, nullable=True)
    to_stage = Column(Text, nullable=False)
    changed_by = Column(UUID(as_uuid=True), nullable=True)
    changed_at = _now_col()
    __table_args__ = (Index("ix_wave_stage_events_wave", "tenant_id", "wave_id", "changed_at"),)


class ReadinessSnapshot(Base):
    """A wave's readiness on one day, by object, organisational unit or process (migration 223). Unique on a
    NULLS NOT DISTINCT key, so the model keys on the columns that are never NULL."""
    __tablename__ = "readiness_snapshots"
    tenant_id = _tenant_col()
    wave_id = _wave_fk(pk=True)
    taken_on = Column(Date, primary_key=True)
    dimension = Column(Text, primary_key=True)  # object | org_unit | process
    ref = Column(Text, primary_key=True)
    module = Column(Text, nullable=True)
    records = _zero()
    ready = _zero()
    open_rule = _zero()
    open_decision = _zero()
    open_load = _zero()
    score = Column(Numeric, nullable=True)
    run_id = Column(UUID(as_uuid=True), nullable=True)
    migration_run_id = Column(UUID(as_uuid=True), nullable=True)
    __table_args__ = (
        CheckConstraint("dimension IN ('object', 'org_unit', 'process')", name="ck_readiness_snapshots_dimension"),
        Index("ix_readiness_snapshots_wave", "tenant_id", "wave_id", text("taken_on DESC")),
    )


class ReadinessForecast(Base):
    """A wave object's exit date forecast of one day (migration 223)."""
    __tablename__ = "readiness_forecasts"
    tenant_id = _tenant_col()
    wave_id = _wave_fk(pk=True)
    taken_on = Column(Date, primary_key=True)
    module = Column(Text, primary_key=True)
    status = Column(Text, nullable=False)
    exit_p50 = Column(Date, nullable=True)
    exit_early = Column(Date, nullable=True)
    exit_late = Column(Date, nullable=True)
    deadline = Column(Date, nullable=True)
    deadline_stage = Column(Text, nullable=True)
    required_per_week = Column(Numeric, nullable=True)
    by_class = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    confidence = Column(Text, nullable=False, server_default="none")
    reasons = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    __table_args__ = (
        CheckConstraint("status IN ('ready', 'on_track', 'at_risk', 'will_miss', 'not_converging', 'no_history', "
                        "'no_deadline')", name="ck_readiness_forecasts_status"),
    )


class CutoverStep(Base):
    """A step of a wave's cutover runbook (migration 224)."""
    __tablename__ = "cutover_steps"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    wave_id = _wave_fk()
    seq = Column(Integer, nullable=False)
    name = Column(Text, nullable=False)
    kind = Column(Text, nullable=False)
    module = Column(Text, nullable=True)
    owner_label = Column(Text, nullable=True)
    depends_on = Column(ARRAY(UUID(as_uuid=True)), nullable=False, server_default=text("'{}'"))
    auto = Column(Boolean, nullable=False, server_default=text("false"))
    fixed_minutes = Column(Numeric, nullable=True)
    scales_with = Column(Text, nullable=False, server_default="none")  # none | records
    in_window = Column(Boolean, nullable=False, server_default=text("true"))
    removed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = _now_col()
    updated_at = _now_col()
    __table_args__ = (
        CheckConstraint("kind IN ('extract', 'check', 'fix', 'analyse', 'export', 'load', 'reconcile', 'manual')",
                        name="ck_cutover_steps_kind"),
        CheckConstraint("scales_with IN ('none', 'records')", name="ck_cutover_steps_scales"),
        CheckConstraint("fixed_minutes IS NULL OR fixed_minutes >= 0", name="ck_cutover_steps_minutes"),
        UniqueConstraint("wave_id", "name", name="uq_cutover_steps_name"),
        Index("ix_cutover_steps_wave", "tenant_id", "wave_id", "seq"),
    )


class CutoverStepRun(Base):
    """The timing of one step in one stage and rehearsal (migration 224)."""
    __tablename__ = "cutover_step_runs"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    wave_id = _wave_fk()
    step_id = Column(UUID(as_uuid=True), ForeignKey("cutover_steps.id", ondelete="CASCADE"), nullable=False)
    stage = Column(Text, nullable=False)
    source = Column(Text, nullable=False)  # auto | manual | log
    ref_kind = Column(Text, nullable=True)
    ref_id = Column(Text, nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    records = Column(BigInteger, nullable=True)
    ok = Column(Boolean, nullable=True)
    note = Column(Text, nullable=True)
    entered_by = Column(UUID(as_uuid=True), nullable=True)
    created_at = _now_col()
    __table_args__ = (
        CheckConstraint("stage IN ('mock1', 'mock2', 'dress', 'cutover')", name="ck_cutover_step_runs_stage"),
        CheckConstraint("source IN ('auto', 'manual', 'log')", name="ck_cutover_step_runs_source"),
        CheckConstraint("finished_at IS NULL OR finished_at >= started_at", name="ck_cutover_step_runs_times"),
        Index("ix_cutover_step_runs_step", "tenant_id", "step_id", text("started_at DESC")),
    )


class CutoverSimulation(Base):
    """A stored simulation of a wave's cutover against its window (migration 224)."""
    __tablename__ = "cutover_simulations"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    wave_id = _wave_fk()
    basis_stage = Column(Text, nullable=True)
    window_seconds = Column(BigInteger, nullable=True)
    duration_p50 = Column(BigInteger, nullable=True)
    duration_low = Column(BigInteger, nullable=True)
    duration_high = Column(BigInteger, nullable=True)
    verdict = Column(Text, nullable=False)
    critical_path = Column(ARRAY(UUID(as_uuid=True)), nullable=False, server_default=text("'{}'"))
    steps = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    volume = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    overrides = Column(JSONB, nullable=True)
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_at = _now_col()
    __table_args__ = (
        CheckConstraint("verdict IN ('fits', 'tight', 'over', 'no_window', 'incomplete')",
                        name="ck_cutover_simulations_verdict"),
        Index("ix_cutover_simulations_wave", "tenant_id", "wave_id", text("created_at DESC")),
    )


class SigningKey(Base):
    """A tenant's Ed25519 signing key; the seed is encrypted with the key-encryption key (migration 225)."""
    __tablename__ = "signing_keys"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    purpose = Column(Text, nullable=False, server_default="evidence")
    algorithm = Column(Text, nullable=False, server_default="ed25519")
    public_key = Column(LargeBinary, nullable=False)  # 32 raw bytes
    fingerprint = Column(Text, nullable=False)  # SHA-256 hex of the raw public key
    private_key_enc = Column(LargeBinary, nullable=False)
    created_at = _now_col()
    created_by_label = Column(Text, nullable=True)
    retired_at = Column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        CheckConstraint("purpose IN ('evidence')", name="ck_signing_keys_purpose"),
        CheckConstraint("algorithm IN ('ed25519')", name="ck_signing_keys_algorithm"),
    )


class EvidencePack(Base):
    """A signed evidence pack of one load; write-once (migration 225). No foreign key to a run or export."""
    __tablename__ = "evidence_packs"
    id = Column(UUID(as_uuid=True), primary_key=True)
    tenant_id = _tenant_col()
    edition = Column(Text, nullable=False)  # handover | landed
    run_id = Column(UUID(as_uuid=True), nullable=False)
    export_id = Column(UUID(as_uuid=True), nullable=False)
    wave_id = Column(UUID(as_uuid=True), nullable=True)
    stage = Column(Text, nullable=True)
    reconciliation_id = Column(UUID(as_uuid=True), nullable=True)
    supersedes = Column(UUID(as_uuid=True), nullable=True)
    manifest = Column(JSONB, nullable=False)
    manifest_sha256 = Column(Text, nullable=False)
    signature = Column(LargeBinary, nullable=False)  # 64 bytes
    key_id = Column(UUID(as_uuid=True), nullable=False)
    key_fingerprint = Column(Text, nullable=False)
    ledger_through_seq = Column(BigInteger, nullable=True)
    ledger_through_hash = Column(Text, nullable=True)
    audit_seq = Column(BigInteger, nullable=True)
    attachments = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    totals_agree = Column(Boolean, nullable=True)
    built_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    __table_args__ = (
        CheckConstraint("edition IN ('handover', 'landed')", name="ck_evidence_packs_edition"),
        Index("ix_evidence_packs_wave", "tenant_id", "wave_id", text("created_at DESC")),
    )


class EvidenceVerification(Base):
    """One check of a pack, by the nightly task or the verify endpoint (migration 225)."""
    __tablename__ = "evidence_verifications"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    pack_id = Column(UUID(as_uuid=True), nullable=False)
    ok = Column(Boolean, nullable=False)
    detail = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    checked_at = _now_col()
    __table_args__ = (Index("ix_evidence_verifications_pack", "tenant_id", "pack_id", text("checked_at DESC")),)


# --- Phase 2 wave 5 (docs/phase2/W5-scale-aletheia-spec.md; migrations 226 to 230, forced RLS on every table) ------

def _ck_in(col: str, values: tuple[str, ...], name: str, nullable: bool = False) -> CheckConstraint:
    lst = ", ".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{col} IN ({lst})" if not nullable else f"{col} IS NULL OR {col} IN ({lst})", name=name)


class RuleGateReview(Base):
    """A steward's sample review of one induced rule (migration 226, api/services/rule_gate.py)."""
    __tablename__ = "rule_gate_reviews"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    source = Column(Text, nullable=False)
    source_ref = Column(Text, nullable=False)
    module = Column(Text, nullable=False)
    rule_id = Column(Text, nullable=True)
    rule_hash = Column(Text, nullable=False)
    rule_body = Column(JSONB, nullable=False)
    version_id = Column(UUID(as_uuid=True), nullable=True)  # no foreign key: a purged version leaves the review
    manifest_sha256 = Column(Text, nullable=True)
    population = Column(BigInteger, nullable=True)
    hits = Column(BigInteger, nullable=True)
    sample_size = Column(Integer, nullable=False, server_default="0")
    sample_seed = Column(Text, nullable=True)
    census = Column(Boolean, nullable=False, server_default=text("false"))
    strata = Column(JSONB, nullable=True)
    status = Column(Text, nullable=False, server_default="sampling")
    correct = Column(Integer, nullable=False, server_default="0")
    wrong = Column(Integer, nullable=False, server_default="0")
    unsure = Column(Integer, nullable=False, server_default="0")
    precision = Column(Numeric, nullable=True)
    precision_low = Column(Numeric, nullable=True)
    thresholds = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    reason = Column(Text, nullable=True)
    intent_id = Column(UUID(as_uuid=True), nullable=True)
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_by_label = Column(Text, nullable=False, server_default="system")
    closed_by = Column(UUID(as_uuid=True), nullable=True)
    closed_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    closed_at = _now_col(nullable=True)
    __table_args__ = (
        _ck_in("source", ("learned", "promotion", "authored", "lifecycle", "pack", "extractor"),
               "ck_rule_gate_reviews_source"),
        _ck_in("status", ("sampling", "open", "passed", "provisional", "failed", "revoked", "grandfathered", "error"),
               "ck_rule_gate_reviews_status"),
        UniqueConstraint("tenant_id", "source", "source_ref", "rule_hash", name="uq_rule_gate_reviews_candidate"),
        Index("ix_rule_gate_reviews_status", "tenant_id", "status", "module"),
    )


class RuleGateSample(Base):
    """One record of a sample and the steward's verdict (migration 226). Erased with the subject."""
    __tablename__ = "rule_gate_samples"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    review_id = Column(UUID(as_uuid=True), ForeignKey("rule_gate_reviews.id", ondelete="CASCADE"), nullable=False)
    ordinal = Column(Integer, nullable=False)
    grain = Column(Text, nullable=True)
    record_key = Column(Text, nullable=True)
    key_hash = Column(LargeBinary, nullable=False)  # ledger_key_hash(tenant, scope, record_key)
    field_values = Column(JSONB, nullable=True)  # the rule's columns, masked
    origin = Column(Text, nullable=False, server_default="sample")
    verdict = Column(Text, nullable=True)
    note = Column(Text, nullable=True)
    verdict_by = Column(UUID(as_uuid=True), nullable=True)
    verdict_by_label = Column(Text, nullable=True)
    verdict_at = _now_col(nullable=True)
    __table_args__ = (
        _ck_in("origin", ("sample", "intent_test", "top_up"), "ck_rule_gate_samples_origin"),
        _ck_in("verdict", ("correct", "wrong", "unsure"), "ck_rule_gate_samples_verdict", nullable=True),
        UniqueConstraint("review_id", "key_hash", name="uq_rule_gate_samples_key"),
    )


class RuleIntentCheck(Base):
    """The reading in words of a plain-language rule and the approval of its tests (migration 227)."""
    __tablename__ = "rule_intent_checks"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    draft_id = Column(UUID(as_uuid=True), nullable=False)  # the ai_proposed_rules row; no foreign key
    module = Column(Text, nullable=False)
    description = Column(Text, nullable=True)
    paraphrase = Column(Text, nullable=True)
    paraphrase_complete = Column(Boolean, nullable=True)
    rule_body = Column(JSONB, nullable=True)
    rule_hash = Column(Text, nullable=False)
    version_id = Column(UUID(as_uuid=True), nullable=True)
    status = Column(Text, nullable=False, server_default="building")
    gate_review_id = Column(UUID(as_uuid=True), nullable=True)
    created_by = Column(UUID(as_uuid=True), nullable=True)
    created_by_label = Column(Text, nullable=True)
    approved_by = Column(UUID(as_uuid=True), nullable=True)
    approved_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    approved_at = _now_col(nullable=True)
    __table_args__ = (
        _ck_in("status", ("building", "open", "approved", "mismatch", "stale", "error"),
               "ck_rule_intent_checks_status"),
        UniqueConstraint("tenant_id", "draft_id", "rule_hash", name="uq_rule_intent_checks_draft"),
    )


class RuleTest(Base):
    """One test record of an intent check; stays with a published rule as its regression set (migration 227)."""
    __tablename__ = "rule_tests"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    intent_id = Column(UUID(as_uuid=True), ForeignKey("rule_intent_checks.id", ondelete="CASCADE"), nullable=False)
    rule_id = Column(Text, nullable=True)
    ordinal = Column(Integer, nullable=False, server_default="0")
    kind = Column(Text, nullable=False)
    grain = Column(Text, nullable=True)
    record_key = Column(Text, nullable=True)
    key_hash = Column(LargeBinary, nullable=False)
    field_values = Column(JSONB, nullable=True)
    input_hash = Column(LargeBinary, nullable=True)
    change_note = Column(Text, nullable=True)
    actual = Column(Text, nullable=True)
    expected = Column(Text, nullable=True)
    answered_by = Column(UUID(as_uuid=True), nullable=True)
    answered_by_label = Column(Text, nullable=True)
    answered_at = _now_col(nullable=True)
    __table_args__ = (
        _ck_in("kind", ("real_fail", "real_pass", "out_of_scope", "derived_fail"), "ck_rule_tests_kind"),
        _ck_in("expected", ("fail", "pass", "out_of_scope"), "ck_rule_tests_expected", nullable=True),
        UniqueConstraint("intent_id", "kind", "key_hash", name="uq_rule_tests_key"),
    )


class AttrExtractionRun(Base):
    """One extraction of attributes from text; its proposals are a Parquet artefact (migration 228)."""
    __tablename__ = "attr_extraction_runs"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    version_id = Column(UUID(as_uuid=True), nullable=False)
    module = Column(Text, nullable=False)
    status = Column(Text, nullable=False, server_default="queued")
    model_kind = Column(Text, nullable=True)
    model_name = Column(Text, nullable=True)
    counts = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    object_key = Column(Text, nullable=True)
    sha256 = Column(Text, nullable=True)
    error = Column(Text, nullable=True)
    requested_by = Column(UUID(as_uuid=True), nullable=True)
    requested_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    finished_at = _now_col(nullable=True)
    __table_args__ = (_ck_in("status", ("queued", "running", "done", "failed"), "ck_attr_extraction_runs_status"),
                      Index("uq_attr_extraction_runs_active", "tenant_id", "version_id", "module", unique=True,
                            postgresql_where=text("status IN ('queued','running')")))


class AttrExtraction(Base):
    """A proposed value a person must see or has decided (migration 228). Erased with the subject."""
    __tablename__ = "attr_extractions"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    run_id = Column(UUID(as_uuid=True), ForeignKey("attr_extraction_runs.id", ondelete="CASCADE"), nullable=False)
    module = Column(Text, nullable=False)
    object_key = Column(Text, nullable=True)
    key_hash = Column(LargeBinary, nullable=False)
    target_kind = Column(Text, nullable=False)
    target = Column(Text, nullable=False)
    target_name = Column(Text, nullable=True)
    value = Column(Text, nullable=True)
    unit = Column(Text, nullable=True)
    source = Column(Text, nullable=True)
    language = Column(Text, nullable=True)
    span_start = Column(Integer, nullable=True)
    span_end = Column(Integer, nullable=True)
    span_text = Column(Text, nullable=True)
    context_text = Column(Text, nullable=True)
    method = Column(Text, nullable=False)
    confidence = Column(Numeric, nullable=True)
    outcome = Column(Text, nullable=False)
    existing_value = Column(Text, nullable=True)
    status = Column(Text, nullable=False, server_default="open")
    corrected_value = Column(Text, nullable=True)
    decided_by = Column(UUID(as_uuid=True), nullable=True)
    decided_by_label = Column(Text, nullable=True)
    decided_at = _now_col(nullable=True)
    item_id = Column(UUID(as_uuid=True), nullable=True)
    created_at = _now_col()
    __table_args__ = (
        _ck_in("target_kind", ("characteristic", "field"), "ck_attr_extractions_target_kind"),
        _ck_in("outcome", ("review", "conflict", "ambiguous", "unit_unknown", "sample"), "ck_attr_extractions_outcome"),
        _ck_in("status", ("open", "accepted", "corrected", "rejected", "superseded"), "ck_attr_extractions_status"),
        Index("ix_attr_extractions_queue", "tenant_id", "module", "status", "target"),
    )


class AttrLexicon(Base):
    """Token to value pairs mined from classified materials, or added by a steward's correction (migration 228)."""
    __tablename__ = "attr_lexicon"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    module = Column(Text, nullable=False)
    target = Column(Text, nullable=False)
    token = Column(Text, nullable=False)
    value = Column(Text, nullable=False)
    support = Column(BigInteger, nullable=False, server_default="0")
    confidence = Column(Numeric, nullable=False)
    source = Column(Text, nullable=False, server_default="mined")
    enabled = Column(Boolean, nullable=False, server_default=text("true"))
    created_at = _now_col()
    updated_at = _now_col()
    __table_args__ = (_ck_in("source", ("mined", "steward"), "ck_attr_lexicon_source"),
                      UniqueConstraint("tenant_id", "module", "target", "token", name="uq_attr_lexicon_token"))


class AttrSource(Base):
    """An uploaded text file registered as a source for an object (migration 228)."""
    __tablename__ = "attr_sources"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    module = Column(Text, nullable=False)
    kind = Column(Text, nullable=False, server_default="upload")
    file_id = Column(UUID(as_uuid=True), nullable=False)
    label = Column(Text, nullable=True)
    created_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    __table_args__ = (_ck_in("kind", ("upload",), "ck_attr_sources_kind"),)


class ContractRecordRun(Base):
    """What one delta extraction did to one record contract (migration 229, api/services/record_contracts.py)."""
    __tablename__ = "contract_record_runs"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    contract_id = Column(UUID(as_uuid=True), ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False)
    contract_version = Column(Integer, nullable=False, server_default="1")
    version_id = Column(UUID(as_uuid=True), nullable=False)
    baseline_version_id = Column(UUID(as_uuid=True), nullable=True)
    status = Column(Text, nullable=False, server_default="done")
    changed_records = Column(BigInteger, nullable=False, server_default="0")
    judged = Column(BigInteger, nullable=False, server_default="0")
    violations = Column(BigInteger, nullable=False, server_default="0")
    stored = Column(BigInteger, nullable=False, server_default="0")
    new_violations = Column(BigInteger, nullable=False, server_default="0")
    resolved = Column(BigInteger, nullable=False, server_default="0")
    by_clause = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    stream = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    schema_changes = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    tables_not_compared = Column(ARRAY(Text), nullable=False, server_default="{}")
    breached = Column(Boolean, nullable=False, server_default=text("false"))
    duration_s = Column(Float, nullable=True)
    reason = Column(Text, nullable=True)
    created_at = _now_col()
    __table_args__ = (_ck_in("status", ("done", "skipped", "failed"), "ck_contract_record_runs_status"),
                      UniqueConstraint("tenant_id", "contract_id", "version_id", name="uq_contract_record_runs"))


class ContractRecordViolation(Base):
    """A changed record that breaks a clause of a record contract (migration 229)."""
    __tablename__ = "contract_record_violations"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    contract_id = Column(UUID(as_uuid=True), ForeignKey("contracts.id", ondelete="CASCADE"), nullable=False)
    clause_id = Column(Text, nullable=False)
    module = Column(Text, nullable=False)
    table_name = Column(Text, nullable=False)
    record_key = Column(Text, nullable=True)
    key_hash = Column(LargeBinary, nullable=False)
    op = Column(Text, nullable=True)
    field = Column(Text, nullable=True)
    field_values = Column(JSONB, nullable=True)
    changed_by = Column(Text, nullable=True)
    changed_tcode = Column(Text, nullable=True)
    changed_at = _now_col(nullable=True)
    status = Column(Text, nullable=False, server_default="open")
    first_version = Column(UUID(as_uuid=True), nullable=True)
    last_version = Column(UUID(as_uuid=True), nullable=True)
    resolved_version = Column(UUID(as_uuid=True), nullable=True)
    resolution = Column(Text, nullable=True)
    waived_by_label = Column(Text, nullable=True)
    waive_note = Column(Text, nullable=True)
    created_at = _now_col()
    updated_at = _now_col()
    __table_args__ = (
        _ck_in("status", ("open", "resolved", "waived"), "ck_contract_record_violations_status"),
        UniqueConstraint("tenant_id", "contract_id", "clause_id", "key_hash", name="uq_contract_record_violations"),
        Index("ix_contract_record_violations_status", "tenant_id", "contract_id", "status", "clause_id"),
    )


class RuleLayer(Base):
    """A region (a tenant-named set of countries) or one country (migration 230, checks/layers.py)."""
    __tablename__ = "rule_layers"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    kind = Column(Text, nullable=False)
    code = Column(Text, nullable=False)
    name = Column(Text, nullable=False)
    countries = Column(ARRAY(Text), nullable=False, server_default="{}")
    created_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    updated_at = _now_col()
    __table_args__ = (_ck_in("kind", ("region", "country"), "ck_rule_layers_kind"),
                      UniqueConstraint("tenant_id", "kind", "code", name="uq_rule_layers_code"))


class RuleLayerEntry(Base):
    """One rule's override in one layer; the global layer is the tenant's own state and is not stored here."""
    __tablename__ = "rule_layer_entries"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    layer_id = Column(UUID(as_uuid=True), ForeignKey("rule_layers.id", ondelete="CASCADE"), nullable=False)
    rule_id = Column(Text, nullable=False)
    action = Column(Text, nullable=False)
    severity = Column(Text, nullable=True)
    body = Column(JSONB, nullable=True)
    note = Column(Text, nullable=True)
    origin_pack = Column(Text, nullable=True)
    origin_version = Column(Text, nullable=True)
    origin_hash = Column(Text, nullable=True)
    updated_by = Column(UUID(as_uuid=True), nullable=True)
    updated_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    updated_at = _now_col()
    __table_args__ = (_ck_in("action", ("disable", "severity", "body"), "ck_rule_layer_entries_action"),
                      UniqueConstraint("tenant_id", "layer_id", "rule_id", name="uq_rule_layer_entries"),
                      Index("ix_rule_layer_entries_rule", "tenant_id", "rule_id"))


class RulePackExport(Base):
    """History of an exported pack; the file is in the reports bucket (migration 230)."""
    __tablename__ = "rule_pack_exports"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    pack_id = Column(Text, nullable=False)
    pack_version = Column(Text, nullable=False)
    name = Column(Text, nullable=True)
    layers = Column(ARRAY(Text), nullable=False, server_default="{}")
    counts = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    guard = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    sha256 = Column(Text, nullable=False)
    key_id = Column(Text, nullable=True)
    object_key = Column(Text, nullable=True)
    created_by_label = Column(Text, nullable=True)
    created_at = _now_col()


class RulePackImport(Base):
    """History of an imported pack, with who signed it and what it did (migration 230)."""
    __tablename__ = "rule_pack_imports"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    pack_id = Column(Text, nullable=False)
    pack_version = Column(Text, nullable=False)
    name = Column(Text, nullable=True)
    sha256 = Column(Text, nullable=False)
    signer = Column(Text, nullable=False, server_default="none")
    key_id = Column(Text, nullable=True)
    verified = Column(Boolean, nullable=False, server_default=text("false"))
    diff = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    applied = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    imported_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    __table_args__ = (_ck_in("signer", ("vendor", "tenant", "none"), "ck_rule_pack_imports_signer"),
                      UniqueConstraint("tenant_id", "pack_id", "pack_version", "sha256", name="uq_rule_pack_imports"))


class PackSigningKey(Base):
    """A tenant's Ed25519 key for rule packs, private half encrypted with api/utils/crypto (migration 230)."""
    __tablename__ = "pack_signing_keys"
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    key_id = Column(Text, nullable=False)
    public_key = Column(Text, nullable=False)  # base64 of the raw 32 bytes
    private_key_enc = Column(Text, nullable=False)
    created_at = _now_col()


class PackTrustedKey(Base):
    """A pack signer this tenant trusts, added by an administrator (migration 230)."""
    __tablename__ = "pack_trusted_keys"
    id = _uuid_pk()
    tenant_id = _tenant_col()
    key_id = Column(Text, nullable=False)
    public_key = Column(Text, nullable=False)
    label = Column(Text, nullable=False)
    added_by_label = Column(Text, nullable=True)
    created_at = _now_col()
    __table_args__ = (UniqueConstraint("tenant_id", "key_id", name="uq_pack_trusted_keys"),)
