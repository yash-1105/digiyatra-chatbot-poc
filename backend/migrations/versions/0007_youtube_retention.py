"""Last confirmed refresh of YouTube API-derived records (30-day retention rule)."""

import sqlalchemy as sa
from alembic import op

revision = "0007_youtube_retention"
down_revision = "0006_social_media_sources"
branch_labels = None
depends_on = None


def upgrade():
    # NULL means "not refreshed since it was first fetched": extracted_at is then used.
    with op.batch_alter_table("official_record") as b:
        b.add_column(sa.Column("refreshed_at", sa.DateTime()))


def downgrade():
    with op.batch_alter_table("official_record") as b:
        b.drop_column("refreshed_at")
