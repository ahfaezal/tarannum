import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from fastapi import BackgroundTasks, HTTPException
from platform_endpoints import AdminWithdrawalUpdate, admin_notify_paid_withdrawal, admin_update_qari_withdrawal


class PaidNotificationFlowTest(unittest.TestCase):
    def setUp(self):
        self.row = SimpleNamespace(id=uuid4(), qari_id=uuid4(), status='processing', amount_cents=18000)
        self.qari = SimpleNamespace(email='qari@example.com', full_name='Qari Test')
        self.admin = SimpleNamespace(id=uuid4())
        self.db = MagicMock()
        withdrawal_query, earnings_query, user_query = MagicMock(), MagicMock(), MagicMock()
        withdrawal_query.filter.return_value.with_for_update.return_value.first.return_value = self.row
        withdrawal_query.filter.return_value.first.return_value = self.row
        earnings_query.filter.return_value.with_for_update.return_value.all.return_value = []
        user_query.filter.return_value.first.return_value = self.qari
        self.db.query.side_effect = [withdrawal_query, earnings_query, user_query]

    def test_paid_update_queues_only_after_commit(self):
        background = BackgroundTasks()
        result = admin_update_qari_withdrawal(self.row.id, AdminWithdrawalUpdate(status='paid', payment_reference='REF123'), background, self.admin, self.db)
        self.assertEqual(result['status'], 'paid')
        self.db.commit.assert_called_once()
        self.assertEqual(len(background.tasks), 1)
        self.assertEqual(background.tasks[0].args, ('qari@example.com', 'Qari Test', 18000))

    def test_no_notification_for_processing(self):
        background = BackgroundTasks()
        admin_update_qari_withdrawal(self.row.id, AdminWithdrawalUpdate(status='processing'), background, self.admin, self.db)
        self.assertEqual(background.tasks, [])

    def test_manual_notice_rejects_unpaid(self):
        with self.assertRaises(HTTPException) as err:
            admin_notify_paid_withdrawal(self.row.id, self.admin, self.db)
        self.assertEqual(err.exception.status_code, 400)


if __name__ == '__main__':
    unittest.main()
