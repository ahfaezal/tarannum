"""Create institutional enrolment tables without touching existing accounts."""
from alembic import op

revision = "20261222_0012"
down_revision = "20261123_0011"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""CREATE TABLE IF NOT EXISTS institution_registration (
        code VARCHAR(40) PRIMARY KEY, pin_hash VARCHAR NOT NULL,
        opened BOOLEAN NOT NULL DEFAULT FALSE)""")
    op.execute("""CREATE TABLE IF NOT EXISTS institution_memberships (
        code VARCHAR(40) REFERENCES institution_registration(code),
        user_id UUID REFERENCES users(id) ON DELETE CASCADE,
        student_id VARCHAR(40) NOT NULL, program VARCHAR(80) NOT NULL,
        classroom VARCHAR(60) NOT NULL, joined_at TIMESTAMP NOT NULL,
        PRIMARY KEY(code,user_id), UNIQUE(code,student_id))""")
    op.execute("""CREATE TABLE IF NOT EXISTS institution_pin_attempts (
        code VARCHAR(40) REFERENCES institution_registration(code),
        user_id UUID REFERENCES users(id) ON DELETE CASCADE,
        failures INTEGER NOT NULL, until TIMESTAMP NOT NULL,
        PRIMARY KEY(code,user_id))""")


def downgrade():
    # Retain enrolments when rolling back the application.
    pass
