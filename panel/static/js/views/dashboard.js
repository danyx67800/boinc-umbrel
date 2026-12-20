// Dashboard view: client status, credits, running tasks, chart and recent activity.

import { icon, projectAvatar } from '../icons.js';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { el, clearEl, button, badge, emptyState, errorBox, toast, iconEl } from '../ui.js';
import { renderHistoryChart } from '../charts.js';
import {
  fmtCredits, fmtCreditsExact, fmtDuration, fmtPct, fmtBytes, fmtAgo, fmtNumber,
  describeError, taskCategoryLabel, taskCategoryVariant, formatProgress, clamp,
} from '../format.js';

function progressBar(fraction, variant = '') {
  const pct = clamp(Number(fraction) || 0, 0, 1) * 100;
  return el('div', { class: `progress${variant ? ` progress-${variant}` : ''}`, role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(Math.round(pct)) },
    el('span', { style: { width: `${pct}%` } }));
}

function statCard({ iconName, tone, label, value, sub, title, onClick }) {
  const node = el('div', { class: `stat-card stat-${tone}` },
    el('div', { class: 'stat-icon' }, icon(iconName, 20)),
    el('div', { class: 'stat-content' },
      el('span', { class: 'stat-label' }, label),
      el('strong', { class: 'stat-value', title: title || undefined }, value),
      sub ? el('span', { class: 'stat-sub' }, sub) : null,
    ),
  );
  if (onClick) {
    node.classList.add('is-clickable');
    node.tabIndex = 0;
    node.setAttribute('role', 'button');
    node.addEventListener('click', onClick);
    node.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        onClick();
      }
    });
  }
  return node;
}

function activeTaskRow(task) {
  const active = task.active_task || {};
  const fraction = Number(active.fraction_done) || 0;
  const running = task.category === 'running';
  return el('div', { class: 'mini-task' },
    el('div', { class: 'mini-task-top' },
      el('div', { class: 'mini-task-title' },
        el('strong', { title: task.name }, task.name),
        el('small', {}, task.project_name || '')
      ),
      badge(taskCategoryLabel(task.category), taskCategoryVariant(task.category)),
    ),
    el('div', { class: 'mini-task-progress' },
      progressBar(fraction, running ? '' : 'warn'),
      el('span', { class: 'mini-task-pct' }, `${formatProgress(fraction)}%`),
    ),
    el('div', { class: 'mini-task-meta' },
      el('span', {}, `${t('dashboard.remainingLabel')}: ${fmtDuration(task.estimated_cpu_time_remaining)}`),
      active.elapsed_time ? el('span', {}, fmtDuration(active.elapsed_time)) : null,
    ),
  );
}

function projectRow(project, ctx) {
  const share = Number(project.resource_share_pct) || 0;
  const suspended = project.flags && project.flags.suspended_via_gui;
  const noWork = project.flags && project.flags.dont_request_more_work;
  return el('div', { class: 'project-row' },
    projectAvatar(project.project_name, 40),
    el('div', { class: 'project-row-main' },
      el('div', { class: 'project-row-title' },
        el('strong', {}, project.project_name),
        suspended ? badge(t('projects.suspendedBadge'), 'warn') : null,
        noWork ? badge(t('projects.noWorkBadge'), 'neutral') : null,
      ),
      el('div', { class: 'project-row-meta' },
        project.user_name ? el('span', {}, project.user_name) : null,
        project.team_name ? el('span', {}, project.team_name) : null,
      ),
      el('div', { class: 'project-row-share' },
        el('div', { class: 'progress progress-thin' }, el('span', { style: { width: `${clamp(share, 0, 100)}%` } })),
        el('small', {}, t('dashboard.shareLabel') + ` ${fmtPct(share)}`),
      ),
    ),
    el('div', { class: 'project-row-credit' },
      el('strong', { title: fmtCreditsExact(project.user_total_credit) }, fmtCredits(project.user_total_credit)),
      el('small', {}, t('dashboard.creditsLabel')),
    ),
  );
}

