// Tasks view: active, queued and completed results with actions and details.

import { icon, projectAvatar } from '../icons.js';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { el, clearEl, button, badge, emptyState, errorBox, confirmDialog, toast } from '../ui.js';
import {
  fmtBytes, fmtClock, fmtDateTime, fmtDuration, fmtNumber, fmtAgo,
  describeError, taskCategoryLabel, taskCategoryVariant, formatProgress, clamp, safeHttpUrl,
} from '../format.js';

function progressBar(fraction, variant = '') {
  const pct = clamp(Number(fraction) || 0, 0, 1) * 100;
  return el('div', { class: `progress${variant ? ` progress-${variant}` : ''}`, role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(Math.round(pct)) },
    el('span', { style: { width: `${pct}%` } }));
}

function formatAppVersion(versionNum) {
  const num = Number(versionNum);
  if (!Number.isFinite(num) || num <= 0) return '—';
  return `${Math.floor(num / 100)}.${String(num % 100).padStart(2, '0')}`;
}

function fact(label, value, mono = false) {
  return el('div', { class: 'fact' },
    el('span', { class: 'fact-label' }, label),
    el('strong', { class: mono ? 'mono' : '' }, value),
  );
}

function taskDetails(task) {
  const active = task.active_task || {};
  const rows = [
    fact(t('tasks.wuNameLabel'), task.wu_name || '—', true),
    fact(t('tasks.projectLabel'), task.project_name || hostFromUrl(task.project_url)),
    fact(t('tasks.appLabel'), `${formatAppVersion(task.version_num || active.app_version_num)}${task.plan_class ? ` · ${task.plan_class}` : ''}`),
    fact(t('tasks.resourcesLabel'), task.resources || '—'),
    fact(t('tasks.stateLabel'), taskCategoryLabel(task.category)),
    fact(t('tasks.slotLabel'), active.slot !== undefined ? String(active.slot) : '—'),
    fact(t('tasks.receivedLabel'), task.received_time ? fmtDateTime(task.received_time) : '—'),
    fact(t('tasks.deadlineLabel'), task.report_deadline ? fmtDateTime(task.report_deadline) : t('tasks.noDeadline')),
    fact(t('tasks.workingSetLabel'), active.working_set_size ? fmtBytes(active.working_set_size) : '—'),
    fact(t('tasks.elapsedLabel'), active.elapsed_time ? fmtClock(active.elapsed_time) : '—'),
  ];
  return el('div', { class: 'task-details', hidden: '' }, el('div', { class: 'facts-grid' }, rows));
}

function hostFromUrl(url) {
  try {
    return new URL(url).hostname;
  } catch {
    return url || '—';
  }
}

