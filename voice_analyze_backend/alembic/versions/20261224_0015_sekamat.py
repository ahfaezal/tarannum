"""Registration for the Sekamat class with manual bank reconciliation."""
from alembic import op

revision = "20261224_0015"
down_revision = "20261223_0014"
branch_labels = depends_on = None


def upgrade():
    op.execute("""INSERT INTO promotion_campaigns
        (id,slug,title,starts_at,capacity,price_cents,status,created_at,updated_at)
        VALUES ('8a4ce353-b3dd-46c9-9214-2a292224a769','kelas-sekamat',
        'Kelas Tarannum Surah al-Fatihah & ad-Dhuha','2027-01-10 00:00:00',
        2147483647,3000,'published',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
        ON CONFLICT (slug) DO NOTHING""")


def downgrade():
    op.execute("UPDATE promotion_campaigns SET status='closed' WHERE slug='kelas-sekamat'")
