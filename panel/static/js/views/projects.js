// Projects view: attach, suspend/resume, update, reset, priority and removal.

import { icon, projectAvatar } from '../icons.js';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { el, clearEl, button, badge, emptyState, errorBox, confirmDialog, toast, spinner } from '../ui.js';
import {
  fmtCredits, fmtCreditsExact, fmtPct, fmtAgo, fmtNumber, hostOf, describeError, safeHttpUrl, clamp,
} from '../format.js';

function statusBadges(project) {
  const flags = project.flags || {};
  const out = [];
  if (flags.suspended_via_gui) out.push(badge(t('projects.suspendedBadge'), 'warn', 'pause'));
  if (flags.dont_request_more_work) out.push(badge(t('projects.noWorkBadge'), 'neutral', 'pause'));
  if (flags.detach_when_done) out.push(badge(t('projects.detachWhenDoneBadge'), 'warn'));
  if (flags.scheduler_rpc_in_progress) out.push(badge(t('projects.updatingBadge'), 'info', 'refresh'));
  if (flags.ended) out.push(badge(t('projects.endedBadge'), 'neutral'));
  if (flags.attached_via_acct_mgr) out.push(badge(t('projects.attachedViaManager'), 'info'));
  return out;
}

function projectCard(project, ctx, totalShare) {
  const flags = project.flags || {};
  const suspended = Boolean(flags.suspended_via_gui);
  const noWork = Boolean(flags.dont_request_more_work);
  const share = Number(project.resource_share) || 0;
  const sharePct = Number(project.resource_share_pct) || (totalShare > 0 ? (share / totalShare) * 100 : 0);
  const siteUrl = safeHttpUrl(project.master_url);

  const card = el('article', { class: 'project-card card' });

  const setBusy = (busy) => {
    card.classList.toggle('is-busy', busy);
    card.querySelectorAll('button, input').forEach((node) => {
      if (busy) {
        node.dataset.wasDisabled = node.disabled ? '1' : '0';
        node.disabled = true;
      } else if (node.dataset.wasDisabled !== '1') {
        node.disabled = false;
      }
    });
  };

  const runAction = async (action, { doneMessage = t('projects.actionDone'), confirm = null, trigger = null } = {}) => {
    if (confirm) {
      const accepted = await confirmDialog(confirm);
      if (!accepted) return;
    }
    setBusy(true);
    if (trigger) {
      const label = trigger.querySelector('span');
      if (label) label.textContent = t('projects.working');
    }
    try {
      await api.projectAction(project.master_url, action);
      toast(doneMessage, 'success');
    } catch (error) {
      toast(describeError(error), 'error');
    }
    await ctx.reloadData();
  };

  // ---------------------------------------------------------------- header
  const badges = statusBadges(project);
  const titleRow = el('div', { class: 'project-title-row' },
    el('h3', {}, project.project_name),
    badges.length ? el('div', { class: 'badge-row' }, badges) : null,
  );
  const urlRow = siteUrl
    ? el('a', { class: 'project-url', href: siteUrl, target: '_blank', rel: 'noopener noreferrer' },
        icon('link', 13), hostOf(siteUrl), icon('external', 12))
    : el('span', { class: 'project-url' }, icon('link', 13), project.master_url);

  const header = el('div', { class: 'project-card-head' },
    projectAvatar(project.project_name, 48),
    el('div', { class: 'project-card-title' }, titleRow, urlRow),
    el('div', { class: 'project-credit-block' },
      el('strong', { title: fmtCreditsExact(project.user_total_credit) }, fmtCredits(project.user_total_credit)),
      el('small', {}, t('projects.creditsTotal')),
    ),
  );

  // ---------------------------------------------------------------- facts
  const facts = el('div', { class: 'project-facts' },
    el('div', { class: 'fact' },
      el('span', { class: 'fact-label' }, t('projects.userLabel')),
      el('strong', {}, project.user_name || '—'),
    ),
    el('div', { class: 'fact' },
      el('span', { class: 'fact-label' }, t('projects.teamLabel')),
      el('strong', {}, project.team_name || '—'),
    ),
    el('div', { class: 'fact' },
      el('span', { class: 'fact-label' }, t('projects.creditsUser')),
      el('strong', { title: fmtCreditsExact(project.user_total_credit) }, fmtCreditsExact(project.user_total_credit)),
    ),
    el('div', { class: 'fact' },
      el('span', { class: 'fact-label' }, t('projects.creditsHost')),
      el('strong', { title: fmtCreditsExact(project.host_total_credit) }, fmtCreditsExact(project.host_total_credit)),
    ),
    el('div', { class: 'fact' },
      el('span', { class: 'fact-label' }, t('projects.lastRpc')),
      el('strong', {}, project.last_rpc_time ? fmtAgo(project.last_rpc_time) : t('projects.neverContacted')),
    ),
  );

  // ---------------------------------------------------------------- resource share
  const shareInput = el('input', {
    class: 'input share-input', type: 'number', min: '1', max: '10000', step: '1',
    value: String(Math.round(share)), 'aria-label': t('projects.shareLabel'), inputmode: 'numeric',
  });
  const shareError = el('p', { class: 'field-error', hidden: '' });
  const saveShareBtn = button({ label: t('projects.saveShare'), iconName: 'check', variant: 'primary', size: 'sm', type: 'submit' });
  const cancelShareBtn = button({ label: t('projects.cancelShare'), variant: 'ghost', size: 'sm', onClick: () => closeEditor() });
  const editor = el('form', { class: 'share-editor', hidden: '' },
    el('label', { class: 'field-label' }, t('projects.shareLabel')),
    el('div', { class: 'share-editor-row' }, shareInput, saveShareBtn, cancelShareBtn),
    shareError,
    el('p', { class: 'field-hint' }, t('projects.shareHint')),
  );

  const editBtn = button({
    label: t('projects.editShare'), iconName: 'sliders', variant: 'ghost', size: 'sm',
    onClick: () => {
      editor.hidden = false;
      editBtn.hidden = true;
      shareError.hidden = true;
      shareInput.focus();
      shareInput.select();
    },
  });
  function closeEditor() {
    editor.hidden = true;
    editBtn.hidden = false;
    shareError.hidden = true;
    shareInput.value = String(Math.round(share));
  }
  editor.addEventListener('submit', async (event) => {
    event.preventDefault();
    const raw = shareInput.value.trim();
    const value = Number(raw);
    if (!/^\d+$/.test(raw) || !Number.isInteger(value) || value < 1 || value > 10000) {
      shareError.textContent = t('projects.shareValueInvalid');
      shareError.hidden = false;
      shareInput.focus();
      return;
    }
    if (value === Math.round(share)) {
      closeEditor();
      return;
    }
    const accepted = await confirmDialog({
      title: t('projects.shareRestartTitle'),
      text: t('projects.shareRestartText'),
      confirmLabel: t('projects.shareRestartConfirm'),
      danger: false,
      iconName: 'refresh',
    });
    if (!accepted) return;
    setBusy(true);
    saveShareBtn.disabled = true;
    const savedLabel = saveShareBtn.querySelector('span');
    if (savedLabel) savedLabel.textContent = t('projects.working');
    const status = el('span', { class: 'inline-working' }, spinner(14), t('projects.working'));
    editor.appendChild(status);
    try {
      await api.setShare(project.master_url, value);
      toast(t('projects.shareSaved'), 'success');
    } catch (error) {
      toast(describeError(error), 'error');
    }
    await ctx.reloadData();
  });

  const shareBlock = el('div', { class: 'project-share' },
    el('div', { class: 'share-top' },
      el('div', { class: 'share-title' },
        el('span', { class: 'fact-label' }, t('projects.resourceShare')),
        el('div', { class: 'share-value-row' },
          el('strong', {}, fmtNumber(share, { maximumFractionDigits: 0 })),
          badge(t('projects.shareOfTotal', { pct: fmtNumber(sharePct, { maximumFractionDigits: 1 }) }), 'violet'),
        ),
      ),
      editBtn,
    ),
    el('div', { class: 'progress progress-share' }, el('span', { style: { width: `${clamp(sharePct, 0, 100)}%` } })),
    editor,
  );

  // ---------------------------------------------------------------- actions
  const actions = el('div', { class: 'project-actions' });
  const suspendBtn = suspended
    ? button({ label: t('projects.resume'), iconName: 'play', variant: 'subtle', size: 'sm', onClick: () => runAction('resume') })
    : button({ label: t('projects.suspend'), iconName: 'pause', variant: 'subtle', size: 'sm', onClick: () => runAction('suspend') });
  const updateBtn = button({ label: t('projects.update'), iconName: 'refresh', variant: 'subtle', size: 'sm', onClick: () => runAction('update') });
  const workBtn = noWork
    ? button({ label: t('projects.allowmorework'), iconName: 'plus', variant: 'subtle', size: 'sm', onClick: () => runAction('allowmorework') })
    : button({ label: t('projects.nomorework'), iconName: 'pause', variant: 'subtle', size: 'sm', onClick: () => runAction('nomorework') });
  const resetBtn = button({
    label: t('projects.reset'), iconName: 'rotate', variant: 'ghost', size: 'sm',
    onClick: () => runAction('reset', {
      doneMessage: t('projects.resetDone'),
      confirm: {
        title: t('projects.resetConfirmTitle'),
        text: t('projects.resetConfirmText', { project: project.project_name }),
        confirmLabel: t('projects.resetConfirm'),
        danger: true,
        iconName: 'rotate',
      },
    }),
  });
  const detachBtn = button({
    label: t('projects.detach'), iconName: 'trash', variant: 'danger-ghost', size: 'sm',
    onClick: () => runAction('detach', {
      doneMessage: t('projects.detachDone'),
      confirm: {
        title: t('projects.detachConfirmTitle'),
        text: t('projects.detachConfirmText', { project: project.project_name }),
        confirmLabel: t('projects.detachConfirm'),
        danger: true,
        iconName: 'trash',
      },
    }),
  });
  actions.append(suspendBtn, updateBtn, workBtn, el('span', { class: 'actions-spacer' }), resetBtn, detachBtn);

  card.append(header, facts, shareBlock, actions);
  return card;
}

