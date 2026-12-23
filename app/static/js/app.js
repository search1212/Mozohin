/* Главная страница: вход по ФИО и группе, список дисциплин и запись на один курс. */
(() => {
    'use strict';

    const DEFAULT_COVER = '/static/img/electives/default.svg';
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
        sdoTicket: null,
        wishlistIds: new Set(),
        wishlistPrio: new Map(),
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

    function errorText(code, fallbackMessage) {
        const map = {
            stream_required: 'Выберите учебную группу',
            group_code_invalid: 'Группа не найдена: проверьте формат, например 24-ИСбо-1',
            name_invalid: 'Укажите ФИО полностью: минимум фамилия и имя',
            choices_invalid: 'Выберите одну дисциплину',
            elective_full: 'На этой дисциплине закончились свободные места',
            elective_unavailable: 'Дисциплина недоступна для вашего потока',
            submission_not_found: 'Сессия устарела — войдите заново',
            campaign_closed: 'Приём заявок закрыт, изменения больше не принимаются',
            campaign_missing: 'Кампания выбора ещё не запущена',
            sdo_credentials_required: 'Введите логин и пароль СДО КГУ',
            sdo_invalid_credentials: 'Неверный логин или пароль СДО КГУ',
            sdo_unavailable: 'Сервер СДО КГУ временно недоступен. Попробуйте чуть позже.',
            sdo_auth_required: 'Необходимо войти через учётную запись СДО КГУ',
            sdo_ticket_expired: 'Сессия подтверждения истекла — войдите через СДО заново',
            sdo_name_invalid: 'В профиле СДО не указаны полностью фамилия и имя',
            sdo_group_missing: 'В профиле СДО не указана учебная группа',
        };
        return map[code] || fallbackMessage || 'Не удалось выполнить действие. Попробуйте ещё раз.';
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

    function studentFromAuth(student, submission) {
        if (submission && submission.stream) {
            return studentFromSubmission(submission);
        }
        return {
            full_name: student.full_name,
            group_code: student.group_code,
            streamId: Number(student.stream_id),
            course: Number(student.course),
        };
    }

    function selectedElective() {
        return state.current && state.current.elective ? state.current.elective : null;
    }

    function selectedId() {
        const elective = selectedElective();
        return elective ? Number(elective.id) : null;
    }

    function coverUrl(elective) {
        return (elective && elective.image_url) ? elective.image_url : DEFAULT_COVER;
    }

    /* ------------------------------------------------------------- вид */

    function resetSdoForms() {
        state.sdoTicket = null;
        const sdoMode = data.auth_mode !== 'manual';
        const sdoForm = byId('sdo-login-form');
        const groupForm = byId('sdo-group-form');
        const manualForm = byId('login-form');
        if (sdoForm) sdoForm.hidden = !sdoMode;
        if (groupForm) groupForm.hidden = true;
        if (manualForm) manualForm.hidden = sdoMode;
        if (byId('sdo-login-error')) byId('sdo-login-error').textContent = '';
        if (byId('sdo-group-error')) byId('sdo-group-error').textContent = '';
        if (byId('login-error')) byId('login-error').textContent = '';
    }

    function showLogin() {
        document.body.classList.add('login-mode');
        byId('login-view').hidden = false;
        byId('app-view').hidden = true;
        byId('header-user').hidden = true;
        resetSdoForms();
        renderLoginNote();
        const targetInput = data.auth_mode !== 'manual' ? byId('login-username') : byId('login-name');
        if (targetInput && !targetInput.value) targetInput.focus();
    }

    function showApp() {
        document.body.classList.remove('login-mode');
        byId('login-view').hidden = true;
        byId('app-view').hidden = false;
        byId('header-user').hidden = false;
        const student = state.student;
        if (student) {
            const shortName = student.full_name.split(/\s+/).slice(0, 2).join(' ');
            const courseLabel = student.course ? `${student.course} курс · ` : '';
            byId('user-chip').textContent = `${shortName} · ${courseLabel}${student.group_code}`;
            const sub = byId('catalog-subtitle');
            if (sub) {
                sub.textContent = state.closed
                    ? `Поток ${student.group_code}. Приём заявок завершён.`
                    : `Доступные дисциплины для группы ${student.group_code}. Выберите один курс — до закрытия кампании выбор можно изменить.`;
            }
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
                `Кампания «${campaign.title}» завершена. Войдите, чтобы посмотреть итоговое распределение.`;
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
            `Открыта кампания «${campaign.title}» — запись до ${formatted}.`;
    }

    function renderBanner() {
        const banner = byId('banner');
        const target = byId('banner-text');
        const pill = byId('current-choice-pill');
        target.textContent = '';
        pill.textContent = '';

        const campaign = data.campaign;
        const chosen = selectedElective();

        if (chosen) {
            pill.className = 'status-choice-pill is-selected';
            const check = document.createElement('span');
            check.textContent = '✓ Вы записаны: ';
            const strong = document.createElement('strong');
            strong.textContent = chosen.title;
            pill.append(check, strong);
            pill.onclick = () => openElectiveModal(Number(chosen.id));
            pill.title = 'Открыть описание выбранной дисциплины';
        } else {
            pill.className = 'status-choice-pill';
            pill.textContent = state.closed ? 'Дисциплина не была выбрана' : 'Дисциплина пока не выбрана';
            pill.onclick = null;
            pill.title = '';
        }

        if (!campaign) {
            banner.classList.add('is-closed');
            target.append('Кампания выбора ещё не создана.');
            return;
        }

        if (campaign.status === 'closed' || state.closed) {
            banner.classList.add('is-closed');
            const strong = document.createElement('strong');
            strong.textContent = `Кампания «${campaign.title}» завершена. `;
            target.append(strong, 'Запись закрыта, сформировано распределение по группам.');
            return;
        }

        banner.classList.remove('is-closed');
        const titleNode = document.createElement('span');
        titleNode.textContent = `${campaign.title} · до закрытия: `;
        const timer = document.createElement('strong');
        timer.id = 'countdown';
        target.append(titleNode, timer);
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

    function makeCourseRow(elective, index) {
        const row = document.createElement('article');
        const isSelected = selectedId() === elective.id;
        row.className = `course-row${isSelected ? ' is-selected' : ''}`;
        row.dataset.elective = String(elective.id);

        /* 1. Обложка */
        const media = document.createElement('div');
        media.className = 'course-media';
        media.addEventListener('click', () => openElectiveModal(elective.id));

        const img = document.createElement('img');
        img.src = coverUrl(elective);
        img.alt = elective.title;
        img.loading = 'lazy';
        img.addEventListener('error', () => {
            if (img.src.indexOf(DEFAULT_COVER) === -1) img.src = DEFAULT_COVER;
        });
        media.append(img);

        const num = document.createElement('span');
        num.className = 'course-index';
        num.textContent = String(index + 1).padStart(2, '0');
        media.append(num);

        /* 2. Контент */
        const body = document.createElement('div');
        body.className = 'course-body';

        if (isSelected) {
            const selectedTag = document.createElement('div');
            selectedTag.className = 'course-selected-tag';
            selectedTag.textContent = '✓ Ваша выбранная дисциплина';
            body.append(selectedTag);
        }

        const title = document.createElement('h3');
        title.className = 'course-title';
        title.textContent = elective.title;
        title.addEventListener('click', () => openElectiveModal(elective.id));
        body.append(title);

        if (elective.teacher) {
            const teacher = document.createElement('div');
            teacher.className = 'course-teacher';
            teacher.textContent = `Преподаватель: ${elective.teacher}`;
            body.append(teacher);
        }

        if (elective.short_description) {
            const summary = document.createElement('p');
            summary.className = 'course-summary';
            summary.textContent = elective.short_description;
            body.append(summary);
        }

        const moreBtn = document.createElement('button');
        moreBtn.type = 'button';
        moreBtn.className = 'course-more-link';
        moreBtn.textContent = 'Программа курса и преподаватель →';
        moreBtn.addEventListener('click', () => openElectiveModal(elective.id));
        body.append(moreBtn);

        /* 3. Блок квоты и действия */
        const aside = document.createElement('div');
        aside.className = 'course-aside';

        const quota = quotaFor(elective, state.streamId);
        const quotaWrap = document.createElement('div');
        quotaWrap.className = 'course-quota';

        const quotaNumbers = document.createElement('div');
        quotaNumbers.className = 'course-quota-head';
        const leftLabel = document.createElement('span');
        const showLow = !isSelected && quota.remaining <= 4;
        leftLabel.className = 'course-seats-left' + (showLow ? ' is-low' : '');
        if (quota.remaining > 0) {
            leftLabel.textContent = `Свободно ${quota.remaining} из ${quota.limit}`;
        } else if (isSelected) {
            leftLabel.textContent = `Группа заполнена (${quota.enrolled} из ${quota.limit})`;
        } else {
            leftLabel.textContent = `Мест нет (0 из ${quota.limit})`;
        }
        quotaNumbers.append(leftLabel);
        quotaWrap.append(quotaNumbers);
        if (elective.wishlist_count > 0) {
            const wCount = document.createElement('div');
            wCount.className = 'meta mono';
            wCount.style.fontSize = '11px';
            wCount.style.marginTop = '2px';
            wCount.textContent = `В листе ожидания: ${elective.wishlist_count}`;
            quotaWrap.append(wCount);
        }

        const percent = quota.limit
            ? Math.min(100, Math.round((quota.enrolled / quota.limit) * 100))
            : 0;
        const progress = document.createElement('div');
        progress.className = 'progress';
        const bar = document.createElement('div');
        bar.className = 'bar'
            + (isSelected
                ? ' is-enrolled'
                : (quota.remaining <= 0 ? ' full' : (quota.remaining <= 4 ? ' warn' : '')));
        bar.style.width = `${percent}%`;
        progress.append(bar);
        quotaWrap.append(progress);
        aside.append(quotaWrap);

        const actions = document.createElement('div');
        actions.className = 'course-actions';

        if (isSelected) {
            const chosenBadge = document.createElement('span');
            chosenBadge.className = 'enrolled-badge';
            chosenBadge.textContent = 'Вы записаны';
            actions.append(chosenBadge);
            if (!state.closed) {
                const cancelBtn = document.createElement('button');
                cancelBtn.type = 'button';
                cancelBtn.className = 'btn btn-ghost btn-block btn-sm';
                cancelBtn.disabled = state.busy;
                cancelBtn.textContent = 'Отменить запись';
                cancelBtn.addEventListener('click', () => {
                    actions.textContent = '';
                    const confirmRow = document.createElement('div');
                    confirmRow.className = 'inline-confirm';
                    const yesBtn = document.createElement('button');
                    yesBtn.type = 'button';
                    yesBtn.className = 'btn btn-coral btn-sm';
                    yesBtn.textContent = 'Точно отменить';
                    yesBtn.addEventListener('click', () => cancelEnrollment());
                    const noBtn = document.createElement('button');
                    noBtn.type = 'button';
                    noBtn.className = 'btn btn-ghost btn-sm';
                    noBtn.textContent = 'Отмена';
                    noBtn.addEventListener('click', () => renderCatalog());
                    confirmRow.append(yesBtn, noBtn);
                    actions.append(confirmRow);
                });
                actions.append(cancelBtn);
            }
        } else if (!state.closed) {
            if (quota.remaining > 0) {
                const choose = document.createElement('button');
                choose.type = 'button';
                choose.className = 'btn btn-block';
                choose.disabled = state.busy;
                choose.textContent = selectedId() ? 'Сменить выбор' : 'Выбрать курс';
                choose.addEventListener('click', () => {
                    if (!selectedId()) {
                        chooseElective(elective.id);
                        return;
                    }
                    actions.textContent = '';
                    const confirmRow = document.createElement('div');
                    confirmRow.className = 'inline-confirm';
                    const yesBtn = document.createElement('button');
                    yesBtn.type = 'button';
                    yesBtn.className = 'btn btn-sm';
                    yesBtn.textContent = 'Подтвердить смену';
                    yesBtn.addEventListener('click', () => chooseElective(elective.id));
                    const noBtn = document.createElement('button');
                    noBtn.type = 'button';
                    noBtn.className = 'btn btn-ghost btn-sm';
                    noBtn.textContent = 'Отмена';
                    noBtn.addEventListener('click', () => renderCatalog());
                    confirmRow.append(yesBtn, noBtn);
                    actions.append(confirmRow);
                });
                actions.append(choose);
            } else {
                const inWish = state.wishlistIds.has(elective.id);
                if (inWish) {
                    const prio = state.wishlistPrio.get(elective.id) || 1;
                    const wishBtn = document.createElement('button');
                    wishBtn.type = 'button';
                    wishBtn.className = 'btn btn-selected btn-block btn-sm';
                    wishBtn.disabled = state.busy;
                    wishBtn.textContent = `✓ Ожидание (приоритет ${prio}) · Убрать`;
                    wishBtn.addEventListener('click', () => toggleWishlist(elective.id));
                    actions.append(wishBtn);
                } else {
                    const wishLabel = document.createElement('div');
                    wishLabel.className = 'meta';
                    wishLabel.style.fontSize = '12px';
                    wishLabel.style.marginBottom = '4px';
                    wishLabel.textContent = 'Мест нет. В лист ожидания:';
                    actions.append(wishLabel);
                    const wishRow = document.createElement('div');
                    wishRow.className = 'inline-confirm';
                    [
                        [1, 'Приоритет 1', 'Основной выбор, если освободится место'],
                        [2, 'Приоритет 2', 'Запасной вариант в листе ожидания'],
                    ].forEach(([prio, label, title]) => {
                        const wb = document.createElement('button');
                        wb.type = 'button';
                        wb.className = 'btn btn-ghost btn-sm';
                        wb.disabled = state.busy;
                        wb.textContent = label;
                        wb.title = title;
                        wb.addEventListener('click', () => toggleWishlist(elective.id, prio));
                        wishRow.append(wb);
                    });
                    actions.append(wishRow);
                }
            }
        } else {
            const details = document.createElement('button');
            details.type = 'button';
            details.className = 'btn btn-ghost btn-block';
            details.textContent = 'Описание курса';
            details.addEventListener('click', () => openElectiveModal(elective.id));
            actions.append(details);
        }

        aside.append(actions);
        row.append(body, aside);
        return row;
    }

    function renderCatalog() {
        const list = byId('catalog');
        const empty = byId('catalog-empty');
        list.textContent = '';

        if (!state.streamId) {
            empty.hidden = false;
            empty.textContent = 'Войдите, чтобы увидеть дисциплины своего потока.';
            return;
        }

        const electives = electivesForStream(state.streamId);
        if (!electives.length) {
            empty.hidden = false;
            empty.textContent = 'Для вашего потока дисциплины пока не опубликованы.';
            return;
        }

        const selected = selectedId();
        const searchInput = byId('catalog-search');
        const query = (searchInput ? searchInput.value : '').trim().toLowerCase();
        const activeChip = document.querySelector('#filter-chips .filter-chip.active');
        const filterMode = activeChip ? activeChip.dataset.filter : 'all';

        const visible = electives.filter((elective) => {
            if (filterMode === 'available') {
                const rem = quotaFor(elective, state.streamId).remaining;
                if (rem <= 0 && elective.id !== selected) return false;
            }
            if (query) {
                const hay = `${elective.title} ${elective.teacher || ''} ${elective.short_description || ''}`.toLowerCase();
                if (!hay.includes(query)) return false;
            }
            return true;
        });

        if (!visible.length) {
            empty.hidden = false;
            empty.textContent = query
                ? 'По вашему запросу дисциплины не найдены.'
                : 'На всех дисциплинах вашего потока закончились свободные места.';
            return;
        }

        empty.hidden = true;
        visible.forEach((elective, index) => list.append(makeCourseRow(elective, index)));
    }

    /* ------------------------------------------------------------- модальное окно */

    function fillQuota(elective, container) {
        const quota = quotaFor(elective, state.streamId);
        container.textContent = '';
        const text = document.createElement('div');
        text.className = 'modal-quota-label';
        text.textContent =
            `Свободно мест: ${quota.remaining} из ${quota.limit} (записались: ${quota.enrolled})`;
        container.append(text);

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
        if (isSelected) {
            button.textContent = '✓ Вы записаны на этот курс';
            button.className = 'btn btn-selected';
            button.disabled = true;
        } else {
            button.textContent = selectedId() ? 'Перезаписаться на этот курс' : 'Выбрать этот курс';
            button.className = 'btn';
            button.disabled = state.closed || state.busy;
        }
    }

    function openElectiveModal(electiveId) {
        const elective = findElective(electiveId);
        if (!elective) return;
        state.modalElectiveId = electiveId;

        const cover = byId('modal-cover');
        cover.src = coverUrl(elective);
        cover.alt = elective.title;
        cover.onerror = () => {
            if (cover.src.indexOf(DEFAULT_COVER) === -1) cover.src = DEFAULT_COVER;
        };

        byId('modal-title').textContent = elective.title;
        byId('modal-teacher').textContent = elective.teacher
            ? `Преподаватель: ${elective.teacher}`
            : 'Преподаватель уточняется деканатом';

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

    async function loadWishlist() {
        try {
            const res = await fetch('/api/wishlist/me');
            if (!res.ok) return;
            const data = await res.json();
            const items = data.items || [];
            state.wishlistIds = new Set(items.map((i) => Number(i.elective_id)));
            state.wishlistPrio = new Map(items.map((i) => [Number(i.elective_id), Number(i.priority || 1)]));
        } catch (_e) {
            /* ignore */
        }
    }

    async function cancelEnrollment() {
        if (state.busy || state.closed) return;
        state.busy = true;
        renderCatalog();
        try {
            const res = await fetch('/api/submissions/me', { method: 'DELETE' });
            const body = await res.json().catch(() => ({}));
            if (!res.ok) {
                flash(body.message || errorText(body.error, 'Не удалось отменить запись'), 'error');
                return;
            }
            state.current = null;
            state.submission = null;
            await refreshCatalog();
            renderAll();
            flash('Запись отменена, место освобождено', 'ok');
        } finally {
            state.busy = false;
            renderCatalog();
        }
    }

    async function toggleWishlist(electiveId, priority = 1) {
        if (state.busy || state.closed) return;
        state.busy = true;
        const inWish = state.wishlistIds.has(electiveId);
        try {
            const res = await fetch(`/api/wishlist/${electiveId}`, {
                method: inWish ? 'DELETE' : 'POST',
                headers: inWish ? {} : { 'Content-Type': 'application/json' },
                body: inWish ? undefined : JSON.stringify({ priority }),
            });
            const body = await res.json().catch(() => ({}));
            if (!res.ok) {
                flash(body.message || errorText(body.error, 'Не удалось обновить лист ожидания'), 'error');
                return;
            }
            if (inWish) {
                state.wishlistIds.delete(electiveId);
                state.wishlistPrio.delete(electiveId);
                flash('Удалено из листа ожидания', 'ok');
            } else {
                state.wishlistIds.add(electiveId);
                state.wishlistPrio.set(electiveId, priority);
                flash(`Добавлено в лист ожидания (приоритет ${priority})`, 'ok');
            }
            renderCatalog();
        } finally {
            state.busy = false;
        }
    }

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
        renderCatalog();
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
                if (response.status === 404 && payload.detail === 'submission_not_found') {
                    state.current = null;
                }
                flash(errorText(payload.detail, payload.message), 'error');
                if (payload.detail === 'campaign_closed') {
                    setClosed();
                } else {
                    await refreshCatalog();
                    renderAll();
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
                    ? 'Сеть недоступна. Проверьте подключение и обновите страницу.'
                    : 'Не удалось сохранить выбор. Обновите страницу и попробуйте снова.',
                'error'
            );
        } finally {
            state.busy = false;
            renderCatalog();
        }
    }

    /* ------------------------------------------------------------- вход */

    async function completeStudentSession(student, submission) {
        state.current = submission || null;
        state.student = studentFromAuth(student, submission);
        state.streamId = state.student.streamId;
        state.course = state.student.course;
        state.sdoTicket = null;
        const passInput = byId('login-password');
        if (passInput) passInput.value = '';
        await refreshCatalog();
        showApp();
        renderAll();
        if (state.closed) loadResult();
    }

    async function onSdoLogin(event) {
        event.preventDefault();
        const error = byId('sdo-login-error');
        error.textContent = '';

        const username = byId('login-username').value.trim();
        const password = byId('login-password').value;
        if (!username || !password) {
            error.textContent = 'Введите логин и пароль СДО КГУ';
            return;
        }

        const button = byId('sdo-login-submit');
        button.disabled = true;
        try {
            const response = await fetch('/api/student/sdo-login', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({username, password}),
            });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok) {
                error.textContent = errorText(payload.detail, payload.message);
                return;
            }

            if (payload.needs_group) {
                state.sdoTicket = payload.sdo_ticket;
                byId('login-password').value = '';
                byId('sdo-verified-name').textContent = payload.full_name;
                byId('sdo-login-form').hidden = true;
                byId('sdo-group-form').hidden = false;
                byId('sdo-group-error').textContent = '';
                byId('sdo-group-input').focus();
                return;
            }

            await completeStudentSession(payload.student, payload.submission || null);
        } catch (exc) {
            console.error(exc);
            error.textContent = exc instanceof TypeError
                ? 'Сеть недоступна. Проверьте подключение к серверу.'
                : 'Не удалось войти через СДО. Попробуйте снова.';
        } finally {
            button.disabled = false;
        }
    }

    async function onSdoGroupComplete(event) {
        event.preventDefault();
        const error = byId('sdo-group-error');
        error.textContent = '';

        if (!state.sdoTicket) {
            resetSdoForms();
            return;
        }
        const rawGroup = byId('sdo-group-input').value.trim();
        if (!parseGroup(rawGroup)) {
            error.textContent = 'Введите существующую группу потока, например 24-ИСбо-1';
            return;
        }

        const button = byId('sdo-group-submit');
        button.disabled = true;
        try {
            const response = await fetch('/api/student/sdo-complete', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({sdo_ticket: state.sdoTicket, group_code: rawGroup}),
            });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok) {
                error.textContent = errorText(payload.detail, payload.message);
                if (payload.detail === 'sdo_ticket_expired') {
                    resetSdoForms();
                }
                return;
            }
            await completeStudentSession(payload.student, payload.submission || null);
        } catch (exc) {
            console.error(exc);
            error.textContent = 'Не удалось завершить вход. Попробуйте ещё раз.';
        } finally {
            button.disabled = false;
        }
    }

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
            error.textContent = 'Введите существующую группу потока, например 24-ИСбо-1';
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
                error.textContent = errorText(payload.detail, payload.message);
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

            await refreshCatalog();
            showApp();
            renderAll();
            if (state.closed) loadResult();
        } catch (exc) {
            console.error(exc);
            error.textContent = exc instanceof TypeError
                ? 'Сеть недоступна. Проверьте подключение к серверу.'
                : 'Не удалось войти. Обновите страницу и попробуйте снова.';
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

            const isAssigned = result.status === 'assigned' && result.elective;
            card.className = `result-banner ${isAssigned ? 'is-assigned' : 'is-waitlist'}`;

            const title = document.createElement('strong');
            title.textContent = isAssigned
                ? `Итог распределения: вы зачислены на курс «${result.elective.title}»`
                : 'Итог распределения: лист ожидания';
            card.append(title);

            const sub = document.createElement('span');
            if (isAssigned) {
                sub.textContent = result.elective.teacher
                    ? `Преподаватель: ${result.elective.teacher}`
                    : 'Списки переданы на кафедру.';
            } else {
                sub.textContent =
                    'Места на выбранной дисциплине закончились. Обратитесь в деканат для распределения.';
            }
            card.append(sub);
        } catch (exc) {
            card.hidden = true;
        }
    }

    /* ------------------------------------------------------------- запуск */

    function setClosed() {
        state.closed = true;
        showApp();
        renderBanner();
        renderCatalog();
        renderModalChoose();
        loadResult();
    }

    function renderAll() {
        renderBanner();
        renderCatalog();
        renderModalChoose();
        renderLoginNote();
    }

    async function loadExisting() {
        try {
            const response = await fetch('/api/student/me');
            const payload = await response.json().catch(() => null);
            if (response.status === 404 || !payload || !payload.student) {
                showLogin();
                return;
            }
            if (payload.campaign_closed) state.closed = true;
            state.current = payload.submission || null;
            state.student = studentFromAuth(payload.student, payload.submission || null);
            state.streamId = state.student.streamId;
            state.course = state.student.course;
            await refreshCatalog();
            showApp();
            renderAll();
            if (state.closed) loadResult();
        } catch (exc) {
            showLogin();
        }
    }

    function attach() {
        const sdoForm = byId('sdo-login-form');
        if (sdoForm) sdoForm.addEventListener('submit', onSdoLogin);
        const testUserBtn = byId('test-user-login');
        if (testUserBtn) {
            testUserBtn.addEventListener('click', async () => {
                testUserBtn.disabled = true;
                try {
                    const res = await fetch('/api/student/test-login', { method: 'POST' });
                    const body = await res.json().catch(() => ({}));
                    if (!res.ok) {
                        flash(body.message || 'Не удалось войти под тестовым пользователем', 'error');
                        return;
                    }
                    await completeStudentSession(body.student, body.submission);
                    await loadWishlist();
                    renderAll();
                    flash('Вход выполнен под тестовым студентом (поток 23)', 'ok');
                } finally {
                    testUserBtn.disabled = false;
                }
            });
        }
        const sdoGroupForm = byId('sdo-group-form');
        if (sdoGroupForm) sdoGroupForm.addEventListener('submit', onSdoGroupComplete);
        const resetBtn = byId('sdo-reset-login');
        if (resetBtn) resetBtn.addEventListener('click', resetSdoForms);
        const togglePwd = byId('toggle-password');
        if (togglePwd) {
            togglePwd.addEventListener('click', () => {
                const input = byId('login-password');
                const show = input.type === 'password';
                input.type = show ? 'text' : 'password';
                togglePwd.textContent = show ? '🙈' : '👁';
                togglePwd.setAttribute('aria-label', show ? 'Скрыть пароль' : 'Показать пароль');
            });
        }
        const manualForm = byId('login-form');
        if (manualForm) manualForm.addEventListener('submit', onLogin);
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
        byId('catalog-search')?.addEventListener('input', () => renderCatalog());
        document.querySelectorAll('#filter-chips .filter-chip').forEach((chip) => {
            chip.addEventListener('click', () => {
                document.querySelectorAll('#filter-chips .filter-chip').forEach((c) => c.classList.remove('active'));
                chip.classList.add('active');
                renderCatalog();
            });
        });
        setInterval(updateCountdown, 30000);
        setInterval(async () => {
            if (document.visibilityState === 'visible' && state.student && !state.closed && !state.busy) {
                await Promise.all([refreshCatalog(), loadWishlist()]);
                const hash = JSON.stringify(
                    (state.electives || []).map((e) => [e.id, e.wishlist_count, e.stream_data])
                ) + '|' + String(selectedId()) + '|' + [...state.wishlistIds].sort().join(',');
                if (hash !== state._lastHash) {
                    state._lastHash = hash;
                    renderCatalog();
                    renderBanner();
                }
            }
        }, 10000);
    }

    attach();
    renderLoginNote();
    loadExisting();
    loadWishlist();
})();
