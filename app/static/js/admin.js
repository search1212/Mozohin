/* Админка: кампании, потоки, элективы, импорт и результаты. */
(() => {
    'use strict';

    const $ = (id) => document.getElementById(id);
    let state = JSON.parse($('state-data').textContent);
    let editingStreamId = null;
    let editingElectiveId = null;
    let editingCampaign = null;
    let draftItems = [];
    let draftBatchId = null;
    let statsLoaded = false;

    /* ------------------------------------------------------------- утилиты */

    function toast(message) {
        const node = $('toast');
        node.textContent = message;
        node.classList.add('show');
        window.clearTimeout(toast.timer);
        toast.timer = window.setTimeout(() => node.classList.remove('show'), 2800);
    }

    const ERROR_TEXT = {
        capacity_full: 'На элективе нет свободных мест',
        campaign_open: 'Сначала закройте кампанию',
        campaign_closed: 'Кампания закрыта',
        campaign_already_open: 'Другая кампания уже открыта',
        campaign_title_invalid: 'Название кампании: от 3 до 200 символов',
        campaign_dates_invalid: 'Проверьте даты: закрытие должно быть позже открытия и в будущем',
        campaign_not_draft: 'Удалить можно только черновик кампании',
        campaign_not_found: 'Кампания не найдена',
        elective_unavailable: 'Электив недоступен этому потоку',
        stream_exists: 'Поток с таким кодом уже есть',
        stream_code_invalid: 'Код группы должен быть вида 23-ИСбо',
        stream_in_use: 'У потока есть заявки — деактивируйте его',
        elective_in_use: 'На электив есть назначения — деактивируйте его',
        elective_title_invalid: 'Название: от 3 до 200 символов',
        elective_capacity_invalid: 'Вместимость: от 1 до 500',
        elective_min_capacity_invalid: 'Минимальный набор: от 0 до вместимости',
        invalid_password: 'Неверный пароль',
        unauthorized: 'Сессия истекла, войдите заново',
    };

    function errorText(error) {
        return ERROR_TEXT[error.code] || 'Не удалось выполнить действие';
    }

    async function api(url, method = 'GET', body) {
        const options = {method, headers: {}};
        if (body !== undefined) {
            options.headers['Content-Type'] = 'application/json';
            options.body = JSON.stringify(body);
        }
        const response = await fetch(url, options);
        if (response.status === 401) {
            window.location.href = '/admin/login';
            throw new Error('unauthorized');
        }
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            const error = new Error(data.detail || 'request_failed');
            error.code = data.detail || 'request_failed';
            throw error;
        }
        return data;
    }

    function formatTs(seconds) {
        if (!seconds) return '—';
        const date = new Date(seconds * 1000);
        return date.toLocaleString('ru-RU', {
            day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit',
        });
    }

    function toLocalInput(seconds) {
        if (!seconds) return '';
        const date = new Date(seconds * 1000);
        const pad = (n) => String(n).padStart(2, '0');
        return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
            `T${pad(date.getHours())}:${pad(date.getMinutes())}`;
    }

    function fromLocalInput(value) {
        if (!value) return null;
        const time = new Date(value).getTime();
        return Number.isFinite(time) ? Math.floor(time / 1000) : null;
    }

    function badge(status) {
        const map = {
            draft: ['badge badge-warn', 'черновик'],
            open: ['badge badge-ok', 'идёт выбор'],
            closed: ['badge badge-danger', 'закрыта'],
        };
        const [className, label] = map[status] || ['badge', status];
        const node = document.createElement('span');
        node.className = className;
        node.textContent = label;
        return node;
    }

    /* ------------------------------------------------------------- вкладки */

    function activateTab(name) {
        document.querySelectorAll('.tab').forEach((tab) => {
            tab.classList.toggle('active', tab.dataset.tab === name);
        });
        document.querySelectorAll('.panel').forEach((panel) => {
            panel.classList.toggle('active', panel.id === `panel-${name}`);
        });
        if (name === 'results') loadStats();
    }

    /* ------------------------------------------------------------- кампании */

    function renderCampaigns() {
        const current = state.current;
        $('campaign-badge').textContent = current
            ? `${current.title} · ${current.status_label}`
            : 'кампания не создана';

        const box = $('campaign-current');
        box.textContent = '';
        if (!current) {
            box.append('Кампания ещё не создана. Создайте её ниже и откройте приём выбора.');
        } else {
            const head = document.createElement('div');
            head.className = 'panel-head';
            const title = document.createElement('h3');
            title.textContent = current.title;
            head.append(title, badge(current.status));
            box.append(head);

            const facts = document.createElement('div');
            facts.className = 'form-grid';
            const rows = [
                ['Открытие', formatTs(current.opens_at)],
                ['Плановое закрытие', formatTs(current.closes_at)],
                ['Заявок', String(current.submissions ?? 0)],
            ];
            rows.forEach(([label, value]) => {
                const cell = document.createElement('div');
                cell.className = 'meta';
                const strong = document.createElement('b');
                strong.textContent = `${label}: `;
                cell.append(strong, value);
                facts.append(cell);
            });
            box.append(facts);

            const actions = document.createElement('div');
            actions.style.cssText = 'display:flex; gap:8px; flex-wrap:wrap; margin-top:12px;';
            if (current.status !== 'open') {
                const openBtn = document.createElement('button');
                openBtn.className = 'btn';
                openBtn.textContent = 'Открыть приём выбора';
                openBtn.addEventListener('click', () => openCampaign(current.id));
                actions.append(openBtn);
            }
            if (current.status === 'open') {
                const closeBtn = document.createElement('button');
                closeBtn.className = 'btn btn-danger';
                closeBtn.textContent = 'Закрыть досрочно и распределить';
                closeBtn.addEventListener('click', () => closeCampaign(current.id));
                actions.append(closeBtn);
            }
            box.append(actions);
        }

        const list = $('campaign-list');
        list.textContent = '';
        state.campaigns.forEach((campaign) => {
            const card = document.createElement('div');
            card.className = 'card campaign-card';

            const line = document.createElement('div');
            line.className = 'line';
            const name = document.createElement('strong');
            name.textContent = campaign.title;
            line.append(name, badge(campaign.status));
            card.append(line);

            const dates = document.createElement('div');
            dates.className = 'line';
            const left = document.createElement('span');
            left.textContent = `Заявок: ${campaign.submissions}`;
            const right = document.createElement('span');
            right.textContent = `Закрытие: ${formatTs(campaign.closes_at)}`;
            dates.append(left, right);
            card.append(dates);

            const actions = document.createElement('div');
            actions.className = 'row-actions';
            if (campaign.status !== 'open') {
                const openBtn = document.createElement('button');
                openBtn.className = 'btn btn-sm';
                openBtn.textContent = 'Открыть';
                openBtn.addEventListener('click', () => openCampaign(campaign.id));
                actions.append(openBtn);
            }
            if (campaign.status === 'open') {
                const closeBtn = document.createElement('button');
                closeBtn.className = 'btn btn-sm btn-danger';
                closeBtn.textContent = 'Закрыть и распределить';
                closeBtn.addEventListener('click', () => closeCampaign(campaign.id));
                actions.append(closeBtn);
            }
            const editBtn = document.createElement('button');
            editBtn.className = 'btn btn-sm btn-ghost';
            editBtn.textContent = 'Изменить';
            editBtn.addEventListener('click', () => openCampaignDialog(campaign));
            actions.append(editBtn);
            if (campaign.status === 'draft') {
                const removeBtn = document.createElement('button');
                removeBtn.className = 'btn btn-sm btn-danger';
                removeBtn.textContent = 'Удалить';
                removeBtn.addEventListener('click', () => deleteCampaign(campaign));
                actions.append(removeBtn);
            }
            card.append(actions);
            list.append(card);
        });
    }

    async function openCampaign(campaignId) {
        try {
            await api(`/api/admin/campaigns/${campaignId}/open`, 'POST');
            await refreshState();
            toast('Кампания открыта');
        } catch (error) {
            toast(errorText(error));
        }
    }

    async function closeCampaign(campaignId) {
        if (!window.confirm('Закрыть кампанию и распределить студентов по элективам?')) return;
        try {
            const summary = await api(`/api/admin/campaigns/${campaignId}/close`, 'POST');
            await refreshState();
            statsLoaded = false;
            toast(
                `Распределено ${summary.assigned ?? 0} из ${summary.submissions ?? 0}, ` +
                `лист ожидания: ${summary.waitlist ?? 0}`
            );
            activateTab('results');
        } catch (error) {
            toast(errorText(error));
        }
    }

    async function createCampaign(event) {
        event.preventDefault();
        const error = $('campaign-error');
        error.textContent = '';
        const title = $('campaign-title').value.trim();
        const closesAt = fromLocalInput($('campaign-closes').value);
        if (!title || !closesAt) {
            error.textContent = 'Укажите название и дату закрытия';
            return;
        }
        try {
            await api('/api/admin/campaigns', 'POST', {title, closes_at: closesAt});
            $('campaign-title').value = '';
            $('campaign-closes').value = '';
            await refreshState();
            toast('Кампания создана как черновик');
        } catch (err) {
            error.textContent = errorText(err);
        }
    }

    function openCampaignDialog(campaign) {
        editingCampaign = campaign;
        $('campaign-dialog-title').textContent = `Кампания: ${campaign.title}`;
        $('campaign-edit-title').value = campaign.title;
        const closed = campaign.status === 'closed';
        $('campaign-edit-opens').value = toLocalInput(campaign.opens_at);
        $('campaign-edit-closes').value = toLocalInput(campaign.closes_at);
        $('campaign-edit-opens').disabled = closed;
        $('campaign-edit-closes').disabled = closed;
        $('campaign-edit-hint').textContent = closed
            ? 'Кампания закрыта: можно изменить только название.'
            : 'Дата закрытия должна быть позже даты открытия.';
        $('campaign-dialog').showModal();
    }

    async function saveCampaignEdit(event) {
        event.preventDefault();
        if (!editingCampaign) return;
        const title = $('campaign-edit-title').value.trim();
        const opensAt = fromLocalInput($('campaign-edit-opens').value);
        const closesAt = fromLocalInput($('campaign-edit-closes').value);
        if (!title) {
            toast('Укажите название кампании');
            return;
        }
        const payload = {title};
        if (editingCampaign.status !== 'closed') {
            if (!opensAt || !closesAt) {
                toast('Укажите даты открытия и закрытия');
                return;
            }
            payload.opens_at = opensAt;
            payload.closes_at = closesAt;
        }
        try {
            await api(`/api/admin/campaigns/${editingCampaign.id}`, 'PATCH', payload);
            $('campaign-dialog').close();
            editingCampaign = null;
            await refreshState();
            toast('Кампания обновлена');
        } catch (error) {
            toast(errorText(error));
        }
    }

    async function deleteCampaign(campaign) {
        if (!window.confirm(
            `Удалить кампанию «${campaign.title}»? Черновик и его данные будут удалены безвозвратно.`
        )) return;
        try {
            await api(`/api/admin/campaigns/${campaign.id}`, 'DELETE');
            await refreshState();
            toast('Кампания удалена');
        } catch (error) {
            toast(errorText(error));
        }
    }

    /* ------------------------------------------------------------- потоки */

    function renderStreams() {
        const rows = $('stream-rows');
        rows.textContent = '';
        state.streams.forEach((stream) => {
            const tr = document.createElement('tr');
            const code = document.createElement('td');
            code.textContent = stream.code;
            const course = document.createElement('td');
            course.textContent = `${stream.course} курс`;
            const title = document.createElement('td');
            title.textContent = stream.title || '—';
            const status = document.createElement('td');
            status.append(badge(stream.is_active ? 'open' : 'draft'));
            if (!stream.is_active) status.lastChild.textContent = 'скрыт';
            const actions = document.createElement('td');
            const edit = document.createElement('button');
            edit.className = 'btn btn-sm btn-ghost';
            edit.textContent = 'Изменить';
            edit.addEventListener('click', () => openStreamDialog(stream));
            const remove = document.createElement('button');
            remove.className = 'btn btn-sm btn-danger';
            remove.textContent = 'Удалить';
            remove.addEventListener('click', () => deleteStream(stream.id));
            actions.append(edit, remove);
            tr.append(code, course, title, status, actions);
            rows.append(tr);
        });
    }

    function openStreamDialog(stream) {
        editingStreamId = stream ? stream.id : null;
        $('stream-dialog-title').textContent = stream ? `Поток ${stream.code}` : 'Новый поток';
        $('stream-code').value = stream ? stream.code : '';
        $('stream-course').value = stream ? `${stream.course} курс` : 'Определится по шифру';
        $('stream-title').value = stream ? stream.title || '' : '';
        $('stream-active').checked = stream ? stream.is_active : true;
        $('stream-dialog').showModal();
    }

    async function saveStream(event) {
        event.preventDefault();
        const payload = {
            code: $('stream-code').value.trim(),
            title: $('stream-title').value.trim(),
            is_active: $('stream-active').checked,
        };
        try {
            if (editingStreamId) {
                await api(`/api/admin/streams/${editingStreamId}`, 'PATCH', payload);
            } else {
                await api('/api/admin/streams', 'POST', payload);
            }
            $('stream-dialog').close();
            await refreshState();
            toast('Поток сохранён');
        } catch (error) {
            toast(errorText(error));
        }
    }

    async function deleteStream(streamId) {
        if (!window.confirm('Удалить поток? Действие необратимо.')) return;
        try {
            await api(`/api/admin/streams/${streamId}`, 'DELETE');
            await refreshState();
            toast('Поток удалён');
        } catch (error) {
            toast(errorText(error));
        }
    }

    /* ------------------------------------------------------------- элективы */

    function renderElectives() {
        const grid = $('elective-grid');
        grid.textContent = '';
        state.electives.forEach((elective) => {
            const card = document.createElement('div');
            card.className = 'card admin-card';

            const chips = document.createElement('div');
            chips.className = 'chips';
            const quota = document.createElement('span');
            quota.className = 'chip';
            quota.textContent = `Записано ${elective.enrolled} / ${elective.capacity}`;
            chips.append(quota);
            if (!elective.is_active) {
                const hidden = document.createElement('span');
                hidden.className = 'chip chip-soft';
                hidden.textContent = 'не в каталоге';
                chips.append(hidden);
            }
            card.append(chips);

            const title = document.createElement('h3');
            title.textContent = elective.title;
            card.append(title);

            const teacher = document.createElement('p');
            teacher.className = 'meta';
            teacher.textContent = elective.teacher || 'Преподаватель не указан';
            card.append(teacher);

            const streams = document.createElement('p');
            streams.className = 'meta';
            streams.textContent = elective.streams.length
                ? 'Потоки: ' + elective.streams.map((link) => link.code).join(', ')
                : 'Потоки не привязаны';
            card.append(streams);

            const actions = document.createElement('div');
            actions.className = 'row-actions';
            const edit = document.createElement('button');
            edit.className = 'btn btn-sm btn-ghost';
            edit.textContent = 'Изменить';
            edit.addEventListener('click', () => openElectiveDialog(elective));
            const remove = document.createElement('button');
            remove.className = 'btn btn-sm btn-danger';
            remove.textContent = 'Удалить';
            remove.addEventListener('click', () => deleteElective(elective.id));
            actions.append(edit, remove);
            card.append(actions);

            grid.append(card);
        });
    }

    function buildElectiveLinks(selectedLinks) {
        const box = $('e-links');
        box.textContent = '';
        state.streams.forEach((stream) => {
            const existing = (selectedLinks || []).find((link) => link.stream_id === stream.id);
            const row = document.createElement('div');
            row.className = 'link-row';

            const label = document.createElement('label');
            const checkbox = document.createElement('input');
            checkbox.type = 'checkbox';
            checkbox.checked = Boolean(existing);
            checkbox.dataset.streamId = String(stream.id);
            checkbox.className = 'link-check';
            const span = document.createElement('span');
            span.textContent = `${stream.code} · ${stream.course} курс`;
            label.append(checkbox, span);

            row.append(label);
            box.append(row);
        });
    }

    function openElectiveDialog(elective) {
        editingElectiveId = elective ? elective.id : null;
        $('elective-dialog-title').textContent = elective ? 'Редактирование электива' : 'Новый электив';
        $('e-title').value = elective ? elective.title : '';
        $('e-short').value = elective ? elective.short_description : '';
        $('e-description').value = elective ? elective.description : '';
        $('e-teacher').value = elective ? elective.teacher : '';
        $('e-teacher-bio').value = elective ? elective.teacher_bio : '';
        $('e-capacity').value = elective ? elective.capacity : 30;
        $('e-min').value = elective ? elective.min_capacity : 10;
        $('e-sort').value = elective ? elective.sort_order : 0;
        $('e-notes').value = elective ? elective.notes : '';
        $('e-active').checked = elective ? elective.is_active : true;
        buildElectiveLinks(elective ? elective.streams : []);
        $('elective-dialog').showModal();
    }

    function collectElectivePayload() {
        const links = [];
        document.querySelectorAll('#e-links .link-check').forEach((checkbox) => {
            if (!checkbox.checked) return;
            links.push({stream_id: Number(checkbox.dataset.streamId), capacity: null});
        });
        return {
            title: $('e-title').value.trim(),
            short_description: $('e-short').value.trim(),
            description: $('e-description').value.trim(),
            teacher: $('e-teacher').value.trim(),
            teacher_bio: $('e-teacher-bio').value.trim(),
            capacity: Number($('e-capacity').value || 0),
            min_capacity: Number($('e-min').value || 0),
            sort_order: Number($('e-sort').value || 0),
            notes: $('e-notes').value.trim(),
            is_active: $('e-active').checked,
            links,
        };
    }

    async function saveElective(event) {
        event.preventDefault();
        const payload = collectElectivePayload();
        try {
            if (editingElectiveId) {
                await api(`/api/admin/electives/${editingElectiveId}`, 'PATCH', payload);
            } else {
                await api('/api/admin/electives', 'POST', payload);
            }
            $('elective-dialog').close();
            await refreshState();
            toast('Электив сохранён');
        } catch (error) {
            toast(errorText(error));
        }
    }

    async function deleteElective(electiveId) {
        if (!window.confirm('Удалить электив? Если на него есть назначения — удаление будет отклонено.')) return;
        try {
            await api(`/api/admin/electives/${electiveId}`, 'DELETE');
            await refreshState();
            toast('Электив удалён');
        } catch (error) {
            toast(errorText(error));
        }
    }

    /* ------------------------------------------------------------- импорт */

    function renderImportStreams() {
        const box = $('import-streams');
        box.textContent = '';
        state.streams.forEach((stream) => {
            const label = document.createElement('label');
            label.className = 'chip chip-soft';
            label.style.cursor = 'pointer';
            const checkbox = document.createElement('input');
            checkbox.type = 'checkbox';
            checkbox.value = String(stream.id);
            checkbox.className = 'import-stream';
            checkbox.style.marginRight = '6px';
            checkbox.checked = stream.is_active;
            label.append(checkbox, stream.code);
            box.append(label);
        });
    }

    function selectedImportStreams() {
        return Array.from(document.querySelectorAll('.import-stream'))
            .filter((node) => node.checked)
            .map((node) => Number(node.value));
    }

    function renderDraft() {
        const box = $('import-draft');
        box.textContent = '';
        if (!draftItems.length) return;

        const wrapper = document.createElement('div');
        wrapper.className = 'table-wrap';
        const table = document.createElement('table');
        table.className = 'draft-table';
        table.innerHTML = `
            <thead>
            <tr>
                <th style="min-width:200px">Название</th>
                <th style="min-width:180px">Краткое описание</th>
                <th style="min-width:260px">Описание</th>
                <th style="min-width:160px">Преподаватель</th>
                <th style="min-width:180px">О преподавателе</th>
                <th style="width:90px">Мест</th>
                <th style="width:90px">Мин.</th>
                <th style="width:70px">Активен</th>
            </tr>
            </thead>
            <tbody></tbody>`;
        const tbody = table.querySelector('tbody');

        draftItems.forEach((item) => {
            const tr = document.createElement('tr');
            tr.append(
                cellInput('d-title', item.title),
                cellInput('d-short', item.short_description),
                cellTextarea('d-description', item.description),
                cellInput('d-teacher', item.teacher),
                cellTextarea('d-bio', item.teacher_bio),
                cellInput('d-capacity', item.capacity, 'number'),
                cellInput('d-min', item.min_capacity, 'number'),
                cellCheckbox('d-active', item.is_active)
            );
            tbody.append(tr);
        });

        wrapper.append(table);
        const counter = document.createElement('p');
        counter.className = 'meta';
        counter.style.marginTop = '10px';
        counter.textContent = `Черновик: ${draftItems.length} шт. Проверьте поля и сохраните.`;
        box.append(wrapper, counter);
    }

    function cellInput(className, value, type = 'text') {
        const cell = document.createElement('td');
        const input = document.createElement('input');
        input.type = type;
        input.className = className;
        input.value = value ?? '';
        cell.append(input);
        return cell;
    }

    function cellTextarea(className, value) {
        const cell = document.createElement('td');
        const area = document.createElement('textarea');
        area.className = className;
        area.value = value ?? '';
        cell.append(area);
        return cell;
    }

    function cellCheckbox(className, checked) {
        const cell = document.createElement('td');
        const input = document.createElement('input');
        input.type = 'checkbox';
        input.className = className;
        input.checked = Boolean(checked);
        cell.append(input);
        return cell;
    }

    async function parseImport() {
        const error = $('import-error');
        error.textContent = '';
        const text = $('import-text').value.trim();
        if (text.length < 20) {
            error.textContent = 'Вставьте текст с описанием элективов';
            return;
        }
        $('import-parse').disabled = true;
        try {
            const data = await api('/api/admin/import/preview', 'POST', {text});
            draftItems = data.items;
            draftBatchId = data.batch_id;
            const source = $('import-source');
            source.hidden = false;
            source.textContent = data.source === 'model'
                ? `разбор моделью: ${data.model}`
                : 'разбор локальным парсером';
            renderDraft();
            $('import-save').disabled = !draftItems.length;
            toast(`Найдено элективов: ${draftItems.length}`);
        } catch (err) {
            error.textContent = errorText(err);
        } finally {
            $('import-parse').disabled = false;
        }
    }

    async function saveImport() {
        const error = $('import-error');
        error.textContent = '';
        const rows = Array.from(document.querySelectorAll('#import-draft tbody tr'));
        const items = rows.map((row) => ({
            title: row.querySelector('.d-title').value.trim(),
            short_description: row.querySelector('.d-short').value.trim(),
            description: row.querySelector('.d-description').value.trim(),
            teacher: row.querySelector('.d-teacher').value.trim(),
            teacher_bio: row.querySelector('.d-bio').value.trim(),
            capacity: Number(row.querySelector('.d-capacity').value || 30),
            min_capacity: Number(row.querySelector('.d-min').value || 0),
            is_active: row.querySelector('.d-active').checked,
            notes: '',
        }));
        if (!items.length) {
            error.textContent = 'Черновик пуст';
            return;
        }
        try {
            const result = await api('/api/admin/import/save', 'POST', {
                batch_id: draftBatchId,
                stream_ids: selectedImportStreams(),
                items,
            });
            toast(
                `Создано: ${result.created}` +
                (result.skipped.length ? `, пропущено: ${result.skipped.length}` : '')
            );
            draftItems = [];
            draftBatchId = null;
            $('import-draft').textContent = '';
            $('import-save').disabled = true;
            $('import-source').hidden = true;
            await refreshState();
        } catch (err) {
            error.textContent = errorText(err);
        }
    }

    /* ------------------------------------------------------------- результаты */

    function statBox(value, label) {
        const box = document.createElement('div');
        box.className = 'stat';
        const strong = document.createElement('b');
        strong.textContent = String(value);
        const caption = document.createElement('span');
        caption.textContent = label;
        box.append(strong, caption);
        return box;
    }

    function assignSelect(student, currentElectiveId) {
        const select = document.createElement('select');
        const placeholder = document.createElement('option');
        placeholder.value = '';
        placeholder.textContent = '— лист ожидания —';
        select.append(placeholder);

        state.electives
            .filter((elective) => elective.stream_ids.includes(student.stream_id))
            .forEach((elective) => {
                const option = document.createElement('option');
                option.value = String(elective.id);
                option.textContent = elective.title;
                select.append(option);
            });
        select.value = currentElectiveId ? String(currentElectiveId) : '';
        select.addEventListener('change', () => {
            const value = select.value ? Number(select.value) : null;
            reassign(student.submission_id, value);
        });
        return select;
    }

    async function reassign(submissionId, electiveId) {
        try {
            await api('/api/admin/assignments', 'POST', {
                submission_id: submissionId,
                elective_id: electiveId,
            });
            toast('Назначение обновлено');
            await loadStats();
        } catch (error) {
            toast(errorText(error));
            await loadStats();
        }
    }

    function renderStats(stats) {
        const root = $('results');
        root.textContent = '';
        if (!stats) {
            root.append('Кампания не найдена.');
            return;
        }

        $('results-csv').href = `/api/admin/stats.csv?campaign_id=${stats.campaign.id}`;

        const head = document.createElement('div');
        head.className = 'panel-head';
        const title = document.createElement('h3');
        title.textContent = stats.campaign.title;
        head.append(title, badge(stats.campaign.status));
        root.append(head);

        if (stats.campaign.status !== 'closed') {
            const note = document.createElement('p');
            note.className = 'meta';
            note.textContent = 'Кампания ещё открыта: цифры предварительные, распределение запустится при закрытии.';
            root.append(note);
        }

        const grid = document.createElement('div');
        grid.className = 'stat-grid';
        grid.append(
            statBox(stats.totals.submissions, 'заявок'),
            statBox(stats.totals.assigned, 'распределено'),
            statBox(stats.totals.waitlist, 'лист ожидания')
        );
        root.append(grid);

        if (stats.by_stream.length) {
            const wrap = document.createElement('div');
            wrap.className = 'table-wrap';
            wrap.style.marginBottom = '18px';
            const table = document.createElement('table');
            table.innerHTML = '<thead><tr><th>Поток</th><th>Заявок</th><th>Распределено</th></tr></thead>';
            const tbody = document.createElement('tbody');
            stats.by_stream.forEach((row) => {
                const tr = document.createElement('tr');
                tr.append(
                    textCell(row.code),
                    textCell(row.submissions),
                    textCell(row.assigned)
                );
                tbody.append(tr);
            });
            table.append(tbody);
            wrap.append(table);
            root.append(wrap);
        }

        stats.electives.forEach((elective) => root.append(electiveBlock(elective)));

        root.append(waitlistBlock(stats.waitlist));
    }

    function textCell(value) {
        const td = document.createElement('td');
        td.textContent = String(value ?? '');
        return td;
    }

    function electiveBlock(elective) {
        const card = document.createElement('div');
        card.className = 'card';
        card.style.marginBottom = '14px';

        const head = document.createElement('div');
        head.className = 'panel-head';
        const title = document.createElement('h3');
        title.textContent = elective.title;
        const quota = document.createElement('span');
        quota.className = 'badge';
        quota.textContent = `${elective.enrolled} / ${elective.capacity} мест`;
        head.append(title, quota);
        card.append(head);

        const meta = document.createElement('p');
        meta.className = 'meta';
        meta.textContent = elective.teacher || 'Преподаватель не указан';
        card.append(meta);

        if (elective.cancelled) {
            const warn = document.createElement('p');
            warn.className = 'badge badge-danger';
            warn.textContent = `не набран минимум (${elective.min_capacity})`;
            card.append(warn);
        }

        if (elective.students.length) {
            const wrap = document.createElement('div');
            wrap.className = 'table-wrap';
            const table = document.createElement('table');
            table.innerHTML =
                '<thead><tr><th>ФИО</th><th>Поток</th><th>Назначение</th></tr></thead>';
            const tbody = document.createElement('tbody');
            elective.students.forEach((student) => {
                const tr = document.createElement('tr');
                tr.append(
                    textCell(student.full_name),
                    textCell(student.stream_code)
                );
                const actionCell = document.createElement('td');
                actionCell.append(assignSelect(student, elective.id));
                tr.append(actionCell);
                tbody.append(tr);
            });
            table.append(tbody);
            wrap.append(table);
            card.append(wrap);
        } else {
            const empty = document.createElement('p');
            empty.className = 'meta';
            empty.textContent = 'Пока никто не записан.';
            card.append(empty);
        }
        return card;
    }

    function waitlistBlock(waitlist) {
        const card = document.createElement('div');
        card.className = 'card';

        const head = document.createElement('div');
        head.className = 'panel-head';
        const title = document.createElement('h3');
        title.textContent = 'Лист ожидания';
        head.append(title);
        card.append(head);

        if (!waitlist.length) {
            const empty = document.createElement('p');
            empty.className = 'meta';
            empty.textContent = 'Все студенты распределены.';
            card.append(empty);
            return card;
        }

        const wrap = document.createElement('div');
        wrap.className = 'table-wrap';
        const table = document.createElement('table');
        table.innerHTML =
            '<thead><tr><th>ФИО</th><th>Поток</th><th>Выбранный электив</th><th>Назначение</th></tr></thead>';
        const tbody = document.createElement('tbody');
        waitlist.forEach((student) => {
            const tr = document.createElement('tr');
            tr.append(
                textCell(student.full_name),
                textCell(student.stream_code),
                textCell(
                    student.priorities
                        .map((item) => item.title)
                        .join(' · ')
                )
            );
            const actionCell = document.createElement('td');
            actionCell.append(assignSelect(student, null));
            tr.append(actionCell);
            tbody.append(tr);
        });
        table.append(tbody);
        wrap.append(table);
        card.append(wrap);
        return card;
    }

    async function loadStats() {
        if (!state.current) {
            const root = $('results');
            root.textContent = 'Кампания ещё не создана.';
            return;
        }
        try {
            const stats = await api(`/api/admin/stats?campaign_id=${state.current.id}`);
            statsLoaded = true;
            renderStats(stats);
        } catch (error) {
            $('results').textContent = 'Не удалось загрузить статистику';
        }
    }

    /* ------------------------------------------------------------- запуск */

    async function refreshState() {
        const data = await api('/api/admin/state');
        state = data;
        renderCampaigns();
        renderStreams();
        renderElectives();
        renderImportStreams();
        if (statsLoaded && $('panel-results').classList.contains('active')) {
            await loadStats();
        }
    }

    function bind() {
        document.querySelectorAll('.tab').forEach((tab) => {
            tab.addEventListener('click', () => activateTab(tab.dataset.tab));
        });
        document.querySelectorAll('[data-close]').forEach((button) => {
            button.addEventListener('click', () => $(button.dataset.close).close());
        });
        $('campaign-form').addEventListener('submit', createCampaign);
        $('campaign-edit-form').addEventListener('submit', saveCampaignEdit);
        $('stream-add').addEventListener('click', () => openStreamDialog(null));
        $('stream-form').addEventListener('submit', saveStream);
        $('elective-add').addEventListener('click', () => openElectiveDialog(null));
        $('elective-form').addEventListener('submit', saveElective);
        $('import-parse').addEventListener('click', parseImport);
        $('import-save').addEventListener('click', saveImport);
        $('results-refresh').addEventListener('click', loadStats);
        $('logout').addEventListener('click', async () => {
            await api('/api/admin/logout', 'POST');
            window.location.href = '/';
        });
    }

    bind();
    renderCampaigns();
    renderStreams();
    renderElectives();
    renderImportStreams();
    $('campaign-closes').value = toLocalInput(Math.floor(Date.now() / 1000) + 14 * 86400);
})();
