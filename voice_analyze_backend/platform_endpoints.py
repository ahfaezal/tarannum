"""
Platform endpoints for Qari, Student, and Admin functionality.
"""
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Request, Query, BackgroundTasks, Response
from sqlalchemy.orm import Session
from sqlalchemy import func, and_, or_, case, desc
from pydantic import BaseModel, EmailStr
from datetime import datetime, timezone, timedelta
from typing import Optional, List
from uuid import UUID
from database import (
    AnalysisResult, QariContent, Reference, StudentQariRelationship,
    TrainingChallenge, TrainingChallengeParticipant, User, UserRole,
    UserSession, StudentActivityEvent, StudentProgress, get_db,
    AuditLog, AccountInvitation, PendingEmailChange, Course, CourseEnrollment, QariBankAccount, QariEarning, QariWithdrawal,
)
from auth import (
    get_current_user, get_current_admin_user, get_current_qari_user,
    get_current_student_user, require_registered_user, get_current_user_optional, verify_password
)
from qari_service import qari_service
from progress_service import progress_service
from db_reference_library import db_reference_library
from db_session_service import db_session_service
from selected_recording_service import selected_recording_service
from subscription_service import subscription_service
import logging

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/platform", tags=["platform"])


def _generate_unique_referral_code(db: Session) -> str:
    """Generate a unique Qari referral code."""
    import secrets
    import string

    code_length = 8
    while True:
        code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(code_length))
        existing = db.query(User).filter(User.referral_code == code).first()
        if not existing:
            return code


def _ensure_qari_referral_code(qari: User, db: Session) -> str:
    """Ensure an approved Qari has a referral code."""
    if not qari.referral_code:
        qari.referral_code = _generate_unique_referral_code(db)
        db.commit()
        db.refresh(qari)
    return qari.referral_code


def _normalize_full_name(name: Optional[str]) -> Optional[str]:
    """Store display names consistently in uppercase."""
    if not name:
        return None
    cleaned = " ".join(name.strip().split())
    return cleaned.upper() if cleaned else None


# Request Models
class AssignQariRequest(BaseModel):
    qari_id: str
    referral_code: Optional[str] = None


class QariBankAccountRequest(BaseModel):
    account_holder_name: str
    bank_name: str
    account_number: str
    current_password: str


class QariWithdrawalRequest(BaseModel):
    amount_cents: int


class AdminWithdrawalUpdate(BaseModel):
    status: str
    payment_reference: Optional[str] = None
    admin_notes: Optional[str] = None


class QariContentRequest(BaseModel):
    reference_id: str
    surah_number: Optional[int] = None
    surah_name: Optional[str] = None
    ayah_number: Optional[int] = None
    maqam: Optional[str] = None
    visibility_status: str = "students_only"


class UpdateQariContentRequest(BaseModel):
    reference_title: Optional[str] = None
    surah_number: Optional[int] = None
    surah_name: Optional[str] = None
    ayah_number: Optional[int] = None
    maqam: Optional[str] = None
    visibility_status: Optional[str] = None
    public_demo_approved: Optional[bool] = None


QARI_CONTENT_VISIBILITY = {"draft", "students_only", "public_demo", "inactive"}


def _validate_content_visibility(value: Optional[str]):
    if value is not None and value not in QARI_CONTENT_VISIBILITY:
        raise HTTPException(status_code=400, detail="Invalid content visibility status")


class StudentActivityEventRequest(BaseModel):
    event_type: str
    reference_id: Optional[str] = None
    session_id: Optional[str] = None
    duration_seconds: Optional[float] = None
    playback_position: Optional[float] = None
    metadata: Optional[dict] = None
    occurred_at: Optional[datetime] = None


class TrainingChallengeCreateRequest(BaseModel):
    title: str
    reference_id: str
    student_ids: List[str]
    start_at: datetime
    end_at: datetime
    course_id: Optional[UUID] = None


class TrainingChallengeStatusRequest(BaseModel):
    status: str


class TrainingChallengeParticipantsRequest(BaseModel):
    student_ids: List[str]


def _challenge_status(challenge: TrainingChallenge, now: Optional[datetime] = None) -> str:
    current = now or datetime.utcnow()
    if challenge.status == "cancelled":
        return "cancelled"
    if current < challenge.start_at:
        return "scheduled"
    if current > challenge.end_at:
        return "completed"
    return "active"


def _challenge_payload(challenge: TrainingChallenge, participant_count: int = 0) -> dict:
    return {
        "id": str(challenge.id),
        "course_id": str(challenge.course_id) if challenge.course_id else None,
        "title": challenge.title,
        "reference_id": challenge.reference_id,
        "reference_title": challenge.reference.title if challenge.reference else None,
        "start_at": challenge.start_at.isoformat(),
        "end_at": challenge.end_at.isoformat(),
        "status": _challenge_status(challenge),
        "participant_count": participant_count,
        "created_at": challenge.created_at.isoformat() if challenge.created_at else None,
    }


# Qari Endpoints
@router.post("/qari/content")
async def add_qari_content(
    content: QariContentRequest,
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db)
):
    """Add content to Qari's library."""
    try:
        _validate_content_visibility(content.visibility_status)
        qari_content = qari_service.add_content_to_qari(
            qari_id=str(current_user.id),
            reference_id=content.reference_id,
            surah_number=content.surah_number,
            surah_name=content.surah_name,
            ayah_number=content.ayah_number,
            maqam=content.maqam,
            visibility_status=content.visibility_status,
            db=db
        )
        return {"success": True, "content_id": str(qari_content.id)}
    except Exception as e:
        logger.error(f"Error adding Qari content: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/qari/content")
async def get_qari_content(
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db)
):
    """Get Qari's content library."""
    try:
        content = qari_service.get_qari_content(str(current_user.id), db=db)
        return {"content": content, "count": len(content)}
    except Exception as e:
        logger.error(f"Error getting Qari content: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


def _get_admin_managed_qari(qari_id: str, db: Session) -> User:
    try:
        qari_uuid = UUID(qari_id) if isinstance(qari_id, str) else qari_id
    except (ValueError, AttributeError):
        raise HTTPException(status_code=404, detail="Qari not found")

    qari = db.query(User).filter(User.id == qari_uuid).first()
    if not qari or qari.role != UserRole.QARI:
        raise HTTPException(status_code=404, detail="Qari not found")
    return qari


@router.get("/admin/qari/{qari_id}/content")
async def get_admin_qari_content(
    qari_id: str,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Admin: get a selected Qari's content library."""
    try:
        qari = _get_admin_managed_qari(qari_id, db)
        content = qari_service.get_qari_content(str(qari.id), db=db)
        return {
            "content": content,
            "count": len(content),
            "qari": {
                "id": str(qari.id),
                "email": qari.email,
                "full_name": qari.full_name,
                "is_approved": qari.is_approved,
                "is_active": qari.is_active,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting admin-managed Qari content: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/admin/qari/{qari_id}/content/{content_id}")
async def update_admin_qari_content(
    qari_id: str,
    content_id: str,
    content: UpdateQariContentRequest,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Admin: update selected Qari content metadata."""
    try:
        _validate_content_visibility(content.visibility_status)
        qari = _get_admin_managed_qari(qari_id, db)
        qari_content = qari_service.update_qari_content(
            content_id=content_id,
            qari_id=str(qari.id),
            reference_title=content.reference_title,
            surah_number=content.surah_number,
            surah_name=content.surah_name,
            ayah_number=content.ayah_number,
            maqam=content.maqam,
            visibility_status=content.visibility_status,
            public_demo_approved=content.public_demo_approved,
            public_demo_approved_by=current_user.id,
            db=db
        )
        return {"success": True, "content_id": str(qari_content.id)}
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error updating admin-managed Qari content: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/admin/qari/{qari_id}/content/{content_id}")
async def delete_admin_qari_content(
    qari_id: str,
    content_id: str,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Admin: remove content from selected Qari's library."""
    try:
        qari = _get_admin_managed_qari(qari_id, db)
        qari_service.delete_qari_content(
            content_id=content_id,
            qari_id=str(qari.id),
            db=db
        )
        return {"success": True, "message": "Content removed from Qari library"}
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error deleting admin-managed Qari content: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/qari/content/{content_id}")
async def update_qari_content(
    content_id: str,
    content: UpdateQariContentRequest,
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db)
):
    """Update Qari content metadata (surah/ayah settings)."""
    try:
        _validate_content_visibility(content.visibility_status)
        if content.public_demo_approved is not None:
            raise HTTPException(status_code=403, detail="Only Admin may approve Public Demo content")
        qari_content = qari_service.update_qari_content(
            content_id=content_id,
            qari_id=str(current_user.id),
            reference_title=content.reference_title,
            surah_number=content.surah_number,
            surah_name=content.surah_name,
            ayah_number=content.ayah_number,
            maqam=content.maqam,
            visibility_status=content.visibility_status,
            db=db
        )
        return {"success": True, "content_id": str(qari_content.id)}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error updating Qari content: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/qari/content/{content_id}")
async def delete_qari_content(
    content_id: str,
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db)
):
    """Remove content from Qari's library."""
    try:
        qari_service.delete_qari_content(
            content_id=content_id,
            qari_id=str(current_user.id),
            db=db
        )
        return {"success": True, "message": "Content removed from library"}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error(f"Error deleting Qari content: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/qari/training-challenges")
def create_training_challenge(
    payload: TrainingChallengeCreateRequest,
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db),
):
    return _create_training_challenge(payload, current_user, db)


def _create_training_challenge(payload, current_user, db, admin_managed=False):
    """Create a time-bounded Training Challenge for selected assigned students."""
    title = " ".join(payload.title.strip().split())
    if not title:
        raise HTTPException(status_code=400, detail="Challenge title is required")
    start_at = payload.start_at.astimezone(timezone.utc).replace(tzinfo=None) if payload.start_at.tzinfo else payload.start_at
    end_at = payload.end_at.astimezone(timezone.utc).replace(tzinfo=None) if payload.end_at.tzinfo else payload.end_at
    if end_at <= start_at:
        raise HTTPException(status_code=400, detail="Challenge end time must be after its start time")
    if not payload.student_ids:
        raise HTTPException(status_code=400, detail="Select at least one student")

    qari_content = db.query(QariContent).filter(
        QariContent.qari_id == current_user.id,
        QariContent.reference_id == payload.reference_id,
        QariContent.is_active == True,
    ).first()
    if not qari_content:
        raise HTTPException(status_code=404, detail="Reference not found in your Content Library")

    unique_student_ids = []
    try:
        unique_student_ids = list(dict.fromkeys(UUID(student_id) for student_id in payload.student_ids))
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="One or more student identifiers are invalid")

    assigned_ids = {
        row[0] for row in db.query(StudentQariRelationship.student_id).filter(
            StudentQariRelationship.qari_id == current_user.id,
            StudentQariRelationship.student_id.in_(unique_student_ids),
            StudentQariRelationship.is_active == True,
        ).all()
    }
    course_id = getattr(payload, 'course_id', None)
    if course_id:
        course = db.query(Course).filter(Course.id == course_id, Course.qari_id == current_user.id).first()
        if not course or course.reference_id != payload.reference_id:
            raise HTTPException(400, 'Course and Qari reference do not match')
        course_deadline = getattr(course, "completion_deadline_at", None) or (
            course.starts_at + timedelta(days=course.completion_window_days)
        )
        if start_at < course.starts_at or end_at > course_deadline:
            raise HTTPException(400, 'Live board must be inside the course training window')
        assigned_ids = {row[0] for row in db.query(CourseEnrollment.student_id).join(
            User, User.id == CourseEnrollment.student_id).filter(
            CourseEnrollment.course_id == course_id,
            CourseEnrollment.student_id.in_(unique_student_ids),
            User.is_active == True, User.role == 'student',
        ).all()}
    elif admin_managed:
        assigned_ids = {row[0] for row in db.query(User.id).filter(
            User.id.in_(unique_student_ids), User.role == 'student', User.is_active == True,
        ).all()}
    if len(assigned_ids) != len(unique_student_ids):
        raise HTTPException(status_code=403, detail="Every participant must be an active student assigned to this Qari")

    challenge = TrainingChallenge(
        qari_id=current_user.id,
        course_id=course_id,
        reference_id=payload.reference_id,
        title=title,
        start_at=start_at,
        end_at=end_at,
        status="scheduled",
    )
    db.add(challenge)
    db.flush()
    db.add_all([
        TrainingChallengeParticipant(challenge_id=challenge.id, student_id=student_id)
        for student_id in unique_student_ids
    ])
    db.commit()
    db.refresh(challenge)
    return _challenge_payload(challenge, len(unique_student_ids))


@router.get("/qari/training-challenges")
def list_qari_training_challenges(
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db),
):
    rows = db.query(
        TrainingChallenge,
        func.count(TrainingChallengeParticipant.id).label("participant_count"),
    ).outerjoin(
        TrainingChallengeParticipant,
        TrainingChallengeParticipant.challenge_id == TrainingChallenge.id,
    ).filter(
        TrainingChallenge.qari_id == current_user.id,
    ).group_by(TrainingChallenge.id).order_by(TrainingChallenge.created_at.desc()).all()
    challenges = [_challenge_payload(item, count) for item, count in rows]
    return {"challenges": challenges, "count": len(challenges)}


