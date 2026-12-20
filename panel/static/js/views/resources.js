// Resources view: global compute preferences, schedules, automation and GPU.

import { icon } from '../icons.js';
import { api } from '../api.js';
import { t } from '../i18n.js';
import { el, clearEl, button, badge, errorBox, noticeBox, toast, spinner, toggleRow } from '../ui.js';
import { fmtBytes, fmtHour, fmtNumber, describeError, clamp } from '../format.js';

const NUMERIC_FIELDS = [
  'cpu_usage_limit', 'max_cpu_cores', 'ram_max_pct', 'disk_max_used_pct', 'disk_max_used_gb', 'disk_min_free_gb',
  'idle_cpu_threshold_pct', 'idle_wait_seconds', 'temp_limit_c', 'max_upload_kbps', 'max_download_kbps',
  'daily_xfer_limit_mb', 'daily_xfer_period_days',
];

function parseNum(raw) {
  const text = String(raw ?? '').trim().replace(',', '.');
  if (text === '') return 0;
  const value = Number(text);
  return Number.isFinite(value) ? value : NaN;
}

function computeValues(settings) {
  const prefs = settings.prefs || {};
  const auto = settings.automation || {};
  const ncpus = Math.max(1, Number(settings.ncpus) || Number(prefs.ncpus) || 1);
  return {
    cpu_usage_limit: Number(prefs.cpu_usage_limit ?? 100),
    max_cpu_cores: clamp(Number(prefs.max_cpu_cores ?? ncpus), 1, ncpus),
    ram_max_pct: Number(prefs.ram_max_pct ?? 50),
    disk_max_used_pct: Number(prefs.disk_max_used_pct ?? 90),
    disk_max_used_gb: Number(prefs.disk_max_used_gb ?? 0),
    disk_min_free_gb: Number(prefs.disk_min_free_gb ?? 0.1),
    compute_mode: prefs.compute_mode === 'idle_only' ? 'idle_only' : 'always',
    schedule_enabled: Boolean(prefs.schedule_enabled),
    start_hour: Number(prefs.start_hour ?? 0),
    end_hour: Number(prefs.end_hour ?? 0),
    net_schedule_enabled: Boolean(prefs.net_schedule_enabled),
    net_start_hour: Number(prefs.net_start_hour ?? 0),
    net_end_hour: Number(prefs.net_end_hour ?? 0),
    max_upload_kbps: Number(prefs.max_upload_kbps ?? 0),
    max_download_kbps: Number(prefs.max_download_kbps ?? 0),
    daily_xfer_limit_mb: Number(prefs.daily_xfer_limit_mb ?? 0),
    daily_xfer_period_days: Number(prefs.daily_xfer_period_days ?? 0),
    gpu_enabled: Boolean(prefs.gpu_enabled),
    idle_cpu_threshold_pct: Number(auto.idle_cpu_threshold_pct ?? 25),
    idle_wait_seconds: Number(auto.idle_wait_seconds ?? 60),
    temp_limit_c: Number(auto.temp_limit_c ?? 0),
    ncpus,
  };
}

