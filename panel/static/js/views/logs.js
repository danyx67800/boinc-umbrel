// Logs view: BOINC client event log with filters, auto-refresh and copy.

import { icon, projectAvatar } from '../icons.js';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { el, clearEl, button, badge, emptyState, errorBox, toast, copyText, spinner, toggleRow } from '../ui.js';
import { fmtDateTime, fmtTime, describeError, shortProjectName } from '../format.js';

const LEVEL_VARIANT = { info: 'info', warning: 'warn', error: 'bad' };

export function renderLogs(container, ctx) {
  clearEl(container);
  const ui = ctx.state.logsUi || (ctx.state.logsUi = { level: 'all', project: '', query: '', auto: true, limit: 500, data: null });
  const projects = (ctx.state.dashboard && ctx.state.dashboard.projects) || [];
  const projectNames = new Map(projects.map((project) => [project.master_url, project.project_name]));
  const root = el('div', { class: 'view view-logs' });
  let destroyed = false;
  let timer = null;
  let debounce = null;
  let requestSeq = 0;

  const countEl = el('span', { class: 'log-count' });
  const listEl = el('div', { class: 'log-list-wrap' });
  const liveDot = el('span', { class: 'live-tag' }, el('span', { class: 'live-dot' }), t('logs.liveLabel'));

  const drawMessages = () => {
    clearEl(listEl);
    const data = ui.data;
    if (!data) {
      listEl.appendChild(el('div', { class: 'log-loading' }, spinner(20), el('span', {}, t('common.loading'))));
      return;
    }
    const messages = [...(data.messages || [])].sort((a, b) => b.seqno - a.seqno);
    countEl.textContent = t('logs.shownCount', { shown: messages.length, total: data.total ?? messages.length });
    if (messages.length === 0) {
      listEl.appendChild(el('div', { class: 'card' }, emptyState({
        iconName: 'scroll', title: t('logs.emptyTitle'), text: t('logs.emptyHint'),
        action: (ui.level !== 'all' || ui.project || ui.query)
          ? button({ label: t('logs.clearFilters'), iconName: 'x', variant: 'subtle', size: 'sm', onClick: () => clearFilters() })
          : null,
      })));
      return;
    }
    const box = el('div', { class: 'log-list card', role: 'log' });
    messages.forEach((message) => {
      const projectName = message.project ? projectNames.get(message.project) || shortProjectName(new URL(message.project).hostname) : '';
      const line = el('div', { class: `log-line log-${message.level}` },
        el('span', { class: 'log-time', title: fmtDateTime(message.time) }, fmtTime(message.time)),
        el('span', { class: 'log-level' }, badge(t(`logs.level${message.level.charAt(0).toUpperCase()}${message.level.slice(1)}`), LEVEL_VARIANT[message.level] || 'neutral')),
        el('span', { class: `log-project${projectName ? '' : ' is-system'}` }, projectName || t('logs.noProject')),
        el('span', { class: 'log-body' }, message.body),
        el('span', { class: 'log-seq', title: `#${message.seqno}` }, `#${message.seqno}`),
      );
      box.appendChild(line);
    });
    listEl.appendChild(box);
    listEl.appendChild(el('p', { class: 'list-hint log-note' }, `${t('logs.newestFirst')} · ${t('logs.maxNote')}`));
  };

  async function loadLogs({ quiet = false } = {}) {
    const seq = ++requestSeq;
    if (!quiet || !ui.data) drawMessages();
    try {
      const data = await api.logs({ level: ui.level, project: ui.project, q: ui.query.trim(), limit: ui.limit });
      if (destroyed || seq !== requestSeq) return;
      ui.data = data;
      drawMessages();
    } catch (error) {
      if (destroyed || seq !== requestSeq) return;
      clearEl(listEl);
      listEl.appendChild(errorBox({ message: describeError(error), onRetry: () => loadLogs() }));
      countEl.textContent = '';
    }
  }

  function startTimer() {
    stopTimer();
    if (ui.auto) {
      timer = setInterval(() => {
        if (!document.hidden) loadLogs({ quiet: true });
      }, 4000);
    }
  }
  function stopTimer() {
    if (timer) clearInterval(timer);
    timer = null;
  }

  // ---------------------------------------------------------------- toolbar
  const levelButtons = [];
  const levelWrap = el('div', { class: 'segmented segmented-sm', role: 'tablist', 'aria-label': t('logs.filterLevel') });
  ['all', 'info', 'warning', 'error'].forEach((level) => {
    const label = level === 'all' ? t('logs.levelAll') : t(`logs.level${level.charAt(0).toUpperCase()}${level.slice(1)}`);
    const btn = el('button', { class: `seg-btn${ui.level === level ? ' is-active' : ''}`, type: 'button' }, label);
    btn.addEventListener('click', () => {
      ui.level = level;
      levelButtons.forEach(({ key, node }) => node.classList.toggle('is-active', key === level));
      loadLogs();
    });
    levelButtons.push({ key: level, node: btn });
    levelWrap.appendChild(btn);
  });

  const projectSelect = el('select', { class: 'input select', 'aria-label': t('logs.filterProject') });
  projectSelect.appendChild(el('option', { value: '' }, t('logs.projectAll')));
  const seen = new Set();
  projects.forEach((project) => {
    seen.add(project.master_url);
    projectSelect.appendChild(el('option', { value: project.master_url }, project.project_name));
  });
  if (ui.project && !seen.has(ui.project)) {
    projectSelect.appendChild(el('option', { value: ui.project }, shortProjectName(ui.project)));
  }
  projectSelect.value = ui.project || '';
  projectSelect.addEventListener('change', () => {
    ui.project = projectSelect.value;
    loadLogs();
  });

  const searchInput = el('input', {
    class: 'input search-input', type: 'search', placeholder: t('logs.searchPlaceholder'),
    value: ui.query, 'aria-label': t('logs.searchPlaceholder'),
  });
  searchInput.addEventListener('input', () => {
    ui.query = searchInput.value;
    if (debounce) clearTimeout(debounce);
    debounce = setTimeout(() => {
      if (!destroyed) loadLogs();
    }, 300);
  });

  function clearFilters() {
    ui.level = 'all';
    ui.project = '';
    ui.query = '';
    searchInput.value = '';
    projectSelect.value = '';
    levelButtons.forEach(({ key, node }) => node.classList.toggle('is-active', key === 'all'));
    loadLogs();
  }

  const refreshBtn = button({ label: t('logs.refresh'), iconName: 'refresh', variant: 'subtle', size: 'sm', onClick: () => loadLogs() });
  const copyBtn = button({
    label: t('logs.copyLogs'), iconName: 'copy', variant: 'subtle', size: 'sm',
    onClick: async () => {
      const messages = [...((ui.data && ui.data.messages) || [])].sort((a, b) => a.seqno - b.seqno);
      if (!messages.length) return;
      const lines = messages.map((message) => {
        const project = message.project ? projectNames.get(message.project) || message.project : 'system';
        return `[${fmtDateTime(message.time)}] [${message.level.toUpperCase()}] [${project}] ${message.body}`;
      });
      const ok = await copyText(lines.join('\n'));
      toast(ok ? t('logs.copied') : t('common.error'), ok ? 'success' : 'error');
    },
  });

  const autoToggle = toggleRow({
    label: t('logs.autoRefresh'),
    checked: ui.auto,
    onChange: (checked) => {
      ui.auto = checked;
      liveDot.hidden = !checked;
      if (checked) {
        startTimer();
        loadLogs({ quiet: true });
      } else {
        stopTimer();
      }
    },
  });

  const toolbar = el('section', { class: 'card logs-toolbar' },
    el('div', { class: 'logs-toolbar-row' },
      levelWrap,
      el('span', { class: 'search-wrap logs-search' }, icon('search', 15), searchInput),
      el('span', { class: 'select-wrap' }, icon('globe', 15), projectSelect),
    ),
    el('div', { class: 'logs-toolbar-row logs-toolbar-bottom' },
      el('div', { class: 'logs-status' }, countEl, liveDot, el('span', { class: 'logs-note' }, t('logs.maxNote'))),
      el('div', { class: 'logs-actions' }, autoToggle, refreshBtn, copyBtn),
    ),
  );

  root.append(toolbar, listEl);
  container.appendChild(root);
  liveDot.hidden = !ui.auto;
  loadLogs();
  startTimer();

  return {
    refresh: () => loadLogs({ quiet: true }),
    destroy: () => {
      destroyed = true;
      stopTimer();
      if (debounce) clearTimeout(debounce);
    },
  };
}
