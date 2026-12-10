# Авторизация студентов через СДО КГУ (Moodle)

Документ описывает интеграцию сервиса **«Электив.ИВИТШ»** с системой дистанционного обучения Костромского государственного университета (`https://sdo.kosgos.ru`), автоматическое получение ФИО и учебной группы студента, а также защиту от подмены данных.

---

## 1. Что было сделано и какие файлы изменены

| Компонент | Файл | Что изменено |
|---|---|---|
| Настройки | [app/config.py](app/config.py), [.env](.env), [.env.example](.env.example), [README.md](README.md) | Добавлены параметры `MOODLE_URL`, `MOODLE_SERVICE`, `MOODLE_TIMEOUT`, `MOODLE_REQUIRED`, `MOODLE_STRICT_GROUP`, `MOODLE_ADMIN_TOKEN`. |
| База данных | [app/db/db.py](app/db/db.py), [app/db/repo.py](app/db/repo.py) | В таблицу `submissions` добавлены поля `moodle_user_id` и `moodle_username` (с автоматической миграцией существующей БД). Поиск и обновление заявки привязаны к `moodle_user_id`, чтобы исключить дубли при изменении написания ФИО. |
| Подписанные токены | [app/services/auth.py](app/services/auth.py) | Реализованы HMAC-подписанные токены `sdo_session_token` (cookie `elective_sdo` на 30 дней) и `sdo_ticket_token` (временный тикет на 10 минут для шага уточнения группы). |
| Клиент Moodle | [app/services/moodle.py](app/services/moodle.py) | Реализована авторизация в Moodle, извлечение ФИО и учебной группы, REST-запросы к веб-сервисам и резервный веб-разбор профиля. |
| API и схемы | [app/api/schemas.py](app/api/schemas.py), [app/api/routers/public.py](app/api/routers/public.py), [app/services/submissions.py](app/services/submissions.py) | Добавлены маршруты `/api/student/sdo-login`, `/api/student/sdo-complete`, `/api/student/me`; запись на электив в `POST /api/submissions` принудительно берёт ФИО и группу из подписанной СДО-сессии. |
| Статистика и админка | [app/services/stats.py](app/services/stats.py), [app/static/js/admin.js](app/static/js/admin.js) | В списках студентов и выгрузке CSV добавлено отображение логина СДО (`Логин СДО`). |
| Интерфейс входа | [app/templates/index.html](app/templates/index.html), [app/static/js/app.js](app/static/js/app.js), [app/static/css/style.css](app/static/css/style.css) | Форма входа заменена на логин/пароль СДО КГУ, добавлен переключатель видимости пароля, ссылка на восстановление пароля и экран подтверждения группы (если в профиле СДО её нет). |
| Тесты | [tests/test_moodle.py](tests/test_moodle.py), [tests/test_api.py](tests/test_api.py) | Покрыты разбор ФИО и групп, REST/HTML извлечение, защита от подмены ФИО, тикет уточнения группы, восстановление сессии по `/api/student/me`. |

---

## 2. Как работает вход через СДО шаг за шагом

```text
Браузер студента                  Наш сервер (FastAPI)                    СДО КГУ (Moodle)
       |                                   |                                     |
       |-- POST /api/student/sdo-login --->|                                     |
       |   {username, password}            |-- POST /login/token.php ----------->|
       |                                   |<-- {token} или ошибка --------------|
       |                                   |                                     |
       |                                   |-- core_webservice_get_site_info --->|
       |                                   |-- core_user_get_users_by_field ---->|
       |                                   |-- core_group_get_course_user_groups |
       |                                   |-- (если нужно) /user/profile.php -->|
       |                                   |                                     |
       |<-- Set-Cookie: elective_sdo ------|  (ФИО, группа, stream_id, moodle_id)|
       |    (или needs_group + sdo_ticket) |                                     |
       |                                   |                                     |
       |-- POST /api/submissions --------->|                                     |
       |   {elective_id}                   | Берёт ФИО и группу из elective_sdo  |
       |<-- 201 Created -------------------| и сохраняет заявку в SQLite         |
```

### Подробности каждого этапа

1. **Проверка логина и пароля в Moodle (`POST /login/token.php`)**
   - Сервер отправляет введённые логин и пароль напрямую в `https://sdo.kosgos.ru/login/token.php?service=moodle_mobile_app`.
   - Пароль студента **нигде не сохраняется и не логируется** — используется только в момент запроса для получения временного токена Moodle.
   - Если у конкретного пользователя отключены мобильные веб-сервисы Moodle, срабатывает резервный вход через веб-форму `/login/index.php` (с `logintoken`) и чтение страницы `/user/profile.php`.

