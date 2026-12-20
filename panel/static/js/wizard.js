// Guided setup wizard: choose a project, authenticate, attach.

import { icon, projectAvatar } from './icons.js';
import { api } from './api.js';
import { t } from './i18n.js';
import { el, clearEl, button, badge, errorBox, noticeBox, openModal, spinner } from './ui.js';
import { describeError, isValidEmail, safeHttpUrl, hostOf } from './format.js';

const CATEGORY_KEYS = {
  all: 'wizard.catAll',
  biology: 'wizard.catBiology',
  physics: 'wizard.catPhysics',
  math: 'wizard.catMath',
  earth: 'wizard.catEarth',
  multiple: 'wizard.catMultiple',
};

function categoryLabel(category) {
  return t(CATEGORY_KEYS[category] || 'wizard.catMultiple');
}

function stripHtml(text) {
  const raw = String(text || '');
  if (!raw) return '';
  try {
    return new DOMParser().parseFromString(raw, 'text/html').body.textContent.replace(/\s+\n/g, '\n').trim();
  } catch {
    return raw.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
  }
}

function stepBar(activeStep) {
  const steps = [
    { n: 1, key: 'project', label: t('wizard.stepProject') },
    { n: 2, key: 'account', label: t('wizard.stepAccount') },
    { n: 3, key: 'done', label: t('wizard.stepDone') },
  ];
  const bar = el('div', { class: 'wizard-steps' });
  steps.forEach((step, index) => {
    const done = step.n < activeStep;
    const active = step.n === activeStep;
    bar.appendChild(el('div', { class: `wizard-step${active ? ' is-active' : ''}${done ? ' is-done' : ''}` },
      el('span', { class: 'wizard-step-num' }, done ? icon('check', 14) : String(step.n)),
      el('span', { class: 'wizard-step-label' }, step.label),
    ));
    if (index < steps.length - 1) bar.appendChild(el('span', { class: `wizard-step-line${done ? ' is-done' : ''}` }));
  });
  return bar;
}

