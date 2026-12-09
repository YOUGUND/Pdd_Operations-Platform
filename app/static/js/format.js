/** 金额/数字/环比格式化 */

export function money(fen, compact = false) {
  const y = (fen || 0) / 100;
  if (compact && Math.abs(y) >= 10000) return (y / 10000).toFixed(1) + ' 万';
  return y.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export function yuan(v) {
  return ((v || 0) / 100).toFixed(2);
}

export function num(v) {
  return (v || 0).toLocaleString('zh-CN');
}

export function ymd(d) {
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

export function shortDate(s) {
  return (s || '').slice(5).replace('-', '/');
}

export function deltaClass(d, reverse = false) {
  if (d == null || d === 0) return 'flat';
  const up = reverse ? d < 0 : d > 0;
  return up ? 'up' : 'down';
}

export function deltaText(d) {
  if (d == null) return '—';
  const arrow = d > 0 ? '↑' : d < 0 ? '↓' : '';
  return `${arrow} ${Math.abs(d)}%`;
}

export function monthDefault() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}
