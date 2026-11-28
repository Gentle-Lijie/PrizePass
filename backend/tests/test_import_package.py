import io
import zipfile

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.main import app
from app.models import (
    CodeStatus,
    EventStatus,
    NotificationJob,
    RedemptionCode,
    Winner,
    WinnerCertificate,
)
from tests.conftest import test_engine
from tests.test_phase2 import create_event


client = TestClient(app)
ADMIN = {"X-Admin-Password": "prizepass-dev-admin"}
PDF_BYTES = b"%PDF-1.4\nimport-package-test\n%%EOF"


def winner_csv(rows: list[list[object]], header: str = "name,email,quota") -> bytes:
    stream = io.StringIO(newline="")
    import csv

    writer = csv.writer(stream)
    writer.writerow(header.split(","))
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def build_zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_decode_entry_name_repairs_gbk_archives() -> None:
    from app.import_package import decode_entry_name

    # GBK archive (Chinese Windows): GBK bytes surface as cp437 mojibake.
    info = zipfile.ZipInfo("placeholder")
    info.flag_bits = 0  # no UTF-8 marker
    info.filename = "陈涵-一等奖.pdf".encode("gbk").decode("cp437")
    assert decode_entry_name(info) == "陈涵-一等奖.pdf"

    # macOS Info-ZIP stores UTF-8 names without the flag, too.
    mac = zipfile.ZipInfo("placeholder")
    mac.flag_bits = 0
    mac.filename = "顾乘翰 - Certificate.pdf".encode("utf-8").decode("cp437")
    assert decode_entry_name(mac) == "顾乘翰 - Certificate.pdf"

    utf8_info = zipfile.ZipInfo("证书.pdf")
    utf8_info.flag_bits = 0x800
    assert decode_entry_name(utf8_info) == "证书.pdf"


def post_import(event_id: int, action: str, name: str, content: bytes):
    return client.post(
        f"/api/admin/events/{event_id}/winners/import/{action}",
        headers=ADMIN,
        files={"file": (name, content, "application/octet-stream")},
    )


def test_relaxed_headers_blank_quota_and_certificate_column_guard() -> None:
    event_id = create_event()
    # Out-of-order columns, Excel trailing empty columns, blank quota -> 0.
    content = winner_csv(
        [
            ["一等奖", "zhangsan@example.com", "陈三", None, "", None],
            [None, "si@example.com", "李四", "300", "", None],
        ],
        header="award_name,email,name,quota,,",
    )
    preview = post_import(event_id, "validate", "winners.csv", content)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["valid"] is True, body["errors"]
    assert [row["quota"] for row in body["rows"]] == [0, 300]
    assert body["quota_total"] == 300

    confirmed = post_import(event_id, "confirm", "winners.csv", content)
    assert confirmed.status_code == 201, confirmed.text
    with Session(test_engine) as session:
        quotas = dict(
            session.execute(select(Winner.name, Winner.quota).where(Winner.event_id == event_id)).all()
        )
    assert quotas == {"陈三": 0, "李四": 300}

    # certificate column requires a ZIP package.
    bad = winner_csv([["陈三", "zhangsan@example.com", "", "x.pdf"]], header="name,email,quota,certificate")
    preview = post_import(event_id, "validate", "winners.csv", bad)
    assert preview.status_code == 200
    assert preview.json()["valid"] is False
    assert any(error["field"] == "certificate" for error in preview.json()["errors"])

    # Unknown and missing columns are reported clearly.
    unknown = post_import(event_id, "validate", "winners.csv", winner_csv([["a", "a@x.com", "1"]], header="name,email,amount"))
    assert unknown.json()["valid"] is False
    missing = post_import(event_id, "validate", "winners.csv", winner_csv([["a", "1"]], header="name,quota"))
    assert missing.json()["valid"] is False

    # A roster without any quota column imports everyone as quota 0.
    roster_only = winner_csv([["赵六", "zhao@example.com"]], header="name,email")
    preview = post_import(event_id, "validate", "roster.csv", roster_only)
    assert preview.json()["valid"] is True, preview.json()["errors"]
    assert preview.json()["rows"][0]["quota"] == 0