export function openWizard(ctx, { onboarding = false } = {}) {
  const st = {
    step: 'project', catalog: null, catalogSource: '', catalogLoading: false, catalogError: null,
    category: 'all', search: '', selected: null, method: null, config: null, configFor: null,
    configLoading: false, configError: null, busy: false, error: null, fieldErrors: {},
    form: { email: '', password: '', user_name: '', weak_key: '', consent: false },
    showTerms: false, attached: null, skipHandled: false, navigateOnClose: null,
  };

  const modal = openModal({
    title: onboarding ? t('wizard.onboardingTitle') : t('wizard.addTitle'),
    size: 'lg',
    className: 'wizard-modal',
    dismissible: true,
    onClose: () => {
      if (st.attached) {
        ctx.reloadData().then(() => {
          if (st.navigateOnClose) ctx.navigate(st.navigateOnClose);
        });
      } else if (onboarding) {
        dismissOnboarding();
      }
    },
  });

  function dismissOnboarding() {
    if (st.skipHandled) return;
    st.skipHandled = true;
    ctx.dismissOnboarding();
  }

  function scrollTop() {
    requestAnimationFrame(() => {
      if (modal.body) modal.body.scrollTop = 0;
    });
  }

  function focusInvalid() {
    requestAnimationFrame(() => {
      const node = modal.body.querySelector('.is-invalid');
      if (node && typeof node.focus === 'function') node.focus();
    });
  }

  async function loadCatalog() {
    st.catalogLoading = true;
    st.catalogError = null;
    render();
    try {
      const data = await api.catalog();
      st.catalog = data.projects || [];
      st.catalogSource = data.source || '';
    } catch (error) {
      st.catalogError = error;
    } finally {
      st.catalogLoading = false;
      if (!modal.closed) render();
    }
  }

  async function fetchConfig() {
    if (!st.selected) return;
    st.configLoading = true;
    st.configError = null;
    render();
    try {
      const config = await api.projectConfig(st.selected.url);
      st.config = config;
      st.configFor = st.selected.url;
    } catch (error) {
      st.configError = error;
    } finally {
      st.configLoading = false;
      if (!modal.closed) render();
    }
  }

  function selectProject(project) {
    st.selected = project;
    st.step = 'account';
    st.method = null;
    st.config = null;
    st.configFor = null;
    st.configError = null;
    st.fieldErrors = {};
    st.error = null;
    st.showTerms = false;
    st.form = { email: '', password: '', user_name: '', weak_key: '', consent: false };
    render();
    scrollTop();
  }

  function selectMethod(method) {
    st.method = method;
    st.fieldErrors = {};
    st.error = null;
    st.showTerms = false;
    if (method === 'register' && (st.configFor !== st.selected.url || st.configError)) {
      fetchConfig();
    } else {
      render();
    }
  }

  function backToProjects() {
    st.step = 'project';
    st.error = null;
    st.fieldErrors = {};
    render();
    scrollTop();
  }

  function validate() {
    const errors = {};
    const email = st.form.email.trim();
    if (st.method === 'login' || st.method === 'register') {
      if (!email) errors.email = t('wizard.emailRequired');
      else if (!isValidEmail(email)) errors.email = t('wizard.emailInvalid');
    }
    if (st.method === 'login') {
      if (!st.form.password) errors.password = t('wizard.passwordRequired');
    }
    if (st.method === 'register') {
      const minLength = Math.max(1, Number(st.config && st.config.min_passwd_length) || 6);
      if (!st.form.password) errors.password = t('wizard.passwordRequired');
      else if (st.form.password.length < minLength) errors.password = t('wizard.passwordTooShort', { n: minLength });
      if (st.config && st.config.uses_username && !st.form.user_name.trim()) errors.user_name = t('wizard.userNameRequired');
      if (!st.form.consent) errors.consent = t('wizard.consentRequired');
    }
    if (st.method === 'weak_key') {
      const key = st.form.weak_key.trim();
      if (!key) errors.weak_key = t('wizard.weakKeyRequired');
      else if (!/^[A-Za-z0-9_-]{8,128}$/.test(key)) errors.weak_key = t('wizard.weakKeyInvalid');
    }
    return errors;
  }

  async function submit() {
    if (st.busy || !st.selected || !st.method) return;
    const errors = validate();
    st.fieldErrors = errors;
    if (Object.keys(errors).length) {
      st.error = null;
      render();
      focusInvalid();
      return;
    }
    const payload = {
      mode: st.method,
      project_url: st.selected.url,
      project_name: st.selected.name,
    };
    if (st.method === 'login') {
      payload.email = st.form.email.trim().toLowerCase();
      payload.password = st.form.password;
    } else if (st.method === 'register') {
      payload.email = st.form.email.trim().toLowerCase();
      payload.password = st.form.password;
      payload.user_name = st.form.user_name.trim();
      payload.consented_to_terms = Boolean(st.form.consent);
    } else {
      payload.weak_key = st.form.weak_key.trim();
    }
    st.busy = true;
    st.error = null;
    render();
    try {
      const result = await api.attach(payload);
      st.attached = {
        mode: st.method,
        project: st.selected,
        verified: Boolean(result.verified),
        name: result.project_name || st.selected.name,
      };
      st.busy = false;
      st.step = 'done';
      if (!modal.closed) render();
      scrollTop();
      ctx.reloadData({ rerender: false, silent: true }).catch(() => {});
    } catch (error) {
      st.busy = false;
      const fieldErrors = {};
      if (error && error.fields) {
        if (error.fields.password) fieldErrors.password = t('wizard.passwordTooShort', { n: error.fields.password });
        if (error.fields.user_name) fieldErrors.user_name = t('wizard.userNameRequired');
      }
      st.fieldErrors = fieldErrors;
      st.error = describeError(error);
      if (!modal.closed) {
        render();
        focusInvalid();
      }
    }
  }

  // ---------------------------------------------------------------- step 1: project
  function buildProjectStep() {
    const wrap = el('div', { class: 'wizard-step-body' });
    if (onboarding) {
      wrap.appendChild(el('div', { class: 'wizard-welcome' },
        el('span', { class: 'onboarding-badge' }, icon('sparkles', 14), t('wizard.onboardingBadge')),
        el('h3', {}, t('wizard.onboardingWelcomeTitle')),
        el('p', {}, t('wizard.onboardingWelcomeDesc')),
      ));
    }
    if (st.catalogLoading && !st.catalog) {
      wrap.appendChild(el('div', { class: 'wizard-center' }, spinner(24), el('span', {}, t('wizard.catalogLoading'))));
      return { node: wrap, after: null };
    }
    if (st.catalogError && !st.catalog) {
      wrap.appendChild(errorBox({ message: t('wizard.catalogError'), onRetry: () => loadCatalog() }));
      return { node: wrap, after: null };
    }
    const projects = st.catalog || [];
    const categories = ['all', 'biology', 'physics', 'math', 'earth', 'multiple'];
    const searchInput = el('input', {
      class: 'input search-input', type: 'search', placeholder: t('wizard.searchPlaceholder'),
      value: st.search, 'aria-label': t('common.search'),
    });
    const chips = el('div', { class: 'chip-row wizard-chips' });
    const listEl = el('div', { class: 'wizard-project-list' });

    const drawList = () => {
      clearEl(listEl);
      const q = st.search.trim().toLowerCase();
      const filtered = projects.filter((project) => {
        const inCategory = st.category === 'all' || project.category === st.category;
        if (!inCategory) return false;
        if (!q) return true;
        return [project.name, project.description, project.summary, project.general_area, project.specific_area]
          .some((part) => String(part || '').toLowerCase().includes(q));
      });
      if (filtered.length === 0) {
        listEl.appendChild(el('div', { class: 'wizard-empty' },
          el('span', { class: 'empty-icon' }, icon('search', 22)),
          el('strong', {}, t('wizard.noResults')),
          el('p', {}, t('wizard.noResultsHint')),
        ));
        return;
      }
      filtered.forEach((project) => {
        const selected = st.selected && st.selected.url === project.url;
        const compatible = project.host_compatible !== false;
        const labels = (project.platform_labels || []).slice(0, 3);
        const opt = el('button', {
          class: `wizard-project${selected ? ' is-selected' : ''}`, type: 'button', 'aria-label': t('wizard.selectProjectAria', { name: project.name }),
          onclick: () => selectProject(project),
        },
          projectAvatar(project.name, 44),
          el('span', { class: 'wizard-project-main' },
            el('span', { class: 'wizard-project-title' },
              el('strong', {}, project.name),
              compatible
                ? badge(t('wizard.compatible'), 'good', 'checkCircle')
                : badge(t('wizard.incompatible'), 'warn', 'alertTriangle'),
            ),
            el('span', { class: 'wizard-project-sub' }, [project.general_area, project.specific_area].filter(Boolean).join(' · ')),
            el('span', { class: 'wizard-project-desc' }, project.description || project.summary || ''),
            el('span', { class: 'wizard-project-tags' },
              el('span', { class: 'tag tag-cat' }, categoryLabel(project.category)),
              labels.map((label) => el('span', { class: 'tag' }, label)),
              project.flags && project.flags.gpu ? el('span', { class: 'tag tag-gpu' }, icon('zap', 11), t('wizard.gpuBadge')) : null,
            ),
          ),
          el('span', { class: 'wizard-project-go' }, icon('chevronRight', 18)),
        );
        listEl.appendChild(opt);
      });
    };

    const drawChips = () => {
      clearEl(chips);
      categories.forEach((category) => {
        const chip = el('button', {
          class: `chip${st.category === category ? ' is-active' : ''}`, type: 'button',
        }, categoryLabel(category));
        chip.addEventListener('click', () => {
          st.category = category;
          drawChips();
          drawList();
        });
        chips.appendChild(chip);
      });
    };

    searchInput.addEventListener('input', () => {
      st.search = searchInput.value;
      drawList();
    });

    wrap.append(
      el('div', { class: 'wizard-search-row' }, el('span', { class: 'search-wrap' }, icon('search', 16), searchInput)),
      chips,
      listEl,
      el('p', { class: 'wizard-source' }, icon('info', 13),
        st.catalogSource === 'bundled' ? t('wizard.sourceBundled') : t('wizard.sourceClient')),
    );
    if (onboarding) {
      wrap.appendChild(el('div', { class: 'wizard-skip-row' },
        el('p', {}, t('wizard.onboardingFootnote')),
        button({
          label: t('wizard.skipOnboarding'), iconName: 'arrowRight', variant: 'ghost',
          onClick: () => {
            dismissOnboarding();
            modal.close();
          },
        }),
      ));
    }
    drawChips();
    drawList();
    return { node: wrap, after: null };
  }

  // ---------------------------------------------------------------- step 2: account
  function inputField({ key, type = 'text', label, placeholder = '', hint = '', error = '', autocomplete = 'off', min, maxLength }) {
    const input = el('input', {
      class: `input${error ? ' is-invalid' : ''}`, type, id: `wizard-${key}`, name: key, value: st.form[key],
      placeholder, autocomplete, 'aria-invalid': error ? 'true' : 'false', min: min !== undefined ? String(min) : undefined,
      maxlength: maxLength !== undefined ? String(maxLength) : undefined,
    });
    input.addEventListener('input', () => {
      st.form[key] = input.value;
      if (error) {
        input.classList.remove('is-invalid');
        input.setAttribute('aria-invalid', 'false');
        const errNode = input.closest('.field')?.querySelector('.field-error');
        if (errNode) errNode.hidden = true;
      }
    });
    return el('div', { class: 'field' },
      el('label', { class: 'field-label', for: `wizard-${key}` },
        label,
        key === 'user_name' && st.config && !st.config.uses_username ? el('span', { class: 'label-optional' }, `(${t('wizard.userNameOptional')})`) : null,
      ),
      input,
      hint ? el('p', { class: 'field-hint' }, hint) : null,
      el('p', { class: 'field-error', hidden: error ? undefined : '' }, error),
    );
  }

  function buildMethodForm() {
    const box = el('div', { class: 'wizard-form-area' });
    if (!st.method) return box;

    if (st.method === 'login') {
      box.appendChild(el('div', { class: 'wizard-fields' },
        inputField({ key: 'email', type: 'email', label: t('wizard.emailLabel'), placeholder: t('wizard.emailPlaceholder'), autocomplete: 'username', error: st.fieldErrors.email || '' }),
        inputField({ key: 'password', type: 'password', label: t('wizard.passwordLabel'), placeholder: t('wizard.passwordPlaceholder'), autocomplete: 'current-password', error: st.fieldErrors.password || '' }),
      ));
      box.appendChild(el('p', { class: 'wizard-note' }, icon('shield', 14), t('wizard.loginNote')));
      return box;
    }

    if (st.method === 'weak_key') {
      box.appendChild(el('div', { class: 'wizard-fields' },
        inputField({ key: 'weak_key', label: t('wizard.weakKeyLabel'), placeholder: t('wizard.weakKeyPlaceholder'), hint: t('wizard.weakKeyHint'), error: st.fieldErrors.weak_key || '', autocomplete: 'off', maxLength: 128 }),
      ));
      box.appendChild(el('p', { class: 'wizard-note' }, icon('key', 14), t('wizard.weakKeyNote')));
      return box;
    }

    // register
    if (st.configLoading) {
      box.appendChild(el('div', { class: 'wizard-center' }, spinner(22), el('span', {}, t('wizard.configLoading'))));
      return box;
    }
    if (st.configError) {
      box.appendChild(errorBox({ message: `${t('wizard.configError')}: ${describeError(st.configError)}`, onRetry: () => fetchConfig() }));
      return box;
    }
    const config = st.config;
    if (!config) return box;
    if (config.client_account_creation_disabled || config.account_creation_disabled) {
      box.appendChild(noticeBox({ variant: 'warning', iconName: 'alertTriangle', title: t('wizard.registerDisabled'), text: t('wizard.registerDisabledHint') }));
      return box;
    }
    const minLength = Math.max(1, Number(config.min_passwd_length) || 6);
    const fields = el('div', { class: 'wizard-fields' });
    if (config.terms_of_use || config.uses_username) {
      fields.appendChild(el('div', { class: 'wizard-project-rules' },
        config.uses_username ? el('p', { class: 'wizard-rule' }, icon('info', 14), t('wizard.usesUsernameHint')) : null,
        el('p', { class: 'wizard-rule' }, icon('key', 14), t('wizard.minPasswordHint', { n: minLength })),
      ));
    }
    fields.append(
      inputField({ key: 'email', type: 'email', label: t('wizard.emailLabel'), placeholder: t('wizard.emailPlaceholder'), autocomplete: 'email', error: st.fieldErrors.email || '' }),
      inputField({ key: 'password', type: 'password', label: t('wizard.passwordLabel'), placeholder: t('wizard.passwordPlaceholder'), hint: t('wizard.minPasswordHint', { n: minLength }), autocomplete: 'new-password', min: minLength, error: st.fieldErrors.password || '' }),
      inputField({ key: 'user_name', label: t('wizard.userNameLabel'), placeholder: t('wizard.userNamePlaceholder'), hint: config.uses_username ? t('wizard.usesUsernameHint') : '', autocomplete: 'nickname', error: st.fieldErrors.user_name || '', maxLength: 100 }),
    );
    box.appendChild(fields);

    const consentInput = el('input', { type: 'checkbox', class: 'checkbox-input', id: 'wizard-consent', checked: st.form.consent ? '' : undefined });
    consentInput.checked = Boolean(st.form.consent);
    consentInput.addEventListener('change', () => {
      st.form.consent = consentInput.checked;
      if (consentInput.checked) {
        const err = consentInput.closest('.consent-row')?.querySelector('.field-error');
        if (err) err.hidden = true;
      }
    });
    const consentErr = el('p', { class: 'field-error', hidden: st.fieldErrors.consent ? undefined : '' }, st.fieldErrors.consent || '');
    const termsText = config.terms_of_use ? stripHtml(config.terms_of_use) : '';
    const termsBox = el('div', { class: 'terms-box', hidden: st.showTerms ? undefined : '' }, termsText || t('wizard.consentBefore'));
    const termsToggle = config.terms_of_use
      ? button({
          label: st.showTerms ? t('wizard.hideTerms') : t('wizard.showTerms'), iconName: st.showTerms ? 'chevronDown' : 'book', variant: 'ghost', size: 'sm',
          className: 'terms-toggle',
          onClick: () => {
            st.showTerms = !st.showTerms;
            render();
            if (st.showTerms) {
              requestAnimationFrame(() => {
                const boxNode = modal.body.querySelector('.terms-box');
                if (boxNode) boxNode.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
              });
            }
          },
        })
      : null;
    box.appendChild(el('div', { class: `consent-block${st.fieldErrors.consent ? ' has-error' : ''}` },
      el('label', { class: 'consent-row', for: 'wizard-consent' }, consentInput, el('span', {}, t('wizard.consentLabel'))),
      termsToggle,
      termsBox,
      consentErr,
    ));
    box.appendChild(el('p', { class: 'wizard-note' }, icon('shield', 14), t('wizard.registerNote')));
    return box;
  }

  function buildAccountStep() {
    const wrap = el('div', { class: 'wizard-step-body' });
    const project = st.selected;
    wrap.appendChild(el('div', { class: 'wizard-selected-project' },
      projectAvatar(project.name, 44),
      el('div', { class: 'wizard-selected-main' },
        el('span', { class: 'wizard-selected-label' }, t('wizard.selectedLabel')),
        el('strong', {}, project.name),
        el('small', {}, [project.general_area, project.specific_area].filter(Boolean).join(' · ')),
      ),
    ));

    wrap.appendChild(el('div', { class: 'wizard-method-head' },
      el('h3', {}, t('wizard.methodTitle')),
      el('p', {}, t('wizard.methodSubtitle', { project: project.name })),
    ));
    const methods = [
      ['login', 'key', t('wizard.methodLogin'), t('wizard.methodLoginDesc')],
      ['register', 'userPlus', t('wizard.methodRegister'), t('wizard.methodRegisterDesc')],
      ['weak_key', 'link', t('wizard.methodWeak'), t('wizard.methodWeakDesc')],
    ];
    const methodGrid = el('div', { class: 'wizard-methods', role: 'radiogroup' });
    methods.forEach(([key, iconName, label, desc]) => {
      const active = st.method === key;
      const btn = el('button', {
        class: `method-option${active ? ' is-active' : ''}`, type: 'button', role: 'radio', 'aria-checked': active ? 'true' : 'false', disabled: st.busy,
        onclick: () => selectMethod(key),
      },
        el('span', { class: 'method-icon' }, icon(iconName, 20)),
        el('span', { class: 'method-text' }, el('strong', {}, label), el('small', {}, desc)),
        el('span', { class: 'mode-check' }, icon('check', 14)),
      );
      methodGrid.appendChild(btn);
    });
    wrap.appendChild(methodGrid);

    if (st.error) {
      wrap.appendChild(noticeBox({ variant: 'error', iconName: 'alertTriangle', title: t('common.error'), text: st.error }));
    }
    wrap.appendChild(buildMethodForm());

    const canSubmit = Boolean(st.method) && !st.busy && !(st.method === 'register' && (st.configLoading || st.configError || !st.config || st.config.client_account_creation_disabled || st.config.account_creation_disabled));
    const actions = el('div', { class: 'wizard-actions' });
    actions.appendChild(button({
      label: t('wizard.backToProject'), iconName: 'chevronLeft', variant: 'ghost',
      disabled: st.busy,
      onClick: () => backToProjects(),
    }));
    const submitHandler = (event) => {
      event.preventDefault();
      submit();
    };
    const submitBtn = button({
      label: st.busy ? t('wizard.attaching') : t('wizard.attachBtn'),
      iconName: st.busy ? undefined : 'link',
      variant: 'primary',
      type: 'button',
      disabled: !canSubmit,
      onClick: submitHandler,
    });
    if (st.busy) submitBtn.insertBefore(spinner(15), submitBtn.firstChild);
    actions.appendChild(submitBtn);
    wrap.appendChild(actions);
    if (st.busy) {
      wrap.appendChild(el('p', { class: 'wizard-busy-hint' }, spinner(14), t('wizard.attachingHint')));
    } else if (st.method) {
      wrap.appendChild(el('p', { class: 'wizard-privacy' }, icon('shield', 13), t('wizard.accountKeyPrivacy')));
    }
    return wrap;
  }

  // ---------------------------------------------------------------- step 3: done
  function buildDoneStep() {
    const wrap = el('div', { class: 'wizard-step-body wizard-done' });
    const attached = st.attached;
    wrap.appendChild(el('div', { class: 'success-orb' }, icon('checkCircle', 40)));
    wrap.appendChild(el('h3', {}, t('wizard.successTitle')));
    wrap.appendChild(el('div', { class: 'wizard-selected-project success-project' },
      projectAvatar(attached.name, 44),
      el('div', { class: 'wizard-selected-main' },
        el('strong', {}, attached.name),
        el('small', {}, hostOf(attached.project.url)),
      ),
    ));
    if (attached.verified) {
      wrap.appendChild(el('div', { class: 'success-badge' }, badge(t('wizard.successVerified'), 'good', 'checkCircle')));
    } else {
      wrap.appendChild(el('div', { class: 'success-badge' }, badge(t('wizard.successWeak'), 'warn', 'key')));
      wrap.appendChild(el('p', { class: 'wizard-note centered' }, icon('info', 14), t('wizard.successWeakHint')));
    }
    const actions = el('div', { class: 'wizard-actions wizard-actions-center' },
      button({
        label: t('wizard.addAnother'), iconName: 'plus', variant: 'subtle',
        onClick: () => {
          st.step = 'project';
          st.selected = null;
          st.method = null;
          st.config = null;
          st.configFor = null;
          st.fieldErrors = {};
          st.error = null;
          st.search = '';
          st.category = 'all';
          render();
          scrollTop();
        },
      }),
      button({
        label: t('wizard.goToDashboard'), iconName: 'arrowRight', variant: 'primary',
        onClick: () => {
          st.navigateOnClose = 'dashboard';
          modal.close();
        },
      }),
    );
    wrap.appendChild(actions);
    return wrap;
  }

  function render() {
    if (modal.closed) return;
    const stepNumber = st.step === 'project' ? 1 : st.step === 'account' ? 2 : 3;
    modal.setTitle(onboarding ? t('wizard.onboardingTitle') : t('wizard.addTitle'));
    modal.setContent(el('div', { class: 'wizard' },
      el('div', { class: 'wizard-stepbar-row' },
        stepBar(stepNumber),
        el('span', { class: 'wizard-step-count' }, t('wizard.stepLabel', { n: stepNumber })),
      ),
      st.step === 'project' ? buildProjectStep().node : st.step === 'account' ? buildAccountStep() : buildDoneStep(),
    ));
  }

  loadCatalog();
  return modal;
}