2. **Извлечение ФИО (`extract_russian_fio`)**
   - В Moodle `fullname` часто хранится в порядке «Имя Фамилия», поэтому сервис собирает строку в каноническом порядке **`Фамилия Имя [Отчество]`** из полей `lastname`, `firstname`, `middlename`.
   - Автоматически удаляются посторонние приписки в скобках и цифры (например, `Иванов (24-ИСбо-1)` → `Иванов`), после чего имя проверяется стандартным валидатором.

3. **Извлечение учебной группы (`extract_group_from_texts`)**
   - Сервис ищет шифр вида `24-ИСбо-1` (поддерживаются 2- и 4-значные годы, разные тире/подчёркивания и регистр) последовательно в:
     1. Полях профиля пользователя (`department`, `institution`, `idnumber`, `customfields`, `description`, `address`, `city`).
     2. Группах внутри курсов (`core_group_get_course_user_groups`) — при наличии нескольких курсов выбирается наиболее часто встречающаяся группа.
     3. Названиях курсов (`core_enrol_get_users_courses`), если там однозначно фигурирует одна группа.
     4. HTML-странице профиля `/user/profile.php` (например, секция «Глобальные группы» / Cohorts).
   - Найденные год поступления и шифр программы сопоставляются с активными потоками из таблицы `streams`.
   - **Если группа найдена, но её поток сейчас не участвует в выборе** — возвращается `403` (`sdo_stream_unavailable`).
   - **Если группа в профиле СДО не заполнена вообще** (и `MOODLE_STRICT_GROUP=false`) — сервер возвращает `needs_group: true` и подписанный 10-минутный `sdo_ticket`. На экране студента отображается его подтверждённое ФИО из СДО (изменить его нельзя) и предлагается один раз указать только шифр группы (`POST /api/student/sdo-complete`).

4. **Сессия и защита от подмены (`elective_sdo` и `elective_sid`)**
   - После успешной авторизации браузер получает две `HttpOnly`, `SameSite=Lax` cookie с HMAC-подписью (`SECRET_KEY`):
     - `elective_sdo` — хранит подтверждённые `moodle_id`, `username`, `full_name`, `group_code`, `stream_id`, `course`. Благодаря ей при обновлении страницы (`F5`) метод `GET /api/student/me` восстанавливает вход даже до того, как студент выберет первый электив.
     - `elective_sid` — идентификатор текущей заявки в открытой кампании.
   - При `MOODLE_REQUIRED=true` эндпоинт `POST /api/submissions` игнорирует переданные в JSON `full_name` и `group_code` и всегда берёт их из подписанной `elective_sdo` cookie, а ручной вход `POST /api/student/login` отключён.

---

## 3. Переменные окружения СДО

- `MOODLE_URL=https://sdo.kosgos.ru` — адрес сайта Moodle.
- `MOODLE_SERVICE=moodle_mobile_app` — имя веб-сервиса Moodle для получения токена.
- `MOODLE_TIMEOUT=15` — таймаут HTTP-запросов к СДО в секундах.
- `MOODLE_REQUIRED=true` — обязательная авторизация через СДО (`false` оставляет старый ручной вход по ФИО и группе, например для локальной отладки без СДО).
- `MOODLE_STRICT_GROUP=false` — если `true`, не пускает студентов, у которых в СДО вообще не заполнена группа; если `false`, просит ввести только группу после проверки ФИО через СДО.
- `MOODLE_ADMIN_TOKEN=` — опциональный сервисный токен Moodle (если студенческий токен не видит какие-то скрытые поля профиля).

---

## 4. Особенность работы СДО КГУ с LDAP (почему вход может срабатывать нестабильно)

В СДО КГУ (`sdo.kosgos.ru`) учётные записи единого входа проверяются через **внутриуниверситетские контроллеры домена Active Directory / LDAP**:
`ldaps://dcb.kosgos.local:636`, `ldaps://dc.kosgos.local:636`, `ldaps://dcr.kosgos.local:636`.

Если сам сервер СДО КГУ временно теряет связь с контроллерами домена (или на стороне СДО ведутся работы — на самом портале `sdo.kosgos.ru` в публичной конфигурации присутствовало уведомление об обновлении системы), Moodle отвечает на запрос авторизации текстом:

> `LDAP-модуль не может подключиться ни к одному из серверов: Server: 'ldaps://dcb.kosgos.local:636' ...`

Это **не ошибка пароля** и не сбой нашего сайта — в этот момент не пускает сам сервер `sdo.kosgos.ru`. В `app/services/moodle.py` такие ответы выделены в статус `502` (`sdo_unavailable`) с понятным сообщением пользователю, чтобы не путать сбои LDAP на стороне СДО с неверным паролем (`401`).
