"""HTTP API for Tarannum.ai courses and the three official certificate types."""
from __future__ import annotations

import hashlib
import io
import os
import secrets
import statistics
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import exists, or_
from sqlalchemy.orm import Session
from PIL import Image
import qrcode

from auth import get_current_admin_user, get_current_qari_user, get_current_student_user, get_current_user
from certification_service import (
    certificate_public_payload,
    course_completion_deadline,
    decide_application,
    recalculate_enrollment,
    required_recording_count,
    submit_competency_application,
    validate_course_reassessment,
)
from certificate_renderer import render_certificate_pdf
from database import (
    Certificate,
    CertificateEvent,
    CertificateApplication,
    CertificationNotification,
    Course,
    CourseEnrollment,
    AnalysisResult,
    QariSignature,
    Reference,
    User,
    UserSession,
    get_db,
    QariContent, StudentQariRelationship,
    CEOSignature, AuditLog,
    AssessmentPayment, AssessmentPaymentAttempt,
)


router = APIRouter(prefix="/api/certification", tags=["certification"])

# Hold publication for the 19 September 2026 Muazzin course while the final
# recipient list is reviewed. Issued records remain valid and admin-visible.
HELD_CERTIFICATE_COURSE_IDS = {UUID("11c98b50-8b68-4a03-89aa-8a468c7fc275")}
# Only these five reviewed attendance certificates may be shown to students.
# The second Aizatt certificate and later course certificates remain on hold.
RELEASED_MUAZZIN_CERTIFICATE_IDS = {
    UUID("c64def3f-4793-4c30-8249-7c426c0ea3a6"),  # Ariffin
    UUID("1f1bc193-3337-4b31-abc9-9b7ccf93c952"),  # Mohamad Nor
    UUID("ec5ffa40-bd71-4f78-8d75-56f41b1fc005"),  # Mohammad Aizatt
    UUID("49e77661-c045-47cb-84c3-c4148c9ffdbe"),  # Mohd Nayan
    UUID("26594796-74cb-447e-a780-3ac01d3c60eb"),  # Rais
}


def certificate_publication_held(certificate: Certificate) -> bool:
    return (certificate.course_id in HELD_CERTIFICATE_COURSE_IDS
            and not getattr(certificate, "publication_released", False)
            and certificate.id not in RELEASED_MUAZZIN_CERTIFICATE_IDS)


def missing_certificate_profile_fields(user: User) -> list[str]:
    """Fields a student must complete before an issued certificate is accessible."""
    fields = (
        ("Nama penuh", user.full_name),
        ("No. kad pengenalan", user.ic_number),
        ("Alamat", user.address),
        ("No. telefon", user.phone_number),
    )
    return [label for label, value in fields if not (value or "").strip()]


class CourseCreate(BaseModel):
    title: str = Field(min_length=3, max_length=240)
    certificate_course_title: str = Field(min_length=3, max_length=240)
    competency_name: str = Field(min_length=3, max_length=240)
    certificate_category: str
    reference_id: str
    starts_at: datetime
    duration_minutes: int = Field(default=360, ge=30, le=1440)
    location: str = Field(min_length=2, max_length=240)
    required_practice_minutes: int = Field(default=60, ge=15, le=600)
    completion_window_days: int = Field(default=30, ge=1, le=365)
    qari_id: Optional[UUID] = None


class EnrollStudents(BaseModel):
    student_ids: List[UUID]


class AttendanceUpdate(BaseModel):
    attendance_status: str


class CourseJoinLinkUpdate(BaseModel):
    rotate: bool = False
    enabled: Optional[bool] = None


class CompetencyApplicationCreate(BaseModel):
    session_id: UUID
    certificate_type: str
    course_id: Optional[UUID] = None


class PrivateAssessmentCheckoutCreate(BaseModel):
    session_id: UUID
    certificate_type: str


class CourseReassessmentCheckoutCreate(BaseModel):
    session_id: UUID
    certificate_type: str
    course_id: UUID


class QariDecision(BaseModel):
    decision: str
    grade: Optional[str] = None
    notes: Optional[str] = Field(default=None, max_length=2000)
    assessment: Dict[str, int]
    critical_error: bool = False


class RevokeCertificate(BaseModel):
    reason: str = Field(min_length=5, max_length=1000)


def _course_payload(course: Course, reference: Reference) -> dict:
    return {
        "id": str(course.id),
        "qari_id": str(course.qari_id) if course.qari_id else None,
        "title": course.title,
        "certificate_course_title": course.certificate_course_title or course.title,
        "competency_name": course.competency_name,
        "certificate_category": course.certificate_category,
        "reference_id": course.reference_id,
        "reference_title": reference.title,
        "reference_duration_seconds": reference.duration,
        "required_practice_seconds": course.required_practice_seconds,
        "required_recording_count": required_recording_count(course.required_practice_seconds, reference.duration),
        "starts_at": course.starts_at.isoformat(),
        "duration_minutes": course.duration_minutes,
        "location": course.location,
        "required_practice_minutes": round(course.required_practice_seconds / 60),
        "completion_window_days": course.completion_window_days,
        "completion_deadline": course_completion_deadline(course).isoformat(),
        "status": course.status,
        "join_enabled": bool(course.join_enabled),
        "join_expires_at": course.join_expires_at.isoformat() if course.join_expires_at else None,
    }


def _default_join_expiry(course: Course) -> datetime:
    return course.starts_at + timedelta(minutes=course.duration_minutes, hours=2)


def _new_course_join_pin(db: Session) -> str:
    for _ in range(20):
        pin = f"{secrets.randbelow(1_000_000):06d}"
        if not db.query(Course.id).filter(Course.join_pin == pin).first():
            return pin
    raise HTTPException(503, "Kod penyertaan tidak dapat dijana. Sila cuba lagi.")


def _ensure_course_join_code(course: Course, db: Session) -> None:
    if not course.join_code:
        course.join_code = secrets.token_urlsafe(32)
    if not course.join_pin:
        course.join_pin = _new_course_join_pin(db)
    if not course.join_expires_at:
        course.join_expires_at = _default_join_expiry(course)


def _course_join_url(course: Course) -> str:
    frontend_url = os.getenv("FRONTEND_URL", "https://tarannum.ai").strip().rstrip("/")
    return f"{frontend_url}/course/join/{course.join_code}"


def _joinable_course(db: Session, token: str) -> tuple[Course, Reference, User]:
    course = db.query(Course).filter(or_(Course.join_code == token, Course.join_pin == token)).first()
    if not course or not course.join_enabled or course.status != "published":
        raise HTTPException(404, "Pautan penyertaan kursus tidak sah atau telah ditutup")
    if course.join_expires_at and course.join_expires_at < datetime.utcnow():
        raise HTTPException(410, "Tempoh penyertaan QR kursus telah tamat")
    reference = db.query(Reference).filter(Reference.id == course.reference_id).first()
    qari = db.query(User).filter(
        User.id == course.qari_id,
        User.role == "qari",
        User.account_type == "qari",
        User.is_active == True,
        User.is_approved == True,
    ).first()
    if not reference or not qari:
        raise HTTPException(409, "Maklumat Qari atau rujukan kursus belum lengkap")
    return course, reference, qari


