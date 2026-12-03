"""Record actual scraper engines for completed scrape observations."""

import sqlalchemy as sa
from alembic import op

revision = "20261203_07"
down_revision = "20261202_06"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scraping_runs", sa.Column("http_pages", sa.Integer(), nullable=True))
    op.add_column("scraping_runs", sa.Column("browser_pages", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("scraping_runs", "browser_pages")
    op.drop_column("scraping_runs", "http_pages")