function taskCard(task, ctx) {
  const active = task.active_task || null;
  const fraction = active ? Number(active.fraction_done) || 0 : 0;
  const running = task.category === 'running';
  const suspendedTask = task.category === 'suspended';
  const card = el('article', { class: `task-card card${running ? ' is-running' : ''}` });

  const setBusy = (busy) => {
    card.classList.toggle('is-busy', busy);
    card.querySelectorAll('button').forEach((node) => {
      if (busy) {
        node.dataset.wasDisabled = node.disabled ? '1' : '0';
        node.disabled = true;
      } else if (node.dataset.wasDisabled !== '1') {
        node.disabled = false;
      }
    });
  };

  const runAction = async (action, { doneMessage, confirm = null } = {}) => {
    if (confirm) {
      const accepted = await confirmDialog(confirm);
      if (!accepted) return;
    }
    setBusy(true);
    try {
      await api.taskAction(task.project_url, task.name, action);
      toast(doneMessage, 'success');
    } catch (error) {
      toast(describeError(error), 'error');
    }
    await ctx.reloadData();
  };

  const actions = el('div', { class: 'task-actions' });
  if (active) {
    if (suspendedTask) {
      actions.appendChild(button({
        label: t('tasks.resume'), iconName: 'play', variant: 'subtle', size: 'sm',
        onClick: () => runAction('resume', { doneMessage: t('tasks.resumedToast') }),
      }));
    } else {
      actions.appendChild(button({
        label: t('tasks.suspend'), iconName: 'pause', variant: 'subtle', size: 'sm',
        onClick: () => runAction('suspend', { doneMessage: t('tasks.suspendedToast') }),
      }));
    }
  }
  actions.appendChild(button({
    label: t('tasks.abort'), iconName: 'square', variant: 'danger-ghost', size: 'sm',
    onClick: () => runAction('abort', {
      doneMessage: t('tasks.abortedToast'),
      confirm: {
        title: t('tasks.abortConfirmTitle'),
        text: t('tasks.abortConfirmText', { task: task.name }),
        confirmLabel: t('tasks.abortConfirm'),
        danger: true,
        iconName: 'square',
      },
    }),
  }));

  const siteUrl = safeHttpUrl(task.project_url);
  const head = el('div', { class: 'task-head' },
    projectAvatar(task.project_name || hostFromUrl(task.project_url), 38),
    el('div', { class: 'task-title' },
      el('div', { class: 'task-title-row' },
        el('h3', { title: task.name }, task.name),
        badge(taskCategoryLabel(task.category), taskCategoryVariant(task.category)),
        task.project_suspended_via_gui && !suspendedTask ? badge(t('status.suspendedByUser'), 'warn') : null,
      ),
      el('small', {},
        siteUrl ? el('a', { href: siteUrl, target: '_blank', rel: 'noopener noreferrer' }, task.project_name || hostFromUrl(task.project_url)) : (task.project_name || hostFromUrl(task.project_url)),
        ` · ${t('tasks.wuNameLabel')}: ${task.wu_name || '—'}`,
      ),
    ),
    actions,
  );

  const body = [];
  if (active) {
    body.push(el('div', { class: 'task-progress' },
      el('div', { class: 'task-progress-top' },
        el('span', {}, `${t('tasks.progressLabel')} ${formatProgress(fraction)}%`),
        el('span', { class: 'task-eta' }, icon('clock', 14), `${t('tasks.remainingLabel')}: ${fmtDuration(task.estimated_cpu_time_remaining)}`),
      ),
      progressBar(fraction, suspendedTask ? 'warn' : ''),
    ));
  }
  const meta = el('div', { class: 'task-meta' });
  if (active) {
    meta.appendChild(el('span', { class: 'meta-chip' }, icon('timer', 14), `${t('tasks.elapsedLabel')}: ${fmtClock(active.elapsed_time)}`));
    meta.appendChild(el('span', { class: 'meta-chip' }, icon('cpu', 14), `${t('tasks.progressLabel')} CPU: ${fmtClock(active.current_cpu_time)}`));
    meta.appendChild(el('span', { class: 'meta-chip' }, icon('memory', 14), fmtBytes(active.working_set_size)));
    meta.appendChild(el('span', { class: 'meta-chip' }, icon('clock', 14), `${t('tasks.deadlineLabel')}: ${task.report_deadline ? fmtDateTime(task.report_deadline) : '—'}`));
  } else {
    meta.appendChild(el('span', { class: 'meta-chip' }, icon('clock', 14), `${t('tasks.remainingLabel')}: ${fmtDuration(task.estimated_cpu_time_remaining)}`));
    meta.appendChild(el('span', { class: 'meta-chip' }, icon('hardDrive', 14), task.resources || 'CPU'));
    meta.appendChild(el('span', { class: 'meta-chip' }, icon('clock', 14), `${t('tasks.deadlineLabel')}: ${task.report_deadline ? fmtDateTime(task.report_deadline) : '—'}`));
  }
  body.push(meta);

  const details = taskDetails(task);
  const toggleBtn = button({
    label: t('tasks.detailsToggle'), iconName: 'chevronDown', variant: 'ghost', size: 'sm',
    className: 'details-toggle',
    onClick: () => {
      details.hidden = !details.hidden;
      toggleBtn.classList.toggle('is-open', !details.hidden);
      const label = toggleBtn.querySelector('span');
      if (label) label.textContent = details.hidden ? t('tasks.detailsToggle') : t('common.hideDetails');
    },
  });
  const detailsRow = el('div', { class: 'task-details-wrap' }, toggleBtn, details);
  body.push(detailsRow);

  card.append(head, ...body);
  return card;
}