@router.put("/qari/training-challenges/{challenge_id}/status")
def update_training_challenge_status(
    challenge_id: UUID,
    payload: TrainingChallengeStatusRequest,
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db),
):
    if payload.status not in {"scheduled", "cancelled"}:
        raise HTTPException(status_code=400, detail="Status must be scheduled or cancelled")
    challenge = db.query(TrainingChallenge).filter(
        TrainingChallenge.id == challenge_id,
        TrainingChallenge.qari_id == current_user.id,
    ).first()
    if not challenge:
        raise HTTPException(status_code=404, detail="Training Challenge not found")
    challenge.status = payload.status
    db.commit()
    db.refresh(challenge)
    count = db.query(func.count(TrainingChallengeParticipant.id)).filter(
        TrainingChallengeParticipant.challenge_id == challenge.id
    ).scalar() or 0
    return _challenge_payload(challenge, count)


def _add_training_challenge_participants(
    challenge_id, payload, current_user, db, admin_managed=False, actor_id=None
):
    """Add students to an existing board without changing its scoring window."""
    challenge = db.query(TrainingChallenge).filter(
        TrainingChallenge.id == challenge_id,
        TrainingChallenge.qari_id == current_user.id,
    ).first()
    if not challenge:
        raise HTTPException(status_code=404, detail="Training Challenge not found")
    if _challenge_status(challenge) in {"completed", "cancelled"}:
        raise HTTPException(status_code=400, detail="Participants cannot be added after the board has ended")
    if not payload.student_ids:
        raise HTTPException(status_code=400, detail="Select at least one student")

    try:
        requested_ids = list(dict.fromkeys(UUID(student_id) for student_id in payload.student_ids))
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="One or more student identifiers are invalid")

    allowed_ids = set()
    if challenge.course_id:
        allowed_ids = {row[0] for row in db.query(CourseEnrollment.student_id).join(
            User, User.id == CourseEnrollment.student_id,
        ).filter(
            CourseEnrollment.course_id == challenge.course_id,
            CourseEnrollment.student_id.in_(requested_ids),
            User.role == "student",
            User.is_active == True,
        ).all()}
    elif admin_managed:
        allowed_ids = {row[0] for row in db.query(User.id).filter(
            User.id.in_(requested_ids),
            User.role == "student",
            User.is_active == True,
        ).all()}
    else:
        allowed_ids = {row[0] for row in db.query(StudentQariRelationship.student_id).filter(
            StudentQariRelationship.qari_id == current_user.id,
            StudentQariRelationship.student_id.in_(requested_ids),
            StudentQariRelationship.is_active == True,
        ).all()}
    if allowed_ids != set(requested_ids):
        raise HTTPException(status_code=403, detail="Every participant must be an active eligible student")

    existing_ids = {row[0] for row in db.query(TrainingChallengeParticipant.student_id).filter(
        TrainingChallengeParticipant.challenge_id == challenge.id,
        TrainingChallengeParticipant.student_id.in_(requested_ids),
    ).all()}
    new_ids = [student_id for student_id in requested_ids if student_id not in existing_ids]
    db.add_all([
        TrainingChallengeParticipant(challenge_id=challenge.id, student_id=student_id)
        for student_id in new_ids
    ])
    if new_ids:
        db.add(AuditLog(
            action="add_training_challenge_participants",
            entity_type="training_challenge",
            entity_id=str(challenge.id),
            user_id=actor_id or current_user.id,
            new_values={
                "student_ids": [str(student_id) for student_id in new_ids],
                "scoring_window_start": challenge.start_at.isoformat(),
                "scoring_window_end": challenge.end_at.isoformat(),
            },
        ))
    db.commit()
    total = db.query(func.count(TrainingChallengeParticipant.id)).filter(
        TrainingChallengeParticipant.challenge_id == challenge.id,
    ).scalar() or 0
    return {
        "added": len(new_ids),
        "participant_count": total,
        "challenge": _challenge_payload(challenge, total),
    }


@router.post("/qari/training-challenges/{challenge_id}/participants")
def add_training_challenge_participants(
    challenge_id: UUID,
    payload: TrainingChallengeParticipantsRequest,
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db),
):
    return _add_training_challenge_participants(challenge_id, payload, current_user, db)


@router.get("/qari/training-challenges/{challenge_id}/leaderboard")
def get_training_challenge_leaderboard(
    challenge_id: UUID,
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db),
):
    """Return the live Top 3 and an auditable score for every selected student."""
    challenge = db.query(TrainingChallenge).filter(
        TrainingChallenge.id == challenge_id,
        TrainingChallenge.qari_id == current_user.id,
    ).first()
    if not challenge:
        raise HTTPException(status_code=404, detail="Training Challenge not found")

    rows = db.query(
        UserSession.user_id,
        User.full_name,
        AnalysisResult.score,
        AnalysisResult.created_at,
    ).join(
        AnalysisResult, AnalysisResult.user_session_id == UserSession.id,
    ).join(
        User, User.id == UserSession.user_id,
    ).join(
        TrainingChallengeParticipant,
        and_(
            TrainingChallengeParticipant.challenge_id == challenge.id,
            TrainingChallengeParticipant.student_id == UserSession.user_id,
        ),
    ).filter(
        UserSession.reference_id == challenge.reference_id,
        AnalysisResult.created_at >= challenge.start_at,
        AnalysisResult.created_at <= challenge.end_at,
    ).all()

    best_by_student = {}
    for student_id, full_name, score, achieved_at in rows:
        current = best_by_student.get(student_id)
        candidate = {
            "student_id": str(student_id),
            "student_name": full_name or "Student",
            "score": round(float(score), 2),
            "achieved_at": achieved_at.isoformat() if achieved_at else None,
        }
        if current is None or candidate["score"] > current["score"] or (
            candidate["score"] == current["score"]
            and (candidate["achieved_at"] or "") < (current["achieved_at"] or "")
        ):
            best_by_student[student_id] = candidate

    leaders = sorted(
        best_by_student.values(),
        key=lambda item: (-item["score"], item["achieved_at"] or ""),
    )[:3]
    # A pre-session attempt is visible as context, never counted towards the
    # live Top 3. Limit it to the day before the challenge starts so an old
    # practice score cannot silently appear as a current course result.
    pre_session_start = challenge.start_at - timedelta(days=1)
    pre_session_rows = db.query(
        UserSession.user_id,
        AnalysisResult.score,
        AnalysisResult.created_at,
    ).join(
        AnalysisResult, AnalysisResult.user_session_id == UserSession.id,
    ).join(
        TrainingChallengeParticipant,
        and_(
            TrainingChallengeParticipant.challenge_id == challenge.id,
            TrainingChallengeParticipant.student_id == UserSession.user_id,
        ),
    ).filter(
        UserSession.reference_id == challenge.reference_id,
        AnalysisResult.created_at >= pre_session_start,
        AnalysisResult.created_at < challenge.start_at,
    ).all()
    pre_session_best = {}
    for student_id, score, achieved_at in pre_session_rows:
        candidate = {"score": round(float(score), 2), "achieved_at": achieved_at.isoformat()}
        current = pre_session_best.get(student_id)
        if current is None or candidate["score"] > current["score"]:
            pre_session_best[student_id] = candidate

    participants = db.query(
        TrainingChallengeParticipant.student_id,
        User.full_name,
    ).join(
        User, User.id == TrainingChallengeParticipant.student_id,
    ).filter(
        TrainingChallengeParticipant.challenge_id == challenge.id,
    ).all()
    participant_scores = []
    for student_id, full_name in participants:
        live = best_by_student.get(student_id)
        prior = pre_session_best.get(student_id) if live is None else None
        participant_scores.append({
            "student_id": str(student_id),
            "student_name": full_name or "Student",
            "score": live["score"] if live else prior["score"] if prior else None,
            "achieved_at": live["achieved_at"] if live else prior["achieved_at"] if prior else None,
            "score_period": "live" if live else "before_session" if prior else "none",
        })
    participant_scores.sort(key=lambda item: (
        {"live": 0, "before_session": 1, "none": 2}[item["score_period"]],
        -(item["score"] or 0),
        item["student_name"].casefold(),
    ))
    return {
        "challenge": _challenge_payload(challenge, len(best_by_student)),
        "leaders": [{**leader, "rank": index + 1} for index, leader in enumerate(leaders)],
        "participant_scores": participant_scores,
    }


