"""Institution membership, independent of subscriptions and Qari assignments."""
import base64
import io
import secrets
from datetime import datetime, timedelta

import qrcode
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth import get_current_admin_user, get_current_student_user, get_password_hash, verify_password
from database import Base, User, get_db

router = APIRouter(prefix="/api/institutions/atnq", tags=["institutions"])
CODE = "atnq"
URL = "https://tarannum.ai/atnq"
PROGRAMS = ["Tahfiz Rendah", "Tahfiz Menengah", "KAFA dan Transit", "Fast Track Huffaz SPM"]


class Registration(Base):
    __tablename__ = "institution_registration"
    code = Column(String(40), primary_key=True)
    pin_required = Column(Boolean, nullable=False, default=True)
    pin_hash = Column(String, nullable=False)
    opened = Column(Boolean, nullable=False, default=False)


class Membership(Base):
    __tablename__ = "institution_memberships"
    code = Column(ForeignKey(Registration.code), primary_key=True)
    user_id = Column(ForeignKey(User.id, ondelete="CASCADE"), primary_key=True)
    student_id = Column(String(40), nullable=False)
    program = Column(String(80), nullable=False)
    classroom = Column(String(60), nullable=False)
    joined_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    __table_args__ = (UniqueConstraint("code", "student_id"),)


class Attempt(Base):
    __tablename__ = "institution_pin_attempts"
    code = Column(ForeignKey(Registration.code), primary_key=True)
    user_id = Column(ForeignKey(User.id, ondelete="CASCADE"), primary_key=True)
    failures = Column(Integer, nullable=False)
    until = Column(DateTime, nullable=False)


class Join(BaseModel):
    student_id: str = Field(min_length=1, max_length=40)
    program: str = Field(max_length=80)
    classroom: str = Field(min_length=1, max_length=60)
    pin: str | None = Field(default=None, pattern=r"^[0-9]{8}$")


def details(row):
    return dict(student_id=row.student_id, program=row.program, classroom=row.classroom,
                joined_at=row.joined_at)


@router.get("")
def status(db: Session = Depends(get_db)):
    config = db.get(Registration, CODE)
    return dict(opened=bool(config and config.opened), pin_required=config.pin_required if config else True,
                programs=PROGRAMS)


@router.get("/me")
def mine(user=Depends(get_current_student_user), db: Session = Depends(get_db)):
    member = db.get(Membership, (CODE, user.id))
    return details(member) if member else None


@router.post("/join")
def join(data: Join, user=Depends(get_current_student_user), db: Session = Depends(get_db)):
    if not user.email_verified:
        raise HTTPException(403, "Sahkan e-mel sebelum menyertai ATNQ.")
    sid, classroom = data.student_id.strip().upper(), data.classroom.strip()
    if (not sid or len(sid) > 40 or not classroom or data.program not in PROGRAMS
            or not all(c.isalnum() or c in '-_/' for c in sid)
            or not classroom.isprintable()):
        raise HTTPException(422, "Semak ID pelajar, program dan kelas.")
    key = (CODE, user.id)
    # Serialize attempts per account and allow concurrent readers of the current PIN.
    db.query(User.id).filter(User.id == user.id).with_for_update().one()
    existing = db.get(Membership, key)
    if existing:
        return details(existing)
    config = db.get(Registration, CODE, with_for_update={"read": True})
    if not config or not config.opened:
        raise HTTPException(403, "Pendaftaran ATNQ ditutup.")
    now = datetime.utcnow()
    attempt = db.get(Attempt, key)
    if config.pin_required and not data.pin:
        raise HTTPException(422, "PIN akademi diperlukan. Masukkan PIN 8 digit.")
    if config.pin_required and attempt and attempt.until > now and attempt.failures >= 5:
        raise HTTPException(429, "Terlalu banyak percubaan. Cuba selepas 15 minit.")
    if config.pin_required and not verify_password(data.pin, config.pin_hash):
        if not attempt or attempt.until <= now:
            attempt = Attempt(code=CODE, user_id=user.id, failures=0, until=now + timedelta(minutes=15))
        attempt.failures += 1
        db.merge(attempt)
        db.commit()
        raise HTTPException(403, "PIN akademi tidak tepat.")
    if attempt:
        db.delete(attempt)
    member = Membership(code=CODE, user_id=user.id, student_id=sid,
                        classroom=classroom, program=data.program)
    db.add(member)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "ID pelajar sudah digunakan. Hubungi penyelaras ATNQ.")
    return details(member)


@router.get("/admin")
def roster(admin=Depends(get_current_admin_user), db: Session = Depends(get_db)):
    stream = io.BytesIO()
    qrcode.make(URL).save(stream, format="PNG")
    rows = db.query(Membership, User).join(User, User.id == Membership.user_id).filter(
        Membership.code == CODE).order_by(Membership.joined_at.desc())
    return dict(**status(db), url=URL, qr="data:image/png;base64," + base64.b64encode(
        stream.getvalue()).decode(), members=[
            dict(**details(m), name=u.full_name, email=u.email) for m, u in rows])


@router.post("/admin/{action}")
def configure(action: str, admin=Depends(get_current_admin_user), db: Session = Depends(get_db)):
    config = db.get(Registration, CODE, with_for_update=True)
    pin = None
    if action == "rotate":
        pin = f"{secrets.randbelow(100000000):08d}"
        if not config:
            config = Registration(code=CODE)
            db.add(config)
        config.pin_hash = get_password_hash(pin)
    elif action in ("pin-on", "pin-off") and config:
        config.pin_required = action == "pin-on"
    elif action in ("open", "close") and config:
        config.opened = action == "open"
    else:
        raise HTTPException(400, "Jana PIN dahulu.")
    db.commit()
    return {"pin": pin, "opened": config.opened, "pin_required": config.pin_required}
