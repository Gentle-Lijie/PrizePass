"""certificate_issued wording polish.

Drop the "(本次无需兑换奖品，此码仅用于下载证书)" parenthetical from the
template and re-render any not-yet-sent certificate_issued jobs so the
worker delivers the shorter wording.

Revision ID: 0019
Revises: 0018
"""

from alembic import op
import sqlalchemy as sa

from app.notifications import (
    DEFAULT_HTML_TEMPLATES,
    DEFAULT_TEMPLATES,
    render_html_template,
    render_template,
)


revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

CERTIFICATE_ISSUED_EVENT = "certificate_issued"


def _context(row) -> dict[str, str]:
    from urllib.parse import urlencode

    from app.config import get_settings

    base = get_settings().public_base_url.rstrip("/")
    return {
        "winner_name": row["winner_name"],
        "winner_email": row["email"],
        "event_name": row["event_name"],
        "award_name": row["award_name"] or "奖项",
        "code": row["code"],
        "certificates_url": f"{base}/certificates?{urlencode({'code': row['code']})}",
    }


def upgrade() -> None:
    connection = op.get_bind()
    connection.execute(
        sa.text(
            "UPDATE notification_templates SET text_template = :text_template, html_template = :html_template, "
            "updated_at = CURRENT_TIMESTAMP WHERE event_type = :event_type"
        ),
        {
            "event_type": CERTIFICATE_ISSUED_EVENT,
            "text_template": DEFAULT_TEMPLATES[CERTIFICATE_ISSUED_EVENT],
            "html_template": DEFAULT_HTML_TEMPLATES[CERTIFICATE_ISSUED_EVENT],
        },
    )
    rows = connection.execute(
        sa.text(
            "SELECT j.id, w.name AS winner_name, w.email, w.award_name, "
            "c.code, e.name AS event_name "
            "FROM notification_jobs j "
            "JOIN winners w ON w.id = j.winner_id "
            "JOIN redemption_codes c ON c.winner_id = w.id "
            "JOIN events e ON e.id = w.event_id "
            "WHERE j.event_type = :event_type AND j.status IN ('pending', 'retrying', 'sending')"
        ),
        {"event_type": CERTIFICATE_ISSUED_EVENT},
    ).mappings().all()
    for row in rows:
        context = _context(row)
        connection.execute(
            sa.text(
                "UPDATE notification_jobs SET text_rendered = :text_rendered, html_rendered = :html_rendered "
                "WHERE id = :job_id"
            ),
            {
                "job_id": row["id"],
                "text_rendered": render_template(DEFAULT_TEMPLATES[CERTIFICATE_ISSUED_EVENT], context),
                "html_rendered": render_html_template(DEFAULT_HTML_TEMPLATES[CERTIFICATE_ISSUED_EVENT], context),
            },
        )


def downgrade() -> None:
    pass
