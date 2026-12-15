import json
import os
import unittest
from unittest.mock import patch

from qari_withdrawal_notification import send_withdrawal_notification, send_paid_notification


class Response:
    status = 202
    def __enter__(self): return self
    def __exit__(self, *args): return False


class WithdrawalNotificationTest(unittest.TestCase):
    def test_paid_notification_targets_qari_without_bank_details(self):
        env = {'RAILWAY_ENVIRONMENT_NAME': 'production', 'RESEND_API_KEY': 'test-key', 'EMAIL_FROM': 'support@example.com'}
        with patch.dict(os.environ, env, clear=True), patch('qari_withdrawal_notification.request.urlopen', return_value=Response()) as send:
            self.assertTrue(send_paid_notification('qari@example.com', 'QARI TEST', 18000))
        payload = json.loads(send.call_args.args[0].data)
        self.assertEqual(payload['to'], ['qari@example.com'])
        self.assertIn('RM180.00', payload['text'])
        self.assertNotIn('account_number', payload['text'])
        self.assertEqual(send.call_args.args[0].get_header('User-agent'), 'TarannumAI/1.0 (+https://tarannum.ai)')

    def test_paid_notification_does_not_email_real_qari_in_staging(self):
        env = {'RAILWAY_ENVIRONMENT_NAME': 'staging', 'RESEND_API_KEY': 'test-key', 'EMAIL_FROM': 'support@example.com'}
        with patch.dict(os.environ, env, clear=True), patch('qari_withdrawal_notification.request.urlopen') as send:
            self.assertFalse(send_paid_notification('qari@example.com', 'QARI TEST', 18000))
        send.assert_not_called()

    def test_production_email_contains_no_bank_details(self):
        env = {'RAILWAY_ENVIRONMENT_NAME': 'production', 'RESEND_API_KEY': 'test-key', 'EMAIL_FROM': 'support@example.com'}
        with patch.dict(os.environ, env, clear=True), patch('qari_withdrawal_notification.request.urlopen', return_value=Response()) as send:
            send_withdrawal_notification('QARI TEST', 5000)
        payload = json.loads(send.call_args.args[0].data)
        self.assertEqual(send.call_args.args[0].get_header('User-agent'), 'TarannumAI/1.0 (+https://tarannum.ai)')
        self.assertEqual(payload['to'], ['ahfaezal@gmail.com'])
        self.assertIn('RM50.00', payload['text'])
        self.assertNotIn('account_number', payload['text'])

    def test_staging_does_not_send_to_production_by_default(self):
        env = {'RAILWAY_ENVIRONMENT_NAME': 'staging', 'RESEND_API_KEY': 'test-key', 'EMAIL_FROM': 'support@example.com'}
        with patch.dict(os.environ, env, clear=True), patch('qari_withdrawal_notification.request.urlopen') as send:
            send_withdrawal_notification('QARI TEST', 5000)
        send.assert_not_called()

    def test_provider_failure_does_not_raise(self):
        env = {'RAILWAY_ENVIRONMENT_NAME': 'production', 'RESEND_API_KEY': 'test-key', 'EMAIL_FROM': 'support@example.com'}
        with patch.dict(os.environ, env, clear=True), patch('qari_withdrawal_notification.request.urlopen', side_effect=OSError('offline')):
            send_withdrawal_notification('QARI TEST', 5000)


if __name__ == '__main__': unittest.main()
