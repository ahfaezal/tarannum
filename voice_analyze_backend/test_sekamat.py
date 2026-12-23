from datetime import datetime
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import uuid4

import promotion_endpoints as p


class ManualRegistration(TestCase):
    @patch.object(p, "_create_toyyibpay_bill")
    @patch.object(p, "_campaign")
    def test_manual_only(self, campaign, gateway):
        db = MagicMock()
        campaign.return_value = SimpleNamespace(slug=p.SEKAMAT, id=uuid4(), starts_at=datetime(2099, 1, 1), price_cents=3000)
        query = db.query.return_value.filter_by.return_value
        query.first.return_value = None
        payload = p.RegistrationCreate(full_name="Nur Peserta",email="nur@example.com",
                                       phone="0123456789",registration_consent=True)
        result = p.create_registration(p.SEKAMAT, payload, db)
        self.assertEqual(result, {"status":"interested", "payment_method":"direct"})
        record = db.add.call_args.args[0]
        self.assertEqual(record.payable_cents, 3000)
        self.assertIsNone(record.paid_at)
        query.first.return_value = record
        with self.assertRaises(p.HTTPException) as err:
            p.create_registration(p.SEKAMAT, payload, db)
        self.assertEqual(err.exception.status_code, 409)
        db.commit.assert_called_once()
        gateway.assert_not_called()
