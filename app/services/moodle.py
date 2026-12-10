"""Интеграция с СДО КГУ (Moodle): авторизация и извлечение ФИО и группы."""

from __future__ import annotations

import html as html_lib
import logging
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

import aiohttp

from app.config import settings
from app.services.common import clean_name, validate_name
from app.services.errors import ServiceError

log = logging.getLogger(__name__)

_DASHES = re.compile(r"[–—−_]+")
_PARENS = re.compile(r"\([^)]*\)")
_NON_NAME_TAIL = re.compile(r"[^А-Яа-яЁёA-Za-z\- ]+")
_GROUP_CODE_RE = re.compile(
    r"(?<![A-Za-zА-Яа-яЁё0-9])(\d{2,4})\s*-\s*([A-Za-zА-Яа-яЁё]{1,10})(?:\s*-\s*(\d{1,2}))?(?![A-Za-zА-Яа-яЁё0-9])"
)
_HTML_TAGS = re.compile(r"<[^>]+>")
_LOGIN_TOKEN_RE = re.compile(r'name=["\']logintoken["\']\s+value=["\']([^"\']+)["\']', re.I)
_PROFILE_HEADING_RE = re.compile(r"<h1[^>]*>(.*?)</h1>", re.I | re.S)
_PROFILE_DT_DD_RE = re.compile(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", re.I | re.S)
_PROFILE_USERID_RE = re.compile(r"user/profile\.php\?id=(\d+)|\"userid\":(\d+)")

_WS_DISABLED_ERRORS = {
    "enablews",
    "wsaccessnotallowed",
    "servicenotavailable",
    "accessexception",
    "invalidtoken",
}
_BAD_CREDS_ERRORS = {"invalidlogin"}


@dataclass(slots=True)
class MoodleProfile:
    """Подтверждённый профиль студента из СДО Moodle."""

    moodle_id: int
    username: str
    full_name: str
    raw_group: str | None
    matched_stream: dict[str, Any] | None
    display_group: str | None


def _strip_html(raw: str) -> str:
    text = _HTML_TAGS.sub(" ", raw or "")
    return clean_name(html_lib.unescape(text))


def _sanitize_fio_text(raw: str) -> str:
    text = _PARENS.sub(" ", raw or "")
    text = _NON_NAME_TAIL.sub(" ", text)
    return clean_name(text)


def extract_russian_fio(user: dict[str, Any], site_info: dict[str, Any]) -> str:
    """Собирает ФИО в порядке «Фамилия Имя [Отчество]» из полей Moodle."""
    lastname = _sanitize_fio_text(str(user.get("lastname") or site_info.get("lastname") or ""))
    firstname = _sanitize_fio_text(str(user.get("firstname") or site_info.get("firstname") or ""))
    middlename = _sanitize_fio_text(
        str(user.get("middlename") or site_info.get("middlename") or "")
    )

    words: list[str] = []
    seen_lower: set[str] = set()
    for part in (lastname, firstname, middlename):
        for word in part.split(" "):
            if not word:
                continue
            low = word.lower()
            if low in seen_lower:
                continue
            seen_lower.add(low)
            words.append(word)

    candidate = " ".join(words)
    if len(words) < 2:
        fallback = _sanitize_fio_text(
            str(user.get("fullname") or site_info.get("fullname") or "")
        )
        if fallback:
            candidate = fallback

    try:
        return validate_name(candidate)
    except ValueError as exc:
        raise ServiceError(
            "sdo_name_invalid",
            (
                "В профиле СДО не указаны полностью фамилия и имя. "
                "Обратитесь в деканат или техподдержку СДО."
            ),
            status=422,
        ) from exc


def _normalize_group_text(text: str) -> str:
    return _DASHES.sub("-", html_lib.unescape(text or ""))


def _to_four_digit_year(raw_year: str) -> int:
    year = int(raw_year)
    if len(raw_year) == 2:
        year += 2000
    return year


def extract_group_from_texts(
    candidates: list[str], streams: list[dict[str, Any]]
) -> tuple[dict[str, Any] | None, str | None, str | None]:
    """Ищет шифр учебной группы в текстах и сопоставляет с активными потоками."""
    stream_index: dict[tuple[int, str], dict[str, Any]] = {}
    for stream in streams:
        key = (int(stream["entry_year"]), str(stream["program"]).strip().lower())
        stream_index[key] = stream

    first_unmatched: str | None = None
    for raw_text in candidates:
        if not raw_text:
            continue
        cleaned = _normalize_group_text(raw_text)
        for match in _GROUP_CODE_RE.finditer(cleaned):
            raw_year, program, raw_num = match.groups()
            year = _to_four_digit_year(raw_year)
            if not 2000 <= year <= 2100:
                continue
            num = int(raw_num) if raw_num else None
            if num is not None and not 1 <= num <= 99:
                num = None
            stream = stream_index.get((year, program.lower()))
            if stream:
                display = f"{stream['code']}-{num}" if num is not None else str(stream["code"])
                return stream, display, None
            if first_unmatched is None:
                short_year = str(year)[-2:]
                first_unmatched = f"{short_year}-{program}" + (f"-{num}" if num else "")
    return None, None, first_unmatched


def _user_profile_candidates(user: dict[str, Any], site_info: dict[str, Any]) -> list[str]:
    candidates: list[str] = []
    for key in ("department", "institution", "idnumber", "address", "city", "description"):
        val = user.get(key)
        if val:
            candidates.append(_strip_html(str(val)))

    for cf in user.get("customfields") or []:
        if isinstance(cf, dict):
            val = cf.get("displayvalue") or cf.get("value")
            if val:
                candidates.append(_strip_html(str(val)))

    for key in ("fullname", "lastname", "firstname", "username"):
        for src in (user, site_info):
            val = src.get(key)
            if val:
                candidates.append(str(val))
    return candidates


async def _moodle_rest(
    session: aiohttp.ClientSession,
    token: str,
    wsfunction: str,
    params: dict[str, Any] | None = None,
) -> Any:
    url = f"{settings.moodle_url}/webservice/rest/server.php"
    data: dict[str, Any] = {
        "wstoken": token,
        "wsfunction": wsfunction,
        "moodlewsrestformat": "json",
    }
    if params:
        data.update(params)
    async with session.post(url, data=data) as resp:
        if resp.status >= 400:
            raise ServiceError(
                "sdo_unavailable",
                "Сервер СДО КГУ временно недоступен. Попробуйте позже.",
                status=502,
            )
        payload = await resp.json(content_type=None)
    if isinstance(payload, dict) and payload.get("exception"):
        raise RuntimeError(str(payload.get("errorcode") or payload.get("message") or "rest_error"))
    return payload


async def _fetch_course_group_candidates(
    session: aiohttp.ClientSession, token: str, userid: int
) -> list[str]:
    """Читает группы студента в курсах (core_group_get_course_user_groups) по частоте."""
    try:
        data = await _moodle_rest(
            session, token, "core_group_get_course_user_groups", {"userid": userid}
        )
    except Exception:
        return []
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        return []
    counts: Counter[str] = Counter()
    for group in groups:
        if not isinstance(group, dict):
            continue
        name = str(group.get("name") or "").strip()
        if name:
            counts[name] += 1
    return [name for name, _ in counts.most_common()]


async def _fetch_course_title_candidates(
    session: aiohttp.ClientSession,
    token: str,
    userid: int,
    streams: list[dict[str, Any]],
) -> list[str]:
    """Проверяет названия курсов, если в них однозначно фигурирует одна группа."""
    try:
        courses = await _moodle_rest(
            session, token, "core_enrol_get_users_courses", {"userid": userid}
        )
    except Exception:
        return []
    if not isinstance(courses, list):
        return []
    found: list[str] = []
    for course in courses:
        if not isinstance(course, dict):
            continue
        for field in ("shortname", "fullname"):
            text = str(course.get(field) or "")
            stream, display, _ = extract_group_from_texts([text], streams)
            if stream and display:
                found.append(display)
    unique = list(dict.fromkeys(found))
    return unique if len(unique) == 1 else []


def _parse_web_profile_html(page_html: str) -> tuple[str, int, list[str]]:
    """Извлекает ФИО, userid и текстовые поля (включая глобальные группы) со страницы профиля."""
    userid = 0
    uid_match = _PROFILE_USERID_RE.search(page_html)
    if uid_match:
        userid = int(uid_match.group(1) or uid_match.group(2) or 0)

    heading = ""
    h1_match = _PROFILE_HEADING_RE.search(page_html)
    if h1_match:
        heading = _strip_html(h1_match.group(1))

    candidates: list[str] = []
    for dt_raw, dd_raw in _PROFILE_DT_DD_RE.findall(page_html):
        dt_text = _strip_html(dt_raw)
        dd_text = _strip_html(dd_raw)
        if dd_text:
            candidates.append(f"{dt_text}: {dd_text}")
            candidates.append(dd_text)
    if heading:
        candidates.append(heading)
    return heading, userid, candidates


async def _web_login_and_profile(
    session: aiohttp.ClientSession, username: str, password: str
) -> tuple[str, int, list[str]]:
    """Резервный вход через веб-форму /login/index.php и чтение /user/profile.php."""
    login_url = f"{settings.moodle_url}/login/index.php"
    async with session.get(login_url) as resp:
        if resp.status >= 400:
            raise ServiceError(
                "sdo_unavailable",
                "Сервер СДО КГУ временно недоступен. Попробуйте позже.",
                status=502,
            )
        login_html = await resp.text()

    token_match = _LOGIN_TOKEN_RE.search(login_html)
    form_data: dict[str, str] = {"username": username, "password": password}
    if token_match:
        form_data["logintoken"] = token_match.group(1)

    async with session.post(login_url, data=form_data, allow_redirects=True) as resp:
        after_html = await resp.text()
        final_url = str(resp.url)

    if "/login/index.php" in final_url or "loginerrors" in after_html.lower():
        raise ServiceError(
            "sdo_invalid_credentials",
            "Неверный логин или пароль СДО КГУ",
            status=401,
        )

    profile_url = f"{settings.moodle_url}/user/profile.php"
    async with session.get(profile_url, allow_redirects=True) as resp:
        if resp.status >= 400 or "/login/index.php" in str(resp.url):
            raise ServiceError(
                "sdo_unavailable",
                "Не удалось прочитать профиль в СДО КГУ.",
                status=502,
            )
        profile_html = await resp.text()

    return _parse_web_profile_html(profile_html)


async def authenticate_moodle(
    username: str, password: str, active_streams: list[dict[str, Any]]
) -> MoodleProfile:
    """Авторизует студента в СДО КГУ и извлекает подтверждённые ФИО и группу."""
    clean_user = (username or "").strip()
    if not clean_user or not password:
        raise ServiceError("sdo_credentials_required", "Введите логин и пароль СДО КГУ")

    timeout = aiohttp.ClientTimeout(total=settings.moodle_timeout)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            token_url = f"{settings.moodle_url}/login/token.php"
            async with session.post(
                token_url,
                data={
                    "username": clean_user,
                    "password": password,
                    "service": settings.moodle_service,
                },
            ) as resp:
                if resp.status >= 400:
                    raise ServiceError(
                        "sdo_unavailable",
                        "Сервер СДО КГУ временно недоступен. Попробуйте позже.",
                        status=502,
                    )
                token_data = await resp.json(content_type=None)

            if not isinstance(token_data, dict):
                raise ServiceError(
                    "sdo_unavailable",
                    "Некорректный ответ СДО КГУ. Попробуйте позже.",
                    status=502,
                )

            token = str(token_data.get("token") or "")
            error_code = str(token_data.get("errorcode") or "")

            if not token:
                if error_code in _BAD_CREDS_ERRORS:
                    raise ServiceError(
                        "sdo_invalid_credentials",
                        "Неверный логин или пароль СДО КГУ",
                        status=401,
                    )
                if error_code in _WS_DISABLED_ERRORS or not error_code:
                    heading, uid, html_candidates = await _web_login_and_profile(
                        session, clean_user, password
                    )
                    full_name = extract_russian_fio({"fullname": heading}, {})
                    stream, display_group, unmatched = extract_group_from_texts(
                        html_candidates, active_streams
                    )
                    return MoodleProfile(
                        moodle_id=uid,
                        username=clean_user,
                        full_name=full_name,
                        raw_group=display_group or unmatched,
                        matched_stream=stream,
                        display_group=display_group,
                    )
                raw_err = str(token_data.get("error") or "")
                low_err = f"{error_code} {raw_err}".lower()
                if any(
                    marker in low_err
                    for marker in ("ldap", "не может подключиться", "maintenance", "обновление")
                ):
                    raise ServiceError(
                        "sdo_unavailable",
                        (
                            "Сервер СДО КГУ временно не может проверить вход "
                            "(сбой LDAP на стороне СДО). Попробуйте повторить через минуту."
                        ),
                        status=502,
                    )
                raise ServiceError(
                    "sdo_invalid_credentials",
                    raw_err or "Не удалось войти через СДО КГУ",
                    status=401,
                )

            # Успешный мобильный/REST токен
            site_info = await _moodle_rest(session, token, "core_webservice_get_site_info")
            if not isinstance(site_info, dict) or not site_info.get("userid"):
                raise ServiceError("sdo_unavailable", "Не удалось получить профиль СДО", status=502)

            userid = int(site_info["userid"])
            resolved_username = str(site_info.get("username") or clean_user)

            user_record: dict[str, Any] = {}
            for lookup_token in (token, settings.moodle_admin_token.strip()):
                if not lookup_token:
                    continue
                try:
                    users = await _moodle_rest(
                        session,
                        lookup_token,
                        "core_user_get_users_by_field",
                        {"field": "id", "values[0]": userid},
                    )
                    if isinstance(users, list) and users and isinstance(users[0], dict):
                        user_record = {**user_record, **users[0]}
                        break
                except Exception:
                    continue

            full_name = extract_russian_fio(user_record, site_info)

            candidates = _user_profile_candidates(user_record, site_info)
            stream, display_group, unmatched = extract_group_from_texts(candidates, active_streams)

            if not stream:
                group_candidates = await _fetch_course_group_candidates(session, token, userid)
                stream, display_group, unmatched2 = extract_group_from_texts(
                    group_candidates, active_streams
                )
                unmatched = unmatched or unmatched2

            if not stream:
                course_candidates = await _fetch_course_title_candidates(
                    session, token, userid, active_streams
                )
                stream, display_group, unmatched3 = extract_group_from_texts(
                    course_candidates, active_streams
                )
                unmatched = unmatched or unmatched3

            if not stream:
                try:
                    _, _, html_candidates = await _web_login_and_profile(
                        session, clean_user, password
                    )
                    stream, display_group, unmatched4 = extract_group_from_texts(
                        html_candidates, active_streams
                    )
                    unmatched = unmatched or unmatched4
                except ServiceError:
                    raise
                except Exception:
                    pass

            return MoodleProfile(
                moodle_id=userid,
                username=resolved_username,
                full_name=full_name,
                raw_group=display_group or unmatched,
                matched_stream=stream,
                display_group=display_group,
            )
    except ServiceError:
        raise
    except (aiohttp.ClientError, TimeoutError) as exc:
        log.warning("ошибка соединения с СДО %s: %s", settings.moodle_url, exc)
        raise ServiceError(
            "sdo_unavailable",
            "Сервер СДО КГУ временно недоступен. Попробуйте позже.",
            status=502,
        ) from exc
