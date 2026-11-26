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
    google_sub = db.Column(db.String(255), unique=True, nullable=False, index=True)
    email = db.Column(db.String(320), unique=True, nullable=False, index=True)
    name = db.Column(db.String(160), nullable=False)
    picture_url = db.Column(db.String(2048))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    last_login_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    ai_data_consent_at = db.Column(db.DateTime(timezone=True), nullable=True)
    ai_data_consent_version = db.Column(db.String(32), nullable=True)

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
    source_checked_at = db.Column(db.Date)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    saved_by = db.relationship("SavedScholarship", back_populates="scholarship", cascade="all, delete-orphan")
    applications = db.relationship("ScholarshipApplication", back_populates="scholarship", cascade="all, delete-orphan")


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
