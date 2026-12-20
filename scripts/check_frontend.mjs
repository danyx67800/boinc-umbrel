#!/usr/bin/env node
// Static checks for the vanilla JS frontend: syntax, i18n parity and icon usage.

import fs from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import { spawnSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const JS_ROOT = path.join(ROOT, 'panel', 'static', 'js');
const INDEX_HTML = path.join(ROOT, 'panel', 'static', 'index.html');

const files = [];
(function walk(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(full);
    else if (entry.name.endsWith('.js')) files.push(full);
  }
})(JS_ROOT);

let failures = 0;
function fail(message) {
  failures += 1;
  console.error(`FAIL: ${message}`);
}

// 1. Syntax check with node --check.
for (const file of files) {
  const result = spawnSync(process.execPath, ['--check', file], { encoding: 'utf8' });
  if (result.status !== 0) {
    fail(`syntax error in ${path.relative(ROOT, file)}:\n${result.stderr || result.stdout}`);
  }
}

// 2. i18n key parity between Italian and English.
const { allKeys } = await import(pathToFileURL(path.join(JS_ROOT, 'i18n.js')).href);
const itKeys = new Set(allKeys('it'));
const enKeys = new Set(allKeys('en'));
const missingEn = [...itKeys].filter((key) => !enKeys.has(key));
const missingIt = [...enKeys].filter((key) => !itKeys.has(key));
if (missingEn.length) fail(`i18n keys missing in English: ${missingEn.join(', ')}`);
if (missingIt.length) fail(`i18n keys missing in Italian: ${missingIt.join(', ')}`);

// 3. Every literal key used by t('...') or data-i18n attributes must exist.
const usedKeys = new Map();
for (const file of files) {
  const source = fs.readFileSync(file, 'utf8');
  for (const match of source.matchAll(/\bt\(\s*['"]([a-zA-Z0-9_.]+)['"]/g)) {
    usedKeys.set(match[1], path.relative(ROOT, file));
  }
}
const html = fs.readFileSync(INDEX_HTML, 'utf8');
for (const match of html.matchAll(/data-i18n(?:-title|-aria-label|-placeholder)?="([a-zA-Z0-9_.]+)"/g)) {
  usedKeys.set(match[1], 'panel/static/index.html');
}
for (const [key, source] of usedKeys) {
  if (!itKeys.has(key)) fail(`i18n key "${key}" used in ${source} is missing from the dictionary`);
}

// 4. Every icon referenced in code must be defined in icons.js.
const iconSource = fs.readFileSync(path.join(JS_ROOT, 'icons.js'), 'utf8');
const definedIcons = new Set([...iconSource.matchAll(/^\s{2}([a-zA-Z]+):\s*'/gm)].map((match) => match[1]));
for (const file of files) {
  if (file.endsWith(`${path.sep}icons.js`)) continue;
  const source = fs.readFileSync(file, 'utf8');
  for (const match of source.matchAll(/\b(?:icon|iconEl)\(\s*['"]([a-zA-Z]+)['"]/g)) {
    if (!definedIcons.has(match[1])) fail(`icon "${match[1]}" used in ${path.relative(ROOT, file)} is not defined in icons.js`);
  }
  for (const match of source.matchAll(/iconName:\s*['"]([a-zA-Z]+)['"]/g)) {
    if (!definedIcons.has(match[1])) fail(`icon "${match[1]}" (iconName) in ${path.relative(ROOT, file)} is not defined in icons.js`);
  }
}

if (failures > 0) {
  console.error(`Frontend checks failed: ${failures} problem(s).`);
  process.exit(1);
}
console.log(
  `Frontend checks passed: ${files.length} JS files, ${itKeys.size} i18n keys (it/en aligned), ${definedIcons.size} icons.`,
);
