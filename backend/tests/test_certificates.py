from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.main import app
from app.models import CodeStatus, EventStatus, RedemptionCode, Winner, WinnerCertificate
from tests.conftest import test_engine
from tests.test_phase2 import create_event


client = TestClient(app)
ADMIN = {"X-Admin-Password": "prizepass-dev-admin"}

PDF_BYTES = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF"


def create_winner(event_id: int, name: str, email: str) -> tuple[int, str]:
    response = client.post(
        f"/api/admin/events/{event_id}/winners",
        headers=ADMIN,
        json={"name": name, "email": email, "quota": 100},
    )
    assert response.status_code == 201, response.text
    winner_id = response.json()["id"]
    listed = client.get(f"/api/admin/events/{event_id}/winners", headers=ADMIN).json()
    code = next(row["code"] for row in listed if row["id"] == winner_id)
    return winner_id, code


def upload_certificate(winner_id: int, name: str = "一等奖证书.pdf", title: str | None = None, content: bytes = PDF_BYTES):
    data = {"file": (name, content, "application/pdf")}
    if title is not None:
        data["title"] = (None, title)
    return client.post(
        f"/api/admin/winners/{winner_id}/certificates",
        headers=ADMIN,
        files=data,
    )


def batch_upload(event_id: int, pattern: str, files: list[tuple[str, bytes]]):
    return client.post(
        f"/api/admin/events/{event_id}/certificates/batch",
        headers=ADMIN,
        data={"pattern": pattern},
        files=[("files", (name, content, "application/pdf")) for name, content in files],
    )


def get_code(event_id: int, winner_id: int) -> str:
    listed = client.get(f"/api/admin/events/{event_id}/winners", headers=ADMIN).json()
    return next(row["code"] for row in listed if row["id"] == winner_id)


def stored_path(storage_path: str):
    return get_settings().upload_dir / storage_path


def set_code_status(code_value: str, status: CodeStatus) -> None:
    with Session(test_engine) as session:
        code = session.scalar(select(RedemptionCode).where(RedemptionCode.code == code_value))
        code.status = status
        session.commit()


def test_certificate_endpoints_require_admin_password() -> None:
    event_id = create_event()
    winner_id, _ = create_winner(event_id, "张三", "zhangsan@example.com")
    assert client.get(f"/api/admin/winners/{winner_id}/certificates").status_code == 401
    assert (
        client.post(
            f"/api/admin/winners/{winner_id}/certificates",
            files={"file": ("a.pdf", PDF_BYTES, "application/pdf")},
        ).status_code
        == 401
    )


def test_certificate_upload_validates_pdf_magic_and_size() -> None:
    event_id = create_event()
    winner_id, _ = create_winner(event_id, "张三", "zhangsan@example.com")
    invalid = upload_certificate(winner_id, "note.txt", content=b"not a pdf at all")
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "invalid_pdf"
    oversize = upload_certificate(winner_id, "big.pdf", content=b"%PDF-" + b"0" * (10 * 1024 * 1024 + 1))
    assert oversize.status_code == 413
    assert oversize.json()["error"]["code"] == "pdf_too_large"
    assert client.get(f"/api/admin/winners/{winner_id}/certificates", headers=ADMIN).json() == []


def test_admin_upload_list_download_delete_roundtrip() -> None:
    event_id = create_event()
    winner_id, _ = create_winner(event_id, "张三", "zhangsan@example.com")
    created = upload_certificate(winner_id, "一等奖证书.pdf", title="一等奖")
    assert created.status_code == 201, created.text
    certificate = created.json()
    assert certificate["title"] == "一等奖"
    assert certificate["filename"] == "一等奖证书.pdf"
    assert certificate["byte_size"] == len(PDF_BYTES)

    # Default title falls back to the uploaded filename stem.
    second = upload_certificate(winner_id, "2026-秋季赛-获奖证明.pdf")
    assert second.status_code == 201
    assert second.json()["title"] == "2026-秋季赛-获奖证明"

    listed = client.get(f"/api/admin/winners/{winner_id}/certificates", headers=ADMIN)
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [certificate["id"], second.json()["id"]]

    # certificate_count surfaces in the winner listing for the admin table.
    winners = client.get(f"/api/admin/events/{event_id}/winners", headers=ADMIN).json()
    assert next(row for row in winners if row["id"] == winner_id)["certificate_count"] == 2

    with Session(test_engine) as session:
        rows = session.scalars(select(WinnerCertificate).where(WinnerCertificate.winner_id == winner_id)).all()
        assert all(stored_path(row.storage_path).is_file() for row in rows)
        stored_relative = next(row.storage_path for row in rows if row.id == certificate["id"])

    download = client.get(
        f"/api/admin/winners/{winner_id}/certificates/{certificate['id']}/download", headers=ADMIN
    )
    assert download.status_code == 200
    assert download.content == PDF_BYTES
    assert download.headers["content-type"] == "application/pdf"
    assert "filename*=UTF-8''" in download.headers["content-disposition"]

    deleted = client.delete(
        f"/api/admin/winners/{winner_id}/certificates/{certificate['id']}", headers=ADMIN
    )
    assert deleted.status_code == 204
    with Session(test_engine) as session:
        row = session.get(WinnerCertificate, certificate["id"])
        assert row is None
    assert not stored_path(stored_relative).is_file()

    assert (
        client.get(
            f"/api/admin/winners/{winner_id}/certificates/{certificate['id']}/download", headers=ADMIN
        ).status_code
        == 404
    )
    assert (
        client.get(f"/api/admin/winners/{winner_id}/certificates", headers=ADMIN).json()[0]["id"]
        == second.json()["id"]
    )

    # Wrong winner -> 404 even though the certificate exists.
    other_winner, _ = create_winner(event_id, "李四", "lisi@example.com")
    assert (
        client.get(
            f"/api/admin/winners/{other_winner}/certificates/{second.json()['id']}/download", headers=ADMIN
        ).status_code
        == 404
    )


