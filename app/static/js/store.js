import { reactive } from './vue-api.js';
import { ymd } from './format.js';

export const VIEWS = [
  { id: 'overview', label: '概览' },
  { id: 'roi', label: '今日作战' },
  { id: 'decision', label: '决策中心' },
  { id: 'report', label: '日报 / 周报' },
  { id: 'ad', label: '推广盈亏' },
  { id: 'goods', label: '商品' },
  { id: 'costs', label: '成本与毛利' },
  { id: 'competitors', label: '竞品价格' },
  { id: 'settings', label: '设置' },
];

export const state = reactive({
  user: null,
  view: 'overview',
  days: 7,
  start: null,
  end: null,
  shop: '',
  stores: [],
  demo: false,
  custom: false,
  goodsKw: '',
  costKw: '',
  decStatus: 'pending',
  toast: { msg: '', type: '', show: false },
  modal: { show: false, title: '', html: '' },
  busy: false,
});

let toastTimer = null;

export function toast(msg, type = '') {
  state.toast = { msg, type, show: true };
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { state.toast.show = false; }, 2600);
}

export function queryString() {
  const q = new URLSearchParams();
  if (state.custom && state.start && state.end) {
    q.set('start', state.start);
    q.set('end', state.end);
  } else {
    const end = new Date();
    const start = new Date();
    start.setDate(end.getDate() - (state.days - 1));
    q.set('start', ymd(start));
    q.set('end', ymd(end));
    state.start = ymd(start);
    state.end = ymd(end);
  }
  if (state.shop) q.set('shop', state.shop);
  return q.toString();
}

export function rangeLabel() {
  if (state.view === 'roi') return '昨日对前一天';
  if (state.custom && state.start) return `${state.start} 至 ${state.end}`;
  return `近 ${state.days} 天`;
}

export function parseRoute() {
  const hash = (location.hash || '#/overview').replace(/^#\/?/, '');
  const id = VIEWS.some((v) => v.id === hash) ? hash : 'overview';
  state.view = id;
  return id;
}
