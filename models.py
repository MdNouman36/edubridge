from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index, UniqueConstraint

from extensions import db


APPLICATION_STATUSES = (
    "Not Started",
    "Preparing Documents",
    "Ready to Apply",
    "Submitted",
    "Under Review",
    "Approved",
    "Rejected",
)


def utcnow():
    return datetime.now(timezone.utc)


class User(db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    google_sub = db.Column(db.String(255), unique=True, nullable=True, index=True)
    email = db.Column(db.String(320), unique=True, nullable=False, index=True)
    name = db.Column(db.String(160), nullable=False)
    picture_url = db.Column(db.String(2048))
    password_hash = db.Column(db.String(512), nullable=True)
    email_verified_at = db.Column(db.DateTime(timezone=True), nullable=True)
    auth_version = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    last_login_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    ai_data_consent_at = db.Column(db.DateTime(timezone=True), nullable=True)
    ai_data_consent_version = db.Column(db.String(32), nullable=True)
    is_suspended = db.Column(db.Boolean, nullable=False, default=False, server_default="0")

    profile = db.relationship(
        "StudentProfile", back_populates="user", uselist=False,
        cascade="all, delete-orphan",
    )
    saved_scholarships = db.relationship(
        "SavedScholarship", back_populates="user", cascade="all, delete-orphan"
    )
    applications = db.relationship(
        "ScholarshipApplication", back_populates="user", cascade="all, delete-orphan"
    )
    assistant_conversations = db.relationship(
        "AssistantConversation", back_populates="user", cascade="all, delete-orphan"
    )
    assistant_request_events = db.relationship(
        "AssistantRequestEvent", back_populates="user", cascade="all, delete-orphan"
    )


class StudentProfile(db.Model):
    __tablename__ = "student_profiles"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    age = db.Column(db.Integer)
    gender = db.Column(db.String(40))
    state = db.Column(db.String(100))
    district = db.Column(db.String(100))
    education_level = db.Column(db.String(100))
    course = db.Column(db.String(160))
    academic_year = db.Column(db.String(40))
    institution = db.Column(db.String(200))
    marks_or_cgpa = db.Column(db.String(40))
    annual_family_income = db.Column(db.Integer)
    category = db.Column(db.String(60))
    disability_status = db.Column(db.String(40))
    picture_url = db.Column(db.String(2048))
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    user = db.relationship("User", back_populates="profile")


class Scholarship(db.Model):
    __tablename__ = "scholarships"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(240), nullable=False, index=True)
    provider = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    benefits = db.Column(db.String(500))
    official_url = db.Column(db.String(2048), nullable=False)
    information_url = db.Column(db.String(2048))
    eligibility_criteria = db.Column(db.JSON, nullable=False, default=dict)
    required_documents = db.Column(db.JSON, nullable=False, default=list)
    education_levels = db.Column(db.JSON, nullable=False, default=list)
    states = db.Column(db.JSON, nullable=False, default=list)
    categories = db.Column(db.JSON, nullable=False, default=list)
    scholarship_type = db.Column(db.String(80))
    income_limit = db.Column(db.Integer)
    deadline = db.Column(db.Date)
    information_verified = db.Column(db.Boolean, nullable=False, default=False)
    active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    admin_managed = db.Column(db.Boolean, nullable=False, default=False)
    catalog_source_key = db.Column(db.String(600))
    source_checked_at = db.Column(db.Date)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    saved_by = db.relationship("SavedScholarship", back_populates="scholarship", cascade="all, delete-orphan")
    applications = db.relationship("ScholarshipApplication", back_populates="scholarship", cascade="all, delete-orphan")
    source_records = db.relationship(
        "ScholarshipSourceRecord",
        back_populates="scholarship",
        passive_deletes=True,
    )