def test_public_certificate_list_and_download_with_code() -> None:
    event_id = create_event()
    winner_id, code = create_winner(event_id, "张三", "zhangsan@example.com")
    other_id, _ = create_winner(event_id, "李四", "lisi@example.com")
    certificate_id = upload_certificate(winner_id, "证书.pdf").json()["id"]
    other_certificate_id = upload_certificate(other_id, "别人的证书.pdf").json()["id"]

    # No/wrong code -> 401.
    assert client.get("/api/public/certificates").status_code == 401
    wrong = {"X-Redemption-Code": "AAAAAAAAAAAA"}
    assert client.get("/api/public/certificates", headers=wrong).status_code == 401

    listed = client.get("/api/public/certificates", headers={"X-Redemption-Code": code})
    assert listed.status_code == 200
    body = listed.json()
    assert body["winner"]["name"] == "张三"
    assert [row["id"] for row in body["certificates"]] == [certificate_id]

    download = client.get(
        f"/api/public/certificates/{certificate_id}/download", headers={"X-Redemption-Code": code}
    )
    assert download.status_code == 200
    assert download.content == PDF_BYTES

    # A winner cannot fetch someone else's certificate even with a valid code.
    assert (
        client.get(
            f"/api/public/certificates/{other_certificate_id}/download",
            headers={"X-Redemption-Code": code},
        ).status_code
        == 404
    )


def test_certificates_survive_redeemed_code_but_not_revoked() -> None:
    event_id = create_event()
    winner_id, code = create_winner(event_id, "张三", "zhangsan@example.com")
    certificate_id = upload_certificate(winner_id, "证书.pdf").json()["id"]

    set_code_status(code, CodeStatus.REDEEMED)
    listed = client.get("/api/public/certificates", headers={"X-Redemption-Code": code})
    assert listed.status_code == 200
    assert (
        client.get(
            f"/api/public/certificates/{certificate_id}/download", headers={"X-Redemption-Code": code}
        ).status_code
        == 200
    )

    # Closed events must not block downloads either.
    with Session(test_engine) as session:
        from app.models import Event

        event = session.get(Event, event_id)
        event.status = EventStatus.CLOSED
        session.commit()
    assert client.get("/api/public/certificates", headers={"X-Redemption-Code": code}).status_code == 200

    set_code_status(code, CodeStatus.DISABLED)
    revoked = client.get("/api/public/certificates", headers={"X-Redemption-Code": code})
    assert revoked.status_code == 409
    assert revoked.json()["error"]["code"] == "redemption_code_disabled"


def test_update_certificate_title() -> None:
    event_id = create_event()
    winner_id, _ = create_winner(event_id, "张三", "zhangsan@example.com")
    certificate_id = upload_certificate(winner_id, "原文件名.pdf").json()["id"]
    updated = client.put(
        f"/api/admin/winners/{winner_id}/certificates/{certificate_id}",
        headers=ADMIN,
        json={"title": "  一等奖证书  "},
    )
    assert updated.status_code == 200
    assert updated.json()["title"] == "一等奖证书"
    assert updated.json()["filename"] == "原文件名.pdf"
    assert (
        client.get("/api/public/certificates", headers={"X-Redemption-Code": get_code(event_id, winner_id)})
        .json()["certificates"][0]["title"]
        == "一等奖证书"
    )
    blank = client.put(
        f"/api/admin/winners/{winner_id}/certificates/{certificate_id}",
        headers=ADMIN,
        json={"title": "   "},
    )
    assert blank.status_code == 422


