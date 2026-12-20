// Formatting and small pure helpers shared by the views.

import { t, getLanguage, localeCode, hasKey } from './i18n.js';

export function fmtNumber(value, options = {}) {
  const num = Number(value);
  if (!Number.isFinite(num)) return '—';
  return new Intl.NumberFormat(localeCode(), options).format(num);
}

export function fmtInt(value) {
  return fmtNumber(value, { maximumFractionDigits: 0 });
}

export function fmtCredits(value) {
  const num = Number(value) || 0;
  if (Math.abs(num) < 1000) return fmtNumber(num, { maximumFractionDigits: 2 });
  return new Intl.NumberFormat(localeCode(), { notation: 'compact', maximumFractionDigits: 2 }).format(num);
}

export function fmtCreditsExact(value) {
  const num = Number(value) || 0;
  return fmtNumber(num, { maximumFractionDigits: 2 });
}

export function fmtPct(value, digits = 0) {
  const num = Number(value);
  if (!Number.isFinite(num)) return '—';
  return `${fmtNumber(num, { minimumFractionDigits: digits, maximumFractionDigits: digits })}%`;
}

export function fmtBytes(bytes) {
  const num = Number(bytes);
  if (!Number.isFinite(num) || num < 0) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  let value = num;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  const digits = value >= 100 || index === 0 ? 0 : value >= 10 ? 1 : 2;
  return `${fmtNumber(value, { maximumFractionDigits: digits })} ${units[index]}`;
}

export function fmtDuration(seconds) {
  const num = Number(seconds);
  if (!Number.isFinite(num) || num <= 0) return '—';
  const total = Math.round(num);
  const d = Math.floor(total / 86400);
  const h = Math.floor((total % 86400) / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const ds = t('time.dayShort');
  const hs = t('time.hourShort');
  const ms = t('time.minuteShort');
  const ss = t('time.secondShort');
  if (d > 0) return `${d}${ds} ${h}${hs}`;
  if (h > 0) return `${h}${hs} ${String(m).padStart(2, '0')}${ms}`;
  if (m > 0) return `${m}${ms} ${String(s).padStart(2, '0')}${ss}`;
  return `${s}${ss}`;
}

export function fmtClock(seconds) {
  const num = Number(seconds);
  if (!Number.isFinite(num) || num <= 0) return '00:00:00';
  const total = Math.floor(num);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

export function toDate(value) {
  const num = Number(value);
  if (!Number.isFinite(num) || num <= 0) return null;
  const ms = num > 1e12 ? num : num * 1000;
  const date = new Date(ms);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function fmtDateTime(value) {
  const date = toDate(value);
  if (!date) return '—';
  return new Intl.DateTimeFormat(localeCode(), {
    day: '2-digit',
    month: 'short',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}

export function fmtDate(value) {
  const date = toDate(value);
  if (!date) return '—';
  return new Intl.DateTimeFormat(localeCode(), { day: '2-digit', month: 'long', year: 'numeric' }).format(date);
}

export function fmtTime(value) {
  const date = toDate(value);
  if (!date) return '—';
  return new Intl.DateTimeFormat(localeCode(), { hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(date);
}

export function fmtAgo(value) {
  const date = toDate(value);
  if (!date) return t('time.justNow');
  const seconds = Math.round((date.getTime() - Date.now()) / 1000);
  const abs = Math.abs(seconds);
  const rtf = new Intl.RelativeTimeFormat(localeCode(), { numeric: 'auto' });
  if (abs < 45) return t('time.justNow');
  if (abs < 3600) return rtf.format(Math.round(seconds / 60), 'minute');
  if (abs < 86400) return rtf.format(Math.round(seconds / 3600), 'hour');
  if (abs < 86400 * 30) return rtf.format(Math.round(seconds / 86400), 'day');
  if (abs < 86400 * 365) return rtf.format(Math.round(seconds / (86400 * 30)), 'month');
  return rtf.format(Math.round(seconds / (86400 * 365)), 'year');
}

export function fmtHour(hour) {
  const value = Number(hour) || 0;
  const whole = Math.floor(value);
  const minutes = Math.round((value - whole) * 60);
  return `${String(whole % 24).padStart(2, '0')}:${String(minutes).padStart(2, '0')}`;
}

export function hostOf(url) {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return String(url || '');
  }
}

export function shortProjectName(name) {
  return String(name || '').replace(/@.*$/, '') || 'BOINC';
}

export function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

export function roundTo(value, digits = 0) {
  const factor = 10 ** digits;
  return Math.round(Number(value) * factor) / factor;
}

export function isValidEmail(value) {
  return /^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$/.test(String(value || '').trim());
}

export function safeHttpUrl(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.href : '';
  } catch {
    return '';
  }
}

export function describeError(error) {
  if (!error) return t('common.error');
  const code = error.code || '';
  const key = `errors.${code}`;
  let message = hasKey(key) ? t(key) : '';
  if (code === 'password_too_short' && error.fields && error.fields.password) {
    message = t('errors.password_too_short', { min: error.fields.password });
  }
  if (!message) message = error.message || t('errors.internal_error');
  return message;
}

export function taskCategoryLabel(category) {
  const key = `status.cat_${category}`;
  return hasKey(key) ? t(key) : category;
}

export function taskCategoryVariant(category) {
  switch (category) {
    case 'running':
      return 'good';
    case 'suspended':
      return 'warn';
    case 'error':
      return 'bad';
    case 'completed':
      return 'good';
    case 'aborted':
      return 'neutral';
    case 'uploading':
    case 'downloading':
      return 'info';
    default:
      return 'neutral';
  }
}

export function formatProgress(fraction) {
  const value = clamp(Number(fraction) || 0, 0, 1);
  return fmtNumber(value * 100, { maximumFractionDigits: 1 });
}

export function eventTitle(event) {
  switch (event && event.type) {
    case 'task_completed':
      return t('events.task_completed_title');
    case 'task_error':
      return t('events.task_error_title');
    case 'project_stuck':
      return t('events.project_stuck_title');
    default:
      return t('topbar.notifications');
  }
}

export function eventBody(event) {
  const type = event && event.type;
  if (type === 'task_completed') {
    return t('events.task_completed_body', { task: event.task_name || '', project: event.project_name || '' });
  }
  if (type === 'task_error') {
    return t('events.task_error_body', {
      task: event.task_name || '',
      project: event.project_name || '',
      code: event.exit_status !== undefined && event.exit_status !== null ? event.exit_status : '—',
    });
  }
  if (type === 'project_stuck') {
    return t('events.project_stuck_body', { project: event.project_name || '', count: event.failures || 0 });
  }
  return event && event.message ? event.message : '';
}

export function eventIcon(type) {
  if (type === 'task_completed') return 'checkCircle';
  if (type === 'project_stuck') return 'alertTriangle';
  return 'xCircle';
}

export function eventVariant(type) {
  if (type === 'task_completed') return 'good';
  if (type === 'project_stuck') return 'warn';
  return 'bad';
}