def test_zip_package_import_with_explicit_and_auto_matching() -> None:
    event_id = create_event()
    table = winner_csv(
        [
            ["A001", "陈涵", "chenhan@example.com", "150", "冠军", "explicit.pdf"],
            ["", "顾乘翰", "guchenghan@example.com", "", "", ""],
            ["", "董昭宏", "dzhaohong@example.com", "0", "", ""],
        ],
        header="external_id,name,email,quota,award_name,certificate",
    )
    package = build_zip(
        {
            "名单/winners.csv": table,
            "证书/explicit.pdf": PDF_BYTES,
            # "姓名 - 证书名" files: leading segment matches the winner name,
            # and one winner (顾乘翰) legitimately receives two certificates.
            "证书/顾乘翰 - ICPC Workshop - Certificate of Participation.pdf": PDF_BYTES,
            "证书/顾乘翰 - ICPC Workshop - Certificate of Achievement.pdf": PDF_BYTES,
            "证书/dzhaohong.pdf": PDF_BYTES,
            "证书/未匹配 - Someone.pdf": PDF_BYTES,
            "__MACOSX/ignore.pdf": PDF_BYTES,
            "名单/.DS_Store": b"junk",
        }
    )

    preview = post_import(event_id, "validate", "package.zip", package)
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["valid"] is True, body["errors"]
    assert body["package"]["pdf_count"] == 5
    assert body["package"]["unmatched_pdfs"] == ["未匹配 - Someone.pdf"]
    by_name = {row["name"]: row for row in body["rows"]}
    assert by_name["陈涵"]["certificate_filenames"] == ["explicit.pdf"]
    assert by_name["陈涵"]["certificate_match"] == "explicit"
    assert by_name["顾乘翰"]["certificate_filenames"] == [
        "顾乘翰 - ICPC Workshop - Certificate of Achievement.pdf",
        "顾乘翰 - ICPC Workshop - Certificate of Participation.pdf",
    ]
    assert by_name["顾乘翰"]["certificate_match"] == "auto"
    assert by_name["董昭宏"]["certificate_filenames"] == ["dzhaohong.pdf"]

    confirmed = post_import(event_id, "confirm", "package.zip", package)
    assert confirmed.status_code == 201, confirmed.text
    result = confirmed.json()
    assert result["imported"] == 3
    assert result["certificates_uploaded"] == 4
    assert result["certificates_skipped"] == ["未匹配 - Someone.pdf"]

    with Session(test_engine) as session:
        winners = dict(
            session.execute(
                select(Winner.name, Winner.id).where(Winner.event_id == event_id)
            ).all()
        )
        assert session.scalar(
            select(func.count(WinnerCertificate.id)).where(
                WinnerCertificate.winner_id.in_(winners.values())
            )
        ) == 4
        titles = session.scalars(
            select(WinnerCertificate.title).where(WinnerCertificate.winner_id == winners["顾乘翰"])
        ).all()
        assert titles == [
            "顾乘翰 - ICPC Workshop - Certificate of Achievement",
            "顾乘翰 - ICPC Workshop - Certificate of Participation",
        ]


def test_zip_package_rejects_broken_content() -> None:
    event_id = create_event()
    table = winner_csv([["张三", "zhangsan@example.com", ""]])
    # Missing referenced PDF.
    bad_ref = build_zip({"winners.csv": winner_csv([["张三", "zhangsan@example.com", "", "ghost.pdf"]], header="name,email,quota,certificate")})
    response = post_import(event_id, "validate", "a.zip", bad_ref)
    assert response.json()["valid"] is False
    assert any(error["field"] == "certificate" for error in response.json()["errors"])
    assert post_import(event_id, "confirm", "a.zip", bad_ref).status_code == 422

    # Corrupted PDF magic fails the whole package atomically.
    corrupted = build_zip({"winners.csv": table, "张三.pdf": b"not-a-pdf"})
    response = post_import(event_id, "validate", "b.zip", corrupted)
    assert response.json()["valid"] is False
    assert any("PDF" in error["message"] for error in response.json()["errors"])

    # Two tables / no table.
    two_tables = build_zip({"a.csv": table, "b.csv": table})
    assert any("只能包含一个" in error["message"] for error in post_import(event_id, "validate", "c.zip", two_tables).json()["errors"])
    no_table = build_zip({"x.pdf": PDF_BYTES})
    assert any("未找到表格" in error["message"] for error in post_import(event_id, "validate", "d.zip", no_table).json()["errors"])


