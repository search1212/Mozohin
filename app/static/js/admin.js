/* Админка: управление кампаниями, потоками, элективами, импортом и результатами. */
(() => {
    'use strict';

    const DEFAULT_COVER = '/static/img/electives/default.svg';
    const VALID_TABS = new Set(['campaign', 'streams', 'electives', 'import', 'results']);
    const $ = (id) => document.getElementById(id);

    let state = JSON.parse($('state-data').textContent);
    let selectedCampaignId = state.selected ? state.selected.id : (state.current ? state.current.id : null);
    let editingStreamId = null;
    let editingElectiveId = null;
    let editingCampaign = null;
    let reopenAfterEditId = null;
    let draftItems = [];
    let draftBatchId = null;

    /* ------------------------------------------------------------- утилиты */

    function uiConfirm(message, okLabel = 'Подтвердить') {
        return new Promise((resolve) => {
            const dlg = $('confirm-dialog');
            if (!dlg) {
                resolve(window.confirm(message));
                return;
            }
            $('confirm-message').textContent = message;
            $('confirm-ok').textContent = okLabel;
            const cleanup = (val) => {
                dlg.close();
                $('confirm-ok').onclick = null;
                $('confirm-cancel').onclick = null;
                $('confirm-close').onclick = null;
                resolve(val);
            };
            $('confirm-ok').onclick = () => cleanup(true);
            $('confirm-cancel').onclick = () => cleanup(false);
            $('confirm-close').onclick = () => cleanup(false);
            dlg.showModal();
        });
    }

    function toast(message, kind = 'ok') {
        const node = $('toast');
        if (!node) return;
        node.textContent = message;
        node.classList.toggle('toast-error', kind === 'error');
        node.classList.add('show');
        window.clearTimeout(toast.timer);
        toast.timer = window.setTimeout(() => node.classList.remove('show'), 3200);
    }

    const ERROR_TEXT = {
        capacity_full: 'На этом элективе нет свободных мест',
        campaign_open: 'Ручное перераспределение доступно только после закрытия кампании',
        campaign_closed: 'Кампания уже закрыта',
        campaign_already_open: 'Сначала закройте текущую открытую кампанию',
        campaign_title_invalid: 'Название кампании: от 3 до 200 символов',
        campaign_dates_invalid: 'Проверьте даты: закрытие должно быть позже открытия и в будущем',
        campaign_not_draft: 'Удалить можно только черновик кампании',
        campaign_not_found: 'Кампания не найдена',
        elective_unavailable: 'Этот электив не привязан к потоку студента',
        elective_not_found: 'Электив не найден',
        elective_in_use: 'На электив уже есть записи студентов — скройте его вместо удаления',
        elective_title_invalid: 'Название электива: от 3 до 200 символов',
        elective_description_invalid: 'Описание слишком длинное (максимум 8000 символов)',
        elective_image_invalid: 'Некорректная ссылка на обложку (используйте /static/... или https://...)',
        elective_capacity_invalid: 'Вместимость должна быть от 1 до 500',
        elective_min_capacity_invalid: 'Минимальный набор: от 0 до общей вместимости',
        link_invalid: 'Индивидуальная квота потока должна быть целым числом от 1 до 500',
        stream_exists: 'Поток с таким шифром уже существует',
        stream_code_invalid: 'Шифр потока должен быть вида 24-ИСбо',
        stream_not_found: 'Поток не найден',
        stream_in_use: 'У этого потока уже есть заявки студентов — скройте его вместо удаления',
        submission_not_found: 'Заявка студента не найдена',
        import_text_too_short: 'Вставьте текст с описанием дисциплин (минимум 20 символов)',
        import_empty: 'Не удалось выделить элективы — проверьте нумерацию вида «1. Название»',
        image_format_invalid: 'Допустимы изображения PNG, JPG, WebP, GIF или SVG без скриптов',
        image_too_large: 'Файл слишком большой (максимум 5 МБ)',
        image_empty: 'Выбран пустой файл',
        rate_limited: 'Слишком много попыток входа. Подождите минуту',
        invalid_password: 'Неверный пароль',
        unauthorized: 'Сессия истекла, войдите заново',
    };

    function errorText(error) {
        if (!error) return 'Не удалось выполнить действие';
        return ERROR_TEXT[error.code] || error.serverMessage || 'Не удалось выполнить действие';
    }

    async function api(url, method = 'GET', body) {
        const options = {method, headers: {}};
        if (body instanceof FormData) {
            options.body = body;
        } else if (body !== undefined) {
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
            error.serverMessage = data.message || '';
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

    function defaultCap() {
        return Number(state.default_capacity || 20);
    }

    function defaultMinCap() {
        return Number(state.default_min_capacity || 0);
    }

    function getSelectedCampaign() {
        if (!state.campaigns || !state.campaigns.length) return null;
        const found = state.campaigns.find((c) => c.id === selectedCampaignId);
        if (found) return found;
        const fallback = state.current || state.campaigns[0];
        selectedCampaignId = fallback ? fallback.id : null;
        return fallback;
    }

    async function selectCampaign(campaignId, switchToTab = null) {
        selectedCampaignId = Number(campaignId);
        await refreshState();
        if (switchToTab) {
            activateTab(switchToTab);
        } else if ($('panel-results').classList.contains('active')) {
            await loadStats();
        }
    }

    /* ------------------------------------------------------------- вкладки */

    function activateTab(name) {
        const target = VALID_TABS.has(name) ? name : 'campaign';
        document.querySelectorAll('.tab').forEach((tab) => {
            tab.classList.toggle('active', tab.dataset.tab === target);
        });
        document.querySelectorAll('.panel').forEach((panel) => {
            panel.classList.toggle('active', panel.id === `panel-${target}`);
        });
        if (window.location.hash !== `#${target}`) {
            history.replaceState(null, '', `#${target}`);
        }
        if (target === 'results') {
            loadStats();
        }
    }

    /* ------------------------------------------------------------- переключатели кампаний */

    function populateCampaignSelect(selectNode) {
        if (!selectNode) return;
        selectNode.textContent = '';
        const statusPrefix = {open: '🟢 ', draft: '🟡 ', closed: '⚪ '};
        state.campaigns.forEach((campaign) => {
            const opt = document.createElement('option');
            opt.value = String(campaign.id);
            const prefix = statusPrefix[campaign.status] || '';
            opt.textContent = `${prefix}${campaign.title} (${campaign.status_label || badgeText(campaign.status)})`;
            selectNode.append(opt);
        });
        if (selectedCampaignId) {
            selectNode.value = String(selectedCampaignId);
        }
    }

    function badgeText(status) {
        return {draft: 'черновик', open: 'идёт выбор', closed: 'закрыта'}[status] || status;
    }

    function renderTopbar() {
        const live = state.current;
        const badgeNode = $('campaign-badge');
        const hintNode = $('live-campaign-hint');

        if (!live) {
            badgeNode.className = 'badge badge-warn';
            badgeNode.textContent = 'На сайте: нет кампании';
            hintNode.textContent = 'Создайте и откройте кампанию, чтобы студенты могли записываться.';
        } else if (live.status === 'open') {
            badgeNode.className = 'badge badge-ok';
            badgeNode.textContent = `На сайте открыта: ${live.title}`;
            hintNode.textContent = `Студенты сейчас записываются в кампанию «${live.title}» (заявок: ${live.submissions ?? 0}).`;
        } else {
            badgeNode.className = 'badge';
            badgeNode.textContent = `На сайте: ${live.title} (${badgeText(live.status)})`;
            hintNode.textContent = 'Сейчас нет открытого приёма заявок.';
        }

        const wrap = $('campaign-switcher-wrap');
        if (state.campaigns.length > 0) {
            wrap.hidden = false;
            populateCampaignSelect($('campaign-switcher'));
            populateCampaignSelect($('results-campaign-select'));
        } else {
            wrap.hidden = true;
        }
    }

    /* ------------------------------------------------------------- кампании */

    function renderCampaigns() {
        renderTopbar();
        const selected = getSelectedCampaign();
        const live = state.current;

        const box = $('campaign-current');
        box.textContent = '';
        if (!selected) {
            box.append('Кампании ещё не созданы. Заполните форму ниже и откройте приём выбора.');
        } else {
            const head = document.createElement('div');
            head.className = 'panel-head';
            const titleWrap = document.createElement('div');
            titleWrap.style.cssText = 'display:flex; align-items:center; gap:10px; flex-wrap:wrap;';
            const title = document.createElement('h3');
            title.style.margin = '0';
            title.textContent = selected.title;
            titleWrap.append(title, badge(selected.status));
            if (live && live.id === selected.id && live.status === 'open') {
                const liveTag = document.createElement('span');
                liveTag.className = 'chip';
                liveTag.textContent = 'активна на сайте для студентов';
                titleWrap.append(liveTag);
            }
            head.append(titleWrap);
            box.append(head);

            const facts = document.createElement('div');
            facts.className = 'form-grid';
            const rows = [
                ['Открытие', formatTs(selected.opens_at)],
                ['Плановое закрытие', formatTs(selected.closes_at)],
                ['Подано заявок', String(selected.submissions ?? 0)],
                ['ID кампании', `#${selected.id}`],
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

            box.append(buildCampaignActions(selected, false));
        }

        const list = $('campaign-list');
        list.textContent = '';
        state.campaigns.forEach((campaign) => {
            const isSelected = selected && campaign.id === selected.id;
            const card = document.createElement('div');
            card.className = `card campaign-card${isSelected ? ' is-selected' : ''}`;

            const line = document.createElement('div');
            line.className = 'line';
            const leftTitle = document.createElement('div');
            leftTitle.style.cssText = 'display:flex; align-items:center; gap:8px; flex-wrap:wrap;';
            const name = document.createElement('strong');
            name.textContent = campaign.title;
            leftTitle.append(name, badge(campaign.status));
            if (isSelected) {
                const sel = document.createElement('span');
                sel.className = 'chip chip-soft';
                sel.textContent = 'выбрана в панели';
                leftTitle.append(sel);
            }
            line.append(leftTitle);
            card.append(line);

            const dates = document.createElement('div');
            dates.className = 'line meta';
            const left = document.createElement('span');
            left.textContent = `Заявок: ${campaign.submissions ?? 0}`;
            const right = document.createElement('span');
            right.textContent = `${formatTs(campaign.opens_at)} — ${formatTs(campaign.closes_at)}`;
            dates.append(left, right);
            card.append(dates);

            card.append(buildCampaignActions(campaign, true));
            list.append(card);
        });
    }

    function buildCampaignActions(campaign, compact) {
        const actions = document.createElement('div');
        actions.className = 'row-actions';
        if (!compact) actions.style.marginTop = '14px';
        const size = compact ? ' btn-sm' : '';

        if (campaign.status === 'draft') {
            const openBtn = document.createElement('button');
            openBtn.type = 'button';
            openBtn.className = `btn${size}`;
            openBtn.textContent = 'Открыть приём выбора';
            openBtn.addEventListener('click', () => openCampaign(campaign));
            actions.append(openBtn);
        } else if (campaign.status === 'open') {
            const closeBtn = document.createElement('button');
            closeBtn.type = 'button';
            closeBtn.className = `btn btn-danger${size}`;
            closeBtn.textContent = 'Закрыть и распределить';
            closeBtn.addEventListener('click', () => closeCampaign(campaign.id));
            actions.append(closeBtn);
        } else if (campaign.status === 'closed') {
            const resultsBtn = document.createElement('button');
            resultsBtn.type = 'button';
            resultsBtn.className = `btn${size}`;
            resultsBtn.textContent = 'Итоги и списки';
            resultsBtn.addEventListener('click', () => selectCampaign(campaign.id, 'results'));
            actions.append(resultsBtn);

            const reopenBtn = document.createElement('button');
            reopenBtn.type = 'button';
            reopenBtn.className = `btn btn-ghost${size}`;
            reopenBtn.textContent = 'Переоткрыть приём';
            reopenBtn.addEventListener('click', () => reopenClosedCampaign(campaign));
            actions.append(reopenBtn);
        }

        if (campaign.status !== 'closed') {
            const listsBtn = document.createElement('button');
            listsBtn.type = 'button';
            listsBtn.className = `btn btn-ghost${size}`;
            listsBtn.textContent = 'Списки записавшихся';
            listsBtn.addEventListener('click', () => selectCampaign(campaign.id, 'results'));
            actions.append(listsBtn);
        }

        const editBtn = document.createElement('button');
        editBtn.type = 'button';
        editBtn.className = `btn btn-ghost${size}`;
        editBtn.textContent = 'Изменить';
        editBtn.addEventListener('click', () => openCampaignDialog(campaign));
        actions.append(editBtn);

        if (compact && campaign.id !== selectedCampaignId) {
            const pickBtn = document.createElement('button');
            pickBtn.type = 'button';
            pickBtn.className = 'btn btn-soft btn-sm';
            pickBtn.textContent = 'Выбрать в панели';
            pickBtn.addEventListener('click', () => selectCampaign(campaign.id));
            actions.append(pickBtn);
        }

        if (campaign.status === 'draft') {
            const removeBtn = document.createElement('button');
            removeBtn.type = 'button';
            removeBtn.className = `btn btn-danger${size}`;
            removeBtn.textContent = 'Удалить черновик';
            removeBtn.addEventListener('click', () => deleteCampaign(campaign));
            actions.append(removeBtn);
        }

        return actions;
    }

    async function openCampaign(campaign) {
        const nowSec = Math.floor(Date.now() / 1000);
        if (Number(campaign.closes_at) <= nowSec) {
            openCampaignDialog(
                campaign,
                'Срок закрытия этой кампании уже истёк. Укажите новую дату закрытия в будущем, чтобы открыть приём.',
                true
            );
            return;
        }
        try {
            await api(`/api/admin/campaigns/${campaign.id}/open`, 'POST');
            selectedCampaignId = campaign.id;
            await refreshState();
            toast('Кампания открыта для записи студентов');
        } catch (error) {
            toast(errorText(error), 'error');
        }
    }

    async function reopenClosedCampaign(campaign) {
        const ok = await uiConfirm(
            `Переоткрыть закрытую кампанию «${campaign.title}»?\n\n` +
            'Текущее распределение и ручные правки этой кампании будут сброшены, а студенты снова смогут менять выбор.'
        );
        if (!ok) return;

        const nowSec = Math.floor(Date.now() / 1000);
        if (Number(campaign.closes_at) <= nowSec) {
            openCampaignDialog(
                campaign,
                'Чтобы переоткрыть кампанию, продлите дату закрытия на будущее время и нажмите «Сохранить».',
                true
            );
            return;
        }
        await openCampaign(campaign);
    }

    async function closeCampaign(campaignId) {
        if (!(await uiConfirm('Закрыть приём заявок и запустить итоговое распределение по квотам?', 'Закрыть'))) return;
        try {
            const summary = await api(`/api/admin/campaigns/${campaignId}/close`, 'POST');
            selectedCampaignId = campaignId;
            await refreshState();
            toast(
                `Кампания закрыта: распределено ${summary.assigned ?? 0} из ${summary.submissions ?? 0}, ` +
                `лист ожидания: ${summary.waitlist ?? 0}`
            );
            activateTab('results');
        } catch (error) {
            toast(errorText(error), 'error');
        }
    }

    async function createCampaign(event) {
        event.preventDefault();
        const error = $('campaign-error');
        error.textContent = '';
        const title = $('campaign-title').value.trim();
        const opensAt = fromLocalInput($('campaign-opens').value);
        const closesAt = fromLocalInput($('campaign-closes').value);
        const openNow = $('campaign-open-now').checked;

        if (!title || !closesAt) {
            error.textContent = 'Укажите название кампании и дату закрытия';
            return;
        }
        const payload = {title, closes_at: closesAt};
        if (opensAt) payload.opens_at = opensAt;

        try {
            const created = await api('/api/admin/campaigns', 'POST', payload);
            selectedCampaignId = created.id;
            $('campaign-title').value = '';
            resetNewCampaignDates();
            $('campaign-open-now').checked = false;

            if (openNow) {
                try {
                    await api(`/api/admin/campaigns/${created.id}/open`, 'POST');
                    await refreshState();
                    toast('Кампания создана и сразу открыта');
                    return;
                } catch (openErr) {
                    await refreshState();
                    toast(`Черновик создан, но открыть не удалось: ${errorText(openErr)}`, 'error');
                    return;
                }
            }

            await refreshState();
            toast('Кампания создана как черновик');
        } catch (err) {
            error.textContent = errorText(err);
        }
    }

    function openCampaignDialog(campaign, customHint = '', autoReopen = false) {
        editingCampaign = campaign;
        reopenAfterEditId = autoReopen ? campaign.id : null;
        $('campaign-dialog-title').textContent = `Кампания: ${campaign.title}`;
        $('campaign-edit-title').value = campaign.title;
        $('campaign-edit-opens').value = toLocalInput(campaign.opens_at);

        const nowSec = Math.floor(Date.now() / 1000);
        const targetCloses = (autoReopen && Number(campaign.closes_at) <= nowSec)
            ? nowSec + 7 * 86400
            : campaign.closes_at;
        $('campaign-edit-closes').value = toLocalInput(targetCloses);

        $('campaign-edit-error').textContent = '';
        $('campaign-edit-hint').textContent = customHint || (
            campaign.status === 'closed'
                ? 'Кампания закрыта. Вы можете изменить название или продлить дату закрытия для переоткрытия.'
                : 'Дата закрытия должна быть позже даты открытия.'
        );
        $('campaign-dialog').showModal();
    }

    async function saveCampaignEdit(event) {
        event.preventDefault();
        if (!editingCampaign) return;
        const errBox = $('campaign-edit-error');
        errBox.textContent = '';

        const title = $('campaign-edit-title').value.trim();
        const opensAt = fromLocalInput($('campaign-edit-opens').value);
        const closesAt = fromLocalInput($('campaign-edit-closes').value);
        if (!title) {
            errBox.textContent = 'Укажите название кампании';
            return;
        }
        if (!opensAt || !closesAt) {
            errBox.textContent = 'Укажите корректные даты открытия и закрытия';
            return;
        }

        const targetId = editingCampaign.id;
        const shouldReopen = reopenAfterEditId === targetId;

        try {
            await api(`/api/admin/campaigns/${targetId}`, 'PATCH', {
                title,
                opens_at: opensAt,
                closes_at: closesAt,
            });
            if (shouldReopen) {
                await api(`/api/admin/campaigns/${targetId}/open`, 'POST');
            }
            $('campaign-dialog').close();
            editingCampaign = null;
            reopenAfterEditId = null;
            selectedCampaignId = targetId;
            await refreshState();
            toast(shouldReopen ? 'Срок продлён, кампания открыта' : 'Кампания обновлена');
        } catch (error) {
            errBox.textContent = errorText(error);
        }
    }

    async function deleteCampaign(campaign) {
        if (!(await uiConfirm(
            `Удалить черновик кампании «${campaign.title}»? Действие необратимо.`,
            'Удалить'
        ))) return;
        try {
            await api(`/api/admin/campaigns/${campaign.id}`, 'DELETE');
            if (selectedCampaignId === campaign.id) {
                selectedCampaignId = null;
            }
            await refreshState();
            toast('Черновик кампании удалён');
        } catch (error) {
            toast(errorText(error), 'error');
        }
    }

    /* ------------------------------------------------------------- потоки */

    function previewCourseFromCode(rawCode) {
        const match = (rawCode || '').trim().match(/^(\d{2,4})-[A-Za-zА-Яа-яЁё]{1,8}$/);
        if (!match) return 'Определится по шифру (например, 24-ИСбо)';
        let year = Number(match[1]);
        if (match[1].length === 2) year += 2000;
        if (year < 2000 || year > 2100) return 'Год вне диапазона';
        const now = new Date();
        const acadStart = (now.getMonth() + 1) >= 9 ? now.getFullYear() : now.getFullYear() - 1;
        const course = Math.max(1, acadStart - year + 1);
        return `${course} курс`;
    }

    function renderStreams() {
        const rows = $('stream-rows');
        rows.textContent = '';
        state.streams.forEach((stream) => {
            const tr = document.createElement('tr');
            const code = document.createElement('td');
            const strong = document.createElement('strong');
            strong.textContent = stream.code;
            code.append(strong);

            const course = document.createElement('td');
            course.textContent = `${stream.course} курс`;

            const title = document.createElement('td');
            title.textContent = stream.title || '—';

            const status = document.createElement('td');
            const b = badge(stream.is_active ? 'open' : 'draft');
            b.textContent = stream.is_active ? 'активен' : 'скрыт';
            status.append(b);

            const actions = document.createElement('td');
            const wrap = document.createElement('div');
            wrap.className = 'row-actions';
            const edit = document.createElement('button');
            edit.type = 'button';
            edit.className = 'btn btn-sm btn-ghost';
            edit.textContent = 'Изменить';
            edit.addEventListener('click', () => openStreamDialog(stream));
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'btn btn-sm btn-danger';
            remove.textContent = 'Удалить';
            remove.addEventListener('click', () => deleteStream(stream.id));
            wrap.append(edit, remove);
            actions.append(wrap);

            tr.append(code, course, title, status, actions);
            rows.append(tr);
        });
    }

    function openStreamDialog(stream) {
        editingStreamId = stream ? stream.id : null;
        $('stream-dialog-title').textContent = stream ? `Поток ${stream.code}` : 'Новый учебный поток';
        $('stream-code').value = stream ? stream.code : '';
        $('stream-course').value = stream
            ? `${stream.course} курс`
            : previewCourseFromCode('');
        $('stream-title').value = stream ? stream.title || '' : '';
        $('stream-active').checked = stream ? stream.is_active : true;
        $('stream-edit-error').textContent = '';
        $('stream-dialog').showModal();
    }

    async function saveStream(event) {
        event.preventDefault();
        const errBox = $('stream-edit-error');
        errBox.textContent = '';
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
            errBox.textContent = errorText(error);
        }
    }

    async function deleteStream(streamId) {
        if (!(await uiConfirm('Удалить поток? Если у потока уже есть заявки студентов, удаление будет отклонено.', 'Удалить'))) return;
        try {
            await api(`/api/admin/streams/${streamId}`, 'DELETE');
            await refreshState();
            toast('Поток удалён');
        } catch (error) {
            toast(errorText(error), 'error');
        }
    }

    /* ------------------------------------------------------------- элективы */

    function updateImagePreview(url) {
        const preview = $('e-image-preview');
        const clean = (url || '').trim();
        preview.src = clean || DEFAULT_COVER;
        preview.onerror = () => {
            if (preview.src.indexOf(DEFAULT_COVER) === -1) preview.src = DEFAULT_COVER;
        };
    }

    async function handleImageUpload(event) {
        const file = event.target.files && event.target.files[0];
        if (!file) return;
        const errBox = $('elective-edit-error');
        errBox.textContent = '';
        const form = new FormData();
        form.append('file', file);
        try {
            const res = await api('/api/admin/upload-image', 'POST', form);
            $('e-image').value = res.url;
            updateImagePreview(res.url);
            toast('Обложка загружена');
        } catch (error) {
            errBox.textContent = errorText(error);
        } finally {
            event.target.value = '';
        }
    }

    function renderElectives() {
        const selected = getSelectedCampaign();
        const contextNode = $('elective-campaign-context');
        if (selected) {
            const verb = selected.status === 'closed' ? 'Итоговое зачисление' : 'Текущие записи';
            contextNode.textContent = `${verb} показаны для кампании «${selected.title}» (${badgeText(selected.status)}).`;
        } else {
            contextNode.textContent = 'Общий справочник дисциплин.';
        }

        const grid = $('elective-grid');
        grid.textContent = '';
        const countWord = selected && selected.status === 'closed' ? 'Зачислено' : 'Выбрали';

        state.electives.forEach((elective) => {
            const card = document.createElement('div');
            card.className = `card admin-elective-row${elective.is_active ? '' : ' is-inactive'}`;

            const thumb = document.createElement('img');
            thumb.className = 'admin-elective-thumb';
            thumb.src = elective.image_url || DEFAULT_COVER;
            thumb.alt = elective.title;
            thumb.onerror = () => {
                if (thumb.src.indexOf(DEFAULT_COVER) === -1) thumb.src = DEFAULT_COVER;
            };

            const info = document.createElement('div');
            info.className = 'admin-elective-info';

            const chips = document.createElement('div');
            chips.className = 'chips';
            const quota = document.createElement('span');
            quota.className = 'chip';
            quota.textContent = `${countWord}: ${elective.enrolled} / ${elective.capacity}`;
            chips.append(quota);

            if (elective.min_capacity > 0) {
                const minChip = document.createElement('span');
                minChip.className = 'chip chip-soft';
                minChip.textContent = `мин. ${elective.min_capacity}`;
                chips.append(minChip);
            }
            if (!elective.is_active) {
                const hidden = document.createElement('span');
                hidden.className = 'badge badge-warn';
                hidden.textContent = 'скрыт из каталога';
                chips.append(hidden);
            }
            info.append(chips);

            const title = document.createElement('h3');
            title.textContent = elective.title;
            info.append(title);

            const teacher = document.createElement('p');
            teacher.className = 'meta';
            teacher.textContent = elective.teacher
                ? `Преподаватель: ${elective.teacher}`
                : 'Преподаватель не указан';
            info.append(teacher);

            const streams = document.createElement('p');
            streams.className = 'meta';
            streams.textContent = elective.streams.length
                ? 'Потоки: ' + elective.streams.map((link) => (
                    link.capacity ? `${link.code} (квота ${link.capacity})` : link.code
                )).join(', ')
                : 'Потоки не привязаны (курс никому не виден)';
            info.append(streams);

            const actions = document.createElement('div');
            actions.className = 'row-actions';
            const edit = document.createElement('button');
            edit.type = 'button';
            edit.className = 'btn btn-sm btn-ghost';
            edit.textContent = 'Изменить';
            edit.addEventListener('click', () => {
                window.location.href = `/admin/electives/${elective.id}/edit`;
            });
            const xlsxLink = document.createElement('a');
            xlsxLink.className = 'btn btn-ghost btn-sm';
            xlsxLink.textContent = 'Excel';
            xlsxLink.href = `/api/admin/electives/${elective.id}/export.xlsx${selectedCampaignId ? `?campaign_id=${selectedCampaignId}` : ''}`;
            actions.append(xlsxLink);
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'btn btn-sm btn-danger';
            remove.textContent = 'Удалить';
            remove.addEventListener('click', () => deleteElective(elective.id));
            actions.append(edit, remove);

            card.append(thumb, info, actions);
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
            span.textContent = `${stream.code} · ${stream.course} курс` + (stream.is_active ? '' : ' (скрыт)');
            label.append(checkbox, span);

            const capInput = document.createElement('input');
            capInput.type = 'number';
            capInput.min = '1';
            capInput.max = '500';
            capInput.placeholder = 'общая квота';
            capInput.className = 'link-capacity';
            capInput.dataset.streamId = String(stream.id);
            capInput.value = (existing && existing.capacity !== null && existing.capacity !== undefined)
                ? String(existing.capacity)
                : '';
            capInput.disabled = !checkbox.checked;

            checkbox.addEventListener('change', () => {
                capInput.disabled = !checkbox.checked;
                if (!checkbox.checked) capInput.value = '';
            });

            row.append(label, capInput);
            box.append(row);
        });
    }

    function openElectiveDialog(elective) {
        editingElectiveId = elective ? elective.id : null;
        $('elective-dialog-title').textContent = elective ? 'Редактирование электива' : 'Новый электив';
        $('e-title').value = elective ? elective.title : '';
        $('e-image').value = elective ? (elective.image_url || '') : '';
        updateImagePreview(elective ? elective.image_url : '');
        $('e-short').value = elective ? elective.short_description : '';
        $('e-description').value = elective ? elective.description : '';
        $('e-teacher').value = elective ? elective.teacher : '';
        $('e-teacher-bio').value = elective ? elective.teacher_bio : '';
        $('e-capacity').value = elective ? elective.capacity : defaultCap();
        $('e-min').value = elective ? elective.min_capacity : defaultMinCap();
        $('e-sort').value = elective ? elective.sort_order : 0;
        $('e-notes').value = elective ? elective.notes : '';
        $('e-active').checked = elective ? elective.is_active : true;
        $('elective-edit-error').textContent = '';
        buildElectiveLinks(elective ? elective.streams : state.streams.filter((s) => s.is_active).map((s) => ({stream_id: s.id, capacity: null})));
        $('elective-dialog').showModal();
    }

    function collectElectivePayload() {
        const links = [];
        document.querySelectorAll('#e-links .link-row').forEach((row) => {
            const checkbox = row.querySelector('.link-check');
            const capInput = row.querySelector('.link-capacity');
            if (!checkbox || !checkbox.checked) return;
            const rawCap = capInput ? capInput.value.trim() : '';
            links.push({
                stream_id: Number(checkbox.dataset.streamId),
                capacity: rawCap ? Number(rawCap) : null,
            });
        });
        return {
            title: $('e-title').value.trim(),
            image_url: $('e-image').value.trim(),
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
        const errBox = $('elective-edit-error');
        errBox.textContent = '';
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
            errBox.textContent = errorText(error);
        }
    }

    async function deleteElective(electiveId) {
        if (!(await uiConfirm('Удалить электив? Если на него уже записались студенты, удаление будет отклонено.', 'Удалить'))) return;
        try {
            await api(`/api/admin/electives/${electiveId}`, 'DELETE');
            await refreshState();
            toast('Электив удалён');
        } catch (error) {
            toast(errorText(error), 'error');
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
                <th style="min-width:250px">Описание</th>
                <th style="min-width:150px">Преподаватель</th>
                <th style="min-width:170px">О преподавателе</th>
                <th style="width:88px">Квота</th>
                <th style="width:88px">Мин.</th>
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
                cellInput('d-capacity', item.capacity ?? defaultCap(), 'number'),
                cellInput('d-min', item.min_capacity ?? defaultMinCap(), 'number'),
                cellCheckbox('d-active', item.is_active)
            );
            tbody.append(tr);
        });

        wrapper.append(table);
        const counter = document.createElement('p');
        counter.className = 'meta';
        counter.style.marginTop = '10px';
        counter.textContent = `Распознано дисциплин: ${draftItems.length}. Проверьте поля и нажмите «Сохранить в каталог».`;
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
            error.textContent = 'Вставьте текст с описанием дисциплин (минимум 20 символов)';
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
                ? `ИИ-модель: ${data.model}`
                : 'встроенный парсер';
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
            capacity: Number(row.querySelector('.d-capacity').value || defaultCap()),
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
                `Добавлено: ${result.created}` +
                (result.skipped.length ? `, пропущено дубликатов/ошибок: ${result.skipped.length}` : '')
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

    function assignSelect(student, currentElectiveId, statsByElectiveId) {
        const select = document.createElement('select');
        const placeholder = document.createElement('option');
        placeholder.value = '';
        placeholder.textContent = '— лист ожидания —';
        select.append(placeholder);

        state.electives
            .filter((elective) => elective.stream_ids.includes(student.stream_id)
                && (elective.is_active || elective.id === currentElectiveId))
            .forEach((elective) => {
                const statItem = statsByElectiveId.get(elective.id);
                const enrolled = statItem ? statItem.enrolled : elective.enrolled;
                const streamLink = (elective.streams || []).find((l) => l.stream_id === student.stream_id);
                const limit = (streamLink && streamLink.capacity) ? streamLink.capacity : elective.capacity;
                const isCurrent = elective.id === currentElectiveId;
                const isFull = enrolled >= limit && !isCurrent;

                const option = document.createElement('option');
                option.value = String(elective.id);
                const inactiveMark = elective.is_active ? '' : ' [скрыт]';
                option.textContent = `${elective.title} (${enrolled}/${limit})${inactiveMark}`;
                option.disabled = isFull;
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
        const savedScroll = window.scrollY;
        try {
            await api('/api/admin/assignments', 'POST', {
                submission_id: submissionId,
                elective_id: electiveId,
            });
            toast('Назначение обновлено');
            await refreshState();
            await loadStats();
            window.scrollTo({top: savedScroll});
        } catch (error) {
            toast(errorText(error), 'error');
            await loadStats();
            window.scrollTo({top: savedScroll});
        }
    }

    function renderStats(stats) {
        const root = $('results');
        root.textContent = '';
        if (!stats) {
            root.append('Кампания не найдена.');
            return;
        }

        const isClosed = stats.campaign.status === 'closed';
        const isPreliminary = Boolean(stats.is_preliminary);
        const statsByElectiveId = new Map(stats.electives.map((item) => [item.id, item]));

        $('results-csv').href = `/api/admin/stats.csv?campaign_id=${stats.campaign.id}`;
        if ($('results-xlsx')) {
            $('results-xlsx').href = `/api/admin/stats.xlsx?campaign_id=${stats.campaign.id}`;
        }

        const head = document.createElement('div');
        head.className = 'panel-head';
        const titleWrap = document.createElement('div');
        titleWrap.style.cssText = 'display:flex; align-items:center; gap:10px; flex-wrap:wrap;';
        const title = document.createElement('h3');
        title.style.margin = '0';
        title.textContent = stats.campaign.title;
        titleWrap.append(title, badge(stats.campaign.status));
        head.append(titleWrap);
        root.append(head);

        if (!isClosed) {
            const note = document.createElement('div');
            note.className = 'notice-box';
            note.textContent =
                'Приём заявок ещё не закрыт: ниже показаны текущие живые записи студентов по дисциплинам. ' +
                'Итоговое распределение и ручное перераспределение станут доступны после закрытия кампании.';
            root.append(note);
        }

        const grid = document.createElement('div');
        grid.className = 'stat-grid';
        grid.append(
            statBox(stats.totals.submissions, 'всего заявок'),
            statBox(stats.totals.assigned, isPreliminary ? 'выбрали курс' : 'зачислено'),
            statBox(stats.totals.waitlist, isPreliminary ? 'без выбора' : 'лист ожидания')
        );
        if (isClosed && stats.totals.manual > 0) {
            grid.append(statBox(stats.totals.manual, 'ручных назначений'));
        }
        root.append(grid);

        if (stats.by_stream.length) {
            const wrap = document.createElement('div');
            wrap.className = 'table-wrap';
            wrap.style.marginBottom = '18px';
            const table = document.createElement('table');
            const colLabel = isPreliminary ? 'Выбрали курс' : 'Распределено';
            table.innerHTML = `<thead><tr><th>Поток</th><th>Заявок</th><th>${colLabel}</th></tr></thead>`;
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

        stats.electives.forEach((elective) => {
            root.append(electiveBlock(elective, isClosed, statsByElectiveId));
        });

        if (isClosed || stats.waitlist.length > 0) {
            root.append(waitlistBlock(stats.waitlist, isClosed, statsByElectiveId));
        }
    }

    function textCell(value) {
        const td = document.createElement('td');
        td.textContent = String(value ?? '');
        return td;
    }

    function studentNameCell(student) {
        const td = document.createElement('td');
        td.append(document.createTextNode(String(student.full_name ?? '')));
        if (student.moodle_username) {
            const login = document.createElement('span');
            login.className = 'meta';
            login.style.marginLeft = '6px';
            login.style.fontSize = '12px';
            login.textContent = `(СДО: ${student.moodle_username})`;
            td.append(login);
        }
        return td;
    }

    function electiveBlock(elective, isClosed, statsByElectiveId) {
        const card = document.createElement('div');
        card.className = 'card';
        card.style.marginBottom = '14px';

        const head = document.createElement('div');
        head.className = 'panel-head';
        const title = document.createElement('h3');
        title.style.margin = '0';
        title.textContent = elective.title;
        const quota = document.createElement('span');
        quota.className = elective.enrolled >= elective.capacity ? 'badge badge-warn' : 'badge';
        quota.textContent = `${elective.enrolled} / ${elective.capacity} мест`;
        const headRight = document.createElement('div');
        headRight.className = 'row-actions';
        const xlsxBtn = document.createElement('a');
        xlsxBtn.className = 'btn btn-ghost btn-sm';
        xlsxBtn.textContent = 'Excel';
        xlsxBtn.href = `/api/admin/electives/${elective.id}/export.xlsx${selectedCampaignId ? `?campaign_id=${selectedCampaignId}` : ''}`;
        headRight.append(quota, xlsxBtn);
        head.append(title, headRight);
        card.append(head);

        const meta = document.createElement('p');
        meta.className = 'meta';
        meta.textContent = elective.teacher
            ? `Преподаватель: ${elective.teacher}`
            : 'Преподаватель не указан';
        card.append(meta);

        if (elective.cancelled) {
            const warn = document.createElement('p');
            warn.style.marginTop = '6px';
            const b = document.createElement('span');
            b.className = 'badge badge-danger';
            b.textContent = `ниже минимального набора (${elective.min_capacity})`;
            warn.append(b);
            card.append(warn);
        }

        if (elective.students.length) {
            const wrap = document.createElement('div');
            wrap.className = 'table-wrap';
            wrap.style.marginTop = '10px';
            const table = document.createElement('table');
            table.innerHTML = isClosed
                ? '<thead><tr><th>ФИО студента</th><th>Группа</th><th style="width:320px">Назначение</th></tr></thead>'
                : '<thead><tr><th>ФИО студента</th><th>Группа</th><th>Статус</th></tr></thead>';
            const tbody = document.createElement('tbody');
            elective.students.forEach((student) => {
                const tr = document.createElement('tr');
                tr.append(
                    studentNameCell(student),
                    textCell(student.group_code || student.stream_code)
                );
                const actionCell = document.createElement('td');
                if (isClosed) {
                    actionCell.append(assignSelect(student, elective.id, statsByElectiveId));
                } else {
                    const tag = document.createElement('span');
                    tag.className = 'badge badge-ok';
                    tag.textContent = 'записан (идёт приём)';
                    actionCell.append(tag);
                }
                tr.append(actionCell);
                tbody.append(tr);
            });
            table.append(tbody);
            wrap.append(table);
            card.append(wrap);
        } else {
            const empty = document.createElement('p');
            empty.className = 'meta';
            empty.style.marginTop = '8px';
            empty.textContent = 'Пока никто не записан.';
            card.append(empty);
        }
        return card;
    }

    function waitlistBlock(waitlist, isClosed, statsByElectiveId) {
        const card = document.createElement('div');
        card.className = 'card';

        const head = document.createElement('div');
        head.className = 'panel-head';
        const title = document.createElement('h3');
        title.style.margin = '0';
        title.textContent = 'Лист ожидания';
        head.append(title);
        card.append(head);

        if (!waitlist.length) {
            const empty = document.createElement('p');
            empty.className = 'meta';
            empty.textContent = 'Лист ожидания пуст — все студенты распределены.';
            card.append(empty);
            return card;
        }

        const wrap = document.createElement('div');
        wrap.className = 'table-wrap';
        const table = document.createElement('table');
        table.innerHTML = isClosed
            ? '<thead><tr><th>ФИО</th><th>Группа</th><th>Желаемый электив</th><th style="width:320px">Ручное назначение</th></tr></thead>'
            : '<thead><tr><th>ФИО</th><th>Группа</th><th>Выбранный электив</th></tr></thead>';
        const tbody = document.createElement('tbody');
        waitlist.forEach((student) => {
            const tr = document.createElement('tr');
            tr.append(
                studentNameCell(student),
                textCell(student.group_code || student.stream_code),
                textCell(
                    student.priorities.length
                        ? student.priorities.map((item) => item.title).join(' · ')
                        : '—'
                )
            );
            if (isClosed) {
                const actionCell = document.createElement('td');
                actionCell.append(assignSelect(student, null, statsByElectiveId));
                tr.append(actionCell);
            }
            tbody.append(tr);
        });
        table.append(tbody);
        wrap.append(table);
        card.append(wrap);
        return card;
    }

    async function loadStats() {
        const selected = getSelectedCampaign();
        const root = $('results');
        if (!selected) {
            root.textContent = 'Кампания ещё не создана.';
            return;
        }
        try {
            const stats = await api(`/api/admin/stats?campaign_id=${selected.id}`);
            renderStats(stats);
        } catch (error) {
            root.textContent = errorText(error);
        }
    }

    /* ------------------------------------------------------------- запуск */

    function resetNewCampaignDates() {
        const nowSec = Math.floor(Date.now() / 1000);
        $('campaign-opens').value = toLocalInput(nowSec);
        $('campaign-closes').value = toLocalInput(nowSec + 14 * 86400);
    }

    async function refreshState() {
        const query = selectedCampaignId ? `?campaign_id=${selectedCampaignId}` : '';
        const data = await api(`/api/admin/state${query}`);
        state = data;
        if (state.selected) {
            selectedCampaignId = state.selected.id;
        } else if (state.current) {
            selectedCampaignId = state.current.id;
        } else {
            selectedCampaignId = null;
        }
        renderCampaigns();
        renderStreams();
        renderElectives();
        renderImportStreams();
    if (window._loadMissingRoster) window._loadMissingRoster();
    }

    function bind() {
        document.querySelectorAll('.tab').forEach((tab) => {
            tab.addEventListener('click', () => activateTab(tab.dataset.tab));
        });
        document.querySelectorAll('[data-close]').forEach((button) => {
            button.addEventListener('click', () => $(button.dataset.close).close());
        });

        $('campaign-switcher').addEventListener('change', (e) => {
            selectCampaign(Number(e.target.value));
        });
        $('results-campaign-select').addEventListener('change', (e) => {
            selectCampaign(Number(e.target.value));
        });

        $('campaign-form').addEventListener('submit', createCampaign);
        $('campaign-edit-form').addEventListener('submit', saveCampaignEdit);

        $('stream-add').addEventListener('click', () => openStreamDialog(null));
        $('stream-code').addEventListener('input', (e) => {
            $('stream-course').value = previewCourseFromCode(e.target.value);
        });
        $('stream-form').addEventListener('submit', saveStream);

        $('elective-add').addEventListener('click', () => {
            window.location.href = '/admin/electives/new';
        });
        $('e-image').addEventListener('input', (e) => updateImagePreview(e.target.value));
        $('e-image-file').addEventListener('change', handleImageUpload);
        $('e-image-clear').addEventListener('click', () => {
            $('e-image').value = '';
            updateImagePreview('');
        });
        $('elective-form').addEventListener('submit', saveElective);

        $('import-parse').addEventListener('click', parseImport);
        $('import-save').addEventListener('click', saveImport);
        $('results-refresh').addEventListener('click', () => {
            loadStats();
            loadMissingRoster();
        });

        function populateRosterStreamFilter() {
            const sel = $('roster-stream-filter');
            if (!sel) return;
            const prev = sel.value;
            sel.textContent = '';
            const allOpt = document.createElement('option');
            allOpt.value = '';
            allOpt.textContent = 'Все потоки';
            sel.append(allOpt);
            (state.streams || []).forEach((s) => {
                const opt = document.createElement('option');
                opt.value = String(s.id);
                opt.dataset.code = s.code;
                opt.textContent = s.code;
                sel.append(opt);
            });
            sel.value = prev;
        }

        const rosterStreamSel = $('roster-stream-filter');
        if (rosterStreamSel) {
            rosterStreamSel.addEventListener('change', () => loadMissingRoster());
        }

        async function loadMissingRoster() {
            const summary = $('roster-missing-summary');
            const wrap = $('roster-missing-wrap');
            const body = $('roster-missing-body');
            if (!summary || !wrap || !body) return;
            populateRosterStreamFilter();
            try {
                const params = new URLSearchParams();
                if (selectedCampaignId) params.set('campaign_id', String(selectedCampaignId));
                if (rosterStreamSel && rosterStreamSel.value) {
                    params.set('stream_id', rosterStreamSel.value);
                }
                const qs = params.toString();
                const data = await api(`/api/admin/roster/missing${qs ? `?${qs}` : ''}`);
                if (!data.total_roster) {
                    summary.textContent = 'Эталонный список пуст. Загрузите Excel (.xlsx) или синхронизируйте с СДО.';
                    wrap.hidden = true;
                    return;
                }
                summary.textContent = `В списке: ${data.total_roster} · Не выбрали электив: ${data.missing_count}`;
                body.textContent = '';
                if (!data.missing.length) {
                    wrap.hidden = true;
                    return;
                }
                wrap.hidden = false;
                data.missing.forEach((p) => {
                    const tr = document.createElement('tr');
                    [p.full_name, p.group_code || p.stream_code || '—', p.moodle_username || '—', p.source].forEach((val) => {
                        const td = document.createElement('td');
                        td.textContent = val;
                        tr.append(td);
                    });
                    body.append(tr);
                });
            } catch (_e) {
                /* ignore */
            }
        }

        const rosterFile = $('roster-excel-file');
        if (rosterFile) {
            rosterFile.addEventListener('change', async () => {
                if (!rosterFile.files || !rosterFile.files[0]) return;
                const fd = new FormData();
                fd.append('file', rosterFile.files[0]);
                try {
                    const res = await fetch('/api/admin/roster/import', { method: 'POST', body: fd });
                    const data = await res.json().catch(() => ({}));
                    if (!res.ok) {
                        toast(data.message || data.detail || 'Не удалось импортировать Excel', 'error');
                        return;
                    }
                    toast(`Загружено строк: ${data.imported}. Всего в списке: ${data.total_roster}`, 'ok');
                    loadMissingRoster();
                } finally {
                    rosterFile.value = '';
                }
            });
        }

        const rosterSyncBtn = $('roster-sync-sdo');
        if (rosterSyncBtn) {
            rosterSyncBtn.addEventListener('click', async () => {
                rosterSyncBtn.disabled = true;
                try {
                    const username = ($('sdo-sync-username')?.value || '').trim();
                    const password = $('sdo-sync-password')?.value || '';
                    const selectedOpt = rosterStreamSel && rosterStreamSel.selectedOptions[0];
                    const streamCodes = selectedOpt && selectedOpt.dataset.code
                        ? [selectedOpt.dataset.code]
                        : null;
                    const data = await api('/api/admin/roster/sync-sdo', 'POST', {
                        username,
                        password,
                        stream_codes: streamCodes,
                    });
                    if ($('sdo-sync-password')) $('sdo-sync-password').value = '';
                    toast(`Синхронизировано из СДО: ${data.imported}. Всего в списке: ${data.total_roster}`, 'ok');
                    loadMissingRoster();
                } catch (err) {
                    toast(err.message || 'Не удалось синхронизировать с СДО', 'error');
                } finally {
                    rosterSyncBtn.disabled = false;
                }
            });
        }
        const rosterAutoBtn = $('roster-auto-assign');
        if (rosterAutoBtn) {
            rosterAutoBtn.addEventListener('click', async () => {
                const ok = await uiConfirm(
                    'Автоматически распределить незаписавшихся студентов на свободные места (равномерно по элективам)?',
                    'Распределить'
                );
                if (!ok) return;
                rosterAutoBtn.disabled = true;
                try {
                    const data = await api('/api/admin/roster/auto-assign', 'POST', {
                        campaign_id: selectedCampaignId,
                        stream_id: rosterStreamSel && rosterStreamSel.value ? Number(rosterStreamSel.value) : null,
                    });
                    toast(`Распределено: ${data.assigned}. Не хватило мест / нет потока: ${data.skipped}`, 'ok');
                    loadMissingRoster();
                    loadStats();
                } catch (err) {
                    toast(err.message || 'Не удалось распределить студентов', 'error');
                } finally {
                    rosterAutoBtn.disabled = false;
                }
            });
        }
        window._loadMissingRoster = loadMissingRoster;

        function applyResultsSearch() {
            const input = $('results-search');
            const q = (input ? input.value : '').trim().toLowerCase();
            document.querySelectorAll('#results tbody tr, #roster-missing-body tr').forEach((tr) => {
                tr.style.display = !q || tr.textContent.toLowerCase().includes(q) ? '' : 'none';
            });
        }
        const resultsSearch = $('results-search');
        if (resultsSearch) {
            resultsSearch.addEventListener('input', applyResultsSearch);
            const resultsBox = $('results');
            if (resultsBox) {
                new MutationObserver(applyResultsSearch).observe(resultsBox, { childList: true, subtree: true });
            }
        }
        $('logout').addEventListener('click', async () => {
            await api('/api/admin/logout', 'POST');
            window.location.href = '/';
        });
    }

    bind();
    resetNewCampaignDates();
    renderCampaigns();
    renderStreams();
    renderElectives();
    renderImportStreams();
    if (window._loadMissingRoster) window._loadMissingRoster();

    const initialHash = (window.location.hash || '').replace(/^#/, '');
    if (VALID_TABS.has(initialHash)) {
        activateTab(initialHash);
    } else {
        loadStats();
    }
})();
