"""Exercise the shipped endpoint with synthetic users; no production data."""
import ast
import base64
import hashlib
import logging
import sys
import types
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4, UUID

import bcrypt
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel


def extract(path, names):
    tree = ast.parse(Path(__file__).with_name(path).read_text(encoding='utf-8'))
    return [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in names]


crypto = {'bcrypt': bcrypt, 'hashlib': hashlib, 'base64': base64, 'BCRYPT_MAX_PASSWORD_LENGTH': 72}
exec(compile(ast.Module(body=extract('auth.py', {'_prepare_password_for_bcrypt', 'verify_password', 'get_password_hash'}), type_ignores=[]), 'auth.py', 'exec'), crypto)
auth = types.ModuleType('auth')
auth.get_password_hash = crypto['get_password_hash']
auth.verify_password = crypto['verify_password']
auth_endpoints = types.ModuleType('auth_endpoints')
env = {'HTTPException': HTTPException}
exec(compile(ast.Module(body=extract('auth_endpoints.py', {'_validate_new_password'}), type_ignores=[]), 'auth_endpoints.py', 'exec'), env)
auth_endpoints._validate_new_password = env['_validate_new_password']


class Column:
    def __eq__(self, value): return value

class User:
    id = Column()

class AccountInvitation:
    user_id = Column()

class AuditLog:
    def __init__(self, **kwargs): self.__dict__.update(kwargs)

class Query:
    def __init__(self, record): self.record = record
    def filter(self, *_): return self
    def with_for_update(self): return self
    def first(self): return self.record

class DB:
    def __init__(self, target, invitation): self.target, self.invitation, self.added, self.committed = target, invitation, [], False
    def query(self, model): return Query(self.target if model is User else self.invitation)
    def add(self, obj): self.added.append(obj)
    def commit(self): self.committed = True


class ManualActivationTests(unittest.TestCase):
    def setUp(self):
        self.user = SimpleNamespace(id=uuid4(), email='student@example.com', role='student', is_active=True,
            is_approved=True, hashed_password=None, email_verified=False, admin_provisioned=False,
            password_reset_otp_hash='invite:old', password_reset_expires_at=datetime.utcnow(),
            password_reset_consumed_at=None, password_reset_attempt_count=0)
        self.invitation = SimpleNamespace(status='sent', updated_at=None)
        self.db = DB(self.user, self.invitation)
        self.admin = SimpleNamespace(id=uuid4(), hashed_password=auth.get_password_hash('AdminTest1!'))
        self.payload = dict(confirm_email='student@example.com', admin_password='AdminTest1!',
            new_password='StudentTest1!', confirm_password='StudentTest1!', identity_confirmed=True,
            reason='Identiti disahkan melalui panggilan')
        self.router = APIRouter(prefix='/api/platform')
        db = self.db
        admin = self.admin
        def get_db(): return db
        def get_admin(x_test_admin: str = Header(default='')):
            if x_test_admin != 'yes': raise HTTPException(status_code=403)
            return admin
        scope = dict(BaseModel=BaseModel, UUID=UUID, User=User, AccountInvitation=AccountInvitation,
            AuditLog=AuditLog, Session=object, UserRole=SimpleNamespace(STUDENT='student'),
            router=self.router, Depends=Depends, get_current_admin_user=get_admin, get_db=get_db,
            verify_password=auth.verify_password, datetime=datetime, HTTPException=HTTPException)
        with patch.dict(sys.modules, {'auth': auth, 'auth_endpoints': auth_endpoints}):
            exec(compile(ast.Module(body=extract('platform_endpoints.py', {'ManualStudentActivationRequest', 'manually_activate_invited_student'}), type_ignores=[]), 'platform_endpoints.py', 'exec'), scope)
        app=FastAPI(); app.include_router(self.router); self.client=TestClient(app)

    def send(self, payload=None, admin=True):
        with patch.dict(sys.modules, {'auth': auth, 'auth_endpoints': auth_endpoints}):
            return self.client.post(f'/api/platform/admin/users/{self.user.id}/manual-activation',
                json=payload or self.payload, headers={'x-test-admin': 'yes' if admin else 'no'})

    def test_pending_invitee_activates_without_falsifying_email_and_old_link_is_invalidated(self):
        response=self.send(); self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(self.db.committed); self.assertTrue(auth.verify_password('StudentTest1!', self.user.hashed_password))
        self.assertTrue(self.user.admin_provisioned); self.assertFalse(self.user.email_verified)
        self.assertIsNone(self.user.password_reset_otp_hash); self.assertIsNone(self.user.password_reset_expires_at)
        self.assertEqual(self.invitation.status, 'admin_provisioned')
        self.assertEqual(self.db.added[0].action, 'admin_manual_student_activation')
        self.assertNotIn('StudentTest1!', str(self.db.added[0].__dict__))

    def test_denies_non_admin_wrong_admin_or_unconfirmed_identity(self):
        self.assertEqual(self.send(admin=False).status_code, 403)
        self.assertEqual(self.send({**self.payload, 'admin_password':'wrong'}).status_code, 403)
        self.assertEqual(self.send({**self.payload, 'identity_confirmed':False}).status_code, 400)
        self.assertFalse(self.db.committed); self.assertIsNone(self.user.hashed_password)

    def test_refuses_existing_password_verified_email_or_wrong_role(self):
        for field,value in [('hashed_password','existing'),('email_verified',True),('admin_provisioned',True),('role','admin'),('is_active',False),('is_approved',False)]:
            with self.subTest(field=field):
                old=getattr(self.user,field); setattr(self.user,field,value)
                self.assertEqual(self.send().status_code,409); self.assertFalse(self.db.committed)
                setattr(self.user,field,old)

    def test_refuses_wrong_email_weak_password_or_missing_invitation(self):
        self.assertEqual(self.send({**self.payload,'confirm_email':'wrong@example.com'}).status_code,400)
        self.assertEqual(self.send({**self.payload,'new_password':'weak','confirm_password':'weak'}).status_code,400)
        self.db.invitation=None
        self.assertEqual(self.send().status_code,409); self.assertFalse(self.db.committed)


if __name__ == '__main__': unittest.main()
