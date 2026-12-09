/* Главная страница: вход по ФИО и группе, каталог и выбор одного электива. */
(() => {
    'use strict';

    let data = JSON.parse(document.getElementById('catalog-data').textContent);
    const byId = (id) => document.getElementById(id);
    const modal = byId('elective-dialog');

    const state = {
        student: null,
        current: null,
        streamId: null,
        course: null,
        closed: !data.campaign || data.campaign.status !== 'open',
        modalElectiveId: null,
        busy: false,
    };

    const plural = (n, one, few, many) => {
        const mod10 = n % 10;
        const mod100 = n % 100;
        if (mod10 === 1 && mod100 !== 11) return one;
        if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
        return many;
    };

    /* ------------------------------------------------------------- сообщения */

    let flashTimer = null;

    function flash(message, kind) {
        const box = byId('toast');
        if (!box) return;
        box.textContent = message;
        box.classList.toggle('toast-error', kind === 'error');
        box.classList.add('show');
        if (flashTimer) clearTimeout(flashTimer);
        flashTimer = setTimeout(() => box.classList.remove('show'), 3200);
    }

    function errorText(code) {
        const map = {
            stream_required: 'Выберите группу',
            group_code_invalid: 'Группа не найдена: проверьте формат, например 23-ИСбо-1',
            name_invalid: 'Укажите ФИО полностью: фамилия и имя',
            choices_invalid: 'Выберите один электив',
            elective_full: 'На этом элективе уже закончились места',
            elective_unavailable: 'Электив недоступен для вашего потока',
            submission_not_found: 'Сначала войдите в личный кабинет',
            campaign_closed: 'Кампания закрыта, выбор больше не принимается',
            campaign_missing: 'Кампания выбора ещё не создана',
        };
        return map[code] || 'Не удалось сохранить выбор. Попробуйте ещё раз.';
    }

    /* ------------------------------------------------------------- группы */

    function parseGroup(raw) {
        const text = (raw || '').trim();
        const match = text.match(/^(\d{2,4}-[A-Za-zА-Яа-яЁё]{1,8})(?:-(\d{1,2}))?$/);
        if (!match) return null;
        const base = match[1].toLowerCase();
        const stream = data.streams.find((item) => item.code.toLowerCase() === base);
        if (!stream) return null;
        const groupNumber = match[2] ? Number(match[2]) : null;
        if (groupNumber !== null && (groupNumber < 1 || groupNumber > 99)) return null;
        return {
            stream,
            groupNumber,
            display: stream.code + (groupNumber ? `-${groupNumber}` : ''),
        };
    }

    function studentFromSubmission(submission) {
        const stream = submission.stream;
        return {
            full_name: submission.full_name,
            group_code: submission.group_code || stream.code,
            streamId: stream.id,
            course: stream.course,
        };
    }

    function selectedElective() {
        return state.current && state.current.elective ? state.current.elective : null;
    }

    function selectedId() {
        const elective = selectedElective();
        return elective ? Number(elective.id) : null;
    }

    /* ------------------------------------------------------------- вид */

    function showLogin() {
        document.body.classList.add('login-mode');
        byId('login-view').hidden = false;
        byId('app-view').hidden = true;
        byId('header-user').hidden = true;
        renderLoginNote();
        const name = byId('login-name');
        if (name && !name.value) name.focus();
    }

    function showApp() {
        document.body.classList.remove('login-mode');
        byId('login-view').hidden = true;
        byId('app-view').hidden = false;
        byId('header-user').hidden = false;
        const student = state.student;
        if (student) {
            const shortName = student.full_name.split(/\s+/).slice(0, 2).join(' ');
            byId('user-chip').textContent = `${shortName} · ${student.group_code}`;
        }
    }

    function renderLoginNote() {
        const note = byId('login-note');
        if (!note) return;
        const campaign = data.campaign;
        if (!campaign) {
            note.textContent = 'Кампания выбора ещё не создана. Следите за объявлениями деканата.';
            return;
        }
        if (campaign.status !== 'open') {
            note.textContent =
                `Кампания «${campaign.title}» закрыта. Войдите, чтобы увидеть свой результат.`;
            return;
        }
        const closes = new Date(campaign.closes_at * 1000);
        const formatted = closes.toLocaleString('ru-RU', {
            day: 'numeric',
            month: 'long',
            hour: '2-digit',
            minute: '2-digit',
        });
        note.textContent =
            `Кампания «${campaign.title}». Приём выбора открыт до ${formatted}.`;
    }

    function renderBanner() {
        const banner = byId('banner');
        const target = byId('banner-text');
        target.textContent = '';

        const campaign = data.campaign;
        if (!campaign) {
            target.append('Кампания выбора ещё не создана. Следите за объявлениями деканата.');
            return;
        }

        if (campaign.status === 'closed' || state.closed) {
            banner.classList.add('banner-closed');
            target.append(`Кампания «${campaign.title}» закрыта. `);
            target.append('Выбор зафиксирован, распределение сформировано.');
            return;
        }

        banner.classList.remove('banner-closed');
        target.append(`Кампания «${campaign.title}». `);
        const strong = document.createElement('strong');
        strong.append('До закрытия записи осталось: ');
        const timer = document.createElement('span');
        timer.id = 'countdown';
        strong.append(timer);
        target.append(strong);
        target.append('. Каждый студент выбирает один электив.');
        updateCountdown();
    }

    function updateCountdown() {
        const timer = byId('countdown');
        if (!timer || !data.campaign) return;
        const left = Math.max(0, data.campaign.closes_at * 1000 - Date.now());
        if (left <= 0) {
            timer.textContent = 'срок истёк';
            if (!state.closed) setClosed();
            return;
        }
        const totalSeconds = Math.floor(left / 1000);
        const days = Math.floor(totalSeconds / 86400);
        const hours = Math.floor((totalSeconds % 86400) / 3600);
        const minutes = Math.floor((totalSeconds % 3600) / 60);
        const parts = [];
        if (days) parts.push(`${days} ${plural(days, 'день', 'дня', 'дней')}`);
        parts.push(`${hours} ${plural(hours, 'час', 'часа', 'часов')}`);
        parts.push(`${minutes} ${plural(minutes, 'минута', 'минуты', 'минут')}`);
        timer.textContent = parts.join(' ');
    }

    function initials(fullName) {
        const words = (fullName || '').trim().split(/\s+/).filter(Boolean);
        const letters = words.slice(0, 2).map((word) => word.charAt(0).toUpperCase());
        return letters.join('') || '—';
    }

    function renderProfile() {
        const student = state.student;
        if (!student) return;

        byId('profile-avatar').textContent = initials(student.full_name);
        byId('profile-name').textContent = student.full_name;
        byId('profile-sub').textContent =
            `${student.course} курс · ${student.group_code}`;
        byId('profile-fullname').textContent = student.full_name;
        byId('profile-course').textContent = `${student.course} курс`;
        byId('profile-group').textContent = student.group_code;

        const elective = selectedElective();
        byId('profile-elective').textContent = elective
            ? elective.title
            : 'Пока не выбран';

        const hint = byId('choice-hint');
        const box = byId('choice-box');
        box.classList.toggle('choice-made', Boolean(elective));
        if (state.closed) {
            hint.textContent = elective
                ? 'Кампания закрыта, выбор зафиксирован.'
                : 'Кампания закрыта, выбор не был сделан.';
        } else if (elective) {
            hint.textContent = 'Чтобы изменить выбор, нажмите «Выбрать» на другой карточке.';
        } else {
            hint.textContent = 'Нажмите «Выбрать» на карточке доступного электива.';
        }
    }

    /* ------------------------------------------------------------- каталог */

    function electivesForStream(streamId) {
        if (!streamId) return [];
        return data.electives.filter((elective) => elective.stream_ids.includes(streamId));
    }

    function findElective(electiveId) {
        return data.electives.find((elective) => elective.id === electiveId) || null;
    }

    function quotaFor(elective, streamId) {
        const entry = elective.stream_data[String(streamId)];
        if (!entry) {
            return {limit: elective.capacity, enrolled: 0, remaining: elective.capacity};
        }
        return entry;
    }

    function makeCard(elective) {
        const card = document.createElement('article');
        const isSelected = selectedId() === elective.id;
        card.className = `card elective${isSelected ? ' selected' : ''}`;
        card.dataset.elective = String(elective.id);

        if (isSelected) {
            const ribbon = document.createElement('div');
            ribbon.className = 'selected-ribbon';
            ribbon.textContent = 'Выбрано';
            card.append(ribbon);
        }

        const chips = document.createElement('div');
        chips.className = 'chips';
        ['Бакалавриат', 'Электив'].forEach((label) => {
            const chip = document.createElement('span');
            chip.className = 'chip';
            chip.textContent = label;
            chips.append(chip);
        });
        card.append(chips);

        const title = document.createElement('h3');
        title.textContent = elective.title;
        card.append(title);

        const teacher = document.createElement('p');
        teacher.className = 'meta';
        const teacherLabel = document.createElement('b');
        teacherLabel.textContent = 'Преподаватель: ';
        teacher.append(teacherLabel, elective.teacher || 'не указан');
        card.append(teacher);

        const summary = document.createElement('p');
        summary.className = 'summary';
        summary.textContent = elective.short_description;
        card.append(summary);

        const quota = quotaFor(elective, state.streamId);
        const quotaBox = document.createElement('div');
        quotaBox.className = 'quota';
        quotaBox.append(`Свободно: ${quota.remaining} из ${quota.limit} мест`);
        const percent = quota.limit
            ? Math.min(100, Math.round((quota.enrolled / quota.limit) * 100))
            : 0;
        const progress = document.createElement('div');
        progress.className = 'progress';
        const bar = document.createElement('div');
        bar.className = 'bar' + (quota.remaining <= 0 ? ' full' : '');
        bar.style.width = `${percent}%`;
        progress.append(bar);
        quotaBox.append(progress);
        card.append(quotaBox);

        const footer = document.createElement('div');
        footer.className = 'card-footer';

        const details = document.createElement('button');
        details.type = 'button';
        details.className = 'btn btn-ghost btn-sm';
        details.textContent = 'Подробнее';
        details.addEventListener('click', () => openElectiveModal(elective.id));

        if (isSelected) {
            const badge = document.createElement('span');
            badge.className = 'badge badge-ok';
            badge.textContent = 'Ваш выбор';
            footer.append(badge, details);
        } else if (state.closed) {
            footer.append(details);
        } else {
            const choose = document.createElement('button');
            choose.type = 'button';
            choose.className = 'btn btn-sm';
            choose.textContent = 'Выбрать';
            choose.addEventListener('click', () => chooseElective(elective.id));
            footer.append(choose, details);
        }

        card.append(footer);
        return card;
    }

    function renderCatalog() {
        const grid = byId('catalog');
        const empty = byId('catalog-empty');
        grid.textContent = '';

        if (!state.streamId) {
            empty.hidden = false;
            empty.textContent = 'Войдите, чтобы увидеть элективы своего потока.';
            return;
        }

        const electives = electivesForStream(state.streamId);
        if (!electives.length) {
            empty.hidden = false;
            empty.textContent = 'Для этого потока элективы ещё не опубликованы.';
            return;
        }

        const selected = selectedId();
        const visible = electives.filter(
            (elective) => quotaFor(elective, state.streamId).remaining > 0
                || elective.id === selected
        );

        if (!visible.length) {
            empty.hidden = false;
            empty.textContent = 'Свободных мест на элективах этого потока пока не осталось.';
            return;
        }

        empty.hidden = true;
        visible.forEach((elective) => grid.append(makeCard(elective)));
    }

    /* ------------------------------------------------------------- попап */

    function fillQuota(elective, container) {
        const quota = quotaFor(elective, state.streamId);
        container.textContent =
            `Свободно: ${quota.remaining} из ${quota.limit} мест · выбрали: ${quota.enrolled}`;
        const progress = document.createElement('div');
        progress.className = 'progress';
        const bar = document.createElement('div');
        bar.className = 'bar' + (quota.remaining <= 0 ? ' full' : '');
        const percent = quota.limit
            ? Math.min(100, Math.round((quota.enrolled / quota.limit) * 100))
            : 0;
        bar.style.width = `${percent}%`;
        progress.append(bar);
        container.append(progress);
    }

    function renderModalChoose() {
        if (!state.modalElectiveId) return;
        const isSelected = selectedId() === state.modalElectiveId;
        const button = byId('modal-choose');
        button.textContent = isSelected ? 'Ваш выбор' : 'Выбрать этот электив';
        button.disabled = isSelected || state.closed || state.busy;
    }

    function openElectiveModal(electiveId) {
        const elective = findElective(electiveId);
        if (!elective) return;
        state.modalElectiveId = electiveId;

        const chipsBox = byId('modal-chips');
        chipsBox.textContent = '';
        ['Бакалавриат', 'Электив'].forEach((label) => {
            const chip = document.createElement('span');
            chip.className = 'chip';
            chip.textContent = label;
            chipsBox.append(chip);
        });

        byId('modal-title').textContent = elective.title;
        byId('modal-teacher').textContent = elective.teacher
            ? `Преподаватель: ${elective.teacher}`
            : 'Преподаватель не указан';

        fillQuota(elective, byId('modal-quota'));
        byId('modal-description').textContent =
            elective.description || elective.short_description;

        const bioWrap = byId('modal-bio-wrap');
        if (elective.teacher_bio) {
            bioWrap.hidden = false;
            byId('modal-bio').textContent = elective.teacher_bio;
        } else {
            bioWrap.hidden = true;
        }

        renderModalChoose();
        modal.showModal();
    }

    /* ------------------------------------------------------------- выбор */

    async function refreshCatalog() {
        try {
            const response = await fetch('/api/catalog');
            if (!response.ok) return;
            data = await response.json();
            state.closed = !data.campaign || data.campaign.status !== 'open';
            renderLoginNote();
        } catch (exc) {
            /* оставляем прежние данные */
        }
    }

    async function chooseElective(electiveId) {
        if (state.closed || state.busy || !state.student) return;
        if (selectedId() === electiveId) return;

        state.busy = true;
        try {
            const updating = Boolean(state.current);
            const url = updating ? '/api/submissions/me' : '/api/submissions';
            const method = updating ? 'PUT' : 'POST';
            const body = updating
                ? {elective_id: electiveId}
                : {
                    full_name: state.student.full_name,
                    group_code: state.student.group_code,
                    elective_id: electiveId,
                };

            const response = await fetch(url, {
                method,
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(body),
            });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok) {
                flash(errorText(payload.detail), 'error');
                if (payload.detail === 'campaign_closed') {
                    setClosed();
                } else if (payload.detail === 'elective_full'
                    || payload.detail === 'elective_unavailable') {
                    await refreshCatalog();
                    renderCatalog();
                }
                return;
            }

            state.current = payload.submission;
            state.student = studentFromSubmission(payload.submission);
            flash('Выбор сохранён', 'ok');
            await refreshCatalog();
            renderAll();
            if (state.closed) loadResult();
        } catch (exc) {
            console.error(exc);
            flash(
                exc instanceof TypeError
                    ? 'Сеть недоступна. Проверьте, что сервер запущен, и обновите страницу.'
                    : 'Не удалось сохранить выбор. Обновите страницу и попробуйте снова.',
                'error'
            );
        } finally {
            state.busy = false;
        }
    }

    /* ------------------------------------------------------------- вход */

    async function onLogin(event) {
        event.preventDefault();
        const error = byId('login-error');
        error.textContent = '';

        const fullName = byId('login-name').value.trim();
        const rawGroup = byId('login-group').value.trim();
        const parsed = parseGroup(rawGroup);

        if (fullName.split(/\s+/).filter(Boolean).length < 2) {
            error.textContent = 'Укажите ФИО полностью: фамилия и имя';
            return;
        }
        if (!parsed) {
            error.textContent = 'Введите группу в формате 23-ИСбо-1';
            return;
        }

        const button = byId('login-submit');
        button.disabled = true;
        try {
            const response = await fetch('/api/student/login', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({full_name: fullName, group_code: rawGroup}),
            });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok) {
                error.textContent = errorText(payload.detail);
                return;
            }

            state.current = payload.submission || null;
            if (state.current) {
                state.student = studentFromSubmission(state.current);
            } else {
                state.student = {
                    full_name: fullName,
                    group_code: parsed.display,
                    streamId: parsed.stream.id,
                    course: parsed.stream.course,
                };
            }
            state.streamId = state.student.streamId;
            state.course = state.student.course;

            showApp();
            await refreshCatalog();
            renderAll();
            if (state.closed) loadResult();
        } catch (exc) {
            console.error(exc);
            error.textContent = exc instanceof TypeError
                ? 'Сеть недоступна. Проверьте, что сервер запущен, и обновите страницу.'
                : 'Не удалось открыть кабинет. Обновите страницу и попробуйте снова.';
        } finally {
            button.disabled = false;
        }
    }

    async function onLogout() {
        try {
            await fetch('/api/student/logout', {method: 'POST'});
        } catch (exc) {
            /* cookie удалится при следующем входе */
        }
        state.current = null;
        state.student = null;
        state.streamId = null;
        state.course = null;
        state.modalElectiveId = null;
        state.closed = !data.campaign || data.campaign.status !== 'open';
        byId('result-card').hidden = true;
        showLogin();
    }

    /* ------------------------------------------------------------- результат */

    async function loadResult() {
        const card = byId('result-card');
        try {
            const response = await fetch('/api/result/me');
            if (!response.ok) {
                card.hidden = true;
                return;
            }
            const payload = await response.json();
            const result = payload.result;
            card.textContent = '';
            card.hidden = false;

            const title = document.createElement('h3');
            title.textContent = 'Результат распределения';
            card.append(title);

            const text = document.createElement('p');
            if (result.status === 'assigned' && result.elective) {
                text.append(`Вы распределены на электив «${result.elective.title}».`);
                if (result.elective.teacher) {
                    text.append(` Преподаватель: ${result.elective.teacher}.`);
                }
            } else {
                text.append(
                    'Вы в листе ожидания: места на выбранном элективе закончились. ' +
                    'Обратитесь в деканат для ручного распределения.'
                );
            }
            card.append(text);
        } catch (exc) {
            card.hidden = true;
        }
    }

    /* ------------------------------------------------------------- запуск */

    function setClosed() {
        state.closed = true;
        renderBanner();
        renderProfile();
        renderCatalog();
        renderModalChoose();
        loadResult();
    }

    function renderAll() {
        renderBanner();
        renderProfile();
        renderCatalog();
        renderModalChoose();
        renderLoginNote();
    }

    async function loadExisting() {
        try {
            const response = await fetch('/api/submissions/me');
            const payload = await response.json().catch(() => null);
            if (response.status === 404 || !payload || !payload.submission) {
                showLogin();
                return;
            }
            if (payload.campaign_closed) state.closed = true;
            state.current = payload.submission;
            state.student = studentFromSubmission(payload.submission);
            state.streamId = state.student.streamId;
            state.course = state.student.course;
            showApp();
            await refreshCatalog();
            renderAll();
            if (state.closed) loadResult();
        } catch (exc) {
            showLogin();
        }
    }

    function attach() {
        byId('login-form').addEventListener('submit', onLogin);
        byId('logout').addEventListener('click', onLogout);
        byId('modal-close').addEventListener('click', () => modal.close());
        byId('modal-x').addEventListener('click', () => modal.close());
        byId('modal-choose').addEventListener('click', () => {
            const electiveId = state.modalElectiveId;
            modal.close();
            if (electiveId) chooseElective(electiveId);
        });
        modal.addEventListener('close', () => {
            state.modalElectiveId = null;
        });
        setInterval(updateCountdown, 30000);
    }

    attach();
    renderLoginNote();
    loadExisting();
})();
