"""NXT Meridian Academy: course catalogue (global), enrolments, progress, attempts and certificates (tenant, RLS)

Revision ID: 195
Revises: 194
Create Date: 2026-12-08

Five global catalogue tables (no tenant, no RLS; written only by the content sync, read by every tenant) and five
tenant tables under row-level security. Adds nothing to users or preferences. The manage_training permission lives
in api/services/rbac.py, not in the database. Spec: design-academy/ACADEMY-SPEC.md sections 2 to 5.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "195"
down_revision: str | None = "194"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_GLOBAL = ("academy_courses", "academy_course_versions", "academy_modules", "academy_questions", "academy_path_courses")
_TENANT = ('academy_assignments', 'academy_enrollments', 'academy_module_progress', 'academy_attempts', 'academy_certificates')

_DDL = (
    """CREATE TABLE academy_courses (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  code TEXT NOT NULL,
  title TEXT NOT NULL,
  summary TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL,
  sort INT NOT NULL DEFAULT 0,
  retired_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_academy_courses_code UNIQUE (code),
  CONSTRAINT ck_academy_courses_kind CHECK (kind IN ('foundation','role','elective'))
)""",
    """CREATE TABLE academy_course_versions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  course_id UUID NOT NULL REFERENCES academy_courses(id) ON DELETE CASCADE,
  version INT NOT NULL,
  change_kind TEXT NOT NULL DEFAULT 'major',
  changed_modules JSONB NOT NULL DEFAULT '[]',
  content_sha256 TEXT NOT NULL,
  pass_mark INT NOT NULL DEFAULT 80,
  questions_per_attempt INT NOT NULL DEFAULT 15,
  time_limit_min INT NOT NULL DEFAULT 30,
  validity_months INT NOT NULL DEFAULT 24,
  published_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_academy_course_versions UNIQUE (course_id, version),
  CONSTRAINT ck_academy_cv_change CHECK (change_kind IN ('major','minor')),
  CONSTRAINT ck_academy_cv_pass CHECK (pass_mark BETWEEN 1 AND 100)
)""",
    """CREATE TABLE academy_modules (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  course_version_id UUID NOT NULL REFERENCES academy_course_versions(id) ON DELETE CASCADE,
  key TEXT NOT NULL,
  position INT NOT NULL,
  title TEXT NOT NULL,
  objectives JSONB NOT NULL DEFAULT '[]',
  video_key TEXT NOT NULL,
  duration_s INT NOT NULL,
  transcript_md TEXT NOT NULL DEFAULT '',
  task JSONB NOT NULL,
  legacy_video TEXT,
  CONSTRAINT uq_academy_modules UNIQUE (course_version_id, key)
)""",
    """CREATE TABLE academy_questions (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  course_version_id UUID NOT NULL REFERENCES academy_course_versions(id) ON DELETE CASCADE,
  module_key TEXT NOT NULL,
  key TEXT NOT NULL,
  pool TEXT NOT NULL,
  kind TEXT NOT NULL,
  prompt TEXT NOT NULL,
  options JSONB NOT NULL,
  answer JSONB NOT NULL,
  explanation TEXT NOT NULL DEFAULT '',
  CONSTRAINT uq_academy_questions UNIQUE (course_version_id, key),
  CONSTRAINT ck_academy_q_pool CHECK (pool IN ('check','exam')),
  CONSTRAINT ck_academy_q_kind CHECK (kind IN ('single','multi','scenario','order'))
)""",
    """CREATE TABLE academy_path_courses (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  role_key TEXT NOT NULL,
  course_id UUID NOT NULL REFERENCES academy_courses(id) ON DELETE CASCADE,
  required BOOLEAN NOT NULL DEFAULT true,
  position INT NOT NULL,
  CONSTRAINT uq_academy_path_courses UNIQUE (role_key, course_id)
)""",
    """CREATE TABLE academy_assignments (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  course_id UUID NOT NULL REFERENCES academy_courses(id),
  target_kind TEXT NOT NULL,
  role_key TEXT,
  user_id UUID REFERENCES users(id) ON DELETE CASCADE,
  required BOOLEAN NOT NULL DEFAULT true,
  due_at TIMESTAMPTZ,
  due_days INT,
  created_by UUID, created_by_label TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  revoked_at TIMESTAMPTZ,
  CONSTRAINT ck_academy_assign_target CHECK (
    (target_kind = 'role' AND role_key IS NOT NULL AND user_id IS NULL) OR
    (target_kind = 'user' AND user_id IS NOT NULL AND role_key IS NULL))
)""",
    """CREATE TABLE academy_enrollments (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  course_id UUID NOT NULL REFERENCES academy_courses(id),
  course_version_id UUID NOT NULL REFERENCES academy_course_versions(id),
  source TEXT NOT NULL,
  assignment_id UUID REFERENCES academy_assignments(id) ON DELETE SET NULL,
  required BOOLEAN NOT NULL DEFAULT false,
  due_at TIMESTAMPTZ,
  status TEXT NOT NULL DEFAULT 'not_started',
  started_at TIMESTAMPTZ, completed_at TIMESTAMPTZ, last_activity_at TIMESTAMPTZ,
  exam_fails INT NOT NULL DEFAULT 0,
  exam_locked_until TIMESTAMPTZ,
  reminded_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT uq_academy_enrollments UNIQUE (tenant_id, user_id, course_id),
  CONSTRAINT ck_academy_enr_status CHECK (status IN ('not_started','in_progress','failed','passed','expired')),
  CONSTRAINT ck_academy_enr_source CHECK (source IN ('path','assignment','self'))
)""",
    """CREATE INDEX ix_academy_enrollments_user ON academy_enrollments (tenant_id, user_id)""",
    """CREATE TABLE academy_module_progress (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  enrollment_id UUID NOT NULL REFERENCES academy_enrollments(id) ON DELETE CASCADE,
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  course_version_id UUID NOT NULL REFERENCES academy_course_versions(id),
  module_key TEXT NOT NULL,
  video_watched_s INT NOT NULL DEFAULT 0,
  video_done_at TIMESTAMPTZ,
  task_opened_at TIMESTAMPTZ,
  task_done_at TIMESTAMPTZ,
  task_evidence JSONB,
  check_passed_at TIMESTAMPTZ,
  completed_at TIMESTAMPTZ,
  CONSTRAINT uq_academy_module_progress UNIQUE (enrollment_id, course_version_id, module_key)
)""",
    """CREATE TABLE academy_attempts (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  enrollment_id UUID NOT NULL REFERENCES academy_enrollments(id) ON DELETE CASCADE,
  course_version_id UUID NOT NULL REFERENCES academy_course_versions(id),
  kind TEXT NOT NULL,
  module_key TEXT,
  attempt_no INT NOT NULL,
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at TIMESTAMPTZ,
  submitted_at TIMESTAMPTZ,
  duration_s INT,
  question_ids JSONB NOT NULL DEFAULT '[]',
  option_order JSONB NOT NULL DEFAULT '{}',
  answers JSONB NOT NULL DEFAULT '{}',
  correct INT, total INT, score_pct INT,
  module_scores JSONB,
  passed BOOLEAN,
  status TEXT NOT NULL DEFAULT 'open',
  CONSTRAINT ck_academy_att_kind CHECK (kind IN ('check','task','exam')),
  CONSTRAINT ck_academy_att_status CHECK (status IN ('open','submitted','expired','abandoned'))
)""",
    """CREATE INDEX ix_academy_attempts_user ON academy_attempts (tenant_id, user_id, started_at DESC)""",
    """CREATE UNIQUE INDEX uq_academy_attempts_open_exam ON academy_attempts (enrollment_id)
  WHERE kind = 'exam' AND status = 'open'""",
    """CREATE TABLE academy_certificates (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  user_label TEXT NOT NULL,
  kind TEXT NOT NULL,
  course_id UUID REFERENCES academy_courses(id),
  course_version_id UUID REFERENCES academy_course_versions(id),
  path_role TEXT,
  attempt_id UUID REFERENCES academy_attempts(id),
  score_pct INT,
  serial TEXT NOT NULL,
  content JSONB NOT NULL,
  content_sha256 TEXT NOT NULL,
  report_file_id UUID REFERENCES report_files(id) ON DELETE SET NULL,
  issued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  expires_at TIMESTAMPTZ,
  status TEXT NOT NULL DEFAULT 'valid',
  revoked_by UUID, revoked_by_label TEXT, revoked_reason TEXT, revoked_at TIMESTAMPTZ,
  CONSTRAINT uq_academy_certificates_serial UNIQUE (serial),
  CONSTRAINT ck_academy_cert_kind CHECK (
    (kind = 'course' AND course_id IS NOT NULL) OR (kind = 'path' AND path_role IS NOT NULL)),
  CONSTRAINT ck_academy_cert_status CHECK (status IN ('valid','superseded','expired','revoked'))
)""",
    """CREATE INDEX ix_academy_certificates_user ON academy_certificates (tenant_id, user_id)""",
)


def upgrade() -> None:
    for stmt in _DDL:
        op.execute(stmt)
    for table in _TENANT:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"DROP POLICY IF EXISTS {table}_rls ON {table}")
        op.execute(f"CREATE POLICY {table}_rls ON {table} USING (tenant_id = current_setting('app.tenant_id')::uuid)")


def downgrade() -> None:
    for table in (*reversed(_TENANT), *reversed(_GLOBAL)):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
