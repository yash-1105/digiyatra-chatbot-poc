"""Which source tiers supplied an answer's evidence (e.g. "1" or "1,2"). No text, no identifiers."""

import sqlalchemy as sa
from alembic import op

revision = "0008_evidence_tiers"
down_revision = "0007_youtube_retention"
branch_labels = None
depends_on = None


def upgrade():
    # Nullable: existing rows, refusals and older application versions simply leave it empty.
    with op.batch_alter_table("interaction_events") as b:
        b.add_column(sa.Column("evidence_tiers", sa.String(8)))


def downgrade():
    with op.batch_alter_table("interaction_events") as b:
        b.drop_column("evidence_tiers")
