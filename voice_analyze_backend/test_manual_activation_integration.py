"""Real ORM, hashing and login with a disposable in-memory database."""
import ast
import os
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID
from unittest.mock import patch

os.environ['DATABASE_URL'] = 'postgresql://fake:fake@localhost/fake'
os.environ['SECRET_KEY'] = 'local-testing-key-at-least-thirty-two-characters'
os.environ['RAILWAY_ENVIRONMENT_NAME'] = 'staging'

from fastapi import APIRouter, BackgroundTasks, Depends, FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import create_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from database import User, UserRole, AccountInvitation, AuditLog, get_db as real_get_db
from auth import get_password_hash, verify_password, get_current_admin_user, create_access_token
import auth_endpoints

@compiles(PG_UUID, 'sqlite')
def sqlite_uuid(_type, _compiler, **_kw): return 'CHAR(32)'

class ManualActivationIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread':False}, poolclass=StaticPool)
        for table in (User.__table__, AccountInvitation.__table__, AuditLog.__table__): table.create(self.engine)
        self.db = sessionmaker(bind=self.engine, expire_on_commit=False)()
        self.admin=User(email='admin@example.com', full_name='Admin', role='admin', account_type='admin',
            is_active=True, is_approved=True, email_verified=True, admin_provisioned=False,
            hashed_password=get_password_hash('AdminTest1!'))
        self.student=User(email='participant@example.com', full_name='Peserta', role='student', account_type='student',
            is_active=True, is_approved=True, email_verified=False, admin_provisioned=False,
            hashed_password=None, password_reset_otp_hash='invite:old',
            password_reset_expires_at=datetime.utcnow()+timedelta(hours=1))
        self.db.add_all([self.admin,self.student]); self.db.flush()
        self.db.add(AccountInvitation(user_id=self.student.id,status='sent')); self.db.commit()
        db=self.db
        self.admin_token=create_access_token({'sub':str(self.admin.id)})
        self.student_token=create_access_token({'sub':str(self.student.id)})
        router=APIRouter(prefix='/api/platform')
        tree=ast.parse(Path(__file__).with_name('platform_endpoints.py').read_text(encoding='utf-8'))
        nodes=[n for n in tree.body if isinstance(n,(ast.ClassDef,ast.FunctionDef)) and n.name in
            {'ManualStudentActivationRequest','manually_activate_invited_student'}]
        scope=dict(BaseModel=BaseModel, UUID=UUID, User=User, UserRole=UserRole, AccountInvitation=AccountInvitation,
            AuditLog=AuditLog, Session=Session, router=router, Depends=Depends, get_current_admin_user=get_current_admin_user,
            get_db=real_get_db, verify_password=verify_password, datetime=datetime, HTTPException=HTTPException)
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'platform_endpoints.py','exec'),scope)
        app=FastAPI(); app.dependency_overrides[real_get_db]=lambda: db
        app.include_router(router); app.include_router(auth_endpoints.router); self.client=TestClient(app)

    def tearDown(self): self.db.close(); self.engine.dispose()

    def test_real_transaction_activation_and_student_login(self):
        body={'confirm_email':'participant@example.com','admin_password':'AdminTest1!',
              'new_password':'StudentTest1!','confirm_password':'StudentTest1!',
              'identity_confirmed':True,'reason':'Identiti disahkan secara bersemuka'}
        url=f'/api/platform/admin/users/{self.student.id}/manual-activation'
        self.assertEqual(self.client.post(url,json=body).status_code,401)
        self.assertEqual(self.client.post(url,json=body,headers={'Authorization':f'Bearer {self.student_token}'}).status_code,403)
        response=self.client.post(url,json=body,headers={'Authorization':f'Bearer {self.admin_token}'})
        self.assertEqual(response.status_code,200,response.text)
        self.db.expire_all(); user=self.db.query(User).filter_by(email='participant@example.com').one()
        self.assertTrue(verify_password('StudentTest1!',user.hashed_password))
        self.assertTrue(user.admin_provisioned); self.assertFalse(user.email_verified)
        self.assertIsNone(user.password_reset_otp_hash)
        self.assertEqual(self.db.query(AccountInvitation).filter_by(user_id=user.id).one().status,'admin_provisioned')
        audit=self.db.query(AuditLog).filter_by(entity_id=str(user.id)).one()
        self.assertEqual(audit.action,'admin_manual_student_activation')
        self.assertNotIn('StudentTest1!',str(audit.new_values))
        tasks=BackgroundTasks()
        auth_endpoints.request_password_reset(auth_endpoints.PasswordResetRequest(email=user.email),tasks,self.db)
        self.assertEqual(tasks.tasks,[])
        result=auth_endpoints.login(auth_endpoints.UserLogin(email=user.email,password='StudentTest1!'),self.db)
        self.assertEqual(result['user_id'],str(user.id))
        self.assertEqual(self.client.post(url,json=body,headers={'Authorization':f'Bearer {self.admin_token}'}).status_code,409)
        with self.assertRaises(HTTPException):
            auth_endpoints.activate_invitation(auth_endpoints.InvitationActivation(email=user.email,token='old',
                new_password='AnotherTest1!',confirm_password='AnotherTest1!'),self.db)
        otp_url='/api/auth/resend-otp'
        verify_url='/api/auth/verify-email'
        email_body={'email':user.email}
        self.assertEqual(self.client.post(otp_url,json=email_body).status_code,403)
        self.assertEqual(self.client.post(otp_url,json=email_body,headers={'Authorization':f'Bearer {self.admin_token}'}).status_code,403)
        with patch.object(auth_endpoints,'_generate_otp',return_value='123456'), patch.object(auth_endpoints,'_send_verification_email') as send:
            self.assertEqual(self.client.post(otp_url,json=email_body,headers={'Authorization':f'Bearer {self.student_token}'}).status_code,200)
            send.assert_called_once()
        verify_body={'email':user.email,'otp_code':'123456'}
        self.assertEqual(self.client.post(verify_url,json=verify_body).status_code,403)
        response=self.client.post(verify_url,json=verify_body,headers={'Authorization':f'Bearer {self.student_token}'})
        self.assertEqual(response.status_code,200,response.text)
        self.db.refresh(user); self.assertTrue(user.email_verified)

if __name__=='__main__': unittest.main()