export function renderProjects(container, ctx) {
  clearEl(container);
  const data = ctx.state.dashboard;
  const root = el('div', { class: 'view view-projects' });

  if (!data || data.connected === false) {
    const err = data && data.error ? data.error : ctx.state.dashboardError;
    root.appendChild(errorBox({
      message: err ? describeError(err) : t('projects.loadingError'),
      onRetry: () => ctx.reloadData(),
    }));
    container.appendChild(root);
    return {};
  }

  const projects = data.projects || [];
  const totalShare = projects.reduce((sum, project) => sum + (Number(project.resource_share) || 0), 0);
  const totalCredits = data.totals ? data.totals.user_total_credit : projects.reduce((sum, p) => sum + (Number(p.user_total_credit) || 0), 0);

  root.appendChild(el('div', { class: 'view-toolbar' },
    el('div', { class: 'toolbar-info' },
      el('span', { class: 'count-pill' }, icon('globe', 15), `${fmtNumber(projects.length)} · ${t('nav.projects')}`),
      projects.length ? el('span', { class: 'toolbar-meta' }, `${t('projects.creditsTotal')}: ${fmtCredits(totalCredits)}`) : null,
    ),
    button({ label: t('projects.addProject'), iconName: 'plus', variant: 'primary', onClick: () => ctx.openWizard() }),
  ));

  if (projects.length === 0) {
    root.appendChild(el('div', { class: 'card' },
      emptyState({
        iconName: 'globe',
        title: t('projects.emptyTitle'),
        text: t('projects.emptyDesc'),
        action: button({ label: t('projects.configureFirst'), iconName: 'plus', variant: 'primary', onClick: () => ctx.openWizard() }),
      }),
    ));
  } else {
    const list = el('div', { class: 'project-grid' });
    projects.forEach((project) => list.appendChild(projectCard(project, ctx, totalShare)));
    root.appendChild(list);
  }

  container.appendChild(root);
  return {};
}