function completedRow(row) {
  const isError = row.category === 'error';
  return el('article', { class: `result-row card${isError ? ' is-error' : ''}` },
    el('span', { class: `result-icon${isError ? ' is-error' : ''}` }, icon(isError ? 'xCircle' : 'checkCircle', 20)),
    el('div', { class: 'result-main' },
      el('div', { class: 'result-title-row' },
        el('strong', { title: row.result_name }, row.result_name),
        isError ? badge(t('tasks.exitError'), 'bad') : badge(t('tasks.exitOk'), 'good'),
      ),
      el('small', {}, `${row.project_name || hostFromUrl(row.project_url)} · ${row.app_name || 'BOINC'}`),
      el('div', { class: 'task-meta result-meta' },
        el('span', { class: 'meta-chip' }, icon('clock', 14), `${t('tasks.completedAt')}: ${fmtDateTime(row.completed_time)} (${fmtAgo(row.completed_time)})`),
        row.cpu_time ? el('span', { class: 'meta-chip' }, icon('cpu', 14), `CPU: ${fmtClock(row.cpu_time)}` ) : null,
        row.elapsed_time ? el('span', { class: 'meta-chip' }, icon('timer', 14), `${t('tasks.elapsedLabel')}: ${fmtClock(row.elapsed_time)}`) : null,
      ),
    ),
    el('div', { class: 'result-exit' },
      el('span', { class: 'fact-label' }, t('tasks.exitStatusLabel')),
      isError ? badge(t('tasks.exitCode', { code: row.exit_status }), 'bad') : el('strong', { class: 'mono' }, '0'),
    ),
  );
}

