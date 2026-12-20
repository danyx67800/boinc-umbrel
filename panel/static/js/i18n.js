// Translation engine. All locale parts are bundled locally (no network fetches).

import { core } from './locales/core.js';
import { projectsLocales } from './locales/projects.js';
import { resourcesLocales } from './locales/resources.js';
import { settingsLocales } from './locales/settings.js';
import { wizardLocales } from './locales/wizard.js';

const PARTS = [core, projectsLocales, resourcesLocales, settingsLocales, wizardLocales];

function mergeLanguage(lang) {
  const out = {};
  for (const part of PARTS) {
    const source = part[lang] || {};
    for (const [section, values] of Object.entries(source)) {
      out[section] = { ...(out[section] || {}), ...values };
    }
  }
  return out;
}

const dictionaries = { it: mergeLanguage('it'), en: mergeLanguage('en') };
let current = 'it';

export function normalizeLanguage(lang) {
  return lang === 'en' ? 'en' : 'it';
}

export function setLanguage(lang) {
  current = normalizeLanguage(lang);
  document.documentElement.lang = current;
  return current;
}

export function getLanguage() {
  return current;
}

function lookup(dict, key) {
  let node = dict;
  for (const part of key.split('.')) {
    if (node && typeof node === 'object' && part in node) node = node[part];
    else return undefined;
  }
  return typeof node === 'string' ? node : undefined;
}

export function hasKey(key, lang = current) {
  return lookup(dictionaries[normalizeLanguage(lang)], key) !== undefined;
}

export function t(key, vars) {
  let text = lookup(dictionaries[current], key);
  if (text === undefined) text = lookup(dictionaries.it, key);
  if (text === undefined) return key;
  if (vars) {
    text = text.replace(/\{(\w+)\}/g, (match, name) => {
      const value = vars[name];
      return value === undefined || value === null ? match : String(value);
    });
  }
  return text;
}

export function applyI18n(root = document) {
  root.querySelectorAll('[data-i18n]').forEach((node) => {
    const key = node.getAttribute('data-i18n');
    if (key) node.textContent = t(key);
  });
  root.querySelectorAll('[data-i18n-title]').forEach((node) => {
    const key = node.getAttribute('data-i18n-title');
    if (key) node.setAttribute('title', t(key));
  });
  root.querySelectorAll('[data-i18n-aria-label]').forEach((node) => {
    const key = node.getAttribute('data-i18n-aria-label');
    if (key) node.setAttribute('aria-label', t(key));
  });
  root.querySelectorAll('[data-i18n-placeholder]').forEach((node) => {
    const key = node.getAttribute('data-i18n-placeholder');
    if (key) node.setAttribute('placeholder', t(key));
  });
}

export function localeCode() {
  return current === 'en' ? 'en-GB' : 'it-IT';
}

export function allKeys(lang) {
  const keys = [];
  const walk = (obj, prefix) => {
    for (const [key, value] of Object.entries(obj)) {
      const full = prefix ? `${prefix}.${key}` : key;
      if (value && typeof value === 'object') walk(value, full);
      else keys.push(full);
    }
  };
  walk(dictionaries[lang], '');
  return keys.sort();
}
