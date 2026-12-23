import unittest
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import institution_routes as api


class TestRegistration(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with patch.object(engine.dialect.type_compiler, "visit_UUID", lambda *a, **kw: "CHAR(32)", create=True):
            api.Base.metadata.create_all(engine, tables=[
                model.__table__ for model in (api.User, api.Registration, api.Membership, api.Attempt)])
        self.db = Session(engine, autoflush=False)
        self.addCleanup(self.db.close)
        self.a, self.b = [api.User(email=name+"@example.org", email_verified=True,
                                   subscription_status="trial") for name in ["a", "b"]]
        self.db.add_all([self.a, self.b])
        self.db.commit()

    def call(self, action):
        return api.configure(action, None, self.db)

    def submit(self, pin, student=None):
        return api.join(api.Join(student_id=" ab-01 ", classroom="1A",
                                 program=api.PROGRAMS[0], pin=pin), student or self.a, self.db)

    def rejects(self, code, *args):
        with self.assertRaises(HTTPException) as err:
            self.submit(*args)
        self.assertEqual(code, err.exception.status_code)
        self.db.rollback()

    def test_registration(self):
        self.rejects(403, "00000000")
        pin = self.call("rotate")["pin"]
        self.assertFalse(api.status(self.db)["opened"])
        self.call("open")
        self.assertEqual(self.submit(pin)["student_id"], "AB-01")
        self.assertEqual(self.submit(pin), api.mine(self.a, self.db))
        self.rejects(409, pin, self.b)
        self.call("close")
        self.rejects(403, pin, self.b)
        data = api.roster(None, self.db)
        self.assertEqual(len(data["members"]), 1)
        self.assertTrue(data["qr"].startswith("data:image/png;base64,"))
        self.assertEqual(self.a.subscription_status, "trial")

    def test_pin_limits(self):
        pin = self.call("rotate")["pin"]
        self.call("open")
        wrong = "00000000" if pin != "00000000" else "00000001"
        for _ in range(5):
            self.rejects(403, wrong)
        self.rejects(429, pin)
        self.b.email_verified = False
        self.db.commit()
        self.rejects(403, pin, self.b)

    def test_rotation_and_reopening(self):
        with patch.object(api.secrets, "randbelow", return_value=12):
            old = self.call("rotate")["pin"]
        self.assertEqual(old, "00000012")
        self.call("open")
        with patch.object(api.secrets, "randbelow", return_value=34):
            new = self.call("rotate")["pin"]
        self.rejects(403, old)
        self.call("close")
        self.rejects(403, new)
        self.call("open")
        self.submit(new)
        self.assertIsNone(api.mine(self.b, self.db))
        self.assertEqual(api.mine(self.a, self.db)["classroom"], "1A")

    def test_toggle_without_changing_memberships_or_open_status(self):
        pin = self.call("rotate")["pin"]
        self.call("pin-off")
        self.assertFalse(api.status(self.db)["pin_required"])
        self.rejects(403, None)
        self.call("open")
        payload = api.Join(student_id="x1", program=api.PROGRAMS[0], classroom="A")
        self.assertEqual(api.join(payload, self.a, self.db)["student_id"], "X1")
        self.call("pin-on")
        self.assertTrue(api.status(self.db)["opened"])
        self.assertEqual(api.join(payload, self.a, self.db)["student_id"], "X1")
        self.rejects(422, None, self.b)
        self.assertEqual(self.submit(pin, self.b)["student_id"], "AB-01")
        self.call("pin-off")
        self.call("rotate")
        self.assertFalse(api.status(self.db)["pin_required"])
