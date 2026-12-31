"""Integration test; runs only against the dedicated local disposable cluster."""
import os
import unittest
from datetime import datetime
from uuid import uuid4

SAFE_URL = "postgresql://award_test@127.0.0.1:55449/award_ci"


@unittest.skipUnless(os.environ.get("DATABASE_URL") == SAFE_URL, "requires isolated local test database")
class AwardPostgresTests(unittest.TestCase):
    def test_issue_verify_and_repeat_without_duplicates(self):
        from database import (Base, engine, SessionLocal, User, Reference, Course, TrainingChallenge,
                              TrainingChallengeParticipant, UserSession, AnalysisResult, Certificate, CertificateEvent,
                              CEOSignature, QariSignature)
        from award_certificates import preview_awards, issue_awards
        from certification_endpoints import my_certificates, verify_certificate

        Base.metadata.create_all(engine)
        db = SessionLocal()
        try:
            tag = str(uuid4())
            qari = User(email=tag + "-q@example.test", full_name="Qari Ujian", role="qari")
            admin = User(email=tag + "-admin@example.test", full_name="Admin Ujian", role="admin")
            students = [User(email=f"{tag}-{i}@example.test", full_name=f"Peserta {i}", role="student",
                             ic_number="123456789012", address="Alamat ujian", phone_number="0123456789") for i in range(5)]
            ref = Reference(id=tag, title="Rujukan ujian", filename="test.wav", file_path="test.wav", duration=60, file_size=100)
            db.add_all([qari, admin, ref, *students]); db.flush()
            if not db.get(CEOSignature, 1):
                db.add(CEOSignature(id=1, image_data=b"test-signature", checksum="test", mime_type="image/png"))
            db.add(QariSignature(qari_id=qari.id, image_data=b"test-signature", checksum="test", mime_type="image/png", is_active=True))
            start = datetime(2026, 12, 27, 0); end = datetime(2026, 12, 27, 8)
            course = Course(title="Kursus Ujian", certificate_course_title="KURSUS UJIAN", competency_name="AZAN UJIAN",
                            qari_id=qari.id, certificate_category="azan", reference_id=ref.id, starts_at=start, location="Banting")
            db.add(course); db.flush()
            challenge = TrainingChallenge(qari_id=qari.id, course_id=course.id, reference_id=ref.id,
                                          title="Papan skor ujian", start_at=start, end_at=end)
            db.add(challenge); db.flush()
            for student, score in zip(students, [85, 83.25, 79.44, 79.19, 78.88]):
                db.add(TrainingChallengeParticipant(challenge_id=challenge.id, student_id=student.id))
                session = UserSession(user_id=student.id, reference_id=ref.id)
                db.add(session); db.flush()
                db.add(AnalysisResult(user_session_id=session.id, reference_id=ref.id, score=score, created_at=start))
            db.commit()
            preview = preview_awards(db, challenge.id)
            self.assertEqual([w["displayed_score"] for w in preview["winners"]], [85, 83, 79, 79, 79])
            issued = issue_awards(db, challenge.id, preview["fingerprint"], admin.id)
            db.commit()
            self.assertEqual(len(issued), 5)
            self.assertEqual(len({c.certificate_number for c in issued}), 5)
            self.assertEqual(len({c.verification_token for c in issued}), 5)
            for cert in issued:
                verified = verify_certificate(cert.verification_token, db)
                self.assertEqual(verified["certificate_number"], cert.certificate_number)
                self.assertNotIn("ceo_signature_png", verified["details"])
                self.assertNotIn("qari_signature_png", verified["details"])
                self.assertNotIn("student_id", verified["details"])
                self.assertNotIn("raw_score", verified["details"])
                self.assertTrue(cert.snapshot_json["ceo_signature_png"])
                self.assertTrue(cert.snapshot_json["qari_signature_png"])
                student = next(s for s in students if s.id == cert.student_id)
                self.assertIn(cert.certificate_number, [c["certificate_number"] for c in my_certificates(student, db)])
                self.assertEqual(db.query(CertificateEvent).filter_by(certificate_id=cert.id, event_type="issued").count(), 1)
            repeated = issue_awards(db, challenge.id, preview["fingerprint"], admin.id)
            db.commit()
            self.assertEqual({c.id for c in repeated}, {c.id for c in issued})
            self.assertEqual(db.query(Certificate).filter(Certificate.course_id == course.id).count(), 5)
        finally:
            db.close()
