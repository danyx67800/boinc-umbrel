// BOINC Umbrel panel shell: store, router, polling, notifications and updates.

import { api } from './api.js';
import { icon, brandMark } from './icons.js';
import { t, setLanguage, applyI18n, getLanguage } from './i18n.js';
import { el, clearEl, toast, openModal, hasActiveModal, button } from './ui.js';
import {
  describeError, fmtAgo, fmtDate, eventTitle, eventBody, eventIcon, eventVariant, safeHttpUrl,
} from './format.js';
import { renderDashboard } from './views/dashboard.js';
import { renderProjects } from './views/projects.js';
import { renderTasks } from './views/tasks.js';
import { renderResources } from './views/resources.js';
import { renderLogs } from './views/logs.js';
import { renderSettings, renderChangelog } from './views/settings.js';
import { openWizard } from './wizard.js';
import {
  notificationSupported, notificationPermission, requestNotificationPermission, showBrowserNotification,
} from './browser-notify.js';

const ROUTES = ['dashboard', 'projects', 'tasks', 'resources', 'logs', 'settings'];
const UI_CACHE_KEY = 'boinc-umbrel-ui-v1';
const LAST_SEEN_KEY = 'boinc-umbrel-notif-seen-v1';
const UPDATE_DISMISS_KEY = 'boinc-umbrel-update-dismissed-v1';
const POLL_DASHBOARD_MS = 6000;
const POLL_NOTIFICATIONS_MS = 15000;

const VIEWS = {
  dashboard: { render: renderDashboard, title: 'dashboard.title', subtitle: 'dashboard.subtitle' },
  projects: { render: renderProjects, title: 'projects.title', subtitle: 'projects.subtitle' },
  tasks: { render: renderTasks, title: 'tasks.title', subtitle: 'tasks.subtitle' },
  resources: { render: renderResources, title: 'resources.title', subtitle: 'resources.subtitle' },
  logs: { render: renderLogs, title: 'logs.title', subtitle: 'logs.subtitle' },
  settings: { render: renderSettings, title: 'settings.title', subtitle: 'settings.subtitle' },
};

const NAV_ITEMS = [
  { route: 'dashboard', icon: 'grid', label: 'nav.dashboard' },
  { route: 'projects', icon: 'globe', label: 'nav.projects' },
  { route: 'tasks', icon: 'listChecks', label: 'nav.tasks' },
  { route: 'resources', icon: 'sliders', label: 'nav.resources' },
  { route: 'logs', icon: 'scroll', label: 'nav.logs' },
  { route: 'settings', icon: 'gear', label: 'nav.settings' },
];

const state = {
  ui: { theme: 'dark', language: 'it', onboarding_dismissed: false },
  dashboard: null,
  dashboardError: null,
  serverSettings: null,
  notificationPrefs: { task_completed: true, task_error: true, project_stuck: true },
  notifications: [],
  updates: null,
  appVersion: '0.1.0',
  route: 'dashboard',
  logsUi: null,
  tasksUi: null,
};

let currentHandle = null;
let lastShellKey = '';
let knownEventIds = null;
let lastSeenTs = Number(localStorage.getItem(LAST_SEEN_KEY) || 0) || 0;
let notifOpen = false;
let dismissedUpdateVersion = localStorage.getItem(UPDATE_DISMISS_KEY) || '';
let loadingDashboard = false;
let pollTimers = [];

// ------------------------------------------------------------------ UI preferences

function loadCachedUi() {
  try {
    const cached = JSON.parse(localStorage.getItem(UI_CACHE_KEY) || 'null');
    if (cached && typeof cached === 'object') {
      if (cached.theme === 'dark' || cached.theme === 'light') state.ui.theme = cached.theme;
      if (cached.language === 'it' || cached.language === 'en') state.ui.language = cached.language;
      state.ui.onboarding_dismissed = Boolean(cached.onboarding_dismissed);
    } else {
      const browserLang = (navigator.language || 'it').toLowerCase();
      state.ui.language = browserLang.startsWith('en') ? 'en' : 'it';
    }
  } catch {
    // keep defaults
  }
}

