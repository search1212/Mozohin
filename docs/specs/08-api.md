# HTTP API

Базовый префикс: `/api`. Формат — JSON, ошибки — `{"detail": "код_ошибки"}`.
Студенческие методы работают с cookie `elective_sid`, админские — с `admin_session`.

## Публичные

### GET `/api/catalog`

Каталог для главной страницы.

```json
{
  "campaign": {
    "id": 1, "title": "Выбор элективов 2026/2027",
    "status": "open", "opens_at": 1762000000, "closes_at": 1764000000
  },
  "streams": [
    { "id": 1, "code": "23-ИСбо", "title": "Информационные системы, бакалавриат", "course": 4 }
  ],
  "electives": [
    {
      "id": 1, "title": "Python для искусственного интеллекта",
      "short_description": "...", "description": "...",
      "teacher": "Майоров Александр Алексеевич", "teacher_bio": "...",
      "capacity": 30, "min_capacity": 10,
      "stream_ids": [1, 2],
      "stream_data": {
        "1": { "limit": 30, "enrolled": 12, "remaining": 18 }
      }
    }
  ]
}
```

Пока кампания открыта, `enrolled` — число текущих выборов студентов, а не результат
распределения. Клиент не показывает карточки с `remaining = 0`, кроме уже выбранного
студентом электива. После закрытия кампании считаются назначения.

### POST `/api/student/login`

```json
{ "full_name": "Иванов Иван Иванович", "group_code": "23-ИСбо-1" }
```

- `200` — `{ "submission": {...} }` или `{ "submission": null }`, если заявки ещё нет;
- при найденной заявке выставляется cookie `elective_sid`;
- `400` — `group_code_invalid`, `name_invalid`.

### POST `/api/student/logout`

Удаляет cookie `elective_sid`.

### POST `/api/submissions`

```json
{
  "group_code": "23-ИСбо-1",
  "full_name": "Иванов Иван Иванович",
  "elective_id": 3
}
```

Можно передать `stream_id` вместо `group_code` — старый формат поддержан. Поле
`priorities` с одним элементом также принимается для совместимости.

- `201` — заявка создана, выставляется cookie;
- `200` — заявка существовала и обновлена;
- `400` — `stream_required`, `group_code_invalid`, `name_invalid`, `choices_invalid`,
  `elective_unavailable`;
- `409` — `elective_full`, `campaign_closed`.

Ответ:

```json
{
  "submission": {
    "id": 7, "full_name": "Иванов Иван Иванович",
    "group_code": "23-ИСбо-1",
    "stream": { "id": 1, "code": "23-ИСбо", "course": 4 },
    "elective": { "id": 3, "title": "Социальные медиа" },
    "priorities": [
      { "priority": 1, "elective_id": 3, "title": "Социальные медиа" }
    ]
  }
}
```

### GET `/api/submissions/me`

- `200` — текущая заявка;
- `404` — заявки нет;
- `409 campaign_closed` — кампания закрыта (заявка в ответе всё равно отдаётся полем `submission`).

### PUT `/api/submissions/me`

```json
{ "elective_id": 5 }
```

- `200` — обновлено; `409 campaign_closed`, `409 elective_full`; `400 choices_invalid`.

### GET `/api/result/me`

- `200` — `{ "status": "assigned" | "waitlist", "elective": {...} | null, "priority": 1 }`;
- `404` — результата нет (кампания ещё открыта или распределение не запускалось).

## Админские

Все требуют `admin_session`, иначе `401 unauthorized`.

| Метод | Путь | Назначение |
|---|---|---|
| POST | `/api/admin/login` | вход по паролю |
| POST | `/api/admin/logout` | выход |
| GET | `/api/admin/state` | кампании, потоки, элективы, статистика в одном ответе |
| POST | `/api/admin/campaigns` | создать кампанию |
| PATCH | `/api/admin/campaigns/{id}` | изменить название/сроки |
| DELETE | `/api/admin/campaigns/{id}` | удалить (только черновик) |
| POST | `/api/admin/campaigns/{id}/open` | открыть |
| POST | `/api/admin/campaigns/{id}/close` | закрыть и распределить |
| GET | `/api/admin/streams` | список потоков |
| POST | `/api/admin/streams` | создать поток |
| PATCH | `/api/admin/streams/{id}` | изменить |
| DELETE | `/api/admin/streams/{id}` | удалить (только без заявок) |
| GET | `/api/admin/electives` | список элективов |
| POST | `/api/admin/electives` | создать |
| PATCH | `/api/admin/electives/{id}` | изменить |
| DELETE | `/api/admin/electives/{id}` | удалить (только без назначений) |
| POST | `/api/admin/electives/{id}/streams` | заменить привязки: `{ "links": [{"stream_id": 1}] }` (квоты по потокам не используются) |
| POST | `/api/admin/import/preview` | разбор текста |
| POST | `/api/admin/import/save` | сохранение черновика |
| GET | `/api/admin/stats?campaign_id=1` | статистика распределения |
| GET | `/api/admin/stats.csv?campaign_id=1` | CSV |
| POST | `/api/admin/assignments` | ручное перераспределение |

### POST `/api/admin/assignments`

```json
{ "submission_id": 7, "elective_id": 3, "force_priority": 1 }
```

`elective_id: null` — лист ожидания. Ответ — обновлённая статистика по заявке.
Ошибки: `404 submission_not_found`, `409 capacity_full`, `409 campaign_open`
(перераспределять можно после закрытия кампании).

## Служебное

- `GET /healthz` → `{"status": "ok"}`.
- Логи: `logging`, уровень из `LOG_LEVEL`.
- Время в JSON — Unix timestamp, форматирование на клиенте.
