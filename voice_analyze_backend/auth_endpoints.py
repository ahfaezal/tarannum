"""
Authentication endpoints for multi-user platform.
"""
from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.orm import Session
from pydantic import BaseModel, EmailStr
from typing import Optional
from datetime import datetime, timedelta
from database import User, UserRole, StudentQariRelationship, PromotionRegistration, AccountInvitation, PendingEmailChange, AuditLog, SessionLocal, get_db
from auth import (
    get_password_hash, authenticate_user, create_access_token,
    get_current_user, get_current_active_user, get_current_admin_user, get_current_user_optional,
    ACCESS_TOKEN_EXPIRE_MINUTES, verify_password, get_user_by_email,
    SECRET_KEY
)
import hashlib
import html
import hmac
import json
import logging
import os
from pathlib import Path
import secrets
import re
import tempfile
import time
import uuid
from sqlalchemy import and_, func
from urllib import request, error
from urllib.parse import quote, urlsplit

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["authentication"])
debug_router = APIRouter(prefix="/api/debug", tags=["debug"])

OTP_EXPIRY_MINUTES = 10
OTP_MAX_ATTEMPTS = 5
OTP_RESEND_COOLDOWN_SECONDS = 60
OTP_MAX_RESENDS = 3


# Request/Response Models
class UserRegister(BaseModel):
    email: EmailStr
    password: str
    full_name: Optional[str] = None
    ic_number: Optional[str] = None
    address: Optional[str] = None
    referral_code: Optional[str] = None
    role: str = "student"  # Default to student (allow both "student" and "qari")
    account_type: Optional[str] = None
    course_registration_token: Optional[str] = None


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class VerifyEmailRequest(BaseModel):
    email: EmailStr
    otp_code: str


class ResendOtpRequest(BaseModel):
    email: EmailStr


class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetConfirmRequest(BaseModel):
    email: EmailStr
    otp_code: str
    new_password: str
    confirm_password: str


class EmailChangeConfirmation(BaseModel):
    email: EmailStr
    otp_code: str


class InvitationRequest(BaseModel):
    email: EmailStr
    full_name: str


class InvitationActivation(BaseModel):
    email: EmailStr
    token: str
    new_password: str
    confirm_password: str


class Token(BaseModel):
    access_token: str
    token_type: str
    user_id: str
    email: str
    role: str
    full_name: Optional[str] = None


class UserResponse(BaseModel):
    id: str
    email: str
    role: str
    account_type: Optional[str] = None
    full_name: Optional[str]
    ic_number: Optional[str] = None
    address: Optional[str] = None
    phone_number: Optional[str] = None
    avatar_path: Optional[str] = None
    avatar_url: Optional[str] = None
    organization: Optional[str] = None
    job_title: Optional[str] = None
    state: Optional[str] = None
    bio: Optional[str] = None
    maqam_specialization: Optional[str] = None
    is_active: bool
    is_approved: bool
    created_at: str
    last_login: Optional[str] = None


class MessageResponse(BaseModel):
    message: str


class UserProfileUpdate(BaseModel):
    full_name: Optional[str] = None
    ic_number: Optional[str] = None
    address: Optional[str] = None
    phone_number: Optional[str] = None
    organization: Optional[str] = None
    job_title: Optional[str] = None
    state: Optional[str] = None
    bio: Optional[str] = None
    maqam_specialization: Optional[str] = None

    class Config:
        extra = "forbid"


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str
    confirm_password: str


def _normalize_email(email: str) -> str:
    """Normalize email addresses consistently before lookup/storage."""
    return email.strip().lower()


def _role_value(role) -> str:
    """Return a stable string role value for enum or plain string roles."""
    return getattr(role, "value", role)


def _normalize_referral_code(code: Optional[str]) -> Optional[str]:
    """Normalize referral codes before lookup/storage."""
    if not code:
        return None
    cleaned = re.sub(r"[^A-Za-z0-9]", "", code).upper()
    return cleaned or None


def _normalize_full_name(name: Optional[str]) -> Optional[str]:
    """Store display names consistently in uppercase."""
    if not name:
        return None
    cleaned = " ".join(name.strip().split())
    return cleaned.upper() if cleaned else None


def _find_valid_qari_by_referral_code(db: Session, referral_code: Optional[str]) -> Optional[User]:
    """Return active approved Qari for a referral code, if valid."""
    normalized_code = _normalize_referral_code(referral_code)
    if not normalized_code:
        return None

    return db.query(User).filter(
        and_(
            func.upper(User.referral_code) == normalized_code,
            User.role == UserRole.QARI.value,
            User.is_active == True,
            User.is_approved == True,
        )
    ).first()


def _ensure_profile_user(current_user: User):
    """Restrict profile management endpoints to student and Qari users."""
    if _role_value(current_user.role) not in {UserRole.STUDENT.value, UserRole.QARI.value}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Student or Qari access required.",
        )