def test_zero_quota_winner_cannot_redeem() -> None:
    event_id = create_event()
    # The event must be active for the redemption flow to even be reachable.
    with Session(test_engine) as session:
        from app.models import Event

        event = session.get(Event, event_id)
        event.status = EventStatus.ACTIVE
        session.commit()
    package = build_zip({"winners.csv": winner_csv([["张三", "zhangsan@example.com", ""]])})
    assert post_import(event_id, "confirm", "z.zip", package).status_code == 201
    listed = client.get(f"/api/admin/events/{event_id}/winners", headers=ADMIN).json()
    code_value = listed[0]["code"]
    assert listed[0]["quota"] == 0
    auth = {"X-Redemption-Code": code_value}

    # The code authenticates the certificates page...
    assert client.get("/api/public/certificates", headers=auth).status_code == 200

    # ...but is rejected at every redemption-flow entrance with quota_exhausted,
    # so the winner never sees a redemption page at all.
    for method, path in (
        ("post", "/api/public/code/verify"),
        ("get", "/api/public/redemption/context"),
        ("get", "/api/public/redemption/prizes"),
    ):
        response = getattr(client, method)(path, headers=auth)
        assert response.status_code == 409, (method, path, response.text)
        assert response.json()["error"]["code"] == "quota_exhausted"

    submission = client.post(
        "/api/public/redemptions",
        headers=auth,
        json={
            "contact_name": "张三",
            "contact_phone": "13800000000",
            "custom_name": "随便什么",
        },
    )
    assert submission.status_code == 409
    assert submission.json()["error"]["code"] == "quota_exhausted"


def test_certificate_only_winners_get_dedicated_notification() -> None:
    event_id = create_event()
    package = build_zip(
        {
            "winners.csv": winner_csv(
                [["张三", "zhangsan@example.com", ""], ["李四", "lisi@example.com", "100"]]
            )
        }
    )
    assert post_import(event_id, "confirm", "z.zip", package).status_code == 201

    with Session(test_engine) as session:
        jobs = session.scalars(
            select(NotificationJob).order_by(NotificationJob.winner_id, NotificationJob.id)
        ).all()
        by_winner: dict[str, list[NotificationJob]] = {}
        winners_by_id = dict(
            session.execute(select(Winner.id, Winner.name).where(Winner.event_id == event_id)).all()
        )
        for job in jobs:
            by_winner.setdefault(winners_by_id[job.winner_id], []).append(job)
        # Certificate-only winner -> certificate_issued, redeemable -> code_issued;
        # both variants queue email + webhook jobs with rendered HTML.
        zhang = by_winner["张三"]
        li = by_winner["李四"]
        assert {job.event_type for job in zhang} == {"certificate_issued"}
        assert {job.event_type for job in li} == {"code_issued"}
        assert {job.channel.value for job in zhang} == {"email", "webhook"}
        assert all(job.html_rendered and "/certificates?code=" in job.html_rendered for job in zhang if job.channel.value == "email")
        assert all("certificates_url" not in job.text_rendered for job in zhang)

    # Resending a certificate-only winner keeps the dedicated template.
    listed = client.get(f"/api/admin/events/{event_id}/winners", headers=ADMIN).json()
    cert_only_id = next(row["id"] for row in listed if row["name"] == "张三")
    response = client.post(
        f"/api/admin/winners/{cert_only_id}/notifications/resend",
        headers=ADMIN,
        json={"channels": ["email"]},
    )
    assert response.status_code == 201
    with Session(test_engine) as session:
        resent = session.scalars(
            select(NotificationJob).where(
                NotificationJob.winner_id == cert_only_id,
                NotificationJob.event_type == "certificate_issued",
            )
        ).all()
        assert len(resent) == 3  # original email + webhook plus the resend
    # The winner listing still surfaces mail/webhook statuses for this variant.
    assert all(row["email_notification_status"] == "pending" for row in listed)


