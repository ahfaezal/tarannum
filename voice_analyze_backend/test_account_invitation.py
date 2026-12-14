"""Invitation security and legacy recovery regression tests, without sending email."""
import ast
import hashlib
import hmac
import logging
import secrets
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import HTTPException


def invitation_functions():
    tree = ast.parse(Path(__file__).with_name('auth_endpoints.py').read_text(encoding='utf-8'))
    names = {'_invitation_hash', 'create_invitation', 'activate_invitation'}
    selected = []
    for fn in tree.body:
        if isinstance(fn, ast.FunctionDef) and fn.name in names:
            fn.decorator_list = []
            fn.args.defaults = []
            for arg in fn.args.args: arg.annotation = None
            fn.returns = None
            selected.append(fn)
    class FakeUser:
        email = 'email'
        def __init__(self, **kw): self.id='user-id'; self.__dict__.update(kw)
    class FakeInvitation:
        user_id = 'user_id'
        status = 'status'
        def __init__(self, **kw): self.__dict__.update(kw)
    env = dict(datetime=datetime, timedelta=timedelta, hashlib=hashlib, hmac=hmac,
               secrets=secrets, SECRET_KEY='test-secret', HTTPException=HTTPException,
               User=FakeUser, AccountInvitation=FakeInvitation, UserRole=SimpleNamespace(STUDENT='student'),
               func=SimpleNamespace(lower=lambda _value: 'email'),
               _normalize_email=lambda x: x.strip().lower(),
               _normalize_full_name=lambda x: ' '.join(x.split()).upper() or None,
               _validate_new_password=lambda x: None if len(x) >= 8 else (_ for _ in ()).throw(HTTPException(400)),
               get_password_hash=lambda x: 'hashed:'+x,
               logger=logging.getLogger(__name__), _send_invitation_email=Mock())
    exec(compile(ast.Module(body=selected, type_ignores=[]), '<invitations>', 'exec'), env)
    return env


class DB:
    def __init__(self, user=None): self.user=user; self.invitation=None; self.commits=0; self.model=None
    def query(self, model): self.model=model.__name__; return self
    def filter(self, *_conditions): return self
    def with_for_update(self): return self
    def first(self): return self.invitation if self.model == 'FakeInvitation' else self.user
    def add(self, obj):
        if obj.__class__.__name__ == 'FakeInvitation': self.invitation=obj
        else: self.user=obj
    def flush(self): pass
    def update(self, values, synchronize_session=False): self.invitation.status=next(iter(values.values()))
    def commit(self): self.commits += 1


class InvitationTests(unittest.TestCase):
    def setUp(self): self.env=invitation_functions(); self.db=DB()
    def test_invite_activate_and_replay(self):
        self.env['create_invitation'](SimpleNamespace(email='test@example.com',full_name='Test User'), object(), self.db)
        user=self.db.user
        self.assertIsNone(user.hashed_password)
        self.assertFalse(user.email_verified)
        token=self.env['_send_invitation_email'].call_args.args[2]
        payload=SimpleNamespace(email='test@example.com',token=token,new_password='Password1!',confirm_password='Password1!')
        self.env['activate_invitation'](payload,self.db)
        self.assertTrue(user.email_verified)
        self.assertEqual(self.db.invitation.status, 'activated')
        self.assertEqual(user.hashed_password,'hashed:Password1!')
        with self.assertRaises(HTTPException): self.env['activate_invitation'](payload,self.db)
    def test_existing_account_is_not_modified(self):
        user=SimpleNamespace(hashed_password='existing',email_verified=True)
        db=DB(user)
        with self.assertRaises(HTTPException) as ctx:
            self.env['create_invitation'](SimpleNamespace(email='x@example.com',full_name='Example'),object(),db)
        self.assertEqual(ctx.exception.status_code,409)
        self.assertEqual(user.hashed_password,'existing')
        self.assertEqual(db.commits,0)
    def test_expired_and_invalid_token_are_rejected(self):
        self.env['create_invitation'](SimpleNamespace(email='test@example.com',full_name='Test User'),object(),self.db)
        token=self.env['_send_invitation_email'].call_args.args[2]
        payload=SimpleNamespace(email='test@example.com',token='wrong',new_password='Password1!',confirm_password='Password1!')
        with self.assertRaises(HTTPException): self.env['activate_invitation'](payload,self.db)
        payload.token=token
        self.db.user.password_reset_expires_at=datetime.utcnow()-timedelta(seconds=1)
        with self.assertRaises(HTTPException): self.env['activate_invitation'](payload,self.db)
    def test_delivery_failure_can_be_retried(self):
        self.env['_send_invitation_email'].side_effect=RuntimeError('offline')
        with self.assertRaises(HTTPException) as ctx:
            self.env['create_invitation'](SimpleNamespace(email='test@example.com',full_name='Test User'),object(),self.db)
        self.assertEqual(ctx.exception.status_code,502)
        self.assertEqual(self.db.invitation.status,'failed')
        self.assertTrue(self.db.user.password_reset_otp_hash.startswith('invite:'))
        self.env['_send_invitation_email'].side_effect=None
        self.env['create_invitation'](SimpleNamespace(email='test@example.com',full_name='Test User'),object(),self.db)


if __name__ == '__main__': unittest.main()
