"""ZIP import packages: one winner spreadsheet plus a pile of certificate PDFs.

Admins hand us either a bare CSV/XLSX (existing flow) or a ZIP produced by
zipping a folder that contains the roster plus one PDF per winner. This module
extracts the spreadsheet and the PDF pool from such an archive; the matching
between rows and PDFs lives here too so validate/confirm share one rule set.
"""

import io
import zipfile
from collections import Counter
from dataclasses import dataclass

from .admin_purchases import MAX_PDF_SIZE
from .spreadsheets import MAX_FILE_SIZE

MAX_ZIP_SIZE = 500 * 1024 * 1024
MAX_PACKAGE_PDFS = 300
MAX_TOTAL_PDF_SIZE = 1024 * 1024 * 1024
PDF_MAGIC = b"%PDF-"


def decode_entry_name(info: zipfile.ZipInfo) -> str:
    """Repair non-UTF-8 entry names. Without the UTF-8 flag (bit 11), zipfile
    decodes raw bytes as cp437. Restore the bytes, then try UTF-8 first
    (macOS Info-ZIP stores UTF-8 names without the flag) and GBK second
    (Chinese Windows archives)."""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return info.filename


def is_junk_entry(name: str) -> bool:
    parts = name.split("/")
    base = parts[-1]
    return (
        not base
        or base.startswith(".")
        or any(part == "__MACOSX" or part.startswith("._") for part in parts)
    )


@dataclass
class ImportPackage:
    archive: zipfile.ZipFile
    table_filename: str
    table_content: bytes
    pdf_infos: dict[str, zipfile.ZipInfo]

    @property
    def pdf_names(self) -> set[str]:
        return set(self.pdf_infos)

    def read_pdf(self, name: str) -> bytes:
        """Stream one PDF out, capped just above the per-file limit so
        oversized (or bomb-compressed) entries surface as validation errors."""
        with self.archive.open(self.pdf_infos[name]) as stream:
            return stream.read(MAX_PDF_SIZE + 1)


def parse_import_package(filename: str, content: bytes) -> ImportPackage:
    if not filename.lower().endswith(".zip"):
        raise ValueError("仅支持 CSV、XLSX 表格或包含表格与证书 PDF 的 ZIP 压缩包")
    if len(content) > MAX_ZIP_SIZE:
        raise ValueError("压缩包不能超过 500 MB")
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile as exc:
        raise ValueError("无法读取 ZIP 压缩包，请确认文件完整") from exc

    table_candidates: list[tuple[str, zipfile.ZipInfo]] = []
    pdf_infos: dict[str, zipfile.ZipInfo] = {}
    total_pdf_size = 0
    for info in archive.infolist():
        if info.is_dir():
            continue
        name = decode_entry_name(info)
        if is_junk_entry(name):
            continue
        base = name.rsplit("/", 1)[-1]
        suffix = base.lower().rsplit(".", 1)[-1] if "." in base else ""
        if suffix in ("csv", "xlsx"):
            table_candidates.append((base, info))
        elif suffix == "pdf":
            if base in pdf_infos:
                raise ValueError(f"压缩包内存在同名证书 PDF：{base}")
            if info.file_size > MAX_PDF_SIZE:
                raise ValueError(f"证书 PDF 不能超过 10 MB：{base}")
            pdf_infos[base] = info
            total_pdf_size += info.file_size
        # Other file types (images, docs, ...) are ignored on purpose.

    if not table_candidates:
        raise ValueError("压缩包内未找到表格文件（CSV 或 XLSX）")
    if len(table_candidates) > 1:
        raise ValueError("压缩包内只能包含一个表格文件（CSV 或 XLSX）")
    if len(pdf_infos) > MAX_PACKAGE_PDFS:
        raise ValueError(f"压缩包内证书 PDF 不能超过 {MAX_PACKAGE_PDFS} 个")
    if total_pdf_size > MAX_TOTAL_PDF_SIZE:
        raise ValueError("压缩包内证书 PDF 总大小不能超过 1 GB")

    table_base, table_info = table_candidates[0]
    with archive.open(table_info) as stream:
        table_content = stream.read(MAX_FILE_SIZE + 1)
    if len(table_content) > MAX_FILE_SIZE:
        raise ValueError("表格不能超过 5 MB")

    # Validate the PDF magic up front so a corrupted archive fails during
    # validate instead of at confirm time.
    for pdf_base, pdf_info in pdf_infos.items():
        with archive.open(pdf_info) as stream:
            if stream.read(len(PDF_MAGIC)) != PDF_MAGIC:
                raise ValueError(f"证书必须是有效的 PDF 文件：{pdf_base}")

    return ImportPackage(
        archive=archive,
        table_filename=table_base,
        table_content=table_content,
        pdf_infos=pdf_infos,
    )


