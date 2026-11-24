/* Главная страница: каталог, форма выбора и статус студента. */
(() => {
    'use strict';

    const data = JSON.parse(document.getElementById('catalog-data').textContent);
    const byId = (id) => document.getElementById(id);
    const prioritySelects = [byId('p1'), byId('p2'), byId('p3')];

    const state = {
        streamId: null,
        current: null,
        closed: !data.campaign || data.campaign.status !== 'open',
    };

    const plural = (n, one, few, many) => {
        const mod10 = n % 10;
        const mod100 = n % 100;
        if (mod10 === 1 && mod100 !== 11) return one;
        if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
        return many;
    };

    /* ------------------------------------------------------------- баннер */

    function renderBanner() {
        const banner = byId('banner');
        const target = byId('banner-text');
        target.textContent = '';

        const campaign = data.campaign;
        if (!campaign) {
            target.append('Кампания выбора ещё не создана. Следите за объявлениями деканата.');
            return;
        }

        if (campaign.status === 'closed') {
            banner.classList.add('banner-closed');
            target.append(`Кампания «${campaign.title}» закрыта. `);
            target.append('Выбор зафиксирован, распределение сформировано.');
            return;
        }

        target.append(`Кампания «${campaign.title}». `);
        const strong = document.createElement('strong');
        strong.append('До закрытия записи осталось: ');
        const timer = document.createElement('span');
        timer.id = 'countdown';
        strong.append(timer);
        target.append(strong);
        target.append(
            `. Внимание: каждый студент должен выбрать ровно ${data.max_choices} ` +
            'дисциплины с обязательной приоритезацией (1-й, 2-й и 3-й приоритеты).'
        );
        updateCountdown();
    }

    function updateCountdown() {
        const timer = byId('countdown');
        if (!timer || !data.campaign) return;
        const left = Math.max(0, data.campaign.closes_at * 1000 - Date.now());
        const totalSeconds = Math.floor(left / 1000);
        const days = Math.floor(totalSeconds / 86400);
        const hours = Math.floor((totalSeconds % 86400) / 3600);
        const minutes = Math.floor((totalSeconds % 3600) / 60);
        if (left <= 0) {
            timer.textContent = 'срок истёк';
            setClosed();
            return;
        }
        const parts = [];
        if (days) parts.push(`${days} ${plural(days, 'день', 'дня', 'дней')}`);
        parts.push(`${hours} ${plural(hours, 'час', 'часа', 'часов')}`);
        parts.push(`${minutes} ${plural(minutes, 'минута', 'минуты', 'минут')}`);
        timer.textContent = parts.join(' ');
    }

    /* ------------------------------------------------------------- потоки */

    function fillStreams() {
        const select = byId('stream');
        const placeholder = document.createElement('option');
        placeholder.value = '';
        placeholder.textContent = 'Выберите группу';
        select.append(placeholder);

        data.streams.forEach((stream) => {
            const option = document.createElement('option');
            option.value = String(stream.id);
            option.textContent = `${stream.code} · ${stream.course} курс`;
            select.append(option);
        });
    }

    function onStreamChange() {
        const select = byId('stream');
        state.streamId = select.value ? Number(select.value) : null;
        const stream = data.streams.find((item) => item.id === state.streamId);
        byId('stream-hint').textContent = stream
            ? stream.title
            : 'Код группы: год поступления и программа.';
        renderCatalog();
        fillPriorities();
    }

    /* ------------------------------------------------------------- каталог */

    function electivesForStream(streamId) {
        return data.electives.filter((elective) => elective.stream_ids.includes(streamId));
    }

    function quotaFor(elective, streamId) {
        const entry = elective.stream_data[String(streamId)];
        if (!entry) return {limit: elective.capacity, enrolled: 0, remaining: elective.capacity};
        return entry;
    }

    function makeCard(elective) {
        const card = document.createElement('article');
        card.className = 'card elective';

        const chips = document.createElement('div');
        chips.className = 'chips';
        const chipOne = document.createElement('span');
        chipOne.className = 'chip';
        chipOne.textContent = 'Бакалавриат';
        const chipTwo = document.createElement('span');
        chipTwo.className = 'chip';
        chipTwo.textContent = 'Электив';
        chips.append(chipOne, chipTwo);
        if (elective.teacher) {
            const teacherChip = document.createElement('span');
            teacherChip.className = 'chip chip-soft';
            teacherChip.textContent = 'Практика';
            chips.append(teacherChip);
        }
        card.append(chips);

        const title = document.createElement('h3');
        title.textContent = elective.title;
        card.append(title);

        if (elective.teacher) {
            const teacher = document.createElement('p');
            teacher.className = 'meta';
            const label = document.createElement('b');
            label.textContent = 'Преподаватель: ';
            teacher.append(label, elective.teacher);
            card.append(teacher);
        }

        if (elective.short_description) {
            const summary = document.createElement('p');
            summary.className = 'summary';
            summary.textContent = elective.short_description;
            card.append(summary);
        }

        const quota = quotaFor(elective, state.streamId);
        const quotaBox = document.createElement('div');
        quotaBox.className = 'quota';
        const percent = quota.limit ? Math.min(100, Math.round((quota.enrolled / quota.limit) * 100)) : 0;
        quotaBox.append(`Квота: ${quota.enrolled} / ${quota.limit} мест`);
        const progress = document.createElement('div');
        progress.className = 'progress';
        const bar = document.createElement('div');
        bar.className = 'bar' + (quota.enrolled >= quota.limit ? ' full' : '');
        bar.style.width = `${percent}%`;
        progress.append(bar);
        quotaBox.append(progress);
        card.append(quotaBox);

        const toggle = document.createElement('button');
        toggle.type = 'button';
        toggle.className = 'btn btn-ghost btn-sm';
        toggle.textContent = 'Подробнее';
        card.append(toggle);

        const details = document.createElement('div');
        details.className = 'details';
        details.hidden = true;
        if (elective.description) {
            details.append(elective.description);
        }
        if (elective.teacher_bio) {
            const bioTitle = document.createElement('h4');
            bioTitle.textContent = 'О преподавателе';
            details.append(bioTitle, elective.teacher_bio);
        }
        card.append(details);

        toggle.addEventListener('click', () => {
            details.hidden = !details.hidden;
            toggle.textContent = details.hidden ? 'Подробнее' : 'Свернуть';
        });

        return card;
    }

    function renderCatalog() {
        const grid = byId('catalog');
        const empty = byId('catalog-empty');
        grid.textContent = '';

        if (!state.streamId) {
            empty.hidden = false;
            empty.textContent = 'Выберите учебную группу — покажем доступные элективы вашего потока.';
            return;
        }

        const electives = electivesForStream(state.streamId);
        if (!electives.length) {
            empty.hidden = false;
            empty.textContent = 'Для этого потока элективы ещё не опубликованы.';
            return;
        }
        empty.hidden = true;
        electives.forEach((elective) => grid.append(makeCard(elective)));
    }

    /* ------------------------------------------------------------- приоритеты */

    function fillPriorities() {
        prioritySelects.forEach((select) => {
            select.textContent = '';
            const placeholder = document.createElement('option');
            placeholder.value = '';
            placeholder.textContent = '— не выбран —';
            select.append(placeholder);
        });
        refreshOptions();
    }

    function refreshOptions() {
        const electives = state.streamId ? electivesForStream(state.streamId) : [];
        const chosen = prioritySelects.map((select) => select.value);
        prioritySelects.forEach((select, index) => {
            const keep = select.value;
            const keepText = select.options[select.selectedIndex]?.textContent;
            select.textContent = '';
            const placeholder = document.createElement('option');
            placeholder.value = '';
            placeholder.textContent = '— не выбран —';
            select.append(placeholder);

            electives.forEach((elective) => {
                const value = String(elective.id);
                const used = chosen.some((item, position) => position !== index && item === value);
                if (used) return;
                const option = document.createElement('option');
                option.value = value;
                option.textContent = elective.title;
                select.append(option);
            });

            if (keep && Array.from(select.options).some((option) => option.value === keep)) {
                select.value = keep;
            } else if (keep && keepText) {
                const own = document.createElement('option');
                own.value = keep;
                own.textContent = keepText;
                select.append(own);
                select.value = keep;
            }
        });
    }

    /* ------------------------------------------------------------- текущий выбор */

    function renderCurrent() {
        const box = byId('current-selection');
        if (!state.current) {
            box.hidden = true;
            return;
        }
        box.textContent = '';
        box.hidden = false;

        const title = document.createElement('strong');
        title.textContent = state.current.priorities.length ? 'Ваш выбор' : 'Заявка';
        box.append(title);

        const list = document.createElement('ol');
        list.className = 'selected-list';
        state.current.priorities.forEach((item) => {
            const row = document.createElement('li');
            row.textContent = item.title;
            list.append(row);
        });
        box.append(list);

        const note = document.createElement('div');
        note.className = 'meta';
        note.textContent = state.closed
            ? 'Кампания закрыта, выбор зафиксирован.'
            : 'Выбор можно изменить до закрытия кампании.';
        box.append(note);
    }

    function lockForm(closed) {
        const hasSubmission = Boolean(state.current);
        byId('stream').disabled = closed || hasSubmission;
        byId('full_name').disabled = closed || hasSubmission;
        byId('terms').disabled = closed;
        prioritySelects.forEach((select) => { select.disabled = closed; });
        byId('submit').disabled = closed;
        if (closed) {
            byId('submit').textContent = 'Выбор зафиксирован';
        } else {
            byId('submit').textContent = hasSubmission
                ? 'Изменить выбор'
                : 'Подтвердить и отправить выбор';
        }
    }

    function setClosed() {
        state.closed = true;
        lockForm(true);
        renderCurrent();
        loadResult();
    }

    /* ------------------------------------------------------------- запросы */

    function errorText(code) {
        const map = {
            stream_required: 'Выберите группу',
            name_invalid: 'Укажите ФИО полностью: фамилия, имя и отчество',
            choices_invalid: 'Нужно выбрать 3 разных электива',
            elective_unavailable: 'Электив недоступен для вашего потока',
            campaign_closed: 'Кампания закрыта, выбор больше не принимается',
            campaign_missing: 'Кампания выбора ещё не создана',
        };
        return map[code] || 'Не удалось сохранить выбор. Попробуйте ещё раз.';
    }

    async function saveChoice() {
        const error = byId('form-error');
        const ok = byId('form-ok');
        error.textContent = '';
        ok.textContent = '';

        const streamId = Number(byId('stream').value || 0);
        const fullName = byId('full_name').value.trim();
        const priorities = prioritySelects.map((select) => Number(select.value || 0));

        if (!streamId) {
            error.textContent = 'Выберите группу';
            return;
        }
        if (fullName.split(/\s+/).filter(Boolean).length < 2) {
            error.textContent = 'Укажите ФИО полностью';
            return;
        }
        if (priorities.some((id) => !id) || new Set(priorities).size !== 3) {
            error.textContent = 'Нужно выбрать 3 разных электива';
            return;
        }
        if (!byId('terms').checked) {
            error.textContent = 'Подтвердите, что ознакомлены с правилами квот';
            return;
        }

        const url = state.current ? '/api/submissions/me' : '/api/submissions';
        const method = state.current ? 'PUT' : 'POST';
        const body = state.current
            ? {priorities}
            : {stream_id: streamId, full_name: fullName, priorities, accept_terms: true};

        try {
            const response = await fetch(url, {
                method,
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify(body),
            });
            const payload = await response.json().catch(() => ({}));
            if (!response.ok) {
                error.textContent = errorText(payload.detail);
                if (payload.detail === 'campaign_closed') setClosed();
                return;
            }
            state.current = payload.submission;
            renderCurrent();
            ok.textContent = 'Выбор сохранён. Заявка привязана к вашему ФИО и группе.';
            lockForm(state.closed);
        } catch (exc) {
            error.textContent = 'Сеть недоступна. Попробуйте ещё раз.';
        }
    }

    async function loadExisting() {
        try {
            const response = await fetch('/api/submissions/me');
            if (response.status === 404) return;
            const payload = await response.json().catch(() => ({}));
            if (!payload.submission) return;

            state.current = payload.submission;
            const streamSelect = byId('stream');
            const streamId = String(payload.submission.stream.id);
            if (Array.from(streamSelect.options).some((option) => option.value === streamId)) {
                streamSelect.value = streamId;
            }
            state.streamId = payload.submission.stream.id;
            byId('full_name').value = payload.submission.full_name;
            renderCatalog();

            fillPriorities();
            payload.submission.priorities.forEach((item, index) => {
                const select = prioritySelects[index];
                if (!select) return;
                const value = String(item.elective_id);
                if (!Array.from(select.options).some((option) => option.value === value)) {
                    const option = document.createElement('option');
                    option.value = value;
                    option.textContent = item.title;
                    select.append(option);
                }
                select.value = value;
            });

            renderCurrent();
            lockForm(state.closed);
            if (payload.campaign_closed || state.closed) {
                state.closed = true;
                lockForm(true);
                loadResult();
            }
        } catch (exc) {
            /* молча: форма остаётся пустой */
        }
    }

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
                text.append(
                    `Вы распределены на электив «${result.elective.title}». ` +
                    `Сработал ${result.priority}-й приоритет.`
                );
                if (result.elective.teacher) {
                    text.append(` Преподаватель: ${result.elective.teacher}.`);
                }
            } else {
                text.append(
                    'Вы в листе ожидания: места по вашим приоритетам закончились. ' +
                    'Обратитесь в деканат для ручного распределения.'
                );
            }
            card.append(text);
        } catch (exc) {
            card.hidden = true;
        }
    }

    /* ------------------------------------------------------------- запуск */

    function attach() {
        byId('stream').addEventListener('change', onStreamChange);
        prioritySelects.forEach((select) => select.addEventListener('change', refreshOptions));
        byId('submit').addEventListener('click', saveChoice);
        setInterval(updateCountdown, 30000);
    }

    fillStreams();
    attach();
    renderBanner();
    fillPriorities();
    renderCatalog();
    if (state.closed) {
        lockForm(true);
    }
    loadExisting();
})();
