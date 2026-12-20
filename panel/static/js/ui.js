// DOM helpers, modal/toast system and small reusable UI pieces.

import { icon } from './icons.js';
import { t } from './i18n.js';

export function applyAttrs(node, attrs) {
  if (!attrs) return;
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key === 'dataset') Object.assign(node.dataset, value);
    else if (key === 'style' && typeof value === 'object') Object.assign(node.style, value);
    else if (key.startsWith('on') && typeof value === 'function') {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key === 'html') node.innerHTML = value;
    else if (value === true) node.setAttribute(key, '');
    else node.setAttribute(key, String(value));
  }
}

export function append(parent, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false || child === true) continue;
    if (child instanceof Node) parent.appendChild(child);
    else parent.appendChild(document.createTextNode(String(child)));
  }
  return parent;
}

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  applyAttrs(node, attrs);
  append(node, children);
  return node;
}

export function svgEl(tag, attrs = {}, ...children) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2).toLowerCase(), value);
    else node.setAttribute(key, String(value));
  }
  append(node, children);
  return node;
}

export function clearEl(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

export function iconEl(name, size = 18, cls = '') {
  return icon(name, size, cls);
}

export function button({
  label,
  iconName,
  variant = 'subtle',
  size = 'md',
  onClick,
  title,
  type = 'button',
  disabled = false,
  iconOnly = false,
  ariaLabel,
  className = '',
} = {}) {
  const classes = ['btn', variant];
  if (size !== 'md') classes.push(size);
  if (iconOnly) classes.push('icon-only');
  if (className) classes.push(className);
  const attrs = { class: classes.join(' '), type };
  if (title) attrs.title = title;
  if (ariaLabel || (iconOnly && (title || label))) attrs['aria-label'] = ariaLabel || title || label;
  if (disabled) attrs.disabled = true;
  if (onClick) attrs.onclick = onClick;
  const btn = el('button', attrs);
  if (iconName) btn.appendChild(icon(iconName, size === 'sm' ? 15 : 17));
  if (label) btn.appendChild(el('span', {}, label));
  return btn;
}

export function spinner(size = 16) {
  const node = el('span', { class: 'spinner', 'aria-hidden': 'true' });
  node.style.width = `${size}px`;
  node.style.height = `${size}px`;
  return node;
}

export function badge(text, variant = 'neutral', iconName = null) {
  const node = el('span', { class: `badge badge-${variant}` });
  if (iconName) node.appendChild(icon(iconName, 12));
  node.appendChild(el('span', {}, text));
  return node;
}

export function emptyState({ iconName = 'info', title, text, action = null, compact = false }) {
  return el(
    'div',
    { class: `empty${compact ? ' empty-compact' : ''}` },
    el('div', { class: 'empty-icon' }, icon(iconName, 26)),
    el('strong', { class: 'empty-title' }, title),
    text ? el('p', { class: 'empty-text' }, text) : null,
    action ? el('div', { class: 'empty-action' }, action) : null,
  );
}

export function errorBox({ message, onRetry = null, retryLabel = null }) {
  return el(
    'div',
    { class: 'notice notice-error', role: 'alert' },
    el('span', { class: 'notice-icon' }, icon('alertTriangle', 20)),
    el('div', { class: 'notice-text' }, el('strong', {}, t('common.error')), el('p', {}, message)),
    onRetry
      ? button({ label: retryLabel || t('common.retry'), iconName: 'refresh', variant: 'ghost', size: 'sm', onClick: onRetry })
      : null,
  );
}

export function noticeBox({ variant = 'info', title, text, iconName = 'info', action = null }) {
  return el(
    'div',
    { class: `notice notice-${variant}` },
    el('span', { class: 'notice-icon' }, icon(iconName, 20)),
    el('div', { class: 'notice-text' }, title ? el('strong', {}, title) : null, text ? el('p', {}, text) : null),
    action,
  );
}

export function toggleRow({ label, description = '', checked = false, onChange, disabled = false }) {
  const input = el('input', { type: 'checkbox', class: 'switch-input', role: 'switch' });
  input.checked = Boolean(checked);
  input.disabled = Boolean(disabled);
  if (onChange) input.addEventListener('change', () => onChange(input.checked));
  return el(
    'label',
    { class: `toggle-row${disabled ? ' is-disabled' : ''}` },
    el(
      'span',
      { class: 'toggle-text' },
      el('strong', {}, label),
      description ? el('small', {}, description) : null,
    ),
    el('span', { class: 'switch' }, input, el('span', { class: 'switch-track', 'aria-hidden': 'true' })),
  );
}

// ------------------------------------------------------------------ toasts

export function toast(message, type = 'success', { title = '', timeout = 4500 } = {}) {
  const root = document.getElementById('toast-root');
  if (!root) return () => {};
  const iconName = type === 'error' ? 'alertTriangle' : type === 'info' ? 'info' : type === 'warning' ? 'alertTriangle' : 'checkCircle';
  const node = el(
    'div',
    { class: `toast toast-${type}`, role: type === 'error' ? 'alert' : 'status' },
    el('span', { class: 'toast-icon' }, icon(iconName, 18)),
    el('div', { class: 'toast-text' }, title ? el('strong', {}, title) : null, el('span', {}, message)),
    el(
      'button',
      { class: 'toast-close', type: 'button', 'aria-label': t('common.close'), onclick: () => close() },
      icon('x', 14),
    ),
  );
  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    node.classList.add('leaving');
    setTimeout(() => node.remove(), 220);
  };
  root.appendChild(node);
  if (timeout > 0) setTimeout(close, timeout);
  return close;
}

