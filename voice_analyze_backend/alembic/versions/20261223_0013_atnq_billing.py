"""Monthly fees and gateway receipts for ATNQ."""
from alembic import op

revision = "20261223_0013"
down_revision = "20261222_0012"
branch_labels = depends_on = None


def upgrade():
    from atnq_billing import Invoice, Receipt
    for model in (Invoice, Receipt):
        model.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    # Preserve payment history across application rollbacks.
    pass
