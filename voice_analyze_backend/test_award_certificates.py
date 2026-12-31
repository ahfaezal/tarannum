import os
import base64
import io
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost/test")

import qrcode
from PIL import Image
from award_certificates import issue_awards, select_awards
from certificate_renderer import render_certificate_pdf


class AwardTests(unittest.TestCase):
    def test_banting_ties_use_displayed_scores_and_best_attempt(self):
        timestamp = datetime(2026, 12, 27, 7)
        rows = [("one", "Umar", 85, timestamp), ("two", "Luqman", 83.25, timestamp),
                ("three", "Aziph", 79.44, timestamp), ("four", "Abdul", 79.19, timestamp),
                ("five", "Adam", 78.88, timestamp), ("five", "Adam", 70, timestamp),
                ("six", "Other", 77.4, timestamp)]
        winners = select_awards(rows)
        self.assertEqual([w["displayed_score"] for w in winners], [85, 83, 79, 79, 79])
        self.assertEqual([w["certificate_type"] for w in winners],
                         ["award_gold", "award_silver", "award_bronze", "award_bronze", "award_bronze"])

    def test_tied_first_place_gets_gold_and_earliest_equal_attempt_is_used(self):
        early = datetime(2026, 12, 27, 1)
        late = datetime(2026, 12, 27, 2)
        winners = select_awards([("a", "A", 84.5, late), ("a", "A", 84.5, early),
                                 ("b", "B", 85, late), ("c", "C", 83, late), ("d", "D", 79, late)])
        self.assertEqual([w["certificate_type"] for w in winners],
                         ["award_gold", "award_gold", "award_silver", "award_bronze"])
        self.assertEqual(next(w for w in winners if w["student_id"] == "a")["achieved_at"], early.isoformat())

    def test_changed_preview_never_issues_certificates(self):
        db = MagicMock()
        db.get_bind.return_value.dialect.name = "postgresql"
        with patch("award_certificates.preview_awards", return_value={"fingerprint": "a" * 64}):
            with self.assertRaisesRegex(ValueError, "changed"):
                issue_awards(db, uuid4(), "b" * 64, uuid4())
        db.add.assert_not_called()

    def test_award_pdf_contains_real_verification_target(self):
        url = "https://tarannum.ai/verify/test-token-not-production"
        snapshot = {"student_name": "NAMA PESERTA", "displayed_score": 79, "verification_url": url,
                    "certificate_course_title": "KURSUS PROFESIONAL AZAN", "course_date": "2026-12-27T00:00:00",
                    "course_location": "Banting", "competency_name": "AZAN MAQAM HIJJAZ",
                    "ceo_name": "CEO", "qari_name": "PENGAJAR"}
        image = io.BytesIO()
        Image.new("RGBA", (20, 20), (20, 20, 20, 255)).save(image, format="PNG")
        snapshot["ceo_signature_png"] = base64.b64encode(image.getvalue()).decode("ascii")
        snapshot["qari_signature_png"] = snapshot["ceo_signature_png"]
        db = MagicMock()
        db.get.return_value = None
        db.query.return_value.filter.return_value.first.return_value = None
        for kind in ("gold", "silver", "bronze"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                cert = SimpleNamespace(certificate_type="award_" + kind, certificate_number="TEST-" + kind,
                                       snapshot_json=snapshot, course_id=None, qari_id=uuid4())
                qr = qrcode.QRCode(box_size=3, border=2)
                with patch.dict(os.environ, {"CERTIFICATE_OUTPUT_DIR": directory}), patch("certificate_renderer.qrcode.QRCode", return_value=qr), patch.object(qr, "add_data", wraps=qr.add_data) as add_data:
                    path = render_certificate_pdf(db, cert)
                self.assertTrue(Path(path).read_bytes().startswith(b"%PDF-"))
                self.assertEqual(len(cert.document_hash), 64)
                add_data.assert_called_once_with(url)


if __name__ == "__main__":
    unittest.main()