def _clean_optional_text(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _get_avatar_url(avatar_path: Optional[str]) -> Optional[str]:
    """Return a short-lived avatar URL without exposing storage credentials."""
    if not avatar_path:
        return None
    try:
        from cloud_storage import cloud_storage
        return cloud_storage.get_file_url(avatar_path, expires_in=24 * 60 * 60)
    except Exception as exc:
        logger.warning("Unable to generate avatar URL: %s", exc)
        return None


def _student_profile_payload(user: User, db: Session) -> dict:
    relationship = db.query(StudentQariRelationship).filter(
        and_(
            StudentQariRelationship.student_id == user.id,
            StudentQariRelationship.is_active == True,
        )
    ).first()

    assigned_qari = None
    if relationship:
        qari = db.query(User).filter(User.id == relationship.qari_id).first()
        if qari:
            assigned_qari = {
                "id": str(qari.id),
                "name": qari.full_name or qari.email,
            }

    return {
        "id": str(user.id),
        "email": user.email,
        "role": _role_value(user.role),
        "full_name": user.full_name,
        "ic_number": user.ic_number,
        "address": user.address,
        "phone_number": getattr(user, "phone_number", None),
        "avatar_path": getattr(user, "avatar_path", None),
        "avatar_url": _get_avatar_url(getattr(user, "avatar_path", None)),
        "is_active": user.is_active,
        "is_approved": user.is_approved,
        "email_verified": user.email_verified,
        "created_at": user.created_at.isoformat() if user.created_at else "",
        "last_login": user.last_login.isoformat() if user.last_login else None,
        "assigned_qari": assigned_qari,
        "referral_code": user.pending_referral_code,
    }


def _qari_profile_payload(user: User, db: Session) -> dict:
    from database import QariContent

    total_students = db.query(StudentQariRelationship).filter(
        and_(
            StudentQariRelationship.qari_id == user.id,
            StudentQariRelationship.is_active == True,
        )
    ).count()
    content_library_count = db.query(QariContent).filter(QariContent.qari_id == user.id).count()

    return {
        "id": str(user.id),
        "email": user.email,
        "role": _role_value(user.role),
        "full_name": user.full_name,
        "phone_number": getattr(user, "phone_number", None),
        "organization": getattr(user, "organization", None),
        "job_title": getattr(user, "job_title", None),
        "state": getattr(user, "state", None),
        "bio": getattr(user, "bio", None),
        "maqam_specialization": getattr(user, "maqam_specialization", None),
        "avatar_path": getattr(user, "avatar_path", None),
        "avatar_url": _get_avatar_url(getattr(user, "avatar_path", None)),
        "is_active": user.is_active,
        "is_approved": user.is_approved,
        "email_verified": user.email_verified,
        "created_at": user.created_at.isoformat() if user.created_at else "",
        "last_login": user.last_login.isoformat() if user.last_login else None,
        "referral_code": user.referral_code,
        "commission_rate": user.commission_rate or 0.0,
        "total_students": total_students,
        "content_library_count": content_library_count,
    }


def _profile_payload(user: User, db: Session) -> dict:
    if _role_value(user.role) == UserRole.QARI.value:
        return _qari_profile_payload(user, db)
    return _student_profile_payload(user, db)


def _assign_verified_student_to_referral_qari(user: User, db: Session):
    """Assign a verified student to the pending referral Qari, if any."""
    if _role_value(user.role) != UserRole.STUDENT.value or not user.pending_referral_code:
        return

    qari = _find_valid_qari_by_referral_code(db, user.pending_referral_code)
    if not qari:
        logger.warning("Pending referral code is invalid during verification for user %s", user.email)
        return

    existing = db.query(StudentQariRelationship).filter(
        and_(
            StudentQariRelationship.student_id == user.id,
            StudentQariRelationship.is_active == True,
        )
    ).first()

    if existing:
        return

    relationship = StudentQariRelationship(
        student_id=user.id,
        qari_id=qari.id,
        is_active=True,
        referral_code=_normalize_referral_code(user.pending_referral_code),
        commission_rate=qari.commission_rate or 0.0,
    )
    db.add(relationship)


def _generate_otp() -> str:
    """Generate a secure 6-digit numeric OTP."""
    return f"{secrets.randbelow(1_000_000):06d}"


def _hash_otp(email: str, otp_code: str) -> str:
    """Hash OTP with an app secret so raw OTP is never stored."""
    message = f"{_normalize_email(email)}:{otp_code}".encode("utf-8")
    return hmac.new(SECRET_KEY.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _hash_password_reset_otp(email: str, otp_code: str) -> str:
    """Hash a recovery OTP in a separate security namespace."""
    message = f"password-reset:{_normalize_email(email)}:{otp_code}".encode("utf-8")
    return hmac.new(SECRET_KEY.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _hash_email_change_otp(email: str, otp_code: str) -> str:
    message = f"email-change:{_normalize_email(email)}:{otp_code}".encode("utf-8")
    return hmac.new(SECRET_KEY.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _validate_new_password(password: str):
    if len(password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters long")
    if len(password) > 72:
        raise HTTPException(status_code=400, detail="Password must be 72 characters or less")
    if not any(c.isupper() for c in password):
        raise HTTPException(status_code=400, detail="Password must contain at least one uppercase letter")
    if not any(c.islower() for c in password):
        raise HTTPException(status_code=400, detail="Password must contain at least one lowercase letter")
    if not any(c.isdigit() for c in password):
        raise HTTPException(status_code=400, detail="Password must contain at least one number")
    if not any(c in "!@#$%^&*()_+-=[]{}|;:,.<>?" for c in password):
        raise HTTPException(status_code=400, detail="Password must contain at least one special character")


def _safe_resend_error_body(raw_body: str, otp_code: str) -> str:
    """Return a sanitized Resend error body safe for logs."""
    sanitized = raw_body.replace(otp_code, "[OTP_REDACTED]")
    sanitized = re.sub(r"\b\d{6}\b", "[OTP_REDACTED]", sanitized)
    return sanitized[:1000]


def _normalize_email_address_config(value: Optional[str]) -> Optional[str]:
    """Normalize env email values, including accidental markdown mailto format."""
    if not value:
        return None

    cleaned = value.strip()
    markdown_match = re.match(r"^(.*?)\s*\[([^\]]+)\]\(mailto:([^)]+)\)\s*$", cleaned)
    if markdown_match:
        display_name = markdown_match.group(1).strip()
        email_address = markdown_match.group(3).strip()
        return f"{display_name} <{email_address}>" if display_name else email_address

    mailto_match = re.match(r"^\[?([^\]]+)\]?\(mailto:([^)]+)\)\s*$", cleaned)
    if mailto_match:
        return mailto_match.group(2).strip()

    return cleaned


def _email_config():
    """Return normalized Resend email configuration."""
    return {
        "from": _normalize_email_address_config(os.getenv("EMAIL_FROM")),
        "reply_to": _normalize_email_address_config(os.getenv("EMAIL_REPLY_TO")),
        "api_key_present": bool(os.getenv("RESEND_API_KEY")),
    }


def log_email_config_startup():
    """Log masked email config at startup without exposing secrets."""
    config = _email_config()
    logger.info(
        "Email config: EMAIL_FROM=%s EMAIL_REPLY_TO=%s RESEND_API_KEY present=%s",
        config["from"] or "[missing]",
        config["reply_to"] or "[missing]",
        config["api_key_present"],
    )


def _send_verification_email(email: str, otp_code: str, purpose: str = "verification"):
    """Send OTP email through Resend."""
    api_key = os.getenv("RESEND_API_KEY")
    config = _email_config()
    email_from = config["from"]
    email_reply_to = config["reply_to"]

    if not api_key or not email_from:
        raise RuntimeError("Email service is not configured.")

    escaped_otp = html.escape(otp_code)
    is_password_reset = purpose == "password_reset"
    is_email_change = purpose == "email_change"
    action_label = "password reset" if is_password_reset else "email change verification" if is_email_change else "email verification"
    html_body = (
        "<p>Assalamualaikum,</p>"
        f"<p>Your Tarannum AI {action_label} code is:</p>"
        f"<p style=\"font-size:24px;font-weight:700;letter-spacing:4px;\">{escaped_otp}</p>"
        "<p>This code will expire in 10 minutes.</p>"
        + (f"<p>Open <a href='{html.escape(_invitation_frontend_url(), quote=True)}/confirm-email-change'>Tarannum AI</a> to confirm the new address.</p>" if is_email_change else "")
        + "<p>If you did not request this, please ignore this email.</p>"
        "<p>Tarannum AI</p>"
    )

    payload = {
        "from": email_from,
        "to": [email],
        "subject": "Tarannum AI Password Reset Code" if is_password_reset else "Tarannum AI Email Verification Code",
        "html": html_body,
    }
    if email_reply_to:
        payload["reply_to"] = email_reply_to

    req = request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "TarannumAI/1.0 (+https://tarannum.ai)",
        },
        method="POST",
    )

    try:
        with request.urlopen(req, timeout=15) as response:
            response_body = response.read().decode("utf-8", errors="replace")
            if response.status >= 400:
                logger.error(
                    "Resend returned HTTP %s while sending verification email to %s: %s",
                    response.status,
                    email,
                    _safe_resend_error_body(response_body, otp_code),
                )
                raise RuntimeError("Failed to send verification email.")
            logger.info(
                "Resend accepted verification email for %s with HTTP %s: %s",
                email,
                response.status,
                _safe_resend_error_body(response_body, otp_code),
            )
    except error.HTTPError as e:
        response_body = e.read().decode("utf-8", errors="replace")
        logger.error(
            "Resend returned HTTP %s while sending verification email to %s: %s",
            e.code,
            email,
            _safe_resend_error_body(response_body, otp_code),
        )
        raise RuntimeError("Failed to send verification email.") from e
    except Exception as e:
        logger.error("Failed to send verification email: %s", e)
        raise RuntimeError("Failed to send verification email.") from e


def _send_verification_email_background(email: str, otp_code: str, purpose: str = "verification"):
    """Send OTP after responding to registration, with bounded retries."""
    for attempt in range(1, 4):
        try:
            _send_verification_email(email, otp_code, purpose)
            return
        except RuntimeError as exc:
            logger.warning("OTP email attempt %s failed for %s: %s", attempt, email, exc)
            if attempt < 3:
                time.sleep(attempt)
    logger.error("OTP email could not be delivered after retries for %s", email)


@debug_router.get("/email-config")
async def get_email_config_debug():
    """Return non-secret email configuration for deployment debugging."""
    config = _email_config()
    return {
        "sender": config["from"],
        "reply_to": config["reply_to"],
        "resend_api_key_present": config["api_key_present"],
    }


@router.get("/referral/validate")
def validate_referral(code: str, db: Session = Depends(get_db)):
    """Validate a Qari referral code for public registration."""
    normalized_code = _normalize_referral_code(code)
    qari = _find_valid_qari_by_referral_code(db, normalized_code)

    if not qari:
        return {"valid": False}

    return {
        "valid": True,
        "referralCode": normalized_code,
        "qariName": qari.full_name or qari.email,
    }


def _set_new_otp(user: User, otp_code: str, now: datetime, resend_count: int = 0):
    """Attach a fresh OTP challenge to a user record."""
    user.otp_code_hash = _hash_otp(user.email, otp_code)
    user.otp_expires_at = now + timedelta(minutes=OTP_EXPIRY_MINUTES)
    user.otp_consumed_at = None
    user.otp_attempt_count = 0
    user.otp_last_sent_at = now
    user.otp_resend_count = resend_count


def _set_password_reset_otp(user: User, otp_code: str, now: datetime, resend_count: int = 0):
    user.password_reset_otp_hash = _hash_password_reset_otp(user.email, otp_code)
    user.password_reset_expires_at = now + timedelta(minutes=OTP_EXPIRY_MINUTES)
    user.password_reset_consumed_at = None
    user.password_reset_attempt_count = 0
    user.password_reset_last_sent_at = now
    user.password_reset_resend_count = resend_count


def _invitation_hash(email: str, token: str) -> str:
    message = f"invite:{_normalize_email(email)}:{token}".encode("utf-8")
    return "invite:" + hmac.new(SECRET_KEY.encode("utf-8"), message, hashlib.sha256).hexdigest()


def _invitation_frontend_url() -> str:
    """Require an explicit frontend for staging; never send staging links to production."""
    environment = (os.getenv("RAILWAY_ENVIRONMENT_NAME") or os.getenv("ENVIRONMENT") or "").strip().lower()
    configured = (os.getenv("INVITATION_FRONTEND_URL") or "").strip().rstrip("/")
    if not configured and environment in {"staging", "development", "dev", "test", "testing"}:
        raise RuntimeError("INVITATION_FRONTEND_URL must be configured for non-production invitations")
    frontend = configured or "https://tarannum.ai"
    parsed = urlsplit(frontend)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise RuntimeError("INVITATION_FRONTEND_URL must be an HTTPS origin")
    if environment in {"staging", "development", "dev", "test", "testing"} and parsed.hostname in {"tarannum.ai", "www.tarannum.ai"}:
        raise RuntimeError("Non-production invitations cannot point to production")
    return frontend


def _send_invitation_email(email: str, full_name: str, token: str):
    config = _email_config()
    api_key = os.getenv("RESEND_API_KEY")
    if not api_key or not config["from"]:
        raise RuntimeError("Email service is not configured")
    link = f"{_invitation_frontend_url()}/activate-account#email={quote(email, safe='')}&token={quote(token, safe='')}"
    body = (
        f"<p>Assalamualaikum {html.escape(full_name)},</p>"
        "<p>Anda dijemput mengaktifkan akaun Tarannum.ai bagi latihan Kursus Profesional Azan.</p>"
        f'<p><a href="{html.escape(link, quote=True)}">Aktifkan Akaun Tarannum.ai</a></p>'
        "<p>Tetapkan kata laluan anda sendiri. Pautan ini sah selama 48 jam dan hanya boleh digunakan sekali.</p>"
        "<p>Jika anda tidak menjangka jemputan ini, abaikan e-mel ini.</p>"
        "<p>Tarannum.ai</p>"
    )
    payload = {"from": config["from"], "to": [email], "subject": "Jemputan mengaktifkan akaun Tarannum.ai", "html": body}
    if config["reply_to"]:
        payload["reply_to"] = config["reply_to"]
    req = request.Request("https://api.resend.com/emails", data=json.dumps(payload).encode("utf-8"),
                          headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json",
                                   "Accept": "application/json", "User-Agent": "TarannumAI/1.0 (+https://tarannum.ai)"}, method="POST")
    try:
        with request.urlopen(req, timeout=15) as response:
            if response.status >= 400:
                raise RuntimeError("Email provider rejected invitation")
    except Exception as exc:
        # Do not log provider response or invitation URL, both may contain secrets.
        raise RuntimeError("Invitation email could not be sent") from exc


@router.post("/admin/invitations")
def create_invitation(payload: InvitationRequest, current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    """Invite a new participant, or resend an invitation for a pending account only."""
    email = _normalize_email(payload.email)
    full_name = _normalize_full_name(payload.full_name)
    if not full_name:
        raise HTTPException(status_code=400, detail="Nama peserta diperlukan.")
    user = db.query(User).filter(func.lower(User.email) == email).with_for_update().first()
    if user:
        if user.hashed_password or user.email_verified or not (user.password_reset_otp_hash or "").startswith("invite:"):
            raise HTTPException(status_code=409, detail="Akaun e-mel ini sudah wujud; tiada perubahan dibuat.")
    else:
        user = User(email=email, full_name=full_name, hashed_password=None, role=UserRole.STUDENT,
                    account_type="student", is_active=True, is_approved=True,
                    admin_provisioned=False, email_verified=False)
        db.add(user)
        db.flush()
    invitation = db.query(AccountInvitation).filter(AccountInvitation.user_id == user.id).first()
    if not invitation:
        invitation = AccountInvitation(user_id=user.id)
        db.add(invitation)
    invitation.status = "pending"
    token = secrets.token_urlsafe(32)
    user.password_reset_otp_hash = _invitation_hash(email, token)
    user.password_reset_expires_at = datetime.utcnow() + timedelta(hours=48)
    user.password_reset_consumed_at = None
    user.password_reset_attempt_count = 0
    db.commit()
    try:
        _send_invitation_email(email, full_name, token)
    except RuntimeError:
        db.query(AccountInvitation).filter(AccountInvitation.user_id == user.id, AccountInvitation.status == "pending").update({AccountInvitation.status: "failed"}, synchronize_session=False)
        db.commit()
        logger.warning("Invitation email failed for %s", email)
        raise HTTPException(status_code=502, detail="Jemputan belum berjaya dihantar. Sila cuba hantar semula.")
    db.query(AccountInvitation).filter(AccountInvitation.user_id == user.id, AccountInvitation.status == "pending").update({AccountInvitation.status: "sent"}, synchronize_session=False)
    db.commit()
    return {"message": "Jemputan diterima oleh perkhidmatan e-mel. Penghantaran ke peti masuk belum disahkan."}


@router.get("/admin/invitations")
def list_invitations(current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    rows = db.query(AccountInvitation, User).join(User, AccountInvitation.user_id == User.id).order_by(AccountInvitation.created_at.desc()).limit(500).all()
    return [{"email": user.email, "full_name": user.full_name, "status": invitation.status,
             "updated_at": invitation.updated_at.isoformat() if invitation.updated_at else None}
            for invitation, user in rows]


@router.post("/activate-invitation", response_model=MessageResponse)
def activate_invitation(payload: InvitationActivation, db: Session = Depends(get_db)):
    """Consume the invitation only after the participant sets their own password."""
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="Kata laluan tidak sepadan.")
    _validate_new_password(payload.new_password)
    email = _normalize_email(payload.email)
    user = db.query(User).filter(func.lower(User.email) == email).with_for_update().first()
    now = datetime.utcnow()
    if (not user or not user.is_active or user.email_verified or user.hashed_password
            or not user.password_reset_expires_at or user.password_reset_expires_at <= now
            or user.password_reset_consumed_at or not user.password_reset_otp_hash
            or not hmac.compare_digest(user.password_reset_otp_hash, _invitation_hash(email, payload.token))):
        raise HTTPException(status_code=400, detail="Pautan jemputan tidak sah atau telah tamat tempoh.")
    user.hashed_password = get_password_hash(payload.new_password)
    user.email_verified = True
    user.email_verified_at = now
    user.password_reset_otp_hash = None
    user.password_reset_consumed_at = now
    invitation = db.query(AccountInvitation).filter(AccountInvitation.user_id == user.id).first()
    if invitation:
        invitation.status = "activated"
    db.commit()
    return {"message": "Akaun berjaya diaktifkan. Anda boleh log masuk."}


@router.post("/register", response_model=UserResponse)
def register(
    user_data: UserRegister,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Register a new user."""
    try:
        # Validate password requirements
        password = user_data.password
        
        # Check minimum length
        if len(password) < 8:
            raise HTTPException(
                status_code=400,
                detail="Password must be at least 8 characters long"
            )
        
        # Check maximum length (72 characters to avoid bcrypt issues)
        if len(password) > 72:
            raise HTTPException(
                status_code=400,
                detail="Password must be 72 characters or less"
            )
        
        # Check for required character types
        has_uppercase = any(c.isupper() for c in password)
        has_lowercase = any(c.islower() for c in password)
        has_number = any(c.isdigit() for c in password)
        has_special = any(c in "!@#$%^&*()_+-=[]{}|;:,.<>?" for c in password)
        
        if not has_uppercase:
            raise HTTPException(
                status_code=400,
                detail="Password must contain at least one uppercase letter"
            )
        if not has_lowercase:
            raise HTTPException(
                status_code=400,
                detail="Password must contain at least one lowercase letter"
            )
        if not has_number:
            raise HTTPException(
                status_code=400,
                detail="Password must contain at least one number"
            )
        if not has_special:
            raise HTTPException(
                status_code=400,
                detail="Password must contain at least one special character (!@#$%^&*()_+-=[]{}|;:,.<>?)"
            )
        
        normalized_email = _normalize_email(user_data.email)

        # Check if user already exists
        existing_user = get_user_by_email(db, normalized_email)
        if existing_user:
            raise HTTPException(
                status_code=400,
                detail="Email already registered"
            )
        
        account_type = (user_data.account_type or user_data.role or "student").strip().lower()
        if account_type not in {"student", "qari", "mentor", "guardian"}:
            raise HTTPException(
                status_code=403,
                detail="Invalid account type."
            )
        technical_role = "student" if account_type == "student" else "qari"
        
        # Set approval status based on role
        # Students: approved immediately (no admin approval needed)
        # Qaris: require admin approval
        if technical_role == "student":
            is_approved = True  # Students don't need approval
        elif technical_role == "qari":
            is_approved = False  # Qaris need admin approval
        else:
            is_approved = False  # Default to False for safety
        
        # Create new user
        try:
            hashed_password = get_password_hash(user_data.password)
        except ValueError as e:
            # Handle password hashing errors with user-friendly messages
            error_msg = str(e)
            raise HTTPException(
                status_code=400,
                detail=error_msg
            )
        ic_number = user_data.ic_number.strip() if user_data.ic_number else None
        address = user_data.address.strip() if user_data.address else None
        pending_referral_code = None
        if technical_role == "student":
            normalized_referral_code = _normalize_referral_code(user_data.referral_code)
            if normalized_referral_code and _find_valid_qari_by_referral_code(db, normalized_referral_code):
                pending_referral_code = normalized_referral_code

        now = datetime.utcnow()
        otp_code = _generate_otp()

        new_user = User(
            email=normalized_email,
            hashed_password=hashed_password,
            role=technical_role,
            account_type=account_type,
            full_name=_normalize_full_name(user_data.full_name),
            ic_number=ic_number or None,
            address=address or None,
            is_active=True,
            is_approved=is_approved,
            email_verified=False,
            email_verified_at=None,
            pending_referral_code=pending_referral_code,
        )
        _set_new_otp(new_user, otp_code, now, resend_count=0)

        db.add(new_user)
        db.flush()
        if user_data.course_registration_token:
            course_registration = db.query(PromotionRegistration).filter(
                PromotionRegistration.public_token == user_data.course_registration_token,
                PromotionRegistration.email == normalized_email,
                PromotionRegistration.status.in_(["paid", "account_linked", "attended"]),
            ).with_for_update().first()
            if not course_registration:
                raise HTTPException(status_code=400, detail="Paid course registration not found for this email")
            course_registration.user_id = new_user.id
            course_registration.status = "account_linked"
        db.commit()
        db.refresh(new_user)
        background_tasks.add_task(_send_verification_email_background, normalized_email, otp_code)
        
        logger.info(f"New user registered: {new_user.email} (role: {new_user.role})")
        
        return {
            "id": str(new_user.id),
            "email": new_user.email,
            "role": new_user.role,
            "account_type": new_user.account_type,
            "full_name": new_user.full_name,
            "is_active": new_user.is_active,
            "is_approved": new_user.is_approved,
            "created_at": new_user.created_at.isoformat() if new_user.created_at else "",
            "last_login": new_user.last_login.isoformat() if new_user.last_login else None
        }
        
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Error registering user: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/login", response_model=Token)
def login(credentials: UserLogin, db: Session = Depends(get_db)):
    """Login and get access token."""
    try:
        normalized_email = _normalize_email(credentials.email)
        # First check if user exists and verify password to give specific error messages
        existing_user = get_user_by_email(db, normalized_email)
        user = None
        
        if existing_user:
            # User exists, check password
            if existing_user.hashed_password and verify_password(credentials.password, existing_user.hashed_password):
                role_value = _role_value(existing_user.role)
                if (role_value != UserRole.ADMIN.value
                        and not existing_user.email_verified
                        and not existing_user.admin_provisioned):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Please verify your email before logging in.",
                        headers={"WWW-Authenticate": "Bearer"},
                    )
                # Password is correct, check if user needs approval (both students and qaris)
                if role_value == UserRole.STUDENT.value and not existing_user.is_approved:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Your account is pending admin approval. Please wait for approval before logging in.",
                        headers={"WWW-Authenticate": "Bearer"},
                    )
                elif role_value == UserRole.QARI.value and not existing_user.is_approved:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail="Your account is pending admin approval. Please wait for approval before logging in.",
                        headers={"WWW-Authenticate": "Bearer"},
                    )
                # Password correct and approved, proceed with authentication
                user = authenticate_user(db, normalized_email, credentials.password)
            else:
                # Password incorrect
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Incorrect email or password",
                    headers={"WWW-Authenticate": "Bearer"},
                )
        else:
            # User doesn't exist
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect email or password",
                headers={"WWW-Authenticate": "Bearer"},
            )
        
        if not user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect email or password",
                headers={"WWW-Authenticate": "Bearer"},
            )
        
        access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
        access_token = create_access_token(
            data={"sub": str(user.id), "email": user.email, "role": user.role, "auth_version": user.auth_version or 0},
            expires_delta=access_token_expires
        )
        
        logger.info(f"User logged in: {user.email}")
        
        return {
            "access_token": access_token,
            "token_type": "bearer",
            "user_id": str(user.id),
            "email": user.email,
            "role": user.role,
            "full_name": user.full_name
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error during login: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


def _manual_verification_requires_login(user: User, db: Session) -> bool:
    if user.email_verified or not user.admin_provisioned:
        return False
    invitation = db.query(AccountInvitation).filter(AccountInvitation.user_id == user.id).first()
    return bool(invitation and invitation.status == "admin_provisioned")


@router.post("/verify-email", response_model=MessageResponse)
def verify_email(payload: VerifyEmailRequest, db: Session = Depends(get_db),
                 current_user: Optional[User] = Depends(get_current_user_optional)):
    """Verify a user's email address using a one-time OTP."""
    normalized_email = _normalize_email(payload.email)
    otp_code = payload.otp_code.strip()

    if not otp_code.isdigit() or len(otp_code) != 6:
        raise HTTPException(status_code=400, detail="Invalid OTP.")

    user = get_user_by_email(db, normalized_email)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    if _manual_verification_requires_login(user, db) and (not current_user or getattr(current_user, "id", None) != user.id):
        raise HTTPException(status_code=403, detail="Log masuk ke akaun ini untuk mengesahkan e-mel.")

    if user.email_verified:
        _assign_verified_student_to_referral_qari(user, db)
        db.commit()
        return {"message": "Email verified successfully."}

    now = datetime.utcnow()
    if not user.otp_code_hash or not user.otp_expires_at or user.otp_consumed_at:
        raise HTTPException(status_code=400, detail="OTP expired. Please request a new OTP.")

    if user.otp_expires_at < now:
        raise HTTPException(status_code=400, detail="OTP expired. Please request a new OTP.")

    if (user.otp_attempt_count or 0) >= OTP_MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="Too many invalid OTP attempts. Please request a new OTP.")

    expected_hash = _hash_otp(normalized_email, otp_code)
    if not hmac.compare_digest(user.otp_code_hash, expected_hash):
        user.otp_attempt_count = (user.otp_attempt_count or 0) + 1
        db.commit()
        raise HTTPException(status_code=400, detail="Invalid OTP.")

    user.email_verified = True
    user.email_verified_at = now
    user.otp_consumed_at = now
    user.otp_attempt_count = 0
    _assign_verified_student_to_referral_qari(user, db)
    db.commit()

    return {"message": "Email verified successfully."}


@router.post("/resend-otp", response_model=MessageResponse)
def resend_otp(payload: ResendOtpRequest, db: Session = Depends(get_db),
               current_user: Optional[User] = Depends(get_current_user_optional)):
    """Resend an email verification OTP with cooldown and resend limits."""
    normalized_email = _normalize_email(payload.email)
    user = get_user_by_email(db, normalized_email)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    if _manual_verification_requires_login(user, db) and (not current_user or getattr(current_user, "id", None) != user.id):
        raise HTTPException(status_code=403, detail="Log masuk ke akaun ini untuk mengesahkan e-mel.")

    if user.email_verified:
        return {"message": "Email verified successfully."}

    now = datetime.utcnow()
    if user.otp_last_sent_at:
        cooldown_until = user.otp_last_sent_at + timedelta(seconds=OTP_RESEND_COOLDOWN_SECONDS)
        if cooldown_until > now:
            raise HTTPException(status_code=429, detail="You may request a new OTP after 60 seconds.")

    otp_still_valid = bool(user.otp_expires_at and user.otp_expires_at > now)
    current_resend_count = user.otp_resend_count or 0
    if otp_still_valid and current_resend_count >= OTP_MAX_RESENDS:
        raise HTTPException(status_code=429, detail="Too many OTP resend requests. Please try again later.")

    otp_code = _generate_otp()
    next_resend_count = current_resend_count + 1 if otp_still_valid else 1
    _set_new_otp(user, otp_code, now, resend_count=next_resend_count)

    try:
        _send_verification_email(normalized_email, otp_code)
    except RuntimeError as e:
        db.rollback()
        raise HTTPException(status_code=502, detail=str(e))

    db.commit()
    return {"message": "OTP has been sent to your email."}


@router.post("/forgot-password", response_model=MessageResponse)
def request_password_reset(
    payload: PasswordResetRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Create a password-recovery challenge without revealing account existence."""
    public_message = "If the email is registered, a password reset code has been sent."
    normalized_email = _normalize_email(payload.email)
    user = get_user_by_email(db, normalized_email)

    # Admin-created participant accounts may not have completed public email
    # verification. They can already sign in, so they must also be able to use
    # the password-recovery flow.
    if (
        not user
        or not user.is_active
        or (not user.email_verified and not user.admin_provisioned)
    ):
        return {"message": public_message}

    # A manual activation explicitly did not establish mailbox ownership. Do
    # not allow that unverified address to take over the provisioned account.
    if user.admin_provisioned and not user.email_verified:
        invitation = db.query(AccountInvitation).filter(AccountInvitation.user_id == user.id).first()
        if invitation and invitation.status == "admin_provisioned":
            return {"message": public_message}

    now = datetime.utcnow()
    if user.password_reset_last_sent_at:
        cooldown_until = user.password_reset_last_sent_at + timedelta(seconds=OTP_RESEND_COOLDOWN_SECONDS)
        if cooldown_until > now:
            return {"message": public_message}

    challenge_still_valid = bool(
        user.password_reset_expires_at and user.password_reset_expires_at > now
    )
    current_resend_count = user.password_reset_resend_count or 0
    if challenge_still_valid and current_resend_count >= OTP_MAX_RESENDS:
        return {"message": public_message}

    otp_code = _generate_otp()
    next_resend_count = current_resend_count + 1 if challenge_still_valid else 0
    _set_password_reset_otp(user, otp_code, now, resend_count=next_resend_count)
    db.commit()
    background_tasks.add_task(
        _send_verification_email_background,
        normalized_email,
        otp_code,
        "password_reset",
    )
    logger.info("Password reset challenge requested for %s", normalized_email)
    return {"message": public_message}


@router.post("/reset-password", response_model=MessageResponse)
def reset_password(payload: PasswordResetConfirmRequest, db: Session = Depends(get_db)):
    """Consume a valid recovery OTP and set a new password."""
    normalized_email = _normalize_email(payload.email)
    otp_code = payload.otp_code.strip()
    if not otp_code.isdigit() or len(otp_code) != 6:
        raise HTTPException(status_code=400, detail="Invalid or expired reset code.")
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match.")
    _validate_new_password(payload.new_password)

    user = get_user_by_email(db, normalized_email)
    now = datetime.utcnow()
    invalid_challenge = (
        not user
        or not user.is_active
        or not user.password_reset_otp_hash
        or not user.password_reset_expires_at
        or user.password_reset_consumed_at is not None
        or user.password_reset_expires_at < now
    )
    if invalid_challenge:
        raise HTTPException(status_code=400, detail="Invalid or expired reset code.")

    if (user.password_reset_attempt_count or 0) >= OTP_MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="Too many invalid attempts. Request a new reset code.")

    expected_hash = _hash_password_reset_otp(normalized_email, otp_code)
    if not hmac.compare_digest(user.password_reset_otp_hash, expected_hash):
        user.password_reset_attempt_count = (user.password_reset_attempt_count or 0) + 1
        db.commit()
        raise HTTPException(status_code=400, detail="Invalid or expired reset code.")

    user.hashed_password = get_password_hash(payload.new_password)
    user.auth_version = (user.auth_version or 0) + 1
    user.password_reset_consumed_at = now
    user.password_reset_attempt_count = 0
    db.commit()
    logger.info("Password reset completed for %s", normalized_email)
    return {"message": "Password reset successfully. You may now sign in."}


@router.post('/confirm-email-change', response_model=MessageResponse)
def confirm_email_change(payload: EmailChangeConfirmation, db: Session = Depends(get_db)):
    """Apply a pending change only after proving access to the new mailbox."""
    from sqlalchemy.exc import IntegrityError
    email = _normalize_email(str(payload.email))
    code = payload.otp_code.strip()
    if len(code) != 6 or not code.isdigit():
        raise HTTPException(400, 'Kod tidak sah atau telah tamat.')
    pending = db.query(PendingEmailChange).filter(PendingEmailChange.new_email == email).with_for_update().first()
    now = datetime.utcnow()
    if not pending or pending.expires_at <= now or pending.attempts >= OTP_MAX_ATTEMPTS:
        raise HTTPException(400, 'Kod tidak sah atau telah tamat.')
    user = db.query(User).filter(User.id == pending.user_id).with_for_update().first()
    if not user or not user.is_active or _normalize_email(user.email) != _normalize_email(pending.old_email):
        raise HTTPException(409, 'Permintaan ini tidak lagi sah.')
    if not hmac.compare_digest(pending.otp_hash, _hash_email_change_otp(email, code)):
        pending.attempts += 1
        db.commit()
        raise HTTPException(400, 'Kod tidak sah atau telah tamat.')
    if db.query(User.id).filter(func.lower(User.email) == email).first():
        raise HTTPException(409, 'E-mel ini sudah digunakan.')
    old_email = user.email
    user.email = email
    user.email_verified = True
    user.email_verified_at = now
    user.auth_version = (user.auth_version or 0) + 1
    user.password_reset_otp_hash = None
    user.password_reset_expires_at = None
    user.password_reset_consumed_at = now
    user.otp_code_hash = None
    user.otp_expires_at = None
    user.otp_consumed_at = now
    db.add(AuditLog(action='confirm_email_change', entity_type='user', entity_id=str(user.id),
                    user_id=user.id, old_values={'email': old_email}, new_values={'email': email}))
    db.delete(pending)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, 'E-mel ini sudah digunakan.')
    return {'message': 'E-mel baharu telah disahkan. Sila log masuk dengan e-mel baharu.'}


@router.get("/me", response_model=UserResponse)
async def get_current_user_info(current_user: User = Depends(get_current_active_user)):
    """Get current user information."""
    return {
        "id": str(current_user.id),
        "email": current_user.email,
        "role": current_user.role,
        "full_name": current_user.full_name,
        "ic_number": current_user.ic_number,
        "address": current_user.address,
        "phone_number": getattr(current_user, "phone_number", None),
        "avatar_path": getattr(current_user, "avatar_path", None),
        "avatar_url": _get_avatar_url(getattr(current_user, "avatar_path", None)),
        "organization": getattr(current_user, "organization", None),
        "job_title": getattr(current_user, "job_title", None),
        "state": getattr(current_user, "state", None),
        "bio": getattr(current_user, "bio", None),
        "maqam_specialization": getattr(current_user, "maqam_specialization", None),
        "is_active": current_user.is_active,
        "is_approved": current_user.is_approved,
        "created_at": current_user.created_at.isoformat() if current_user.created_at else "",
        "last_login": current_user.last_login.isoformat() if current_user.last_login else None
    }


@router.get("/me/profile")
async def get_my_profile(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Get the authenticated student or Qari profile details."""
    _ensure_profile_user(current_user)
    return _profile_payload(current_user, db)


@router.put("/me/profile")
async def update_my_profile(
    payload: UserProfileUpdate,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Update safe profile fields for student and Qari users."""
    _ensure_profile_user(current_user)
    role = _role_value(current_user.role)

    if payload.full_name is not None:
        current_user.full_name = _normalize_full_name(payload.full_name)
    if role == UserRole.STUDENT.value and payload.ic_number is not None:
        current_user.ic_number = _clean_optional_text(payload.ic_number)
    if role == UserRole.STUDENT.value and payload.address is not None:
        current_user.address = _clean_optional_text(payload.address)
    if payload.phone_number is not None:
        current_user.phone_number = _clean_optional_text(payload.phone_number)
    if role == UserRole.QARI.value:
        if payload.organization is not None:
            current_user.organization = _clean_optional_text(payload.organization)
        if payload.job_title is not None:
            current_user.job_title = _clean_optional_text(payload.job_title)
        if payload.state is not None:
            current_user.state = _clean_optional_text(payload.state)
        if payload.bio is not None:
            current_user.bio = _clean_optional_text(payload.bio)
        if payload.maqam_specialization is not None:
            current_user.maqam_specialization = _clean_optional_text(payload.maqam_specialization)

    db.commit()
    db.refresh(current_user)
    return _profile_payload(current_user, db)


@router.post("/me/avatar")
async def upload_my_avatar(
    avatar: UploadFile = File(...),
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Upload or replace the authenticated student or Qari profile avatar."""
    _ensure_profile_user(current_user)

    allowed_types = {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
    }
    max_size = 3 * 1024 * 1024
    content_type = (avatar.content_type or "").lower()
    if content_type not in allowed_types:
        raise HTTPException(status_code=400, detail="Avatar must be JPG, PNG, or WEBP.")

    data = await avatar.read()
    if len(data) > max_size:
        raise HTTPException(status_code=400, detail="Avatar image must be 3MB or smaller.")
    if not data:
        raise HTTPException(status_code=400, detail="Avatar file is empty.")

    suffix = allowed_types[content_type]
    role_prefix = "qari" if _role_value(current_user.role) == UserRole.QARI.value else "student"
    remote_path = f"{role_prefix}/{current_user.id}/profile/avatar/avatar-{uuid.uuid4().hex}{suffix}"
    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(data)
            temp_path = Path(tmp.name)

        from cloud_storage import cloud_storage

        old_avatar_path = getattr(current_user, "avatar_path", None)
        cloud_storage.upload_file(temp_path, remote_path)
        current_user.avatar_path = remote_path
        db.commit()
        db.refresh(current_user)

        if old_avatar_path and old_avatar_path != remote_path:
            try:
                cloud_storage.delete_file(old_avatar_path)
            except Exception as exc:
                logger.warning("Unable to delete old profile avatar: %s", exc)

        return {
            "message": "Avatar uploaded successfully.",
            "avatar_path": current_user.avatar_path,
            "avatar_url": _get_avatar_url(current_user.avatar_path),
        }
    except HTTPException:
        raise
    except Exception as exc:
        db.rollback()
        logger.error("Profile avatar upload failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to upload avatar.")
    finally:
        if temp_path and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


@router.delete("/me/avatar")
async def delete_my_avatar(
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Remove the authenticated student or Qari profile avatar."""
    _ensure_profile_user(current_user)
    avatar_path = getattr(current_user, "avatar_path", None)

    if avatar_path:
        try:
            from cloud_storage import cloud_storage
            cloud_storage.delete_file(avatar_path)
        except Exception as exc:
            logger.warning("Unable to delete profile avatar from storage: %s", exc)

    current_user.avatar_path = None
    db.commit()
    return {"message": "Avatar removed successfully."}


@router.post("/me/change-password")
async def change_my_password(
    payload: ChangePasswordRequest,
    current_user: User = Depends(get_current_active_user),
    db: Session = Depends(get_db),
):
    """Change the authenticated student or Qari password after verifying the current password."""
    _ensure_profile_user(current_user)

    if not current_user.hashed_password or not verify_password(payload.current_password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="New password and confirmation do not match.")
    if len(payload.new_password) < 8:
        raise HTTPException(status_code=400, detail="New password must be at least 8 characters.")
    if verify_password(payload.new_password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="New password must be different from current password.")

    current_user.hashed_password = get_password_hash(payload.new_password)
    db.commit()
    return {"message": "Password changed successfully."}
