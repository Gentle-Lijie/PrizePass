import re
from pathlib import PurePosixPath
from typing import Annotated, Any
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .admin_events import get_event_or_404
from .admin_purchases import MAX_PDF_SIZE, safe_filename
from .auth import require_admin_password
from .config import get_settings
from .database import get_db
from .http import fail
from .models import Winner, WinnerCertificate
from .schemas import StrictModel
from .timeutils import utc_iso


router = APIRouter(
    prefix="/admin",
    dependencies=[Depends(require_admin_password)],
    tags=["admin-certificates"],
)
DbSession = Annotated[Session, Depends(get_db)]

CERTIFICATE_DIR = "certificates"
MAX_BATCH_FILES = 100


def winner_or_404(db: Session, winner_id: int) -> Winner:
    winner = db.get(Winner, winner_id)
    if winner is None:
        fail(404, "winner_not_found", "获奖人不存在")
    return winner


def certificate_or_404(
    db: Session, certificate_id: int, *, winner_id: int | None = None, lock: bool = False
) -> WinnerCertificate:
    statement = select(WinnerCertificate).where(WinnerCertificate.id == certificate_id)
    if lock:
        statement = statement.with_for_update()
    certificate = db.scalar(statement)
    if certificate is None or (winner_id is not None and certificate.winner_id != winner_id):
        fail(404, "certificate_not_found", "证书不存在")
    return certificate


def winner_certificates(db: Session, winner_id: int) -> list[WinnerCertificate]:
    return list(
        db.scalars(
            select(WinnerCertificate)
            .where(WinnerCertificate.winner_id == winner_id)
            .order_by(WinnerCertificate.id)
        ).all()
    )


def certificate_counts(db: Session, winner_ids: list[int]) -> dict[int, int]:
    if not winner_ids:
        return {}
    rows = db.execute(
        select(WinnerCertificate.winner_id, func.count(WinnerCertificate.id))
        .where(WinnerCertificate.winner_id.in_(winner_ids))
        .group_by(WinnerCertificate.winner_id)
    ).all()
    return {winner_id: count for winner_id, count in rows}


def serialize_certificate(certificate: WinnerCertificate) -> dict[str, Any]:
    return {
        "id": certificate.id,
        "title": certificate.title,
        "filename": certificate.filename,
        "byte_size": certificate.byte_size,
        "created_at": utc_iso(certificate.created_at),
    }


def validate_certificate_pdf(content: bytes) -> None:
    if len(content) > MAX_PDF_SIZE:
        fail(413, "pdf_too_large", "证书 PDF 不能超过 10 MB")
    if not content.startswith(b"%PDF-"):
        fail(422, "invalid_pdf", "证书必须是有效的 PDF 文件")


def default_title(filename: str) -> str:
    stem = PurePosixPath(filename).stem
    return stem.strip()[:200] or "证书"


def clean_certificate_filename(raw: str) -> str:
    original_name = safe_filename(raw or "certificate.pdf")
    if not original_name.lower().endswith(".pdf"):
        original_name = f"{original_name}.pdf"
    return original_name


def extract_match_key(regex: re.Pattern[str], filename: str) -> str | None:
    """Extract the winner key from a filename: the first capture group when the
    pattern defines groups, otherwise the whole match."""
    stem = PurePosixPath(filename).stem
    match = regex.search(stem)
    if match is None:
        return None
    # Groups from non-matching alternation branches come back as None, so
    # prefer the first participating capture group, else the whole match.
    captured = next((group for group in match.groups() if group), match.group(0))
    key = captured.strip()
    return key or None


def match_winner(winners: list[Winner], key: str) -> Winner | None:
    """Resolve a key to exactly one winner among an event's winners:
    external_id, then display name, then the email local part
    (case-insensitive). Ambiguous or empty hits return None so the caller can
    skip the file instead of guessing."""

    def unique(predicate) -> Winner | None:
        hits = [winner for winner in winners if predicate(winner)]
        return hits[0] if len(hits) == 1 else None

    return (
        unique(lambda winner: (winner.external_id or "") == key)
        or unique(lambda winner: winner.name == key)
        or unique(lambda winner: winner.email.split("@")[0].lower() == key.lower())
    )


def certificate_pdf_response(certificate: WinnerCertificate) -> Response:
    path = get_settings().upload_dir / certificate.storage_path
    if not path.is_file():
        fail(404, "certificate_file_missing", "证书文件缺失，请联系管理员")
    # HTTP headers must stay latin-1, so the unicode filename travels in the
    # RFC 5987 filename* parameter with an ASCII fallback.
    quoted = quote(certificate.filename)
    return Response(
        path.read_bytes(),
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f'attachment; filename="certificate-{certificate.id}.pdf"; '
                f"filename*=UTF-8''{quoted}"
            )
        },
    )


def remove_certificate_file(certificate: WinnerCertificate) -> None:
    path = get_settings().upload_dir / certificate.storage_path
    if path.is_file():
        path.unlink()