function cacheUi() {
  try {
    localStorage.setItem(UI_CACHE_KEY, JSON.stringify(state.ui));
  } catch {
    // storage may be unavailable (private mode)
  }
}

function applyTheme(theme) {
  const value = theme === 'light' ? 'light' : 'dark';
  document.documentElement.dataset.theme = value;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', value === 'light' ? '#f4f5fb' : '#0b0d17');
}

function adoptServerSettings(settings, { applyUi = true } = {}) {
  if (!settings) return;
  state.serverSettings = settings;
  if (settings.notification_prefs) {
    state.notificationPrefs = { ...state.notificationPrefs, ...settings.notification_prefs };
  }
  if (applyUi && settings.ui) {
    if (settings.ui.theme === 'dark' || settings.ui.theme === 'light') state.ui.theme = settings.ui.theme;
    if (settings.ui.language === 'it' || settings.ui.language === 'en') state.ui.language = settings.ui.language;
    state.ui.onboarding_dismissed = Boolean(settings.ui.onboarding_dismissed);
    setLanguage(state.ui.language);
    applyTheme(state.ui.theme);
    cacheUi();
  }
}

async function applyUiPatch(patch, { silent = false } = {}) {
  state.ui = { ...state.ui, ...patch };
  cacheUi();
  setLanguage(state.ui.language);
  applyTheme(state.ui.theme);
  applyI18n(document);
  if (state.serverSettings) state.serverSettings.ui = { ...(state.serverSettings.ui || {}), ...patch };
  updateShell();
  try {
    await api.patchUi(patch);
    return true;
  } catch (error) {
    if (!silent) toast(describeError(error), 'error');
    return false;
  }
}

async function dismissOnboarding() {
  if (state.ui.onboarding_dismissed) return;
  await applyUiPatch({ onboarding_dismissed: true }, { silent: true });
}

// ------------------------------------------------------------------ data loading

async function loadHealth() {
  try {
    const health = await api.health();
    if (health && health.version) state.appVersion = health.version;
  } catch {
    // keep default version
  }
}

async function reloadDashboard() {
  loadingDashboard = true;
  try {
    const data = await api.dashboard();
    state.dashboard = data;
    state.dashboardError = null;
  } catch (error) {
    state.dashboard = {
      connected: false,
      error: { code: error.code || 'network_error', message: error.message },
      projects: [], tasks: [], old_results: [], metrics: { current: {}, history: [] }, automation: {},
    };
    state.dashboardError = error;
  } finally {
    loadingDashboard = false;
  }
  return state.dashboard;
}

async function loadServerSettings({ applyUi = false } = {}) {
  if (!state.dashboard || !state.dashboard.connected) return false;
  try {
    const settings = await api.getSettings();
    adoptServerSettings(settings, { applyUi });
    return true;
  } catch {
    return false;
  }
}

async function loadNotifications() {
  try {
    const data = await api.notifications(30);
    state.notifications = data.events || [];
    if (data.prefs) state.notificationPrefs = { ...state.notificationPrefs, ...data.prefs };
    const events = state.notifications;
    if (knownEventIds === null) {
      knownEventIds = new Set(events.map((event) => event.id));
    } else {
      const fresh = events.filter((event) => !knownEventIds.has(event.id));
      fresh.forEach((event) => {
        knownEventIds.add(event.id);
        maybeBrowserNotify(event);
      });
    }
    if (notifOpen) renderNotificationPanel();
    updateNotifBadge();
  } catch {
    // notifications are optional: ignore polling errors
  }
}

function maybeBrowserNotify(event) {
  const prefKey = event && event.type;
  if (!prefKey || state.notificationPrefs[prefKey] === false) return;
  if (!notificationSupported() || Notification.permission !== 'granted') return;
  showBrowserNotification(eventTitle(event), eventBody(event), {
    tag: event.id || prefKey,
    onClick: () => {
      window.location.hash = event.type === 'project_stuck' ? '#/projects' : '#/tasks';
    },
  });
}

async function loadUpdates(force = false) {
  try {
    const data = await api.updates(force);
    state.updates = data;
  } catch (error) {
    state.updates = {
      current_version: state.appVersion,
      latest_version: null,
      update_available: false,
      error: 'update_check_failed',
      changelog: '',
      release_url: '',
      no_releases: false,
      published_at: null,
    };
  }
  updateShell();
  return state.updates;
}

