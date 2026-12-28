"""Exercise administrator recovery against real ORM and reset-code handling."""
import ast
import os
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

os.environ['DATABASE_URL'] = 'postgresql://fake:fake@localhost/fake'
os.environ['SECRET_KEY'] = 'local-testing-key-at-least-thirty-two-characters'
os.environ['RAILWAY_ENVIRONMENT_NAME'] = 'staging'
os.environ['INVITATION_FRONTEND_URL'] = 'https://staging.example.com'

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel, EmailStr
from sqlalchemy import create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from datetime import datetime, timedelta
from database import User, UserRole, AuditLog, PendingEmailChange, get_db
from auth import get_password_hash, get_current_admin_user, create_access_token, verify_password
import auth_endpoints

@compiles(PG_UUID, 'sqlite')
def sqlite_uuid(_type, _compiler, **_kw): return 'CHAR(32)'

class AdminRecoveryIntegration(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        for table in (User.__table__, AuditLog.__table__, PendingEmailChange.__table__): table.create(self.engine)
        self.db = sessionmaker(bind=self.engine, expire_on_commit=False)()
        self.admin = User(email='admin@example.com', role='admin', is_active=True, is_approved=True, email_verified=True, hashed_password=get_password_hash('AdminTest1!'))
        self.student = User(email='student@example.com', role='student', is_active=True, is_approved=True, email_verified=True, hashed_password=get_password_hash('StudentTest1!'))
        self.db.add_all([self.admin, self.student]); self.db.commit()
        router = APIRouter(prefix='/api/platform')
        tree = ast.parse(Path(__file__).with_name('platform_endpoints.py').read_text(encoding='utf-8'))
        names = {'AdminPasswordRecoveryRequest', 'admin_request_password_reset', 'AdminEmailChangeRequest', 'admin_request_email_change'}
        nodes = [n for n in tree.body if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and n.name in names]
        from sqlalchemy import func
        scope = dict(BaseModel=BaseModel, EmailStr=EmailStr, UUID=UUID, User=User, UserRole=UserRole, AuditLog=AuditLog, PendingEmailChange=PendingEmailChange, func=func,
                     Session=Session, router=router, Depends=Depends, BackgroundTasks=BackgroundTasks,
                     get_current_admin_user=get_current_admin_user, get_db=get_db, verify_password=verify_password,
                     datetime=datetime, timedelta=timedelta, HTTPException=HTTPException)
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'platform_endpoints.py', 'exec'), scope)
        app = FastAPI(); app.dependency_overrides[get_db] = lambda: self.db
        app.include_router(router); app.include_router(auth_endpoints.router)
        self.client = TestClient(app)
        self.url = f'/api/platform/admin/users/{self.student.id}/request-password-reset'
        self.headers = {'Authorization': 'Bearer ' + create_access_token({'sub': str(self.admin.id)})}
        self.body = {'confirm_email': self.student.email, 'admin_password': 'AdminTest1!', 'identity_confirmed': True, 'reason': 'Identiti disahkan secara bersemuka'}

    def tearDown(self): self.db.close(); self.engine.dispose()

    def test_verified_mailbox_receives_reset_code_and_student_changes_password(self):
        with patch.object(auth_endpoints, '_generate_otp', return_value='123456'), patch.object(auth_endpoints, '_send_verification_email') as send:
            response = self.client.post(self.url, json=self.body, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            send.assert_called_once_with(self.student.email, '123456', 'password_reset')
        self.assertEqual(self.client.post(self.url, json=self.body, headers=self.headers).status_code, 429)
        result = self.client.post('/api/auth/reset-password', json={'email': self.student.email, 'otp_code': '123456', 'new_password': 'NewStudent2!', 'confirm_password': 'NewStudent2!'})
        self.assertEqual(result.status_code, 200, result.text)
        self.db.refresh(self.student); self.assertTrue(verify_password('NewStudent2!', self.student.hashed_password))
        self.assertEqual(self.client.post('/api/auth/reset-password', json={'email': self.student.email, 'otp_code': '123456', 'new_password': 'AnotherTest3!', 'confirm_password': 'AnotherTest3!'}).status_code, 400)
        self.assertEqual(self.db.query(AuditLog).filter_by(action='admin_request_password_reset').count(), 1)

    def test_unverified_email_and_bad_admin_password_do_not_issue_code(self):
        self.student.email_verified = False; self.db.commit()
        self.assertEqual(self.client.post(self.url, json=self.body, headers=self.headers).status_code, 409)
        self.assertEqual(self.client.post(self.url, json={**self.body, 'admin_password': 'wrong'}, headers=self.headers).status_code, 403)
        self.db.refresh(self.student); self.assertIsNone(self.student.password_reset_otp_hash)

    def test_verified_qari_can_receive_recovery_code(self):
        self.student.role = UserRole.QARI; self.db.commit()
        with patch.object(auth_endpoints, '_generate_otp', return_value='123456'), patch.object(auth_endpoints, '_send_verification_email') as send:
            self.assertEqual(self.client.post(self.url, json=self.body, headers=self.headers).status_code, 200)
            send.assert_called_once_with(self.student.email, '123456', 'password_reset')

    def test_other_users_and_unconfirmed_requests_are_rejected(self):
        self.assertEqual(self.client.post(self.url, json=self.body).status_code, 401)
        student_headers = {'Authorization': 'Bearer ' + create_access_token({'sub': str(self.student.id)})}
        self.assertEqual(self.client.post(self.url, json=self.body, headers=student_headers).status_code, 403)
        self.assertEqual(self.client.post(self.url, json={**self.body, 'identity_confirmed': False}, headers=self.headers).status_code, 400)
        self.assertEqual(self.client.post(self.url, json={**self.body, 'confirm_email': 'other@example.com'}, headers=self.headers).status_code, 400)
        self.db.refresh(self.student); self.assertIsNone(self.student.password_reset_otp_hash)

    def test_email_changes_only_after_new_mailbox_confirms(self):
        url = f'/api/platform/admin/users/{self.student.id}/request-email-change'
        payload = {**self.body, 'new_email': 'new@example.com'}
        old_token = create_access_token({'sub': str(self.student.id)})
        with patch.object(auth_endpoints, '_generate_otp', return_value='654321'), patch.object(auth_endpoints, '_send_verification_email') as send:
            response = self.client.post(url, json=payload, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            send.assert_called_once_with('new@example.com', '654321', 'email_change')
        self.db.refresh(self.student); self.assertEqual(self.student.email, 'student@example.com')
        self.assertEqual(self.client.post('/api/auth/confirm-email-change', json={'email':'new@example.com', 'otp_code':'111111'}).status_code, 400)
        response = self.client.post('/api/auth/confirm-email-change', json={'email':'new@example.com', 'otp_code':'654321'})
        self.assertEqual(response.status_code, 200, response.text)
        self.db.refresh(self.student); self.assertEqual(self.student.email, 'new@example.com')
        self.assertTrue(self.student.email_verified)
        self.assertEqual(self.student.auth_version, 1)
        self.assertEqual(self.client.post('/api/auth/confirm-email-change', json={'email':'new@example.com', 'otp_code':'654321'}).status_code, 400)
        self.assertEqual(self.client.get('/api/auth/me', headers={'Authorization':'Bearer '+old_token}).status_code, 401)
        login = self.client.post('/api/auth/login', json={'email':'new@example.com', 'password':'StudentTest1!'})
        self.assertEqual(login.status_code, 200, login.text)
        self.assertEqual(self.client.get('/api/auth/me', headers={'Authorization':'Bearer '+login.json()['access_token']}).status_code, 200)

    def test_invalid_staging_frontend_cannot_issue_email_change(self):
        url = f'/api/platform/admin/users/{self.student.id}/request-email-change'
        with patch.dict(os.environ, {'INVITATION_FRONTEND_URL': 'https://tarannum.ai'}):
            response = self.client.post(url, json={**self.body, 'new_email':'new@example.com'}, headers=self.headers)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.db.query(PendingEmailChange).count(), 0)

    def test_email_change_attempt_limit_and_expiry(self):
        url = f'/api/platform/admin/users/{self.student.id}/request-email-change'
        with patch.object(auth_endpoints, '_generate_otp', return_value='654321'), patch.object(auth_endpoints, '_send_verification_email'):
            self.assertEqual(self.client.post(url, json={**self.body, 'new_email':'new@example.com'}, headers=self.headers).status_code, 200)
        for _ in range(auth_endpoints.OTP_MAX_ATTEMPTS):
            self.assertEqual(self.client.post('/api/auth/confirm-email-change', json={'email':'new@example.com', 'otp_code':'111111'}).status_code, 400)
        self.assertEqual(self.client.post('/api/auth/confirm-email-change', json={'email':'new@example.com', 'otp_code':'654321'}).status_code, 400)
        pending = self.db.query(PendingEmailChange).one()
        pending.attempts = 0; pending.expires_at = datetime.utcnow() - timedelta(seconds=1); self.db.commit()
        self.assertEqual(self.client.post('/api/auth/confirm-email-change', json={'email':'new@example.com', 'otp_code':'654321'}).status_code, 400)
        self.db.refresh(self.student); self.assertEqual(self.student.email, 'student@example.com')

if __name__ == '__main__': unittest.main()