export function renderTasks(container, ctx) {
  clearEl(container);
  const data = ctx.state.dashboard;
  const ui = ctx.state.tasksUi || (ctx.state.tasksUi = { tab: 'active', filter: 'all', query: '' });
  const root = el('div', { class: 'view view-tasks' });

  if (!data || data.connected === false) {
    const err = data && data.error ? data.error : ctx.state.dashboardError;
    root.appendChild(errorBox({ message: err ? describeError(err) : t('tasks.loadingError'), onRetry: () => ctx.reloadData() }));
    container.appendChild(root);
    return {};
  }

  const projects = data.projects || [];
  const tasks = data.tasks || [];
  const results = data.old_results || [];
  const activeTasks = tasks.filter((task) => task.active_task);
  const queuedTasks = tasks.filter((task) => !task.active_task);

  // ---------------------------------------------------------------- tabs + search
  const tabActiveBtn = el('button', { class: `seg-btn${ui.tab === 'active' ? ' is-active' : ''}`, type: 'button' },
    icon('activity', 15), el('span', {}, t('tasks.tabActive')), el('em', {}, String(tasks.length)));
  const tabDoneBtn = el('button', { class: `seg-btn${ui.tab === 'completed' ? ' is-active' : ''}`, type: 'button' },
    icon('checkCircle', 15), el('span', {}, t('tasks.tabCompleted')), el('em', {}, String(results.length)));
  tabActiveBtn.addEventListener('click', () => {
    ui.tab = 'active';
    ui.filter = 'all';
    ctx.rerender();
  });
  tabDoneBtn.addEventListener('click', () => {
    ui.tab = 'completed';
    ui.filter = 'all';
    ctx.rerender();
  });

  const searchInput = el('input', {
    class: 'input search-input', type: 'search', placeholder: t('tasks.searchPlaceholder'),
    value: ui.query, 'aria-label': t('common.search'),
  });

  const chips = el('div', { class: 'chip-row' });
  const listWrap = el('div', { class: 'task-list-wrap' });

  const matchesQuery = (haystack) => {
    const q = ui.query.trim().toLowerCase();
    if (!q) return true;
    return haystack.some((part) => String(part || '').toLowerCase().includes(q));
  };

  const drawChips = () => {
    clearEl(chips);
    const isActive = ui.tab === 'active';
    const filters = isActive
      ? ['all', 'running', 'suspended', 'queued', 'downloading', 'uploading']
      : ['all', 'completed', 'error', 'aborted'];
    filters.forEach((key) => {
      const label = key === 'all' ? t('tasks.filterAll') : taskCategoryLabel(key);
      const chip = el('button', { class: `chip${ui.filter === key ? ' is-active' : ''}`, type: 'button' }, label);
      chip.addEventListener('click', () => {
        ui.filter = key;
        drawChips();
        drawList();
      });
      chips.appendChild(chip);
    });
  };

  const drawList = () => {
    clearEl(listWrap);
    if (ui.tab === 'active') {
      const filtered = tasks.filter((task) => (ui.filter === 'all' || task.category === ui.filter) && matchesQuery([task.name, task.wu_name, task.project_name]));
      if (tasks.length === 0) {
        listWrap.appendChild(el('div', { class: 'card' }, emptyState({
          iconName: 'activity', title: t('tasks.emptyActiveTitle'), text: t('tasks.emptyActiveHint'),
          action: projects.length === 0 ? button({ label: t('projects.addProject'), iconName: 'plus', variant: 'primary', onClick: () => ctx.openWizard() }) : null,
        })));
        return;
      }
      if (filtered.length === 0) {
        listWrap.appendChild(el('div', { class: 'card' }, emptyState({ iconName: 'search', title: t('logs.emptyTitle'), text: t('tasks.emptyActiveHint'), compact: true })));
        return;
      }
      const active = filtered.filter((task) => task.active_task);
      const queued = filtered.filter((task) => !task.active_task);
      if (active.length) {
        listWrap.appendChild(el('h3', { class: 'list-section-title' }, `${t('tasks.activeSection')} · ${active.length}`));
        const stack = el('div', { class: 'task-list' });
        active.forEach((task) => stack.appendChild(taskCard(task, ctx)));
        listWrap.appendChild(stack);
      }
      if (queued.length) {
        listWrap.appendChild(el('h3', { class: 'list-section-title' }, `${t('tasks.queuedSection')} · ${queued.length}`));
        const stack = el('div', { class: 'task-list' });
        queued.forEach((task) => stack.appendChild(taskCard(task, ctx)));
        listWrap.appendChild(stack);
      }
    } else {
      const filtered = results.filter((row) => (ui.filter === 'all' || row.category === ui.filter) && matchesQuery([row.result_name, row.app_name, row.project_name]));
      if (results.length === 0) {
        listWrap.appendChild(el('div', { class: 'card' }, emptyState({ iconName: 'history', title: t('tasks.emptyCompletedTitle'), text: t('tasks.emptyCompletedHint') })));
        return;
      }
      if (filtered.length === 0) {
        listWrap.appendChild(el('div', { class: 'card' }, emptyState({ iconName: 'search', title: t('logs.emptyTitle'), text: t('tasks.emptyCompletedHint'), compact: true })));
        return;
      }
      listWrap.appendChild(el('p', { class: 'list-hint' }, t('tasks.completedHint')));
      const stack = el('div', { class: 'result-list' });
      filtered.forEach((row) => stack.appendChild(completedRow(row)));
      listWrap.appendChild(stack);
    }
  };

  searchInput.addEventListener('input', () => {
    ui.query = searchInput.value;
    drawList();
  });

  root.appendChild(el('div', { class: 'view-toolbar tasks-toolbar' },
    el('div', { class: 'segmented', role: 'tablist' }, tabActiveBtn, tabDoneBtn),
    el('div', { class: 'toolbar-right' }, el('span', { class: 'search-wrap' }, icon('search', 15), searchInput)),
  ));
  root.appendChild(el('div', { class: 'tasks-filters' }, chips));
  root.appendChild(listWrap);

  drawChips();
  drawList();
  container.appendChild(root);
  return {};
}
