"""ATNQ monthly invoices. Amounts are in sen. No automatic bank payouts."""
import calendar
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib import parse, request

from fastapi import Depends, Form, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Session

from assessment_payment_service import valid_callback_hash
from auth import get_current_admin_user, get_current_student_user
from database import Base, User, get_db
from institution_routes import CODE, Membership, router

MY = timezone(timedelta(hours=8))
TECH, ACADEMY = 2500, 1000


class Invoice(Base):
    __tablename__ = "atnq_invoices"
    id = Column(String(32), primary_key=True, default=lambda: uuid.uuid4().hex)
    user_id = Column(ForeignKey(User.id), nullable=False)
    period = Column(String(7), nullable=False, index=True)
    tech = Column(Integer, nullable=False, default=TECH)
    academy = Column(Integer, nullable=False, default=ACADEMY)
    bill = Column(String(64), unique=True)
    paid_at = Column(DateTime)
    __table_args__ = (UniqueConstraint("user_id", "period"),)


class Receipt(Base):
    __tablename__ = "atnq_receipts"
    ref = Column(String(128), primary_key=True)
    invoice_id = Column(ForeignKey(Invoice.id), nullable=False, index=True)
    received_at = Column(DateTime, nullable=False, default=datetime.utcnow)


def month():
    return datetime.now(MY).strftime("%Y-%m")


def billing_period(joined_at, current_month):
    # Membership timestamps are stored as naive UTC. The concession is based
    # on registration, never the day an existing member renews.
    local = joined_at.replace(tzinfo=timezone.utc).astimezone(MY)
    if local.day >= 25 and local.strftime("%Y-%m") == current_month:
        return (local.replace(day=1) + timedelta(days=32)).strftime("%Y-%m")
    return current_month


def gateway():
    key = os.getenv("TOYYIBPAY_SECRET_KEY", "").strip()
    category = os.getenv("TOYYIBPAY_CATEGORY_CODE", "").strip()
    api = os.getenv("API_URL", "").strip().rstrip("/")
    if not api and os.getenv("RAILWAY_ENVIRONMENT_NAME") == "production":
        api = "https://tarannum-production.up.railway.app"
    return key, category, api


@router.get("/payment/config")
def fee_config():
    key, category, api = gateway()
    return dict(ready=bool(key and category and api.startswith("https://")),
                amount=TECH + ACADEMY, first_free_day=25, currency="MYR")


def create_bill(row, user, phone):
    key, category, api = gateway()
    front = os.getenv("FRONTEND_URL", "https://tarannum.ai").rstrip("/")
    if not key or not category or not api.startswith("https://"):
        raise HTTPException(503, "Pembayaran belum dikonfigurasi.")
    year, number = map(int, row.period.split("-"))
    expiry = datetime(year, number, calendar.monthrange(year, number)[1], 23, 59, 59, tzinfo=MY)
    payload = dict(userSecretKey=key, categoryCode=category, billName="Yuran ATNQ",
                   billDescription="Yuran pembelajaran ATNQ termasuk Tarannum AI " + row.period.replace("-", " "),
                   billPriceSetting="1", billAmount=str(row.tech + row.academy),
                   billTo=user.full_name or user.email, billEmail=user.email, billPhone=phone,
                   billPayorInfo="1", billPaymentChannel="0", billSplitPayment="0",
                   # Empty means merchant pays FPX fees. Academy share stays at RM10.
                   billChargeToCustomer="", billChargeToPrepaid="0",
                   billExpiryDate=expiry.strftime("%d-%m-%Y %H:%M:%S"),
                   billExternalReferenceNo=row.id, billReturnUrl=front + "/atnq",
                   billCallbackUrl=api + "/api/institutions/atnq/payment/callback")
    req = request.Request("https://toyyibpay.com/index.php/api/createBill",
                          data=parse.urlencode(payload).encode(),
                          headers={"User-Agent": "Mozilla/5.0 (compatible; Tarannum.ai/1.0)"})
    try:
        with request.urlopen(req, timeout=15) as response:
            code = json.load(response)[0]["BillCode"]
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", code):
            raise ValueError()
        return code
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        raise HTTPException(502, "Bil tidak dapat dijana. Sila cuba lagi.") from exc


