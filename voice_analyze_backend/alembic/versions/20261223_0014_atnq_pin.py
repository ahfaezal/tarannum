"""Start ATNQ without a PIN. Preserve the existing PIN for later use."""
from alembic import op

revision = "20261223_0014"
down_revision = "20261223_0013"
branch_labels = depends_on = None


def upgrade():
    op.execute("""ALTER TABLE institution_registration
                  ADD COLUMN IF NOT EXISTS pin_required BOOLEAN NOT NULL DEFAULT TRUE""")
    op.execute("UPDATE institution_registration SET pin_required = FALSE WHERE code = 'atnq'")


def downgrade():
    op.execute("ALTER TABLE institution_registration DROP COLUMN IF EXISTS pin_required")
