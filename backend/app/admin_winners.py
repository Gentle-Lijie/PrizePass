import secrets
from typing import Annotated, Any

from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, Depends, File, Query, Response, UploadFile
from pydantic import Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .admin_events import get_event_or_404, maybe_open_event
from .admin_certificates import certificate_counts, store_certificate_content
from .auth import require_admin_password
from .config import get_settings
from .database import get_db
from .http import fail
from .import_package import ImportPackage, MAX_ZIP_SIZE, attach_certificates, parse_import_package
from .models import (
    CodeStatus,
    Event,
    NotificationChannel,
    NotificationJob,
    NotificationStatus,
    Redemption,
    RedemptionCode,
    Winner,
)
from .notifications import (
    certificate_issued_context,
    code_issued_context,
    create_notification_jobs,
    render_html_template,
    render_template,
    template_content,
)
from .schemas import StrictModel
from .spreadsheets import (
    MAX_FILE_SIZE,
    export_csv,
    export_xlsx_with_images,
    parse_nonnegative_integer,
    read_table,
    signature_png,
    template_bytes,
)
from .timeutils import utc_iso


router = APIRouter(
    prefix="/admin",
    dependencies=[Depends(require_admin_password)],
    tags=["admin-winners"],
)
DbSession = Annotated[Session, Depends(get_db)]
# Header validation is set-based: name and email must be present, the
# optional ones (including quota) may appear in any order, and trailing empty
# columns that Excel exports are tolerated. A missing or blank quota means 0
# — certificate-only winners carry no redemption budget.
REQUIRED_COLUMNS = ("name", "email")
OPTIONAL_COLUMNS = ("external_id", "quota", "award_name", "certificate")
WINNER_TEMPLATE_HEADERS = ["external_id", "name", "email", "quota", "award_name", "certificate"]
WINNER_EXPORT_HEADERS = [
    "external_id",
    "name",
    "email",
    "award_name",
    "quota",
    "code",
    "code_status",
    "email_notification_status",
    "webhook_notification_status",
    "created_at",
    "picked_up_at",
    "signature",
]
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class ResendNotificationRequest(StrictModel):
    channels: Annotated[list[NotificationChannel], Field(min_length=1, max_length=3)]


class QuotaUpdateRequest(StrictModel):
    # 0 is valid: certificate-only winners carry no redemption budget.
    quota: Annotated[int, Field(ge=0, le=4_294_967_295)]


