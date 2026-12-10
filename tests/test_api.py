"""Сквозные тесты HTTP API: студент, админ, закрытие кампании."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.services.auth import _failed_logins


@pytest.fixture
def client(tmp_path, monkeypatch):
    _failed_logins.clear()
    monkeypatch.setattr(settings, "db_path", tmp_path / "api.sqlite3")
    monkeypatch.setattr(settings, "secret_key", "test-secret")
    monkeypatch.setattr(settings, "admin_password", "secret")
    monkeypatch.setattr(settings, "moodle_required", False)
    with TestClient(app) as test_client:
        yield test_client
    _failed_logins.clear()


def _electives_for(catalog: dict, stream_id: int) -> list[dict]:
    return [elective for elective in catalog["electives"] if stream_id in elective["stream_ids"]]


def test_catalog_and_submission_flow(client: TestClient) -> None:
    catalog = client.get("/api/catalog").json()
    assert catalog["campaign"]["status"] == "open"
    assert catalog["streams"]

    stream = catalog["streams"][0]
    electives = _electives_for(catalog, stream["id"])
    assert len(electives) >= 3
    ids = [elective["id"] for elective in electives[:3]]

    empty = client.post(
        "/api/submissions",
        json={"stream_id": stream["id"], "full_name": "Иванов Иван Иванович"},
    )
    assert empty.status_code == 400
    assert empty.json()["detail"] == "choices_invalid"

    multiple = client.post(
        "/api/submissions",
        json={
            "stream_id": stream["id"],
            "full_name": "Иванов Иван Иванович",
            "priorities": ids[:2],
        },
    )
    assert multiple.status_code == 400
    assert multiple.json()["detail"] == "choices_invalid"

    created = client.post(
        "/api/submissions",
        json={
            "stream_id": stream["id"],
            "full_name": "Иванов Иван Иванович",
            "elective_id": ids[0],
        },
    )
    assert created.status_code == 201
    submission = created.json()["submission"]
    assert submission["elective"]["id"] == ids[0]
    assert [item["elective_id"] for item in submission["priorities"]] == [ids[0]]

    me = client.get("/api/submissions/me")
    assert me.status_code == 200
    assert me.json()["submission"]["full_name"] == "Иванов Иван Иванович"

    changed = client.put("/api/submissions/me", json={"elective_id": ids[1]})
    assert changed.status_code == 200
    assert changed.json()["submission"]["elective"]["id"] == ids[1]

    same_person = client.post(
        "/api/submissions",
        json={
            "stream_id": stream["id"],
            "full_name": "иванов иван иванович",
            "priorities": [ids[2]],
        },
    )
    assert same_person.status_code == 200
    assert same_person.json()["submission"]["elective"]["id"] == ids[2]

    login = client.post(
        "/api/student/login",
        json={
            "full_name": "Иванов Иван Иванович",
            "group_code": f"{stream['code']}-1",
        },
    )
    assert login.status_code == 200
    assert login.json()["submission"]["stream"]["id"] == stream["id"]

    bad_login = client.post(
        "/api/student/login",
        json={"full_name": "Иванов Иван Иванович", "group_code": "99-НЕТ-1"},
    )
    assert bad_login.status_code == 400
    assert bad_login.json()["detail"] == "group_code_invalid"

    assert client.post("/api/student/logout").status_code == 200
    assert client.get("/api/submissions/me").status_code == 404


def test_admin_flow_and_distribution(client: TestClient) -> None:
    assert client.get("/api/admin/state").status_code == 401

    bad = client.post("/api/admin/login", json={"password": "wrong"})
    assert bad.status_code == 401
    good = client.post("/api/admin/login", json={"password": "secret"})
    assert good.status_code == 200

    state = client.get("/api/admin/state").json()
    campaign_id = state["current"]["id"]
    streams = state["streams"]

    catalog = client.get("/api/catalog").json()
    names = ["Студент Первый Тестович", "Студент Второй Тестович"]
    for index, stream in enumerate(streams[:2]):
        electives = _electives_for(catalog, stream["id"])
        response = client.post(
            "/api/submissions",
            json={
                "stream_id": stream["id"],
                "full_name": names[index],
                "elective_id": electives[0]["id"],
            },
        )
        assert response.status_code == 201

    closed = client.post(f"/api/admin/campaigns/{campaign_id}/close")
    assert closed.status_code == 200
    summary = closed.json()
    assert summary["submissions"] == 2
    assert summary["assigned"] == 2
    assert summary["waitlist"] == 0

    stats = client.get(f"/api/admin/stats?campaign_id={campaign_id}")
    assert stats.status_code == 200
    payload = stats.json()
    assert payload["totals"]["submissions"] == 2
    assert payload["totals"]["assigned"] == 2
    for elective in payload["electives"]:
        assert elective["enrolled"] <= elective["capacity"]

    csv = client.get(f"/api/admin/stats.csv?campaign_id={campaign_id}")
    assert csv.status_code == 200
    assert "ФИО" in csv.text
    assert "Студент" in csv.text

    late = client.post(
        "/api/submissions",
        json={
            "stream_id": streams[0]["id"],
            "full_name": "Поздний Студент Тестович",
            "elective_id": _electives_for(catalog, streams[0]["id"])[0]["id"],
        },
    )
    assert late.status_code == 409
    assert late.json()["detail"] == "campaign_closed"


def test_campaign_crud_and_current_selection(client: TestClient) -> None:
    client.post("/api/admin/login", json={"password": "secret"})
    state = client.get("/api/admin/state").json()
    active = state["current"]
    assert active["status"] == "open"

    future = int(time.time()) + 7 * 86400
    created = client.post(
        "/api/admin/campaigns",
        json={"title": "Черновик новой кампании", "closes_at": future},
    )
    assert created.status_code == 200
    draft = created.json()
    assert draft["status"] == "draft"

    # Черновик не должен скрывать идущую кампанию.
    current = client.get("/api/admin/state").json()["current"]
    assert current["id"] == active["id"]

    patched = client.patch(
        f"/api/admin/campaigns/{draft['id']}",
        json={"title": "Обновлённый черновик", "opens_at": future - 86400},
    )
    assert patched.status_code == 200
    assert patched.json()["title"] == "Обновлённый черновик"

    # Открытую кампанию удалять нельзя.
    forbidden = client.delete(f"/api/admin/campaigns/{active['id']}")
    assert forbidden.status_code == 409
    assert forbidden.json()["detail"] == "campaign_not_draft"

    removed = client.delete(f"/api/admin/campaigns/{draft['id']}")
    assert removed.status_code == 200
    remaining = client.get("/api/admin/state").json()["campaigns"]
    assert all(item["id"] != draft["id"] for item in remaining)


def test_campaign_can_be_opened_after_closing_previous(client: TestClient) -> None:
    client.post("/api/admin/login", json={"password": "secret"})
    active = client.get("/api/admin/state").json()["current"]
    client.post(f"/api/admin/campaigns/{active['id']}/close")

    future = int(time.time()) + 7 * 86400
    draft = client.post(
        "/api/admin/campaigns",
        json={"title": "Следующая кампания", "closes_at": future},
    ).json()
    current = client.get("/api/admin/state").json()["current"]
    assert current["id"] == draft["id"]
    assert current["status"] == "draft"

    opened = client.post(f"/api/admin/campaigns/{draft['id']}/open")
    assert opened.status_code == 200
    assert opened.json()["status"] == "open"


def test_submission_by_course_and_group_code(client: TestClient) -> None:
    catalog = client.get("/api/catalog").json()
    stream = next(
        item for item in catalog["streams"] if len(_electives_for(catalog, item["id"])) >= 3
    )
    elective_id = _electives_for(catalog, stream["id"])[0]["id"]

    # Курс вычисляется из группы; номер группы в конце не влияет на поток.
    created = client.post(
        "/api/submissions",
        json={
            "course": stream["course"],
            "group_code": f"{stream['code'].lower()}-1",
            "full_name": "Петров Пётр Петрович",
            "elective_id": elective_id,
        },
    )
    assert created.status_code == 201
    submission = created.json()["submission"]
    assert submission["stream"]["id"] == stream["id"]
    assert submission["stream"]["course"] == stream["course"]
    assert submission["group_code"] == f"{stream['code']}-1"

    without_course = client.post(
        "/api/submissions",
        json={
            "group_code": f"{stream['code']}-2",
            "full_name": "Орлов Олег Олегович",
            "elective_id": elective_id,
        },
    )
    assert without_course.status_code == 201
    assert without_course.json()["submission"]["stream"]["course"] == stream["course"]

    wrong_course = 2 if stream["course"] != 2 else 3
    mismatch = client.post(
        "/api/submissions",
        json={
            "course": wrong_course,
            "group_code": stream["code"],
            "full_name": "Сидоров Сидор Сидорович",
            "elective_id": elective_id,
        },
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["detail"] == "group_code_invalid"

    malformed = client.post(
        "/api/submissions",
        json={
            "group_code": "23-ИСбо-не-номер",
            "full_name": "Сидоров Сидор Сидорович",
            "elective_id": elective_id,
        },
    )
    assert malformed.status_code == 400
    assert malformed.json()["detail"] == "group_code_invalid"


def test_full_elective_is_rejected_and_freed_spot_returns(client: TestClient) -> None:
    client.post("/api/admin/login", json={"password": "secret"})

    stream = client.post(
        "/api/admin/streams",
        json={"code": "25-ИБбо", "title": "Поток для квот", "is_active": True},
    ).json()
    assert stream["course"] == 2

    first_elective = client.post(
        "/api/admin/electives",
        json={
            "title": "Электив с одним местом",
            "capacity": 1,
            "min_capacity": 0,
            "links": [{"stream_id": stream["id"], "capacity": None}],
        },
    ).json()["elective"]
    second_elective = client.post(
        "/api/admin/electives",
        json={
            "title": "Запасной электив",
            "capacity": 5,
            "min_capacity": 0,
            "links": [{"stream_id": stream["id"], "capacity": None}],
        },
    ).json()["elective"]

    group = f"{stream['code']}-1"
    first = client.post(
        "/api/submissions",
        json={
            "group_code": group,
            "full_name": "Первый Студент Тестович",
            "elective_id": first_elective["id"],
        },
    )
    assert first.status_code == 201

    catalog = client.get("/api/catalog").json()
    item = next(e for e in catalog["electives"] if e["id"] == first_elective["id"])
    assert item["stream_data"][str(stream["id"])]["remaining"] == 0

    full = client.post(
        "/api/submissions",
        json={
            "group_code": group,
            "full_name": "Второй Студент Тестович",
            "elective_id": first_elective["id"],
        },
    )
    assert full.status_code == 409
    assert full.json()["detail"] == "elective_full"

    changed = client.put(
        "/api/submissions/me", json={"elective_id": second_elective["id"]}
    )
    assert changed.status_code == 200

    catalog = client.get("/api/catalog").json()
    item = next(e for e in catalog["electives"] if e["id"] == first_elective["id"])
    assert item["stream_data"][str(stream["id"])]["remaining"] == 1

    second = client.post(
        "/api/submissions",
        json={
            "group_code": group,
            "full_name": "Второй Студент Тестович",
            "elective_id": first_elective["id"],
        },
    )
    assert second.status_code == 201


def test_admin_crud_and_manual_assignment(client: TestClient) -> None:
    client.post("/api/admin/login", json={"password": "secret"})

    stream = client.post(
        "/api/admin/streams",
        json={"code": "25-ИСбо", "title": "Новый поток", "is_active": True},
    )
    assert stream.status_code == 200
    stream_id = stream.json()["id"]
    assert stream.json()["course"] == 2

    elective = client.post(
        "/api/admin/electives",
        json={
            "title": "Тестовый электив",
            "capacity": 1,
            "min_capacity": 0,
            "links": [{"stream_id": stream_id, "capacity": None}],
        },
    )
    assert elective.status_code == 200
    elective_id = elective.json()["elective"]["id"]

    second = client.post(
        "/api/admin/electives",
        json={
            "title": "Второй электив",
            "capacity": 5,
            "min_capacity": 0,
            "links": [{"stream_id": stream_id, "capacity": None}],
        },
    ).json()["elective"]
    first = client.post(
        "/api/submissions",
        json={
            "stream_id": stream_id,
            "full_name": "Первый Студент Тестович",
            "elective_id": elective_id,
        },
    ).json()["submission"]
    second_submission = client.post(
        "/api/submissions",
        json={
            "stream_id": stream_id,
            "full_name": "Второй Студент Тестович",
            "elective_id": second["id"],
        },
    ).json()["submission"]

    campaign_id = client.get("/api/admin/state").json()["current"]["id"]

    early = client.post(
        "/api/admin/assignments",
        json={"submission_id": second_submission["id"], "elective_id": second["id"]},
    )
    assert early.status_code == 409
    assert early.json()["detail"] == "campaign_open"

    client.post(f"/api/admin/campaigns/{campaign_id}/close")

    move = client.post(
        "/api/admin/assignments",
        json={"submission_id": second_submission["id"], "elective_id": elective_id},
    )
    assert move.status_code == 409
    assert move.json()["detail"] == "capacity_full"

    to_waitlist = client.post(
        "/api/admin/assignments",
        json={"submission_id": first["id"], "elective_id": None},
    )
    assert to_waitlist.status_code == 200

    stats = client.get(f"/api/admin/stats?campaign_id={campaign_id}").json()
    waitlist_names = [row["full_name"] for row in stats["waitlist"]]
    assert "Первый Студент Тестович" in waitlist_names


def test_default_quota_20_covers_and_open_campaign_stats(client: TestClient) -> None:
    catalog = client.get("/api/catalog").json()
    assert catalog["electives"]
    for elective in catalog["electives"]:
        assert elective["capacity"] == 20
        assert elective["image_url"].startswith("/static/img/electives/")

    stream = catalog["streams"][0]
    chosen_id = _electives_for(catalog, stream["id"])[0]["id"]
    res = client.post(
        "/api/submissions",
        json={
            "group_code": f"{stream['code']}-1",
            "full_name": "Морозов Артём Сергеевич",
            "elective_id": chosen_id,
        },
    )
    assert res.status_code == 201

    client.post("/api/admin/login", json={"password": "secret"})
    campaign_id = catalog["campaign"]["id"]

    # В открытой кампании статистика показывает живые выборы, а не кидает всех в лист ожидания.
    open_stats = client.get(f"/api/admin/stats?campaign_id={campaign_id}").json()
    assert open_stats["is_preliminary"] is True
    assert open_stats["totals"]["submissions"] == 1
    assert open_stats["totals"]["assigned"] == 1
    assert open_stats["totals"]["waitlist"] == 0
    row = next(item for item in open_stats["electives"] if item["id"] == chosen_id)
    assert row["enrolled"] == 1
    assert row["students"][0]["full_name"] == "Морозов Артём Сергеевич"

    # Нельзя удалить электив, который уже выбрали студенты в открытой кампании.
    del_used = client.delete(f"/api/admin/electives/{chosen_id}")
    assert del_used.status_code == 409
    assert del_used.json()["detail"] == "elective_in_use"


def test_stale_cookie_isolated_across_campaigns_and_campaign_reopen(client: TestClient) -> None:
    catalog = client.get("/api/catalog").json()
    stream = catalog["streams"][0]
    electives = _electives_for(catalog, stream["id"])

    first_sub = client.post(
        "/api/submissions",
        json={
            "group_code": f"{stream['code']}-1",
            "full_name": "Кузнецова Анна Павловна",
            "elective_id": electives[0]["id"],
        },
    )
    assert first_sub.status_code == 201

    client.post("/api/admin/login", json={"password": "secret"})
    first_campaign_id = catalog["campaign"]["id"]
    client.post(f"/api/admin/campaigns/{first_campaign_id}/close")

    # Создаём и открываем новую кампанию: старая cookie студента не должна править старую кампанию.
    future = int(time.time()) + 7 * 86400
    second_campaign = client.post(
        "/api/admin/campaigns",
        json={"title": "Вторая кампания", "closes_at": future},
    ).json()
    client.post(f"/api/admin/campaigns/{second_campaign['id']}/open")

    stale_update = client.put("/api/submissions/me", json={"elective_id": electives[1]["id"]})
    assert stale_update.status_code == 404
    assert client.get("/api/submissions/me").status_code == 404

    # В админке можно переключаться между кампаниями и видеть раздельные счётчики.
    state_new = client.get(f"/api/admin/state?campaign_id={second_campaign['id']}").json()
    e0_new = next(e for e in state_new["electives"] if e["id"] == electives[0]["id"])
    assert e0_new["enrolled"] == 0

    state_old = client.get(f"/api/admin/state?campaign_id={first_campaign_id}").json()
    e0_old = next(e for e in state_old["electives"] if e["id"] == electives[0]["id"])
    assert e0_old["enrolled"] == 1

    # Закрытой кампании можно продлить срок закрытия.
    extended = client.patch(
        f"/api/admin/campaigns/{first_campaign_id}",
        json={"title": "Продлённая первая", "closes_at": future + 86400},
    )
    assert extended.status_code == 200
    assert extended.json()["title"] == "Продлённая первая"


def test_admin_image_upload_and_login_rate_limit(client: TestClient) -> None:
    for _ in range(5):
        bad = client.post("/api/admin/login", json={"password": "wrong"})
        assert bad.status_code == 401
    blocked = client.post("/api/admin/login", json={"password": "secret"})
    assert blocked.status_code == 429
    assert blocked.json()["detail"] == "rate_limited"

    _failed_logins.clear()
    assert client.post("/api/admin/login", json={"password": "secret"}).status_code == 200

    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"></svg>'
    uploaded = client.post(
        "/api/admin/upload-image",
        files={"file": ("cover.svg", svg, "image/svg+xml")},
    )
    assert uploaded.status_code == 200
    assert uploaded.json()["url"].startswith("/static/img/uploads/")

    xss_svg = b'<svg><script>alert(1)</script></svg>'
    rejected = client.post(
        "/api/admin/upload-image",
        files={"file": ("bad.svg", xss_svg, "image/svg+xml")},
    )
    assert rejected.status_code == 400
    assert rejected.json()["detail"] == "image_format_invalid"
