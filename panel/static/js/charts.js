// Lightweight SVG history chart for CPU and RAM usage.

import { el, svgEl, clearEl } from './ui.js';
import { t, localeCode } from './i18n.js';
import { fmtPct, clamp } from './format.js';

let gradientCounter = 0;
const chartState = new WeakMap();
let resizeWatching = false;

function hm(unix) {
  const date = new Date(Number(unix) * 1000);
  if (Number.isNaN(date.getTime())) return '';
  return new Intl.DateTimeFormat(localeCode(), { hour: '2-digit', minute: '2-digit' }).format(date);
}

function watchResize() {
  if (resizeWatching || typeof ResizeObserver === 'undefined') return;
  resizeWatching = true;
  const observer = new ResizeObserver((entries) => {
    for (const entry of entries) {
      const target = entry.target;
      const state = chartState.get(target);
      if (!state) continue;
      const width = Math.round(target.clientWidth || 0);
      if (width > 0 && Math.abs(width - state.width) > 24) {
        drawChart(target, state.history, { height: state.height });
      }
    }
  });
  window.__boincChartObserver = observer;
}

export function renderHistoryChart(container, history = [], { height = 220 } = {}) {
  clearEl(container);
  container.classList.add('chart-box');
  const valid = (history || []).filter((s) => s && (s.cpu_pct !== null && s.cpu_pct !== undefined || s.ram_pct !== null && s.ram_pct !== undefined));
  chartState.set(container, { history: valid, height: container.clientWidth < 560 ? 190 : height });
  watchResize();
  const observer = window.__boincChartObserver;
  if (observer && !container.dataset.chartObserved) {
    container.dataset.chartObserved = '1';
    observer.observe(container);
  }
  drawChart(container, valid, { height: container.clientWidth < 560 ? 190 : height });
}

