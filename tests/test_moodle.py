"""Тесты интеграции с СДО КГУ (Moodle): извлечение ФИО и группы, защита заявок."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services.errors import ServiceError
from app.services.moodle import (
    MoodleProfile,
    _parse_web_profile_html,
    authenticate_moodle,
    extract_group_from_texts,
    extract_russian_fio,
)


@pytest.fixture
def sdo_client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "sdo.sqlite3")
    monkeypatch.setattr(settings, "secret_key", "test-secret")
    monkeypatch.setattr(settings, "admin_password", "secret")
    monkeypatch.setattr(settings, "moodle_required", True)
    monkeypatch.setattr(settings, "moodle_strict_group", False)
    with TestClient(app) as client:
        yield client


def test_extract_russian_fio_and_parentheses() -> None:
    fio = extract_russian_fio(
        {"firstname": "Иван Иванович", "lastname": "Иванов (24-ИСбо-1)"},
        {"fullname": "Иван Иванов"},
    )
    assert fio == "Иванов Иван Иванович"

    fio_fallback = extract_russian_fio({}, {"fullname": "Петров Пётр"})
    assert fio_fallback == "Петров Пётр"

    with pytest.raises(ServiceError) as exc:
        extract_russian_fio({"firstname": "Admin"}, {"fullname": "Admin"})
    assert exc.value.code == "sdo_name_invalid"


def test_extract_group_from_texts() -> None:
    streams = [
        {"id": 1, "code": "24-ИСбо", "entry_year": 2024, "program": "ИСбо"},
        {"id": 2, "code": "23-ИБбо", "entry_year": 2023, "program": "ИБбо"},
    ]

    stream, display, unmatched = extract_group_from_texts(
        ["Институт ИТ", "Группа: 2024—исбо_2"], streams
    )
    assert stream is not None
    assert stream["id"] == 1
    assert display == "24-ИСбо-2"
    assert unmatched is None

    stream2, display2, unmatched2 = extract_group_from_texts(
        ["Студент группы 22-ПМбо-1"], streams
    )
    assert stream2 is None
    assert display2 is None
    assert unmatched2 == "22-ПМбо-1"


def test_parse_web_profile_html_cohorts() -> None:
    html = """
    <html><body>
      <h1>Иван Петров</h1>
      <a href="https://sdo.kosgos.ru/user/profile.php?id=421">Профиль</a>
      <dl>
        <dt>Глобальные группы</dt>
        <dd>24-ИСбо-1, ИВИТШ</dd>
      </dl>
    </body></html>
    """
    heading, uid, candidates = _parse_web_profile_html(html)
    assert heading == "Иван Петров"
    assert uid == 421
    assert any("24-ИСбо-1" in c for c in candidates)


async def test_authenticate_moodle_rest_mock(monkeypatch) -> None:
    class FakeResp:
        def __init__(self, status: int, data, url: str = ""):
            self.status = status
            self._data = data
            self.url = url

        async def json(self, content_type=None):
            return self._data

        async def text(self):
            return self._data if isinstance(self._data, str) else ""

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class FakeSession:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def post(self, url, data=None, **kwargs):
            if url.endswith("/login/token.php"):
                if data["password"] == "bad":
                    return FakeResp(200, {"errorcode": "invalidlogin", "error": "Invalid login"})
                return FakeResp(200, {"token": "tok-123"})
            ws = data.get("wsfunction")
            if ws == "core_webservice_get_site_info":
                return FakeResp(
                    200,
                    {
                        "userid": 777,
                        "username": "s_ivanov",
                        "firstname": "Иван Сергеевич",
                        "lastname": "Иванов",
                        "fullname": "Иван Иванов",
                    },
                )
            if ws == "core_user_get_users_by_field":
                return FakeResp(
                    200,
                    [
                        {
                            "id": 777,
                            "username": "s_ivanov",
                            "firstname": "Иван Сергеевич",
                            "lastname": "Иванов",
                            "department": "24-ИСбо-1",
                        }
                    ],
                )
            return FakeResp(200, {})

    monkeypatch.setattr("app.services.moodle.aiohttp.ClientSession", FakeSession)

    streams = [{"id": 1, "code": "24-ИСбо", "entry_year": 2024, "program": "ИСбо"}]
    profile = await authenticate_moodle("s_ivanov", "secret", streams)
    assert profile.moodle_id == 777
    assert profile.username == "s_ivanov"
    assert profile.full_name == "Иванов Иван Сергеевич"
    assert profile.matched_stream is not None
    assert profile.display_group == "24-ИСбо-1"

    with pytest.raises(ServiceError) as bad_exc:
        await authenticate_moodle("s_ivanov", "bad", streams)
    assert bad_exc.value.status == 401
    assert bad_exc.value.code == "sdo_invalid_credentials"


def test_sdo_login_session_persistence_and_spoof_protection(
    sdo_client: TestClient, monkeypatch
) -> None:
    catalog = sdo_client.get("/api/catalog").json()
    assert catalog["auth_mode"] == "sdo"
    stream = next(s for s in catalog["streams"] if s["code"] == "24-ИСбо")
    elective_id = next(
        e["id"] for e in catalog["electives"] if stream["id"] in e["stream_ids"]
    )

    # Без авторизации через СДО нельзя ни войти вручную, ни отправить заявку.
    unauth = sdo_client.post(
        "/api/submissions",
        json={
            "stream_id": stream["id"],
            "full_name": "Подменный Студент Тестович",
            "elective_id": elective_id,
        },
    )
    assert unauth.status_code == 401
    assert unauth.json()["detail"] == "sdo_auth_required"

    manual_login = sdo_client.post(
        "/api/student/login",
        json={"full_name": "Иванов Иван", "group_code": "24-ИСбо-1"},
    )
    assert manual_login.status_code == 401
    assert manual_login.json()["detail"] == "sdo_auth_required"

    async def fake_auth(username: str, password: str, streams: list[dict]) -> MoodleProfile:
        matched = next(s for s in streams if s["code"] == "24-ИСбо")
        return MoodleProfile(
            moodle_id=9001,
            username=username,
            full_name="Смирнов Алексей Дмитриевич",
            raw_group="24-ИСбо-2",
            matched_stream=matched,
            display_group="24-ИСбо-2",
        )

    monkeypatch.setattr("app.api.routers.public.authenticate_moodle", fake_auth)

    login = sdo_client.post(
        "/api/student/sdo-login",
        json={"username": "asmirnov", "password": "pass"},
    )
    assert login.status_code == 200
    body = login.json()
    assert body["needs_group"] is False
    assert body["student"]["full_name"] == "Смирнов Алексей Дмитриевич"
    assert body["student"]["group_code"] == "24-ИСбо-2"
    assert body["submission"] is None

    # Даже до выбора курса GET /api/student/me восстанавливает сессию при F5.
    me_before = sdo_client.get("/api/student/me")
    assert me_before.status_code == 200
    assert me_before.json()["student"]["full_name"] == "Смирнов Алексей Дмитриевич"
    assert me_before.json()["submission"] is None

    # Попытка подменить ФИО в POST /api/submissions игнорируется — берутся данные из СДО-cookie.
    created = sdo_client.post(
        "/api/submissions",
        json={
            "stream_id": stream["id"],
            "full_name": "Хакер Чужой Студент",
            "group_code": "23-ИБбо-1",
            "elective_id": elective_id,
        },
    )
    assert created.status_code == 201
    sub = created.json()["submission"]
    assert sub["full_name"] == "Смирнов Алексей Дмитриевич"
    assert sub["group_code"] == "24-ИСбо-2"

    # В статистике админки виден логин СДО.
    sdo_client.post("/api/admin/login", json={"password": "secret"})
    stats = sdo_client.get(f"/api/admin/stats?campaign_id={catalog['campaign']['id']}").json()
    chosen_row = next(e for e in stats["electives"] if e["id"] == elective_id)
    assert chosen_row["students"][0]["moodle_username"] == "asmirnov"


def test_sdo_needs_group_ticket_and_unmatched_stream(
    sdo_client: TestClient, monkeypatch
) -> None:
    async def auth_no_group(username: str, password: str, streams: list[dict]) -> MoodleProfile:
        return MoodleProfile(
            moodle_id=555,
            username="nogroup",
            full_name="Орлова Мария Ивановна",
            raw_group=None,
            matched_stream=None,
            display_group=None,
        )

    monkeypatch.setattr("app.api.routers.public.authenticate_moodle", auth_no_group)
    res = sdo_client.post(
        "/api/student/sdo-login",
        json={"username": "nogroup", "password": "pw"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["needs_group"] is True
    assert data["full_name"] == "Орлова Мария Ивановна"

    done = sdo_client.post(
        "/api/student/sdo-complete",
        json={"sdo_ticket": data["sdo_ticket"], "group_code": "24-ИСбо-1"},
    )
    assert done.status_code == 200
    assert done.json()["student"]["full_name"] == "Орлова Мария Ивановна"
    assert done.json()["student"]["group_code"] == "24-ИСбо-1"

    async def auth_wrong_stream(username: str, password: str, streams: list[dict]) -> MoodleProfile:
        return MoodleProfile(
            moodle_id=556,
            username="other",
            full_name="Волков Денис Олегович",
            raw_group="20-ЭКбо-1",
            matched_stream=None,
            display_group=None,
        )

    monkeypatch.setattr("app.api.routers.public.authenticate_moodle", auth_wrong_stream)
    bad_stream = sdo_client.post(
        "/api/student/sdo-login",
        json={"username": "other", "password": "pw"},
    )
    assert bad_stream.status_code == 403
    assert bad_stream.json()["detail"] == "sdo_stream_unavailable"
