"""
Database connection and session management for PostgreSQL.
"""
import os
from sqlalchemy import create_engine, Column, String, Integer, Float, Boolean, DateTime, Text, JSON, ForeignKey, UniqueConstraint, LargeBinary, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, relationship, Session, validates
from sqlalchemy.dialects.postgresql import UUID
from datetime import datetime
from typing import Optional
import uuid
import logging
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

Base = declarative_base()

# User Roles Enum
from enum import Enum

class UserRole(str, Enum):
    ADMIN = "admin"
    QARI = "qari"
    STUDENT = "student"
    PUBLIC = "public"  # Not registered, demo access only

# Never carry database credentials in source code. Local development and every
# deployed service must provide DATABASE_URL explicitly (normally via .env or
# the Railway service variables).
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL must be configured")

DB_POOL_SIZE = max(1, int(os.getenv("DB_POOL_SIZE", "4")))
DB_MAX_OVERFLOW = max(0, int(os.getenv("DB_MAX_OVERFLOW", "2")))

# Create engine
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,  # Verify connections before using
    pool_size=DB_POOL_SIZE,
    max_overflow=DB_MAX_OVERFLOW,
    pool_timeout=int(os.getenv("DB_POOL_TIMEOUT", "10")),
    pool_recycle=int(os.getenv("DB_POOL_RECYCLE", "1800")),
    pool_use_lifo=True,
    connect_args={"connect_timeout": int(os.getenv("DB_CONNECT_TIMEOUT", "10"))},
    echo=False  # Set to True for SQL query logging
)

# Create session factory
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


# Database Models
class User(Base):
    """User accounts with authentication and roles."""
    __tablename__ = "users"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String, unique=True, nullable=False, index=True)
    hashed_password = Column(String, nullable=True)  # Nullable for public users
    role = Column(String, nullable=False, default=UserRole.STUDENT)
    # Public-facing identity. Keep the legacy technical role intact so
    # existing dashboards and student relationships remain compatible.
    account_type = Column(String, nullable=False, default="student")
    is_active = Column(Boolean, default=True)
    is_approved = Column(Boolean, default=False)  # For Qari approval by Admin
    full_name = Column(String, nullable=True)

    @validates("full_name")
    def normalize_full_name(self, key, value):
        """Keep names entered through any user-writing endpoint consistent."""
        if not value:
            return None
        return " ".join(value.split()).upper() or None
    ic_number = Column(String, nullable=True)  # IC/Identity Card Number
    address = Column(String, nullable=True)  # Address
    phone_number = Column(String, nullable=True)
    avatar_path = Column(String, nullable=True)
    organization = Column(String, nullable=True)
    job_title = Column(String, nullable=True)
    state = Column(String, nullable=True)
    bio = Column(Text, nullable=True)
    maqam_specialization = Column(String, nullable=True)
    email_verified = Column(Boolean, default=False, nullable=False)
    admin_provisioned = Column(Boolean, default=False, nullable=False)
    email_verified_at = Column(DateTime, nullable=True)
    otp_code_hash = Column(String, nullable=True)
    otp_expires_at = Column(DateTime, nullable=True)
    otp_consumed_at = Column(DateTime, nullable=True)
    otp_attempt_count = Column(Integer, default=0, nullable=False)
    otp_last_sent_at = Column(DateTime, nullable=True)
    otp_resend_count = Column(Integer, default=0, nullable=False)
    password_reset_otp_hash = Column(String, nullable=True)
    password_reset_expires_at = Column(DateTime, nullable=True)
    password_reset_consumed_at = Column(DateTime, nullable=True)
    password_reset_attempt_count = Column(Integer, default=0, nullable=False)
    password_reset_last_sent_at = Column(DateTime, nullable=True)
    password_reset_resend_count = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_login = Column(DateTime, nullable=True)
    
    # Qari-specific fields
    referral_code = Column(String, unique=True, nullable=True, index=True)  # Unique referral code for Qari
    pending_referral_code = Column(String, nullable=True, index=True)  # Referral captured before email verification
    commission_rate = Column(Float, nullable=True, default=0.0)  # Default commission rate
    
    # Subscription fields (Milestone 4)
    subscription_status = Column(String, nullable=True)  # 'active', 'expired', 'trial', 'none'
    subscription_start = Column(DateTime, nullable=True)
    subscription_end = Column(DateTime, nullable=True)
    subscription_tier = Column(String, nullable=True)  # 'basic', 'premium', etc.
    
    # Relationships
    qari_content = relationship("QariContent", back_populates="qari", foreign_keys="QariContent.qari_id")
    student_relationships = relationship("StudentQariRelationship", back_populates="student", foreign_keys="StudentQariRelationship.student_id")
    qari_relationships = relationship("StudentQariRelationship", back_populates="qari", foreign_keys="StudentQariRelationship.qari_id")
    user_sessions = relationship("UserSession", back_populates="user", foreign_keys="UserSession.user_id")
    student_progress = relationship("StudentProgress", back_populates="student", foreign_keys="StudentProgress.student_id")


class QariContent(Base):
    """Qari's private content library (their own reference audios)."""
    __tablename__ = "qari_content"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    reference_id = Column(String, ForeignKey("references.id", ondelete="CASCADE"), nullable=False)
    surah_number = Column(Integer, nullable=True)
    surah_name = Column(String, nullable=True)
    ayah_number = Column(Integer, nullable=True)
    maqam = Column(String, nullable=True)
    is_active = Column(Boolean, default=True)
    visibility_status = Column(String, nullable=False, default="students_only", index=True)
    public_demo_approved = Column(Boolean, nullable=False, default=False)
    public_demo_approved_at = Column(DateTime, nullable=True)
    public_demo_approved_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    qari = relationship("User", back_populates="qari_content", foreign_keys=[qari_id])
    reference = relationship("Reference")


class StudentQariRelationship(Base):
    """Student-Qari relationship and affiliate tracking."""
    __tablename__ = "student_qari_relationships"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    student_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    is_active = Column(Boolean, default=True)  # Current active Qari for student
    joined_at = Column(DateTime, default=datetime.utcnow)
    last_active = Column(DateTime, default=datetime.utcnow)
    
    # Affiliate tracking
    referral_code = Column(String, nullable=True)  # Qari's referral code used
    commission_rate = Column(Float, nullable=True, default=0.0)  # Commission percentage
    
    # Relationships
    student = relationship("User", back_populates="student_relationships", foreign_keys=[student_id])
    qari = relationship("User", back_populates="qari_relationships", foreign_keys=[qari_id])


class StudentProgress(Base):
    """Student progress tracking with verse-level scoring."""
    __tablename__ = "student_progress"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    student_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(UUID(as_uuid=True), ForeignKey("user_sessions.id", ondelete="CASCADE"), nullable=False)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reference_id = Column(String, ForeignKey("references.id", ondelete="SET NULL"), nullable=True)
    
    # Overall score
    overall_score = Column(Float, nullable=False)
    
    # Verse-level data (stored as JSON for flexibility)
    verse_scores = Column(JSON, nullable=True)  # [{ayah_number, start, end, score, text}, ...]
    
    # Improvement tracking
    previous_score = Column(Float, nullable=True)
    improvement = Column(Float, nullable=True)  # Difference from previous
    
    # Weak verses identification
    weakest_verses = Column(JSON, nullable=True)  # [{ayah_number, score, text}, ...]
    
    # Certification-grade immutability (Milestone 4)
    is_immutable = Column(Boolean, default=False)  # Read-only flag for assessment sessions
    
    created_at = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    student = relationship("User", back_populates="student_progress", foreign_keys=[student_id])
    session = relationship("UserSession", foreign_keys=[session_id])