def summary(period, row, today):
    return dict(period=period, bonus=period > today, amount=row.tech + row.academy if row else TECH + ACADEMY,
                paid=bool(row and row.paid_at),
                url="https://toyyibpay.com/" + row.bill if row and row.bill and not row.paid_at else None)


def member_for_payment(db, user):
    member = db.get(Membership, (CODE, user.id))
    if not user.email_verified or not member:
        raise HTTPException(403, "Sahkan akaun dan sertai ATNQ dahulu.")
    return member


@router.get("/payment")
def current(user=Depends(get_current_student_user), db: Session = Depends(get_db)):
    member = member_for_payment(db, user)
    today = month()
    period = billing_period(member.joined_at, today)
    return summary(period, db.query(Invoice).filter_by(user_id=user.id, period=period).first(), today)


class Checkout(BaseModel):
    period: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}$")
    phone: str = Field(pattern=r"^[0-9]{9,15}$")


@router.post("/payment")
def checkout(data: Checkout, user=Depends(get_current_student_user), db: Session = Depends(get_db)):
    member_for_payment(db, user)
    # Serialize creation per member, including concurrent requests from two devices.
    member = db.query(Membership).filter_by(code=CODE, user_id=user.id).with_for_update().one()
    today = month()
    if data.period != billing_period(member.joined_at, today):
        raise HTTPException(409, "Bulan telah berubah. Muat semula halaman.")
    row = db.query(Invoice).filter_by(user_id=user.id, period=data.period).first()
    if not row:
        row = Invoice(user_id=user.id, period=data.period)
        db.add(row)
        db.flush()
        row.bill = create_bill(row, user, data.phone)
        db.commit()
    return summary(data.period, row, today)


@router.post("/payment/callback")
def callback(refno: str = Form(..., min_length=1, max_length=128), status: str = Form(...),
             billcode: str = Form(...), order_id: str = Form(...), amount: str = Form(...),
             hash: str = Form(...), db: Session = Depends(get_db)):
    if not valid_callback_hash(status, order_id, refno, hash):
        raise HTTPException(400, "Pengesahan gagal.")
    if status != "1":
        return {"ok": True}
    row = db.query(Invoice).filter_by(id=order_id, bill=billcode).with_for_update().first()
    if not row:
        raise HTTPException(404, "Bil tidak ditemui.")
    try:
        value = Decimal(amount)
        if not value.is_finite() or value != Decimal(row.tech + row.academy) / 100:
            raise ValueError()
    except (ValueError, InvalidOperation):
        raise HTTPException(400, "Amaun tidak sepadan.")
    prior = db.get(Receipt, refno)
    if prior and prior.invoice_id != row.id:
        raise HTTPException(409, "Rujukan telah digunakan.")
    if not prior:
        db.add(Receipt(ref=refno, invoice_id=row.id))
        row.paid_at = row.paid_at or datetime.utcnow()
        db.commit()
    return {"ok": True}


@router.get("/admin/payments")
def report(period: str = "", admin=Depends(get_current_admin_user), db: Session = Depends(get_db)):
    period = period or month()
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", period):
        raise HTTPException(400, "Bulan tidak sah.")
    rows = db.query(Invoice, Membership.student_id, Receipt.ref).join(
        Membership, (Invoice.user_id == Membership.user_id) & (Membership.code == CODE)
    ).outerjoin(Receipt, Receipt.invoice_id == Invoice.id).filter(Invoice.period == period)
    items = {}
    for row, sid, ref in rows:
        entry = items.setdefault(row.id, dict(student_id=sid, refs=[], tech=row.tech if row.paid_at else 0,
                                               academy=row.academy if row.paid_at else 0))
        if ref:
            entry["refs"].append(ref)
    return dict(period=period, items=list(items.values()))
