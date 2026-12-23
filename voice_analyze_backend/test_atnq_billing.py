import unittest
from unittest.mock import patch
from datetime import datetime
from fastapi import HTTPException
import atnq_billing as fees
import test_institution_routes as registration


class TestBilling(unittest.TestCase):
    def setUp(self):
        fixture = registration.TestRegistration()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.db, self.user = fixture.db, fixture.a
        with patch.object(self.db.bind.dialect.type_compiler, "visit_UUID", lambda *a, **k: "CHAR(32)", create=True):
            fees.Base.metadata.create_all(self.db.bind, tables=[fees.Invoice.__table__, fees.Receipt.__table__])
        pin = fixture.call("rotate")["pin"]
        fixture.call("open")
        fixture.submit(pin)
        self.db.get(fees.Membership, (fees.CODE, self.user.id)).joined_at = datetime(2026,12,10)
        self.db.commit()
        self.data = fees.Checkout(period="2026-12", phone="0123456789")

    @patch.object(fees, "month", return_value="2026-12")
    @patch.object(fees, "create_bill", return_value="Bill1")
    def test_monthly_allocation(self, create, period):
        for _ in range(2):
            self.assertEqual(fees.checkout(self.data, self.user, self.db)["amount"], 3500)
        create.assert_called_once()
        row = self.db.query(fees.Invoice).one()

        def notify(ref="tx1", amount="35.00", bill="Bill1", status="1"):
            return fees.callback(ref, status, bill, row.id, amount, "invalid", self.db)

        with self.assertRaises(HTTPException):
            notify()
        with patch.object(fees, "valid_callback_hash", return_value=True):
            with self.assertRaises(HTTPException):
                notify(amount="34.99")
            with self.assertRaises(HTTPException):
                notify(bill="unrelated")
            notify(status="3")
            self.assertFalse(fees.current(self.user, self.db)["paid"])
            notify()
            notify()
            notify(ref="tx2")
        self.assertTrue(fees.current(self.user, self.db)["paid"])
        item, = fees.report("2026-12", None, self.db)["items"]
        self.assertEqual((item["tech"], item["academy"]), (2500, 1000))
        self.assertCountEqual(item["refs"], ["tx1", "tx2"])
        period.return_value = "2027-01"
        self.assertFalse(fees.current(self.user, self.db)["paid"])
        with self.assertRaises(HTTPException):
            fees.checkout(self.data, self.user, self.db)
        self.assertEqual(self.user.subscription_status, "trial")

    def test_bill_payload(self):
        import os
        from urllib.parse import parse_qs
        from types import SimpleNamespace
        from io import BytesIO
        settings = dict(TOYYIBPAY_SECRET_KEY="test", TOYYIBPAY_CATEGORY_CODE="test", API_URL="https://example.org")
        with patch.dict(os.environ, settings), patch.object(fees.request, "urlopen", return_value=BytesIO(b'[{"BillCode":"abc"}]')) as send:
            fees.create_bill(SimpleNamespace(id="test", tech=2500, academy=1000, period="2028-02"), self.user, self.data.phone)
            form = parse_qs(send.call_args.args[0].data.decode(), keep_blank_values=True)
            self.assertEqual(form["billChargeToCustomer"], [""])
            self.assertEqual(form["billExpiryDate"], ["29-02-2028 23:59:59"])
            self.assertEqual(form["billAmount"], ["3500"])
            self.assertEqual(form["billSplitPayment"], ["0"])

    def test_cutoff_malaysia(self):
        self.assertEqual(fees.billing_period(datetime(2026,12,24,15,59,59), "2026-12"), "2026-12")
        self.assertEqual(fees.billing_period(datetime(2026,12,24,16), "2026-12"), "2027-01")
        self.assertEqual(fees.billing_period(datetime(2026,12,31,12), "2027-01"), "2027-01")
        self.assertEqual(fees.billing_period(datetime(2028,2,29), "2028-02"), "2028-03")

    @patch.object(fees, "month", return_value="2026-12")
    @patch.object(fees, "create_bill", return_value="NewYear")
    def test_bonus_not_rebilled(self, create, period):
        self.db.get(fees.Membership, (fees.CODE, self.user.id)).joined_at = datetime(2026,12,24,16)
        self.db.commit()
        self.assertTrue(fees.current(self.user, self.db)["bonus"])
        with self.assertRaises(HTTPException):
            fees.checkout(self.data, self.user, self.db)
        self.data.period = "2027-01"
        fees.checkout(self.data, self.user, self.db)
        row = self.db.query(fees.Invoice).one()
        with patch.object(fees, "valid_callback_hash", return_value=True):
            fees.callback("receipt", "1", row.bill, row.id, "35.00", "mock", self.db)
        for period.return_value in ["2026-12", "2027-01"]:
            self.assertTrue(fees.current(self.user, self.db)["paid"])
        period.return_value = "2027-02"
        self.assertFalse(fees.current(self.user, self.db)["paid"])
        create.assert_called_once()