@router.post("/admin/courses")
def create_course(payload: CourseCreate, admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    if payload.certificate_category not in {"tarannum", "azan"}:
        raise HTTPException(400, "certificate_category must be tarannum or azan")
    reference = db.query(Reference).filter(Reference.id == payload.reference_id).first()
    if not reference:
        raise HTTPException(404, "Reference not found")
    if payload.qari_id:
        _validate_course_qari(db, payload.qari_id, payload.reference_id)
    course = Course(
        title=payload.title.strip(),
        certificate_course_title=payload.certificate_course_title.strip(),
        competency_name=payload.competency_name.strip(),
        certificate_category=payload.certificate_category,
        reference_id=payload.reference_id,
        starts_at=payload.starts_at.astimezone(timezone.utc).replace(tzinfo=None) if payload.starts_at.tzinfo else payload.starts_at,
        duration_minutes=payload.duration_minutes,
        location=payload.location.strip(),
        completion_window_days=payload.completion_window_days,
        required_practice_seconds=payload.required_practice_minutes * 60,
        status="published",
        created_by=admin.id,
        qari_id=payload.qari_id,
        join_code=secrets.token_urlsafe(32),
        join_pin=_new_course_join_pin(db),
    )
    course.join_expires_at = _default_join_expiry(course)
    db.add(course)
    db.commit()
    db.refresh(course)
    return _course_payload(course, reference)


def _course_manager(user):
    if user.role not in {'admin', 'qari'} or not user.is_active:
        raise HTTPException(403, 'Only Admin or Qari may manage courses')
    if user.role == 'qari' and not user.is_approved:
        raise HTTPException(403, 'Qari approval required')
    if user.role == 'qari' and user.account_type != 'qari':
        raise HTTPException(403, 'Only a verified Qari may manage courses')


def _professional_qari(qari: User = Depends(get_current_qari_user)) -> User:
    if qari.account_type != 'qari':
        raise HTTPException(403, 'Only a verified Qari may perform this action')
    return qari


def _managed_course(db, course_id, user):
    _course_manager(user)
    course = db.query(Course).filter(Course.id == course_id).first()
    if not course or (user.role != 'admin' and course.qari_id != user.id):
        raise HTTPException(404, 'Course not found')
    return course


def _validate_course_qari(db, qari_id, reference_id):
    qari = db.query(User).filter(User.id == qari_id, User.role == 'qari', User.account_type == 'qari',
        User.is_active == True, User.is_approved == True).first()
    content = db.query(QariContent).filter(QariContent.qari_id == qari_id,
        QariContent.reference_id == reference_id, QariContent.is_active == True).first()
    if not qari or not content:
        raise HTTPException(400, 'Select an approved active Qari and a reference in their library')


@router.get('/managed/courses')
def managed_courses(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _course_manager(user)
    query = db.query(Course, Reference).join(Reference, Reference.id == Course.reference_id)
    if user.role != 'admin': query = query.filter(Course.qari_id == user.id)
    return [_course_payload(c, r) for c, r in query.order_by(Course.starts_at.desc()).all()]


@router.post('/managed/courses')
def managed_create_course(payload: CourseCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _course_manager(user)
    if user.role == 'qari': payload.qari_id = user.id
    if not payload.qari_id: raise HTTPException(400, 'Select the course Qari')
    return create_course(payload, user, db)


@router.post('/managed/courses/{course_id}/join-link')
def managed_course_join_link(course_id: UUID, payload: CourseJoinLinkUpdate,
        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    course = _managed_course(db, course_id, user)
    if payload.rotate or not course.join_code:
        course.join_code = secrets.token_urlsafe(32)
        course.join_pin = _new_course_join_pin(db)
    if payload.enabled is not None:
        course.join_enabled = payload.enabled
    _ensure_course_join_code(course, db)
    db.commit()
    return {
        "course_id": str(course.id),
        "join_url": _course_join_url(course),
        "manual_code": course.join_pin,
        "enabled": bool(course.join_enabled),
        "expires_at": course.join_expires_at.isoformat() if course.join_expires_at else None,
    }


@router.get('/managed/courses/{course_id}/join-qr')
def managed_course_join_qr(course_id: UUID, user: User = Depends(get_current_user),
        db: Session = Depends(get_db)):
    course = _managed_course(db, course_id, user)
    _ensure_course_join_code(course, db)
    db.commit()
    image = qrcode.make(_course_join_url(course))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return Response(
        content=buffer.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "private, no-store"},
    )


@router.get('/student/course-join/{token}')
def student_course_join_preview(token: str,
        student: User = Depends(get_current_student_user), db: Session = Depends(get_db)):
    course, reference, qari = _joinable_course(db, token)
    enrollment = db.query(CourseEnrollment).filter(
        CourseEnrollment.course_id == course.id,
        CourseEnrollment.student_id == student.id,
    ).first()
    return {
        "course": _course_payload(course, reference),
        "qari_name": qari.full_name or qari.email,
        "already_joined": enrollment is not None,
    }


@router.post('/student/course-join/{token}')
def student_course_join(token: str,
        student: User = Depends(get_current_student_user), db: Session = Depends(get_db)):
    course, reference, qari = _joinable_course(db, token)
    enrollment = db.query(CourseEnrollment).filter(
        CourseEnrollment.course_id == course.id,
        CourseEnrollment.student_id == student.id,
    ).first()
    created = False
    if not enrollment:
        enrollment = CourseEnrollment(
            course_id=course.id,
            student_id=student.id,
            enrollment_source="qr",
            required_recording_count=required_recording_count(
                course.required_practice_seconds, reference.duration
            ),
        )
        db.add(enrollment)
        created = True

    active_relationships = db.query(StudentQariRelationship).filter(
        StudentQariRelationship.student_id == student.id,
        StudentQariRelationship.is_active == True,
    ).all()
    target_relationship = next(
        (row for row in active_relationships if row.qari_id == qari.id), None
    )
    for relationship in active_relationships:
        if relationship.qari_id != qari.id:
            relationship.is_active = False
    if target_relationship is None:
        target_relationship = db.query(StudentQariRelationship).filter(
            StudentQariRelationship.student_id == student.id,
            StudentQariRelationship.qari_id == qari.id,
        ).order_by(StudentQariRelationship.joined_at.desc()).first()
        if target_relationship:
            target_relationship.is_active = True
            target_relationship.last_active = datetime.utcnow()
        else:
            db.add(StudentQariRelationship(
                student_id=student.id,
                qari_id=qari.id,
                is_active=True,
                commission_rate=qari.commission_rate or 0.0,
            ))

    db.commit()
    db.refresh(enrollment)
    return {
        "joined": True,
        "created": created,
        "course_id": str(course.id),
        "course_title": course.title,
        "qari_id": str(qari.id),
        "qari_name": qari.full_name or qari.email,
        "reference_id": course.reference_id,
        "reference_title": reference.title,
        "attendance_status": enrollment.attendance_status,
        "training_path": f"/training?course={course.id}&reference={course.reference_id}",
    }


@router.get('/managed/context')
def managed_course_context(qari_id: Optional[UUID] = None, search: str = '',
        registered_from: Optional[date] = None, registered_to: Optional[date] = None,
        sort: str = Query('name', pattern='^(name|newest|oldest)$'),
        offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _course_manager(user)
    owner = user.id if user.role == 'qari' else qari_id
    qaris = db.query(User).filter(User.role == 'qari', User.account_type == 'qari', User.is_active == True, User.is_approved == True)
    if user.role == 'qari': qaris = qaris.filter(User.id == user.id)
    students = db.query(User).filter(User.role == 'student', User.is_active == True)
    if user.role == 'qari':
        students = students.join(StudentQariRelationship, StudentQariRelationship.student_id == User.id).filter(
            StudentQariRelationship.qari_id == user.id, StudentQariRelationship.is_active == True)
    if search.strip():
        from sqlalchemy import or_
        pattern = '%' + search.strip()[:120] + '%'
        students = students.filter(or_(User.full_name.ilike(pattern), User.email.ilike(pattern)))
    if registered_from and registered_to and registered_from > registered_to:
        raise HTTPException(400, 'Tarikh mula mesti sebelum atau sama dengan tarikh akhir')
    # Date inputs are Malaysian calendar dates; timestamps are stored in UTC.
    from datetime import timezone as tz
    malaysia = tz(timedelta(hours=8))
    if registered_from:
        students = students.filter(User.created_at >= datetime.combine(registered_from, datetime.min.time(), malaysia).astimezone(timezone.utc))
    if registered_to:
        students = students.filter(User.created_at < datetime.combine(registered_to + timedelta(days=1), datetime.min.time(), malaysia).astimezone(timezone.utc))
    total = students.count()
    ordering = {'name': User.full_name.asc(), 'newest': User.created_at.desc(), 'oldest': User.created_at.asc()}[sort]
    from qari_service import qari_service
    return {'qaris': [{'id': str(q.id), 'name': q.full_name or q.email} for q in qaris.all()],
        'references': qari_service.get_qari_content(str(owner), db=db) if owner else [],
        'students': [{'id': str(s.id), 'name': s.full_name or s.email, 'email': s.email,
            'registered_at': s.created_at.isoformat() if s.created_at else None}
            for s in students.order_by(ordering, User.id).offset(offset).limit(limit).all()],
        'student_total': total, 'student_offset': offset, 'student_limit': limit}


@router.post('/managed/courses/{course_id}/enroll')
def managed_enroll(course_id: UUID, payload: EnrollStudents,
        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _managed_course(db, course_id, user)
    if user.role == 'qari':
        assigned = {r[0] for r in db.query(StudentQariRelationship.student_id).filter(
            StudentQariRelationship.qari_id == user.id, StudentQariRelationship.is_active == True,
            StudentQariRelationship.student_id.in_(payload.student_ids)).all()}
        if not set(payload.student_ids).issubset(assigned):
            raise HTTPException(403, 'Only assigned students may be enrolled by this Qari')
    return enroll_students(course_id, payload, user, db)


@router.get('/managed/courses/{course_id}/enrollments')
def managed_enrollments(course_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    course = _managed_course(db, course_id, user)
    rows = course_enrollments(course_id, user, db)
    # Course dates are displayed and managed in Malaysia time (UTC+8), while
    # database timestamps are stored as naive UTC values.
    malaysia_offset = timedelta(hours=8)
    local_course_date = (course.starts_at + malaysia_offset).date()
    next_local_midnight_utc = datetime.combine(
        local_course_date + timedelta(days=1), datetime.min.time()
    ) - malaysia_offset
    completion_end = course_completion_deadline(course)
    for row in rows:
        enrollment = db.query(CourseEnrollment).filter(CourseEnrollment.id == row['id']).first()
        progress = recalculate_enrollment(db, enrollment, actor_id=user.id)
        row.update(valid_recording_count=enrollment.valid_recording_count,
            required_recording_count=enrollment.required_recording_count, eligible=progress['eligible'])
        recording_query = db.query(UserSession).filter(
            UserSession.user_id == enrollment.student_id,
            UserSession.reference_id == course.reference_id,
            UserSession.created_at >= course.starts_at,
            UserSession.created_at <= completion_end,
            (UserSession.file_path.isnot(None) | UserSession.cloud_storage_path.isnot(None)),
        )
        on_course_date = recording_query.filter(
            UserSession.created_at < next_local_midnight_utc
        ).count()
        after_course_date = recording_query.filter(
            UserSession.created_at >= next_local_midnight_utc
        ).count()
        application = db.query(CertificateApplication).filter(CertificateApplication.course_id == course_id,
            CertificateApplication.student_id == enrollment.student_id).order_by(CertificateApplication.submitted_at.desc()).first()
        row['competency_status'] = application.status if application else 'not_applied'
        valid_certificates = db.query(Certificate.certificate_type).filter(
            Certificate.course_id == course_id,
            Certificate.student_id == enrollment.student_id,
            Certificate.status == 'valid',
        ).all()
        certificate_types = {certificate_type for certificate_type, in valid_certificates}
        row.update(
            total_recording_count=on_course_date + after_course_date,
            course_date_recording_count=on_course_date,
            post_course_recording_count=after_course_date,
            attendance_certificate_status='issued' if 'attendance' in certificate_types else 'not_issued',
            competency_certificate_status='issued' if certificate_types.intersection(
                {'competency_azan', 'competency_tarannum'}
            ) else 'not_issued',
        )
    db.commit()
    return rows


def _score_band(score: float) -> str:
    if score >= 90:
        return '90–100'
    if score >= 75:
        return '75–89'
    if score >= 60:
        return '60–74'
    return '<60'


@router.get('/managed/courses/{course_id}/performance')
def managed_course_performance(course_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Read-only course analytics for the reusable admin/Qari infographic."""
    course = _managed_course(db, course_id, user)
    reference = db.query(Reference).filter(Reference.id == course.reference_id).first()
    enrollments = db.query(CourseEnrollment, User).join(
        User, User.id == CourseEnrollment.student_id
    ).filter(CourseEnrollment.course_id == course_id).order_by(User.full_name.asc()).all()
    student_ids = [enrollment.student_id for enrollment, _ in enrollments]

    completion_end = course_completion_deadline(course)
    malaysia_offset = timedelta(hours=8)
    local_course_date = (course.starts_at + malaysia_offset).date()
    next_local_midnight_utc = datetime.combine(
        local_course_date + timedelta(days=1), datetime.min.time()
    ) - malaysia_offset
    scored_rows = []
    recording_rows = []
    if student_ids:
        scored_rows = db.query(UserSession, AnalysisResult).join(
            AnalysisResult, AnalysisResult.user_session_id == UserSession.id
        ).filter(
            UserSession.user_id.in_(student_ids),
            UserSession.reference_id == course.reference_id,
            UserSession.created_at >= course.starts_at,
            UserSession.created_at <= completion_end,
        ).all()
        recording_rows = db.query(UserSession).filter(
            UserSession.user_id.in_(student_ids),
            UserSession.reference_id == course.reference_id,
            UserSession.created_at >= course.starts_at,
            UserSession.created_at <= completion_end,
            or_(UserSession.file_path.isnot(None), UserSession.cloud_storage_path.isnot(None)),
        ).all()

    applications = db.query(CertificateApplication).filter(
        CertificateApplication.course_id == course_id
    ).all()
    certificates = db.query(Certificate).filter(Certificate.course_id == course_id).all()
    application_by_student = {}
    for application in sorted(applications, key=lambda row: row.submitted_at or datetime.min):
        application_by_student[application.student_id] = application

    recordings_by_student: Dict[UUID, list] = {student_id: [] for student_id in student_ids}
    for session, analysis in scored_rows:
        recordings_by_student.setdefault(session.user_id, []).append((session, analysis))
    all_recordings_by_student: Dict[UUID, list] = {student_id: [] for student_id in student_ids}
    for session in recording_rows:
        all_recordings_by_student.setdefault(session.user_id, []).append(session)

    participant_rows = []
    best_scores = []
    for enrollment, student in enrollments:
        recordings = recordings_by_student.get(enrollment.student_id, [])
        all_recordings = all_recordings_by_student.get(enrollment.student_id, [])
        course_date_recordings = sum(
            session.created_at < next_local_midnight_utc for session in all_recordings
        )
        post_course_date_recordings = sum(
            session.created_at >= next_local_midnight_utc for session in all_recordings
        )
        scores = [float(analysis.score) for _, analysis in recordings]
        best_score = max(scores) if scores else None
        if best_score is not None:
            best_scores.append(best_score)
        application = application_by_student.get(enrollment.student_id)
        participant_rows.append({
            'student_id': str(enrollment.student_id),
            'student_name': (student.full_name or student.email or 'PESERTA').upper(),
            'attendance_status': enrollment.attendance_status,
            'valid_recording_count': enrollment.valid_recording_count,
            'required_recording_count': enrollment.required_recording_count,
            'credited_practice_minutes': round((enrollment.credited_practice_seconds or 0) / 60, 1),
            'recording_count': len(all_recordings),
            'course_date_recording_count': course_date_recordings,
            'post_course_recording_count': post_course_date_recordings,
            'average_score': round(sum(scores) / len(scores), 1) if scores else None,
            'best_score': round(best_score, 1) if best_score is not None else None,
            'ai_qualified': bool(best_score is not None and best_score >= 75),
            'qari_status': application.status if application else 'not_applied',
        })

    scores = [float(analysis.score) for _, analysis in scored_rows]
    attendance_count = sum(enrollment.attendance_status == 'attended' for enrollment, _ in enrollments)
    practice_complete = sum(
        enrollment.attendance_status == 'attended' and (
            enrollment.eligibility_override or
            (enrollment.required_recording_count > 0 and enrollment.valid_recording_count >= enrollment.required_recording_count)
        ) for enrollment, _ in enrollments
    )
    score_bands = {label: 0 for label in ('<60', '60–74', '75–89', '90–100')}
    for score in scores:
        score_bands[_score_band(score)] += 1
    best_score_bands = {label: 0 for label in ('<60', '60–74', '75–89', '90–100')}
    for score in best_scores:
        best_score_bands[_score_band(score)] += 1

    application_counts = {status: sum(row.status == status for row in applications) for status in (
        'pending', 'approved', 'rejected', 'resubmission_requested'
    )}
    attendance_certificates = sum(row.certificate_type == 'attendance' and row.status == 'valid' for row in certificates)
    competency_certificates = sum(row.certificate_type in ('competency_azan', 'competency_tarannum') and row.status == 'valid' for row in certificates)
    scoring_versions: Dict[str, int] = {}
    for session, _ in scored_rows:
        version = session.scoring_version or 'Tidak direkodkan'
        scoring_versions[version] = scoring_versions.get(version, 0) + 1

    return {
        'course': {
            **_course_payload(course, reference),
            'completion_deadline': completion_end.isoformat(),
        },
        'overview': {
            'participants': len(enrollments),
            'attended': attendance_count,
            'attendance_rate': round(attendance_count * 100 / len(enrollments), 1) if enrollments else 0,
            'practice_complete': practice_complete,
            'practice_completion_rate': round(practice_complete * 100 / len(enrollments), 1) if enrollments else 0,
            'valid_recordings': sum(enrollment.valid_recording_count for enrollment, _ in enrollments),
            'scored_recordings': len(scores),
            'total_practice_hours': round(sum((enrollment.credited_practice_seconds or 0) for enrollment, _ in enrollments) / 3600, 1),
        },
        'scores': {
            'average': round(sum(scores) / len(scores), 1) if scores else None,
            'median': round(statistics.median(scores), 1) if scores else None,
            'highest': round(max(scores), 1) if scores else None,
            'lowest': round(min(scores), 1) if scores else None,
            'recordings_at_60': sum(score >= 60 for score in scores),
            'recordings_at_75': sum(score >= 75 for score in scores),
            'students_at_75': sum(score >= 75 for score in best_scores),
            'recording_distribution': score_bands,
            'participant_best_distribution': best_score_bands,
            'versions': scoring_versions,
        },
        'funnel': [
            {'label': 'Berdaftar', 'count': len(enrollments)},
            {'label': 'Hadir', 'count': attendance_count},
            {'label': 'Latihan lengkap', 'count': practice_complete},
            {'label': 'Skor AI ≥75%', 'count': sum(score >= 75 for score in best_scores)},
            {'label': 'Hantar kepada qari', 'count': len(applications)},
            {'label': 'Lulus penilaian qari', 'count': application_counts['approved']},
            {'label': 'Sijil kompetensi', 'count': competency_certificates},
        ],
        'certification': {
            'applications': len(applications),
            **application_counts,
            'attendance_certificates': attendance_certificates,
            'competency_certificates': competency_certificates,
        },
        'participants': participant_rows,
        'generated_at': datetime.utcnow().isoformat(),
    }


@router.patch('/managed/enrollments/{enrollment_id}/attendance')
def managed_attendance(enrollment_id: UUID, payload: AttendanceUpdate,
        user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    enrollment = db.query(CourseEnrollment).filter(CourseEnrollment.id == enrollment_id).first()
    if not enrollment: raise HTTPException(404, 'Enrollment not found')
    _managed_course(db, enrollment.course_id, user)
    return update_attendance(enrollment_id, payload, user, db)


@router.get("/admin/courses")
def list_courses(admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    rows = db.query(Course, Reference).join(Reference, Reference.id == Course.reference_id).order_by(Course.starts_at.desc()).all()
    return [_course_payload(course, reference) for course, reference in rows]


@router.post("/admin/courses/{course_id}/enroll")
def enroll_students(course_id: UUID, payload: EnrollStudents, admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    course = db.query(Course).filter(Course.id == course_id).first()
    if not course:
        raise HTTPException(404, "Course not found")
    reference = db.query(Reference).filter(Reference.id == course.reference_id).first()
    required = required_recording_count(course.required_practice_seconds, reference.duration)
    created = 0
    for student_id in set(payload.student_ids):
        student = db.query(User).filter(User.id == student_id, User.role == "student").first()
        if not student:
            continue
        exists = db.query(CourseEnrollment).filter(
            CourseEnrollment.course_id == course.id,
            CourseEnrollment.student_id == student.id,
        ).first()
        if not exists:
            db.add(CourseEnrollment(course_id=course.id, student_id=student.id, required_recording_count=required))
            created += 1
    db.commit()
    return {"created": created, "required_recording_count": required}


@router.get("/admin/courses/{course_id}/enrollments")
def course_enrollments(course_id: UUID, admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    rows = (
        db.query(CourseEnrollment, User)
        .join(User, User.id == CourseEnrollment.student_id)
        .filter(CourseEnrollment.course_id == course_id)
        .order_by(User.full_name.asc(), User.email.asc())
        .all()
    )
    return [{
        "id": str(enrollment.id),
        "student_id": str(student.id),
        "student_name": student.full_name or student.email,
        "student_email": student.email,
        "attendance_status": enrollment.attendance_status,
        "valid_recording_count": enrollment.valid_recording_count,
        "required_recording_count": enrollment.required_recording_count,
        "practice_completed_at": enrollment.practice_completed_at.isoformat() if enrollment.practice_completed_at else None,
    } for enrollment, student in rows]


@router.patch("/admin/enrollments/{enrollment_id}/attendance")
def update_attendance(enrollment_id: UUID, payload: AttendanceUpdate, admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    if payload.attendance_status not in {"attended", "absent", "registered"}:
        raise HTTPException(400, "Invalid attendance status")
    enrollment = db.query(CourseEnrollment).filter(CourseEnrollment.id == enrollment_id).first()
    if not enrollment:
        raise HTTPException(404, "Enrollment not found")
    enrollment.attendance_status = payload.attendance_status
    enrollment.attendance_verified_at = datetime.utcnow() if payload.attendance_status != "registered" else None
    enrollment.attendance_verified_by = admin.id if payload.attendance_status != "registered" else None
    result = recalculate_enrollment(db, enrollment, actor_id=admin.id)
    db.commit()
    return result


@router.post("/admin/enrollments/{enrollment_id}/recalculate")
def recalculate_admin(enrollment_id: UUID, admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    enrollment = db.query(CourseEnrollment).filter(CourseEnrollment.id == enrollment_id).first()
    if not enrollment:
        raise HTTPException(404, "Enrollment not found")
    result = recalculate_enrollment(db, enrollment, actor_id=admin.id)
    db.commit()
    return result


@router.get("/student/courses")
def student_courses(student: User = Depends(get_current_student_user), db: Session = Depends(get_db)):
    enrollments = db.query(CourseEnrollment).filter(CourseEnrollment.student_id == student.id).order_by(CourseEnrollment.enrolled_at.desc()).all()
    result = []
    for enrollment in enrollments:
        progress = recalculate_enrollment(db, enrollment, actor_id=student.id)
        course = db.query(Course).filter(Course.id == enrollment.course_id).first()
        progress["title"] = course.title
        progress["starts_at"] = course.starts_at.isoformat()
        result.append(progress)
    db.commit()
    return result


@router.post("/student/competency-applications")
def create_competency_application(payload: CompetencyApplicationCreate, student: User = Depends(get_current_student_user), db: Session = Depends(get_db)):
    try:
        application = submit_competency_application(db, student, payload.session_id, payload.certificate_type, payload.course_id)
        db.commit()
        return {"id": str(application.id), "status": application.status, "suggested_grade": application.suggested_grade}
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))


@router.post("/student/private-assessment-checkout")
def private_assessment_checkout(payload: PrivateAssessmentCheckoutCreate, student: User = Depends(get_current_student_user), db: Session = Depends(get_db)):
    """Create or resume one RM10 ToyyibPay bill for a non-course recording."""
    import secrets
    from assessment_payment_service import ASSESSMENT_PRICE_CENTS, create_bill, validate_private_assessment
    try:
        session, _analysis, reference, qari = validate_private_assessment(
            db, student, payload.session_id, payload.certificate_type
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    payment = db.query(AssessmentPayment).filter(AssessmentPayment.session_id == session.id).with_for_update().first()
    if payment and payment.status in {"paid", "application_created"}:
        return {"status": payment.status, "payment_token": payment.public_token, "application_id": str(payment.application_id) if payment.application_id else None}
    if payment and payment.status == "payment_pending" and payment.toyyibpay_bill_code:
        return {"status": payment.status, "payment_token": payment.public_token, "checkout_url": f"https://toyyibpay.com/{payment.toyyibpay_bill_code}"}
    if not payment:
        payment = AssessmentPayment(
            public_token=secrets.token_urlsafe(24), student_id=student.id, qari_id=qari.id,
            reference_id=session.reference_id, session_id=session.id,
            certificate_type=payload.certificate_type, amount_cents=ASSESSMENT_PRICE_CENTS,
            currency="MYR", status="created",
        )
        db.add(payment)
        db.flush()
    try:
        bill_code = create_bill(payment, student, reference)
    except HTTPException:
        db.rollback()
        raise
    payment.toyyibpay_bill_code = bill_code
    payment.status = "payment_pending"
    db.add(AssessmentPaymentAttempt(payment_id=payment.id, bill_code=bill_code))
    db.add(AuditLog(action="create_private_assessment_bill", entity_type="assessment_payment", entity_id=str(payment.id), user_id=student.id, new_values={"amount_cents": payment.amount_cents, "bill_code": bill_code}))
    db.commit()
    return {"status": payment.status, "payment_token": payment.public_token, "checkout_url": f"https://toyyibpay.com/{bill_code}"}


@router.post("/student/course-reassessment-checkout")
def course_reassessment_checkout(payload: CourseReassessmentCheckoutCreate,
                                 student: User = Depends(get_current_student_user), db: Session = Depends(get_db)):
    """Start or resume the RM10 payment for a voluntary higher-score reassessment."""
    import secrets
    from assessment_payment_service import ASSESSMENT_PRICE_CENTS, create_bill
    try:
        session, _analysis, course, qari_id, attempt = validate_course_reassessment(
            db, student, payload.session_id, payload.certificate_type, payload.course_id
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    payment = db.query(AssessmentPayment).filter(AssessmentPayment.session_id == session.id).with_for_update().first()
    active = db.query(AssessmentPayment).filter(
        AssessmentPayment.course_id == course.id,
        AssessmentPayment.student_id == student.id,
        AssessmentPayment.status.in_({"created", "payment_pending", "paid"}),
    ).with_for_update().first()
    if active and (not payment or active.id != payment.id):
        raise HTTPException(409, "Satu bayaran penilaian semula masih aktif. Selesaikan bayaran tersebut dahulu")
    if payment and payment.status in {"paid", "application_created"}:
        return {"status": payment.status, "payment_token": payment.public_token,
                "application_id": str(payment.application_id) if payment.application_id else None}
    if payment and payment.status == "payment_pending" and payment.toyyibpay_bill_code:
        return {"status": payment.status, "payment_token": payment.public_token,
                "checkout_url": f"https://toyyibpay.com/{payment.toyyibpay_bill_code}"}
    if not payment:
        payment = AssessmentPayment(
            public_token=secrets.token_urlsafe(24), student_id=student.id, qari_id=qari_id,
            reference_id=session.reference_id, course_id=course.id, session_id=session.id,
            certificate_type=payload.certificate_type, amount_cents=ASSESSMENT_PRICE_CENTS,
            assessment_attempt=attempt, currency="MYR", status="created",
        )
        db.add(payment)
        db.flush()
    reference = db.query(Reference).filter(Reference.id == session.reference_id).first()
    try:
        bill_code = create_bill(payment, student, reference)
    except HTTPException:
        db.rollback()
        raise
    payment.toyyibpay_bill_code = bill_code
    payment.status = "payment_pending"
    db.add(AssessmentPaymentAttempt(payment_id=payment.id, bill_code=bill_code))
    db.add(AuditLog(action="create_course_reassessment_bill", entity_type="assessment_payment",
        entity_id=str(payment.id), user_id=student.id,
        new_values={"course_id": str(course.id), "attempt": attempt, "amount_cents": payment.amount_cents, "bill_code": bill_code}))
    db.commit()
    return {"status": payment.status, "payment_token": payment.public_token,
            "checkout_url": f"https://toyyibpay.com/{bill_code}"}


@router.post("/toyyibpay/assessment-callback")
def private_assessment_callback(
    refno: str = Form(...), status: str = Form(...), billcode: str = Form(...),
    order_id: str = Form(...), amount: str = Form(...), hash: str = Form(...),
    db: Session = Depends(get_db),
):
    """Release the Qari task only after a verified successful callback."""
    from assessment_payment_service import callback_amount_is_correct, create_application_after_payment, valid_callback_hash
    if not valid_callback_hash(status, order_id, refno, hash):
        raise HTTPException(400, "Callback pembayaran tidak sah")
    try:
        payment_id = UUID(order_id)
    except ValueError as exc:
        raise HTTPException(400, "Rujukan pembayaran tidak sah") from exc
    payment = db.query(AssessmentPayment).filter(AssessmentPayment.id == payment_id).with_for_update().first()
    if not payment:
        raise HTTPException(404, "Rekod pembayaran tidak ditemui")
    known_bill = db.query(AssessmentPaymentAttempt.id).filter(
        AssessmentPaymentAttempt.payment_id == payment.id,
        AssessmentPaymentAttempt.bill_code == billcode,
    ).first()
    if not known_bill:
        raise HTTPException(404, "Bil pembayaran tidak ditemui")
    if status == "1":
        if not callback_amount_is_correct(amount):
            raise HTTPException(400, "Amaun pembayaran tidak tepat")
        if payment.status != "application_created":
            payment.status = "paid"
            payment.toyyibpay_reference_no = refno
            payment.paid_at = datetime.utcnow()
            application = create_application_after_payment(db, payment)
            db.add(CertificationNotification(
                user_id=payment.qari_id,
                notification_type="qari_review_requested",
                title="Penilaian semula berbayar" if payment.course_id else "Penilaian berbayar baharu",
                message=("Bayaran RM10 penilaian semula telah disahkan dan satu rakaman menunggu semakan anda."
                         if payment.course_id else "Bayaran RM10 telah disahkan dan satu rakaman menunggu semakan anda."),
                metadata_json={"application_id": str(application.id), "payment_id": str(payment.id)},
            ))
            db.add(AuditLog(action="private_assessment_paid", entity_type="assessment_payment", entity_id=str(payment.id), user_id=payment.student_id, new_values={"application_id": str(application.id), "amount_cents": payment.amount_cents, "reference_no": refno}))
    elif status == "3" and payment.status == "payment_pending" and payment.toyyibpay_bill_code == billcode:
        payment.status = "payment_failed"
    db.commit()
    return {"status": "ok"}


@router.get("/student/private-assessment-payments/{token}")
def private_assessment_payment_status(token: str, student: User = Depends(get_current_student_user), db: Session = Depends(get_db)):
    payment = db.query(AssessmentPayment).filter(
        AssessmentPayment.public_token == token, AssessmentPayment.student_id == student.id
    ).first()
    if not payment:
        raise HTTPException(404, "Pembayaran tidak ditemui")
    return {"status": payment.status, "amount_cents": payment.amount_cents, "application_id": str(payment.application_id) if payment.application_id else None}


@router.get("/student/competency-eligibility")
def competency_eligibility(student: User = Depends(get_current_student_user), db: Session = Depends(get_db)):
    return _competency_eligibility_rows(db, student.id)


def _competency_eligibility_rows(db: Session, student_id: UUID) -> list[dict]:
    """Return the participant competency queue without changing workflow state."""
    rows = (
        db.query(UserSession, AnalysisResult, Reference, CertificateApplication)
        .join(AnalysisResult, AnalysisResult.user_session_id == UserSession.id)
        .join(Reference, Reference.id == UserSession.reference_id)
        .outerjoin(CertificateApplication, CertificateApplication.session_id == UserSession.id)
        .filter(UserSession.user_id == student_id, AnalysisResult.score >= 75)
        .order_by(AnalysisResult.score.desc(), UserSession.created_at.desc())
        .limit(50)
        .all()
    )
    result = []
    for session, analysis, reference, application in rows:
        course_rows = (
            db.query(Course, CourseEnrollment)
            .join(CourseEnrollment, CourseEnrollment.course_id == Course.id)
            .filter(
                CourseEnrollment.student_id == student_id,
                Course.reference_id == session.reference_id,
                Course.qari_id.isnot(None),
                Course.starts_at <= session.created_at,
            )
            .order_by(Course.starts_at.desc())
            .all()
        )
        matched = next((pair for pair in course_rows
            if session.created_at <= course_completion_deadline(pair[0])), None)
        course, enrollment = matched if matched else (None, None)
        payment = db.query(AssessmentPayment).filter(AssessmentPayment.session_id == session.id).first()
        if application and application.status == "cancelled":
            application = None
        attended = bool(enrollment and enrollment.attendance_status == "attended")
        practice_complete = bool(enrollment and (
            (enrollment.required_recording_count or 0) > 0
            and (enrollment.valid_recording_count or 0) >= enrollment.required_recording_count
        ))
        history = []
        active_application = None
        deadline = None
        submission_open = True
        submission_action = "private"
        assessment_attempt = 1
        if course:
            history = db.query(CertificateApplication).filter(
                CertificateApplication.course_id == course.id,
                CertificateApplication.student_id == student_id,
                CertificateApplication.status != "cancelled",
            ).order_by(CertificateApplication.assessment_attempt.asc()).all()
            active_application = next((row for row in history if row.status == "pending"), None)
            deadline = course_completion_deadline(course)
            submission_open = datetime.utcnow() <= deadline
            assessment_attempt = len(history) + 1
            if application:
                can_submit = False
                blocked_reason = "Rakaman ini telah dihantar kepada Qari"
            elif not attended:
                can_submit = False
                blocked_reason = "Kehadiran belum disahkan"
            elif not practice_complete:
                can_submit = False
                blocked_reason = "Lengkapkan latihan rakaman 60 minit"
            elif not submission_open:
                can_submit = False
                blocked_reason = "Tempoh 30 hari untuk penilaian Qari telah tamat"
            elif active_application:
                can_submit = False
                blocked_reason = "Satu rakaman sedang menunggu semakan Qari"
            elif history:
                best_score = max(float(row.score_snapshot or 0) for row in history)
                if float(analysis.score) <= best_score:
                    can_submit = False
                    blocked_reason = "Pilih rakaman dengan markah AI lebih tinggi untuk penilaian semula"
                else:
                    can_submit = True
                    blocked_reason = None
                    submission_action = "reassessment"
            else:
                can_submit = True
                blocked_reason = None
                submission_action = "initial"
        else:
            can_submit = True
            blocked_reason = None
        result.append({
            "session_id": str(session.id),
            "reference_id": reference.id,
            "reference_title": reference.title,
            "maqam": reference.maqam,
            "score": analysis.score,
            "application_id": str(application.id) if application else (str(payment.application_id) if payment and payment.application_id else None),
            "application_status": application.status if application else (payment.status if payment else None),
            "created_at": session.created_at.isoformat(),
            "course_id": str(course.id) if course else None,
            "course_title": course.title if course else None,
            "certificate_type": (("competency_azan" if course.certificate_category == "azan" else "competency_tarannum") if course
                else ("competency_azan" if "azan" in (reference.title or "").lower() else "competency_tarannum")),
            "attendance_verified": attended,
            "practice_60_minutes_complete": practice_complete,
            "can_submit": can_submit,
            "blocked_reason": blocked_reason,
            "payment_required": submission_action in {"private", "reassessment"},
            "payment_status": payment.status if payment else None,
            "payment_token": payment.public_token if payment else None,
            "payment_amount_cents": payment.amount_cents if payment else 1000,
            "submission_action": submission_action,
            "assessment_attempt": assessment_attempt,
            "submission_deadline": deadline.replace(tzinfo=timezone.utc).isoformat() if deadline else None,
            "submission_open": submission_open,
            "active_application_id": str(active_application.id) if active_application else None,
        })
    return result


@router.get("/admin/users/{user_id}/student-flow-preview")
def admin_student_flow_preview(user_id: UUID, admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    """Read-only snapshot of what drives a student's certificate journey.

    This deliberately avoids ``recalculate_enrollment`` so opening the preview
    cannot issue a certificate or otherwise mutate participant data.
    """
    student = db.query(User).filter(User.id == user_id, User.role == "student").first()
    if not student:
        raise HTTPException(404, "Student not found")

    enrollment_rows = (
        db.query(CourseEnrollment, Course, Reference)
        .join(Course, Course.id == CourseEnrollment.course_id)
        .join(Reference, Reference.id == Course.reference_id)
        .filter(CourseEnrollment.student_id == user_id)
        .order_by(Course.starts_at.desc())
        .all()
    )
    courses = []
    for enrollment, course, reference in enrollment_rows:
        required = enrollment.required_recording_count or required_recording_count(
            course.required_practice_seconds, reference.duration
        )
        valid = enrollment.valid_recording_count or 0
        courses.append({
            "course_id": str(course.id),
            "enrollment_id": str(enrollment.id),
            "title": course.title,
            "certificate_category": course.certificate_category,
            "starts_at": course.starts_at.isoformat(),
            "attendance_status": enrollment.attendance_status,
            "required_recording_count": required,
            "valid_recording_count": valid,
            "display_valid_recording_count": min(valid, required),
            "remaining_recording_count": max(0, required - valid),
            "eligible": enrollment.attendance_status == "attended" and valid >= required,
            "attendance_certificate_eligible": enrollment.attendance_status == "attended" and (
                valid >= required or bool(enrollment.eligibility_override)
            ),
            "eligibility_override": bool(enrollment.eligibility_override),
            "deadline": course_completion_deadline(course).isoformat(),
        })

    certificates = db.query(Certificate).filter(
        Certificate.student_id == user_id
    ).order_by(Certificate.issued_at.desc()).all()
    profile_missing = missing_certificate_profile_fields(student)
    return {
        "student": {
            "id": str(student.id),
            "full_name": student.full_name or student.email,
            "email": student.email,
            "profile_complete": not profile_missing,
            "missing_profile_fields": profile_missing,
        },
        "courses": courses,
        "competency_eligibility": _competency_eligibility_rows(db, student.id),
        "certificates": [certificate_public_payload(row) | {
            "id": str(row.id),
            "publication_held": certificate_publication_held(row),
            "profile_incomplete": bool(profile_missing),
        } for row in certificates],
        "read_only": True,
    }


@router.get("/qari/applications")
def qari_applications(qari: User = Depends(_professional_qari), db: Session = Depends(get_db)):
    return _qari_application_rows(db, qari.id)


def _qari_application_rows(db: Session, qari_id: UUID) -> list[dict]:
    verified_payment = exists().where(
        AssessmentPayment.application_id == CertificateApplication.id,
        AssessmentPayment.status == "application_created",
    )
    rows = db.query(CertificateApplication).filter(
        CertificateApplication.qari_id == qari_id,
        CertificateApplication.status == "pending",
        or_(CertificateApplication.payment_required.is_(False), verified_payment),
    ).order_by(CertificateApplication.submitted_at.desc()).all()
    return [{
        "id": str(row.id),
        "student_id": str(row.student_id),
        "student_name": (db.query(User).filter(User.id == row.student_id).first().full_name or "Peserta"),
        "session_id": str(row.session_id),
        "reference_id": row.reference_id,
        "certificate_type": row.certificate_type,
        "score_snapshot": row.score_snapshot,
        "suggested_grade": row.suggested_grade,
        "final_grade": row.final_grade,
        "status": row.status,
        "qari_notes": row.qari_notes,
        "qari_assessment": row.qari_assessment_json,
        "qari_score": row.qari_score,
        "critical_error": row.critical_error,
        "assessment_attempt": row.assessment_attempt,
        "payment_required": row.payment_required,
        "submitted_at": row.submitted_at.isoformat(),
    } for row in rows]


@router.get("/admin/users/{user_id}/qari-flow-preview")
def admin_qari_flow_preview(user_id: UUID, admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    """Read-only view of the selected Qari's competency assessment queue."""
    qari = db.query(User).filter(User.id == user_id, User.role == "qari").first()
    if not qari:
        raise HTTPException(404, "Qari not found")
    signature = db.query(QariSignature).filter(
        QariSignature.qari_id == user_id, QariSignature.is_active == True
    ).first()
    return {
        "qari": {
            "id": str(qari.id),
            "full_name": qari.full_name or qari.email,
            "email": qari.email,
            "is_active": qari.is_active,
            "is_approved": qari.is_approved,
            "signature_uploaded": signature is not None,
        },
        "applications": _qari_application_rows(db, qari.id),
        "read_only": True,
    }


@router.post("/qari/applications/{application_id}/decision")
def qari_decision(application_id: UUID, payload: QariDecision, qari: User = Depends(_professional_qari), db: Session = Depends(get_db)):
    application = db.query(CertificateApplication).filter(CertificateApplication.id == application_id).first()
    if not application:
        raise HTTPException(404, "Application not found")
    try:
        certificate = decide_application(
            db, application, qari, payload.decision, payload.grade, payload.notes,
            payload.assessment, payload.critical_error,
        )
        db.commit()
        return {"status": application.status, "certificate_id": str(certificate.id) if certificate else None}
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(403, str(exc))
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))


@router.get('/admin/ceo-signature')
def ceo_signature_status(admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    signature = db.get(CEOSignature, 1)
    return {'uploaded': signature is not None,
        'checksum': signature.checksum if signature else None,
        'updated_at': signature.updated_at.isoformat() + 'Z' if signature else None}


@router.get('/admin/ceo-signature/preview')
def ceo_signature_preview(admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    signature = db.get(CEOSignature, 1)
    if not signature: raise HTTPException(404, 'Tandatangan CEO belum dimuat naik')
    return Response(bytes(signature.image_data), media_type='image/png',
        headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


@router.post('/admin/ceo-signature')
async def upload_ceo_signature(file: UploadFile = File(...),
        admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    from ceo_signature_service import normalize_signature, MAX_SIGNATURE_BYTES
    from sqlalchemy.dialects.postgresql import insert
    content = await file.read(MAX_SIGNATURE_BYTES + 1)
    try: image_data = normalize_signature(content, file.content_type)
    except ValueError as exc: raise HTTPException(400, str(exc))
    checksum = hashlib.sha256(image_data).hexdigest()
    now = datetime.utcnow()
    values = dict(id=1, image_data=image_data, checksum=checksum, mime_type='image/png',
        uploaded_by=admin.id, updated_at=now)
    stmt = insert(CEOSignature).values(**values)
    db.execute(stmt.on_conflict_do_update(index_elements=['id'],
        set_={key: value for key, value in values.items() if key != 'id'}))
    db.add(AuditLog(action='upload_ceo_signature', entity_type='ceo_signature', entity_id='1',
        user_id=admin.id, new_values={'checksum': checksum}))
    db.commit()
    return {'uploaded': True, 'checksum': checksum, 'updated_at': now.isoformat() + 'Z'}


@router.post("/qari/signature")
async def upload_qari_signature(file: UploadFile = File(...), qari: User = Depends(_professional_qari), db: Session = Depends(get_db)):
    from ceo_signature_service import normalize_signature, MAX_SIGNATURE_BYTES
    content = await file.read(MAX_SIGNATURE_BYTES + 1)
    try:
        image_data = normalize_signature(content, file.content_type)
    except ValueError as exc:
        raise HTTPException(400, f"Invalid signature image: {exc}")
    checksum = hashlib.sha256(image_data).hexdigest()
    signature = db.query(QariSignature).filter(QariSignature.qari_id == qari.id).first()
    if signature:
        signature.storage_path = None
        signature.image_data = image_data
        signature.checksum = checksum
        signature.mime_type = "image/png"
        signature.is_active = True
    else:
        signature = QariSignature(qari_id=qari.id, image_data=image_data, checksum=checksum, mime_type="image/png")
        db.add(signature)
    db.commit()
    return {"uploaded": True, "checksum": checksum, "mime_type": "image/png"}


@router.get("/certificates/mine")
def my_certificates(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if current_user.role == "student" and missing_certificate_profile_fields(current_user):
        return []
    rows = db.query(Certificate).filter(Certificate.student_id == current_user.id).order_by(Certificate.issued_at.desc()).all()
    return [certificate_public_payload(row) | {"id": str(row.id)} for row in rows if not certificate_publication_held(row)]


@router.get("/admin/certificates")
def admin_certificates(admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    rows = db.query(Certificate).order_by(Certificate.issued_at.desc()).limit(500).all()
    return [certificate_public_payload(row) | {"id": str(row.id)} for row in rows]


class AwardIssuanceRequest(BaseModel):
    fingerprint: str = Field(min_length=64, max_length=64)


@router.get("/admin/challenges/{challenge_id}/awards/preview")
def admin_preview_awards(challenge_id: UUID, admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    from award_certificates import preview_awards
    try:
        return preview_awards(db, challenge_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/admin/challenges/{challenge_id}/awards/issue")
def admin_issue_awards(challenge_id: UUID, payload: AwardIssuanceRequest,
                       admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    from award_certificates import issue_awards
    try:
        certificates = issue_awards(db, challenge_id, payload.fingerprint, admin.id)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc))
    return [certificate_public_payload(c) | {"id": str(c.id)} for c in certificates]


@router.get("/admin/users/{user_id}/certificates")
def admin_user_certificates(user_id: UUID, admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    student = db.query(User).filter(User.id == user_id).first()
    if not student:
        raise HTTPException(404, "User not found")
    rows = db.query(Certificate).filter(Certificate.student_id == user_id).order_by(Certificate.issued_at.desc()).all()
    profile_incomplete = student.role == "student" and bool(missing_certificate_profile_fields(student))
    return [
        certificate_public_payload(row) | {
            "id": str(row.id),
            "publication_held": certificate_publication_held(row),
            "profile_incomplete": profile_incomplete,
        }
        for row in rows
    ]


@router.post("/admin/certificates/{certificate_id}/revoke")
def revoke_certificate(certificate_id: UUID, payload: RevokeCertificate, admin: User = Depends(get_current_admin_user), db: Session = Depends(get_db)):
    certificate = db.query(Certificate).filter(Certificate.id == certificate_id).first()
    if not certificate:
        raise HTTPException(404, "Certificate not found")
    if certificate.status != "valid":
        raise HTTPException(409, f"Certificate status is already {certificate.status}")
    certificate.status = "revoked"
    certificate.revoked_at = datetime.utcnow()
    certificate.revocation_reason = payload.reason.strip()
    db.add(CertificateEvent(certificate_id=certificate.id, event_type="revoked", actor_id=admin.id, details_json={"reason": payload.reason.strip()}))
    db.commit()
    return {"certificate_number": certificate.certificate_number, "status": certificate.status}


@router.get("/certificates/{certificate_id}/download")
def download_certificate(certificate_id: UUID, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    certificate = db.query(Certificate).filter(Certificate.id == certificate_id).first()
    if not certificate:
        raise HTTPException(404, "Certificate not found")
    allowed = current_user.role == "admin" or certificate.student_id == current_user.id or certificate.qari_id == current_user.id
    if not allowed:
        raise HTTPException(403, "You do not have access to this certificate")
    if certificate_publication_held(certificate) and current_user.role != "admin":
        raise HTTPException(403, "Certificate publication is on hold")
    if current_user.role == "student" and missing_certificate_profile_fields(current_user):
        raise HTTPException(403, "Lengkapkan nama penuh, no. kad pengenalan, alamat dan no. telefon dalam Profil sebelum melihat sijil.")
    if certificate.status != "valid":
        raise HTTPException(409, f"Certificate status is {certificate.status}")
    path = render_certificate_pdf(db, certificate)
    db.commit()
    return FileResponse(path, media_type="application/pdf", filename=f"{certificate.certificate_number}.pdf")


@router.get("/notifications")
def my_notifications(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(CertificationNotification).filter(CertificationNotification.user_id == current_user.id).order_by(CertificationNotification.created_at.desc()).limit(100).all()
    profile_incomplete = current_user.role == "student" and bool(missing_certificate_profile_fields(current_user))
    held_certificate_ids = {
        str(certificate.id) for certificate in db.query(Certificate).filter(
            Certificate.student_id == current_user.id,
            Certificate.course_id.in_(HELD_CERTIFICATE_COURSE_IDS),
        ).all() if certificate_publication_held(certificate)
    }
    return [{
        "id": str(row.id), "type": row.notification_type, "title": row.title, "message": row.message,
        "metadata": row.metadata_json, "read_at": row.read_at.isoformat() if row.read_at else None,
        "created_at": row.created_at.isoformat(),
    } for row in rows if not (
        row.notification_type == "certificate_issued"
        and (profile_incomplete or str((row.metadata_json or {}).get("certificate_id")) in held_certificate_ids)
    )]


@router.get("/verify/{verification_token}")
def verify_certificate(verification_token: str, db: Session = Depends(get_db)):
    certificate = db.query(Certificate).filter(Certificate.verification_token == verification_token).first()
    if not certificate or certificate_publication_held(certificate):
        raise HTTPException(404, "Certificate not found")
    # Public QR verification checks the issued certificate, not the student's
    # later profile-completion state. PDF access remains profile-gated.
    return certificate_public_payload(certificate)
