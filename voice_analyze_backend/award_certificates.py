"""Scoreboard award selection and audited certificate issuance."""
from __future__ import annotations

import hashlib
import json
import math
import secrets
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, text

from certification_service import CEO_NAME, CEO_ORGANIZATION, CEO_TITLE, VERIFY_BASE_URL, _audit, _new_certificate_number, _notify
from database import (AnalysisResult, Certificate, CertificateEvent, Course, QariSignature,
                      Reference, TrainingChallenge, TrainingChallengeParticipant, User, UserSession)

AWARD_TYPES = ("award_gold", "award_silver", "award_bronze")


def select_awards(rows):
    """Match the board: best two-decimal result per student, then displayed integer.

    All participants with one of the top three distinct displayed scores are
    eligible. The result includes a score timestamp for later audit.
    """
    best = {}
    for student_id, name, raw_score, achieved_at in rows:
        score = round(float(raw_score), 2)
        if not math.isfinite(score) or not 0 <= score <= 100:
            raise ValueError("Invalid scoreboard score")
        candidate = {"student_id": str(student_id), "student_name": name or "Student",
                     "raw_score": score, "achieved_at": achieved_at.isoformat()}
        old = best.get(str(student_id))
        if old is None or score > old["raw_score"] or (score == old["raw_score"] and candidate["achieved_at"] < old["achieved_at"]):
            best[str(student_id)] = candidate
    ordered = sorted(best.values(), key=lambda row: (-row["raw_score"], row["achieved_at"], row["student_id"]))
    levels = sorted({math.floor(row["raw_score"] + 0.5) for row in ordered}, reverse=True)[:3]
    return [dict(row, displayed_score=math.floor(row["raw_score"] + 0.5),
                 certificate_type=AWARD_TYPES[levels.index(math.floor(row["raw_score"] + 0.5))])
            for row in ordered if math.floor(row["raw_score"] + 0.5) in levels]


def preview_awards(db, challenge_id):
    challenge = db.get(TrainingChallenge, challenge_id)
    if not challenge or not challenge.course_id:
        raise ValueError("Course scoreboard not found")
    if challenge.status == "cancelled":
        raise ValueError("Cannot issue awards for a cancelled scoreboard")
    if challenge.end_at > datetime.utcnow():
        raise ValueError("The scoreboard session has not ended")
    rows = (db.query(UserSession.user_id, User.full_name, AnalysisResult.score, AnalysisResult.created_at)
            .join(AnalysisResult, AnalysisResult.user_session_id == UserSession.id)
            .join(User, User.id == UserSession.user_id)
            .join(TrainingChallengeParticipant, and_(TrainingChallengeParticipant.challenge_id == challenge.id,
                                                     TrainingChallengeParticipant.student_id == UserSession.user_id))
            .filter(UserSession.reference_id == challenge.reference_id,
                    AnalysisResult.created_at >= challenge.start_at,
                    AnalysisResult.created_at <= challenge.end_at).all())
    winners = select_awards(rows)
    if not winners:
        raise ValueError("No eligible scoreboard results")
    payload = {"challenge_id": str(challenge.id), "course_id": str(challenge.course_id), "winners": winners}
    payload["fingerprint"] = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return payload


def issue_awards(db, challenge_id, expected_fingerprint, actor_id):
    if db.get_bind().dialect.name != "postgresql":
        raise ValueError("Award issuance requires PostgreSQL transaction locking")
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"awards:{challenge_id}"})
    preview = preview_awards(db, challenge_id)
    if not secrets.compare_digest(preview["fingerprint"], expected_fingerprint):
        raise ValueError("Scoreboard changed since the preview; review it again")
    challenge = db.get(TrainingChallenge, challenge_id)
    course = db.get(Course, challenge.course_id)
    reference = db.get(Reference, challenge.reference_id)
    qari = db.get(User, challenge.qari_id)
    if not all((course, reference, qari)):
        raise ValueError("Course, reference or instructor is missing")
    existing = db.query(Certificate).filter(Certificate.course_id == course.id,
                                            Certificate.certificate_type.in_(AWARD_TYPES),
                                            Certificate.status == "valid").all()
    existing = {str(c.student_id): c for c in existing if (c.snapshot_json or {}).get("challenge_id") == str(challenge.id)}
    expected = {w["student_id"] for w in preview["winners"]}
    if set(existing) - expected:
        raise ValueError("Existing award recipients differ from this scoreboard")
    issued = []
    signature = db.query(QariSignature).filter(QariSignature.qari_id == qari.id, QariSignature.is_active.is_(True)).first()
    for winner in preview["winners"]:
        previous = existing.get(winner["student_id"])
        if previous:
            if previous.certificate_type != winner["certificate_type"] or (previous.snapshot_json or {}).get("displayed_score") != winner["displayed_score"]:
                raise ValueError("Existing award differs from this scoreboard")
            issued.append(previous)
            continue
        student = db.get(User, UUID(winner["student_id"]))
        if not student:
            raise ValueError("A selected participant is missing")
        number = _new_certificate_number(db, winner["certificate_type"])
        token = secrets.token_urlsafe(24)
        snapshot = {**winner, "certificate_number": number, "challenge_id": str(challenge.id),
                    "course_title": course.title, "certificate_course_title": course.certificate_course_title or course.title,
                    "competency_name": course.competency_name, "course_date": course.starts_at.isoformat(),
                    "course_location": course.location, "reference_title": reference.title,
                    "student_name": (student.full_name or student.email).upper(),
                    "qari_name": qari.full_name or qari.email,
                    "qari_title": getattr(qari, "job_title", None) or (signature.signer_title if signature else None),
                    "ceo_name": CEO_NAME, "ceo_title": CEO_TITLE, "ceo_organization": CEO_ORGANIZATION,
                    "verification_url": f"{VERIFY_BASE_URL}/{token}", "issued_at": datetime.utcnow().isoformat()}
        cert = Certificate(certificate_number=number, verification_token=token, certificate_type=winner["certificate_type"],
                           student_id=student.id, course_id=course.id, reference_id=reference.id, qari_id=qari.id,
                           issued_by=actor_id, publication_released=True, snapshot_json=snapshot)
        db.add(cert)
        db.flush()
        db.add(CertificateEvent(certificate_id=cert.id, event_type="issued", actor_id=actor_id,
                                details_json={"certificate_number": number, "challenge_id": str(challenge.id)}))
        _audit(db, "issue", "certificate", cert.id, actor_id, snapshot)
        _notify(db, student.id, "certificate_issued", "Sijil anugerah anda tersedia",
                f"{number} telah dijana dan boleh disahkan melalui kod QR.",
                {"certificate_id": str(cert.id), "certificate_number": number})
        issued.append(cert)
    return issued