// ------------------------------------------------------------------ modals

let activeModal = null;
let lastFocusedElement = null;
let modalKeyHandler = null;

export function openModal({
  title = '',
  subtitle = '',
  content = null,
  footer = null,
  size = 'md',
  dismissible = true,
  onClose = null,
  className = '',
} = {}) {
  if (activeModal) activeModal.close(true);
  const root = document.getElementById('modal-root');
  lastFocusedElement = document.activeElement;
  const titleId = `modal-title-${Math.random().toString(36).slice(2, 9)}`;
  const titleEl = el('h2', { class: 'modal-title', id: titleId }, title);
  const subtitleEl = el('p', { class: 'modal-subtitle' }, subtitle);
  subtitleEl.hidden = !subtitle;
  const closeBtn = el(
    'button',
    { class: 'icon-btn modal-close', type: 'button', 'aria-label': t('common.close'), title: t('common.close') },
    icon('x', 18),
  );
  closeBtn.hidden = !dismissible;

  const overlay = el('div', { class: 'modal-overlay' });
  const dialog = el('div', {
    class: `modal modal-${size}${className ? ` ${className}` : ''}`,
    role: 'dialog',
    'aria-modal': 'true',
    'aria-labelledby': titleId,
    tabindex: '-1',
  });
  const bodyEl = el('div', { class: 'modal-body' });
  const footEl = el('div', { class: 'modal-foot' });
  const headEl = el('div', { class: 'modal-head' }, el('div', { class: 'modal-head-text' }, titleEl, subtitleEl), closeBtn);
  dialog.append(headEl, bodyEl, footEl);
  overlay.appendChild(dialog);

  const modal = {
    overlay,
    dialog,
    body: bodyEl,
    footer: footEl,
    closed: false,
    dismissible,
    close(silent = false) {
      if (modal.closed) return;
      modal.closed = true;
      if (modalKeyHandler) document.removeEventListener('keydown', modalKeyHandler);
      modalKeyHandler = null;
      overlay.classList.remove('is-open');
      setTimeout(() => overlay.remove(), 180);
      if (activeModal === modal) {
        activeModal = null;
        document.body.classList.remove('modal-open');
        if (lastFocusedElement && typeof lastFocusedElement.focus === 'function') {
          lastFocusedElement.focus({ preventScroll: true });
        }
      }
      if (!silent && typeof onClose === 'function') onClose();
    },
    setContent(nodes) {
      clearEl(bodyEl);
      append(bodyEl, [nodes]);
    },
    setFooter(nodes) {
      clearEl(footEl);
      if (nodes === null || nodes === undefined || (Array.isArray(nodes) && nodes.length === 0)) {
        footEl.hidden = true;
      } else {
        footEl.hidden = false;
        append(footEl, [nodes]);
      }
    },
    setTitle(text) {
      titleEl.textContent = text;
    },
    setSubtitle(text) {
      subtitleEl.textContent = text || '';
      subtitleEl.hidden = !text;
    },
    setDismissible(value) {
      modal.dismissible = Boolean(value);
      closeBtn.hidden = !modal.dismissible;
    },
  };

  modal.setContent(content);
  modal.setFooter(footer);
  closeBtn.addEventListener('click', () => modal.close());
  overlay.addEventListener('mousedown', (event) => {
    if (event.target === overlay && modal.dismissible) modal.close();
  });
  modalKeyHandler = (event) => {
    if (activeModal !== modal) return;
    if (event.key === 'Escape') {
      if (modal.dismissible) {
        event.preventDefault();
        modal.close();
      }
      return;
    }
    if (event.key === 'Tab') {
      const focusable = Array.from(
        dialog.querySelectorAll(
          'a[href], button:not([disabled]):not([hidden]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((node) => node.offsetParent !== null);
      if (!focusable.length) {
        event.preventDefault();
        dialog.focus();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  };
  document.addEventListener('keydown', modalKeyHandler);
  root.appendChild(overlay);
  document.body.classList.add('modal-open');
  activeModal = modal;
  requestAnimationFrame(() => {
    overlay.classList.add('is-open');
    dialog.focus({ preventScroll: true });
  });
  return modal;
}

export function closeActiveModal() {
  if (activeModal) activeModal.close();
}

export function hasActiveModal() {
  return activeModal !== null;
}

export function confirmDialog({
  title,
  text,
  confirmLabel,
  cancelLabel,
  danger = false,
  iconName = 'alertTriangle',
}) {
  return new Promise((resolve) => {
    let accepted = false;
    const content = el(
      'div',
      { class: 'confirm-body' },
      el('div', { class: `confirm-icon${danger ? ' is-danger' : ''}` }, icon(iconName, 24)),
      el('p', { class: 'confirm-text' }, text),
    );
    let modal;
    const cancelBtn = button({
      label: cancelLabel || t('common.cancel'),
      variant: 'ghost',
      onClick: () => {
        accepted = false;
        modal.close();
      },
    });
    const okBtn = button({
      label: confirmLabel || t('common.confirm'),
      variant: danger ? 'danger' : 'primary',
      onClick: () => {
        accepted = true;
        modal.close();
      },
    });
    modal = openModal({
      title,
      content,
      footer: [cancelBtn, okBtn],
      size: 'sm',
      onClose: () => resolve(accepted),
    });
    requestAnimationFrame(() => cancelBtn.focus({ preventScroll: true }));
  });
}

export async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fall through to legacy path
  }
  try {
    const area = el('textarea', { class: 'clipboard-helper', readonly: true });
    area.value = text;
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand('copy');
    area.remove();
    return ok;
  } catch {
    return false;
  }
}