// ------------------------------------------------------------------ notifications panel

function updateNotifBadge() {
  const badge = document.getElementById('notif-badge');
  if (!badge) return;
  const unread = state.notifications.filter((event) => Number(event.ts) > lastSeenTs).length;
  if (unread > 0) {
    badge.hidden = false;
    badge.textContent = unread > 9 ? '9+' : String(unread);
  } else {
    badge.hidden = true;
    badge.textContent = '';
  }
}

function markNotificationsSeen() {
  const newest = state.notifications.reduce((max, event) => Math.max(max, Number(event.ts) || 0), 0);
  const nowSec = Math.floor(Date.now() / 1000);
  lastSeenTs = Math.max(lastSeenTs, newest, nowSec);
  try {
    localStorage.setItem(LAST_SEEN_KEY, String(lastSeenTs));
  } catch {
    // ignore
  }
  updateNotifBadge();
}

function eventTargetRoute(type) {
  return type === 'project_stuck' ? 'projects' : 'tasks';
}

function renderNotificationPanel() {
  const panel = document.getElementById('notif-panel');
  if (!panel) return;
  clearEl(panel);
  const head = el('div', { class: 'notif-panel-head' },
    el('div', {}, el('strong', {}, t('topbar.notifications')), el('small', {}, t('topbar.events'))),
    button({
      iconName: 'gear', iconOnly: true, variant: 'ghost', size: 'sm', title: t('topbar.openSettings'), ariaLabel: t('topbar.openSettings'),
      onClick: () => {
        closeNotifPanel();
        ctx.navigate('settings');
      },
    }),
  );
  panel.appendChild(head);

  const body = el('div', { class: 'notif-panel-body' });
  if (!state.notifications.length) {
    body.appendChild(el('div', { class: 'notif-empty' },
      el('span', { class: 'notif-empty-icon' }, icon('bell', 22)),
      el('strong', {}, t('topbar.noNotifications')),
      el('p', {}, t('topbar.noNotificationsHint')),
    ));
  } else {
    state.notifications.slice(0, 12).forEach((event) => {
      body.appendChild(el('button', {
        class: `notif-item notif-${eventVariant(event.type)}`, type: 'button',
        onclick: () => {
          closeNotifPanel();
          ctx.navigate(eventTargetRoute(event.type));
        },
      },
        el('span', { class: 'notif-icon' }, icon(eventIcon(event.type), 16)),
        el('span', { class: 'notif-text' }, el('strong', {}, eventTitle(event)), el('small', {}, eventBody(event))),
        el('span', { class: 'notif-time' }, fmtAgo(event.ts)),
      ));
    });
  }
  panel.appendChild(body);

  const foot = el('div', { class: 'notif-panel-foot' });
  if (!notificationSupported()) {
    foot.appendChild(el('small', { class: 'notif-foot-note' }, t('topbar.browserNotificationsUnsupported')));
  } else {
    const perm = notificationPermission();
    if (perm === 'default') {
      foot.appendChild(button({
        label: t('topbar.enableBrowserNotifications'), iconName: 'bell', variant: 'subtle', size: 'sm',
        onClick: async () => {
          const result = await requestNotificationPermission();
          if (result === 'granted') toast(t('topbar.browserNotificationsOn'), 'success');
          renderNotificationPanel();
        },
      }));
    } else if (perm === 'granted') {
      foot.appendChild(el('small', { class: 'notif-foot-note is-good' }, icon('checkCircle', 13), t('topbar.browserNotificationsOn')));
    } else {
      foot.appendChild(el('small', { class: 'notif-foot-note is-warn' }, icon('alertTriangle', 13), t('topbar.browserNotificationsDenied')));
    }
  }
  panel.appendChild(foot);
}

function openNotifPanel() {
  const panel = document.getElementById('notif-panel');
  const btn = document.getElementById('notif-btn');
  if (!panel || !btn) return;
  notifOpen = true;
  renderNotificationPanel();
  panel.hidden = false;
  btn.setAttribute('aria-expanded', 'true');
  markNotificationsSeen();
  loadNotifications();
}

