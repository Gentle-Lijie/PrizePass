"""certificate_issued notification template for certificate-only winners.

- New certificate_issued template + routing rules for quota-0 winners.
- code_issued template gains a pointer to the certificates page.
- Pending code_issued jobs queued for quota-0 winners (created before the
  split existed) are re-rendered as certificate_issued so nobody ever
  receives the "可用额度为 0" wording.

Revision ID: 0018
Revises: 0017
"""

from alembic import op
import sqlalchemy as sa

from app.notifications import (
    DEFAULT_HTML_TEMPLATES,
    DEFAULT_TEMPLATES,
    certificate_issued_context,
    default_routing_rules,
    render_html_template,
    render_template,
)


revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None

CERTIFICATE_ISSUED_EVENT = "certificate_issued"
CODE_ISSUED_EVENT = "code_issued"


def upgrade() -> None:
    connection = op.get_bind()

    # 1. Insert the certificate_issued template and its default routing.
    connection.execute(
        sa.text(
            "INSERT IGNORE INTO notification_templates (event_type, text_template, html_template, updated_at) "
            "VALUES (:event_type, :text_template, :html_template, CURRENT_TIMESTAMP)"
        ),
        {
            "event_type": CERTIFICATE_ISSUED_EVENT,
            "text_template": DEFAULT_TEMPLATES[CERTIFICATE_ISSUED_EVENT],
            "html_template": DEFAULT_HTML_TEMPLATES[CERTIFICATE_ISSUED_EVENT],
        },
    )
    for event_type, channel, recipient in default_routing_rules():
        if event_type != CERTIFICATE_ISSUED_EVENT:
            continue
        connection.execute(
            sa.text(
                "INSERT IGNORE INTO notification_routing_rules "
                "(event_type, channel, recipient, updated_at) "
                "VALUES (:event_type, :channel, :recipient, CURRENT_TIMESTAMP)"
            ),
            {
                "event_type": event_type,
                "channel": channel.value,
                "recipient": recipient.value,
            },
        )

    # 2. Refresh code_issued templates so redeemable winners also learn that
    #    certificates live on the same platform.
    connection.execute(
        sa.text(
            "UPDATE notification_templates SET text_template = :text_template, html_template = :html_template, "
            "updated_at = CURRENT_TIMESTAMP WHERE event_type = :event_type"
        ),
        {
            "event_type": CODE_ISSUED_EVENT,
            "text_template": DEFAULT_TEMPLATES[CODE_ISSUED_EVENT],
            "html_template": DEFAULT_HTML_TEMPLATES[CODE_ISSUED_EVENT],
        },
    )

    # 3. Convert unsent code_issued jobs of quota-0 winners to the dedicated
    #    certificate variant with freshly rendered text/html.
    rows = connection.execute(
        sa.text(
            "SELECT j.id, j.channel, w.name AS winner_name, w.email, w.award_name, "
            "c.code, e.name AS event_name, e.redemption_deadline "
            "FROM notification_jobs j "
            "JOIN winners w ON w.id = j.winner_id "
            "JOIN redemption_codes c ON c.winner_id = w.id "
            "JOIN events e ON e.id = w.event_id "
            "WHERE j.event_type = :code_issued AND j.status = :pending AND w.quota = 0"
        ),
        {"code_issued": CODE_ISSUED_EVENT, "pending": "pending"},
    ).mappings().all()
    for row in rows:
        context = {
            "winner_name": row["winner_name"],
            "winner_email": row["email"],
            "event_name": row["event_name"],
            "award_name": row["award_name"] or "奖项",
            "code": row["code"],
            "certificates_url": _certificates_url(row["code"]),
        }
        connection.execute(
            sa.text(
                "UPDATE notification_jobs SET event_type = :event_type, "
                "text_rendered = :text_rendered, html_rendered = :html_rendered WHERE id = :job_id"
            ),
            {
                "job_id": row["id"],
                "event_type": CERTIFICATE_ISSUED_EVENT,
                "text_rendered": render_template(DEFAULT_TEMPLATES[CERTIFICATE_ISSUED_EVENT], context),
                "html_rendered": render_html_template(DEFAULT_HTML_TEMPLATES[CERTIFICATE_ISSUED_EVENT], context),
            },
        )


def _certificates_url(code: str) -> str:
    from urllib.parse import urlencode

    from app.config import get_settings

    base = get_settings().public_base_url.rstrip("/")
    return f"{base}/certificates?{urlencode({'code': code})}"


def downgrade() -> None:
    connection = op.get_bind()
    connection.execute(
        sa.text("DELETE FROM notification_routing_rules WHERE event_type = :event_type"),
        {"event_type": CERTIFICATE_ISSUED_EVENT},
    )
    connection.execute(
        sa.text("DELETE FROM notification_templates WHERE event_type = :event_type"),
        {"event_type": CERTIFICATE_ISSUED_EVENT},
    )
    # Converted jobs are not restored; the code_issued template refresh is
    # content-only and safe to leave in place.