class SavedScholarship(db.Model):
    __tablename__ = "saved_scholarships"
    __table_args__ = (UniqueConstraint("user_id", "scholarship_id", name="uq_saved_user_scholarship"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    scholarship_id = db.Column(db.Integer, db.ForeignKey("scholarships.id", ondelete="CASCADE"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    user = db.relationship("User", back_populates="saved_scholarships")
    scholarship = db.relationship("Scholarship", back_populates="saved_by")


class ScholarshipApplication(db.Model):
    __tablename__ = "scholarship_applications"
    __table_args__ = (
        UniqueConstraint("user_id", "scholarship_id", name="uq_application_user_scholarship"),
        CheckConstraint(
            "status IN ('Not Started', 'Preparing Documents', 'Ready to Apply', 'Submitted', 'Under Review', 'Approved', 'Rejected')",
            name="ck_application_status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    scholarship_id = db.Column(db.Integer, db.ForeignKey("scholarships.id", ondelete="CASCADE"), nullable=False)
    status = db.Column(db.String(40), nullable=False, default="Not Started")
    notes = db.Column(db.Text)
    submission_date = db.Column(db.Date)
    deadline = db.Column(db.Date)
    application_reference = db.Column(db.String(160))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    user = db.relationship("User", back_populates="applications")
    scholarship = db.relationship("Scholarship", back_populates="applications")


class AssistantConversation(db.Model):
    __tablename__ = "assistant_conversations"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    title = db.Column(db.String(120), nullable=False, default="New conversation")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, index=True)

    user = db.relationship("User", back_populates="assistant_conversations")
    messages = db.relationship(
        "AssistantMessage", back_populates="conversation", cascade="all, delete-orphan",
        order_by="(AssistantMessage.created_at, AssistantMessage.id)",
    )


class AssistantMessage(db.Model):
    __tablename__ = "assistant_messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="ck_assistant_message_role"),
        Index("ix_assistant_message_conversation_created", "conversation_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(
        db.Integer, db.ForeignKey("assistant_conversations.id", ondelete="CASCADE"), nullable=False
    )
    role = db.Column(db.String(12), nullable=False)
    content = db.Column(db.Text, nullable=False)
    sources = db.Column(db.JSON, nullable=False, default=list)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    conversation = db.relationship("AssistantConversation", back_populates="messages")


class AssistantRequestEvent(db.Model):
    """Timestamp-only rate-limit record; chat text and API credentials are never stored here."""
    __tablename__ = "assistant_request_events"
    __table_args__ = (Index("ix_assistant_request_user_time", "user_id", "requested_at"),)

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    requested_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    user = db.relationship("User", back_populates="assistant_request_events")


class AuthenticationToken(db.Model):
    """Single-use verification and password-reset token digest."""

    __tablename__ = "authentication_tokens"
    __table_args__ = (
        CheckConstraint(
            "purpose IN ('email_verification', 'password_reset')",
            name="ck_authentication_token_purpose",
        ),
        Index("ix_authentication_token_user_purpose", "user_id", "purpose"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    purpose = db.Column(db.String(24), nullable=False)
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    used_at = db.Column(db.DateTime(timezone=True))


class AuthRateLimitBucket(db.Model):
    """Short-lived auth throttling counters keyed by HMAC, never raw identity."""

    __tablename__ = "auth_rate_limit_buckets"
    __table_args__ = (
        UniqueConstraint("action", "key_hash", "window_start", name="uq_auth_rate_bucket_window"),
        Index("ix_auth_rate_bucket_window", "window_start"),
        CheckConstraint("count >= 0", name="ck_auth_rate_bucket_count"),
    )

    id = db.Column(db.Integer, primary_key=True)
    action = db.Column(db.String(32), nullable=False)
    key_hash = db.Column(db.String(64), nullable=False)
    window_start = db.Column(db.DateTime(timezone=True), nullable=False)
    count = db.Column(db.Integer, nullable=False, default=0, server_default="0")


class AdminAuditEvent(db.Model):
    """Minimal administrative audit event kept separate from student-owned rows."""
    __tablename__ = "admin_audit_events"
    __table_args__ = (
        Index("ix_admin_audit_created_id", "created_at", "id"),
        Index("ix_admin_audit_action_created", "action", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    # Snapshots deliberately have no FK so account deletion cannot erase the audit trail.
    actor_user_id = db.Column(db.Integer, nullable=False)
    actor_email = db.Column(db.String(320), nullable=False)
    action = db.Column(db.String(100), nullable=False)
    target_type = db.Column(db.String(60), nullable=False)
    target_id = db.Column(db.Integer)
    outcome = db.Column(db.String(20), nullable=False, default="success")
    changes = db.Column(db.JSON, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, index=True)


class CatalogSyncState(db.Model):
    """Single-row status for the most recent scholarship catalog synchronization."""
    __tablename__ = "catalog_sync_state"

    id = db.Column(db.Integer, primary_key=True)
    last_attempt_at = db.Column(db.DateTime(timezone=True))
    last_success_at = db.Column(db.DateTime(timezone=True))
    last_status = db.Column(db.String(20), nullable=False, default="unknown")
    record_count = db.Column(db.Integer)
    error_code = db.Column(db.String(80))


class ScholarshipSourceRecord(db.Model):
    """Stable identity and latest observed facts for one official source entry."""

    __tablename__ = "scholarship_source_records"
    __table_args__ = (
        UniqueConstraint(
            "source_id", "external_scheme_id",
            name="uq_scholarship_source_external_id",
        ),
        Index("ix_source_record_scholarship", "scholarship_id"),
    )

    id = db.Column(db.Integer, primary_key=True)
    source_id = db.Column(db.String(80), nullable=False)
    external_scheme_id = db.Column(db.String(600), nullable=False)
    identity_kind = db.Column(db.String(40), nullable=False)
    scholarship_id = db.Column(
        db.Integer,
        db.ForeignKey("scholarships.id", ondelete="SET NULL"),
        nullable=True,
    )
    source_url = db.Column(db.String(2048), nullable=False)
    specification_url = db.Column(db.String(2048))
    faq_url = db.Column(db.String(2048))
    content_hash = db.Column(db.String(64), nullable=False)
    observed_data = db.Column(db.JSON, nullable=False, default=dict)
    first_seen_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    last_seen_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    last_checked_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)

    scholarship = db.relationship("Scholarship", back_populates="source_records")


class CatalogSyncRun(db.Model):
    """One explicit dry-run or synchronization attempt for a fixed source."""

    __tablename__ = "catalog_sync_runs"
    __table_args__ = (
        Index("ix_catalog_sync_run_source_started", "source_id", "started_at"),
        CheckConstraint(
            "run_type IN ('dry_run', 'sync')",
            name="ck_catalog_sync_run_type",
        ),
        CheckConstraint(
            "status IN ('running', 'success', 'failure')",
            name="ck_catalog_sync_run_status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    source_id = db.Column(db.String(80), nullable=False)
    run_type = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="running")
    started_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    finished_at = db.Column(db.DateTime(timezone=True))
    http_status = db.Column(db.Integer)
    discovered_count = db.Column(db.Integer, nullable=False, default=0)
    new_count = db.Column(db.Integer, nullable=False, default=0)
    changed_count = db.Column(db.Integer, nullable=False, default=0)
    unchanged_count = db.Column(db.Integer, nullable=False, default=0)
    invalid_count = db.Column(db.Integer, nullable=False, default=0)
    duplicate_count = db.Column(db.Integer, nullable=False, default=0)
    proposal_count = db.Column(db.Integer, nullable=False, default=0)
    error_code = db.Column(db.String(80))


class ScholarshipChangeProposal(db.Model):
    """A reviewable candidate; it never changes student-facing data by itself."""

    __tablename__ = "scholarship_change_proposals"
    __table_args__ = (
        Index("ix_scholarship_proposal_status_created", "status", "created_at"),
        Index("ix_scholarship_proposal_record_hash", "source_record_id", "candidate_hash"),
        CheckConstraint(
            "proposal_type IN ('new', 'update')",
            name="ck_scholarship_proposal_type",
        ),
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')",
            name="ck_scholarship_proposal_status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    source_record_id = db.Column(
        db.Integer,
        db.ForeignKey("scholarship_source_records.id", ondelete="CASCADE"),
        nullable=False,
    )
    run_id = db.Column(
        db.Integer,
        db.ForeignKey("catalog_sync_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    scholarship_id = db.Column(
        db.Integer,
        db.ForeignKey("scholarships.id", ondelete="SET NULL"),
        nullable=True,
    )
    proposal_type = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="pending")
    candidate_hash = db.Column(db.String(64), nullable=False)
    proposed_data = db.Column(db.JSON, nullable=False, default=dict)
    changes = db.Column(db.JSON, nullable=False, default=dict)
    duplicate_candidate_ids = db.Column(db.JSON, nullable=False, default=list)
    duplicate_proposal_ids = db.Column(db.JSON, nullable=False, default=list)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    reviewed_at = db.Column(db.DateTime(timezone=True))
    reviewed_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    source_record = db.relationship("ScholarshipSourceRecord")
    scholarship = db.relationship("Scholarship")
