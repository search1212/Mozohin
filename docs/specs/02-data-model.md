# Модель данных

СУБД: SQLite. Время хранится целым числом — Unix timestamp, секунды.
Все запросы — параметризованные, только в `app/db/repo.py`.

## streams — потоки студентов

| Поле | Тип | Описание |
|---|---|---|
| id | INTEGER PK | |
| code | TEXT UNIQUE NOT NULL | код группы, `23-ИСбо` |
| entry_year | INTEGER NOT NULL | год поступления |
| program | TEXT NOT NULL | программа, `ИСбо` |
| title | TEXT NOT NULL DEFAULT '' | расшифровка для интерфейса |
| is_active | INTEGER NOT NULL DEFAULT 1 | скрытые потоки не показываются студентам |
| created_at | INTEGER NOT NULL | |

Курс не хранится: он вычисляется из `entry_year` и текущего учебного года.

## electives — элективы

| Поле | Тип | Описание |
|---|---|---|
| id | INTEGER PK | |
| title | TEXT NOT NULL | название |
| short_description | TEXT NOT NULL DEFAULT '' | 1–2 предложения для карточки |
| description | TEXT NOT NULL DEFAULT '' | полное описание, абзацы и список тем через переводы строк |
| teacher | TEXT NOT NULL DEFAULT '' | ФИО преподавателя |
| teacher_bio | TEXT NOT NULL DEFAULT '' | описание преподавателя |
| capacity | INTEGER NOT NULL DEFAULT 30 | вместимость по умолчанию |
| min_capacity | INTEGER NOT NULL DEFAULT 0 | минимальный набор; ниже — электив отменяется |
| is_active | INTEGER NOT NULL DEFAULT 1 | неактивные не попадают в форму выбора |
| notes | TEXT NOT NULL DEFAULT '' | служебная заметка администратора |
| sort_order | INTEGER NOT NULL DEFAULT 0 | порядок в каталоге |
| created_at | INTEGER NOT NULL | |

## elective_streams — привязка элективов к потокам

| Поле | Тип | Описание |
|---|---|---|
| elective_id | INTEGER FK | ON DELETE CASCADE |
| stream_id | INTEGER FK | ON DELETE CASCADE |
| capacity | INTEGER NULL | переопределение вместимости для потока; NULL — общая вместимость электива |

Пара `(elective_id, stream_id)` — первичный ключ.

## campaigns — кампании выбора

| Поле | Тип | Описание |
|---|---|---|
| id | INTEGER PK | |
| title | TEXT NOT NULL | например `Выбор элективов 2026/2027` |
| opens_at | INTEGER NOT NULL | начало приёма выбора |
| closes_at | INTEGER NOT NULL | плановое закрытие |
| status | TEXT NOT NULL | `draft` / `open` / `closed` |
| created_at | INTEGER NOT NULL | |
| closed_at | INTEGER NULL | фактическое закрытие |

## submissions — заявки студентов

| Поле | Тип | Описание |
|---|---|---|
| id | INTEGER PK | |
| campaign_id | INTEGER FK | ON DELETE CASCADE |
| stream_id | INTEGER FK | |
| full_name | TEXT NOT NULL | ФИО как ввёл студент |
| normalized_name | TEXT NOT NULL | нижний регистр, `ё`→`е`, схлопнутые пробелы |
| group_code | TEXT NOT NULL DEFAULT '' | группа студента, например `23-ИСбо-1` |
| created_at | INTEGER NOT NULL | используется как тай-брейк |
| updated_at | INTEGER NOT NULL | |

Уникальность: `(campaign_id, stream_id, normalized_name)` — повторная отправка обновляет заявку.

## priorities — выбранный электив

Таблица сохранена ради совместимости схемы, но теперь хранит одну строку на заявку:
выбранный электив с `priority = 1`.

| Поле | Тип | Описание |
|---|---|---|
| id | INTEGER PK | |
| submission_id | INTEGER FK | ON DELETE CASCADE |
| elective_id | INTEGER FK | выбранный электив |
| priority | INTEGER | всегда `1` |

Уникальность: `(submission_id, priority)` и `(submission_id, elective_id)`.
Число текущих выборов (`priority = 1`) — источник правды для свободных мест до закрытия
кампании; после закрытия — `assignments`.

## assignments — результат распределения

| Поле | Тип | Описание |
|---|---|---|
| id | INTEGER PK | |
| campaign_id | INTEGER FK | ON DELETE CASCADE |
| submission_id | INTEGER FK UNIQUE | ON DELETE CASCADE |
| elective_id | INTEGER FK NULL | NULL — лист ожидания |
| priority | INTEGER NULL | `1` для автоназначения, `NULL` для листа ожидания |
| status | TEXT NOT NULL | `assigned` / `waitlist` |
| is_manual | INTEGER NOT NULL DEFAULT 0 | 1 — зафиксировано администратором |
| created_at | INTEGER NOT NULL | |

## distribution_runs — журнал запусков распределения

| Поле | Тип | Описание |
|---|---|---|
| id | INTEGER PK | |
| campaign_id | INTEGER FK | ON DELETE CASCADE |
| created_at | INTEGER NOT NULL | |
| summary | TEXT NOT NULL | JSON: счётчики, отменённые элективы, лист ожидания |

## import_batches — журнал ИИ-импорта

| Поле | Тип | Описание |
|---|---|---|
| id | INTEGER PK | |
| source_text | TEXT NOT NULL | исходный текст администратора |
| model | TEXT NOT NULL DEFAULT '' | модель, которая разбирала текст |
| raw_response | TEXT NOT NULL DEFAULT '' | сырой ответ модели |
| created_at | INTEGER NOT NULL | |

## app_meta — служебные флаги

| Поле | Тип | Описание |
|---|---|---|
| key | TEXT PK | имя флага |
| value | TEXT NOT NULL | значение |

`seed_version` — версия набора стартовых данных. После первого заполнения повторный сид
пропускается, поэтому удалённые администратором элективы не возвращаются при рестарте.

## Индексы

- `idx_submissions_campaign` — `(campaign_id, stream_id)`
- `idx_priorities_elective` — `(elective_id)`
- `idx_assignments_campaign` — `(campaign_id, elective_id)`

## Правила целостности

1. Удаление электива каскадно снимает привязки к потокам и приоритеты заявок.
2. Удаление кампании каскадно удаляет заявки, приоритеты и результаты.
3. `capacity >= 0`, `min_capacity >= 0`, `min_capacity <= capacity`.
4. При закрытии кампании приоритеты заявок замораживаются на уровне API.