class AwardUpdateRequest(StrictModel):
    award_name: Annotated[str | None, Field(default=None, max_length=200)] = None

    @field_validator("award_name")
    @classmethod
    def normalize_award_name(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


class WinnerCreate(StrictModel):
    external_id: Annotated[str | None, Field(default=None, max_length=200)] = None
    name: Annotated[str, Field(min_length=1, max_length=100)]
    email: Annotated[str, Field(min_length=3, max_length=320)]
    quota: Annotated[int, Field(ge=0, le=4_294_967_295)] = 0
    award_name: Annotated[str | None, Field(default=None, max_length=200)] = None

    @field_validator("award_name")
    @classmethod
    def normalize_award_name(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


def normalize_email(value: Any) -> str:
    raw = str(value).strip().lower() if value is not None else ""
    try:
        return validate_email(raw, check_deliverability=False).normalized.lower()
    except EmailNotValidError as exc:
        raise ValueError("邮箱格式不合法") from exc


def clean_trailing_columns(headers: list[str]) -> list[str]:
    """Return a copy without the trailing unnamed columns Excel exports."""
    cleaned = list(headers)
    while cleaned and cleaned[-1] == "":
        cleaned.pop()
    return cleaned


def validate_winner_table(
    db: Session,
    event_id: int,
    filename: str,
    content: bytes,
    *,
    from_package: bool = False,
) -> dict:
    try:
        table = read_table(filename, content)
    except ValueError as exc:
        return {"valid": False, "rows": [], "errors": [{"row": 0, "field": "file", "message": str(exc)}], "count": 0, "quota_total": 0}
    headers = clean_trailing_columns(table.headers)
    # Row-width checks use the original width: trailing empty header columns
    # are tolerated, so rows may legitimately carry those empty cells too.
    width = len(table.headers)
    header_set = {header for header in headers if header}
    missing = [column for column in REQUIRED_COLUMNS if column not in header_set]
    unknown = [header for header in headers if header and header not in REQUIRED_COLUMNS + OPTIONAL_COLUMNS]
    duplicates = [header for header in header_set if headers.count(header) > 1]
    errors: list[dict] = []
    if missing:
        errors.append({"row": 1, "field": "header", "message": f"缺少必需列：{','.join(missing)}"})
    if unknown:
        errors.append({"row": 1, "field": "header", "message": f"存在无法识别的列：{','.join(sorted(unknown))}（允许 {','.join(REQUIRED_COLUMNS + OPTIONAL_COLUMNS)}）"})
    if duplicates:
        errors.append({"row": 1, "field": "header", "message": f"列名重复：{','.join(sorted(duplicates))}"})
    if errors:
        return {"valid": False, "rows": [], "errors": errors, "count": 0, "quota_total": 0}

    rows: list[dict] = []
    emails_seen: dict[str, int] = {}
    external_seen: dict[str, int] = {}
    for row_no, raw in enumerate(table.rows, start=2):
        if len(raw) > width:
            errors.append({"row": row_no, "field": "row", "message": "该行包含多余列"})
        values = list(raw) + [None] * (width - len(raw))
        source = dict(zip(headers, values[: len(headers)], strict=True))
        external_id = str(source.get("external_id") or "").strip() or None
        name = str(source.get("name") or "").strip()
        award_name = str(source.get("award_name") or "").strip() or None
        if award_name and len(award_name) > 200:
            errors.append({"row": row_no, "field": "award_name", "message": "奖项名称不能超过 200 字符"})
            award_name = None
        certificate = str(source.get("certificate") or "").strip() or None
        if certificate and not from_package:
            errors.append({"row": row_no, "field": "certificate", "message": "certificate 列仅在 ZIP 压缩包导入时可用（用于关联包内证书 PDF）"})
        normalized: dict[str, Any] = {
            "external_id": external_id,
            "name": name,
            "award_name": award_name,
            "certificate": certificate,
        }
        if not name:
            errors.append({"row": row_no, "field": "name", "message": "姓名不能为空"})
        elif len(name) > 100:
            errors.append({"row": row_no, "field": "name", "message": "姓名不能超过 100 字符"})
        if external_id and len(external_id) > 200:
            errors.append({"row": row_no, "field": "external_id", "message": "external_id 不能超过 200 字符"})
        try:
            email = normalize_email(source.get("email"))
            normalized["email"] = email
            if email in emails_seen:
                errors.append({"row": row_no, "field": "email", "message": f"与第 {emails_seen[email]} 行邮箱重复"})
            else:
                emails_seen[email] = row_no
        except ValueError as exc:
            errors.append({"row": row_no, "field": "email", "message": str(exc)})
        if external_id:
            if external_id in external_seen:
                errors.append({"row": row_no, "field": "external_id", "message": f"与第 {external_seen[external_id]} 行 external_id 重复"})
            else:
                external_seen[external_id] = row_no
        try:
            # Blank quota means "no redemption budget" (certificate-only winner) -> 0.
            quota_source = source.get("quota")
            if quota_source is None or str(quota_source).strip() == "":
                normalized["quota"] = 0
            else:
                normalized["quota"] = parse_nonnegative_integer(quota_source, "quota")
        except ValueError as exc:
            errors.append({"row": row_no, "field": "quota", "message": str(exc)})
        if "email" in normalized:
            normalized["identity_key"] = f"external:{external_id}" if external_id else f"email:{normalized['email']}"
        rows.append(normalized)

    identity_keys = [row["identity_key"] for row in rows if "identity_key" in row]
    existing = set(
        db.scalars(
            select(Winner.identity_key).where(
                Winner.event_id == event_id, Winner.identity_key.in_(identity_keys)
            )
        ).all()
    ) if identity_keys else set()
    for row_no, row in enumerate(rows, start=2):
        if row.get("identity_key") in existing:
            errors.append({"row": row_no, "field": "identity_key", "message": "该获奖人在当前比赛中已存在"})
    preview = [
        {key: value for key, value in row.items() if key != "identity_key"}
        for row in rows
    ]
    quota_total = sum(row.get("quota", 0) for row in rows)
    return {"valid": not errors, "rows": preview, "errors": errors, "count": len(rows), "quota_total": quota_total}


def generate_codes(db: Session, count: int) -> list[str]:
    codes: set[str] = set()
    while len(codes) < count:
        codes.add("".join(secrets.choice(CODE_ALPHABET) for _ in range(12)))
    existing = set(
        db.scalars(select(RedemptionCode.code).where(RedemptionCode.code.in_(codes))).all()
    )
    while existing:
        codes.difference_update(existing)
        while len(codes) < count:
            codes.add("".join(secrets.choice(CODE_ALPHABET) for _ in range(12)))
        existing = set(
            db.scalars(select(RedemptionCode.code).where(RedemptionCode.code.in_(codes))).all()
        )
    return list(codes)


@router.get("/events/{event_id}/winners/import/template")
def winner_template(event_id: int, db: DbSession, format: str = Query(pattern="^(csv|xlsx)$")) -> Response:
    get_event_or_404(db, event_id)
    content, media_type = template_bytes(WINNER_TEMPLATE_HEADERS, format)
    return Response(content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="winners-template.{format}"'})


def parse_import_source(
    db: Session, event_id: int, filename: str, content: bytes
) -> tuple[dict, ImportPackage | None]:
    """Shared parsing for validate/confirm: a bare CSV/XLSX goes through the
    plain table validator, a .zip additionally resolves certificate PDFs
    against the rows. The returned package (zip case only) lets confirm read
    the matched PDFs back out."""
    if not filename.lower().endswith(".zip"):
        return validate_winner_table(db, event_id, filename, content), None
    try:
        package = parse_import_package(filename, content)
    except ValueError as exc:
        return (
            {
                "valid": False,
                "rows": [],
                "errors": [{"row": 0, "field": "file", "message": str(exc)}],
                "count": 0,
                "quota_total": 0,
            },
            None,
        )
    result = validate_winner_table(
        db, event_id, package.table_filename, package.table_content, from_package=True
    )
    cert_errors, unmatched = attach_certificates(result["rows"], package.pdf_names)
    result["errors"] = result["errors"] + cert_errors
    result["valid"] = result["valid"] and not cert_errors
    result["package"] = {"pdf_count": len(package.pdf_infos), "unmatched_pdfs": unmatched}
    return result, package


@router.post("/events/{event_id}/winners/import/validate")
async def validate_winners(event_id: int, db: DbSession, file: Annotated[UploadFile, File()]) -> dict:
    get_event_or_404(db, event_id)
    result, _ = parse_import_source(db, event_id, file.filename or "", await file.read(MAX_ZIP_SIZE + 1))
    return result


def issue_winner(
    db: Session,
    event: Event,
    *,
    name: str,
    email: str,
    quota: int,
    external_id: str | None,
    award_name: str | None = None,
) -> Winner:
    """创建获奖人、签发兑换码并排发通知。调用方负责 commit。"""
    identity_key = f"external:{external_id}" if external_id else f"email:{email}"
    if db.scalar(
        select(Winner.id).where(
            Winner.event_id == event.id, Winner.identity_key == identity_key
        )
    ):
        fail(409, "winner_exists", "该获奖人在当前比赛中已存在")
    code_value = generate_codes(db, 1)[0]
    # Certificate-only winners (quota 0) get the dedicated certificate email
    # with the certificates page link instead of redemption wording.
    if quota > 0:
        event_type = "code_issued"
    else:
        event_type = "certificate_issued"
    text_template, html_template = template_content(db, event_type)
    winner = Winner(
        event_id=event.id,
        identity_key=identity_key,
        external_id=external_id,
        name=name,
        email=email,
        award_name=award_name,
        quota=quota,
    )
    db.add(winner)
    db.flush()
    code = RedemptionCode(
        event_id=event.id,
        winner_id=winner.id,
        code=code_value,
        quota=winner.quota,
        status=CodeStatus.ISSUED,
    )
    db.add(code)
    if event_type == "code_issued":
        context = code_issued_context(winner, code_value, event)
    else:
        context = certificate_issued_context(winner, code_value, event)
    text_rendered = render_template(text_template, context)
    html_rendered = render_html_template(html_template, context)
    create_notification_jobs(
        db,
        event_type=event_type,
        text_rendered=text_rendered,
        winner_email=winner.email,
        html_rendered=html_rendered,
        winner_id=winner.id,
    )
    return winner


@router.post("/events/{event_id}/winners/import/confirm", status_code=201)
async def confirm_winners(event_id: int, db: DbSession, file: Annotated[UploadFile, File()]) -> dict:
    event = get_event_or_404(db, event_id)
    content = await file.read(MAX_ZIP_SIZE + 1)
    result, package = parse_import_source(db, event_id, file.filename or "", content)
    if not result["valid"]:
        details = {"errors": result["errors"]}
        if "package" in result:
            details["package"] = result["package"]
        fail(422, "invalid_import", "表格存在错误，未导入任何获奖人", details)
    certificates_uploaded = 0
    for row in result["rows"]:
        winner = issue_winner(
            db,
            event,
            name=row["name"],
            email=row["email"],
            quota=row["quota"],
            external_id=row["external_id"],
            award_name=row.get("award_name"),
        )
        if package is not None:
            for certificate_filename in row.get("certificate_filenames", []):
                pdf_content = package.read_pdf(certificate_filename)
                db.add(store_certificate_content(pdf_content, winner.id, certificate_filename))
                certificates_uploaded += 1
    maybe_open_event(event)
    db.commit()
    skipped = result.get("package", {}).get("unmatched_pdfs", [])
    return {
        "imported": len(result["rows"]),
        "certificates_uploaded": certificates_uploaded,
        "certificates_skipped": skipped,
    }


@router.post("/events/{event_id}/winners", status_code=201)
def add_winner(event_id: int, payload: WinnerCreate, db: DbSession) -> dict:
    event = get_event_or_404(db, event_id)
    try:
        email = normalize_email(payload.email)
    except ValueError:
        fail(422, "invalid_email", "邮箱格式不合法")
    external_id = (payload.external_id or "").strip() or None
    winner = issue_winner(
        db,
        event,
        name=payload.name.strip(),
        email=email,
        quota=payload.quota,
        external_id=external_id,
        award_name=payload.award_name,
    )
    maybe_open_event(event)
    db.commit()
    return {"imported": 1, "id": winner.id}


def winner_rows(db: Session, event_id: int, *, include_claims: bool = False) -> list[dict]:
    statement = (
        select(Winner, RedemptionCode, Redemption)
        .join(RedemptionCode, RedemptionCode.winner_id == Winner.id)
        .outerjoin(Redemption, Redemption.code_id == RedemptionCode.id)
        .where(Winner.event_id == event_id)
        .order_by(Winner.id)
    )
    rows = db.execute(statement).all()
    winner_ids = [winner.id for winner, _, _ in rows]
    # The mail/webhook status columns reflect whichever code email the winner
    # received: code_issued for redeemable winners, certificate_issued for
    # certificate-only (quota 0) ones.
    jobs = db.scalars(
        select(NotificationJob)
        .where(
            NotificationJob.winner_id.in_(winner_ids),
            NotificationJob.event_type.in_(("code_issued", "certificate_issued")),
        )
        .order_by(NotificationJob.created_at.desc(), NotificationJob.id.desc())
    ).all() if winner_ids else []
    statuses: dict[tuple[int, str], NotificationStatus] = {}
    for job in jobs:
        statuses.setdefault((job.winner_id, job.channel.value), job.status)
    result = []
    counts = certificate_counts(db, winner_ids)
    for winner, code, redemption in rows:
        row = {
            "id": winner.id,
            "external_id": winner.external_id,
            "name": winner.name,
            "email": winner.email,
            "award_name": winner.award_name,
            "quota": winner.quota,
            "code": code.code,
            "code_status": code.status.value,
            "certificate_count": counts.get(winner.id, 0),
            "email_notification_status": statuses.get((winner.id, NotificationChannel.EMAIL.value), NotificationStatus.PENDING).value,
            "webhook_notification_status": statuses.get((winner.id, NotificationChannel.WEBHOOK.value), NotificationStatus.PENDING).value,
            "created_at": utc_iso(winner.created_at),
        }
        if include_claims:
            row["picked_up_at"] = utc_iso(redemption.picked_up_at) if redemption else None
            row["signature"] = redemption.signature if redemption else None
        result.append(row)
    return result


def winner_and_code_or_404(
    db: Session, winner_id: int, *, lock: bool = False
) -> tuple[Winner, RedemptionCode]:
    statement = (
        select(Winner, RedemptionCode)
        .join(RedemptionCode, RedemptionCode.winner_id == Winner.id)
        .where(Winner.id == winner_id)
    )
    if lock:
        statement = statement.with_for_update()
    row = db.execute(statement).one_or_none()
    if row is None:
        fail(404, "winner_not_found", "获奖人不存在")
    return row


def dedupe_channels(raw: list[NotificationChannel]) -> list[NotificationChannel]:
    channels = list(dict.fromkeys(raw))
    if len(channels) != len(raw):
        fail(422, "duplicate_notification_channel", "通知渠道不能重复选择")
    settings = get_settings()
    available = {
        NotificationChannel.EMAIL: bool(settings.smtp_host and settings.smtp_from_email),
        NotificationChannel.WEBHOOK: bool(settings.webhook_url),
        NotificationChannel.EMAIL_POSTER: bool(settings.email_poster_post_url),
    }
    unavailable = [channel.value for channel in channels if not available[channel]]
    if unavailable:
        fail(
            409,
            "notification_channel_unavailable",
            "所选通知渠道尚未配置",
            {"channels": unavailable},
        )
    return channels


def queue_winner_notification(
    db: Session, winner: Winner, code: RedemptionCode, event: Event, channels: list[NotificationChannel]
) -> int:
    """Queue a code/certificate notification for one winner. Resends the same
    variant the winner originally received: certificate-only winners get the
    certificate email, redeemable ones the code email. Returns job count."""
    settings = get_settings()
    if code.quota > 0:
        event_type = "code_issued"
        context = code_issued_context(winner, code.code, event)
    else:
        event_type = "certificate_issued"
        context = certificate_issued_context(winner, code.code, event)
    text_template, html_template = template_content(db, event_type)
    text_rendered = render_template(text_template, context)
    html_rendered = render_html_template(html_template, context)
    jobs = [
        NotificationJob(
            event_type=event_type,
            channel=channel,
            winner_id=winner.id,
            destination=settings.webhook_url
            if channel is NotificationChannel.WEBHOOK
            else winner.email,
            text_rendered=text_rendered,
            html_rendered=html_rendered,
            status=NotificationStatus.PENDING,
        )
        for channel in channels
    ]
    db.add_all(jobs)
    return len(jobs)


@router.post("/winners/{winner_id}/notifications/resend", status_code=201)
def resend_winner_notification(
    winner_id: int, payload: ResendNotificationRequest, db: DbSession
) -> dict:
    winner, code = winner_and_code_or_404(db, winner_id)
    if code.status is not CodeStatus.ISSUED:
        fail(409, "code_not_notifiable", "只有未兑换且有效的兑换码可以重新通知")
    event = get_event_or_404(db, winner.event_id)
    channels = dedupe_channels(payload.channels)
    queued = queue_winner_notification(db, winner, code, event, channels)
    db.commit()
    return {"queued": queued, "channels": [channel.value for channel in channels]}


@router.put("/winners/{winner_id}/quota")
def update_winner_quota(
    winner_id: int, payload: QuotaUpdateRequest, db: DbSession
) -> dict:
    winner, code = winner_and_code_or_404(db, winner_id, lock=True)
    if code.status is not CodeStatus.ISSUED:
        fail(409, "code_not_adjustable", "只有未兑换且有效的兑换码可以调整额度")
    winner.quota = payload.quota
    code.quota = payload.quota
    db.commit()
    return {"quota": payload.quota}


@router.put("/winners/{winner_id}/award")
def update_winner_award(
    winner_id: int, payload: AwardUpdateRequest, db: DbSession
) -> dict:
    winner, _ = winner_and_code_or_404(db, winner_id)
    winner.award_name = payload.award_name
    db.commit()
    return {"award_name": winner.award_name}


@router.post("/winners/{winner_id}/code/revoke")
def revoke_winner_code(winner_id: int, db: DbSession) -> dict:
    _, code = winner_and_code_or_404(db, winner_id, lock=True)
    if code.status is CodeStatus.REDEEMED:
        fail(409, "code_already_redeemed", "已兑换的兑换码不能撤销")
    if code.status is CodeStatus.DISABLED:
        fail(409, "code_already_revoked", "兑换码已撤销")
    code.status = CodeStatus.DISABLED
    db.commit()
    return {"code_status": code.status.value}


class WinnerBatchSelection(StrictModel):
    ids: Annotated[list[int], Field(min_length=1, max_length=10_000)]

    @field_validator("ids")
    @classmethod
    def unique_ids(cls, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise ValueError("ids 不能重复")
        return value


class WinnerBatchQuota(WinnerBatchSelection):
    quota: Annotated[int, Field(ge=0, le=4_294_967_295)]


class WinnerBatchAward(WinnerBatchSelection):
    award_name: Annotated[str | None, Field(default=None, max_length=200)] = None

    @field_validator("award_name")
    @classmethod
    def normalize_award_name(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


def selected_event_winners(
    db: Session, event_id: int, ids: list[int]
) -> tuple[list[tuple[Winner, RedemptionCode]], list[dict]]:
    """Resolve batch ids to (winner, code) pairs of this event plus skip
    reports for ids that do not exist here."""
    rows = db.execute(
        select(Winner, RedemptionCode)
        .join(RedemptionCode, RedemptionCode.winner_id == Winner.id)
        .where(Winner.event_id == event_id, Winner.id.in_(ids))
        .order_by(Winner.id)    ).all()
    found = {winner.id for winner, _ in rows}
    skipped = [
        {"id": winner_id, "name": None, "reason": "获奖人不存在或不属于当前比赛"}
        for winner_id in ids
        if winner_id not in found
    ]
    return list(rows), skipped


def batch_outcome(updated: int, skipped: list[dict]) -> dict:
    return {"updated": updated, "skipped": skipped}


class WinnerBatchNotify(WinnerBatchSelection):
    channels: Annotated[list[NotificationChannel], Field(min_length=1, max_length=3)]


@router.post("/events/{event_id}/winners/batch-notify", status_code=201)
def batch_notify_winners(event_id: int, payload: WinnerBatchNotify, db: DbSession) -> dict:
    """Queue notifications for many winners at once. Winners whose code is not
    in the issued state (or that do not belong to this event) are skipped and
    reported; everything else mirrors the single-winner resend."""
    event = get_event_or_404(db, event_id)
    channels = dedupe_channels(payload.channels)
    rows, skipped = selected_event_winners(db, event_id, payload.ids)
    queued = 0
    for winner, code in rows:
        if code.status is not CodeStatus.ISSUED:
            skipped.append(
                {"id": winner.id, "name": winner.name, "reason": "只有未兑换且有效的兑换码可以重新通知"}
            )
            continue
        queued += queue_winner_notification(db, winner, code, event, channels)
    db.commit()
    return {"queued": queued, "skipped": skipped}


@router.post("/events/{event_id}/winners/batch-revoke")
def batch_revoke_codes(event_id: int, payload: WinnerBatchSelection, db: DbSession) -> dict:
    get_event_or_404(db, event_id)
    rows, skipped = selected_event_winners(db, event_id, payload.ids)
    updated = 0
    for winner, code in rows:
        if code.status is not CodeStatus.ISSUED:
            skipped.append(
                {"id": winner.id, "name": winner.name, "reason": "只有可使用的兑换码可以撤销"}
            )
            continue
        code.status = CodeStatus.DISABLED
        updated += 1
    db.commit()
    return batch_outcome(updated, skipped)


@router.post("/events/{event_id}/winners/batch-quota")
def batch_update_quota(event_id: int, payload: WinnerBatchQuota, db: DbSession) -> dict:
    get_event_or_404(db, event_id)
    rows, skipped = selected_event_winners(db, event_id, payload.ids)
    updated = 0
    for winner, code in rows:
        if code.status is not CodeStatus.ISSUED:
            skipped.append(
                {"id": winner.id, "name": winner.name, "reason": "只有可使用的兑换码可以调整额度"}
            )
            continue
        winner.quota = payload.quota
        code.quota = payload.quota
        updated += 1
    db.commit()
    return batch_outcome(updated, skipped)


@router.post("/events/{event_id}/winners/batch-award")
def batch_update_award(event_id: int, payload: WinnerBatchAward, db: DbSession) -> dict:
    get_event_or_404(db, event_id)
    rows, skipped = selected_event_winners(db, event_id, payload.ids)
    for winner, _ in rows:
        winner.award_name = payload.award_name
    db.commit()
    return batch_outcome(len(rows), skipped)


@router.get("/events/{event_id}/winners")
def list_winners(event_id: int, db: DbSession) -> list[dict]:
    get_event_or_404(db, event_id)
    return winner_rows(db, event_id)


@router.get("/events/{event_id}/winners/export")
def export_winners(event_id: int, db: DbSession, format: str = Query(pattern="^(csv|xlsx)$")) -> Response:
    get_event_or_404(db, event_id)
    rows = winner_rows(db, event_id, include_claims=True)
    if format == "csv":
        matrix = []
        for row in rows:
            values = [row[header] if row[header] is not None else "" for header in WINNER_EXPORT_HEADERS]
            values[WINNER_EXPORT_HEADERS.index("signature")] = "已签字" if row["signature"] else ""
            matrix.append(values)
        content, media_type = export_csv(WINNER_EXPORT_HEADERS, matrix), "text/csv; charset=utf-8"
    else:
        matrix = []
        for row in rows:
            values = [row[header] if row[header] is not None else "" for header in WINNER_EXPORT_HEADERS]
            values[WINNER_EXPORT_HEADERS.index("signature")] = signature_png(row["signature"]) or ""
            matrix.append(values)
        content = export_xlsx_with_images(WINNER_EXPORT_HEADERS, matrix, "signature")
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="winners.{format}"'})
