"""Hold proposed email changes until the recipient proves mailbox access."""
from alembic import op

revision = '20261228_0016'
down_revision = '20261224_0015'
branch_labels = depends_on = None

def upgrade():
    op.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS auth_version INTEGER NOT NULL DEFAULT 0')
    op.execute('''CREATE TABLE IF NOT EXISTS pending_email_changes (
        id UUID PRIMARY KEY, user_id UUID NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
        requested_by UUID REFERENCES users(id) ON DELETE SET NULL,
        old_email VARCHAR NOT NULL, new_email VARCHAR NOT NULL UNIQUE,
        otp_hash VARCHAR NOT NULL, expires_at TIMESTAMP NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0, created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
    )''')

def downgrade():
    pass