@router.get('/admin/qari/{qari_id}/live-scoring-context')
def admin_live_scoring_context(qari_id: str, search: str = Query('', max_length=120),
        current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    qari = _get_admin_managed_qari(qari_id, db)
    query = db.query(User).filter(User.role == 'student', User.is_active == True)
    if search.strip():
        pattern = '%' + search.strip() + '%'
        query = query.filter(or_(User.full_name.ilike(pattern), User.email.ilike(pattern)))
    total = query.count()
    students = query.order_by(User.full_name, User.id).limit(100).all()
    return {'content': qari_service.get_qari_content(str(qari.id), db=db),
        'students': [{'student_id': str(u.id), 'student_name': u.full_name,
            'student_email': u.email, 'joined_at': '', 'last_active': ''} for u in students],
        'total': total}


@router.post('/admin/qari/{qari_id}/training-challenges')
def admin_create_training_challenge(qari_id: str, payload: TrainingChallengeCreateRequest,
        current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    qari = _get_admin_managed_qari(qari_id, db)
    result = _create_training_challenge(payload, qari, db, admin_managed=True)
    logger.info('Admin %s created live board %s for Qari %s', current_user.id, result['id'], qari.id)
    return result


@router.get('/admin/qari/{qari_id}/training-challenges')
def admin_list_training_challenges(qari_id: str,
        current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    return list_qari_training_challenges(_get_admin_managed_qari(qari_id, db), db)


@router.post('/admin/qari/{qari_id}/training-challenges/{challenge_id}/participants')
def admin_add_training_challenge_participants(qari_id: str, challenge_id: UUID,
        payload: TrainingChallengeParticipantsRequest,
        current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    qari = _get_admin_managed_qari(qari_id, db)
    result = _add_training_challenge_participants(
        challenge_id, payload, qari, db, admin_managed=True, actor_id=current_user.id
    )
    logger.info('Admin %s added %s participant(s) to board %s for Qari %s',
        current_user.id, result['added'], challenge_id, qari_id)
    return result


@router.put('/admin/qari/{qari_id}/training-challenges/{challenge_id}/status')
def admin_update_training_challenge(qari_id: str, challenge_id: UUID, payload: TrainingChallengeStatusRequest,
        current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    result = update_training_challenge_status(challenge_id, payload, _get_admin_managed_qari(qari_id, db), db)
    logger.info('Admin %s set board %s to %s for Qari %s', current_user.id, challenge_id, payload.status, qari_id)
    return result


@router.get('/admin/qari/{qari_id}/training-challenges/{challenge_id}/leaderboard')
def admin_training_challenge_leaderboard(qari_id: str, challenge_id: UUID,
        current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    return get_training_challenge_leaderboard(challenge_id, _get_admin_managed_qari(qari_id, db), db)


@router.get("/student/training-challenges")
def list_student_training_challenges(
    current_user: User = Depends(get_current_student_user),
    db: Session = Depends(get_db),
):
    rows = db.query(TrainingChallenge).join(
        TrainingChallengeParticipant,
        TrainingChallengeParticipant.challenge_id == TrainingChallenge.id,
    ).filter(
        TrainingChallengeParticipant.student_id == current_user.id,
        TrainingChallenge.status != "cancelled",
    ).order_by(TrainingChallenge.start_at.desc()).all()
    challenges = [_challenge_payload(item) for item in rows]
    return {"challenges": challenges, "count": len(challenges)}


@router.get("/qari/students")
def get_qari_students(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str = Query("", max_length=120),
    status: str = Query("all", pattern="^(all|active|inactive)$"),
    sort: str = Query("last_active", pattern="^(last_active|name|sessions|best_score)$"),
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db)
):
    """Get all students for a Qari (Qari Dashboard)."""
    try:
        base_query = db.query(StudentQariRelationship, User).join(
            User, User.id == StudentQariRelationship.student_id,
        ).filter(
            StudentQariRelationship.qari_id == current_user.id,
            StudentQariRelationship.is_active == True,
        )
        cleaned_search = search.strip()
        if cleaned_search:
            pattern = f"%{cleaned_search}%"
            base_query = base_query.filter(or_(User.full_name.ilike(pattern), User.email.ilike(pattern)))
        activity_cutoff = datetime.utcnow() - timedelta(days=30)
        if status == "active":
            base_query = base_query.filter(StudentQariRelationship.last_active >= activity_cutoff)
        elif status == "inactive":
            base_query = base_query.filter(StudentQariRelationship.last_active < activity_cutoff)

        total = base_query.count()
        all_student_ids = [row[0] for row in db.query(StudentQariRelationship.student_id).filter(
            StudentQariRelationship.qari_id == current_user.id,
            StudentQariRelationship.is_active == True,
        ).all()]
        overall = (0, 0, 0)
        if all_student_ids:
            overall = db.query(
                func.count(StudentProgress.id),
                func.avg(StudentProgress.overall_score),
                func.max(StudentProgress.overall_score),
            ).filter(StudentProgress.student_id.in_(all_student_ids)).one()
        if sort == "name":
            base_query = base_query.order_by(User.full_name.asc().nullslast(), User.email.asc())
        else:
            base_query = base_query.order_by(StudentQariRelationship.last_active.desc().nullslast())
        relationship_rows = base_query.offset((page - 1) * page_size).limit(page_size).all()
        student_ids = [relationship.student_id for relationship, _ in relationship_rows]
        stats_by_student = {}
        latest_by_student = {}
        practice_by_student = {}
        if student_ids:
            stats_rows = db.query(
                StudentProgress.student_id,
                func.count(StudentProgress.id),
                func.avg(StudentProgress.overall_score),
                func.max(StudentProgress.overall_score),
            ).filter(
                StudentProgress.student_id.in_(student_ids),
            ).group_by(StudentProgress.student_id).all()
            stats_by_student = {
                row[0]: {"total_sessions": row[1], "average_score": float(row[2] or 0), "best_score": float(row[3] or 0)}
                for row in stats_rows
            }
            latest_rows = db.query(StudentProgress).filter(
                StudentProgress.student_id.in_(student_ids)
            ).order_by(StudentProgress.student_id, desc(StudentProgress.created_at)).distinct(StudentProgress.student_id).all()
            latest_by_student = {row.student_id: row for row in latest_rows}

            practice_events = db.query(StudentActivityEvent).filter(
                StudentActivityEvent.student_id.in_(student_ids),
                StudentActivityEvent.event_type.in_(("practice_started", "practice_stopped")),
                or_(
                    StudentActivityEvent.qari_id == current_user.id,
                    StudentActivityEvent.qari_id.is_(None),
                ),
            ).order_by(
                StudentActivityEvent.student_id,
                StudentActivityEvent.occurred_at,
                StudentActivityEvent.created_at,
            ).all()
            reference_ids = {event.reference_id for event in practice_events if event.reference_id}
            practice_references = db.query(Reference).filter(Reference.id.in_(reference_ids)).all() if reference_ids else []
            reference_durations = {str(reference.id): reference.duration for reference in practice_references}
            events_by_student = {}
            for event in practice_events:
                events_by_student.setdefault(event.student_id, []).append(event)

            from student_activity_analytics_service import sum_practice_seconds
            for student_id, events in events_by_student.items():
                starts = [event for event in events if event.event_type == "practice_started"]
                practice_by_student[student_id] = {
                    "practice_attempts": len(starts),
                    "practice_minutes": round(sum_practice_seconds(events, reference_durations) / 60, 2),
                    "last_practice_at": max(
                        (event.occurred_at or event.created_at for event in starts),
                        default=None,
                    ),
                }

        students = []
        for relationship, student in relationship_rows:
            aggregate = stats_by_student.get(relationship.student_id, {})
            practice = practice_by_student.get(relationship.student_id, {})
            latest = latest_by_student.get(relationship.student_id)
            statistics = {
                "total_sessions": aggregate.get("total_sessions", 0),
                "practice_attempts": practice.get("practice_attempts", 0),
                "practice_minutes": practice.get("practice_minutes", 0),
                "last_practice_at": practice.get("last_practice_at").isoformat()
                if practice.get("last_practice_at") else None,
                "average_score": aggregate.get("average_score", 0),
                "best_score": aggregate.get("best_score", 0),
                "latest_score": float(latest.overall_score) if latest else 0,
                "improvement_trend": [],
                "weakest_verses": [],
            }
            students.append({
                "student_id": str(relationship.student_id),
                "student_email": student.email,
                "student_name": student.full_name,
                "joined_at": relationship.joined_at.isoformat() if relationship.joined_at else None,
                "last_active": relationship.last_active.isoformat() if relationship.last_active else None,
                "latest_score": statistics["latest_score"] if latest else None,
                "improvement": latest.improvement if latest else None,
                "statistics": statistics,
            })

        if sort == "sessions":
            students.sort(key=lambda item: item["statistics"]["total_sessions"], reverse=True)
        elif sort == "best_score":
            students.sort(key=lambda item: item["statistics"]["best_score"], reverse=True)
        return {
            "students": students, "count": total, "page": page, "page_size": page_size,
            "pages": max(1, (total + page_size - 1) // page_size),
            "summary": {
                "total_students": len(all_student_ids), "total_sessions": int(overall[0] or 0),
                "average_score": float(overall[1] or 0), "best_score": float(overall[2] or 0),
            },
        }
    except Exception as e:
        logger.error(f"Error getting Qari students: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/qari/students/{student_id}")
def get_student_details(
    student_id: str,
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db)
):
    """Get detailed information about a specific student (scores, recordings, progress)."""
    try:
        from database import StudentQariRelationship, UserSession, AnalysisResult, Reference, StudentProgress
        from uuid import UUID
        
        # Verify the student belongs to this Qari
        student_uuid = UUID(student_id) if isinstance(student_id, str) else student_id
        relationship = db.query(StudentQariRelationship).filter(
            and_(
                StudentQariRelationship.student_id == student_uuid,
                StudentQariRelationship.qari_id == current_user.id,
                StudentQariRelationship.is_active == True
            )
        ).first()
        
        if not relationship:
            raise HTTPException(status_code=403, detail="Student not found or not assigned to this Qari")
        
        # Get student user info
        student_user = db.query(User).filter(User.id == student_uuid).first()
        if not student_user:
            raise HTTPException(status_code=404, detail="Student not found")
        
        # Keep the initial coaching profile deliberately small. Detailed
        # analysis is fetched only when a Qari opens an individual recording.
        progress_rows = db.query(StudentProgress).filter(
            StudentProgress.student_id == student_uuid
        ).order_by(desc(StudentProgress.created_at)).limit(10).all()
        reference_ids = {row.reference_id for row in progress_rows if row.reference_id}
        references = db.query(Reference).filter(Reference.id.in_(reference_ids)).all() if reference_ids else []
        references_by_id = {row.id: row for row in references}
        all_progress = [{
            "id": str(row.id), "session_id": str(row.session_id), "overall_score": row.overall_score,
            "previous_score": row.previous_score, "improvement": row.improvement,
            "reference_id": row.reference_id,
            "reference_title": references_by_id.get(row.reference_id).title if references_by_id.get(row.reference_id) else None,
            "reference_filename": references_by_id.get(row.reference_id).filename if references_by_id.get(row.reference_id) else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        } for row in progress_rows]
        
        # Get all sessions with recordings
        sessions = db.query(UserSession).filter(
            UserSession.user_id == student_uuid
        ).order_by(desc(UserSession.created_at)).limit(10).all()
        
        session_ids = [row.id for row in sessions]
        session_reference_ids = {row.reference_id for row in sessions if row.reference_id}
        session_refs = db.query(Reference).filter(Reference.id.in_(session_reference_ids)).all() if session_reference_ids else []
        session_refs_by_id = {row.id: row for row in session_refs}
        analyses = db.query(AnalysisResult).filter(AnalysisResult.user_session_id.in_(session_ids)).all() if session_ids else []
        analyses_by_session = {row.user_session_id: row for row in analyses}
        session_progress = db.query(StudentProgress).filter(StudentProgress.session_id.in_(session_ids)).all() if session_ids else []
        progress_by_session = {row.session_id: row for row in session_progress}

        detailed_sessions = []
        for session in sessions:
            analysis = analyses_by_session.get(session.id)
            ref = session_refs_by_id.get(session.reference_id)
            progress = progress_by_session.get(session.id)
            reference = {"id": ref.id, "title": ref.title, "maqam": ref.maqam, "filename": ref.filename} if ref else None
            progress_record = {"overall_score": progress.overall_score, "improvement": progress.improvement} if progress else None
            
            detailed_sessions.append({
                "session_id": str(session.id),
                "reference": reference,
                "file_path": session.file_path,
                "duration": session.duration,
                "file_size": session.file_size,
                "created_at": session.created_at.isoformat() if session.created_at else None,
                "score": analysis.score if analysis else None,
                "analysis": {"score": analysis.score} if analysis else None,
                "progress": progress_record
            })
        
        aggregate = db.query(
            func.count(StudentProgress.id), func.avg(StudentProgress.overall_score), func.max(StudentProgress.overall_score)
        ).filter(StudentProgress.student_id == student_uuid).one()
        latest = progress_rows[0] if progress_rows else None
        stats = {
            "total_sessions": aggregate[0] or 0, "average_score": float(aggregate[1] or 0),
            "best_score": float(aggregate[2] or 0), "latest_score": float(latest.overall_score) if latest else 0,
            "improvement_trend": [row.improvement for row in reversed(progress_rows) if row.improvement is not None],
            "weakest_verses": [],
        }
        
        return {
            "student": {
                "id": str(student_user.id),
                "email": student_user.email,
                "full_name": student_user.full_name,
                "joined_at": relationship.joined_at.isoformat() if relationship.joined_at else None,
                "last_active": relationship.last_active.isoformat() if relationship.last_active else None
            },
            "statistics": stats,
            "progress": all_progress,
            "recordings": detailed_sessions,
            "total_recordings": db.query(func.count(UserSession.id)).filter(UserSession.user_id == student_uuid).scalar() or 0,
            "total_progress_records": stats["total_sessions"]
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting student details: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/qari/students/{student_id}/selected-recordings")
def get_qari_student_selected_recordings(
    student_id: str,
    reference_id: Optional[str] = None,
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db)
):
    """Get curated lowest/median/highest recordings for one assigned student."""
    try:
        from database import StudentQariRelationship
        from uuid import UUID

        student_uuid = UUID(student_id) if isinstance(student_id, str) else student_id
        relationship = db.query(StudentQariRelationship).filter(
            and_(
                StudentQariRelationship.student_id == student_uuid,
                StudentQariRelationship.qari_id == current_user.id,
                StudentQariRelationship.is_active == True
            )
        ).first()

        if not relationship:
            raise HTTPException(status_code=403, detail="Student not found or not assigned to this Qari")

        return selected_recording_service.get_student_selected_recordings(
            student_id=student_id,
            reference_id=reference_id,
            db=db,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting Qari selected recordings: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/qari/students/{student_id}/selected-recordings/rebuild")
async def rebuild_qari_student_selected_recordings(
    student_id: str,
    reference_id: Optional[str] = None,
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db)
):
    """Rebuild selected recording slots for one assigned student from existing scoring history."""
    try:
        from database import StudentQariRelationship
        from uuid import UUID

        student_uuid = UUID(student_id) if isinstance(student_id, str) else student_id
        relationship = db.query(StudentQariRelationship).filter(
            and_(
                StudentQariRelationship.student_id == student_uuid,
                StudentQariRelationship.qari_id == current_user.id,
                StudentQariRelationship.is_active == True
            )
        ).first()

        if not relationship:
            raise HTTPException(status_code=403, detail="Student not found or not assigned to this Qari")

        return selected_recording_service.rebuild_student_selected_recordings(
            student_id=student_id,
            reference_id=reference_id,
            db=db,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error rebuilding Qari selected recordings: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/qari/students/{student_id}/activity-summary")
def get_qari_student_activity_summary(
    student_id: str,
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db)
):
    """Get tracked learning activity for one student assigned to the current Qari."""
    try:
        from database import StudentQariRelationship
        from student_activity_analytics_service import student_activity_analytics_service
        from uuid import UUID

        student_uuid = UUID(student_id) if isinstance(student_id, str) else student_id
        relationship = db.query(StudentQariRelationship).filter(
            and_(
                StudentQariRelationship.student_id == student_uuid,
                StudentQariRelationship.qari_id == current_user.id,
                StudentQariRelationship.is_active == True
            )
        ).first()

        if not relationship:
            raise HTTPException(status_code=403, detail="Student not found or not assigned to this Qari")

        student_user = db.query(User).filter(User.id == student_uuid).first()
        if not student_user:
            raise HTTPException(status_code=404, detail="Student not found")

        return student_activity_analytics_service.get_qari_student_activity_summary(
            student_user,
            current_user,
            db
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting Qari student activity summary: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# Student Endpoints
@router.get("/student/selected-recordings")
async def get_my_selected_recordings(
    reference_id: Optional[str] = None,
    current_user: User = Depends(get_current_student_user),
    db: Session = Depends(get_db)
):
    """Get the current student's curated lowest/median/highest recordings."""
    try:
        return selected_recording_service.get_student_selected_recordings(
            student_id=str(current_user.id),
            reference_id=reference_id,
            db=db,
        )
    except Exception as e:
        logger.error(f"Error getting student selected recordings: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/student/selected-recordings/rebuild")
async def rebuild_my_selected_recordings(
    reference_id: Optional[str] = None,
    current_user: User = Depends(get_current_student_user),
    db: Session = Depends(get_db)
):
    """Rebuild the current student's selected recordings from existing scoring history."""
    try:
        return selected_recording_service.rebuild_student_selected_recordings(
            student_id=str(current_user.id),
            reference_id=reference_id,
            db=db,
        )
    except Exception as e:
        logger.error(f"Error rebuilding student selected recordings: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/student/assign-qari")
async def assign_student_to_qari(
    request: AssignQariRequest,
    current_user: User = Depends(get_current_student_user),
    db: Session = Depends(get_db)
):
    """Assign student to a Qari."""
    try:
        relationship = qari_service.assign_student_to_qari(
            student_id=str(current_user.id),
            qari_id=request.qari_id,
            referral_code=request.referral_code,
            db=db
        )
        return {"success": True, "relationship_id": str(relationship.id)}
    except Exception as e:
        logger.error(f"Error assigning student to Qari: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/student/my-qari")
async def get_my_qari(
    current_user: User = Depends(get_current_student_user),
    db: Session = Depends(get_db)
):
    """Get student's active Qari."""
    try:
        qari = qari_service.get_student_qari(str(current_user.id), db=db)
        if not qari:
            return {"qari": None, "message": "No Qari assigned"}
        return {"qari": qari}
    except Exception as e:
        logger.error(f"Error getting student Qari: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/student/progress")
async def get_student_progress(
    limit: int = 50,
    current_user: User = Depends(get_current_student_user),
    db: Session = Depends(get_db)
):
    """Get student's progress history."""
    try:
        progress = progress_service.get_student_progress(
            str(current_user.id),
            limit=limit,
            db=db
        )
        return {"progress": progress, "count": len(progress)}
    except Exception as e:
        logger.error(f"Error getting student progress: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/student/statistics")
async def get_student_statistics(
    current_user: User = Depends(get_current_student_user),
    db: Session = Depends(get_db)
):
    """Get comprehensive statistics for student."""
    try:
        stats = progress_service.get_student_statistics(str(current_user.id), db=db)
        return stats
    except Exception as e:
        logger.error(f"Error getting student statistics: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/student/activity-summary")
async def get_student_activity_summary(
    current_user: User = Depends(get_current_student_user),
    db: Session = Depends(get_db)
):
    """Get activity analytics summary for the authenticated student."""
    try:
        from student_activity_analytics_service import student_activity_analytics_service

        return student_activity_analytics_service.get_activity_summary(current_user, db)
    except Exception as e:
        logger.error(f"Error getting student activity summary: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/kids/daily-access")
async def get_kids_daily_access(
    current_user: User = Depends(get_current_student_user),
    db: Session = Depends(get_db),
):
    """Return the server-authoritative Tarannum Kids unlock decision."""
    from kids_access_service import access_window, daily_access_response
    from student_activity_analytics_service import sum_practice_seconds

    window = access_window()
    events = (
        db.query(StudentActivityEvent)
        .filter(
            StudentActivityEvent.student_id == current_user.id,
            StudentActivityEvent.event_type.in_(("practice_started", "practice_stopped")),
            StudentActivityEvent.occurred_at >= window.starts_at_utc_naive,
            StudentActivityEvent.occurred_at < window.expires_at_utc_naive,
        )
        .order_by(StudentActivityEvent.occurred_at.asc(), StudentActivityEvent.created_at.asc())
        .all()
    )
    reference_ids = {event.reference_id for event in events if event.reference_id}
    references = db.query(Reference).filter(Reference.id.in_(reference_ids)).all() if reference_ids else []
    durations = {str(reference.id): reference.duration for reference in references}
    return daily_access_response(sum_practice_seconds(events, durations), window)


@router.post("/student/activity-events")
async def create_student_activity_event(
    activity: StudentActivityEventRequest,
    request: Request,
    current_user: Optional[User] = Depends(get_current_user_optional),
    db: Session = Depends(get_db)
):
    """Append-only student activity event tracking."""
    try:
        if not current_user:
            return {"success": True, "tracked": False, "reason": "unauthenticated"}

        if current_user.role != UserRole.STUDENT:
            return {"success": True, "tracked": False, "reason": "not_student"}

        if activity.duration_seconds is not None and activity.duration_seconds < 0:
            raise HTTPException(status_code=400, detail="duration_seconds must be positive")

        if activity.playback_position is not None and activity.playback_position < 0:
            raise HTTPException(status_code=400, detail="playback_position must be positive")

        from student_activity_service import student_activity_service

        client_ip = request.client.host if request.client else None
        user_agent = request.headers.get("user-agent", None)
        event = student_activity_service.record_event(
            user=current_user,
            event_type=activity.event_type,
            reference_id=activity.reference_id,
            session_id=activity.session_id,
            duration_seconds=activity.duration_seconds,
            playback_position=activity.playback_position,
            metadata=activity.metadata,
            occurred_at=activity.occurred_at,
            db=db,
            ip_address=client_ip,
            user_agent=user_agent,
        )

        return {
            "success": True,
            "tracked": event is not None,
            "event_id": str(event.id) if event else None,
        }
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error creating student activity event: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# Public/Student Content Access
@router.get("/qaris/available")
def get_available_qaris(
    current_user: Optional[User] = Depends(get_current_user_optional),
    db: Session = Depends(get_db)
):
    """List all approved and active Qaris (accessible to students and public)."""
    try:
        from database import User, UserRole
        qaris = db.query(User).filter(
            User.role == UserRole.QARI,
            User.account_type == "qari",
            User.is_approved == True,
            User.is_active == True
        ).all()
        return {
            "qaris": [
                {
                    "id": str(q.id),
                    "email": q.email,
                    "full_name": q.full_name,
                    "account_type": q.account_type,
                    "is_approved": q.is_approved,
                    "is_active": q.is_active,
                    "created_at": q.created_at.isoformat() if q.created_at else None
                }
                for q in qaris
            ]
        }
    except Exception as e:
        logger.error(f"Error listing available Qaris: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/content/available")
def get_available_content(
    current_user: Optional[User] = Depends(get_current_user_optional),
    db: Session = Depends(get_db)
):
    """Get available content based on user role."""
    try:
        if not current_user:
            # Public user - only demo/public content (latest first)
            public_refs = db_reference_library.list_references(
                user_role=UserRole.PUBLIC,
                db=db
            )
            # Return references in the same format as /api/references endpoint
            return {
                "content": public_refs,
                "references": public_refs,  # Also include as 'references' for compatibility
                "count": len(public_refs),
                "message": "Demo content only. Register to access full features."
            }
        
        if current_user.role == UserRole.STUDENT:
            # Student - get their Qari's content
            qari = qari_service.get_student_qari(str(current_user.id), db=db)
            if qari:
                content = qari_service.get_qari_content(qari["qari_id"], db=db)
                content = [
                    item for item in content
                    if item.get("visibility_status") == "students_only"
                    or (
                        item.get("visibility_status") == "public_demo"
                        and item.get("public_demo_approved") is True
                    )
                ]
                return {"content": content, "qari": qari["qari_name"]}
            else:
                return {"content": [], "message": "No Qari assigned. Please select a Qari."}
        
        elif current_user.role == UserRole.QARI:
            # Qari - get their own content
            content = qari_service.get_qari_content(str(current_user.id), db=db)
            return {"content": content}
        
        elif current_user.role == UserRole.ADMIN:
            # Admin - get all content, but filter text segments by Admin's user_id
            admin_user_id = str(current_user.id)
            all_refs = db_reference_library.list_references(
                user_role=UserRole.ADMIN,
                admin_user_id=admin_user_id,
                db=db
            )
            return {"content": all_refs}
        
        return {"content": []}
        
    except Exception as e:
        logger.error(f"Error getting available content: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# Qari Endpoints - Referral Code Management
@router.get("/qari/referral-code")
async def get_qari_referral_code(
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db)
):
    """Get or generate Qari's referral code."""
    try:
        if not current_user.referral_code:
            _ensure_qari_referral_code(current_user, db)
        
        return {
            "referral_code": current_user.referral_code,
            "commission_rate": current_user.commission_rate or 0.0
        }
    except Exception as e:
        db.rollback()
        logger.error(f"Error getting referral code: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/qari/commission-stats")
async def get_qari_commission_stats(
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db)
):
    """Return the RM10-per-assessment ledger (legacy route retained for clients)."""
    try:
        _ensure_qari_referral_code(current_user, db)
        active_students = db.query(StudentQariRelationship).filter(
            and_(
                StudentQariRelationship.qari_id == current_user.id,
                StudentQariRelationship.is_active == True
            )
        ).count()
        
        referral_stats = db.query(
            StudentQariRelationship.referral_code,
            func.count(StudentQariRelationship.id).label('count')
        ).filter(
            and_(
                StudentQariRelationship.qari_id == current_user.id,
                StudentQariRelationship.is_active == True
            )
        ).group_by(StudentQariRelationship.referral_code).all()

        from qari_earnings_service import qari_finance_summary
        summary = qari_finance_summary(db, current_user.id)
        return {**summary,
            "active_students": active_students,
            "referral_code": current_user.referral_code,
            "commission_rate": 0.0,
            "royalty_earned": summary["available_cents"] / 100,
            "royalty_currency": "MYR",
            "referral_breakdown": [
                {"code": code or "direct", "count": count}
                for code, count in referral_stats
            ]
        }
    except Exception as e:
        logger.error(f"Error getting commission stats: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/qari/bank-account")
def get_qari_bank_account(current_user: User = Depends(get_current_qari_user), db: Session = Depends(get_db)):
    from qari_earnings_service import bank_payload
    return bank_payload(db.query(QariBankAccount).filter(QariBankAccount.qari_id == current_user.id).first())


@router.put("/qari/bank-account")
def save_qari_bank_account(payload: QariBankAccountRequest, current_user: User = Depends(get_current_qari_user), db: Session = Depends(get_db)):
    from qari_earnings_service import bank_payload, encrypt_account_number
    if not current_user.hashed_password or not verify_password(payload.current_password, current_user.hashed_password):
        raise HTTPException(403, "Kata laluan semasa tidak tepat")
    holder = " ".join(payload.account_holder_name.split()).upper()
    bank_name = " ".join(payload.bank_name.split()).upper()
    account_number = "".join(ch for ch in payload.account_number if ch.isdigit())
    if len(holder) < 3 or len(bank_name) < 2 or not 6 <= len(account_number) <= 24:
        raise HTTPException(400, "Maklumat akaun bank tidak lengkap atau tidak sah")
    row = db.query(QariBankAccount).filter(QariBankAccount.qari_id == current_user.id).first()
    if not row:
        row = QariBankAccount(qari_id=current_user.id)
        db.add(row)
    row.account_holder_name = holder
    row.bank_name = bank_name
    row.account_number_encrypted = encrypt_account_number(account_number)
    row.account_number_last4 = account_number[-4:]
    row.is_verified = False
    row.updated_at = datetime.utcnow()
    db.flush()
    db.add(AuditLog(action="update_qari_bank_account", entity_type="qari_bank_account", entity_id=str(row.id), user_id=current_user.id, new_values={"bank_name": bank_name, "last4": account_number[-4:]}))
    db.commit()
    return bank_payload(row)


@router.post("/qari/withdrawals")
def create_qari_withdrawal(payload: QariWithdrawalRequest, background_tasks: BackgroundTasks, current_user: User = Depends(get_current_qari_user), db: Session = Depends(get_db)):
    from qari_earnings_service import request_withdrawal
    try:
        row = request_withdrawal(db, current_user.id, payload.amount_cents)
        db.add(AuditLog(action="request_qari_withdrawal", entity_type="qari_withdrawal", entity_id=str(row.id), user_id=current_user.id, new_values={"amount_cents": row.amount_cents, "currency": row.currency}))
        db.commit()
        from qari_withdrawal_notification import send_withdrawal_notification
        background_tasks.add_task(send_withdrawal_notification, current_user.full_name or current_user.email, row.amount_cents)
        return {"id": str(row.id), "status": row.status, "amount_cents": row.amount_cents, "currency": row.currency}
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))


@router.get("/qari/referral-info")
async def get_qari_referral_info(
    current_user: User = Depends(get_current_qari_user),
    db: Session = Depends(get_db)
):
    """Get Qari referral info for QR registration."""
    try:
        referral_code = _ensure_qari_referral_code(current_user, db)
        return {
            "referralCode": referral_code,
            "qariName": current_user.full_name or current_user.email,
        }
    except Exception as e:
        db.rollback()
        logger.error(f"Error getting Qari referral info: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# Admin Endpoints
@router.post("/admin/selected-recordings/backfill")
async def admin_backfill_selected_recordings(
    limit_students: Optional[int] = None,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Admin maintenance endpoint to rebuild selected recording slots for existing data."""
    try:
        return selected_recording_service.rebuild_all_selected_recordings(
            db=db,
            limit_students=limit_students,
        )
    except Exception as e:
        logger.error(f"Error backfilling selected recordings: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/admin/approve-qari/{qari_id}")
async def approve_qari(
    qari_id: str,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Approve a Qari account."""
    try:
        from database import User
        qari = db.query(User).filter(User.id == qari_id).first()
        if not qari:
            raise HTTPException(status_code=404, detail="Qari not found")
        if qari.role != UserRole.QARI:
            raise HTTPException(status_code=400, detail="User is not a Qari")
        
        qari.is_approved = True
        
        # Generate referral code if not exists
        if not qari.referral_code:
            import secrets
            import string
            code_length = 8
            while True:
                code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(code_length))
                existing = db.query(User).filter(User.referral_code == code).first()
                if not existing:
                    qari.referral_code = code
                    break
        
        db.commit()
        
        return {"success": True, "message": f"Qari {qari.email} approved", "referral_code": qari.referral_code}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Error approving Qari: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/admin/qaris")
async def list_all_qaris(
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """List all Qaris (for admin)."""
    try:
        from database import User
        qaris = db.query(User).filter(User.role == UserRole.QARI).all()
        return {
            "qaris": [
                {
                    "id": str(q.id),
                    "email": q.email,
                    "full_name": q.full_name,
                    "is_approved": q.is_approved,
                    "is_active": q.is_active,
                    "created_at": q.created_at.isoformat() if q.created_at else None
                }
                for q in qaris
            ]
        }
    except Exception as e:
        logger.error(f"Error listing Qaris: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/admin/users")
async def list_all_users(
    role: Optional[str] = None,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """List all users (for admin)."""
    try:
        query = db.query(User)
        if role:
            query = query.filter(User.role == role)
        
        users = query.order_by(User.created_at.desc()).all()
        return {
            "users": [
                {
                    "id": str(u.id),
                    "email": u.email,
                    "full_name": u.full_name,
                    "role": u.role,
                    "account_type": u.account_type,
                    "is_approved": u.is_approved,
                    "is_active": u.is_active,
                    "referral_code": u.referral_code,
                    "commission_rate": u.commission_rate or 0.0,
                    "created_at": u.created_at.isoformat() if u.created_at else None,
                    "last_login": u.last_login.isoformat() if u.last_login else None
                }
                for u in users
            ],
            "count": len(users)
        }
    except Exception as e:
        logger.error(f"Error listing users: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/admin/users/detailed")
async def get_detailed_users(
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Get detailed user information with activity stats."""
    try:
        from database import UserSession, AnalysisResult, StudentProgress, StudentQariRelationship, QariContent
        from sqlalchemy import func
        
        # Order by created_at if it exists, otherwise by id
        try:
            users = db.query(User).order_by(User.created_at.desc()).all()
        except Exception as order_error:
            logger.warning(f"Could not order by created_at: {order_error}, ordering by id instead")
            users = db.query(User).order_by(User.id.desc()).all()
        
        detailed_users = []
        for user in users:
            # Get user-specific statistics
            # Handle potential type mismatch (user_id might be stored as VARCHAR)
            try:
                session_count = db.query(UserSession).filter(UserSession.user_id == user.id).count()
            except Exception:
                # Fallback: try with cast if user_id is VARCHAR
                from sqlalchemy import text
                try:
                    result = db.execute(
                        text("SELECT COUNT(*) FROM user_sessions WHERE user_id::uuid = :user_id"),
                        {"user_id": str(user.id)}
                    ).scalar()
                    session_count = result or 0
                except Exception:
                    session_count = 0
            
            try:
                analysis_count = db.query(AnalysisResult).join(
                    UserSession, AnalysisResult.user_session_id == UserSession.id
                ).filter(UserSession.user_id == user.id).count()
            except Exception:
                # Fallback: try with raw SQL
                from sqlalchemy import text
                try:
                    result = db.execute(
                        text("""
                            SELECT COUNT(*) 
                            FROM analysis_results ar
                            JOIN user_sessions us ON ar.user_session_id = us.id
                            WHERE us.user_id::uuid = :user_id
                        """),
                        {"user_id": str(user.id)}
                    ).scalar()
                    analysis_count = result or 0
                except Exception:
                    analysis_count = 0
            
            if user.role == UserRole.QARI:
                # Qari-specific stats
                student_count = db.query(StudentQariRelationship).filter(
                    and_(
                        StudentQariRelationship.qari_id == user.id,
                        StudentQariRelationship.is_active == True
                    )
                ).count()
                content_count = db.query(QariContent).filter(QariContent.qari_id == user.id).count()
                
                # Safely get created_at and last_login
                created_at_str = None
                last_login_str = None
                try:
                    if hasattr(user, 'created_at') and user.created_at:
                        created_at_str = user.created_at.isoformat()
                except Exception:
                    pass
                try:
                    if hasattr(user, 'last_login') and user.last_login:
                        last_login_str = user.last_login.isoformat()
                except Exception:
                    pass
                
                detailed_users.append({
                    "id": str(user.id),
                    "email": user.email,
                    "full_name": user.full_name,
                    "role": user.role,
                    "is_active": user.is_active,
                    "is_approved": user.is_approved,
                    "created_at": created_at_str,
                    "last_login": last_login_str,
                    "referral_code": user.referral_code,
                    "commission_rate": user.commission_rate or 0.0,
                    "session_count": session_count,
                    "analysis_count": analysis_count,
                    "student_count": student_count,
                    "content_count": content_count
                })
            elif user.role == UserRole.STUDENT:
                # Student-specific stats
                progress_count = db.query(StudentProgress).filter(
                    StudentProgress.student_id == user.id
                ).count()
                
                # Get assigned Qari
                relationship = db.query(StudentQariRelationship).filter(
                    and_(
                        StudentQariRelationship.student_id == user.id,
                        StudentQariRelationship.is_active == True
                    )
                ).first()
                
                qari_name = None
                if relationship:
                    qari = db.query(User).filter(User.id == relationship.qari_id).first()
                    qari_name = qari.full_name if qari and qari.full_name else qari.email if qari else None
                
                # Get average score
                avg_score = db.query(func.avg(StudentProgress.overall_score)).filter(
                    StudentProgress.student_id == user.id
                ).scalar() or 0.0
                
                # Safely get created_at and last_login
                created_at_str = None
                last_login_str = None
                try:
                    if hasattr(user, 'created_at') and user.created_at:
                        created_at_str = user.created_at.isoformat()
                except Exception:
                    pass
                try:
                    if hasattr(user, 'last_login') and user.last_login:
                        last_login_str = user.last_login.isoformat()
                except Exception:
                    pass
                
                detailed_users.append({
                    "id": str(user.id),
                    "email": user.email,
                    "full_name": user.full_name,
                    "role": user.role,
                    "is_active": user.is_active,
                    "is_approved": user.is_approved,
                    "created_at": created_at_str,
                    "last_login": last_login_str,
                    "session_count": session_count,
                    "analysis_count": analysis_count,
                    "progress_count": progress_count,
                    "assigned_qari": qari_name,
                    "average_score": round(float(avg_score), 2)
                })
            else:
                # Admin or other roles
                # Safely get created_at and last_login
                created_at_str = None
                last_login_str = None
                try:
                    if hasattr(user, 'created_at') and user.created_at:
                        created_at_str = user.created_at.isoformat()
                except Exception:
                    pass
                try:
                    if hasattr(user, 'last_login') and user.last_login:
                        last_login_str = user.last_login.isoformat()
                except Exception:
                    pass
                
                detailed_users.append({
                    "id": str(user.id),
                    "email": user.email,
                    "full_name": user.full_name,
                    "role": user.role,
                    "is_active": user.is_active,
                    "is_approved": user.is_approved,
                    "created_at": created_at_str,
                    "last_login": last_login_str,
                    "session_count": session_count,
                    "analysis_count": analysis_count
                })
        
        return {"users": detailed_users, "count": len(detailed_users)}
    except Exception as e:
        import traceback
        error_trace = traceback.format_exc()
        logger.error(f"Error getting detailed users: {e}\n{error_trace}")
        raise HTTPException(status_code=500, detail=f"Error getting detailed users: {str(e)}")


@router.get("/admin/users/{user_id}")
async def get_user(
    user_id: str,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Get user details by ID."""
    try:
        user = db.query(User).filter(User.id == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        return {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "account_type": user.account_type,
            "is_approved": user.is_approved,
            "is_active": user.is_active,
            "referral_code": user.referral_code,
            "commission_rate": user.commission_rate or 0.0,
            "created_at": user.created_at.isoformat() if user.created_at else None,
            "last_login": user.last_login.isoformat() if user.last_login else None
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting user: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


class UpdateUserRequest(BaseModel):
    full_name: Optional[str] = None
    role: Optional[str] = None
    account_type: Optional[str] = None
    is_approved: Optional[bool] = None
    is_active: Optional[bool] = None
    commission_rate: Optional[float] = None


class ManualStudentActivationRequest(BaseModel):
    confirm_email: str
    admin_password: str
    new_password: str
    confirm_password: str
    identity_confirmed: bool = False
    reason: str


class AdminPasswordRecoveryRequest(BaseModel):
    confirm_email: str
    admin_password: str
    identity_confirmed: bool = False
    reason: str


class AdminEmailChangeRequest(AdminPasswordRecoveryRequest):
    new_email: EmailStr


@router.post('/admin/users/{user_id}/request-email-change')
def admin_request_email_change(
    user_id: UUID, payload: AdminEmailChangeRequest, background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db),
):
    from auth_endpoints import _generate_otp, _hash_email_change_otp, _send_verification_email_background, _invitation_frontend_url
    from sqlalchemy.exc import IntegrityError
    if not current_user.hashed_password or not verify_password(payload.admin_password, current_user.hashed_password):
        raise HTTPException(403, 'Kata laluan pentadbir tidak tepat.')
    if not payload.identity_confirmed or not 10 <= len(payload.reason.strip()) <= 500:
        raise HTTPException(400, 'Sahkan identiti dan berikan sebab (10–500 aksara).')
    user = db.query(User).filter(User.id == user_id).with_for_update().first()
    if not user:
        raise HTTPException(404, 'Akaun tidak ditemui.')
    if payload.confirm_email.strip().lower() != user.email.strip().lower():
        raise HTTPException(400, 'E-mel asal tidak sepadan.')
    try:
        _invitation_frontend_url()
    except RuntimeError:
        raise HTTPException(503, 'Alamat aplikasi untuk pengesahan e-mel belum dikonfigurasi.')
    if user.role not in (UserRole.STUDENT, UserRole.QARI) or not user.is_active:
        raise HTTPException(409, 'Hanya akaun pelajar atau Qari yang aktif boleh menggunakan proses ini.')
    new_email = str(payload.new_email).strip().lower()
    if new_email == user.email.strip().lower() or db.query(User.id).filter(func.lower(User.email) == new_email).first():
        raise HTTPException(409, 'E-mel baharu sudah digunakan atau sama dengan e-mel asal.')
    now = datetime.utcnow()
    expired = db.query(PendingEmailChange).filter(PendingEmailChange.new_email == new_email, PendingEmailChange.user_id != user.id, PendingEmailChange.expires_at <= now).with_for_update().first()
    if expired:
        db.delete(expired)
        db.flush()
    pending = db.query(PendingEmailChange).filter(PendingEmailChange.user_id == user.id).with_for_update().first()
    if pending and pending.created_at > now - timedelta(seconds=60):
        raise HTTPException(429, 'Sila tunggu sebelum menghantar kod baharu.')
    otp = _generate_otp()
    if pending is None:
        pending = PendingEmailChange(user_id=user.id)
        db.add(pending)
    pending.requested_by = current_user.id
    pending.old_email = user.email
    pending.new_email = new_email
    pending.otp_hash = _hash_email_change_otp(new_email, otp)
    pending.expires_at = now + timedelta(minutes=10)
    pending.attempts = 0
    pending.created_at = now
    db.add(AuditLog(action='admin_request_email_change', entity_type='user', entity_id=str(user.id),
                    user_id=current_user.id, new_values={'reason': payload.reason.strip(), 'new_email': new_email}))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, 'E-mel baharu sudah mempunyai permintaan lain.')
    background_tasks.add_task(_send_verification_email_background, new_email, otp, 'email_change')
    return {'message': 'Kod pengesahan diminta ke e-mel baharu. E-mel asal kekal sehingga kod disahkan.'}


@router.post('/admin/users/{user_id}/request-password-reset')
def admin_request_password_reset(
    user_id: UUID,
    payload: AdminPasswordRecoveryRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db),
):
    """Send an existing verified user a one-time recovery code."""
    from auth_endpoints import _generate_otp, _set_password_reset_otp, _send_verification_email_background

    if not current_user.hashed_password or not verify_password(payload.admin_password, current_user.hashed_password):
        raise HTTPException(403, 'Kata laluan pentadbir tidak tepat.')
    if not payload.identity_confirmed or not 10 <= len(payload.reason.strip()) <= 500:
        raise HTTPException(400, 'Sahkan identiti dan berikan sebab (10–500 aksara).')
    user = db.query(User).filter(User.id == user_id).with_for_update().first()
    if not user:
        raise HTTPException(404, 'Akaun tidak ditemui.')
    if payload.confirm_email.strip().lower() != user.email.strip().lower():
        raise HTTPException(400, 'E-mel pengesahan tidak sepadan.')
    if user.role not in (UserRole.STUDENT, UserRole.QARI) or not user.is_active or not user.email_verified:
        raise HTTPException(409, 'Pemulihan ini memerlukan akaun pelajar atau Qari yang aktif dan e-mel yang telah disahkan.')
    now = datetime.utcnow()
    if user.password_reset_last_sent_at and now < user.password_reset_last_sent_at + timedelta(seconds=60):
        raise HTTPException(429, 'Sila tunggu sebelum menghantar kod baharu.')
    otp = _generate_otp()
    _set_password_reset_otp(user, otp, now)
    db.add(AuditLog(action='admin_request_password_reset', entity_type='user', entity_id=str(user.id),
                    user_id=current_user.id, new_values={'reason': payload.reason.strip()}))
    db.commit()
    background_tasks.add_task(_send_verification_email_background, user.email, otp, 'password_reset')
    return {'message': 'Kod pemulihan diminta. Peserta perlu menyemak e-mel dan menetapkan kata laluan sendiri.'}


@router.post("/admin/users/{user_id}/manual-activation")
def manually_activate_invited_student(
    user_id: UUID,
    payload: ManualStudentActivationRequest,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db),
):
    """Provision only an invited student who has never set a password."""
    from auth import get_password_hash
    from auth_endpoints import _validate_new_password

    if not current_user.hashed_password or not verify_password(payload.admin_password, current_user.hashed_password):
        raise HTTPException(status_code=403, detail="Kata laluan pentadbir tidak tepat.")
    if not payload.identity_confirmed or len(payload.reason.strip()) < 10 or len(payload.reason.strip()) > 500:
        raise HTTPException(status_code=400, detail="Sahkan identiti peserta dan berikan sebab (10–500 aksara).")
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="Kata laluan peserta tidak sepadan.")
    _validate_new_password(payload.new_password)

    user = db.query(User).filter(User.id == user_id).with_for_update().first()
    if not user:
        raise HTTPException(status_code=404, detail="Akaun tidak ditemui.")
    if payload.confirm_email.strip().lower() != user.email.strip().lower():
        raise HTTPException(status_code=400, detail="E-mel pengesahan tidak sepadan.")
    invitation = db.query(AccountInvitation).filter(AccountInvitation.user_id == user.id).with_for_update().first()
    if (user.role != UserRole.STUDENT or not user.is_active or not user.is_approved
            or user.hashed_password or user.email_verified or user.admin_provisioned
            or not invitation or invitation.status not in ("pending", "sent", "failed")):
        raise HTTPException(status_code=409, detail="Hanya pelajar yang dijemput dan belum menetapkan kata laluan boleh diaktifkan dengan cara ini.")

    now = datetime.utcnow()
    user.hashed_password = get_password_hash(payload.new_password)
    user.admin_provisioned = True
    # The participant did not prove email ownership. Retire the old link rather
    # than treating the admin action as email verification.
    user.password_reset_otp_hash = None
    user.password_reset_expires_at = None
    user.password_reset_consumed_at = now
    user.password_reset_attempt_count = 0
    user.otp_code_hash = None
    user.otp_expires_at = None
    user.otp_consumed_at = now
    user.otp_attempt_count = 0
    invitation.status = "admin_provisioned"
    invitation.updated_at = now
    db.add(AuditLog(action="admin_manual_student_activation", entity_type="user",
                    entity_id=str(user.id), user_id=current_user.id,
                    new_values={"reason": payload.reason.strip(), "email_verified": False}))
    db.commit()
    return {"message": "Akaun disediakan oleh pentadbir. E-mel masih belum disahkan."}


class MergeStudentAccountRequest(BaseModel):
    target_user_id: UUID
    confirm_target_email: str


@router.post("/admin/users/{source_user_id}/merge")
def merge_student_user(
    source_user_id: UUID,
    payload: MergeStudentAccountRequest,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db),
):
    """Consolidate an explicitly selected temporary student account."""
    from account_merge_service import merge_student_accounts

    source = db.query(User).filter(User.id == source_user_id).first()
    target = db.query(User).filter(User.id == payload.target_user_id).first()
    if not source or not target:
        raise HTTPException(status_code=404, detail="Source or destination account was not found")
    if payload.confirm_target_email.strip().lower() != target.email.strip().lower():
        raise HTTPException(status_code=400, detail="Destination email confirmation does not match")
    try:
        summary = merge_student_accounts(db, source, target, current_user)
        return {"success": True, **summary}
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        db.rollback()
        logger.error("Student account merge failed", exc_info=True)
        raise HTTPException(status_code=409, detail=f"Account merge was rolled back: {exc}")


@router.put("/admin/users/{user_id}")
async def update_user(
    user_id: str,
    user_data: UpdateUserRequest,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Update user details."""
    try:
        user = db.query(User).filter(User.id == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        # Prevent admin from changing their own role or deactivating themselves
        if user.id == current_user.id:
            if user_data.role and user_data.role != "admin":
                raise HTTPException(status_code=400, detail="Cannot change your own role")
            if user_data.is_active is False:
                raise HTTPException(status_code=400, detail="Cannot deactivate yourself")
        
        # Update fields
        if user_data.full_name is not None:
            user.full_name = _normalize_full_name(user_data.full_name)
        if user_data.role is not None:
            # Validate role
            if user_data.role not in ["admin", "qari", "student", "public"]:
                raise HTTPException(status_code=400, detail="Invalid role")
            user.role = user_data.role
        if user_data.account_type is not None:
            if user_data.account_type not in {"admin", "student", "qari", "mentor", "guardian"}:
                raise HTTPException(status_code=400, detail="Invalid account type")
            user.account_type = user_data.account_type
            if user_data.account_type == "student":
                user.role = "student"
            elif user_data.account_type == "admin":
                user.role = "admin"
            elif user_data.account_type in {"qari", "mentor", "guardian"}:
                user.role = "qari"
        if user_data.is_approved is not None:
            user.is_approved = user_data.is_approved
            # Generate referral code when approving Qari
            if user_data.is_approved and user.role == UserRole.QARI and not user.referral_code:
                import secrets
                import string
                code_length = 8
                while True:
                    code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(code_length))
                    existing = db.query(User).filter(User.referral_code == code).first()
                    if not existing:
                        user.referral_code = code
                        break
        if user_data.is_active is not None:
            user.is_active = user_data.is_active
        if user_data.commission_rate is not None:
            user.commission_rate = user_data.commission_rate
        
        db.commit()
        db.refresh(user)
        
        return {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "account_type": user.account_type,
            "is_approved": user.is_approved,
            "is_active": user.is_active,
            "referral_code": user.referral_code,
            "commission_rate": user.commission_rate or 0.0,
            "created_at": user.created_at.isoformat() if user.created_at else None,
            "last_login": user.last_login.isoformat() if user.last_login else None
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Error updating user: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


class CreateUserRequest(BaseModel):
    email: str
    password: str
    full_name: Optional[str] = None
    role: str = "student"
    account_type: Optional[str] = None
    is_approved: Optional[bool] = None
    is_active: bool = True
    commission_rate: Optional[float] = None


@router.post("/admin/users")
async def create_user(
    user_data: CreateUserRequest,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Create a new user (admin only)."""
    try:
        from auth import get_password_hash
        
        # Check if user already exists
        normalized_email = user_data.email.strip().lower()
        existing = db.query(User).filter(func.lower(User.email) == normalized_email).first()
        if existing:
            raise HTTPException(status_code=400, detail="Email already registered")
        
        # Validate role
        if user_data.role not in ["admin", "qari", "student"]:
            raise HTTPException(status_code=400, detail="Invalid role. Must be admin, qari, or student")
        
        # Hash password
        hashed_password = get_password_hash(user_data.password)
        
        account_type = user_data.account_type or user_data.role
        if account_type not in {"admin", "student", "qari", "mentor", "guardian"}:
            raise HTTPException(status_code=400, detail="Invalid account type")
        technical_role = "student" if account_type == "student" else ("admin" if account_type == "admin" else "qari")
        # All monitoring/professional account types require Admin approval.
        is_approved = user_data.is_approved if user_data.is_approved is not None else (technical_role != "qari")

        # Create user
        new_user = User(
            email=normalized_email,
            hashed_password=hashed_password,
            admin_provisioned=True,
            email_verified=False,
            full_name=_normalize_full_name(user_data.full_name),
            role=technical_role,
            account_type=account_type,
            is_active=user_data.is_active,
            is_approved=is_approved,
            commission_rate=user_data.commission_rate or 0.0
        )
        
        # Generate referral code for Qari if approved
        if new_user.role == UserRole.QARI and is_approved and not new_user.referral_code:
            import secrets
            import string
            code_length = 8
            while True:
                code = ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(code_length))
                existing = db.query(User).filter(User.referral_code == code).first()
                if not existing:
                    new_user.referral_code = code
                    break
        
        db.add(new_user)
        db.commit()
        db.refresh(new_user)
        
        logger.info(f"Admin {current_user.email} created user: {new_user.email} (role: {new_user.role})")
        
        return {
            "id": str(new_user.id),
            "email": new_user.email,
            "full_name": new_user.full_name,
            "role": new_user.role,
            "is_approved": new_user.is_approved,
            "is_active": new_user.is_active,
            "referral_code": new_user.referral_code,
            "commission_rate": new_user.commission_rate or 0.0,
            "created_at": new_user.created_at.isoformat() if new_user.created_at else None
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Error creating user: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/admin/users/{user_id}")
async def delete_user(
    user_id: str,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Delete a user (admin only)."""
    try:
        user = db.query(User).filter(User.id == user_id).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        
        # Prevent admin from deleting themselves
        if user.id == current_user.id:
            raise HTTPException(status_code=400, detail="Cannot delete yourself")
        
        # Prevent deleting the last admin
        if user.role == UserRole.ADMIN:
            admin_count = db.query(User).filter(User.role == UserRole.ADMIN).count()
            if admin_count <= 1:
                raise HTTPException(status_code=400, detail="Cannot delete the last admin")
        
        db.delete(user)
        db.commit()
        
        logger.info(f"Admin {current_user.email} deleted user: {user.email}")
        
        return {"success": True, "message": f"User {user.email} deleted"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.error(f"Error deleting user: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/admin/statistics")
async def get_platform_statistics(
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Get comprehensive platform statistics for admin dashboard."""
    try:
        from database import UserSession, AnalysisResult, StudentProgress, StudentQariRelationship, Reference, QariContent
        from datetime import datetime, timedelta
        
        # User Statistics
        total_users = db.query(User).count()
        users_by_role = db.query(
            User.role,
            func.count(User.id).label('count')
        ).group_by(User.role).all()
        
        active_users = db.query(User).filter(User.is_active == True).count()
        approved_qaris = db.query(User).filter(
            and_(User.role == UserRole.QARI, User.is_approved == True)
        ).count()
        pending_qaris = db.query(User).filter(
            and_(User.role == UserRole.QARI, User.is_approved == False)
        ).count()
        
        # New users in last 7, 30 days
        seven_days_ago = datetime.utcnow() - timedelta(days=7)
        thirty_days_ago = datetime.utcnow() - timedelta(days=30)
        # Check if created_at column exists, if not use a default value
        try:
            new_users_7d = db.query(User).filter(User.created_at >= seven_days_ago).count()
            new_users_30d = db.query(User).filter(User.created_at >= thirty_days_ago).count()
        except Exception:
            # If created_at doesn't exist, return 0
            new_users_7d = 0
            new_users_30d = 0
        
        # Session Statistics
        total_sessions = db.query(UserSession).count()
        authenticated_sessions = db.query(UserSession).filter(UserSession.user_id.isnot(None)).count()
        public_sessions = db.query(UserSession).filter(
            or_(UserSession.user_id.is_(None), UserSession.is_public_demo == True)
        ).count()
        
        # Sessions by role
        try:
            sessions_by_role = db.query(
                User.role,
                func.count(UserSession.id).label('count')
            ).join(UserSession, UserSession.user_id == User.id, isouter=False).group_by(User.role).all()
        except Exception as e:
            logger.warning(f"Error getting sessions by role: {e}")
            # Fallback: try with raw SQL if type mismatch
            try:
                from sqlalchemy import text
                sessions_by_role = db.execute(
                    text("""
                        SELECT users.role, COUNT(user_sessions.id) as count
                        FROM users
                        INNER JOIN user_sessions ON user_sessions.user_id::uuid = users.id
                        GROUP BY users.role
                    """)
                ).fetchall()
                sessions_by_role = [(row[0], row[1]) for row in sessions_by_role]
            except Exception as e2:
                logger.warning(f"Fallback query also failed: {e2}")
                sessions_by_role = []
        
        # Recent sessions (last 7 days)
        recent_sessions_7d = db.query(UserSession).filter(
            UserSession.created_at >= seven_days_ago
        ).count()
        
        # Analysis/Scoring Statistics
        total_analyses = db.query(AnalysisResult).count()
        avg_score = db.query(func.avg(AnalysisResult.score)).scalar() or 0.0
        
        # Student Progress Statistics
        total_progress_records = db.query(StudentProgress).count()
        students_with_progress = db.query(func.count(func.distinct(StudentProgress.student_id))).scalar() or 0
        
        # Qari-Student Relationships
        total_relationships = db.query(StudentQariRelationship).count()
        active_relationships = db.query(StudentQariRelationship).filter(
            StudentQariRelationship.is_active == True
        ).count()
        
        # Content Statistics
        total_references = db.query(Reference).count()
        public_references = db.query(Reference).filter(Reference.is_public == True).count()
        total_qari_content = db.query(QariContent).count()
        
        # Most used references
        try:
            top_references = db.query(
                Reference.id,
                Reference.title,
                func.count(UserSession.id).label('usage_count')
            ).outerjoin(UserSession, UserSession.reference_id == Reference.id).group_by(
                Reference.id, Reference.title
            ).order_by(func.count(UserSession.id).desc()).limit(10).all()
        except Exception as e:
            logger.warning(f"Error getting top references: {e}")
            top_references = []
        
        # Recent activity (last 20 sessions)
        recent_sessions = db.query(UserSession).order_by(
            UserSession.created_at.desc()
        ).limit(20).all()
        
        recent_activity = []
        for session in recent_sessions:
            user_email = None
            if session.user_id:
                user = db.query(User).filter(User.id == session.user_id).first()
                user_email = user.email if user else None
            
            analysis = db.query(AnalysisResult).filter(
                AnalysisResult.user_session_id == session.id
            ).first()
            
            recent_activity.append({
                "session_id": str(session.id),
                "user_email": user_email,
                "is_public": session.is_public_demo or session.user_id is None,
                "reference_id": session.reference_id,
                "score": analysis.score if analysis else None,
                "duration": session.duration,
                "created_at": session.created_at.isoformat() if session.created_at else None
            })
        
        # User growth over time (last 30 days)
        user_growth = []
        try:
            for i in range(30, -1, -1):
                date = datetime.utcnow() - timedelta(days=i)
                count = db.query(User).filter(User.created_at <= date).count()
                user_growth.append({
                    "date": date.date().isoformat(),
                    "count": count
                })
        except Exception:
            # If created_at doesn't exist, return empty growth data
            user_growth = []
        
        # Session activity over time (last 30 days)
        session_activity = []
        for i in range(30, -1, -1):
            date = datetime.utcnow() - timedelta(days=i)
            next_date = date + timedelta(days=1)
            count = db.query(UserSession).filter(
                and_(
                    UserSession.created_at >= date,
                    UserSession.created_at < next_date
                )
            ).count()
            session_activity.append({
                "date": date.date().isoformat(),
                "count": count
            })
        
        # Format users_by_role - handle both tuple and RowProxy formats
        users_by_role_dict = {}
        for item in users_by_role:
            if hasattr(item, 'role') and hasattr(item, 'count'):
                users_by_role_dict[item.role] = item.count
            elif isinstance(item, tuple) and len(item) == 2:
                users_by_role_dict[item[0]] = item[1]
            else:
                # Fallback: try to access as dict-like
                try:
                    users_by_role_dict[item['role']] = item['count']
                except (KeyError, TypeError):
                    logger.warning(f"Could not parse user role item: {item}")
        
        # Format sessions_by_role - handle both tuple and RowProxy formats
        sessions_by_role_dict = {}
        for item in sessions_by_role:
            if hasattr(item, 'role') and hasattr(item, 'count'):
                sessions_by_role_dict[item.role] = item.count
            elif isinstance(item, tuple) and len(item) == 2:
                sessions_by_role_dict[item[0]] = item[1]
            else:
                # Fallback: try to access as dict-like
                try:
                    sessions_by_role_dict[item['role']] = item['count']
                except (KeyError, TypeError):
                    logger.warning(f"Could not parse session role item: {item}")
        
        # Format top_references - handle tuple unpacking
        top_refs_list = []
        for item in top_references:
            if isinstance(item, tuple) and len(item) == 3:
                ref_id, ref_title, usage_count = item
                top_refs_list.append({
                    "id": str(ref_id),
                    "title": ref_title,
                    "usage_count": usage_count
                })
            elif hasattr(item, 'id') and hasattr(item, 'title'):
                # It's a Reference object with usage_count as a separate value
                # This shouldn't happen with the current query, but handle it
                top_refs_list.append({
                    "id": str(item.id),
                    "title": item.title,
                    "usage_count": getattr(item, 'usage_count', 0)
                })
            else:
                logger.warning(f"Could not parse top reference item: {item}")
        
        return {
            "users": {
                "total": total_users,
                "by_role": users_by_role_dict,
                "active": active_users,
                "approved_qaris": approved_qaris,
                "pending_qaris": pending_qaris,
                "new_users_7d": new_users_7d,
                "new_users_30d": new_users_30d,
                "growth": user_growth
            },
            "sessions": {
                "total": total_sessions,
                "authenticated": authenticated_sessions,
                "public": public_sessions,
                "by_role": sessions_by_role_dict,
                "recent_7d": recent_sessions_7d,
                "activity": session_activity
            },
            "analyses": {
                "total": total_analyses,
                "average_score": round(float(avg_score), 2)
            },
            "progress": {
                "total_records": total_progress_records,
                "students_with_progress": students_with_progress
            },
            "relationships": {
                "total": total_relationships,
                "active": active_relationships
            },
            "content": {
                "total_references": total_references,
                "public_references": public_references,
                "qari_content": total_qari_content,
                "top_references": top_refs_list
            },
            "recent_activity": recent_activity
        }
    except Exception as e:
        import traceback
        error_trace = traceback.format_exc()
        logger.error(f"Error getting platform statistics: {e}\n{error_trace}")
        raise HTTPException(status_code=500, detail=f"Error getting platform statistics: {str(e)}")

@router.get("/admin/sessions")
async def get_all_sessions(
    limit: int = 100,
    offset: int = 0,
    user_id: Optional[str] = None,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Get all sessions with detailed information."""
    try:
        from database import UserSession, AnalysisResult
        
        query = db.query(UserSession)
        if user_id:
            query = query.filter(UserSession.user_id == user_id)
        
        sessions = query.order_by(UserSession.created_at.desc()).offset(offset).limit(limit).all()
        
        detailed_sessions = []
        for session in sessions:
            # Get user info
            user_email = None
            user_name = None
            user_role = None
            if session.user_id:
                user = db.query(User).filter(User.id == session.user_id).first()
                if user:
                    user_email = user.email
                    user_name = user.full_name
                    user_role = user.role
            
            # Get analysis result
            analysis = db.query(AnalysisResult).filter(
                AnalysisResult.user_session_id == session.id
            ).first()
            
            # Get Qari info if used
            qari_name = None
            if session.qari_id:
                qari = db.query(User).filter(User.id == session.qari_id).first()
                if qari:
                    qari_name = qari.full_name if qari.full_name else qari.email
            
            detailed_sessions.append({
                "session_id": str(session.id),
                "user_id": str(session.user_id) if session.user_id else None,
                "user_email": user_email,
                "user_name": user_name,
                "user_role": user_role,
                "reference_id": session.reference_id,
                "qari_id": str(session.qari_id) if session.qari_id else None,
                "qari_name": qari_name,
                "file_path": session.file_path,
                "duration": session.duration,
                "file_size": session.file_size,
                "is_public_demo": session.is_public_demo,
                "created_at": session.created_at.isoformat() if session.created_at else None,
                "score": analysis.score if analysis else None,
                "verse_scores": analysis.ayat_timing if analysis and analysis.ayat_timing else None,
                "weak_verses": None,  # Will be populated from StudentProgress if available
                "has_analysis": analysis is not None
            })
        
        total_count = query.count()
        
        return {
            "sessions": detailed_sessions,
            "total": total_count,
            "limit": limit,
            "offset": offset
        }
    except Exception as e:
        logger.error(f"Error getting sessions: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/admin/usage-metrics")
async def get_usage_metrics(
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Get platform usage metrics."""
    try:
        from database import UserSession, AnalysisResult, StudentProgress, Reference
        from datetime import datetime, timedelta
        from sqlalchemy import func
        import os
        from pathlib import Path
        
        today = datetime.utcnow().date()
        week_start = datetime.utcnow() - timedelta(days=7)
        
        # Active students today/this week
        active_students_today = db.query(func.count(func.distinct(UserSession.user_id))).filter(
            and_(
                UserSession.user_id.isnot(None),
                func.date(UserSession.created_at) == today
            )
        ).scalar() or 0
        
        active_students_week = db.query(func.count(func.distinct(UserSession.user_id))).filter(
            and_(
                UserSession.user_id.isnot(None),
                UserSession.created_at >= week_start
            )
        ).scalar() or 0
        
        # Recordings made
        recordings_today = db.query(UserSession).filter(
            func.date(UserSession.created_at) == today
        ).count()
        
        recordings_week = db.query(UserSession).filter(
            UserSession.created_at >= week_start
        ).count()
        
        # Assessments completed
        assessments_today = db.query(AnalysisResult).join(
            UserSession, AnalysisResult.user_session_id == UserSession.id
        ).filter(
            func.date(UserSession.created_at) == today
        ).count()
        
        assessments_week = db.query(AnalysisResult).join(
            UserSession, AnalysisResult.user_session_id == UserSession.id
        ).filter(
            UserSession.created_at >= week_start
        ).count()
        
        # Most active Qari
        most_active_qari = db.query(
            User.id,
            User.email,
            User.full_name,
            func.count(UserSession.id).label('session_count')
        ).join(
            UserSession, UserSession.qari_id == User.id
        ).filter(
            User.role == UserRole.QARI
        ).group_by(User.id, User.email, User.full_name).order_by(
            func.count(UserSession.id).desc()
        ).first()
        
        # Storage usage
        uploads_dir = Path(__file__).parent / "uploads"
        total_storage = 0
        if uploads_dir.exists():
            for file_path in uploads_dir.rglob("*"):
                if file_path.is_file():
                    total_storage += file_path.stat().st_size
        
        # Storage per Qari (approximate - count their content files)
        qari_storage = {}
        qaris = db.query(User).filter(User.role == UserRole.QARI).all()
        for qari in qaris:
            # Count references owned by this Qari
            ref_count = db.query(Reference).filter(Reference.owner_id == qari.id).count()
            # Approximate: assume average 5MB per reference
            qari_storage[str(qari.id)] = {
                "qari_name": qari.full_name or qari.email,
                "estimated_mb": ref_count * 5
            }
        
        return {
            "active_students": {
                "today": active_students_today,
                "this_week": active_students_week
            },
            "recordings": {
                "today": recordings_today,
                "this_week": recordings_week,
                "total": db.query(UserSession).count()
            },
            "assessments": {
                "today": assessments_today,
                "this_week": assessments_week,
                "total": db.query(AnalysisResult).count()
            },
            "most_active_qari": {
                "id": str(most_active_qari.id) if most_active_qari else None,
                "name": most_active_qari.full_name if most_active_qari else None,
                "email": most_active_qari.email if most_active_qari else None,
                "session_count": most_active_qari.session_count if most_active_qari else 0
            },
            "storage": {
                "total_mb": round(total_storage / (1024 * 1024), 2),
                "total_gb": round(total_storage / (1024 * 1024 * 1024), 2),
                "by_qari": qari_storage
            }
        }
    except Exception as e:
        logger.error(f"Error getting usage metrics: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


# ============================================================================
# Milestone 4: Certification, Subscriptions, Monitoring
# ============================================================================

@router.post("/admin/sessions/{session_id}/mark-assessment")
async def mark_session_as_assessment(
    session_id: str,
    request: Request,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """
    Mark a session as assessment (immutable for certification).
    Admin and Qari can mark their students' sessions.
    """
    try:
        from assessment_service import assessment_service
        
        client_ip = request.client.host if request.client else None
        user_agent = request.headers.get("user-agent", None)
        
        assessment_service.mark_as_assessment(
            session_id=session_id,
            marked_by_user_id=str(current_user.id),
            db=db,
            ip_address=client_ip,
            user_agent=user_agent
        )
        
        return {
            "success": True,
            "message": f"Session {session_id} marked as assessment (immutable)",
            "session_id": session_id
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error marking session as assessment: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/admin/sessions/assessments")
async def get_assessment_sessions(
    qari_id: Optional[str] = None,
    student_id: Optional[str] = None,
    limit: int = 100,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Get all assessment sessions (Admin only)."""
    try:
        from assessment_service import assessment_service
        
        sessions = assessment_service.get_assessment_sessions(
            qari_id=qari_id,
            student_id=student_id,
            limit=limit,
            db=db
        )
        
        return {
            "assessments": sessions,
            "count": len(sessions)
        }
    except Exception as e:
        logger.error(f"Error getting assessment sessions: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/admin/subscriptions/{user_id}/activate")
async def activate_subscription(
    user_id: str,
    tier: str = "basic",
    duration_days: int = 30,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Activate subscription for a user (Admin only)."""
    try:
        from subscription_service import subscription_service
        
        subscription_service.activate_subscription(
            user_id=user_id,
            tier=tier,
            duration_days=duration_days,
            db=db
        )
        
        return {
            "success": True,
            "message": f"Activated {tier} subscription for user {user_id}",
            "user_id": user_id,
            "tier": tier,
            "duration_days": duration_days
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error activating subscription: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/subscriptions/status")
async def get_subscription_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Get current user's subscription status."""
    try:
        from subscription_service import subscription_service
        
        status = subscription_service.check_subscription_status(
            user_id=str(current_user.id),
            db=db
        )
        
        return status
    except Exception as e:
        logger.error(f"Error getting subscription status: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/admin/qari/{qari_id}/commission")
async def get_qari_commission(
    qari_id: str,
    month: int,
    year: int,
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Get Qari's commission for a specific month (Admin only)."""
    try:
        from subscription_service import subscription_service
        
        commission = subscription_service.calculate_monthly_commission(
            qari_id=qari_id,
            month=month,
            year=year,
            db=db
        )
        
        return commission
    except Exception as e:
        logger.error(f"Error calculating commission: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/admin/qari-withdrawals")
def admin_qari_withdrawals(current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    """List payout requests without exposing encrypted account numbers."""
    rows = db.query(QariWithdrawal, User).join(User, User.id == QariWithdrawal.qari_id).order_by(QariWithdrawal.requested_at.desc()).all()
    return [{
        "id": str(row.id), "qari_name": qari.full_name or qari.email, "qari_email": qari.email,
        "amount_cents": row.amount_cents, "currency": row.currency, "status": row.status,
        "account_holder_name": row.account_holder_name, "bank_name": row.bank_name,
        "account_number_masked": f"•••• {row.account_number_last4}",
        "requested_at": row.requested_at.isoformat(), "processed_at": row.processed_at.isoformat() if row.processed_at else None,
        "payment_reference": row.payment_reference, "admin_notes": row.admin_notes,
    } for row, qari in rows]


@router.get("/admin/qari-withdrawals/{withdrawal_id}/bank-details")
def admin_withdrawal_bank_details(withdrawal_id: UUID, response: Response, current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    from qari_earnings_service import decrypt_account_number
    row = db.query(QariWithdrawal).filter(QariWithdrawal.id == withdrawal_id).first()
    if not row:
        raise HTTPException(404, "Permohonan pengeluaran tidak ditemui")
    try:
        number = decrypt_account_number(row.account_number_encrypted)
    except Exception:
        logger.exception("Unable to decrypt withdrawal bank details")
        raise HTTPException(500, "Maklumat bank tidak dapat dibuka")
    db.add(AuditLog(action="view_qari_withdrawal_bank", entity_type="qari_withdrawal", entity_id=str(row.id), user_id=current_user.id))
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"account_number": number}


@router.patch("/admin/qari-withdrawals/{withdrawal_id}")
def admin_update_qari_withdrawal(withdrawal_id: UUID, payload: AdminWithdrawalUpdate, background_tasks: BackgroundTasks, current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    if payload.status not in {"processing", "paid", "rejected"}:
        raise HTTPException(400, "Status pengeluaran tidak sah")
    row = db.query(QariWithdrawal).filter(QariWithdrawal.id == withdrawal_id).with_for_update().first()
    if not row:
        raise HTTPException(404, "Permohonan pengeluaran tidak ditemui")
    if row.status in {"paid", "rejected"}:
        raise HTTPException(400, "Permohonan ini telah dimuktamadkan")
    if payload.status == "paid" and not (payload.payment_reference or "").strip():
        raise HTTPException(400, "Nombor rujukan pembayaran diperlukan")
    earnings = db.query(QariEarning).filter(QariEarning.withdrawal_id == row.id).with_for_update().all()
    row.status = payload.status
    row.payment_reference = (payload.payment_reference or "").strip() or None
    row.admin_notes = (payload.admin_notes or "").strip() or None
    row.processed_by = current_user.id
    row.processed_at = datetime.utcnow() if payload.status in {"paid", "rejected"} else None
    for earning in earnings:
        if payload.status == "paid":
            earning.status = "paid"
            earning.paid_at = row.processed_at
        elif payload.status == "rejected":
            earning.status = "available"
            earning.withdrawal_id = None
    db.add(AuditLog(action=f"qari_withdrawal_{payload.status}", entity_type="qari_withdrawal", entity_id=str(row.id), user_id=current_user.id, new_values={"payment_reference": row.payment_reference, "notes": row.admin_notes}))
    qari = db.query(User).filter(User.id == row.qari_id).first() if payload.status == "paid" else None
    recipient = (qari.email, qari.full_name or qari.email, row.amount_cents) if qari and qari.email else None
    db.commit()
    if recipient:
        from qari_withdrawal_notification import send_paid_notification
        background_tasks.add_task(send_paid_notification, *recipient)
    return {"id": str(row.id), "status": row.status}


@router.post("/admin/qari-withdrawals/{withdrawal_id}/notify-paid")
def admin_notify_paid_withdrawal(withdrawal_id: UUID, current_user: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    row = db.query(QariWithdrawal).filter(QariWithdrawal.id == withdrawal_id).first()
    if not row:
        raise HTTPException(404, "Permohonan pengeluaran tidak ditemui")
    if row.status != "paid":
        raise HTTPException(400, "Notifikasi ini hanya untuk permohonan yang telah dibayar")
    qari = db.query(User).filter(User.id == row.qari_id).first()
    if not qari or not qari.email:
        raise HTTPException(400, "E-mel Qari tidak ditemui")
    from qari_withdrawal_notification import send_paid_notification
    if not send_paid_notification(qari.email, qari.full_name or qari.email, row.amount_cents):
        raise HTTPException(502, "Notifikasi gagal dihantar. Sila cuba semula.")
    db.add(AuditLog(action="qari_withdrawal_paid_notification", entity_type="qari_withdrawal", entity_id=str(row.id), user_id=current_user.id))
    db.commit()
    return {"status": "accepted"}


@router.get("/admin/system-health")
async def get_system_health(
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Get comprehensive system health metrics (Admin only)."""
    try:
        from monitoring_service import monitoring_service
        
        health = monitoring_service.get_system_health(db=db)
        
        return health
    except Exception as e:
        logger.error(f"Error getting system health: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/admin/processing-status")
async def get_processing_status(
    current_user: User = Depends(get_current_admin_user)
):
    """Get audio processing queue status (Admin only)."""
    try:
        from monitoring_service import monitoring_service
        
        status = monitoring_service.get_processing_status()
        
        return status
    except Exception as e:
        logger.error(f"Error getting processing status: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/admin/storage-metrics")
async def get_storage_metrics(
    current_user: User = Depends(get_current_admin_user)
):
    """Get detailed storage metrics (Admin only)."""
    try:
        from monitoring_service import monitoring_service
        
        metrics = monitoring_service.get_storage_metrics()
        
        return metrics
    except Exception as e:
        logger.error(f"Error getting storage metrics: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/admin/subscription-statistics")
async def get_subscription_statistics(
    current_user: User = Depends(get_current_admin_user),
    db: Session = Depends(get_db)
):
    """Get subscription statistics (Admin only)."""
    try:
        from subscription_service import subscription_service
        
        stats = subscription_service.get_subscription_statistics(db=db)
        
        return stats
    except Exception as e:
        logger.error(f"Error getting subscription statistics: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