def test_winner_batch_operations() -> None:
    event_id = create_event()
    other_event = create_event()
    content = winner_csv(
        [
            ["张三", "zhangsan@example.com", "100"],
            ["李四", "lisi@example.com", "200"],
            ["王五", "wangwu@example.com", "300"],
        ]
    )
    assert post_import(event_id, "confirm", "winners.csv", content).status_code == 201
    listed = client.get(f"/api/admin/events/{event_id}/winners", headers=ADMIN).json()
    ids = {row["name"]: row["id"] for row in listed}
    outsider = client.post(
        f"/api/admin/events/{other_event}/winners",
        headers=ADMIN,
        json={"name": "外人", "email": "wai@example.com", "quota": 10},
    ).json()["id"]

    # Batch award applies to every selected winner.
    response = client.post(
        f"/api/admin/events/{event_id}/winners/batch-award",
        headers=ADMIN,
        json={"ids": [ids["张三"], ids["李四"], outsider], "award_name": " 一等奖 "},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["updated"] == 2
    assert [skip["id"] for skip in body["skipped"]] == [outsider]
    listed = client.get(f"/api/admin/events/{event_id}/winners", headers=ADMIN).json()
    assert all(row["award_name"] == "一等奖" for row in listed if row["name"] != "王五")

    # Batch quota: 0 allowed, unknown ids skipped.
    response = client.post(
        f"/api/admin/events/{event_id}/winners/batch-quota",
        headers=ADMIN,
        json={"ids": [ids["张三"], 999999], "quota": 0},
    )
    assert response.json()["updated"] == 1
    assert len(response.json()["skipped"]) == 1
    listed = client.get(f"/api/admin/events/{event_id}/winners", headers=ADMIN).json()
    assert next(row for row in listed if row["name"] == "张三")["quota"] == 0

    # Batch revoke disables issued codes only (redeemed ones are skipped).
    with Session(test_engine) as session:
        code = session.scalar(
            select(RedemptionCode).where(RedemptionCode.winner_id == ids["王五"])
        )
        code.status = CodeStatus.REDEEMED
        session.commit()
    response = client.post(
        f"/api/admin/events/{event_id}/winners/batch-revoke",
        headers=ADMIN,
        json={"ids": [ids["张三"], ids["李四"], ids["王五"]]},
    )
    body = response.json()
    assert body["updated"] == 2
    assert {skip["id"] for skip in body["skipped"]} == {ids["王五"]}
    listed = client.get(f"/api/admin/events/{event_id}/winners", headers=ADMIN).json()
    status_by_name = {row["name"]: row["code_status"] for row in listed}
    assert status_by_name["张三"] == "disabled"
    assert status_by_name["李四"] == "disabled"
    assert status_by_name["王五"] == "redeemed"


def test_batch_notify_winners_queues_jobs_per_variant() -> None:
    """Batch notify mirrors the single resend: quota>0 winners get code_issued,
    quota-0 ones certificate_issued, non-issued codes are skipped. Jobs only
    land in the database here — no worker runs in tests, nothing is sent."""
    event_id = create_event()
    content = winner_csv(
        [
            ["张三", "zhangsan@example.com", "100"],
            ["李四", "lisi@example.com", ""],
            ["王五", "wangwu@example.com", "300"],
        ]
    )
    assert post_import(event_id, "confirm", "winners.csv", content).status_code == 201
    listed = client.get(f"/api/admin/events/{event_id}/winners", headers=ADMIN).json()
    ids = {row["name"]: row["id"] for row in listed}
    with Session(test_engine) as session:
        code = session.scalar(select(RedemptionCode).where(RedemptionCode.winner_id == ids["王五"]))
        code.status = CodeStatus.REDEEMED
        session.commit()

    response = client.post(
        f"/api/admin/events/{event_id}/winners/batch-notify",
        headers=ADMIN,
        json={"ids": [ids["张三"], ids["李四"], ids["王五"], 999999], "channels": ["email", "webhook"]},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    # 张三 (quota 100) -> 2 code_issued jobs; 李四 (quota 0) -> 2 certificate_issued jobs.
    assert body["queued"] == 4
    assert {skip["id"] for skip in body["skipped"]} == {ids["王五"], 999999}
    with Session(test_engine) as session:
        jobs = session.scalars(
            select(NotificationJob).where(
                NotificationJob.winner_id.in_([ids["张三"], ids["李四"]]),
                NotificationJob.status == "pending",
            )
        ).all()
        by_winner_type = {(job.winner_id, job.event_type) for job in jobs}
        assert by_winner_type == {
            (ids["张三"], "code_issued"),
            (ids["李四"], "certificate_issued"),
        }
        # 4 jobs queued by batch-notify plus the 4 pending jobs the import
        # itself created for these two winners (worker never runs in tests).
        assert len(jobs) == 8

    # Duplicate channels are rejected before anything is queued.
    dup = client.post(
        f"/api/admin/events/{event_id}/winners/batch-notify",
        headers=ADMIN,
        json={"ids": [ids["张三"]], "channels": ["email", "email"]},
    )
    assert dup.status_code == 422