function drawChart(container, history, { height }) {
  clearEl(container);
  const width = Math.max(280, Math.round(container.clientWidth || 640));
  chartState.set(container, { history, height, width });
  if (!history.length) {
    container.appendChild(
      el(
        'div',
        { class: 'chart-empty' },
        el('div', { class: 'chart-empty-art', 'aria-hidden': 'true' },
          svgEl('svg', { viewBox: '0 0 120 56', width: '120', height: '56', fill: 'none' },
            svgEl('path', { d: 'M4 44 C18 40 22 26 36 30 S54 44 68 24 S92 12 116 18', stroke: 'var(--accent)', 'stroke-width': '2.5', 'stroke-linecap': 'round', opacity: '0.85' }),
            svgEl('path', { d: 'M4 48 C22 46 36 40 52 42 S84 34 116 36', stroke: 'var(--info)', 'stroke-width': '2', 'stroke-linecap': 'round', 'stroke-dasharray': '4 5', opacity: '0.7' }),
            svgEl('circle', { cx: '36', cy: '30', r: '3', fill: 'var(--accent)' }),
            svgEl('circle', { cx: '68', cy: '24', r: '3', fill: 'var(--accent)' }),
          ),
        ),
        el('strong', {}, t('dashboard.chartEmpty')),
        el('p', {}, t('dashboard.chartEmptyHint')),
      ),
    );
    return;
  }

  const margin = { top: 14, right: 14, bottom: 28, left: width < 480 ? 34 : 42 };
  const plotW = width - margin.left - margin.right;
  const plotH = height - margin.top - margin.bottom;
  const times = history.map((s) => Number(s.t) || 0);
  const t0 = Math.min(...times);
  const t1 = Math.max(...times);
  const span = Math.max(1, t1 - t0);
  const xOf = (t) => {
    if (history.length === 1 || t1 === t0) return margin.left + plotW / 2;
    return margin.left + ((Number(t) - t0) / span) * plotW;
  };
  const yOf = (pct) => margin.top + (1 - clamp(Number(pct) || 0, 0, 100) / 100) * plotH;
  const baseY = margin.top + plotH;

  const id = `chart-${++gradientCounter}`;
  const svg = svgEl('svg', {
    viewBox: `0 0 ${width} ${height}`,
    width: '100%',
    height: String(height),
    role: 'img',
    'aria-label': `${t('dashboard.chartTitle')}: CPU ${fmtPct(history[history.length - 1].cpu_pct)} RAM ${fmtPct(history[history.length - 1].ram_pct)}`,
    class: 'history-chart',
  });
  const defs = svgEl('defs', {},
    svgEl('linearGradient', { id: `${id}-cpu`, x1: '0', y1: '0', x2: '0', y2: '1' },
      svgEl('stop', { offset: '0%', 'stop-color': '#8b5cf6', 'stop-opacity': '0.35' }),
      svgEl('stop', { offset: '100%', 'stop-color': '#8b5cf6', 'stop-opacity': '0' }),
    ),
  );
  svg.appendChild(defs);

  // horizontal grid + y labels
  for (const value of [0, 25, 50, 75, 100]) {
    const y = yOf(value);
    svg.appendChild(svgEl('line', {
      x1: margin.left, x2: width - margin.right, y1: y, y2: y,
      class: value === 0 ? 'chart-grid chart-baseline' : 'chart-grid',
    }));
    svg.appendChild(svgEl('text', {
      x: margin.left - 8, y: y + 3.5, 'text-anchor': 'end', class: 'chart-axis-text',
    }, `${value}%`));
  }

  // x labels: first, middle, last
  const labelIndexes = history.length > 2 ? [0, Math.floor((history.length - 1) / 2), history.length - 1] : history.length === 2 ? [0, 1] : [0];
  labelIndexes.forEach((index, position) => {
    const sample = history[index];
    const x = xOf(sample.t);
    let anchor = 'middle';
    if (history.length > 2 && position === 0) anchor = 'start';
    if (history.length > 2 && position === labelIndexes.length - 1) anchor = 'end';
    svg.appendChild(svgEl('text', {
      x, y: height - 8, 'text-anchor': anchor, class: 'chart-axis-text',
    }, hm(sample.t)));
  });

  const series = [
    { key: 'cpu_pct', css: 'cpu', fill: `${id}-cpu`, area: true },
    { key: 'ram_pct', css: 'ram', area: false },
  ];
  const last = history[history.length - 1];

  for (const s of series) {
    const points = history
      .filter((sample) => sample[s.key] !== null && sample[s.key] !== undefined && Number.isFinite(Number(sample[s.key])))
      .map((sample) => ({ x: xOf(sample.t), y: yOf(sample[s.key]), value: Number(sample[s.key]) }));
    if (!points.length) continue;
    if (s.area && points.length > 1) {
      const areaD = `M ${points[0].x.toFixed(1)} ${baseY.toFixed(1)} ` + points.map((p) => `L ${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' ') + ` L ${points[points.length - 1].x.toFixed(1)} ${baseY.toFixed(1)} Z`;
      svg.appendChild(svgEl('path', { d: areaD, fill: `url(#${s.fill})`, stroke: 'none' }));
    }
    if (points.length > 1) {
      const lineD = 'M ' + points.map((p) => `${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' L ');
      svg.appendChild(svgEl('path', { d: lineD, class: `chart-line ${s.css}` }));
    }
    const lastPoint = points[points.length - 1];
    svg.appendChild(svgEl('circle', { cx: lastPoint.x, cy: lastPoint.y, r: '7', class: `chart-dot-halo ${s.css}` }));
    svg.appendChild(svgEl('circle', { cx: lastPoint.x, cy: lastPoint.y, r: '3.4', class: `chart-dot ${s.css}` }));
    if (points.length === 1) {
      svg.appendChild(svgEl('circle', { cx: lastPoint.x, cy: lastPoint.y, r: '5', class: `chart-dot-halo ${s.css}` }));
    }
  }

  // current values in top right corner of the plot
  if (last) {
    const cpuText = `CPU ${fmtPct(last.cpu_pct)}`;
    const ramText = `RAM ${fmtPct(last.ram_pct)}`;
    const y = margin.top + 4;
    const cpuNode = svgEl('text', { x: width - margin.right, y, 'text-anchor': 'end', class: 'chart-live-label chart-live-cpu' }, cpuText);
    const ramNode = svgEl('text', { x: width - margin.right - (width < 420 ? 78 : 96), y, 'text-anchor': 'end', class: 'chart-live-label chart-live-ram' }, ramText);
    svg.appendChild(ramNode);
    svg.appendChild(cpuNode);
  }

  container.appendChild(svg);
}
