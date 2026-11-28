"""Winner certificate PDFs.

New winner_certificates table: admins upload one or more certificate PDFs per
winner; winners download their own certificates with their redemption code.

Revision ID: 0017
Revises: 0016
"""

from alembic import op

from app.models import WinnerCertificate


revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    WinnerCertificate.__table__.create(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    WinnerCertificate.__table__.drop(bind=op.get_bind(), checkfirst=True)
