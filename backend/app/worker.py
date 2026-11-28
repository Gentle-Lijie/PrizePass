import base64
import logging
import smtplib
import time
from datetime import timedelta
from email.message import EmailMessage

import httpx
from sqlalchemy import or_, select, update

from .config import get_settings
from .database import SessionLocal
from .models import NotificationChannel, NotificationJob, NotificationStatus, RedemptionCode
from .notifications import CLAIM_QR_CID, claim_qr_html_block, claim_qr_png, utc_now
from .timeutils import utc_iso


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("prizepass.worker")
SUBJECTS = {
    "code_issued": "[PrizePass] 兑换码通知",
    "certificate_issued": "[PrizePass] 获奖证书通知",
    "redemption_submitted": "[PrizePass] 兑换已提交",
    "redemption_ready": "[PrizePass] 奖品待领取",
    "redemption_picked_up": "[PrizePass] 兑换已领取",
    "redemption_cancelled": "[PrizePass] 兑换已取消",
    "wish_submitted": "[PrizePass] 新的自定义奖品申请",
    "wish_accepted": "[PrizePass] 自定义奖品申请已采纳",
    "wish_rejected": "[PrizePass] 自定义奖品申请被驳回",
}
EMAIL_POSTER_PRESETS = {
    "none": {},
    "smtogo": {"from": "from", "to": "to", "subject": "subject", "bodyHtml": "html"},
    "generic": {
        "from": "from",
        "to": "to",
        "subject": "subject",
        "bodyHtml": "html",
        "bodyText": "text",
    },
    "custom_example": {"to": "email", "subject": "subject", "body": "content"},
}


def claim_qr_bytes_for_job(job: NotificationJob) -> bytes | None:
    """QR pointing at the winner's redemption URL, for code_issued emails."""
    if job.event_type != "code_issued" or job.winner_id is None:
        return None
    with SessionLocal() as db:
        code = db.scalar(
            select(RedemptionCode.code).where(RedemptionCode.winner_id == job.winner_id)
        )
    if not code:
        return None
    base = get_settings().public_base_url.rstrip("/")
    return claim_qr_png(f"{base}/redeem?code={code}")


def append_claim_qr(html: str, src: str) -> str:
    """Put the QR at the bottom of the card's content cell (html_document).

    The card is the second-to-last table; inserting right before its content
    cell's </td> keeps the QR inside the centered white card. Custom templates
    without that skeleton fall back to just before </body>.
    """
    block = claim_qr_html_block(src)
    outer_close = html.rfind("</table>")
    inner_close = html.rfind("</table>", 0, outer_close) if outer_close != -1 else -1
    cell_close = html.rfind("</td>", 0, inner_close) if inner_close != -1 else -1
    if cell_close != -1:
        return html[:cell_close] + block + html[cell_close:]
    if "</body>" in html:
        return html.replace("</body>", f"{block}</body>", 1)
    return html + block


def send_email(job: NotificationJob) -> None:
    settings = get_settings()
    if not settings.smtp_host or not settings.smtp_from_email:
        raise RuntimeError("SMTP 未完整配置")
    message = EmailMessage()
    message["Subject"] = SUBJECTS[job.event_type]
    message["From"] = (
        f"{settings.smtp_from_name} <{settings.smtp_from_email}>"
        if settings.smtp_from_name
        else settings.smtp_from_email
    )
    message["To"] = job.destination
    message.set_content(job.text_rendered)
    if job.html_rendered:
        html = job.html_rendered
        qr_png = claim_qr_bytes_for_job(job)
        if qr_png is not None and f"cid:{CLAIM_QR_CID}" not in html:
            html = append_claim_qr(html, f"cid:{CLAIM_QR_CID}")
        message.add_alternative(html, subtype="html")
        if qr_png is not None:
            message.get_payload()[1].add_related(qr_png, "image", "png", cid=CLAIM_QR_CID)
    # 465 端口是隐式 TLS（SMTPS），必须用 SMTP_SSL 直连建隧道；
    # 明文 SMTP 连 465 会与服务器互相等待，最终超时断开。
    smtp_cls = smtplib.SMTP_SSL if settings.smtp_security == "ssl" else smtplib.SMTP
    with smtp_cls(settings.smtp_host, settings.smtp_port, timeout=20) as smtp:
        if settings.smtp_security == "starttls":
            smtp.starttls()
        if settings.smtp_username:
            smtp.login(settings.smtp_username, settings.smtp_password)
        smtp.send_message(message)


def send_webhook(job: NotificationJob) -> None:
    if not job.destination:
        raise RuntimeError("WEBHOOK_URL 未配置")
    response = httpx.post(
        job.destination,
        json={
            "event_type": job.event_type,
            "text": job.text_rendered,
            "html": job.html_rendered,
            "occurred_at": utc_iso(job.created_at),
        },
        timeout=20,
    )
    response.raise_for_status()


