// Settings view: appearance, notifications, updates, import/export and about.

import { icon } from '../icons.js';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { el, clearEl, button, badge, noticeBox, toast, toggleRow, confirmDialog, spinner } from '../ui.js';
import {
  fmtAgo, fmtDate, describeError, eventTitle, eventBody, eventIcon, eventVariant, safeHttpUrl,
} from '../format.js';
import {
  notificationSupported, notificationPermission, requestNotificationPermission, showBrowserNotification,
} from '../browser-notify.js';

const REPO_URL = 'https://github.com/danyx67800/boinc-umbrel';

export function renderChangelog(text) {
  const box = el('div', { class: 'changelog' });
  const lines = String(text || '').replace(/\r/g, '').split('\n');
  let list = null;
  for (const raw of lines) {
    const line = raw.trim();
    if (!line) {
      list = null;
      continue;
    }
    const heading = line.match(/^#{1,4}\s+(.*)$/);
    const bullet = line.match(/^[-*]\s+(.*)$/);
    if (heading) {
      list = null;
      box.appendChild(el('h4', {}, heading[1]));
    } else if (bullet) {
      if (!list) {
        list = el('ul', {});
        box.appendChild(list);
      }
      list.appendChild(el('li', {}, bullet[1]));
    } else {
      list = null;
      box.appendChild(el('p', {}, line));
    }
  }
  return box;
}

function settingRow(label, value, mono = false) {
  return el('div', { class: 'about-row' }, el('span', {}, label), el('strong', { class: mono ? 'mono' : '' }, value));
}

export function renderSettings(container, ctx) {
  clearEl(container);
  const root = el('div', { class: 'view view-settings' });
  container.appendChild(root);
  const ui = ctx.state.ui;
  const prefs = ctx.state.notificationPrefs || { task_completed: true, task_error: true, project_stuck: true };
  const online = Boolean(ctx.state.dashboard && ctx.state.dashboard.connected);

  // ---------------------------------------------------------------- appearance
  const applyAppearance = async (patch) => {
    await ctx.applyUiPatch(patch);
    ctx.rerender();
  };
  const themePreview = (mode) => el('div', { class: `theme-preview theme-preview-${mode}`, 'aria-hidden': 'true' },
    el('span', { class: 'tp-side' }),
    el('span', { class: 'tp-main' }, el('i', {}), el('i', {}), el('i', {})),
  );
  const themeCard = (mode, iconName, title, desc) => {
    const active = ui.theme === mode;
    const btn = el('button', {
      class: `theme-option${active ? ' is-active' : ''}`, type: 'button', 'aria-pressed': active ? 'true' : 'false',
      onclick: () => {
        if (!active) applyAppearance({ theme: mode });
      },
    },
      themePreview(mode),
      el('span', { class: 'theme-option-text' },
        el('span', { class: 'theme-option-title' }, icon(iconName, 16), el('strong', {}, title)),
        el('small', {}, desc),
      ),
      el('span', { class: 'mode-check' }, icon('check', 14)),
    );
    return btn;
  };
  const langCard = (code, badgeText, label) => {
    const active = ui.language === code;
    return el('button', {
      class: `lang-option${active ? ' is-active' : ''}`, type: 'button', 'aria-pressed': active ? 'true' : 'false',
      onclick: () => {
        if (!active) applyAppearance({ language: code });
      },
    },
      el('span', { class: 'lang-badge' }, badgeText),
      el('strong', {}, label),
      el('span', { class: 'mode-check' }, icon('check', 14)),
    );
  };
  const appearanceCard = el('section', { class: 'card form-card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-head-text' }, el('h3', {}, icon('sun', 18), t('settings.appearanceTitle')), el('p', {}, t('settings.appearanceDesc'))),
    ),
    el('div', { class: 'form-stack' },
      el('div', { class: 'field' },
        el('span', { class: 'field-label' }, t('settings.themeLabel')),
        el('div', { class: 'theme-options' },
          themeCard('dark', 'moon', t('settings.dark'), t('settings.themeDarkDesc')),
          themeCard('light', 'sun', t('settings.light'), t('settings.themeLightDesc')),
        ),
      ),
      el('div', { class: 'field' },
        el('span', { class: 'field-label' }, t('settings.languageLabel')),
        el('p', { class: 'field-hint' }, t('settings.languageDesc')),
        el('div', { class: 'lang-options' },
          langCard('it', 'IT', t('settings.italian')),
          langCard('en', 'EN', t('settings.english')),
        ),
      ),
    ),
  );

  // ---------------------------------------------------------------- notifications
  const prefToggle = (key, label, desc) => toggleRow({
    label, description: desc, checked: prefs[key] !== false,
    onChange: async (checked) => {
      try {
        const result = await api.patchNotifications({ [key]: checked });
        ctx.state.notificationPrefs = { ...ctx.state.notificationPrefs, ...result.notification_prefs };
        if (ctx.state.serverSettings) {
          ctx.state.serverSettings.notification_prefs = { ...ctx.state.notificationPrefs };
        }
        toast(t('settings.prefsSaved'), 'success');
      } catch (error) {
        toast(describeError(error), 'error');
        ctx.rerender();
      }
    },
  });
  const permission = notificationPermission();
  const browserControls = el('div', { class: 'browser-notify' });
  if (!notificationSupported()) {
    browserControls.appendChild(noticeBox({ variant: 'warning', iconName: 'alertTriangle', text: t('settings.browserUnsupported') }));
  } else if (permission === 'denied') {
    browserControls.appendChild(noticeBox({ variant: 'warning', iconName: 'alertTriangle', text: t('settings.browserDenied') }));
  } else if (permission === 'granted') {
    browserControls.append(
      el('div', { class: 'browser-status' }, badge(t('settings.browserGranted'), 'good', 'checkCircle')),
      button({
        label: t('settings.browserTest'), iconName: 'bell', variant: 'subtle', size: 'sm',
        onClick: () => {
          const ok = showBrowserNotification(t('settings.testTitle'), t('settings.testBody'), { tag: 'boinc-test' });
          toast(ok ? t('settings.testSent') : t('settings.browserNotEnabled'), ok ? 'success' : 'warning');
        },
      }),
    );
  } else {
    browserControls.appendChild(button({
      label: t('settings.browserEnable'), iconName: 'bell', variant: 'subtle', size: 'sm',
      onClick: async () => {
        const result = await requestNotificationPermission();
        if (result === 'granted') toast(t('settings.browserGranted'), 'success');
        ctx.rerender();
      },
    }));
  }
  const events = ctx.state.notifications || [];
  const eventsList = el('div', { class: 'settings-events' });
  if (events.length === 0) {
    eventsList.appendChild(el('p', { class: 'field-hint' }, t('settings.eventsEmpty')));
  } else {
    events.slice(0, 5).forEach((event) => {
      eventsList.appendChild(el('div', { class: `notif-item notif-${eventVariant(event.type)}` },
        el('span', { class: 'notif-icon' }, icon(eventIcon(event.type), 16)),
        el('div', { class: 'notif-text' },
          el('strong', {}, eventTitle(event)),
          el('small', {}, eventBody(event)),
        ),
        el('span', { class: 'notif-time' }, fmtAgo(event.ts)),
      ));
    });
  }
  const notificationsCard = el('section', { class: 'card form-card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-head-text' }, el('h3', {}, icon('bell', 18), t('settings.notificationsTitle')), el('p', {}, t('settings.notificationsDesc'))),
    ),
    el('div', { class: 'form-stack' },
      prefToggle('task_completed', t('settings.notifCompleted'), t('settings.notifCompletedDesc')),
      prefToggle('task_error', t('settings.notifError'), t('settings.notifErrorDesc')),
      prefToggle('project_stuck', t('settings.notifStuck'), t('settings.notifStuckDesc')),
    ),
    el('div', { class: 'sub-card' },
      el('div', { class: 'sub-card-head' }, el('h4', {}, icon('bell', 16), t('settings.browserTitle'))),
      el('p', { class: 'field-hint' }, t('settings.browserDesc')),
      browserControls,
    ),
    el('div', { class: 'sub-card' },
      el('div', { class: 'sub-card-head' }, el('h4', {}, icon('history', 16), t('settings.eventsTitle'))),
      eventsList,
    ),
  );

  // ---------------------------------------------------------------- updates
  const updates = ctx.state.updates;
  const appVersion = ctx.state.appVersion || (updates && updates.current_version) || '0.1.0';
  const latestVersion = updates && updates.latest_version ? updates.latest_version : '—';
  const updatesBody = el('div', { class: 'form-stack' });
  let statusBadge;
  if (!updates) {
    statusBadge = badge(t('common.loading'), 'neutral', 'clock');
  } else if (updates.update_available) {
    statusBadge = badge(t('settings.updateAvailableBadge'), 'violet', 'sparkles');
  } else if (updates.no_releases) {
    statusBadge = badge(t('settings.noReleaseInfo'), 'neutral');
  } else if (updates.error) {
    statusBadge = badge(t('settings.updateCheckFailed'), 'warn', 'alertTriangle');
  } else {
    statusBadge = badge(t('settings.upToDate'), 'good', 'checkCircle');
  }
  updatesBody.appendChild(el('div', { class: 'update-grid' },
    el('div', { class: 'update-cell' }, el('span', { class: 'fact-label' }, t('settings.currentVersion')), el('strong', {}, `v${appVersion}`)),
    el('div', { class: 'update-cell' }, el('span', { class: 'fact-label' }, t('settings.latestVersion')), el('strong', {}, updates && updates.latest_version ? `v${latestVersion}` : latestVersion)),
    el('div', { class: 'update-cell update-status-cell' }, statusBadge),
  ));
  if (updates && updates.update_available) {
    if (updates.published_at) {
      updatesBody.appendChild(el('p', { class: 'field-hint' }, t('settings.publishedAt', { date: fmtDate(Date.parse(updates.published_at) / 1000) })));
    }
    const changelogHasHeading = Boolean(updates.changelog && /^#{1,4}\s+/m.test(updates.changelog));
    updatesBody.appendChild(el('div', { class: 'changelog-card' },
      ...(changelogHasHeading ? [] : [el('h4', {}, t('settings.changelogTitle'))]),
      updates.changelog ? renderChangelog(updates.changelog) : el('p', { class: 'field-hint' }, t('settings.noChangelog')),
    ));
  }
  if (updates && updates.error) {
    updatesBody.appendChild(noticeBox({ variant: 'warning', iconName: 'alertTriangle', text: t('errors.update_check_failed') }));
  }
  updatesBody.appendChild(noticeBox({ variant: 'info', iconName: 'info', text: t('settings.appStoreHint') }));
  const releaseUrl = updates && safeHttpUrl(updates.release_url);
  const updateActions = el('div', { class: 'update-actions' });
  const checkBtn = button({
    label: t('settings.checkUpdates'), iconName: 'refresh', variant: 'subtle',
    onClick: async () => {
      clearEl(updateActions);
      updateActions.appendChild(button({ label: t('settings.checking'), iconName: 'refresh', variant: 'subtle', disabled: true }));
      try {
        await ctx.refreshUpdates(true);
      } catch (error) {
        toast(describeError(error), 'error');
      }
      ctx.rerender();
    },
  });
  updateActions.appendChild(checkBtn);
  if (releaseUrl) {
    updateActions.appendChild(el('a', { class: 'btn ghost', href: releaseUrl, target: '_blank', rel: 'noopener noreferrer' },
      icon('external', 16), el('span', {}, t('settings.releaseLink'))));
  }
  updatesBody.appendChild(updateActions);
  updatesBody.appendChild(el('p', { class: 'field-hint' }, t('settings.updateHint')));
  const updatesCard = el('section', { class: 'card form-card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-head-text' }, el('h3', {}, icon('download', 18), t('settings.updatesTitle')), el('p', {}, t('settings.updatesDesc'))),
    ),
    updatesBody,
  );

  // ---------------------------------------------------------------- export / import
  let selectedConfig = null;
  let selectedName = '';
  const fileInput = el('input', { type: 'file', accept: '.json,application/json', class: 'visually-hidden', 'aria-hidden': 'true', tabindex: '-1' });
  const fileLabel = el('span', { class: 'file-name' }, t('settings.importNoFile'));
  const importError = el('div', { class: 'form-errors', hidden: '' });
  const importBtn = button({ label: t('settings.importButton'), iconName: 'upload', variant: 'primary', disabled: true });
  const chooseBtn = button({ label: t('settings.importChooseFile'), iconName: 'upload', variant: 'subtle', onClick: () => fileInput.click() });
  fileInput.addEventListener('change', async () => {
    importError.hidden = true;
    clearEl(importError);
    selectedConfig = null;
    selectedName = '';
    fileLabel.textContent = t('settings.importNoFile');
    importBtn.disabled = true;
    const file = fileInput.files && fileInput.files[0];
    if (!file) return;
    if (file.size > 1_000_000) {
      importError.hidden = false;
      importError.appendChild(noticeBox({ variant: 'error', iconName: 'alertTriangle', text: t('errors.invalid_config') }));
      return;
    }
    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      if (!parsed || typeof parsed !== 'object' || parsed.schema !== 'boinc-umbrel-config' || parsed.version !== 1) {
        throw new Error('invalid_config');
      }
      selectedConfig = parsed;
      selectedName = file.name;
      fileLabel.textContent = t('settings.importFileSelected', { name: file.name });
      importBtn.disabled = false;
    } catch (error) {
      importError.hidden = false;
      importError.appendChild(noticeBox({
        variant: 'error', iconName: 'alertTriangle',
        text: error instanceof SyntaxError ? t('settings.importInvalidJson') : t('settings.importInvalid'),
      }));
    }
  });
  importBtn.addEventListener('click', async () => {
    if (!selectedConfig) return;
    const accepted = await confirmDialog({
      title: t('settings.importConfirmTitle'), text: t('settings.importConfirmText'),
      confirmLabel: t('settings.importConfirm'), danger: false, iconName: 'upload',
    });
    if (!accepted) return;
    importBtn.disabled = true;
    const label = importBtn.querySelector('span');
    if (label) label.textContent = t('settings.importing');
    try {
      const result = await api.importConfig(selectedConfig);
      ctx.adoptSettings(result.settings);
      toast(t('settings.importDone'), 'success');
      ctx.rerender();
    } catch (error) {
      importError.hidden = false;
      clearEl(importError);
      importError.appendChild(noticeBox({ variant: 'error', iconName: 'alertTriangle', title: t('settings.importInvalid'), text: describeError(error) }));
      if (label) label.textContent = t('settings.importButton');
      importBtn.disabled = false;
    }
  });
  const configCard = el('section', { class: 'card form-card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-head-text' }, el('h3', {}, icon('shield', 18), t('settings.configTitle')), el('p', {}, t('settings.configDesc'))),
    ),
    el('div', { class: 'config-grid' },
      el('div', { class: 'config-block' },
        el('h4', {}, icon('download', 16), t('settings.exportConfig')),
        el('p', { class: 'field-hint' }, t('settings.exportHint')),
        el('a', { class: 'btn primary', href: api.exportConfigUrl, download: 'boinc-umbrel-config.json' }, icon('download', 17), el('span', {}, t('settings.exportConfig'))),
      ),
      el('div', { class: 'config-block' },
        el('h4', {}, icon('upload', 16), t('settings.importConfig')),
        el('p', { class: 'field-hint' }, t('settings.importHint')),
        fileInput,
        el('div', { class: 'import-controls' }, chooseBtn, el('span', { class: 'file-name-wrap' }, fileLabel), importBtn),
      ),
    ),
    importError,
    noticeBox({ variant: 'info', iconName: 'shield', text: t('settings.configPrivacy') }),
  );

  // ---------------------------------------------------------------- about
  const clientVersion = ctx.state.dashboard && ctx.state.dashboard.client ? ctx.state.dashboard.client.version : null;
  const aboutCard = el('section', { class: 'card form-card' },
    el('div', { class: 'card-head' },
      el('div', { class: 'card-head-text' }, el('h3', {}, icon('info', 18), t('settings.aboutTitle')), el('p', {}, t('settings.aboutDesc'))),
    ),
    el('div', { class: 'about-list' },
      settingRow(t('settings.appVersion'), `v${appVersion}`, true),
      settingRow(t('settings.clientVersion'), clientVersion ? clientVersion : (online ? '—' : t('settings.notAvailableOffline')), true),
      el('div', { class: 'about-row' },
        el('span', {}, t('settings.repository')),
        el('a', { class: 'inline-link', href: REPO_URL, target: '_blank', rel: 'noopener noreferrer' }, 'danyx67800/boinc-umbrel', icon('external', 13)),
      ),
      settingRow(t('settings.licenseName'), 'MIT', true),
      settingRow(t('settings.statusLabel'), online ? t('common.online') : t('common.offline')),
    ),
    el('p', { class: 'field-hint' }, t('settings.umbrelNote')),
    el('div', { class: 'sub-card' },
      el('div', { class: 'sub-card-head' }, el('h4', {}, icon('rocket', 16), t('settings.repeatOnboardingTitle'))),
      el('p', { class: 'field-hint' }, t('settings.repeatOnboardingDesc')),
      button({ label: t('settings.repeatOnboardingBtn'), iconName: 'sparkles', variant: 'subtle', size: 'sm', onClick: () => ctx.openWizard() }),
    ),
  );

  root.append(appearanceCard, notificationsCard, updatesCard, configCard, aboutCard);
  return {};
}
