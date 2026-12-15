"""Best-effort email notification; the withdrawal remains authoritative."""
import json
import logging
import os
from urllib import error, request

logger = logging.getLogger(__name__)


def send_paid_notification(email: str, qari_name: str, amount_cents: int) -> bool:
    """Notify the Qari after the administrator has recorded payment."""
    environment = (os.getenv("RAILWAY_ENVIRONMENT_NAME") or os.getenv("ENVIRONMENT") or "").strip().lower()
    recipient = email if environment == "production" else os.getenv("QARI_PAID_NOTIFICATION_TEST_EMAIL", "").strip()
    key = os.getenv("RESEND_API_KEY", "").strip()
    sender = os.getenv("EMAIL_FROM", "").strip()
    if not recipient or not key or not sender:
        logger.warning("Qari paid notification skipped: email configuration incomplete")
        return False
    payload = {"from": sender, "to": [recipient], "subject": "Pengeluaran Qari telah diproses",
               "text": f"Assalamualaikum {qari_name},\n\nBayaran pengeluaran sebanyak RM{amount_cents / 100:.2f} telah ditandakan sebagai dibayar oleh pentadbir. Sila semak akaun bank tuan/puan.\n\nTerima kasih atas sumbangan tuan/puan bersama Tarannum.ai."}
    req = request.Request("https://api.resend.com/emails", data=json.dumps(payload).encode("utf-8"),
                          headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                   "Accept": "application/json", "User-Agent": "TarannumAI/1.0 (+https://tarannum.ai)"}, method="POST")
    try:
        with request.urlopen(req, timeout=10) as result:
            return 200 <= result.status < 300
    except error.HTTPError as exc:
        logger.warning("Qari paid notification failed: HTTP %s", exc.code)
    except Exception as exc:
        logger.warning("Qari paid notification failed: %s", type(exc).__name__)
    return False


def send_withdrawal_notification(qari_name: str, amount_cents: int) -> None:
    environment = (os.getenv("RAILWAY_ENVIRONMENT_NAME") or os.getenv("ENVIRONMENT") or "").strip().lower()
    recipient = os.getenv("QARI_WITHDRAWAL_NOTIFICATION_EMAIL", "").strip()
    if not recipient and environment == "production":
        recipient = "ahfaezal@gmail.com"
    key = os.getenv("RESEND_API_KEY", "").strip()
    sender = os.getenv("EMAIL_FROM", "").strip()
    if not recipient or not key or not sender:
        logger.warning("Qari withdrawal notification skipped: email configuration incomplete")
        return
    payload = {"from": sender, "to": [recipient], "subject": "Permohonan pengeluaran Qari baharu",
               "text": f"Permohonan pengeluaran baharu.\nQari: {qari_name}\nJumlah: RM{amount_cents / 100:.2f}\n\nSila semak dashboard pentadbir Tarannum.ai."}
    req = request.Request("https://api.resend.com/emails", data=json.dumps(payload).encode("utf-8"),
                          headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                                   "Accept": "application/json", "User-Agent": "TarannumAI/1.0 (+https://tarannum.ai)"}, method="POST")
    try:
        with request.urlopen(req, timeout=10) as result:
            if not 200 <= result.status < 300:
                raise RuntimeError("Email provider rejected notification")
    except error.HTTPError as exc:
        logger.warning("Qari withdrawal notification failed: HTTP %s; request remains recorded", exc.code)
    except Exception as exc:
        logger.warning("Qari withdrawal notification failed: %s; request remains recorded", type(exc).__name__)
