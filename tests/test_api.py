"""Сквозные тесты HTTP API: студент, админ, закрытие кампании."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_path", tmp_path / "api.sqlite3")
    monkeypatch.setattr(settings, "secret_key", "test-secret")
    monkeypatch.setattr(settings, "admin_password", "secret")
    with TestClient(app) as test_client:
        yield test_client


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

    short = client.post(
        "/api/submissions",
        json={
            "stream_id": stream["id"],
            "full_name": "Иванов Иван Иванович",
            "priorities": ids[:2],
        },
    )
    assert short.status_code == 400
    assert short.json()["detail"] == "choices_invalid"

    duplicated = client.post(
        "/api/submissions",
        json={
            "stream_id": stream["id"],
            "full_name": "Иванов Иван Иванович",
            "priorities": [ids[0], ids[0], ids[1]],
        },
    )
    assert duplicated.status_code == 400

    created = client.post(
        "/api/submissions",
        json={"stream_id": stream["id"], "full_name": "Иванов Иван Иванович", "priorities": ids},
    )
    assert created.status_code == 201
    submission = created.json()["submission"]
    assert [item["elective_id"] for item in submission["priorities"]] == ids

    me = client.get("/api/submissions/me")
    assert me.status_code == 200
    assert me.json()["submission"]["full_name"] == "Иванов Иван Иванович"

    reordered = client.put("/api/submissions/me", json={"priorities": ids[::-1]})
    assert reordered.status_code == 200
    assert [item["elective_id"] for item in reordered.json()["submission"]["priorities"]] == ids[
        ::-1
    ]

    same_person = client.post(
        "/api/submissions",
        json={"stream_id": stream["id"], "full_name": "иванов иван иванович", "priorities": ids},
    )
    assert same_person.status_code == 200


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
        ids = [elective["id"] for elective in electives[:3]]
        response = client.post(
            "/api/submissions",
            json={
                "stream_id": stream["id"],
                "full_name": names[index],
                "priorities": ids,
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
            "priorities": [e["id"] for e in _electives_for(catalog, streams[0]["id"])[:3]],
        },
    )
    assert late.status_code == 409
    assert late.json()["detail"] == "campaign_closed"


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
    third = client.post(
        "/api/admin/electives",
        json={
            "title": "Третий электив",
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
            "priorities": [elective_id, second["id"], third["id"]],
        },
    ).json()["submission"]
    second_submission = client.post(
        "/api/submissions",
        json={
            "stream_id": stream_id,
            "full_name": "Второй Студент Тестович",
            "priorities": [elective_id, second["id"], third["id"]],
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
