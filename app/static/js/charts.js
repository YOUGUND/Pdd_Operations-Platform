/** 手写 SVG 图表（承接原 lineChart / hBars） */
import { shortDate } from './format.js';

const C = {
  brand: '#0a6ebd',
  blue: '#1ec8e8',
  green: '#1f8f5f',
  amber: '#c48a12',
  grid: '#d5e0ee',
  text: '#5a6f86',
};

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

export function lineChart(series, labels, opts = {}) {
  const W = 720; const H = opts.height || 240; const padL = 44; const padB = 26; const padT = 14;
  const hasRight = series.some((s) => s.axis === 'right');
  const padR = hasRight ? 74 : 14;
  const iw = W - padL - padR; const ih = H - padT - padB;
  const leftSeries = series.filter((s) => s.axis !== 'right');
  const rightSeries = series.filter((s) => s.axis === 'right');
  const maxLeft = Math.max(1, ...leftSeries.flatMap((s) => s.values));
  const maxRight = Math.max(1, ...rightSeries.flatMap((s) => s.values));
  const stepX = labels.length > 1 ? iw / (labels.length - 1) : iw;
  const axisMax = (s) => (s.axis === 'right' ? maxRight : maxLeft);
  const x = (i) => padL + i * stepX;
  const yOf = (v, s) => padT + ih - (v / axisMax(s)) * ih;

  let grid = '';
  for (let i = 0; i <= 4; i++) {
    const gy = padT + (ih / 4) * i;
    grid += `<line x1="${padL}" y1="${gy}" x2="${W - padR}" y2="${gy}" stroke="${C.grid}" stroke-width="1"/>`;
    const lv = maxLeft - (maxLeft / 4) * i;
    grid += `<text x="${padL - 8}" y="${gy + 4}" text-anchor="end" font-size="10" fill="${C.text}">${opts.fmtAxis ? opts.fmtAxis(lv) : Math.round(lv)}</text>`;
    if (hasRight) {
      const rv = maxRight - (maxRight / 4) * i;
      grid += `<text x="${W - padR + 7}" y="${gy + 4}" text-anchor="start" font-size="10" fill="${C.text}">${opts.fmtAxisRight ? opts.fmtAxisRight(rv) : Math.round(rv)}</text>`;
    }
  }

  let paths = '';
  series.forEach((s) => {
    const color = s.color || C.brand;
    const y = (v) => yOf(v, s);
    if (s.bar) {
      const bw = Math.max(3, Math.min(18, stepX * 0.5));
      s.values.forEach((v, i) => {
        const h = (v / axisMax(s)) * ih;
        paths += `<rect x="${x(i) - bw / 2}" y="${padT + ih - h}" width="${bw}" height="${Math.max(0, h)}" rx="3" fill="${color}" opacity=".92"><title>${esc(s.name)} ${labels[i]}: ${opts.fmtTip ? opts.fmtTip(v) : v}</title></rect>`;
      });
    } else {
      const pts = s.values.map((v, i) => `${x(i)},${y(v)}`).join(' ');
      const area = `${padL},${padT + ih} ${pts} ${x(s.values.length - 1)},${padT + ih}`;
      if (s.fill !== false) paths += `<polygon points="${area}" fill="${color}" opacity=".07"/>`;
      paths += `<polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
      s.values.forEach((v, i) => {
        paths += `<circle cx="${x(i)}" cy="${y(v)}" r="3" fill="#fff" stroke="${color}" stroke-width="2"><title>${esc(s.name)} ${labels[i]}: ${opts.fmtTip ? opts.fmtTip(v) : v}</title></circle>`;
      });
    }
  });

  const tickEvery = Math.ceil(labels.length / 8);
  let ticks = '';
  labels.forEach((lb, i) => {
    if (i % tickEvery && i !== labels.length - 1) return;
    ticks += `<text x="${x(i)}" y="${H - 6}" text-anchor="middle" font-size="10" fill="${C.text}">${esc(shortDate(lb))}</text>`;
  });

  const legend = series.map((s) => `<span><i style="background:${s.color || C.brand}"></i>${esc(s.name)}</span>`).join('');
  return `<div class="chart"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${grid}${paths}${ticks}</svg></div><div class="legend">${legend}</div>`;
}

export function hBars(items) {
  const max = Math.max(1, ...items.map((i) => i.value));
  return `<div class="rank">${items.map((it, idx) => `
    <div>
      <div class="rank-row ${idx === 0 ? 'top' : ''}">
        <span class="rank-idx">${idx + 1}</span>
        <span class="rank-name" title="${esc(it.name)}">${esc(it.name)}</span>
        <span class="rank-val">${esc(it.label)}</span>
      </div>
      <div class="rank-bar"><i style="width:${Math.max(2, (it.value / max) * 100)}%; ${it.color ? `background:${it.color}` : ''}"></i></div>
    </div>`).join('')}</div>`;
}

export { C as chartColors };