class StudentActivityEvent(Base):
    """Append-only student learning activity events."""
    __tablename__ = "student_activity_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    student_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    reference_id = Column(String, ForeignKey("references.id", ondelete="SET NULL"), nullable=True, index=True)
    session_id = Column(UUID(as_uuid=True), ForeignKey("user_sessions.id", ondelete="SET NULL"), nullable=True, index=True)
    event_type = Column(String, nullable=False, index=True)
    duration_seconds = Column(Float, nullable=True)
    playback_position = Column(Float, nullable=True)
    metadata_json = Column(JSON, nullable=True)
    occurred_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)

    student = relationship("User", foreign_keys=[student_id])
    qari = relationship("User", foreign_keys=[qari_id])
    reference = relationship("Reference", foreign_keys=[reference_id])
    session = relationship("UserSession", foreign_keys=[session_id])


class IqraAttempt(Base):
    """Immutable result of one valid or invalid IQRA reading attempt."""
    __tablename__ = "iqra_attempts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    student_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    sample_id = Column(String, nullable=False, index=True)
    unit_id = Column(String, nullable=False, index=True)
    level = Column(Integer, nullable=False, index=True)
    sequence = Column(Integer, nullable=False)
    reference_text = Column(Text, nullable=False)
    recognized_text = Column(Text, nullable=True)
    accuracy_score = Column(Float, nullable=True)
    completeness_score = Column(Float, nullable=True)
    fluency_score = Column(Float, nullable=True)
    pronunciation_score = Column(Float, nullable=True)
    unit_score = Column(Float, nullable=False)
    passed = Column(Boolean, nullable=False, default=False, index=True)
    valid_attempt = Column(Boolean, nullable=False, default=False, index=True)
    duration_seconds = Column(Float, nullable=False, default=0)
    credited_seconds = Column(Float, nullable=False, default=0)
    word_results = Column(JSON, nullable=False, default=list)
    fastconformer_result = Column(JSON, nullable=True)
    provider = Column(String, nullable=False)
    decision_reason = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class IqraProgress(Base):
    """Best result and completion state for one IQRA sample per student."""
    __tablename__ = "iqra_progress"
    __table_args__ = (UniqueConstraint("student_id", "sample_id", name="uq_iqra_progress_student_sample"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    student_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    sample_id = Column(String, nullable=False, index=True)
    unit_id = Column(String, nullable=False, index=True)
    level = Column(Integer, nullable=False, index=True)
    sequence = Column(Integer, nullable=False)
    best_score = Column(Float, nullable=False, default=0)
    passed = Column(Boolean, nullable=False, default=False, index=True)
    attempt_count = Column(Integer, nullable=False, default=0)
    last_attempt_id = Column(UUID(as_uuid=True), ForeignKey("iqra_attempts.id", ondelete="SET NULL"), nullable=True)
    first_passed_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class KidsLearningPackage(Base):
    """Admin-authored, versioned learning package for Tarannum Kids."""
    __tablename__ = "kids_learning_packages"
    __table_args__ = (
        UniqueConstraint("package_key", "version", name="uq_kids_package_key_version"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    package_key = Column(String, nullable=False, index=True)
    version = Column(Integer, nullable=False, default=1)
    title = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    package_type = Column(String, nullable=False, index=True)  # page | surah
    level = Column(String, nullable=True, index=True)
    source_metadata = Column(JSON, nullable=False, default=dict)
    assessment_engines = Column(JSON, nullable=False, default=list)
    completion_rules = Column(JSON, nullable=False, default=dict)
    allowed_agent_actions = Column(JSON, nullable=False, default=list)
    status = Column(String, nullable=False, default="draft", index=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    published_at = Column(DateTime, nullable=True)
    archived_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    units = relationship(
        "KidsPackageUnit",
        back_populates="package",
        cascade="all, delete-orphan",
        order_by="KidsPackageUnit.sequence",
    )


class KidsPackageUnit(Base):
    """One required or optional learning activity inside a package."""
    __tablename__ = "kids_package_units"
    __table_args__ = (
        UniqueConstraint("package_id", "unit_key", name="uq_kids_package_unit_key"),
        UniqueConstraint("package_id", "sequence", name="uq_kids_package_unit_sequence"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    package_id = Column(
        UUID(as_uuid=True),
        ForeignKey("kids_learning_packages.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    unit_key = Column(String, nullable=False)
    sequence = Column(Integer, nullable=False)
    title = Column(String, nullable=False)
    instruction = Column(Text, nullable=True)
    activity_type = Column(String, nullable=False, index=True)
    reference_text = Column(Text, nullable=True)
    reference_id = Column(String, nullable=True)
    sample_id = Column(String, nullable=True)
    required = Column(Boolean, nullable=False, default=True)
    assessment_config = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    package = relationship("KidsLearningPackage", back_populates="units")


class KidsPackageTransition(Base):
    """Admin-approved next-package option available to the learning agent."""
    __tablename__ = "kids_package_transitions"
    __table_args__ = (
        UniqueConstraint(
            "from_package_id",
            "to_package_id",
            "outcome",
            name="uq_kids_package_transition",
        ),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    from_package_id = Column(
        UUID(as_uuid=True),
        ForeignKey("kids_learning_packages.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    to_package_id = Column(
        UUID(as_uuid=True),
        ForeignKey("kids_learning_packages.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    outcome = Column(String, nullable=False, index=True)
    priority = Column(Integer, nullable=False, default=100)
    conditions = Column(JSON, nullable=False, default=dict)
    requires_human_approval = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class KidsPackageAssignment(Base):
    """One Admin- or agent-assigned package for a central Tarannum student."""
    __tablename__ = "kids_package_assignments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    student_id = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    package_id = Column(
        UUID(as_uuid=True),
        ForeignKey("kids_learning_packages.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    assigned_by = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source = Column(String, nullable=False, default="admin", index=True)
    status = Column(String, nullable=False, default="assigned", index=True)
    reason = Column(Text, nullable=True)
    assignment_metadata = Column(JSON, nullable=False, default=dict)
    assigned_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)


class KidsPackageRun(Base):
    """Immutable execution boundary used to evaluate one package completion."""
    __tablename__ = "kids_package_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    assignment_id = Column(
        UUID(as_uuid=True),
        ForeignKey("kids_package_assignments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    student_id = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    package_id = Column(
        UUID(as_uuid=True),
        ForeignKey("kids_learning_packages.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    package_version = Column(Integer, nullable=False)
    status = Column(String, nullable=False, default="in_progress", index=True)
    completion_evaluation = Column(JSON, nullable=False, default=dict)
    valid_activity_seconds = Column(Float, nullable=False, default=0)
    started_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    completed_at = Column(DateTime, nullable=True, index=True)


class KidsPackageUnitResult(Base):
    """Auditable assessment evidence for one package unit in one run."""
    __tablename__ = "kids_package_unit_results"
    __table_args__ = (
        UniqueConstraint("run_id", "unit_id", name="uq_kids_package_unit_result"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id = Column(
        UUID(as_uuid=True), ForeignKey("kids_package_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    unit_id = Column(
        UUID(as_uuid=True), ForeignKey("kids_package_units.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    status = Column(String, nullable=False, default="pending", index=True)
    passed = Column(Boolean, nullable=False, default=False)
    score_summary = Column(JSON, nullable=False, default=dict)
    evidence_refs = Column(JSON, nullable=False, default=list)
    engine_results = Column(JSON, nullable=False, default=dict)
    valid_attempt_count = Column(Integer, nullable=False, default=0)
    credited_seconds = Column(Float, nullable=False, default=0)
    evaluated_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class KidsAgentDecision(Base):
    """Append-only, explainable package-level recommendation made by the agent."""
    __tablename__ = "kids_agent_decisions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id = Column(
        UUID(as_uuid=True), ForeignKey("kids_package_runs.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    student_id = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    package_id = Column(
        UUID(as_uuid=True),
        ForeignKey("kids_learning_packages.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    transition_id = Column(
        UUID(as_uuid=True),
        ForeignKey("kids_package_transitions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    outcome = Column(String, nullable=False, index=True)
    confidence = Column(Float, nullable=False)
    strengths = Column(JSON, nullable=False, default=list)
    weaknesses = Column(JSON, nullable=False, default=list)
    evidence_snapshot = Column(JSON, nullable=False, default=dict)
    rules_snapshot = Column(JSON, nullable=False, default=dict)
    explanation = Column(Text, nullable=False)
    requires_human_review = Column(Boolean, nullable=False, default=False, index=True)
    review_status = Column(String, nullable=False, default="not_required", index=True)
    provider = Column(String, nullable=False)
    model = Column(String, nullable=True)
    policy_version = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class KidsLearningPlan(Base):
    """Next approved learning action produced from a package-level decision."""
    __tablename__ = "kids_learning_plans"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    student_id = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    decision_id = Column(
        UUID(as_uuid=True), ForeignKey("kids_agent_decisions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    target_package_id = Column(
        UUID(as_uuid=True),
        ForeignKey("kids_learning_packages.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    action = Column(String, nullable=False, index=True)
    status = Column(String, nullable=False, default="proposed", index=True)
    rationale = Column(Text, nullable=False)
    plan_metadata = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    activated_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)


class KidsAgentOverride(Base):
    """Human review that accepts, rejects or replaces an agent decision."""
    __tablename__ = "kids_agent_overrides"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    decision_id = Column(
        UUID(as_uuid=True), ForeignKey("kids_agent_decisions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    student_id = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    overridden_by = Column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    action = Column(String, nullable=False, index=True)
    reason = Column(Text, nullable=False)
    replacement_payload = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class Reference(Base):
    """Reference audio file metadata."""
    __tablename__ = "references"
    
    id = Column(String, primary_key=True, index=True)  # MD5 hash ID
    title = Column(String, nullable=False)
    maqam = Column(String, nullable=True)
    filename = Column(String, nullable=False)
    file_path = Column(String, nullable=False)  # Path (can be local or cloud URL)
    cloud_storage_type = Column(String, nullable=True)  # 's3', 'azure', 'gcs', or None for local
    cloud_storage_path = Column(String, nullable=True)  # Cloud storage path/URL
    duration = Column(Float, nullable=False)
    file_size = Column(Integer, nullable=False)
    is_preset = Column(Boolean, default=False)
    upload_date = Column(DateTime, default=datetime.utcnow)
    preset_updated = Column(DateTime, nullable=True)
    
    # Ownership and access control
    owner_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    is_public = Column(Boolean, default=False)  # True if accessible to public/students
    
    # Relationships
    text_segments = relationship("TextSegment", back_populates="reference", cascade="all, delete-orphan")
    pitch_cache = relationship("PitchCache", back_populates="reference", uselist=False, cascade="all, delete-orphan")
    analysis_results = relationship("AnalysisResult", back_populates="reference", cascade="all, delete-orphan")
    learning_annotations = relationship("LearningAnnotation", back_populates="reference", cascade="all, delete-orphan")


class LearningAnnotation(Base):
    """Timestamped teaching cues authored by a Qari for a reference recording."""
    __tablename__ = "learning_annotations"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reference_id = Column(String, ForeignKey("references.id", ondelete="CASCADE"), nullable=False, index=True)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    annotation_type = Column(String, nullable=False, index=True)
    label = Column(String, nullable=False)
    arabic_text = Column(Text, nullable=True)
    note = Column(Text, nullable=True)
    start_time = Column(Float, nullable=False)
    end_time = Column(Float, nullable=True)
    vertical_position = Column(Float, nullable=True)
    status = Column(String, nullable=False, default="published", index=True)
    is_active = Column(Boolean, nullable=False, default=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    reference = relationship("Reference", back_populates="learning_annotations")
    qari = relationship("User", foreign_keys=[qari_id])


class TextSegment(Base):
    """Text segments for presets (ayah timing)."""
    __tablename__ = "text_segments"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reference_id = Column(String, ForeignKey("references.id", ondelete="CASCADE"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True)  # Which user/Qari owns this text segment
    text = Column(Text, nullable=False)
    start = Column(Float, nullable=False)
    end = Column(Float, nullable=False)
    
    # Relationships
    reference = relationship("Reference", back_populates="text_segments")
    user = relationship("User", foreign_keys=[user_id])


class PitchCache(Base):
    """Cached pitch extraction data for references."""
    __tablename__ = "pitch_cache"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    reference_id = Column(String, ForeignKey("references.id", ondelete="CASCADE"), unique=True, nullable=False)
    pitch_data = Column(JSON, nullable=False)  # List of pitch points
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Relationship
    reference = relationship("Reference", back_populates="pitch_cache")


class UserSession(Base):
    """User recording sessions."""
    __tablename__ = "user_sessions"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    reference_id = Column(String, ForeignKey("references.id", ondelete="SET NULL"), nullable=True)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)  # Which Qari's content was used
    file_path = Column(String, nullable=True)  # Path to user recording file (can be cloud URL)
    cloud_storage_type = Column(String, nullable=True)  # 's3', 'azure', 'gcs', or None for local
    cloud_storage_path = Column(String, nullable=True)  # Cloud storage path/URL
    duration = Column(Float, nullable=True)
    file_size = Column(Integer, nullable=True)
    is_public_demo = Column(Boolean, default=False)  # True if from public demo content
    client_session_id = Column(String, nullable=True, index=True)
    recording_mode = Column(String, nullable=True, index=True)  # R1, R2, or R3
    scoring_version = Column(String, nullable=True, index=True)
    recording_attempt = Column(Integer, nullable=True)
    score_storage_path = Column(String, nullable=True)
    audio_checksum = Column(String, nullable=True)
    score_checksum = Column(String, nullable=True)
    data_schema_version = Column(String, nullable=True, index=True)
    integrity_status = Column(String, nullable=True, index=True)
    integrity_error = Column(Text, nullable=True)
    challenge_id = Column(UUID(as_uuid=True), ForeignKey("training_challenges.id", ondelete="SET NULL"), nullable=True, index=True)
    
    # Certification-grade fields (Milestone 4)
    is_assessment = Column(Boolean, default=False)  # Marks certification sessions
    is_immutable = Column(Boolean, default=False)  # Read-only flag
    assessment_marked_at = Column(DateTime, nullable=True)  # When marked as assessment
    assessment_marked_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)  # Who marked it
    
    created_at = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    user = relationship("User", back_populates="user_sessions", foreign_keys=[user_id])
    reference = relationship("Reference", foreign_keys=[reference_id])
    analysis_result = relationship("AnalysisResult", back_populates="user_session", uselist=False, cascade="all, delete-orphan")


class AnalysisResult(Base):
    """Analysis/scoring results for user recordings."""
    __tablename__ = "analysis_results"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_session_id = Column(UUID(as_uuid=True), ForeignKey("user_sessions.id", ondelete="CASCADE"), unique=True, nullable=False)
    reference_id = Column(String, ForeignKey("references.id", ondelete="SET NULL"), nullable=True)
    
    score = Column(Float, nullable=False)
    segments = Column(JSON, nullable=True)  # List of segment scores
    pitch_data = Column(JSON, nullable=True)  # Pitch comparison data
    regions = Column(JSON, nullable=True)  # Region coloring data
    ayat_timing = Column(JSON, nullable=True)  # Ayah timing data
    feedback = Column(JSON, nullable=True)  # Training feedback
    score_breakdown = Column(JSON, nullable=True)  # Score breakdown (pitch, timing, pronunciation)
    pronunciation_alerts = Column(JSON, nullable=True)  # Pronunciation alerts
    
    created_at = Column(DateTime, default=datetime.utcnow)
    
    # Relationships
    user_session = relationship("UserSession", back_populates="analysis_result")
    reference = relationship("Reference", back_populates="analysis_results")


class ScoringJob(Base):
    """Durable asynchronous scoring job.

    The uploaded recording is staged in S3 before the API acknowledges the
    request. Celery workers update this row so an iPad can safely reconnect,
    refresh, or resume polling without resubmitting the audio.
    """
    __tablename__ = "scoring_jobs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    reference_id = Column(String, ForeignKey("references.id", ondelete="SET NULL"), nullable=True, index=True)
    challenge_id = Column(UUID(as_uuid=True), ForeignKey("training_challenges.id", ondelete="SET NULL"), nullable=True, index=True)
    client_session_id = Column(String, nullable=False, index=True)
    recording_mode = Column(String, nullable=False, index=True)
    scoring_version = Column(String, nullable=False, default="V2.3")
    recording_attempt = Column(Integer, nullable=False, default=1)
    status = Column(String, nullable=False, default="queued", index=True)  # queued | processing | completed | failed
    stage = Column(String, nullable=False, default="queued")
    staging_path = Column(String, nullable=True)
    original_filename = Column(String, nullable=True)
    content_type = Column(String, nullable=True)
    celery_task_id = Column(String, nullable=True, index=True)
    result_json = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=True)
    queued_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    user = relationship("User", foreign_keys=[user_id])
    reference = relationship("Reference", foreign_keys=[reference_id])


class TrainingChallenge(Base):
    """A time-bounded Qari practice challenge using one reference."""
    __tablename__ = "training_challenges"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    course_id = Column(UUID(as_uuid=True), ForeignKey('courses.id', ondelete='RESTRICT'), nullable=True)
    reference_id = Column(String, ForeignKey("references.id", ondelete="RESTRICT"), nullable=False, index=True)
    title = Column(String, nullable=False)
    start_at = Column(DateTime, nullable=False, index=True)
    end_at = Column(DateTime, nullable=False, index=True)
    status = Column(String, nullable=False, default="scheduled", index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    qari = relationship("User", foreign_keys=[qari_id])
    reference = relationship("Reference", foreign_keys=[reference_id])
    participants = relationship("TrainingChallengeParticipant", back_populates="challenge", cascade="all, delete-orphan")


class TrainingChallengeParticipant(Base):
    """A student selected by a Qari for a Training Challenge."""
    __tablename__ = "training_challenge_participants"
    __table_args__ = (UniqueConstraint("challenge_id", "student_id", name="uq_training_challenge_student"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    challenge_id = Column(UUID(as_uuid=True), ForeignKey("training_challenges.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    added_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    challenge = relationship("TrainingChallenge", back_populates="participants")
    student = relationship("User", foreign_keys=[student_id])


class StudentSelectedRecording(Base):
    """Curated student recordings for dashboard and Qari review.

    Each student/reference keeps at most one selected session per slot:
    lowest, median, and highest. The audio remains stored on the UserSession;
    this table only points to the selected session and analysis result.
    """
    __tablename__ = "student_selected_recordings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    student_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    reference_id = Column(String, ForeignKey("references.id", ondelete="SET NULL"), nullable=True, index=True)
    slot_type = Column(String, nullable=False, index=True)  # lowest | median | highest
    session_id = Column(UUID(as_uuid=True), ForeignKey("user_sessions.id", ondelete="CASCADE"), nullable=False)
    analysis_result_id = Column(UUID(as_uuid=True), ForeignKey("analysis_results.id", ondelete="CASCADE"), nullable=False)
    score = Column(Float, nullable=False)
    cloud_storage_path = Column(String, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    student = relationship("User", foreign_keys=[student_id])
    reference = relationship("Reference", foreign_keys=[reference_id])
    session = relationship("UserSession", foreign_keys=[session_id])
    analysis_result = relationship("AnalysisResult", foreign_keys=[analysis_result_id])


class Course(Base):
    """A scheduled Tarannum.ai course whose attendance can lead to certification."""
    __tablename__ = "courses"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title = Column(String, nullable=False)
    certificate_course_title = Column(String, nullable=True)
    competency_name = Column(String, nullable=True)
    qari_id = Column(UUID(as_uuid=True), ForeignKey('users.id', ondelete='RESTRICT'), nullable=True)
    certificate_category = Column(String, nullable=False)  # tarannum | azan
    reference_id = Column(String, ForeignKey("references.id", ondelete="RESTRICT"), nullable=False, index=True)
    starts_at = Column(DateTime, nullable=False, index=True)
    duration_minutes = Column(Integer, nullable=False, default=360)
    location = Column(String, nullable=True)
    completion_window_days = Column(Integer, nullable=False, default=30)
    required_practice_seconds = Column(Integer, nullable=False, default=3600)
    status = Column(String, nullable=False, default="draft", index=True)  # draft | published | completed | archived
    join_code = Column(String(64), unique=True, nullable=True, index=True)
    join_pin = Column(String(6), unique=True, nullable=True, index=True)
    join_enabled = Column(Boolean, nullable=False, default=True)
    join_expires_at = Column(DateTime, nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    reference = relationship("Reference", foreign_keys=[reference_id])


class PromotionCampaign(Base):
    """A public course campaign with a payment-enforced seat limit."""
    __tablename__ = "promotion_campaigns"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug = Column(String, unique=True, nullable=False, index=True)
    title = Column(String, nullable=False)
    starts_at = Column(DateTime, nullable=False, index=True)
    capacity = Column(Integer, nullable=False, default=20)
    price_cents = Column(Integer, nullable=False, default=10000)
    status = Column(String, nullable=False, default="published", index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class AccountInvitation(Base):
    """Admin-created participant invitation and delivery status."""
    __tablename__ = "account_invitations"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    status = Column(String, nullable=False, default="pending", index=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class PromotionRegistration(Base):
    """A prospect, reserved checkout, paid participant, or waitlist record."""
    __tablename__ = "promotion_registrations"
    __table_args__ = (
        UniqueConstraint("campaign_id", "email", name="uq_promotion_registration_email"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    campaign_id = Column(UUID(as_uuid=True), ForeignKey("promotion_campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    public_token = Column(String, unique=True, nullable=False, index=True)
    full_name = Column(String, nullable=False)
    phone = Column(String, nullable=False)
    email = Column(String, nullable=False, index=True)
    state = Column(String, nullable=False, index=True)
    district = Column(String, nullable=False, index=True)
    organization = Column(String, nullable=True)
    registration_consent = Column(Boolean, nullable=False, default=False)
    marketing_consent = Column(Boolean, nullable=False, default=False)
    meta_analytics_consent = Column(Boolean, nullable=False, default=False)
    consented_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    status = Column(String, nullable=False, default="interested", index=True)
    reservation_expires_at = Column(DateTime, nullable=True, index=True)
    toyyibpay_bill_code = Column(String, nullable=True, unique=True, index=True)
    toyyibpay_reference_no = Column(String, nullable=True, unique=True, index=True)
    payment_amount = Column(Float, nullable=True)
    paid_at = Column(DateTime, nullable=True, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    preferred_month = Column(String, nullable=True)
    attribution_source = Column(String(80), nullable=True)
    attribution_medium = Column(String(80), nullable=True)
    attribution_campaign = Column(String(160), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    campaign = relationship("PromotionCampaign", foreign_keys=[campaign_id])
    user = relationship("User", foreign_keys=[user_id])


class PromotionPaymentAttempt(Base):
    """Keep every ToyyibPay bill so a late callback remains attributable."""
    __tablename__ = "promotion_payment_attempts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    registration_id = Column(UUID(as_uuid=True), ForeignKey("promotion_registrations.id", ondelete="CASCADE"), nullable=False, index=True)
    bill_code = Column(String, nullable=False, unique=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class CourseEnrollment(Base):
    """A student's enrollment, verified attendance, and practice completion state."""
    __tablename__ = "course_enrollments"
    __table_args__ = (UniqueConstraint("course_id", "student_id", name="uq_course_enrollment_student"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    course_id = Column(UUID(as_uuid=True), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    attendance_status = Column(String, nullable=False, default="registered", index=True)  # registered | attended | absent
    enrollment_source = Column(String, nullable=False, default="manual", index=True)  # manual | qr
    attendance_verified_at = Column(DateTime, nullable=True)
    attendance_verified_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    valid_recording_count = Column(Integer, nullable=False, default=0)
    required_recording_count = Column(Integer, nullable=False, default=0)
    credited_practice_seconds = Column(Integer, nullable=False, default=0)
    practice_completed_at = Column(DateTime, nullable=True)
    eligibility_override = Column(Boolean, nullable=False, default=False)
    eligibility_override_reason = Column(Text, nullable=True)
    eligibility_overridden_at = Column(DateTime, nullable=True)
    eligibility_overridden_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    enrolled_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    course = relationship("Course", foreign_keys=[course_id])
    student = relationship("User", foreign_keys=[student_id])


class CertificateApplication(Base):
    """A competency recording submitted to its owner Qari for a final decision."""
    __tablename__ = "certificate_applications"
    course_id = Column(UUID(as_uuid=True), ForeignKey('courses.id', ondelete='RESTRICT'), nullable=True)
    __table_args__ = (UniqueConstraint("session_id", name="uq_certificate_application_session"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    certificate_type = Column(String, nullable=False, index=True)  # competency_tarannum | competency_azan
    student_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    reference_id = Column(String, ForeignKey("references.id", ondelete="RESTRICT"), nullable=False, index=True)
    session_id = Column(UUID(as_uuid=True), ForeignKey("user_sessions.id", ondelete="RESTRICT"), nullable=False, index=True)
    score_snapshot = Column(Float, nullable=False)
    suggested_grade = Column(String, nullable=False)
    final_grade = Column(String, nullable=True)
    status = Column(String, nullable=False, default="pending", index=True)  # pending | approved | rejected | resubmission_requested
    qari_notes = Column(Text, nullable=True)
    qari_assessment_json = Column(JSON, nullable=True)
    qari_score = Column(Float, nullable=True)
    critical_error = Column(Boolean, nullable=False, default=False)
    submitted_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    decided_at = Column(DateTime, nullable=True)


class AssessmentPayment(Base):
    """RM10 ToyyibPay checkout for one non-course competency assessment."""
    __tablename__ = "assessment_payments"
    __table_args__ = (UniqueConstraint("session_id", name="uq_assessment_payment_session"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    public_token = Column(String, unique=True, nullable=False, index=True)
    student_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    reference_id = Column(String, ForeignKey("references.id", ondelete="RESTRICT"), nullable=False)
    session_id = Column(UUID(as_uuid=True), ForeignKey("user_sessions.id", ondelete="RESTRICT"), nullable=False, index=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("certificate_applications.id", ondelete="SET NULL"), nullable=True, unique=True)
    certificate_type = Column(String, nullable=False)
    amount_cents = Column(Integer, nullable=False, default=1000)
    currency = Column(String, nullable=False, default="MYR")
    status = Column(String, nullable=False, default="created", index=True)  # created | payment_pending | paid | application_created | payment_failed
    toyyibpay_bill_code = Column(String, nullable=True, index=True)
    toyyibpay_reference_no = Column(String, nullable=True)
    paid_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class AssessmentPaymentAttempt(Base):
    """Every issued bill is retained so late valid callbacks remain safe."""
    __tablename__ = "assessment_payment_attempts"
    __table_args__ = (UniqueConstraint("bill_code", name="uq_assessment_payment_attempt_bill"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    payment_id = Column(UUID(as_uuid=True), ForeignKey("assessment_payments.id", ondelete="CASCADE"), nullable=False, index=True)
    bill_code = Column(String, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class QariBankAccount(Base):
    """Encrypted payout destination owned by one Qari."""
    __tablename__ = "qari_bank_accounts"
    __table_args__ = (UniqueConstraint("qari_id", name="uq_qari_bank_account_qari"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    account_holder_name = Column(String, nullable=False)
    bank_name = Column(String, nullable=False)
    account_number_encrypted = Column(Text, nullable=False)
    account_number_last4 = Column(String(4), nullable=False)
    is_verified = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class QariWithdrawal(Base):
    """Immutable payout request with a snapshot of its destination."""
    __tablename__ = "qari_withdrawals"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount_cents = Column(Integer, nullable=False)
    currency = Column(String, nullable=False, default="MYR")
    status = Column(String, nullable=False, default="requested", index=True)  # requested | processing | paid | rejected
    account_holder_name = Column(String, nullable=False)
    bank_name = Column(String, nullable=False)
    account_number_encrypted = Column(Text, nullable=False)
    account_number_last4 = Column(String(4), nullable=False)
    requested_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    processed_at = Column(DateTime, nullable=True)
    processed_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    payment_reference = Column(String, nullable=True)
    admin_notes = Column(Text, nullable=True)


class QariEarning(Base):
    """One RM10 earning for one completed Qari assessment."""
    __tablename__ = "qari_earnings"
    __table_args__ = (UniqueConstraint("application_id", name="uq_qari_earning_application"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    application_id = Column(UUID(as_uuid=True), ForeignKey("certificate_applications.id", ondelete="RESTRICT"), nullable=False, index=True)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    student_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    course_id = Column(UUID(as_uuid=True), ForeignKey("courses.id", ondelete="SET NULL"), nullable=True, index=True)
    withdrawal_id = Column(UUID(as_uuid=True), ForeignKey("qari_withdrawals.id", ondelete="SET NULL"), nullable=True, index=True)
    payer_type = Column(String, nullable=False)  # tarannum | participant
    amount_cents = Column(Integer, nullable=False, default=1000)
    currency = Column(String, nullable=False, default="MYR")
    status = Column(String, nullable=False, default="available", index=True)  # available | withdrawal_pending | paid | held | cancelled
    decision = Column(String, nullable=False)
    earned_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    paid_at = Column(DateTime, nullable=True)


class CEOSignature(Base):
    """Singleton protected CEO signature shared across API replicas."""
    __tablename__ = 'ceo_signatures'
    id = Column(Integer, primary_key=True)
    image_data = Column(LargeBinary, nullable=False)
    checksum = Column(String, nullable=False)
    mime_type = Column(String, nullable=False, default='image/png')
    uploaded_by = Column(UUID(as_uuid=True), ForeignKey('users.id', ondelete='SET NULL'), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class QariSignature(Base):
    """Protected signature asset uploaded by an approved Qari."""
    __tablename__ = "qari_signatures"
    __table_args__ = (UniqueConstraint("qari_id", name="uq_qari_signature_qari"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # Keep the binary in Postgres so every API replica can render it. The
    # legacy path remains nullable for compatibility with older records.
    storage_path = Column(String, nullable=True)
    image_data = Column(LargeBinary, nullable=True)
    signer_title = Column(String, nullable=True)
    checksum = Column(String, nullable=False)
    mime_type = Column(String, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    uploaded_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class Certificate(Base):
    """Immutable issued-certificate record and verification metadata."""
    __tablename__ = "certificates"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    certificate_number = Column(String, unique=True, nullable=False, index=True)
    verification_token = Column(String, unique=True, nullable=False, index=True)
    certificate_type = Column(String, nullable=False, index=True)
    student_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    course_id = Column(UUID(as_uuid=True), ForeignKey("courses.id", ondelete="SET NULL"), nullable=True, index=True)
    enrollment_id = Column(UUID(as_uuid=True), ForeignKey("course_enrollments.id", ondelete="SET NULL"), nullable=True)
    application_id = Column(UUID(as_uuid=True), ForeignKey("certificate_applications.id", ondelete="SET NULL"), nullable=True)
    reference_id = Column(String, ForeignKey("references.id", ondelete="RESTRICT"), nullable=False)
    qari_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    final_grade = Column(String, nullable=True)
    status = Column(String, nullable=False, default="valid", index=True)  # valid | revoked | replaced
    publication_released = Column(Boolean, nullable=False, default=False)
    snapshot_json = Column(JSON, nullable=False)
    document_path = Column(String, nullable=True)
    document_hash = Column(String, nullable=True)
    issued_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    issued_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)
    revoked_at = Column(DateTime, nullable=True)
    revocation_reason = Column(Text, nullable=True)


class CertificateEvent(Base):
    """Append-only lifecycle history for an issued certificate."""
    __tablename__ = "certificate_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    certificate_id = Column(UUID(as_uuid=True), ForeignKey("certificates.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String, nullable=False, index=True)  # issued | downloaded | revoked | replaced
    actor_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    details_json = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class CertificationNotification(Base):
    """In-app notification generated by the certification workflow."""
    __tablename__ = "certification_notifications"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    notification_type = Column(String, nullable=False, index=True)
    title = Column(String, nullable=False)
    message = Column(Text, nullable=False)
    metadata_json = Column(JSON, nullable=True)
    read_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class AuditLog(Base):
    """Audit trail for certification-grade data integrity (Milestone 4)."""
    __tablename__ = "audit_logs"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    action = Column(String, nullable=False)  # 'create', 'update', 'delete', 'mark_assessment', etc.
    entity_type = Column(String, nullable=False)  # 'session', 'progress', 'score', 'user', etc.
    entity_id = Column(String, nullable=False)  # ID of the entity being audited
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)  # Who performed the action
    old_values = Column(JSON, nullable=True)  # Previous values (for updates)
    new_values = Column(JSON, nullable=True)  # New values (for creates/updates)
    ip_address = Column(String, nullable=True)  # IP address of the request
    user_agent = Column(String, nullable=True)  # User agent string
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    
    # Relationship
    user = relationship("User", foreign_keys=[user_id])


class ExpertEvaluationBatch(Base):
    """Frozen expert-validation dataset and rubric configuration."""
    __tablename__ = "expert_evaluation_batches"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String, nullable=False, unique=True)
    description = Column(Text, nullable=True)
    status = Column(String, nullable=False, default="active", index=True)  # draft | active | completed
    rubric_version = Column(String, nullable=False, default="KNOVASI-2026-v1")
    target_count = Column(Integer, nullable=False, default=50)
    duplicate_count = Column(Integer, nullable=False, default=5)
    random_seed = Column(Integer, nullable=False)
    minimum_evaluator_count = Column(Integer, nullable=False, default=2)
    target_evaluator_count = Column(Integer, nullable=False, default=3)
    target_reference_id = Column(String, ForeignKey("references.id", ondelete="RESTRICT"), nullable=True, index=True)
    cohort_start = Column(DateTime, nullable=True)
    cohort_end = Column(DateTime, nullable=True)
    consent_confirmed_at = Column(DateTime, nullable=False)
    consent_confirmed_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    completed_at = Column(DateTime, nullable=True)


class ExpertEvaluationItem(Base):
    """A unique recording frozen into an expert-validation batch."""
    __tablename__ = "expert_evaluation_items"
    __table_args__ = (
        UniqueConstraint("batch_id", "session_id", name="uq_expert_evaluation_batch_session"),
        UniqueConstraint("batch_id", "anonymous_code", name="uq_expert_evaluation_batch_code"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("expert_evaluation_batches.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(UUID(as_uuid=True), ForeignKey("user_sessions.id", ondelete="RESTRICT"), nullable=False, index=True)
    anonymous_code = Column(String, nullable=False)
    selection_stratum = Column(String, nullable=False)  # low | medium | high
    ai_score_snapshot = Column(Float, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ExpertEvaluationAssignment(Base):
    """Explicit access grant for one approved Qari to one validation batch."""
    __tablename__ = "expert_evaluation_assignments"
    __table_args__ = (
        UniqueConstraint("batch_id", "evaluator_id", name="uq_expert_evaluation_batch_evaluator"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    batch_id = Column(UUID(as_uuid=True), ForeignKey("expert_evaluation_batches.id", ondelete="CASCADE"), nullable=False, index=True)
    evaluator_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    status = Column(String, nullable=False, default="assigned", index=True)  # assigned | in_progress | completed
    assigned_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    started_at = Column(DateTime, nullable=True)
    submitted_at = Column(DateTime, nullable=True)


class ExpertEvaluationTask(Base):
    """Randomized presentation of an item, including hidden repeat tasks."""
    __tablename__ = "expert_evaluation_tasks"
    __table_args__ = (
        UniqueConstraint("assignment_id", "display_order", name="uq_expert_evaluation_assignment_order"),
        UniqueConstraint("assignment_id", "presentation_code", name="uq_expert_evaluation_assignment_code"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    assignment_id = Column(UUID(as_uuid=True), ForeignKey("expert_evaluation_assignments.id", ondelete="CASCADE"), nullable=False, index=True)
    item_id = Column(UUID(as_uuid=True), ForeignKey("expert_evaluation_items.id", ondelete="CASCADE"), nullable=False, index=True)
    presentation_code = Column(String, nullable=False)
    display_order = Column(Integer, nullable=False)
    is_hidden_duplicate = Column(Boolean, nullable=False, default=False)
    opened_at = Column(DateTime, nullable=True)
    reference_played_at = Column(DateTime, nullable=True)
    participant_played_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


class ExpertRating(Base):
    """Append-audited draft or submitted expert rating for one presented task."""
    __tablename__ = "expert_ratings"
    __table_args__ = (UniqueConstraint("task_id", name="uq_expert_rating_task"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    task_id = Column(UUID(as_uuid=True), ForeignKey("expert_evaluation_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    evaluator_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    melodic_contour = Column(Integer, nullable=True)
    pitch_control = Column(Integer, nullable=True)
    rhythm_continuity = Column(Integer, nullable=True)
    voice_stability = Column(Integer, nullable=True)
    tarannum_suitability = Column(Integer, nullable=True)
    weighted_total = Column(Float, nullable=True)
    audio_evaluable = Column(Boolean, nullable=False, default=True)
    tarannum_identifiable = Column(String, nullable=False, default="unsure")  # yes | no | unsure
    confidence = Column(String, nullable=False, default="medium")  # low | medium | high
    primary_issue = Column(String, nullable=True)
    comments = Column(Text, nullable=True)
    status = Column(String, nullable=False, default="draft", index=True)  # draft | reopened | submitted
    revision_number = Column(Integer, nullable=False, default=1)
    reopen_scope = Column(String, nullable=True)  # comments_only | full
    reopen_reason = Column(Text, nullable=True)
    reopened_at = Column(DateTime, nullable=True)
    reopened_by = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)
    submitted_at = Column(DateTime, nullable=True)


# Database dependency for FastAPI
def get_db():
    """Dependency for getting database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Initialize database

def ensure_student_selected_recordings_table():
    """Create the selected recording table if older deployments missed create_all."""
    try:
        with engine.connect() as conn:
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS student_selected_recordings (
                    id UUID PRIMARY KEY,
                    student_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    reference_id VARCHAR REFERENCES "references"(id) ON DELETE SET NULL,
                    slot_type VARCHAR NOT NULL,
                    session_id UUID NOT NULL REFERENCES user_sessions(id) ON DELETE CASCADE,
                    analysis_result_id UUID NOT NULL REFERENCES analysis_results(id) ON DELETE CASCADE,
                    score FLOAT NOT NULL,
                    cloud_storage_path VARCHAR,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """))
            conn.execute(text("""
                CREATE UNIQUE INDEX IF NOT EXISTS uq_student_selected_recordings_slot
                ON student_selected_recordings (student_id, reference_id, slot_type)
            """))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_student_selected_recordings_student_id ON student_selected_recordings (student_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_student_selected_recordings_reference_id ON student_selected_recordings (reference_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_student_selected_recordings_slot_type ON student_selected_recordings (slot_type)"))
            conn.commit()
        logger.info("Student selected recordings table verified")
    except Exception as e:
        logger.warning(f"Could not verify student_selected_recordings table: {e}", exc_info=True)

def init_db():
    """Create all tables in the database."""
    try:
        Base.metadata.create_all(bind=engine)
        ensure_email_otp_columns()
        ensure_promotion_attribution_columns()
        ensure_promotion_meta_consent_column()
        ensure_student_names_uppercase()
        ensure_course_management_columns()
        ensure_student_selected_recordings_table()
        ensure_user_profile_columns()
        ensure_student_activity_events_table()
        ensure_user_session_metadata_columns()
        ensure_qari_dashboard_columns()
        ensure_expert_evaluation_columns()
        ensure_qari_signature_columns()
        logger.info("Database tables created successfully")
    except Exception as e:
        logger.error(f"Error creating database tables: {e}", exc_info=True)
        raise


def ensure_promotion_attribution_columns():
    """Add nullable campaign attribution to existing promotion registrations."""
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE promotion_registrations ADD COLUMN IF NOT EXISTS attribution_source VARCHAR(80)"))
        conn.execute(text("ALTER TABLE promotion_registrations ADD COLUMN IF NOT EXISTS attribution_medium VARCHAR(80)"))
        conn.execute(text("ALTER TABLE promotion_registrations ADD COLUMN IF NOT EXISTS attribution_campaign VARCHAR(160)"))


def ensure_promotion_meta_consent_column():
    """Record explicit consent before sending a server-side Meta conversion."""
    with engine.begin() as conn:
        conn.execute(text(
            "ALTER TABLE promotion_registrations "
            "ADD COLUMN IF NOT EXISTS meta_analytics_consent BOOLEAN NOT NULL DEFAULT FALSE"
        ))


def ensure_student_names_uppercase():
    """Normalize legacy student account names without changing certificate snapshots."""
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE users
            SET full_name = UPPER(TRIM(full_name))
            WHERE role = 'student'
              AND full_name IS NOT NULL
              AND full_name <> UPPER(TRIM(full_name))
        """))


def ensure_qari_signature_columns():
    """Make Qari signatures durable and shared across API replicas."""
    with engine.begin() as conn:
        conn.execute(text('ALTER TABLE qari_signatures ADD COLUMN IF NOT EXISTS image_data BYTEA'))
        conn.execute(text('ALTER TABLE qari_signatures ADD COLUMN IF NOT EXISTS signer_title VARCHAR'))
        conn.execute(text('ALTER TABLE qari_signatures ALTER COLUMN storage_path DROP NOT NULL'))


def ensure_course_management_columns():
    with engine.begin() as conn:
        conn.execute(text('ALTER TABLE courses ADD COLUMN IF NOT EXISTS qari_id UUID REFERENCES users(id) ON DELETE RESTRICT'))
        conn.execute(text('ALTER TABLE courses ADD COLUMN IF NOT EXISTS certificate_course_title VARCHAR'))
        conn.execute(text('ALTER TABLE courses ADD COLUMN IF NOT EXISTS competency_name VARCHAR'))
        conn.execute(text('UPDATE courses SET certificate_course_title = title WHERE certificate_course_title IS NULL'))
        conn.execute(text('ALTER TABLE training_challenges ADD COLUMN IF NOT EXISTS course_id UUID REFERENCES courses(id) ON DELETE RESTRICT'))
        conn.execute(text('ALTER TABLE certificate_applications ADD COLUMN IF NOT EXISTS course_id UUID REFERENCES courses(id) ON DELETE RESTRICT'))
        conn.execute(text('ALTER TABLE certificate_applications ADD COLUMN IF NOT EXISTS qari_assessment_json JSON'))
        conn.execute(text('ALTER TABLE certificate_applications ADD COLUMN IF NOT EXISTS qari_score DOUBLE PRECISION'))
        conn.execute(text('ALTER TABLE certificate_applications ADD COLUMN IF NOT EXISTS critical_error BOOLEAN DEFAULT FALSE NOT NULL'))
        conn.execute(text('ALTER TABLE course_enrollments ADD COLUMN IF NOT EXISTS eligibility_override BOOLEAN DEFAULT FALSE NOT NULL'))
        conn.execute(text('ALTER TABLE course_enrollments ADD COLUMN IF NOT EXISTS eligibility_override_reason TEXT'))
        conn.execute(text('ALTER TABLE course_enrollments ADD COLUMN IF NOT EXISTS eligibility_overridden_at TIMESTAMP'))
        conn.execute(text('ALTER TABLE course_enrollments ADD COLUMN IF NOT EXISTS eligibility_overridden_by UUID REFERENCES users(id) ON DELETE SET NULL'))
        conn.execute(text('ALTER TABLE certificates ADD COLUMN IF NOT EXISTS publication_released BOOLEAN DEFAULT FALSE NOT NULL'))


def _column_exists(conn, table_name: str, column_name: str) -> bool:
    """Check if a column exists using information_schema."""
    result = conn.execute(text("""
        SELECT column_name
        FROM information_schema.columns
        WHERE table_name = :table_name
        AND column_name = :column_name
    """), {"table_name": table_name, "column_name": column_name})
    return result.fetchone() is not None


def ensure_email_otp_columns():
    """Safely add email verification columns for existing databases."""
    columns = {
        "email_verified": "BOOLEAN DEFAULT TRUE NOT NULL",
        "email_verified_at": "TIMESTAMP",
        "admin_provisioned": "BOOLEAN DEFAULT FALSE NOT NULL",
        "otp_code_hash": "VARCHAR",
        "otp_expires_at": "TIMESTAMP",
        "otp_consumed_at": "TIMESTAMP",
        "otp_attempt_count": "INTEGER DEFAULT 0 NOT NULL",
        "otp_last_sent_at": "TIMESTAMP",
        "otp_resend_count": "INTEGER DEFAULT 0 NOT NULL",
        "pending_referral_code": "VARCHAR",
        "password_reset_otp_hash": "VARCHAR",
        "password_reset_expires_at": "TIMESTAMP",
        "password_reset_consumed_at": "TIMESTAMP",
        "password_reset_attempt_count": "INTEGER DEFAULT 0 NOT NULL",
        "password_reset_last_sent_at": "TIMESTAMP",
        "password_reset_resend_count": "INTEGER DEFAULT 0 NOT NULL",
    }

    with engine.begin() as conn:
        added_email_verified = False
        for column_name, column_def in columns.items():
            if not _column_exists(conn, "users", column_name):
                conn.execute(text(f"ALTER TABLE users ADD COLUMN {column_name} {column_def}"))
                added_email_verified = added_email_verified or column_name == "email_verified"

        if added_email_verified:
            conn.execute(text("""
                UPDATE users
                SET email_verified = TRUE,
                    email_verified_at = COALESCE(email_verified_at, created_at, NOW())
                WHERE email_verified IS TRUE
            """))
            conn.execute(text("ALTER TABLE users ALTER COLUMN email_verified SET DEFAULT FALSE"))


def ensure_expert_evaluation_columns():
    """Add the frozen target reference to deployments created before single-reference validation."""
    with engine.begin() as conn:
        columns = {
            "target_reference_id": "VARCHAR",
            "minimum_evaluator_count": "INTEGER DEFAULT 2 NOT NULL",
            "target_evaluator_count": "INTEGER DEFAULT 3 NOT NULL",
        }
        for column_name, column_def in columns.items():
            if not _column_exists(conn, "expert_evaluation_batches", column_name):
                conn.execute(text(
                    f"ALTER TABLE expert_evaluation_batches ADD COLUMN {column_name} {column_def}"
                ))
        rating_columns = {
            "revision_number": "INTEGER DEFAULT 1 NOT NULL",
            "reopen_scope": "VARCHAR",
            "reopen_reason": "TEXT",
            "reopened_at": "TIMESTAMP",
            "reopened_by": "UUID",
        }
        for column_name, column_def in rating_columns.items():
            if not _column_exists(conn, "expert_ratings", column_name):
                conn.execute(text(
                    f"ALTER TABLE expert_ratings ADD COLUMN {column_name} {column_def}"
                ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS ix_expert_evaluation_batches_target_reference_id "
            "ON expert_evaluation_batches (target_reference_id)"
        ))


def ensure_qari_dashboard_columns():
    """Add Qari content visibility and Training Challenge links safely."""
    qari_content_columns = {
        "visibility_status": "VARCHAR DEFAULT 'students_only' NOT NULL",
        "public_demo_approved": "BOOLEAN DEFAULT FALSE NOT NULL",
        "public_demo_approved_at": "TIMESTAMP",
        "public_demo_approved_by": "UUID",
    }
    user_session_columns = {"challenge_id": "UUID"}
    scoring_job_columns = {"challenge_id": "UUID"}

    with engine.begin() as conn:
        for column_name, column_def in qari_content_columns.items():
            if not _column_exists(conn, "qari_content", column_name):
                conn.execute(text(f"ALTER TABLE qari_content ADD COLUMN {column_name} {column_def}"))
        for column_name, column_def in user_session_columns.items():
            if not _column_exists(conn, "user_sessions", column_name):
                conn.execute(text(f"ALTER TABLE user_sessions ADD COLUMN {column_name} {column_def}"))
        for column_name, column_def in scoring_job_columns.items():
            if not _column_exists(conn, "scoring_jobs", column_name):
                conn.execute(text(f"ALTER TABLE scoring_jobs ADD COLUMN {column_name} {column_def}"))

        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_qari_content_visibility_status ON qari_content (visibility_status)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_sessions_challenge_id ON user_sessions (challenge_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_scoring_jobs_challenge_id ON scoring_jobs (challenge_id)"))


def ensure_user_profile_columns():
    """Safely add profile columns for existing user tables."""
    columns = {
        "phone_number": "VARCHAR",
        "avatar_path": "VARCHAR",
        "organization": "VARCHAR",
        "job_title": "VARCHAR",
        "state": "VARCHAR",
        "bio": "TEXT",
        "maqam_specialization": "VARCHAR",
        "account_type": "VARCHAR DEFAULT 'student' NOT NULL",
    }

    with engine.begin() as conn:
        for column_name, column_def in columns.items():
            if not _column_exists(conn, "users", column_name):
                conn.execute(text(f"ALTER TABLE users ADD COLUMN {column_name} {column_def}"))
        conn.execute(text("""
            UPDATE users
            SET account_type = CASE
                WHEN role = 'admin' THEN 'admin'
                WHEN role = 'qari' THEN 'qari'
                ELSE 'student'
            END
            WHERE account_type IS NULL
               OR account_type = ''
               OR (account_type = 'student' AND role IN ('admin', 'qari'))
        """))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_account_type ON users (account_type)"))


def ensure_user_session_metadata_columns():
    """Add recording verification metadata without changing historical scores."""
    columns = {
        "client_session_id": "VARCHAR",
        "recording_mode": "VARCHAR",
        "scoring_version": "VARCHAR",
        "recording_attempt": "INTEGER",
        "score_storage_path": "VARCHAR",
        "audio_checksum": "VARCHAR",
        "score_checksum": "VARCHAR",
        "data_schema_version": "VARCHAR",
        "integrity_status": "VARCHAR",
        "integrity_error": "TEXT",
    }

    with engine.begin() as conn:
        for column_name, column_def in columns.items():
            if not _column_exists(conn, "user_sessions", column_name):
                conn.execute(text(f"ALTER TABLE user_sessions ADD COLUMN {column_name} {column_def}"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_sessions_client_session_id ON user_sessions (client_session_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_sessions_recording_mode ON user_sessions (recording_mode)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_sessions_scoring_version ON user_sessions (scoring_version)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_sessions_data_schema_version ON user_sessions (data_schema_version)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_user_sessions_integrity_status ON user_sessions (integrity_status)"))


def ensure_student_activity_events_table():
    """Safely create the append-only student activity events table."""
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS student_activity_events (
                id UUID PRIMARY KEY,
                student_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                qari_id UUID REFERENCES users(id) ON DELETE SET NULL,
                reference_id VARCHAR REFERENCES "references"(id) ON DELETE SET NULL,
                session_id UUID REFERENCES user_sessions(id) ON DELETE SET NULL,
                event_type VARCHAR NOT NULL,
                duration_seconds DOUBLE PRECISION,
                playback_position DOUBLE PRECISION,
                metadata_json JSON,
                occurred_at TIMESTAMP NOT NULL DEFAULT NOW(),
                created_at TIMESTAMP NOT NULL DEFAULT NOW()
            )
        """))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_student_activity_events_student_id ON student_activity_events (student_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_student_activity_events_qari_id ON student_activity_events (qari_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_student_activity_events_reference_id ON student_activity_events (reference_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_student_activity_events_session_id ON student_activity_events (session_id)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_student_activity_events_event_type ON student_activity_events (event_type)"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_student_activity_events_occurred_at ON student_activity_events (occurred_at)"))


# Health check
def check_db_connection() -> bool:
    """Check if database connection is working."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception as e:
        logger.error(f"Database connection check failed: {e}")
        return False