def store_certificate_content(content: bytes, winner_id: int, raw_name: str) -> WinnerCertificate:
    """Validate and persist one certificate PDF for a winner. Returns the
    un-flushed ORM object; the caller decides add/commit semantics."""
    validate_certificate_pdf(content)
    certificate_dir = get_settings().upload_dir / CERTIFICATE_DIR
    certificate_dir.mkdir(parents=True, exist_ok=True)
    stored_name = f"{uuid4().hex}.pdf"
    (certificate_dir / stored_name).write_bytes(content)
    return WinnerCertificate(
        winner_id=winner_id,
        title=default_title(raw_name),
        filename=clean_certificate_filename(raw_name),
        storage_path=f"{CERTIFICATE_DIR}/{stored_name}",
        byte_size=len(content),
    )


class CertificateTitleUpdate(StrictModel):
    title: Annotated[str, Field(min_length=1, max_length=200)]

    @field_validator("title")
    @classmethod
    def strip_title(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("标题不能为空")
        return value


@router.get("/winners/{winner_id}/certificates")
def list_certificates(winner_id: int, db: DbSession) -> list[dict[str, Any]]:
    winner_or_404(db, winner_id)
    return [serialize_certificate(c) for c in winner_certificates(db, winner_id)]


@router.post("/winners/{winner_id}/certificates", status_code=201)
async def upload_certificate(
    winner_id: int,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    title: Annotated[str | None, Form(max_length=200)] = None,
) -> dict[str, Any]:
    winner_or_404(db, winner_id)
    content = await file.read(MAX_PDF_SIZE + 1)
    validate_certificate_pdf(content)
    certificate = store_certificate_content(content, winner_id, file.filename or "")
    cleaned_title = (title or "").strip()
    if cleaned_title:
        certificate.title = cleaned_title[:200]
    db.add(certificate)
    db.commit()
    db.refresh(certificate)
    return serialize_certificate(certificate)


@router.get("/winners/{winner_id}/certificates/{certificate_id}/download")
def download_certificate(winner_id: int, certificate_id: int, db: DbSession) -> Response:
    winner_or_404(db, winner_id)
    certificate = certificate_or_404(db, certificate_id, winner_id=winner_id)
    return certificate_pdf_response(certificate)


@router.put("/winners/{winner_id}/certificates/{certificate_id}")
def update_certificate(
    winner_id: int, certificate_id: int, payload: CertificateTitleUpdate, db: DbSession
) -> dict[str, Any]:
    winner_or_404(db, winner_id)
    certificate = certificate_or_404(db, certificate_id, winner_id=winner_id)
    certificate.title = payload.title
    db.commit()
    return serialize_certificate(certificate)


@router.post("/events/{event_id}/certificates/batch", status_code=201)
async def batch_upload_certificates(
    event_id: int,
    db: DbSession,
    pattern: Annotated[str, Form(max_length=200)],
    files: Annotated[list[UploadFile], File()],
) -> dict[str, Any]:
    """Upload certificates for many winners at once. Each filename is matched
    against the event's current winners via the admin-supplied regex; files
    that fail to match uniquely (or fail PDF validation) are skipped and
    reported, the rest are stored with their filename as the default title."""
    get_event_or_404(db, event_id)
    winners = list(
        db.scalars(select(Winner).where(Winner.event_id == event_id).order_by(Winner.id)).all()
    )
    cleaned_pattern = pattern.strip()
    if not cleaned_pattern:
        fail(422, "invalid_pattern", "匹配规则不能为空")
    try:
        regex = re.compile(cleaned_pattern)
    except re.error:
        fail(422, "invalid_pattern", "匹配规则不是合法的正则表达式")
    if not files:
        fail(422, "no_files", "请至少选择一个 PDF 文件")
    if len(files) > MAX_BATCH_FILES:
        fail(413, "too_many_files", f"一次最多上传 {MAX_BATCH_FILES} 份证书")

    result: dict[str, Any] = {"total": len(files), "uploaded": [], "skipped": []}
    certificate_dir = get_settings().upload_dir / CERTIFICATE_DIR
    certificate_dir.mkdir(parents=True, exist_ok=True)
    for upload in files:
        raw_name = upload.filename or "certificate.pdf"
        key = extract_match_key(regex, raw_name)
        winner = match_winner(winners, key) if key else None
        if winner is None:
            result["skipped"].append(
                {
                    "filename": raw_name,
                    "reason": f"文件名未能唯一匹配获奖人（提取标识：{key or '无'}）",
                }
            )
            continue
        content = await upload.read(MAX_PDF_SIZE + 1)
        try:
            validate_certificate_pdf(content)
        except HTTPException as exc:
            message = exc.detail.get("message", str(exc.detail)) if isinstance(exc.detail, dict) else str(exc.detail)
            result["skipped"].append({"filename": raw_name, "reason": message})
            continue
        certificate = store_certificate_content(content, winner.id, raw_name)
        db.add(certificate)
        db.flush()
        result["uploaded"].append(
            {
                "filename": raw_name,
                "winner_id": winner.id,
                "winner_name": winner.name,
                "certificate": serialize_certificate(certificate),
            }
        )
    db.commit()
    return result


@router.delete("/winners/{winner_id}/certificates/{certificate_id}", status_code=204)
def delete_certificate(winner_id: int, certificate_id: int, db: DbSession) -> Response:
    winner_or_404(db, winner_id)
    certificate = certificate_or_404(db, certificate_id, winner_id=winner_id, lock=True)
    db.delete(certificate)
    db.commit()
    remove_certificate_file(certificate)
    return Response(status_code=204)