def pdf_stem(name: str) -> str:
    return name[:-4] if name.lower().endswith(".pdf") else name


SEPARATORS = (" - ", "-", "_")


def candidate_keys(stem: str) -> list[str]:
    """Keys a PDF filename stem can match rows by: the whole stem first, then
    its leading segment when a separator is present ("陈涵 - ICPC Workshop -
    Certificate.pdf" also matches the winner named 陈涵)."""
    keys = [stem]
    for separator in SEPARATORS:
        if separator in stem:
            leading = stem.split(separator)[0].strip()
            if leading:
                keys.append(leading)
            break
    return keys


def attach_certificates(rows: list[dict], pdf_names: set[str]) -> tuple[list[dict], list[str]]:
    """Link PDFs to import rows in place. A row may receive several PDFs.

    Explicit ``certificate`` column values win (basename match, with or
    without the .pdf suffix). Remaining PDFs are matched automatically by
    candidate keys against external_id, then display name, then the email
    local part — each only when unique within this batch. Returns (row
    errors, unmatched PDF basenames). Unmatched PDFs are a warning, not an
    error: they are skipped and reported.
    """
    for row in rows:
        row.setdefault("certificate_filenames", [])

    def key_values(getter) -> tuple[list[str | None], Counter]:
        values = [getter(row) for row in rows]
        return values, Counter(value for value in values if value)

    def external_key(row: dict) -> str | None:
        return (row.get("external_id") or "").strip() or None

    def name_key(row: dict) -> str | None:
        return (row.get("name") or "").strip() or None

    def email_key(row: dict) -> str | None:
        email = row.get("email")
        return email.split("@")[0].lower() if email else None

    key_columns = [
        key_values(external_key),
        key_values(name_key),
        key_values(email_key),
    ]

    def lookup_row(key: str) -> int | None:
        for values, counts in key_columns:
            if key in counts and counts[key] == 1:
                return values.index(key)
        return None

    errors: list[dict] = []
    claimed: set[str] = set()
    # Pass 1: explicit certificate column references.
    for row_no, row in enumerate(rows, start=2):
        explicit = str(row.get("certificate") or "").strip()
        if not explicit:
            continue
        base = explicit.replace("\\", "/").rsplit("/", 1)[-1]
        candidate = base if base in pdf_names else None
        if candidate is None and f"{base}.pdf" in pdf_names:
            candidate = f"{base}.pdf"
        if candidate is None:
            errors.append(
                {
                    "row": row_no,
                    "field": "certificate",
                    "message": f"压缩包内未找到证书文件：{explicit}",
                }
            )
            continue
        row["certificate_filenames"].append(candidate)
        row["certificate_match"] = "explicit"
        claimed.add(candidate)

    # Pass 2: automatic matching for the remaining PDFs.
    unmatched: list[str] = []
    for name in sorted(pdf_names - claimed):
        stem = pdf_stem(name)
        for key in candidate_keys(stem):
            target = lookup_row(key)
            if target is not None:
                rows[target]["certificate_filenames"].append(name)
                rows[target]["certificate_match"] = "auto"
                claimed.add(name)
                break
        else:
            unmatched.append(name)

    return errors, unmatched