function closeNotifPanel() {
  const panel = document.getElementById('notif-panel');
  const btn = document.getElementById('notif-btn');
  if (!panel || !btn) return;
  notifOpen = false;
  panel.hidden = true;
  btn.setAttribute('aria-expanded', 'false');
}

// ------------------------------------------------------------------ update banner / modal

function openUpdateModal() {
  const update = state.updates;
  if (!update || !update.update_available) return;
  const releaseUrl = safeHttpUrl(update.release_url);
  const content = el('div', { class: 'update-modal' },
    el('div', { class: 'update-modal-head' },
      el('span', { class: 'update-orb' }, icon('sparkles', 24)),
      el('div', {},
        el('strong', {}, update.release_name || `BOINC Umbrel v${update.latest_version}`),
        el('small', {}, `v${update.current_version} → v${update.latest_version}${update.published_at ? ` · ${fmtDate(Date.parse(update.published_at) / 1000)}` : ''}`),
      ),
    ),
    ...(/^#{1,4}\s+/m.test(update.changelog || '') ? [] : [el('h4', {}, t('settings.changelogTitle'))]),
    update.changelog ? renderChangelog(update.changelog) : el('p', { class: 'field-hint' }, t('settings.noChangelog')),
    el('div', { class: 'notice-inline update-hint' }, icon('info', 15), t('settings.updateHint')),
  );
  const footer = [button({ label: t('common.close'), variant: 'ghost', onClick: () => modal.close() })];
  if (releaseUrl) {
    footer.push(el('a', { class: 'btn primary', href: releaseUrl, target: '_blank', rel: 'noopener noreferrer' },
      icon('external', 16), el('span', {}, t('settings.releaseLink'))));
  }
  const modal = openModal({ title: t('settings.updateAvailableBadge'), subtitle: update.release_name || '', content, footer, size: 'md' });
}

function renderUpdateBanner() {
  const banner = document.getElementById('update-banner');
  if (!banner) return;
  const update = state.updates;
  clearEl(banner);
  if (!update || !update.update_available || !update.latest_version || dismissedUpdateVersion === update.latest_version) {
    banner.hidden = true;
    return;
  }
  banner.hidden = false;
  banner.appendChild(el('span', { class: 'update-banner-icon' }, icon('sparkles', 18)));
  banner.appendChild(el('div', { class: 'update-banner-text' },
    el('strong', {}, `${t('topbar.newUpdate')}: v${update.latest_version}`),
    el('span', {}, update.release_name || t('settings.updatesTitle')),
  ));
  banner.appendChild(button({ label: t('common.details'), iconName: 'chevronRight', variant: 'subtle', size: 'sm', onClick: () => openUpdateModal() }));
  banner.appendChild(button({
    iconName: 'x', iconOnly: true, variant: 'ghost', size: 'sm', title: t('common.close'), ariaLabel: t('common.close'),
    onClick: () => {
      dismissedUpdateVersion = update.latest_version;
      try { localStorage.setItem(UPDATE_DISMISS_KEY, dismissedUpdateVersion); } catch { /* ignore */ }
      renderUpdateBanner();
      lastShellKey = '';
      updateShell();
    },
  }));
}

// ------------------------------------------------------------------ shell

function buildStaticIcons() {
  const brand = document.getElementById('brand-mark');
  if (brand) {
    clearEl(brand);
    brand.appendChild(brandMark(32));
  }
  const pairs = [['menu-icon', 'menu', 20], ['refresh-icon', 'refresh', 18], ['notif-icon', 'bell', 19]];
  pairs.forEach(([id, name, size]) => {
    const holder = document.getElementById(id);
    if (holder) {
      clearEl(holder);
      holder.appendChild(icon(name, size));
    }
  });
}

function buildNav() {
  const nav = document.getElementById('main-nav');
  if (!nav) return;
  clearEl(nav);
  const projectsCount = state.dashboard && Array.isArray(state.dashboard.projects) ? state.dashboard.projects.length : 0;
  const tasks = state.dashboard && Array.isArray(state.dashboard.tasks) ? state.dashboard.tasks : [];
  const runningCount = tasks.filter((task) => task.category === 'running').length;
  NAV_ITEMS.forEach((item) => {
    const active = state.route === item.route;
    const btn = el('button', {
      class: `nav-item${active ? ' is-active' : ''}`, type: 'button',
      'aria-current': active ? 'page' : undefined,
      onclick: () => ctx.navigate(item.route),
    },
      icon(item.icon, 19),
      el('span', { class: 'nav-label' }, t(item.label)),
    );
    if (item.route === 'projects' && projectsCount > 0) btn.appendChild(el('span', { class: 'nav-count' }, String(projectsCount)));
    if (item.route === 'tasks' && runningCount > 0) btn.appendChild(el('span', { class: 'nav-count nav-count-live' }, String(runningCount)));
    nav.appendChild(btn);
  });
}

function updateSidebarStatus() {
  const dot = document.getElementById('status-dot');
  const label = document.getElementById('status-label');
  const version = document.getElementById('status-version');
  const card = document.getElementById('sidebar-status');
  const connected = Boolean(state.dashboard && state.dashboard.connected);
  const loading = state.dashboard === null;
  if (dot) dot.className = `status-dot ${loading ? 'is-loading' : connected ? 'is-online' : 'is-offline'}`;
  if (label) label.textContent = loading ? t('sidebar.connecting') : connected ? t('sidebar.connected') : t('sidebar.offline');
  if (version) {
    const clientVersion = connected && state.dashboard.client ? state.dashboard.client.version : null;
    version.textContent = clientVersion ? `${t('sidebar.clientVersion', { version: clientVersion })} · v${state.appVersion}` : t('sidebar.appVersion', { version: state.appVersion });
  }
  if (card) {
    card.title = connected ? t('sidebar.connectedHint') : t('sidebar.offlineHint');
    card.dataset.online = connected ? '1' : '0';
  }
}

function updateSidebarUpdate() {
  const holder = document.getElementById('sidebar-update');
  if (!holder) return;
  clearEl(holder);
  const update = state.updates;
  if (update && update.update_available) {
    holder.appendChild(el('button', {
      class: 'sidebar-update', type: 'button',
      onclick: () => openUpdateModal(),
    }, icon('sparkles', 15), el('span', {}, t('sidebar.updateAvailable', { version: update.latest_version }))));
  } else {
    holder.appendChild(el('div', { class: 'sidebar-version' }, `BOINC Umbrel · v${state.appVersion}`));
  }
}

function updateShell(force = false) {
  const connected = Boolean(state.dashboard && state.dashboard.connected);
  const clientVersion = connected && state.dashboard.client ? state.dashboard.client.version : '';
  const projectsCount = state.dashboard && Array.isArray(state.dashboard.projects) ? state.dashboard.projects.length : 0;
  const tasks = state.dashboard && Array.isArray(state.dashboard.tasks) ? state.dashboard.tasks : [];
  const runningCount = tasks.filter((task) => task.category === 'running').length;
  const update = state.updates;
  const key = JSON.stringify([
    state.ui.language, state.ui.theme, state.route, connected, clientVersion, state.appVersion,
    projectsCount, runningCount, update ? update.update_available : null, update ? update.latest_version : null,
    dismissedUpdateVersion,
  ]);
  if (!force && key === lastShellKey) {
    updateSidebarStatus();
    renderUpdateBanner();
    updateNotifBadge();
    return;
  }
  lastShellKey = key;
  document.title = `BOINC Umbrel · ${t(`nav.${state.route}`)}`;
  buildNav();
  updateSidebarStatus();
  updateSidebarUpdate();
  renderUpdateBanner();
  const view = VIEWS[state.route] || VIEWS.dashboard;
  const title = document.getElementById('page-title');
  const subtitle = document.getElementById('page-subtitle');
  if (title) title.textContent = t(view.title);
  if (subtitle) subtitle.textContent = t(view.subtitle);
  const themeIcon = document.getElementById('theme-icon');
  if (themeIcon) {
    clearEl(themeIcon);
    themeIcon.appendChild(icon(state.ui.theme === 'dark' ? 'sun' : 'moon', 19));
  }
  updateNotifBadge();
}

// ------------------------------------------------------------------ routing

function routeFromHash() {
  const raw = (window.location.hash || '').replace(/^#\/?/, '').split('?')[0].trim().toLowerCase();
  return ROUTES.includes(raw) ? raw : 'dashboard';
}

function isEditing() {
  const active = document.activeElement;
  if (!active) return false;
  const tag = active.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || active.isContentEditable) {
    if (active.type === 'checkbox' || active.type === 'radio' || active.type === 'range' || active.type === 'button') return false;
    return true;
  }
  return false;
}

const ctx = {
  state,
  navigate(route) {
    const target = ROUTES.includes(route) ? route : 'dashboard';
    if (target === state.route) {
      renderRoute({ scroll: false });
    } else {
      window.location.hash = `#/${target}`;
    }
  },
  rerender() {
    renderView({ scroll: false });
    updateShell(true);
  },
  async reloadData({ rerender = true, silent = false } = {}) {
    await reloadDashboard();
    await loadServerSettings({ applyUi: false });
    loadNotifications();
    if (rerender) {
      renderView({ scroll: false });
      updateShell(true);
    } else {
      updateShell();
    }
    return state.dashboard;
  },
  openWizard(options = {}) {
    return openWizard(ctx, options);
  },
  applyUiPatch,
  adoptSettings(settings) {
    adoptServerSettings(settings, { applyUi: true });
    applyI18n(document);
    updateShell(true);
  },
  dismissOnboarding,
  refreshUpdates: (force = false) => loadUpdates(force),
  canAutoRefresh() {
    return !hasActiveModal() && !document.hidden && !isEditing();
  },
};

function renderView({ scroll = false, closeMenu = true } = {}) {
  if (currentHandle && typeof currentHandle.destroy === 'function') {
    try { currentHandle.destroy(); } catch { /* ignore */ }
  }
  currentHandle = null;
  if (closeMenu) closeSidebar();
  const viewRoot = document.getElementById('view-root');
  const loading = document.getElementById('view-loading');
  if (loading) loading.hidden = true;
  if (!viewRoot) return;
  viewRoot.classList.remove('view-enter');
  try {
    const view = VIEWS[state.route] || VIEWS.dashboard;
    currentHandle = view.render(viewRoot, ctx) || {};
  } catch (error) {
    console.error('View render failed', error);
    clearEl(viewRoot);
    viewRoot.appendChild(el('div', { class: 'card' }, el('div', { class: 'notice notice-error' }, el('strong', {}, t('common.error')), el('p', {}, describeError(error)))));
  }
  void viewRoot.offsetWidth;
  viewRoot.classList.add('view-enter');
  if (scroll) {
    window.scrollTo({ top: 0, behavior: 'auto' });
  }
}

function renderRoute({ scroll = true } = {}) {
  updateShell(true);
  renderView({ scroll });
}

async function handleRoute() {
  const next = routeFromHash();
  if (next === state.route && currentHandle) return;
  state.route = next;
  closeNotifPanel();
  renderRoute({ scroll: true });
}

// ------------------------------------------------------------------ sidebar (mobile)

function openSidebar() {
  const sidebar = document.getElementById('sidebar');
  const backdrop = document.getElementById('sidebar-backdrop');
  const btn = document.getElementById('menu-btn');
  if (!sidebar) return;
  sidebar.classList.add('open');
  if (backdrop) {
    backdrop.hidden = false;
    requestAnimationFrame(() => backdrop.classList.add('show'));
  }
  if (btn) btn.setAttribute('aria-expanded', 'true');
}

function closeSidebar() {
  const sidebar = document.getElementById('sidebar');
  const backdrop = document.getElementById('sidebar-backdrop');
  const btn = document.getElementById('menu-btn');
  if (!sidebar) return;
  sidebar.classList.remove('open');
  if (btn) btn.setAttribute('aria-expanded', 'false');
  if (backdrop && !backdrop.hidden) {
    backdrop.classList.remove('show');
    setTimeout(() => { backdrop.hidden = true; }, 200);
  }
}

// ------------------------------------------------------------------ global events

function bindEvents() {
  const menuBtn = document.getElementById('menu-btn');
  if (menuBtn) {
    menuBtn.setAttribute('aria-expanded', 'false');
    menuBtn.addEventListener('click', () => {
      const sidebar = document.getElementById('sidebar');
      if (sidebar && sidebar.classList.contains('open')) closeSidebar();
      else openSidebar();
    });
  }
  const backdrop = document.getElementById('sidebar-backdrop');
  if (backdrop) backdrop.addEventListener('click', closeSidebar);

  const statusCard = document.getElementById('sidebar-status');
  if (statusCard) statusCard.addEventListener('click', () => { closeSidebar(); ctx.navigate('dashboard'); });

  const refreshBtn = document.getElementById('refresh-btn');
  if (refreshBtn) {
    refreshBtn.addEventListener('click', async () => {
      refreshBtn.classList.add('is-spinning');
      try {
        if (currentHandle && typeof currentHandle.refresh === 'function') {
          await currentHandle.refresh();
        } else {
          await ctx.reloadData({ rerender: true });
        }
      } finally {
        setTimeout(() => refreshBtn.classList.remove('is-spinning'), 450);
      }
    });
  }

  const themeBtn = document.getElementById('theme-btn');
  if (themeBtn) {
    themeBtn.addEventListener('click', async () => {
      const next = state.ui.theme === 'dark' ? 'light' : 'dark';
      await applyUiPatch({ theme: next });
      if (state.route === 'settings') ctx.rerender();
    });
  }

  const notifBtn = document.getElementById('notif-btn');
  if (notifBtn) {
    notifBtn.addEventListener('click', (event) => {
      event.stopPropagation();
      if (notifOpen) closeNotifPanel();
      else openNotifPanel();
    });
  }
  const notifPanel = document.getElementById('notif-panel');
  if (notifPanel) {
    notifPanel.addEventListener('click', (event) => event.stopPropagation());
  }
  document.addEventListener('click', () => {
    if (notifOpen) closeNotifPanel();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') {
      if (notifOpen) closeNotifPanel();
      else if (document.getElementById('sidebar')?.classList.contains('open')) closeSidebar();
    }
  });
  window.addEventListener('hashchange', handleRoute);
}