def build_email_poster_payload(job: NotificationJob) -> dict[str, object]:
    """Build the same logical payload as email-poster's field-map presets."""
    settings = get_settings()
    if settings.email_poster_preset not in EMAIL_POSTER_PRESETS:
        raise RuntimeError(f"不支持的 EMAIL_POSTER_PRESET: {settings.email_poster_preset}")
    fields = {
        **EMAIL_POSTER_PRESETS[settings.email_poster_preset],
        **settings.email_poster_fields,
    }
    payload: dict[str, object] = dict(settings.email_poster_extra)
    if fields.get("from") and settings.email_poster_from_address:
        payload[fields["from"]] = settings.email_poster_from_address
    if not fields.get("to") or not fields.get("subject"):
        raise RuntimeError("email-poster 字段映射必须包含 to 和 subject")
    payload[fields["to"]] = job.destination
    payload[fields["subject"]] = SUBJECTS[job.event_type]

    body_type = "html" if job.html_rendered else "text"
    body = job.html_rendered or job.text_rendered
    if body_type == "html":
        # email-poster only carries an HTML string, so the claim QR must be
        # inlined as a data URI (no related-attachment mechanism here).
        qr_png = claim_qr_bytes_for_job(job)
        if qr_png is not None and 'alt="领奖二维码"' not in body:
            src = "data:image/png;base64," + base64.b64encode(qr_png).decode()
            body = append_claim_qr(body, src)
    if fields.get("body"):
        payload[fields["body"]] = body
    else:
        body_field = fields.get("bodyHtml" if body_type == "html" else "bodyText")
        if not body_field:
            raise RuntimeError(f"email-poster 字段映射缺少 {body_type} 正文字段")
        payload[body_field] = body
    if fields.get("type"):
        payload[fields["type"]] = body_type
    return payload


def send_email_poster(job: NotificationJob) -> None:
    settings = get_settings()
    if not settings.email_poster_post_url:
        raise RuntimeError("EMAIL_POSTER_POST_URL 未配置")
    headers = {**settings.email_poster_headers, "Content-Type": "application/json"}
    response = httpx.post(
        settings.email_poster_post_url,
        json=build_email_poster_payload(job),
        headers=headers,
        timeout=20,
    )
    response.raise_for_status()


def recover_stale_jobs() -> int:
    cutoff = utc_now() - timedelta(minutes=10)
    with SessionLocal.begin() as db:
        result = db.execute(
            update(NotificationJob)
            .where(
                NotificationJob.status == NotificationStatus.SENDING,
                NotificationJob.updated_at < cutoff,
            )
            .values(status=NotificationStatus.PENDING, next_attempt_at=None, updated_at=utc_now())
        )
        return result.rowcount


def claim_jobs(limit: int = 10) -> list[int]:
    now = utc_now()
    with SessionLocal.begin() as db:
        jobs = list(
            db.scalars(
                select(NotificationJob)
                .where(
                    NotificationJob.status.in_(
                        [NotificationStatus.PENDING, NotificationStatus.RETRYING]
                    ),
                    or_(
                        NotificationJob.next_attempt_at.is_(None),
                        NotificationJob.next_attempt_at <= now,
                    ),
                )
                .order_by(NotificationJob.created_at, NotificationJob.id)
                .limit(limit)
                .with_for_update(skip_locked=True)
            ).all()
        )
        for job in jobs:
            job.status = NotificationStatus.SENDING
            job.updated_at = now
        return [job.id for job in jobs]


def process_job(job_id: int) -> None:
    with SessionLocal() as db:
        job = db.get(NotificationJob, job_id)
        if job is None or job.status is not NotificationStatus.SENDING:
            return
        try:
            if job.channel is NotificationChannel.EMAIL:
                send_email(job)
            elif job.channel is NotificationChannel.WEBHOOK:
                send_webhook(job)
            else:
                send_email_poster(job)
        except Exception as exc:
            job.attempt_count += 1
            job.last_error = f"{type(exc).__name__}: {str(exc)[:500]}"
            if job.attempt_count == 1:
                job.status = NotificationStatus.RETRYING
                job.next_attempt_at = utc_now() + timedelta(minutes=1)
            elif job.attempt_count == 2:
                job.status = NotificationStatus.RETRYING
                job.next_attempt_at = utc_now() + timedelta(minutes=5)
            else:
                job.status = NotificationStatus.FAILED
                job.next_attempt_at = None
            logger.warning("Notification job %s failed on attempt %s", job.id, job.attempt_count)
        else:
            job.attempt_count += 1
            job.status = NotificationStatus.SENT
            job.sent_at = utc_now()
            job.next_attempt_at = None
            job.last_error = None
        job.updated_at = utc_now()
        db.commit()


def run_once() -> int:
    job_ids = claim_jobs()
    for job_id in job_ids:
        process_job(job_id)
    return len(job_ids)


def run() -> None:
    settings = get_settings()
    recovered = recover_stale_jobs()
    logger.info("PrizePass notification worker started; recovered %s stale jobs", recovered)
    while True:
        processed = run_once()
        if processed == 0:
            time.sleep(settings.worker_poll_seconds)


if __name__ == "__main__":
    run()
