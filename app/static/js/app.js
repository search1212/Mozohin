/* Главная страница: каталог с выбором приоритета, попап деталей и форма. */
(() => {
    'use strict';

    const data = JSON.parse(document.getElementById('catalog-data').textContent);
    const byId = (id) => document.getElementById(id);
    const prioritySelects = [byId('p1'), byId('p2'), byId('p3')];
    const modal = byId('elective-dialog');

    const state = {
        streamId: null,
        current: null,
        closed: !data.campaign || data.campaign.status !== 'open',
        priorities: [null, null, null],
        modalElectiveId: null,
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

        if (campaign.status === 'closed' || state.closed) {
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
        state.priorities = [null, null, null];
        const stream = data.streams.find((item) => item.id === state.streamId);
        byId('stream-hint').textContent = stream
            ? stream.title
            : 'Код группы: год поступления и программа.';
        renderCatalog();
        syncPriorityUI();
    }

    /* ------------------------------------------------------------- каталог */

    function electivesForStream(streamId) {
        return data.electives.filter((elective) => elective.stream_ids.includes(streamId));
    }

    function findElective(electiveId) {
        return data.electives.find((elective) => elective.id === electiveId) || null;
    }

    function quotaFor(elective, streamId) {
        const entry = elective.stream_data[String(streamId)];
        if (!entry) return {limit: elective.capacity, enrolled: 0, remaining: elective.capacity};
        return entry;
    }

    function priorityOf(electiveId) {
        const index = state.priorities.indexOf(electiveId);
        return index < 0 ? 0 : index + 1;
    }

    function makePriorityGroup(electiveId, className) {
        const group = document.createElement('div');
        group.className = `priority-group ${className || ''}`.trim();
        for (let slot = 1; slot <= 3; slot += 1) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'priority-btn';
            button.textContent = String(slot);
            button.title = `${slot}-й приоритет`;
            button.dataset.elective = String(electiveId);
            button.dataset.priority = String(slot);
            button.addEventListener('click', () => onPriorityClick(electiveId, slot));
            group.append(button);
        }
        return group;
    }

    function makeCard(elective) {
        const card = document.createElement('article');
        card.className = 'card elective';
        card.dataset.elective = String(elective.id);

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
        const percent = quota.limit
            ? Math.min(100, Math.round((quota.enrolled / quota.limit) * 100))
            : 0;
        quotaBox.append(`Квота: ${quota.enrolled} / ${quota.limit} мест`);
        const progress = document.createElement('div');
        progress.className = 'progress';
        const bar = document.createElement('div');
        bar.className = 'bar' + (quota.enrolled >= quota.limit ? ' full' : '');
        bar.style.width = `${percent}%`;
        progress.append(bar);
        quotaBox.append(progress);
        card.append(quotaBox);

        const footer = document.createElement('div');
        footer.className = 'card-footer';

        const picker = document.createElement('div');
        picker.className = 'priority-picker';
        const pickerLabel = document.createElement('span');
        pickerLabel.className = 'priority-label';
        pickerLabel.textContent = 'Приоритет';
        picker.append(pickerLabel, makePriorityGroup(elective.id));

        const details = document.createElement('button');
        details.type = 'button';
        details.className = 'btn btn-ghost btn-sm';
        details.textContent = 'Подробнее';
        details.addEventListener('click', () => openElectiveModal(elective.id));

        footer.append(picker, details);
        card.append(footer);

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
        syncPriorityUI();
    }

    /* ------------------------------------------------------------- приоритеты */

    function setPriority(electiveId, slot) {
        if (!electiveId) return;
        const index = slot - 1;
        if (state.priorities[index] === electiveId) return;

        const previousIndex = state.priorities.indexOf(electiveId);
        const occupant = state.priorities[index];
        state.priorities[index] = electiveId;
        if (previousIndex >= 0 && previousIndex !== index) {
            state.priorities[previousIndex] = occupant === electiveId ? null : occupant;
        }
    }

    function clearPriority(electiveId) {
        const index = state.priorities.indexOf(electiveId);
        if (index >= 0) state.priorities[index] = null;
    }

    function onPriorityClick(electiveId, slot) {
        if (state.closed || !state.streamId) return;
        if (state.priorities[slot - 1] === electiveId) {
            clearPriority(electiveId);
        } else {
            setPriority(electiveId, slot);
        }
        syncPriorityUI();
    }

    function onSelectChange(index) {
        const value = Number(prioritySelects[index].value || 0);
        if (!value) {
            state.priorities[index] = null;
        } else {
            setPriority(value, index + 1);
        }
        syncPriorityUI();
    }

    function renderPriorityButtons() {
        document.querySelectorAll('.priority-btn').forEach((button) => {
            const electiveId = Number(button.dataset.elective);
            const slot = Number(button.dataset.priority);
            const active = state.priorities[slot - 1] === electiveId;
            button.classList.toggle('active', active);
            button.setAttribute('aria-pressed', active ? 'true' : 'false');
            button.disabled = state.closed || !state.streamId;
        });
    }

    function renderPrioritySelects() {
        const electives = state.streamId ? electivesForStream(state.streamId) : [];
        prioritySelects.forEach((select, index) => {
            select.textContent = '';
            const placeholder = document.createElement('option');
            placeholder.value = '';
            placeholder.textContent = '— не выбран —';
            select.append(placeholder);

            electives.forEach((elective) => {
                const option = document.createElement('option');
                option.value = String(elective.id);
                option.textContent = elective.title;
                option.disabled = state.priorities.some(
                    (item, position) => position !== index && item === elective.id
                );
                select.append(option);
            });

            select.value = state.priorities[index] ? String(state.priorities[index]) : '';
            select.disabled = state.closed || !state.streamId;
        });
    }

    function syncPriorityUI() {
        renderPriorityButtons();
        renderPrioritySelects();
        renderModalPriority();
    }

    /* ------------------------------------------------------------- попап */

    function fillQuota(elective, container) {
        const quota = quotaFor(elective, state.streamId);
        container.textContent = `Квота: ${quota.enrolled} / ${quota.limit} мест`;
        const progress = document.createElement('div');
        progress.className = 'progress';
        const bar = document.createElement('div');
        bar.className = 'bar' + (quota.enrolled >= quota.limit ? ' full' : '');
        const percent = quota.limit
            ? Math.min(100, Math.round((quota.enrolled / quota.limit) * 100))
            : 0;
        bar.style.width = `${percent}%`;
        progress.append(bar);
        container.append(progress);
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

        const teacher = byId('modal-teacher');
        teacher.textContent = elective.teacher
            ? `Преподаватель: ${elective.teacher}`
            : 'Преподаватель не указан';

        fillQuota(elective, byId('modal-quota'));
        byId('modal-description').textContent = elective.description || elective.short_description;

        const bioWrap = byId('modal-bio-wrap');
        if (elective.teacher_bio) {
            bioWrap.hidden = false;
            byId('modal-bio').textContent = elective.teacher_bio;
        } else {
            bioWrap.hidden = true;
        }

        const group = byId('modal-priorities');
        group.textContent = '';
        group.append(makePriorityGroup(elective.id, 'modal-group'));

        renderModalPriority();
        modal.showModal();
    }

    function renderModalPriority() {
        const group = byId('modal-priorities');
        if (!group || !state.modalElectiveId) return;
        group.querySelectorAll('.priority-btn').forEach((button) => {
            const slot = Number(button.dataset.priority);
            const active = state.priorities[slot - 1] === state.modalElectiveId;
            button.classList.toggle('active', active);
            button.disabled = state.closed || !state.streamId;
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
        title.textContent = 'Ваш выбор';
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

    /* ------------------------------------------------------------- блокировки */

    function lockForm(closed) {
        const hasSubmission = Boolean(state.current);
        byId('stream').disabled = closed || hasSubmission;
        byId('full_name').disabled = closed || hasSubmission;
        byId('terms').disabled = closed;
        byId('submit').disabled = closed;
        if (closed) {
            byId('submit').textContent = 'Выбор зафиксирован';
        } else {
            byId('submit').textContent = hasSubmission
                ? 'Изменить выбор'
                : 'Подтвердить и отправить выбор';
        }
        syncPriorityUI();
    }

    function setClosed() {
        state.closed = true;
        lockForm(true);
        renderBanner();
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
        const priorities = state.priorities.slice();

        if (!streamId) {
            error.textContent = 'Выберите группу';
            return;
        }
        if (fullName.split(/\s+/).filter(Boolean).length < 2) {
            error.textContent = 'Укажите ФИО полностью';
            return;
        }
        if (priorities.some((item) => item === null) || new Set(priorities).size !== 3) {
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

    function applySubmission(submission) {
        state.current = submission;
        state.priorities = [null, null, null];
        submission.priorities.forEach((item, index) => {
            if (index < 3) state.priorities[index] = item.elective_id;
        });

        const streamSelect = byId('stream');
        const streamId = String(submission.stream.id);
        if (Array.from(streamSelect.options).some((option) => option.value === streamId)) {
            streamSelect.value = streamId;
        }
        state.streamId = submission.stream.id;
        byId('full_name').value = submission.full_name;

        renderCatalog();
        syncPriorityUI();
        renderCurrent();
        lockForm(state.closed);
    }

    async function loadExisting() {
        try {
            const response = await fetch('/api/submissions/me');
            if (response.status === 404) return;
            const payload = await response.json().catch(() => ({}));
            if (!payload.submission) return;
            if (payload.campaign_closed || state.closed) state.closed = true;
            applySubmission(payload.submission);
            if (state.closed) loadResult();
        } catch (exc) {
            /* форма остаётся пустой */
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
        prioritySelects.forEach((select, index) => {
            select.addEventListener('change', () => onSelectChange(index));
        });
        byId('submit').addEventListener('click', saveChoice);
        byId('modal-close').addEventListener('click', () => modal.close());
        byId('modal-x').addEventListener('click', () => modal.close());
        modal.addEventListener('close', () => { state.modalElectiveId = null; });
        setInterval(updateCountdown, 30000);
    }

    fillStreams();
    attach();
    renderBanner();
    syncPriorityUI();
    renderCatalog();
    if (state.closed) lockForm(true);
    loadExisting();
})();