// ------------------------------------------------------------------ onboarding & polling

function maybeShowOnboarding() {
  if (!state.dashboard || !state.dashboard.connected) return;
  const projects = state.dashboard.projects || [];
  if (projects.length > 0 || state.ui.onboarding_dismissed) return;
  if (hasActiveModal()) return;
  setTimeout(() => {
    if (hasActiveModal() || !state.dashboard || !state.dashboard.connected) return;
    if ((state.dashboard.projects || []).length > 0 || state.ui.onboarding_dismissed) return;
    openWizard(ctx, { onboarding: true });
  }, 400);
}

function startPolling() {
  pollTimers.forEach((id) => clearInterval(id));
  pollTimers = [];
  pollTimers.push(setInterval(async () => {
    if (document.hidden) return;
    await reloadDashboard();
    updateShell();
    if (['dashboard', 'projects', 'tasks'].includes(state.route) && ctx.canAutoRefresh()) {
      renderView({ scroll: false, closeMenu: false });
    }
  }, POLL_DASHBOARD_MS));
  pollTimers.push(setInterval(() => {
    if (!document.hidden) loadNotifications();
  }, POLL_NOTIFICATIONS_MS));
}

async function boot() {
  loadCachedUi();
  setLanguage(state.ui.language);
  applyTheme(state.ui.theme);
  buildStaticIcons();
  applyI18n(document);
  bindEvents();
  updateShell(true);

  if (!window.location.hash) {
    try { history.replaceState(null, '', '#/dashboard'); } catch { window.location.hash = '#/dashboard'; }
  }
  state.route = routeFromHash();

  await Promise.all([loadHealth(), reloadDashboard()]);
  if (state.dashboard && state.dashboard.connected) {
    await loadServerSettings({ applyUi: true });
    applyI18n(document);
  }
  updateShell(true);
  renderRoute({ scroll: false });
  loadNotifications();
  loadUpdates(false);
  startPolling();
  maybeShowOnboarding();
}

boot();