export function renderResources(container, ctx) {
  clearEl(container);
  const root = el('div', { class: 'view view-resources' });
  container.appendChild(root);
  let destroyed = false;
  let settings = null;
  let initial = null;
  let values = null;
  let saving = false;
  const inputs = {};
  const sliders = {};
  let saveBtn = null;
  let resetBtn = null;
  let saveStateEl = null;
  let formErrors = null;
  let idleBlock = null;
  let scheduleHours = null;
  let netScheduleRow = null;
  let netHours = null;
  let overnightHint = null;
  let dailyDaysNote = null;
  let automationHolder = null;
  let modeCards = [];

  function isDirty() {
    if (!values || !initial) return false;
    return JSON.stringify(values) !== JSON.stringify(initial);
  }

  function updateDirtyUi() {
    const dirty = isDirty();
    if (saveBtn) saveBtn.disabled = saving || !dirty;
    if (resetBtn) resetBtn.disabled = saving || !dirty;
    if (saveStateEl) {
      saveStateEl.textContent = dirty ? t('resources.unsavedChanges') : t('resources.allSaved');
      saveStateEl.classList.toggle('is-dirty', dirty);
    }
  }

  function applyDirty() {
    inputs.max_cpu_cores.max = String(values.ncpus);
    updateDirtyUi();
  }

  function setNumber(name, raw) {
    const value = parseNum(raw);
    values[name] = value;
    if (sliders[name]) {
      const slider = sliders[name];
      const label = slider.label;
      if (Number.isFinite(value)) label.textContent = slider.format(value);
      slider.input.value = String(Number.isFinite(value) ? value : slider.input.min);
      const pct = ((Number(slider.input.value) - Number(slider.input.min)) / (Number(slider.input.max) - Number(slider.input.min) || 1)) * 100;
      slider.input.style.setProperty('--fill', `${clamp(pct, 0, 100)}%`);
    }
    if (name === 'daily_xfer_limit_mb' && dailyDaysNote) {
      dailyDaysNote.hidden = !(Number(value) > 0);
    }
    updateDirtyUi();
  }

  function numberInput(name, { min, max, step = 'any' } = {}) {
    const input = el('input', {
      class: 'input', type: 'number', name, id: `field-${name}`, min: String(min), max: String(max), step: String(step),
      value: String(values[name]), inputmode: 'decimal',
    });
    input.addEventListener('input', () => setNumber(name, input.value));
    inputs[name] = input;
    return input;
  }

  function fieldWrap(labelText, control, hint, name) {
    return el('div', { class: 'field' },
      el('label', { class: 'field-label', for: `field-${name}` }, labelText),
      control,
      hint ? el('p', { class: 'field-hint' }, hint) : null,
    );
  }

  function sliderField(key, { label, hint, min, max, step = 1, format }) {
    const valueLabel = el('span', { class: 'range-value' }, format(values[key]));
    const input = el('input', {
      class: 'range', type: 'range', min: String(min), max: String(max), step: String(step),
      value: String(clamp(Number(values[key]), min, max)), 'aria-label': label,
    });
    const syncFill = (val) => {
      const pct = ((Number(val) - min) / (max - min || 1)) * 100;
      input.style.setProperty('--fill', `${clamp(pct, 0, 100)}%`);
    };
    const numberBox = numberInput(key, { min, max, step });
    input.addEventListener('input', () => {
      values[key] = Number(input.value);
      numberBox.value = String(values[key]);
      valueLabel.textContent = format(values[key]);
      syncFill(input.value);
      updateDirtyUi();
    });
    sliders[key] = { input, label: valueLabel, format };
    syncFill(input.value);
    const control = el('div', { class: 'range-row' },
      input,
      el('div', { class: 'range-number' }, numberBox, valueLabel),
    );
    return el('div', { class: 'field range-field' },
      el('label', { class: 'field-label', for: `field-${key}` }, label),
      control,
      hint ? el('p', { class: 'field-hint' }, hint) : null,
    );
  }

  function hourSelect(name, { label, id }) {
    const select = el('select', { class: 'input select', name, id });
    for (let hour = 0; hour < 24; hour += 1) {
      select.appendChild(el('option', { value: String(hour) }, fmtHour(hour)));
    }
    const current = Math.round(Number(values[name]) || 0) % 24;
    select.value = String(current);
    values[name] = current;
    select.addEventListener('change', () => {
      values[name] = Number(select.value);
      syncSchedule();
      updateDirtyUi();
    });
    inputs[name] = select;
    return fieldWrap(label, select, null, id || name);
  }

  function syncSchedule() {
    if (idleBlock) idleBlock.hidden = values.compute_mode !== 'idle_only';
    if (scheduleHours) scheduleHours.hidden = !values.schedule_enabled;
    if (netScheduleRow) netScheduleRow.hidden = !values.schedule_enabled;
    if (netHours) netHours.hidden = !(values.schedule_enabled && values.net_schedule_enabled);
    if (overnightHint) {
      const overnight = Number(values.start_hour) > Number(values.end_hour);
      overnightHint.hidden = !overnight;
      overnightHint.textContent = t('resources.scheduleOvernight', { start: fmtHour(values.start_hour), end: fmtHour(values.end_hour) });
    }
  }

  function buildAutomationStatus(auto) {
    const holds = auto.holds || [];
    const temp = auto.temperature || {};
    const wrap = el('div', { class: 'automation-box' },
      el('div', { class: 'automation-head' },
        el('span', { class: 'fact-label' }, t('resources.automationNow')),
        el('div', { class: 'badge-row' },
          auto.manual_pause ? badge(t('resources.manualPauseOn'), 'warn', 'pause') : null,
          auto.managed_pause ? badge(t('resources.managedPauseOn'), 'warn', 'pause') : badge(t('resources.managedPauseOff'), 'good', 'checkCircle'),
        ),
      ),
      el('div', { class: 'automation-row' },
        el('span', { class: 'fact-label' }, t('resources.holdsLabel')),
        holds.length
          ? el('div', { class: 'badge-row' }, holds.map((hold) => badge(hold === 'idle' ? t('resources.holdIdle') : hold === 'thermal' ? t('resources.holdThermal') : hold, 'warn', hold === 'thermal' ? 'thermometer' : 'clock')))
          : el('span', { class: 'automation-ok' }, icon('checkCircle', 15), t('resources.noHolds')),
      ),
      el('div', { class: 'automation-row' },
        el('span', { class: 'fact-label' }, t('resources.currentTemp', { temp: temp.available && temp.max_c !== null && temp.max_c !== undefined ? `${fmtNumber(temp.max_c, { maximumFractionDigits: 1 })} °C` : '—' })),
        !temp.available ? el('span', { class: 'automation-muted' }, t('resources.noTempSensor')) : null,
      ),
    );
    if (automationHolder) {
      clearEl(automationHolder);
      automationHolder.appendChild(wrap);
    }
    return wrap;
  }

  function readAllFromInputs() {
    NUMERIC_FIELDS.forEach((name) => {
      if (inputs[name]) values[name] = parseNum(inputs[name].value);
    });
    ['start_hour', 'end_hour', 'net_start_hour', 'net_end_hour'].forEach((name) => {
      if (inputs[name]) values[name] = Number(inputs[name].value);
    });
    return values;
  }

  function buildForm() {
    clearEl(root);
    inputs.length = 0;
    Object.keys(inputs).forEach((key) => delete inputs[key]);
    Object.keys(sliders).forEach((key) => delete sliders[key]);
    modeCards = [];
    const ncpus = values.ncpus;

    formErrors = el('div', { class: 'form-errors', hidden: '' });
    root.appendChild(noticeBox({ variant: 'info', iconName: 'sparkles', text: t('resources.noteLive') }));
    root.appendChild(formErrors);

    const pct = (v) => `${fmtNumber(v, { maximumFractionDigits: 0 })}%`;
    const star = (v) => `${fmtNumber(v, { maximumFractionDigits: 2 })} h`;
    const two = (v) => `${fmtNumber(v, { maximumFractionDigits: 2 })}%`;
    automationHolder = el('div', { class: 'automation-holder' });

    // ---------------------------------------------------------------- performance
    const perfCard = el('section', { class: 'card form-card' },
      el('div', { class: 'card-head' },
        el('div', { class: 'card-head-text' },
          el('h3', {}, icon('cpu', 18), t('resources.sectionPerformance')),
          el('p', {}, t('resources.sectionPerformanceDesc')),
        ),
      ),
      el('div', { class: 'form-stack' },
        sliderField('cpu_usage_limit', { label: t('resources.cpuLimit'), hint: t('resources.cpuLimitHint'), min: 1, max: 100, step: 1, format: pct }),
        sliderField('max_cpu_cores', {
          label: t('resources.maxCores'), hint: t('resources.maxCoresHint', { n: ncpus }),
          min: 1, max: ncpus, step: 1, format: (v) => t('resources.coresOf', { n: fmtNumber(v, { maximumFractionDigits: 0 }), total: ncpus }),
        }),
        sliderField('ram_max_pct', { label: t('resources.ramMax'), hint: t('resources.ramMaxHint'), min: 10, max: 100, step: 1, format: pct }),
      ),
    );

    // ---------------------------------------------------------------- disk
    const diskCard = el('section', { class: 'card form-card' },
      el('div', { class: 'card-head' },
        el('div', { class: 'card-head-text' },
          el('h3', {}, icon('hardDrive', 18), t('resources.sectionDisk')),
          el('p', {}, t('resources.sectionDiskDesc')),
        ),
      ),
      el('div', { class: 'form-stack' },
        sliderField('disk_max_used_pct', { label: t('resources.diskMaxPct'), hint: t('resources.diskMaxPctHint'), min: 5, max: 100, step: 1, format: pct }),
        el('div', { class: 'form-grid form-grid-2' },
          fieldWrap(t('resources.diskMaxGb'), numberInput('disk_max_used_gb', { min: 0, max: 100000, step: 1 }), t('resources.diskMaxGbHint'), 'disk_max_used_gb'),
          fieldWrap(t('resources.diskMinFreeGb'), numberInput('disk_min_free_gb', { min: 0, max: 100000, step: 0.1 }), t('resources.diskMinFreeGbHint'), 'disk_min_free_gb'),
        ),
      ),
    );

    // ---------------------------------------------------------------- mode + automation
    const modeWrap = el('div', { class: 'mode-options', role: 'radiogroup' });
    [['always', 'play', t('resources.modeAlways'), t('resources.modeAlwaysDesc')], ['idle_only', 'clock', t('resources.modeIdle'), t('resources.modeIdleDesc')]].forEach(([mode, iconName, label, desc]) => {
      const radio = el('input', { type: 'radio', name: 'compute_mode', value: mode, class: 'mode-radio' });
      radio.checked = values.compute_mode === mode;
      radio.addEventListener('change', () => {
        if (!radio.checked) return;
        values.compute_mode = mode;
        modeCards.forEach(({ key, node }) => node.classList.toggle('is-active', key === mode));
        syncSchedule();
        updateDirtyUi();
      });
      const card = el('label', { class: `mode-option${values.compute_mode === mode ? ' is-active' : ''}` },
        radio,
        el('span', { class: 'mode-icon' }, icon(iconName, 20)),
        el('span', { class: 'mode-text' }, el('strong', {}, label), el('small', {}, desc)),
        el('span', { class: 'mode-check' }, icon('check', 14)),
      );
      modeCards.push({ key: mode, node: card });
      modeWrap.appendChild(card);
    });

    idleBlock = el('div', { class: 'form-grid form-grid-2 idle-settings' },
      fieldWrap(t('resources.idleThreshold'), numberInput('idle_cpu_threshold_pct', { min: 5, max: 95, step: 1 }), t('resources.idleThresholdHint'), 'idle_cpu_threshold_pct'),
      fieldWrap(t('resources.idleWait'), numberInput('idle_wait_seconds', { min: 10, max: 3600, step: 1 }), t('resources.idleWaitHint'), 'idle_wait_seconds'),
    );

    const temp = (settings.automation && settings.automation.temperature) || {};
    const tempInfo = temp.available && temp.max_c !== null && temp.max_c !== undefined
      ? el('p', { class: 'field-hint temp-now' }, icon('thermometer', 14), t('resources.currentTemp', { temp: `${fmtNumber(temp.max_c, { maximumFractionDigits: 1 })} °C` }))
      : el('p', { class: 'field-hint temp-now' }, icon('thermometer', 14), t('resources.noTempSensor'));

    const modeCard = el('section', { class: 'card form-card' },
      el('div', { class: 'card-head' },
        el('div', { class: 'card-head-text' },
          el('h3', {}, icon('activity', 18), t('resources.sectionMode')),
          el('p', {}, t('resources.sectionModeDesc')),
        ),
      ),
      el('div', { class: 'form-stack' },
        modeWrap,
        idleBlock,
        el('div', { class: 'form-grid form-grid-2' },
          fieldWrap(t('resources.tempLimit'), numberInput('temp_limit_c', { min: 0, max: 120, step: 1 }), t('resources.tempLimitHint'), 'temp_limit_c'),
          el('div', { class: 'field temp-field' }, tempInfo),
        ),
        automationHolder,
      ),
    );
    automationHolder.appendChild(buildAutomationStatus(settings.automation || {}));

    // ---------------------------------------------------------------- schedule
    const scheduleToggle = toggleRow({
      label: t('resources.scheduleEnable'), description: t('resources.sectionScheduleDesc'),
      checked: values.schedule_enabled,
      onChange: (checked) => {
        values.schedule_enabled = checked;
        syncSchedule();
        updateDirtyUi();
      },
    });
    scheduleHours = el('div', { class: 'schedule-settings' },
      el('div', { class: 'form-grid form-grid-2' },
        hourSelect('start_hour', { label: t('resources.scheduleStart') }),
        hourSelect('end_hour', { label: t('resources.scheduleEnd') }),
      ),
      overnightHint = el('p', { class: 'notice-inline', hidden: '' }),
    );
    netScheduleRow = el('div', { class: 'schedule-net-toggle' }, toggleRow({
      label: t('resources.netScheduleEnable'),
      checked: values.net_schedule_enabled,
      onChange: (checked) => {
        values.net_schedule_enabled = checked;
        syncSchedule();
        updateDirtyUi();
      },
    }));
    netHours = el('div', { class: 'form-grid form-grid-2 schedule-settings' },
      hourSelect('net_start_hour', { label: t('resources.netStart') }),
      hourSelect('net_end_hour', { label: t('resources.netEnd') }),
    );
    const scheduleCard = el('section', { class: 'card form-card' },
      el('div', { class: 'card-head' },
        el('div', { class: 'card-head-text' },
          el('h3', {}, icon('clock', 18), t('resources.sectionSchedule')),
          el('p', {}, t('resources.sectionScheduleDesc')),
        ),
      ),
      el('div', { class: 'form-stack' }, scheduleToggle, scheduleHours, netScheduleRow, netHours),
      el('p', { class: 'field-hint schedule-hint' }, t('resources.scheduleHint')),
    );

    // ---------------------------------------------------------------- network
    dailyDaysNote = el('div', { class: 'daily-days' },
      fieldWrap(t('resources.dailyDays'), numberInput('daily_xfer_period_days', { min: 0, max: 3650, step: 1 }), t('resources.dailyHint'), 'daily_xfer_period_days'),
    );
    const netCard = el('section', { class: 'card form-card' },
      el('div', { class: 'card-head' },
        el('div', { class: 'card-head-text' },
          el('h3', {}, icon('wifi', 18), t('resources.sectionNetwork')),
          el('p', {}, t('resources.sectionNetworkDesc')),
        ),
      ),
      el('div', { class: 'form-stack' },
        el('div', { class: 'form-grid form-grid-2' },
          fieldWrap(t('resources.uploadLimit'), numberInput('max_upload_kbps', { min: 0, max: 10000000, step: 1 }), t('resources.netZeroHint'), 'max_upload_kbps'),
          fieldWrap(t('resources.downloadLimit'), numberInput('max_download_kbps', { min: 0, max: 10000000, step: 1 }), t('resources.netZeroHint'), 'max_download_kbps'),
        ),
        el('div', { class: 'form-grid form-grid-2' },
          fieldWrap(t('resources.dailyLimit'), numberInput('daily_xfer_limit_mb', { min: 0, max: 10000000, step: 1 }), t('resources.dailyHint'), 'daily_xfer_limit_mb'),
          dailyDaysNote,
        ),
      ),
    );
    dailyDaysNote.hidden = !(Number(values.daily_xfer_limit_mb) > 0);

    // ---------------------------------------------------------------- gpu
    const gpuContent = [];
    if (settings.gpu_available) {
      const gpus = settings.gpus || [];
      const cards = gpus.length
        ? el('div', { class: 'gpu-list' }, gpus.map((gpu) => el('div', { class: 'gpu-item' },
            el('span', { class: 'gpu-icon' }, icon('zap', 18)),
            el('div', { class: 'gpu-text' },
              el('strong', {}, gpu.name || gpu.type || 'GPU'),
              el('small', {}, `${String(gpu.type || 'gpu').toUpperCase()} · ${t('resources.gpuCount')}: ${gpu.count || 1}${gpu.available_ram ? ` · ${t('resources.gpuVram')}: ${fmtBytes(gpu.available_ram)}` : ''}`),
            ),
            badge(t('resources.gpuAvailable'), 'good', 'checkCircle'),
          )))
        : el('p', { class: 'field-hint' }, t('resources.gpuNoDevices'));
      const gpuToggle = toggleRow({
        label: t('resources.gpuEnable'), description: t('resources.gpuEnableHint'),
        checked: values.gpu_enabled && settings.gpu_available,
        onChange: (checked) => {
          values.gpu_enabled = checked;
          updateDirtyUi();
        },
      });
      gpuContent.push(cards, gpuToggle, el('p', { class: 'field-hint' }, t('resources.gpuModeNote')));
    } else {
      values.gpu_enabled = false;
      gpuContent.push(noticeBox({ variant: 'warning', iconName: 'alertTriangle', title: t('resources.gpuUnavailableTitle'), text: t('resources.gpuUnavailableDesc') }));
    }
    const gpuCard = el('section', { class: 'card form-card' },
      el('div', { class: 'card-head' },
        el('div', { class: 'card-head-text' },
          el('h3', {}, icon('zap', 18), t('resources.sectionGpu')),
          el('p', {}, t('resources.sectionGpuDesc')),
        ),
      ),
      el('div', { class: 'form-stack' }, gpuContent),
    );

    // ---------------------------------------------------------------- save bar
    saveStateEl = el('span', { class: 'save-state' });
    resetBtn = button({
      label: t('resources.resetChanges'), iconName: 'rotate', variant: 'ghost',
      onClick: () => {
        values = JSON.parse(JSON.stringify(initial));
        buildForm();
      },
    });
    saveBtn = button({
      label: t('resources.save'), iconName: 'check', variant: 'primary',
      onClick: () => save(),
    });
    const saveBar = el('div', { class: 'save-bar card' },
      el('div', { class: 'save-bar-text' }, icon('shield', 16), saveStateEl),
      el('div', { class: 'save-bar-actions' }, resetBtn, saveBtn),
    );

    root.append(perfCard, diskCard, modeCard, scheduleCard, netCard, gpuCard, saveBar);
    root.appendChild(el('p', { class: 'view-footnote' }, t('resources.advancedNote')));
    syncSchedule();
    applyDirty();
  }

  function markFieldErrors(fields) {
    root.querySelectorAll('.is-invalid').forEach((node) => node.classList.remove('is-invalid'));
    const keys = Object.keys(fields || {});
    if (!keys.length) return;
    keys.forEach((key) => {
      const input = inputs[key];
      if (input) {
        input.classList.add('is-invalid');
        if (input.tagName !== 'SELECT' && input.tagName !== 'INPUT') input.closest('.field')?.classList.add('is-invalid');
      }
    });
    const first = keys.map((key) => inputs[key]).find(Boolean);
    if (first && typeof first.focus === 'function') first.focus({ preventScroll: false });
  }

  async function save() {
    if (saving) return;
    formErrors.hidden = true;
    readAllFromInputs();
    const payload = {
      cpu_usage_limit: values.cpu_usage_limit,
      max_cpu_cores: values.max_cpu_cores,
      ram_max_pct: values.ram_max_pct,
      disk_max_used_pct: values.disk_max_used_pct,
      disk_max_used_gb: values.disk_max_used_gb,
      disk_min_free_gb: values.disk_min_free_gb,
      compute_mode: values.compute_mode,
      schedule_enabled: values.schedule_enabled,
      start_hour: values.start_hour,
      end_hour: values.end_hour,
      net_schedule_enabled: values.net_schedule_enabled,
      net_start_hour: values.net_start_hour,
      net_end_hour: values.net_end_hour,
      max_upload_kbps: values.max_upload_kbps,
      max_download_kbps: values.max_download_kbps,
      daily_xfer_limit_mb: values.daily_xfer_limit_mb,
      daily_xfer_period_days: values.daily_xfer_period_days,
      gpu_enabled: Boolean(values.gpu_enabled && settings.gpu_available),
      idle_cpu_threshold_pct: values.idle_cpu_threshold_pct,
      idle_wait_seconds: values.idle_wait_seconds,
      temp_limit_c: values.temp_limit_c,
    };
    if (NUMERIC_FIELDS.some((name) => Number.isNaN(values[name]))) {
      formErrors.hidden = false;
      formErrors.appendChild(noticeBox({ variant: 'error', iconName: 'alertTriangle', title: t('common.error'), text: t('resources.invalidSection') }));
      toast(t('resources.invalidSection'), 'error');
      return;
    }
    saving = true;
    const label = saveBtn.querySelector('span');
    if (label) label.textContent = t('resources.saving');
    saveBtn.disabled = true;
    resetBtn.disabled = true;
    saving = true;
    updateDirtyUi();
    try {
      const result = await api.saveCompute(payload);
      if (destroyed) return;
      settings = result;
      initial = computeValues(result);
      values = JSON.parse(JSON.stringify(initial));
      saving = false;
      buildForm();
      toast(t('resources.savedToast'), 'success');
    } catch (error) {
      saving = false;
      updateDirtyUi();
      if (label) label.textContent = t('resources.save');
      formErrors.hidden = false;
      clearEl(formErrors);
      formErrors.appendChild(noticeBox({ variant: 'error', iconName: 'alertTriangle', title: t('common.error'), text: describeError(error) }));
      markFieldErrors(error.fields || {});
      toast(describeError(error), 'error');
    }
  }

  async function load() {
    clearEl(root);
    root.appendChild(el('div', { class: 'view-loading-inline card' }, spinner(22), el('span', {}, t('common.loading'))));
    try {
      const result = await api.getSettings();
      if (destroyed) return;
      settings = result;
      initial = computeValues(result);
      values = JSON.parse(JSON.stringify(initial));
      buildForm();
    } catch (error) {
      if (destroyed) return;
      clearEl(root);
      root.appendChild(errorBox({ message: describeError(error) || t('resources.loadError'), onRetry: () => load() }));
    }
  }

  load();
  return {
    refresh: () => {
      if (!isDirty() && !saving) load();
    },
    destroy: () => {
      destroyed = true;
    },
  };
}
