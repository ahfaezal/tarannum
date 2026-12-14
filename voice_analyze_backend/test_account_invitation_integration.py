"""Exercise actual ORM and password recovery against an isolated in-memory database."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from contextlib import contextmanager
import json

os.environ['DATABASE_URL'] = 'postgresql://fake:fake@localhost/fake'
os.environ['SECRET_KEY'] = 'local-test-secret-long-enough-for-validation'

from sqlalchemy import create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import sessionmaker
from database import User, AccountInvitation
import auth_endpoints as auth


@compiles(PG_UUID, 'sqlite')
def sqlite_uuid(_type, _compiler, **_kw):
    return 'CHAR(32)'


class InvitationIntegration(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite:///:memory:')
        User.__table__.create(self.engine)
        AccountInvitation.__table__.create(self.engine)
        self.db=sessionmaker(bind=self.engine)()

    def tearDown(self): self.db.close(); self.engine.dispose()

    def test_invitation_activation_and_password_reset(self):
        payload=auth.InvitationRequest(email='participant@example.com',full_name='Peserta Ujian')
        with patch.object(auth,'_send_invitation_email') as sender:
            auth.create_invitation(payload,object(),self.db)
            token=sender.call_args.args[2]
        u=self.db.query(User).filter_by(email='participant@example.com').one()
        self.assertIsNone(u.hashed_password)
        self.assertFalse(u.email_verified)
        self.assertEqual(self.db.query(AccountInvitation).one().status,'sent')
        auth.activate_invitation(auth.InvitationActivation(email=u.email,token=token,new_password='LocalTest1!',confirm_password='LocalTest1!'),self.db)
        self.assertTrue(u.email_verified)
        self.assertTrue(auth.verify_password('LocalTest1!',u.hashed_password))
        self.assertEqual(self.db.query(AccountInvitation).one().status,'activated')
        tasks=SimpleNamespace(add_task=lambda *args: None)
        with patch.object(auth,'_generate_otp',return_value='123456'):
            auth.request_password_reset(auth.PasswordResetRequest(email=u.email),tasks,self.db)
        auth.reset_password(auth.PasswordResetConfirmRequest(email=u.email,otp_code='123456',new_password='NewPassword1!',confirm_password='NewPassword1!'),self.db)
        self.assertTrue(auth.verify_password('NewPassword1!',u.hashed_password))

    def test_invitation_email_uses_activation_link_without_exposing_it_in_request_path(self):
        captured=[]
        @contextmanager
        def fake_open(req, timeout):
            captured.append(req)
            yield SimpleNamespace(status=200)
        with patch.dict(os.environ, {'RESEND_API_KEY':'local-test-key','EMAIL_FROM':'test@example.com','RAILWAY_ENVIRONMENT_NAME':'staging','INVITATION_FRONTEND_URL':'https://staging.example.com'}), patch.object(auth.request,'urlopen',side_effect=fake_open):
            auth._send_invitation_email('participant@example.com','Peserta Ujian','secret-token')
        req=captured[0]
        body=json.loads(req.data)
        self.assertEqual(body['to'],['participant@example.com'])
        self.assertIn('/activate-account#email=',body['html'])
        self.assertIn('secret-token',body['html'])
        self.assertIn('https://staging.example.com/activate-account',body['html'])
        self.assertNotIn('secret-token',req.full_url)

    def test_staging_does_not_fall_back_to_production(self):
        with patch.dict(os.environ, {'RAILWAY_ENVIRONMENT_NAME':'staging','INVITATION_FRONTEND_URL':''}):
            with self.assertRaises(RuntimeError): auth._invitation_frontend_url()
        with patch.dict(os.environ, {'RAILWAY_ENVIRONMENT_NAME':'staging','INVITATION_FRONTEND_URL':'https://tarannum.ai'}):
            with self.assertRaises(RuntimeError): auth._invitation_frontend_url()


if __name__ == '__main__': unittest.main()
