import { reactive } from './vue-api.js';
import { ymd } from './format.js';

/** 导航：决策中枢与推广盈亏合并为「决策与盈亏」 */
export const VIEWS = [
  { id: 'overview', label: '概览', group: '日常' },
  { id: 'roi', label: '今日作战', group: '日常' },
  { id: 'hub', label: '决策与盈亏', group: '日常' },
  { id: 'report', label: '日报 / 周报', group: '日常' },
  { id: 'goods', label: '商品', group: '商品' },
  { id: 'costs', label: '成本与毛利', group: '商品' },
  { id: 'competitors', label: '竞品价格', group: '商品' },
  { id: 'settings', label: '设置', group: '系统' },
];

/** 旧路由兼容 */
const ALIASES = { decision: 'hub', ad: 'hub' };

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
  const raw = (location.hash || '#/overview').replace(/^#\/?/, '');
  const mapped = ALIASES[raw] || raw;
  const id = VIEWS.some((v) => v.id === mapped) ? mapped : 'overview';
  state.view = id;
  if (mapped !== raw && location.hash) {
    location.replace('#/' + mapped);
  }
  return id;
}

export function navGroups() {
  const groups = [];
  let cur = null;
  for (const v of VIEWS) {
    if (!cur || cur.name !== v.group) {
      cur = { name: v.group, items: [] };
      groups.push(cur);
    }
    cur.items.push(v);
  }
  return groups;
}