def test_batch_upload_matches_winners_by_regex() -> None:
    event_id = create_event()
    external_row, _ = create_winner(event_id, "外部标识", "external@example.com")
    name_winner, _ = create_winner(event_id, "韩梅梅", "hanmeimei@example.com")
    with Session(test_engine) as session:
        row = session.get(Winner, external_row)
        row.external_id = "A001"
        session.commit()
    # Duplicate display name -> ambiguous, must be skipped rather than guessed.
    _, _ = create_winner(event_id, "韩梅梅", "hanmeimei2@example.com")

    response = batch_upload(
        event_id,
        # Capture everything before the first separator as the winner key.
        r"(.+?)[-_－].*$|(.+)",
        [
            ("A001-一等奖.pdf", PDF_BYTES),
            ("韩梅梅-冠军.pdf", PDF_BYTES),
            ("hanmeimei.pdf", PDF_BYTES),
            ("unknown-person.pdf", PDF_BYTES),
            ("张三.pdf", b"not a pdf"),
        ],
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["total"] == 5
    matched = {row["filename"]: row["winner_name"] for row in body["uploaded"]}
    # A001 hits via external_id, hanmeimei via email local part; the ambiguous
    # duplicate name is skipped, and so are unmatched or invalid files.
    assert matched == {
        "A001-一等奖.pdf": "外部标识",
        "hanmeimei.pdf": "韩梅梅",
    }
    skipped = {row["filename"] for row in body["skipped"]}
    assert skipped == {"韩梅梅-冠军.pdf", "unknown-person.pdf", "张三.pdf"}

    # Titles default to the filename stem; each file landed on its winner.
    with Session(test_engine) as session:
        rows = session.scalars(
            select(WinnerCertificate).where(
                WinnerCertificate.winner_id.in_([external_row, name_winner])
            )
        ).all()
        by_winner = {row.winner_id: row for row in rows}
        assert by_winner[external_row].title == "A001-一等奖"
        assert by_winner[name_winner].title == "hanmeimei"


def test_batch_upload_validates_pattern_and_files() -> None:
    event_id = create_event()
    winner_id, _ = create_winner(event_id, "张三", "zhangsan@example.com")
    assert batch_upload(event_id, "([invalid", [("a.pdf", PDF_BYTES)]).status_code == 422
    assert batch_upload(event_id, "   ", [("a.pdf", PDF_BYTES)]).status_code == 422
    empty = client.post(
        f"/api/admin/events/{event_id}/certificates/batch",
        headers=ADMIN,
        data={"pattern": "(.+)"},
        files=[],
    )
    assert empty.status_code == 422
    # Non-PDF content is skipped with a reason, valid files still upload.
    mixed = batch_upload(event_id, "(.+)", [("张三.pdf", PDF_BYTES), ("bad.pdf", b"nope")])
    assert mixed.status_code == 201
    assert [row["filename"] for row in mixed.json()["uploaded"]] == ["张三.pdf"]
    assert [row["filename"] for row in mixed.json()["skipped"]] == ["bad.pdf"]
    assert client.get(f"/api/admin/winners/{winner_id}/certificates", headers=ADMIN).json()


def test_redemption_context_and_redeem_available_flags() -> None:
    event_id = create_event()
    winner_id, code = create_winner(event_id, "张三", "zhangsan@example.com")
    upload_certificate(winner_id, "证书.pdf")

    # Draft events cannot reach redemption context, so activate first.
    with Session(test_engine) as session:
        from app.models import Event

        event = session.get(Event, event_id)
        event.status = EventStatus.ACTIVE
        session.commit()

    context = client.get("/api/public/redemption/context", headers={"X-Redemption-Code": code})
    assert context.status_code == 200
    assert context.json()["certificate_count"] == 1

    # Active event + issued code -> certificates page offers the redeem link.
    listed = client.get("/api/public/certificates", headers={"X-Redemption-Code": code})
    assert listed.json()["redeem_available"] is True

    # Certificate-only (quota 0) codes are never offered the redeem link.
    quota_zero = client.post(
        f"/api/admin/events/{event_id}/winners",
        headers=ADMIN,
        json={"name": "仅证书", "email": "cert-only@example.com", "quota": 0},
    ).json()["id"]
    zero_code = next(
        row["code"]
        for row in client.get(f"/api/admin/events/{event_id}/winners", headers=ADMIN).json()
        if row["id"] == quota_zero
    )
    assert (
        client.get("/api/public/certificates", headers={"X-Redemption-Code": zero_code}).json()[
            "redeem_available"
        ]
        is False
    )

    set_code_status(code, CodeStatus.REDEEMED)
    listed = client.get("/api/public/certificates", headers={"X-Redemption-Code": code})
    assert listed.json()["redeem_available"] is False
