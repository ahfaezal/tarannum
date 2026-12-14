"""Verify student visibility for current and legacy Qari references."""
import os
import unittest
import uuid
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "postgresql://fake:fake@localhost/fake")
os.environ.setdefault("SECRET_KEY", "local-test-secret-long-enough-for-validation")

from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from database import QariContent, Reference, TextSegment, UserSession, UserRole
from db_reference_library import DBReferenceLibrary, student_visible_reference_filter
from qari_service import qari_service


@compiles(PG_UUID, "sqlite")
def sqlite_uuid(_type, _compiler, **_kw):
    return "CHAR(32)"


class ReferenceVisibilityTest(unittest.TestCase):
    def test_visibility_and_legacy_fallback(self):
        engine = create_engine("sqlite:///:memory:")
        Reference.__table__.create(engine)
        QariContent.__table__.create(engine)
        TextSegment.__table__.create(engine)
        UserSession.__table__.create(engine)
        qari = uuid.uuid4()
        with Session(engine) as db:
            for name in ("legacy", "student", "draft", "inactive", "demo_waiting", "demo_approved"):
                db.add(Reference(id=name, owner_id=qari, title=name, filename=name, file_path=name, duration=1, file_size=1))
            db.flush()
            for name, status, active, approved in (
                ("student", "students_only", True, False),
                ("draft", "draft", True, False),
                ("inactive", "inactive", False, False),
                ("demo_waiting", "public_demo", True, False),
                ("demo_approved", "public_demo", True, True),
            ):
                db.add(QariContent(qari_id=qari, reference_id=name, visibility_status=status, is_active=active, public_demo_approved=approved))
            db.commit()
            found = set(db.scalars(select(Reference.id).where(student_visible_reference_filter())))
            self.assertEqual(found, {"legacy", "student", "demo_approved"})
            library = DBReferenceLibrary()
            with patch.object(library, "_reference_to_dict", side_effect=lambda ref, **kw: {"id": ref.id}):
                self.assertIsNone(library.get_reference("draft", user_role=UserRole.STUDENT, student_qari_id=str(qari), db=db))
                self.assertEqual(library.get_reference("student", user_role=UserRole.STUDENT, student_qari_id=str(qari), db=db)["id"], "student")
                self.assertEqual(library.get_reference("draft", user_role=UserRole.ADMIN, db=db)["id"], "draft")
                listed = library.list_references(user_role=UserRole.STUDENT, student_qari_id=str(qari), db=db)
                self.assertEqual({item["id"] for item in listed}, {"legacy", "student", "demo_approved"})
                qari_service.update_qari_content("student", str(qari), visibility_status="draft", db=db)
                self.assertIsNone(library.get_reference("student", user_role=UserRole.STUDENT, student_qari_id=str(qari), db=db))
                self.assertIn("student", {item["reference_id"] for item in qari_service.get_qari_content(str(qari), db=db)})
                qari_service.update_qari_content("student", str(qari), visibility_status="students_only", db=db)
                self.assertEqual(library.get_reference("student", user_role=UserRole.STUDENT, student_qari_id=str(qari), db=db)["id"], "student")
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