function renderOffline(root, ctx) {
  const data = ctx.state.dashboard;
  const err = data && data.error ? data.error : ctx.state.dashboardError;
  const message = err ? describeError(err) : t('dashboard.offlineDesc');
  const retry = ctx.state.loadingDashboard
    ? button({ label: t('common.loading'), iconName: 'refresh', variant: 'primary', disabled: true })
    : button({
        label: t('common.retry'),
        iconName: 'refresh',
        variant: 'primary',
        onClick: async () => {
          await ctx.reloadData();
        },
      });
  root.appendChild(
    el('div', { class: 'offline-card card' },
      el('div', { class: 'offline-art', 'aria-hidden': 'true' },
        el('span', { class: 'offline-ring ring-1' }),
        el('span', { class: 'offline-ring ring-2' }),
        el('span', { class: 'offline-icon' }, icon('server', 38)),
      ),
      el('h2', {}, t('dashboard.offlineTitle')),
      el('p', { class: 'offline-desc' }, message),
      el('p', { class: 'offline-hint' }, t('dashboard.offlineHint')),
      el('div', { class: 'offline-actions' }, retry),
    ),
  );
}

export function renderDashboard(container, ctx) {
  clearEl(container);
  const data = ctx.state.dashboard;
  const root = el('div', { class: 'view view-dashboard' });

  if (!data || data.connected === false) {
    renderOffline(root, ctx);
    container.appendChild(root);
    return {};
  }

  const projects = data.projects || [];
  const tasks = data.tasks || [];
  const oldResults = data.old_results || [];
  const totals = data.totals || {};
  const cc = data.cc_status || {};
  const auto = data.automation || {};
  const holds = auto.holds || [];
  const metrics = data.metrics || { current: {}, history: [] };
  const history = metrics.history || [];
  const runningTasks = tasks.filter((task) => task.category === 'running');
  const suspendedTasks = tasks.filter((task) => task.category === 'suspended');
  const queuedTasks = tasks.filter((task) => !task.active_task && ['queued', 'downloading', 'uploading'].includes(task.category));
  const activeTasks = tasks.filter((task) => task.active_task);
  const completedRecent = oldResults.filter((row) => row.category === 'completed').length;
  const errorRecent = oldResults.filter((row) => row.category === 'error').length;
  const mode = Number(cc.task_mode);
  const isRunning = mode === 1 || mode === 2;
  const holdReasons = holds.map((hold) => (hold === 'idle' ? t('status.holdIdle') : hold === 'thermal' ? t('status.holdThermal') : hold));

  // ---------------------------------------------------------------- hero
  let headline;
  let description;
  if (isRunning) {
    headline = mode === 1 ? t('dashboard.stateRunningAlways') : t('dashboard.stateRunningAuto');
    description = mode === 1 ? t('dashboard.descAlways') : t('dashboard.descAuto');
  } else {
    headline = t('dashboard.statePaused');
    if (auto.manual_pause) description = t('dashboard.descManual');
    else if (holdReasons.length) description = t('dashboard.descHeld', { reasons: holdReasons.join(', ') });
    else if (auto.managed_pause) description = t('dashboard.descManaged', { reason: holdReasons.join(', ') || t('status.managedPause') });
    else description = t('dashboard.descNeverExternal');
  }

  const actionWrap = el('div', { class: 'hero-actions' });
  const makeModeButton = async (targetMode) => {
    clearEl(actionWrap);
    actionWrap.appendChild(button({ label: targetMode === 'never' ? t('dashboard.pausing') : t('dashboard.resuming'), iconName: 'refresh', variant: 'primary', disabled: true }));
    try {
      await api.runMode(targetMode);
      toast(targetMode === 'never' ? t('dashboard.pausedToast') : t('dashboard.resumedToast'), 'success');
      await ctx.reloadData();
    } catch (error) {
      toast(describeError(error), 'error');
      await ctx.reloadData();
    }
  };
  if (isRunning) {
    actionWrap.appendChild(button({ label: t('dashboard.pause'), iconName: 'pause', variant: 'subtle', onClick: () => makeModeButton('never') }));
  } else {
    actionWrap.appendChild(button({ label: t('dashboard.resume'), iconName: 'play', variant: 'primary', onClick: () => makeModeButton('auto') }));
  }

  const current = metrics.current || {};
  const tempC = current.temp_c !== null && current.temp_c !== undefined ? current.temp_c : auto.temperature && auto.temperature.available ? auto.temperature.max_c : null;
  const ramPct = current.ram_pct !== null && current.ram_pct !== undefined ? current.ram_pct : null;
  const host = data.host || {};
  const client = data.client || {};

  const hero = el('section', { class: `hero card${isRunning ? ' hero-running' : ' hero-paused'}` },
    el('div', { class: 'hero-main' },
      el('div', { class: `hero-orb${isRunning ? ' is-live' : ''}` }, icon(isRunning ? 'activity' : 'pause', 28)),
      el('div', { class: 'hero-text' },
        el('div', { class: 'hero-badges' },
          el('span', { class: `live-pill${isRunning ? ' is-live' : ' is-paused'}` },
            el('span', { class: 'live-dot' }),
            isRunning ? t('status.taskModeAuto') : t('status.taskModeNever'),
          ),
          holds.map((hold) => badge(hold === 'idle' ? t('status.holdIdleShort') : hold === 'thermal' ? t('status.holdThermalShort') : hold, 'warn', hold === 'thermal' ? 'thermometer' : 'clock')),
          auto.manual_pause ? badge(t('status.manualPause'), 'warn') : null,
        ),
        el('h2', {}, headline),
        el('p', {}, description),
      ),
      actionWrap,
    ),
    el('div', { class: 'hero-meta' },
      el('span', { class: 'meta-chip' }, icon('server', 15), `${t('dashboard.clientLabel')} ${client.version || '—'}`),
      el('span', { class: 'meta-chip' }, icon('cpu', 15), `${fmtNumber(host.ncpus || 0)} ${t('dashboard.coresLabel', { n: '' }).trim()}`),
      el('span', { class: 'meta-chip' }, icon('memory', 15), ramPct !== null ? t('dashboard.ramLabel', { pct: fmtNumber(ramPct, { maximumFractionDigits: 0 }) }) : fmtBytes(host.memory_bytes || 0)),
      tempC !== null && tempC !== undefined ? el('span', { class: 'meta-chip' }, icon('thermometer', 15), t('dashboard.tempNow', { temp: fmtNumber(tempC, { maximumFractionDigits: 1 }) })) : null,
      el('span', { class: 'meta-chip meta-muted' }, icon('clock', 15), t('dashboard.lastUpdate', { time: fmtAgo(data.updated_at) })),
    ),
  );

  // ---------------------------------------------------------------- stats
  const stats = el('section', { class: 'stats-grid' },
    statCard({
      iconName: 'award', tone: 'violet', label: t('dashboard.creditsTotal'),
      value: fmtCredits(totals.user_total_credit), title: fmtCreditsExact(totals.user_total_credit),
      sub: `${t('dashboard.creditsHost')}: ${fmtCredits(totals.host_total_credit)}`,
    }),
    statCard({
      iconName: 'activity', tone: 'blue', label: t('dashboard.runningCount'),
      value: fmtNumber(runningTasks.length),
      sub: t('dashboard.queueSummary', { running: runningTasks.length, queued: queuedTasks.length, suspended: suspendedTasks.length }),
      onClick: () => ctx.navigate('tasks'),
    }),
    statCard({
      iconName: 'globe', tone: 'green', label: t('dashboard.projectsCount'),
      value: fmtNumber(projects.length),
      sub: projects.length ? `${t('projects.shareTotal', { total: fmtNumber(totals.resource_share_total, { maximumFractionDigits: 0 }) })}` : t('dashboard.noProjects'),
      onClick: () => ctx.navigate('projects'),
    }),
    statCard({
      iconName: 'checkCircle', tone: 'amber', label: t('dashboard.completedCount'),
      value: fmtNumber(completedRecent),
      sub: errorRecent > 0 ? `${t('dashboard.failedLabel')}: ${errorRecent}` : t('dashboard.completedRecent'),
      onClick: () => ctx.navigate('tasks'),
    }),
  );

  // ---------------------------------------------------------------- chart + active tasks
  const histSpanMin = history.length > 1 ? Math.max(1, Math.round((history[history.length - 1].t - history[0].t) / 60)) : null;
  const chartBody = el('div', { class: 'chart-wrap' });
  renderHistoryChart(chartBody, history, { height: 232 });
  const chartCard = el('section', { class: 'card chart-card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-head-text' },
        el('h3', {}, t('dashboard.chartTitle')),
        el('p', {}, histSpanMin ? t('dashboard.chartSubtitle', { minutes: histSpanMin }) : t('dashboard.chartSubtitleShort')),
      ),
      el('div', { class: 'chart-legend' },
        el('span', { class: 'legend-item legend-cpu' }, el('i', {}), t('dashboard.chartCpu')),
        el('span', { class: 'legend-item legend-ram' }, el('i', {}), t('dashboard.chartRam')),
        tempC !== null && tempC !== undefined ? el('span', { class: 'legend-item legend-temp' }, icon('thermometer', 14), t('dashboard.tempNow', { temp: fmtNumber(tempC, { maximumFractionDigits: 1 }) })) : null,
      ),
    ),
    chartBody,
  );

  const activeList = el('div', { class: 'list-stack' });
  if (activeTasks.length === 0) {
    activeList.appendChild(emptyState({
      iconName: 'activity', title: t('dashboard.noActiveTasks'), text: t('dashboard.noActiveTasksHint'), compact: true,
      action: projects.length === 0 ? button({ label: t('dashboard.addFirstProject'), iconName: 'plus', variant: 'primary', size: 'sm', onClick: () => ctx.openWizard() }) : button({ label: t('projects.addProject'), iconName: 'plus', variant: 'subtle', size: 'sm', onClick: () => ctx.openWizard() }),
    }));
  } else {
    const ordered = [...activeTasks].sort((a, b) => (a.category === 'running' ? -1 : 1) - (b.category === 'running' ? -1 : 1)).slice(0, 4);
    ordered.forEach((task) => activeList.appendChild(activeTaskRow(task)));
  }
  const activeCard = el('section', { class: 'card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-head-text' }, el('h3', {}, t('dashboard.activeTasks')), el('p', {}, t('dashboard.activeTasksSubtitle'))),
      button({ label: t('dashboard.viewAllTasks'), iconName: 'arrowRight', variant: 'ghost', size: 'sm', onClick: () => ctx.navigate('tasks') }),
    ),
    activeList,
  );

  // ---------------------------------------------------------------- projects + recent
  const projectList = el('div', { class: 'list-stack' });
  if (projects.length === 0) {
    projectList.appendChild(emptyState({
      iconName: 'globe', title: t('dashboard.noProjects'), text: t('dashboard.noProjectsHint'), compact: true,
      action: button({ label: t('dashboard.addFirstProject'), iconName: 'plus', variant: 'primary', size: 'sm', onClick: () => ctx.openWizard() }),
    }));
  } else {
    projects.forEach((project) => projectList.appendChild(projectRow(project, ctx)));
  }
  const projectsCard = el('section', { class: 'card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-head-text' }, el('h3', {}, t('dashboard.projectsCard')), el('p', {}, t('dashboard.projectsCardSubtitle'))),
      button({ label: t('dashboard.viewProjects'), iconName: 'arrowRight', variant: 'ghost', size: 'sm', onClick: () => ctx.navigate('projects') }),
    ),
    projectList,
  );

  const recentList = el('div', { class: 'list-stack' });
  if (oldResults.length === 0) {
    recentList.appendChild(emptyState({ iconName: 'history', title: t('dashboard.noRecent'), text: t('dashboard.noRecentHint'), compact: true }));
  } else {
    oldResults.slice(0, 6).forEach((row) => {
      const isError = row.category === 'error';
      recentList.appendChild(el('div', { class: 'activity-row' },
        el('span', { class: `activity-icon${isError ? ' is-error' : ''}` }, icon(isError ? 'xCircle' : 'checkCircle', 18)),
        el('div', { class: 'activity-main' },
          el('strong', { title: row.result_name }, row.result_name),
          el('small', {}, `${row.project_name || ''} · ${fmtAgo(row.completed_time)}`),
        ),
        el('span', { class: 'activity-side' },
          isError
            ? badge(t('dashboard.exitCode', { code: row.exit_status }), 'bad')
            : badge(t('dashboard.completedLabel'), 'good'),
        ),
      ));
    });
  }
  const recentCard = el('section', { class: 'card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-head-text' }, el('h3', {}, t('dashboard.recentTitle')), el('p', {}, t('dashboard.recentSubtitle'))),
      button({ label: t('dashboard.viewAllTasks'), iconName: 'arrowRight', variant: 'ghost', size: 'sm', onClick: () => ctx.navigate('tasks') }),
    ),
    recentList,
  );

  root.append(
    hero,
    stats,
    el('div', { class: 'grid-main' }, chartCard, activeCard),
    el('div', { class: 'grid-two' }, projectsCard, recentCard),
  );
  container.appendChild(root);
  return {};
}
