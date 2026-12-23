"""Public course promotion, lead capture, and ToyyibPay payment workflow."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
from datetime import datetime, timedelta
from typing import Optional
from urllib import error, parse, request
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import case, func
from sqlalchemy.orm import Session

from database import PromotionCampaign, PromotionPaymentAttempt, PromotionRegistration, PromotionVoucher, User, get_db
from auth import get_current_admin_user
from meta_conversions import send_purchase_event


router = APIRouter(prefix="/api/promotions", tags=["promotions"])
logger = logging.getLogger(__name__)
CAMPAIGN_SLUG = "kursus-muazzin-hijjaz-2026"
PROFESSIONAL_AZAN_SLUG = "kursus-profesional-azan-hijjaz-oktober-2026"
PROFESSIONAL_AZAN_PUTRAJAYA_SLUG = "kursus-profesional-azan-putrajaya-disember-2026"
SEKAMAT = "kelas-sekamat"
RESERVATION_MINUTES = 60
MALAYSIA_TZ = ZoneInfo("Asia/Kuala_Lumpur")
# The 19 September 2026 intake is closed at 20 confirmed participants.
# Keep the public campaign published so new leads can still join the waitlist.
CAMPAIGN_REGISTRATION_CLOSED = True


class RegistrationCreate(BaseModel):
    full_name: str = Field(min_length=3, max_length=180)
    phone: str = Field(min_length=8, max_length=30)
    email: EmailStr
    state: str = Field(default="", max_length=80)
    district: str = Field(default="", max_length=100)
    organization: Optional[str] = Field(default=None, max_length=180)
    voucher_number: Optional[str] = Field(default=None, max_length=64)
    registration_consent: bool
    marketing_consent: bool = False
    meta_analytics_consent: bool = False
    attribution_source: Optional[str] = Field(default=None, max_length=80)
    attribution_medium: Optional[str] = Field(default=None, max_length=80)
    attribution_campaign: Optional[str] = Field(default=None, max_length=160)

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        normalized = re.sub(r"[^0-9+]", "", value)
        if not re.fullmatch(r"(?:\+?6)?01\d{8,9}", normalized):
            raise ValueError("Masukkan nombor telefon Malaysia yang sah")
        return normalized

    @field_validator("voucher_number")
    @classmethod
    def normalize_voucher_number(cls, value: Optional[str]) -> Optional[str]:
        if not value:
            return None
        normalized = re.sub(r"\s+", "", value).upper()
        if not re.fullmatch(r"[A-Z0-9-]{3,64}", normalized):
            raise ValueError("Voucher Number tidak sah")
        return normalized


class WaitlistCreate(RegistrationCreate):
    preferred_month: str

    @field_validator("preferred_month")
    @classmethod
    def validate_month(cls, value: str) -> str:
        if value not in {"Oktober 2026", "November 2026", "Disember 2026", "Januari 2027"}:
            raise ValueError("Pilihan bulan tidak sah")
        return value


def _campaign(db: Session, slug: str, lock: bool = False) -> PromotionCampaign:
    query = db.query(PromotionCampaign).filter(PromotionCampaign.slug == slug)
    if lock:
        query = query.with_for_update()
    campaign = query.first()
    if not campaign or campaign.status != "published":
        raise HTTPException(404, "Program tidak ditemui atau belum dibuka")
    return campaign


def _seat_counts(db: Session, campaign_id: UUID) -> tuple[int, int]:
    now = datetime.utcnow()
    paid = db.query(func.count(PromotionRegistration.id)).filter(
        PromotionRegistration.campaign_id == campaign_id,
        PromotionRegistration.status.in_(["paid", "account_linked", "attended"]),
    ).scalar() or 0
    reserved = db.query(func.count(PromotionRegistration.id)).filter(
        PromotionRegistration.campaign_id == campaign_id,
        PromotionRegistration.status == "payment_reserved",
        PromotionRegistration.reservation_expires_at > now,
    ).scalar() or 0
    return int(paid), int(reserved)


def _public_payload(campaign: PromotionCampaign, paid: int, reserved: int) -> dict:
    registration_closed = campaign.slug == CAMPAIGN_SLUG and CAMPAIGN_REGISTRATION_CLOSED
    available = 0 if registration_closed else max(0, campaign.capacity - paid - reserved)
    return {
        "slug": campaign.slug,
        "title": campaign.title,
        "capacity": campaign.capacity,
        "paid_count": paid,
        "reserved_count": reserved,
        "available_count": available,
        "is_full": available == 0,
        "price": campaign.price_cents / 100,
        "starts_at": campaign.starts_at.isoformat(),
    }


def _frontend_url() -> str:
    return os.getenv("PROMOTION_FRONTEND_URL", "http://localhost:3000/kursus-pemantapan-muazzin").rstrip("/")


def _campaign_payment_settings(campaign: PromotionCampaign) -> dict[str, str]:
    if campaign.slug == PROFESSIONAL_AZAN_SLUG:
        return {
            "category_code": os.getenv("TOYYIBPAY_PROFESSIONAL_AZAN_CATEGORY_CODE", "o29hsoks").strip(),
            "frontend_url": os.getenv(
                "PROFESSIONAL_AZAN_FRONTEND_URL",
                "http://localhost:3000/kursus-profesional-azan",
            ).rstrip("/"),
            "bill_name": "Kursus Profesional Azan",
            "bill_description": "Kursus Profesional Azan Maqam Hijjaz 24 Oktober 2026",
            "confirmation": (
                "Terima kasih. Pembayaran RM200 anda telah berjaya dan tempat anda disahkan "
                "untuk Kursus Profesional Azan - Maqam Hijjaz.\n\n"
                "Tarikh: 24 Oktober 2026\n"
                "Masa: 8:30 pagi - 4:00 petang\n"
                "Lokasi: Surau Jumaat Al-Amin, Bandar Tun Razak, Kuala Lumpur\n"
                "Makanan dan minuman disediakan.\n\n"
                "Sila buka akaun pelajar di https://tarannum.ai sebelum kursus bermula.\n\n"
                "Maklumat lanjut akan dihantar melalui WhatsApp atau e-mel.\n"
                "Pertanyaan: 019-250 4000\n\nDaripada team,\nTarannum Technologies"
            ),
        }
    if campaign.slug == PROFESSIONAL_AZAN_PUTRAJAYA_SLUG:
        return {
            # Use the active account-level category unless Putrajaya is explicitly
            # assigned its own category.  The previous fallback pointed at the
            # October intake's legacy category, which may no longer be active.
            "category_code": (
                os.getenv("TOYYIBPAY_PROFESSIONAL_AZAN_PUTRAJAYA_CATEGORY_CODE")
                or os.getenv("TOYYIBPAY_CATEGORY_CODE")
                or os.getenv("TOYYIBPAY_PROFESSIONAL_AZAN_CATEGORY_CODE")
                or "7d359q4h"
            ).strip(),
            "frontend_url": os.getenv(
                "PROFESSIONAL_AZAN_PUTRAJAYA_FRONTEND_URL",
                "http://localhost:3000/kursus-profesional-azan-putrajaya",
            ).rstrip("/"),
            # ToyyibPay accepts a bill name of up to 30 alphanumeric characters,
            # spaces and underscores only.  Keep the public course title on the
            # registration page, but use this compact API-safe bill label.
            "bill_name": "Kursus Azan Putrajaya",
            "bill_description": "Kursus Azan Putrajaya 20 Disember 2026",
            "confirmation": (
                "Terima kasih. Pembayaran anda telah berjaya dan tempat anda disahkan "
                "untuk Kursus Profesional Azan menggunakan Sistem Tarannum.ai.\n\n"
                "Tarikh: 20 Disember 2026\n"
                "Masa: 8:30 pagi - 4:00 petang\n"
                "Lokasi: Masjid Tuanku Mizan Zainal Abidin, Putrajaya\n"
                "Makanan dan minuman disediakan.\n\n"
                "Sila buka akaun pelajar di https://tarannum.ai sebelum kursus bermula.\n\n"
                "Maklumat lanjut akan dihantar melalui WhatsApp atau e-mel.\n"
                "Pertanyaan: 019-250 4000\n\nDaripada team,\nTarannum Technologies"
            ),
        }
    return {
        "category_code": os.getenv("TOYYIBPAY_CATEGORY_CODE", "7d359q4h").strip(),
        "frontend_url": _frontend_url(),
        "bill_name": "Kursus Pemantapan Muazzin",
        "bill_description": "Kursus Muazzin Maqam Hijjaz 19 September 2026",
        "confirmation": (
            "Terima kasih. Pembayaran RM100 anda telah berjaya dan tempat anda disahkan "
            "untuk Kursus Pemantapan Muazzin - Azan Maqam Hijjaz.\n\n"
            "Tarikh: 19 September 2026\nMasa: 8:30 pagi - 4:30 petang\n"
            "Lokasi: Masjid Bandar Seri Putra, Bangi\nMakanan dan minuman disediakan.\n\n"
            "Sila buka akaun pelajar di https://tarannum.ai sebelum kursus bermula "
            "bagi melancarkan perjalanan kursus.\n\n"
            "Maklumat lanjut akan dihantar melalui WhatsApp atau e-mel.\n"
            "Pertanyaan: 019-250 4000\n\nDaripada team,\nTarannum Technologies"
        ),
    }


def _api_url() -> str:
    return os.getenv("API_URL", "http://localhost:8000").rstrip("/")


def _create_toyyibpay_bill(campaign: PromotionCampaign, registration: PromotionRegistration) -> str:
    secret_key = os.getenv("TOYYIBPAY_SECRET_KEY", "").strip()
    settings = _campaign_payment_settings(campaign)
    category_code = settings["category_code"]
    if not secret_key or not category_code:
        raise HTTPException(503, "Pembayaran sedang disediakan. Pendaftaran minat anda telah disimpan.")

    # ToyyibPay reads billExpiryDate as Malaysia local time, not UTC.
    expiry = datetime.now(MALAYSIA_TZ) + timedelta(minutes=30)
    data = {
        "userSecretKey": secret_key,
        "categoryCode": category_code,
        "billName": settings["bill_name"],
        "billDescription": settings["bill_description"],
        "billPriceSetting": "1",
        "billPayorInfo": "1",
        "billAmount": str(registration.payable_cents or campaign.price_cents),
        "billReturnUrl": f"{settings['frontend_url']}/pembayaran?registration={registration.public_token}",
        "billCallbackUrl": f"{_api_url()}/api/promotions/toyyibpay/callback",
        "billExternalReferenceNo": str(registration.id),
        "billTo": registration.full_name,
        "billEmail": registration.email,
        "billPhone": registration.phone,
        "billSplitPayment": "0",
        "billPaymentChannel": "0",
        "billContentEmail": settings["confirmation"],
        "billChargeToCustomer": "",
        "billChargeToPrepaid": "0",
        "billExpiryDate": expiry.strftime("%d-%m-%Y %H:%M:%S"),
    }
    if os.getenv("TOYYIBPAY_ENABLE_DUITNOW_QR", "false").strip().lower() == "true":
        data["enableDuitNowQR"] = "1"
        data["chargeDuitNowQR"] = "0"
    encoded = parse.urlencode(data).encode("utf-8")
    req = request.Request(
        "https://toyyibpay.com/index.php/api/createBill",
        data=encoded,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            # ToyyibPay's edge security rejects Python urllib's default user agent.
            "User-Agent": "Mozilla/5.0 (compatible; Tarannum.ai/1.0; +https://tarannum.ai)",
        },
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=15) as response:
            raw_result = response.read().decode("utf-8").strip()
    except (error.URLError, TimeoutError) as exc:
        raise HTTPException(502, "ToyyibPay tidak dapat dihubungi. Sila cuba lagi.") from exc
    try:
        result = json.loads(raw_result)
    except json.JSONDecodeError as exc:
        logger.warning("ToyyibPay createBill rejected request: %s", raw_result[:200])
        raise HTTPException(502, "ToyyibPay menolak permintaan bil. Sila hubungi pihak penganjur.") from exc
    if not isinstance(result, list) or not result or not result[0].get("BillCode"):
        raise HTTPException(502, "ToyyibPay tidak menghasilkan pautan pembayaran.")
    return str(result[0]["BillCode"])


def _voucher_pricing(
    db: Session,
    campaign: PromotionCampaign,
    voucher_number: Optional[str],
) -> tuple[int, Optional[str]]:
    """Validate a voucher on the server; the browser never decides the amount."""
    if not voucher_number:
        return campaign.price_cents, None
    voucher = db.query(PromotionVoucher).filter(
        PromotionVoucher.campaign_id == campaign.id,
        PromotionVoucher.code == voucher_number,
        PromotionVoucher.is_active.is_(True),
        (PromotionVoucher.expires_at.is_(None)) | (PromotionVoucher.expires_at > datetime.utcnow()),
    ).with_for_update().first()
    if not voucher:
        raise HTTPException(400, "Voucher Number tidak sah atau telah tamat tempoh")
    return voucher.price_cents, voucher.code


@router.get("/{slug}")
def get_campaign(slug: str, db: Session = Depends(get_db)):
    campaign = _campaign(db, slug)
    return _public_payload(campaign, *_seat_counts(db, campaign.id))


@router.post("/{slug}/registrations")
def create_registration(slug: str, payload: RegistrationCreate, db: Session = Depends(get_db)):
    if not payload.registration_consent:
        raise HTTPException(400, "Persetujuan pendaftaran diperlukan")
    campaign = _campaign(db, slug, lock=True)
    if campaign.slug == SEKAMAT:
        if datetime.utcnow() >= campaign.starts_at:
            raise HTTPException(409, "Pendaftaran kelas telah ditutup.")
        if len(payload.full_name.strip()) < 3:
            raise HTTPException(422, "Masukkan nama penuh.")
        email = payload.email.strip().lower()
        existing = db.query(PromotionRegistration).filter_by(campaign_id=campaign.id, email=email).first()
        if existing:
            raise HTTPException(409, "E-mel ini telah didaftarkan. Jangan bayar dua kali. Hubungi urus setia untuk semakan.")
        # No checkout, payment attempt, or automatic confirmation for this class.
        db.add(PromotionRegistration(
            campaign_id=campaign.id, public_token=secrets.token_urlsafe(24),
            full_name=payload.full_name.strip(), phone=payload.phone, email=email,
            state="", district="", registration_consent=True, status="interested",
            attribution_source="kelas-sekamat", payable_cents=campaign.price_cents,
        ))
        db.commit()
        return {"status": "interested", "payment_method": "direct"}
    if campaign.slug == CAMPAIGN_SLUG and CAMPAIGN_REGISTRATION_CLOSED:
        raise HTTPException(409, "Tempat telah penuh. Sila sertai senarai menunggu.")
    paid, reserved = _seat_counts(db, campaign.id)
    email = payload.email.strip().lower()
    registration = db.query(PromotionRegistration).filter(
        PromotionRegistration.campaign_id == campaign.id,
        PromotionRegistration.email == email,
    ).first()
    if registration and registration.status in {"paid", "account_linked", "attended"}:
        return {"status": registration.status, "registration_token": registration.public_token, "already_paid": True}
    if paid + reserved >= campaign.capacity:
        raise HTTPException(409, "Tempat telah penuh. Sila sertai senarai menunggu.")
    payable_cents, voucher_number = _voucher_pricing(db, campaign, payload.voucher_number)
    if not registration:
        registration = PromotionRegistration(
            campaign_id=campaign.id,
            public_token=secrets.token_urlsafe(24),
            email=email,
        )
        db.add(registration)
    registration.full_name = payload.full_name.strip()
    registration.phone = payload.phone
    registration.state = payload.state.strip()
    registration.district = payload.district.strip()
    registration.organization = payload.organization.strip() if payload.organization else None
    registration.voucher_number = voucher_number
    registration.payable_cents = payable_cents
    registration.registration_consent = True
    registration.marketing_consent = payload.marketing_consent
    registration.meta_analytics_consent = payload.meta_analytics_consent
    if not registration.attribution_source:
        registration.attribution_source = (payload.attribution_source or "unknown").strip().lower()
        registration.attribution_medium = (payload.attribution_medium or "").strip().lower() or None
        registration.attribution_campaign = (payload.attribution_campaign or "").strip() or None
    registration.consented_at = datetime.utcnow()
    registration.status = "interested"
    db.flush()
    try:
        bill_code = _create_toyyibpay_bill(campaign, registration)
    except HTTPException:
        # Keep the lead, but do not consume a seat when checkout creation fails.
        registration.status = "interested"
        registration.reservation_expires_at = None
        db.commit()
        raise
    registration.toyyibpay_bill_code = bill_code
    db.add(PromotionPaymentAttempt(registration_id=registration.id, bill_code=bill_code))
    registration.status = "payment_reserved"
    registration.reservation_expires_at = datetime.utcnow() + timedelta(minutes=RESERVATION_MINUTES)
    db.commit()
    return {
        "status": registration.status,
        "registration_token": registration.public_token,
        "checkout_url": f"https://toyyibpay.com/{bill_code}",
        "payment_amount": payable_cents / 100,
        "reservation_minutes": RESERVATION_MINUTES,
    }


@router.post("/{slug}/waitlist")
def join_waitlist(slug: str, payload: WaitlistCreate, db: Session = Depends(get_db)):
    if slug == SEKAMAT:
        raise HTTPException(404, "Tiada senarai menunggu.")
    if not payload.registration_consent:
        raise HTTPException(400, "Persetujuan diperlukan")
    campaign = _campaign(db, slug)
    email = payload.email.strip().lower()
    registration = db.query(PromotionRegistration).filter(
        PromotionRegistration.campaign_id == campaign.id,
        PromotionRegistration.email == email,
    ).first()
    if not registration:
        registration = PromotionRegistration(campaign_id=campaign.id, public_token=secrets.token_urlsafe(24), email=email)
        db.add(registration)
    registration.full_name = payload.full_name.strip()
    registration.phone = payload.phone
    registration.state = payload.state.strip()
    registration.district = payload.district.strip()
    registration.organization = payload.organization.strip() if payload.organization else None
    registration.registration_consent = True
    registration.marketing_consent = payload.marketing_consent
    registration.meta_analytics_consent = payload.meta_analytics_consent
    if not registration.attribution_source:
        registration.attribution_source = (payload.attribution_source or "unknown").strip().lower()
        registration.attribution_medium = (payload.attribution_medium or "").strip().lower() or None
        registration.attribution_campaign = (payload.attribution_campaign or "").strip() or None
    registration.preferred_month = payload.preferred_month
    registration.status = "waitlisted"
    registration.consented_at = datetime.utcnow()
    db.commit()
    return {"status": "waitlisted"}


@router.post("/toyyibpay/callback")
def toyyibpay_callback(
    refno: str = Form(...),
    status: str = Form(...),
    billcode: str = Form(...),
    order_id: str = Form(...),
    amount: str = Form(...),
    hash: str = Form(...),
    db: Session = Depends(get_db),
):
    secret_key = os.getenv("TOYYIBPAY_SECRET_KEY", "")
    expected = hashlib.md5(f"{secret_key}{status}{order_id}{refno}ok".encode("utf-8")).hexdigest()
    if not secret_key or not secrets.compare_digest(expected.lower(), hash.lower()):
        raise HTTPException(400, "Callback tidak sah")
    try:
        registration_id = UUID(order_id)
    except ValueError as exc:
        raise HTTPException(400, "Rujukan pembayaran tidak sah") from exc
    registration = db.query(PromotionRegistration).filter(PromotionRegistration.id == registration_id).with_for_update().first()
    if not registration:
        raise HTTPException(404, "Pendaftaran tidak ditemui")
    known_bill = registration.toyyibpay_bill_code == billcode or db.query(PromotionPaymentAttempt.id).filter(
        PromotionPaymentAttempt.registration_id == registration.id,
        PromotionPaymentAttempt.bill_code == billcode,
    ).first() is not None
    if not known_bill:
        raise HTTPException(404, "Bil pembayaran tidak ditemui")
    newly_paid = status == "1" and registration.status not in {"paid", "account_linked", "attended"}
    if newly_paid:
        registration.status = "paid"
        registration.toyyibpay_reference_no = refno
        registration.payment_amount = float(amount)
        registration.paid_at = datetime.utcnow()
        registration.reservation_expires_at = None
        existing_user = db.query(User).filter(func.lower(User.email) == registration.email.lower()).first()
        if existing_user:
            registration.user_id = existing_user.id
            registration.status = "account_linked"
    elif status == "3" and registration.status == "payment_reserved" and registration.toyyibpay_bill_code == billcode:
        registration.status = "payment_failed"
        registration.reservation_expires_at = None
    db.commit()
    if newly_paid and registration.meta_analytics_consent:
        send_purchase_event(
            event_id=f"professional-azan-purchase-{registration.public_token}",
            email=registration.email,
            phone=registration.phone,
            value=registration.payment_amount,
        )
    return {"status": "ok"}


@router.get("/{slug}/registrations/{token}")
def registration_status(slug: str, token: str, db: Session = Depends(get_db)):
    campaign = _campaign(db, slug)
    registration = db.query(PromotionRegistration).filter(
        PromotionRegistration.campaign_id == campaign.id,
        PromotionRegistration.public_token == token,
    ).first()
    if not registration:
        raise HTTPException(404, "Pendaftaran tidak ditemui")
    return {
        "status": registration.status,
        "paid": registration.status in {"paid", "account_linked", "attended"},
        "account_linked": registration.user_id is not None,
        "email": registration.email,
        "full_name": registration.full_name,
    }


@router.get("/{slug}/admin/registrations")
def admin_registrations(
    slug: str,
    db: Session = Depends(get_db),
    _admin: User = Depends(get_current_admin_user),
):
    """Admin-only participant and planning view; never expose this PII publicly."""
    campaign = _campaign(db, slug)
    rows = db.query(PromotionRegistration).filter(
        PromotionRegistration.campaign_id == campaign.id,
    ).order_by(PromotionRegistration.created_at.desc()).all()
    paid, reserved = _seat_counts(db, campaign.id)
    status_counts = {
        status: count
        for status, count in db.query(
            PromotionRegistration.status,
            func.count(PromotionRegistration.id),
        ).filter(
            PromotionRegistration.campaign_id == campaign.id,
        ).group_by(PromotionRegistration.status).all()
    }
    return {
        "campaign": _public_payload(campaign, paid, reserved),
        "status_counts": status_counts,
        "source_counts": [
            {"source": source or "unknown", "registrations": count, "paid": paid_count}
            for source, count, paid_count in db.query(
                PromotionRegistration.attribution_source,
                func.count(PromotionRegistration.id),
                func.sum(case((PromotionRegistration.status.in_(["paid", "account_linked", "attended"]), 1), else_=0)),
            ).filter(PromotionRegistration.campaign_id == campaign.id)
            .group_by(PromotionRegistration.attribution_source)
            .order_by(func.count(PromotionRegistration.id).desc()).all()
        ],
        "registrations": [
            {
                "id": str(row.id),
                "full_name": row.full_name,
                "phone": row.phone,
                "email": row.email,
                "state": row.state,
                "district": row.district,
                "organization": row.organization,
                "status": row.status,
                "payment_method": "direct" if row.status in {"paid", "account_linked", "attended"} and not row.toyyibpay_bill_code else ("toyyibpay" if row.toyyibpay_bill_code else None),
                "marketing_consent": row.marketing_consent,
                "preferred_month": row.preferred_month,
                "voucher_number": row.voucher_number,
                "payable_amount": (row.payable_cents or campaign.price_cents) / 100,
                "paid_at": row.paid_at.isoformat() if row.paid_at else None,
                "account_linked": row.user_id is not None,
                "created_at": row.created_at.isoformat(),
                "attribution_source": row.attribution_source or "unknown",
                "attribution_medium": row.attribution_medium,
                "attribution_campaign": row.attribution_campaign,
            }
            for row in rows
        ],
    }


@router.post("/{slug}/admin/registrations/{registration_id}/direct-payment")
def record_direct_payment(
    slug: str,
    registration_id: UUID,
    db: Session = Depends(get_db),
    _admin: User = Depends(get_current_admin_user),
):
    """Record an offline/direct payment without fabricating a ToyyibPay transaction."""
    campaign = _campaign(db, slug, lock=True)
    registration = db.query(PromotionRegistration).filter(
        PromotionRegistration.id == registration_id,
        PromotionRegistration.campaign_id == campaign.id,
    ).with_for_update().first()
    if not registration:
        raise HTTPException(404, "Pendaftaran tidak ditemui")
    if registration.status not in {"paid", "account_linked", "attended"}:
        paid, _reserved = _seat_counts(db, campaign.id)
        if paid >= campaign.capacity:
            raise HTTPException(409, "Tempat kursus telah penuh")
        registration.status = "paid"
        registration.paid_at = datetime.utcnow()
        registration.payment_amount = (registration.payable_cents or campaign.price_cents) / 100
        registration.reservation_expires_at = None
        registration.toyyibpay_bill_code = None
        registration.toyyibpay_reference_no = None
        db.commit()
    return {"id": str(registration.id), "status": registration.status, "payment_method": "direct", "note": "Bayaran secara terus"}
