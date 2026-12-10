import { ref, computed, inject, onMounted, onUnmounted, watch, nextTick } from '../vue-api.js';
import { api } from '../api.js';
import { state, queryString } from '../store.js';
import { money, yuan, num, deltaClass, deltaText } from '../format.js';
import { lineChart, chartColors } from '../charts.js';
import { useDataLoad } from '../refresh.js';

const KIND_LABEL = { price: '改价', ad_bid: '改推广出价', ad_budget: '改预算', ad_status: '启停推广', stock: '库存' };
const STATUS_LABEL = { pending: '待确认', approved: '已确认', executed: '已执行', rejected: '已驳回', failed: '执行失败', rolled_back: '已回滚' };
const STATUS_TAG = { pending: 'warn', approved: 'brand', executed: 'ok', rejected: 'muted', failed: 'danger', rolled_back: 'muted' };
const RISK_LABEL = { high: '高风险', medium: '中风险', low: '低风险' };
const RISK_TAG = { high: 'danger', medium: 'warn', low: 'ok' };
const EVID_LABEL = {
  price: '当前价', cost: '单件成本', fee: '平台费', margin: '单件毛利', margin_rate: '毛利率',
  floor_price: '保底价', target_price: '目标价', sold: '本期销量', prev: '上期销量',
  sell_days: '可售天数', stock: '库存', competitor: '竞品', their_price: '竞品价', mine: '我方价',
  gap_rate: '价差', drop_rate: '销量变化', plan: '计划', roi: 'ROI', breakeven_roi: '保本 ROI',
  bid: '当前出价', still_below_floor: '仍低于保底线', margin_after: '调后毛利率',
};
const MONEY_KEYS = new Set(['price', 'cost', 'fee', 'margin', 'floor_price', 'target_price', 'their_price', 'mine', 'bid', 'per_order_delta', 'cost_saving_est']);

function formatEvidence(ev) {
  if (!ev || !Object.keys(ev).length) return [];
  return Object.entries(ev).map(([k, v]) => {
    let text;
    if (v === true) text = '是';
    else if (v === false) text = '否';
    else if (MONEY_KEYS.has(k) && typeof v === 'number') text = yuan(v) + ' 元';
    else if (k.endsWith('_rate') && typeof v === 'number') text = v + '%';
    else if (Array.isArray(v)) text = v.join(' / ');
    else if (typeof v === 'object') text = JSON.stringify(v);
    else text = String(v);
    return { k: EVID_LABEL[k] || k, text };
  });
}

function statusClass(s) {
  if (s === 'loss') return 'danger';
  if (s === 'thin' || s === 'edge') return 'warn';
  if (s === 'profit') return 'ok';
  return 'muted';
}

export default {
  name: 'HubView',
  setup() {
    const toast = inject('toast');
    const openModal = inject('openModal');
    const closeModal = inject('closeModal');
    const loading = ref(true);
    const refreshing = ref(false);
    const ad = ref(null);
    const decision = ref(null);
    const execs = ref([]);
    const tab = ref('loss');
    const trendHtml = ref('');
    /* vue-bits Carousel tilt；vb-frame 拉满决策待办宽度，卡片随容器测量 */
    const CAR_GAP = 16;
    const CAR_H = 260;
    const carouselIndex = ref(0);
    const dragOff = ref(0);
    const dragging = ref(false);
    const frameEl = ref(null);
    const cardW = ref(0);

    async function load({ soft = false } = {}) {
      if (soft && (ad.value || decision.value)) refreshing.value = true;
      else loading.value = true;
      try {
        const [a, d, e] = await Promise.all([
          api('/api/ad?' + queryString()),
          api('/api/decision?status=' + (state.decStatus || 'pending')),
          api('/api/executions?limit=20'),
        ]);
        ad.value = a;
        decision.value = d;
        execs.value = e.rows || [];
        const n = (d.rows || []).length;
        if (carouselIndex.value >= n) carouselIndex.value = Math.max(0, n - 1);
        if (!soft) carouselIndex.value = 0;
        dragOff.value = 0;
        if (!soft || !tab.value) {
          if (a.buckets?.loss?.length) tab.value = 'loss';
          else if (a.buckets?.thin?.length) tab.value = 'thin';
          else if (a.buckets?.profit?.length) tab.value = 'profit';
          else tab.value = 'all';
        }
        const trend = a.trend || [];
        trendHtml.value = lineChart(
          [
            { name: '净ROI', color: chartColors.brand, values: trend.map((x) => x.roi) },
            { name: '花费(元)', color: chartColors.blue, values: trend.map((x) => x.ad_cost / 100), axis: 'right', bar: true },
          ],
          trend.map((x) => x.date),
          { fmtAxis: (v) => v.toFixed(1), fmtAxisRight: (v) => (v >= 10000 ? (v / 10000).toFixed(0) + '万' : Math.round(v)), fmtTip: (v) => +v.toFixed(2) },
        );
      } catch (err) {
        toast(err.message || String(err), 'error');
      } finally {
        loading.value = false;
        refreshing.value = false;
        await nextTick();
        measureFrame();
      }
    }

    useDataLoad(load);

    const headline = computed(() => {
      const p = ad.value?.pnl;
      if (!p) return '加载盈亏与决策…';
      const profit = p.est_profit_total || 0;
      const lossN = p.loss_count || 0;
      const pending = decision.value?.summary?.pending || 0;
      if (profit < 0) {
        return `推广后净贡献 ${money(profit, true)} 元，有 ${lossN} 条在亏钱` + (pending ? `，另有 ${pending} 条决策待确认` : '');
      }
      if (lossN > 0) {
        return `整体贡献 ${money(profit, true)} 元，但仍有 ${lossN} 条亏钱链接要先处理` + (pending ? `；${pending} 条决策待确认` : '');
      }
      return `推广后净贡献 ${money(profit, true)} 元，暂无明显亏钱条` + (pending ? `；有 ${pending} 条决策可确认` : '');
    });

    const cards = computed(() => decision.value?.rows || []);
    const cardH = CAR_H;
    const span = computed(() => (cardW.value || 1) + CAR_GAP);
    const position = computed(() => carouselIndex.value - dragOff.value);
    const viewportStyle = computed(() => ({
      height: `${cardH}px`,
      perspective: '1000px',
    }));

    function clamp(v, lo, hi) {
      return Math.min(hi, Math.max(lo, v));
    }

    function measureFrame() {
      const el = frameEl.value;
      if (!el) return;
      const cs = getComputedStyle(el);
      const pad = (parseFloat(cs.paddingLeft) || 0) + (parseFloat(cs.paddingRight) || 0);
      cardW.value = Math.max(200, Math.round(el.clientWidth - pad));
    }

    function slideStyle(i) {
      const w = cardW.value || 200;
      const offset = i - position.value;
      const distance = Math.abs(offset);
      const near = Math.min(distance, 1);
      const x = offset * span.value;
      const visible = distance < 1.001;
      return {
        width: `${w}px`,
        height: `${cardH}px`,
        transform: `translate3d(${x}px, 0, 0) rotateY(${-clamp(offset, -1, 1) * 90}deg)`,
        opacity: visible ? 1 : 0,
        visibility: visible ? 'visible' : 'hidden',
        zIndex: 10 - Math.min(9, Math.round(distance * 2)),
        transition: dragging.value
          ? 'none'
          : 'transform .55s cubic-bezier(.22, 1, .36, 1), opacity .35s ease',
        pointerEvents: distance < 0.35 ? 'auto' : 'none',
        '--vb-focus': 1 - near * near * (3 - 2 * near),
      };
    }

    function goCarousel(delta) {
      const n = cards.value.length;
      if (n < 2) return;
      carouselIndex.value = Math.max(0, Math.min(n - 1, carouselIndex.value + delta));
      dragOff.value = 0;
    }

    function setCarousel(i) {
      carouselIndex.value = i;
      dragOff.value = 0;
    }

    function onCarouselDown(e) {
      if (e.target.closest('button, a, .vb-dot, .dc-ctrl')) return;
      if (cards.value.length < 2) return;
      measureFrame();
      const sx = e.clientX;
      dragging.value = true;
      dragOff.value = 0;
      function move(ev) {
        dragOff.value = clamp((ev.clientX - sx) / span.value, -1.15, 1.15);
      }
      function up() {
        window.removeEventListener('pointermove', move);
        window.removeEventListener('pointerup', up);
        dragging.value = false;
        const d = dragOff.value;
        dragOff.value = 0;
        if (d < -0.22) goCarousel(1);
        else if (d > 0.22) goCarousel(-1);
      }
      window.addEventListener('pointermove', move);
      window.addEventListener('pointerup', up);
    }

    onMounted(() => {
      measureFrame();
      window.addEventListener('resize', measureFrame);
    });
    onUnmounted(() => {
      window.removeEventListener('resize', measureFrame);
    });
    watch(frameEl, (el, _, onCleanup) => {
      if (!el || typeof ResizeObserver === 'undefined') return;
      const obs = new ResizeObserver(() => measureFrame());
      obs.observe(el);
      measureFrame();
      onCleanup(() => obs.disconnect());
    });

    function rowsForTab() {
      if (!ad.value) return [];
      if (tab.value === 'all') return ad.value.plans || [];
      return (ad.value.buckets && ad.value.buckets[tab.value]) || [];
    }

    async function generate() {
      try {
        const r = await api('/api/decision/generate', { method: 'POST', body: JSON.stringify({ days: 7 }) });
        toast(`新增 ${r.created} 条、更新 ${r.updated} 条建议`, 'ok');
        await load({ soft: true });
      } catch (e) { toast(e.message, 'error'); }
    }

    function setStatus(s) {
      if (state.decStatus === s) return;
      state.decStatus = s;
      carouselIndex.value = 0;
      dragOff.value = 0;
      load({ soft: true });
    }

    async function reject(id) {
      const reason = prompt('驳回原因（可留空）：');
      if (reason === null) return;
      try {
        await api('/api/decision/reject', { method: 'POST', body: JSON.stringify({ id, note: reason }) });
        toast('已驳回', 'ok');
        await load({ soft: true });
      } catch (e) { toast(e.message, 'error'); }
    }

    async function rollback(id) {
      if (!confirm('回滚会把价格/出价改回执行前的值，确定？')) return;
      try {
        const r = await api('/api/decision/rollback', { method: 'POST', body: JSON.stringify({ execution_id: id }) });
        toast(r.message, 'ok');
        await load({ soft: true });
      } catch (e) { toast(e.message, 'error'); }
    }

    async function doExecute(id, mode) {
      try {
        const r = await api('/api/decision/execute', { method: 'POST', body: JSON.stringify({ id, mode }) });
        closeModal();
        toast(r.message, 'ok');
        await load({ soft: true });
      } catch (e) { toast(e.message, 'error'); }
    }

    async function openProposal(id) {
      let d;
      try {
        d = await api('/api/decision/preview?id=' + id);
      } catch (e) {
        toast(e.message, 'error');
        return;
      }
      const p = d.proposal;
      const canLive = d.mode === 'live';
      const evid = formatEvidence(p.evidence);
      openModal({
        title: `${KIND_LABEL[p.kind] || p.kind} · ${p.target_name}`,
        content: {
          type: 'proposal',
          d, p, canLive, evid,
          onDry: () => doExecute(id, 'dry_run'),
          onLive: () => {
            if (!confirm('确认真实执行？会直接改线上，改前值已记录，可回滚。')) return;
            doExecute(id, 'live');
          },
          onAi: async () => {
            try {
              await api('/api/llm/explain', { method: 'POST', body: JSON.stringify({ id }) });
              toast('已生成解读', 'ok');
              openProposal(id);
            } catch (e) { toast(e.message, 'error'); }
          },
        },
      });
    }

    return {
      loading, refreshing, ad, decision, execs, tab, trendHtml, headline, state,
      KIND_LABEL, STATUS_LABEL, STATUS_TAG, RISK_LABEL, RISK_TAG,
      money, yuan, num, deltaClass, deltaText, statusClass,
      rowsForTab, generate, setStatus, reject, rollback, openProposal,
      cards, carouselIndex, cardW, frameEl, viewportStyle, slideStyle, onCarouselDown, goCarousel, setCarousel,
    };
  },
  template: `
  <div v-if="loading && !ad" class="card"><div class="empty">加载决策与盈亏…</div></div>
  <template v-else-if="ad && decision">
    <div class="hub-hero fade-enter">
      <div class="hub-hero-main">
        <div class="eyebrow">Enterprise Decision Desk</div>
        <h2 class="blur-title">决策与盈亏</h2>
        <p class="lead">{{ headline }}</p>
        <div class="hero-stats">
          <span class="tag" :class="decision.summary.mode === 'live' ? 'danger' : 'ok'">
            {{ decision.summary.mode === 'live' ? '真实执行' : '模拟模式' }}
          </span>
          <span class="hero-pill brand">待确认 <b>{{ num(decision.summary.pending) }}</b></span>
          <span class="hero-pill loss">亏钱 <b>{{ num(ad.pnl?.loss_count) }}</b></span>
          <span v-if="refreshing" class="muted small">更新中…</span>
        </div>
      </div>
      <div class="hub-hero-aside">
        <div class="story-card" :class="(ad.pnl?.est_profit_total||0) >= 0 ? 'tone-ok' : 'tone-danger'">
          <div class="label">推广后净贡献</div>
          <div class="value" :style="{color: (ad.pnl?.est_profit_total||0) >= 0 ? 'var(--ok)' : 'var(--danger)'}">{{ money(ad.pnl?.est_profit_total || 0, true) }}</div>
          <div class="hint">货本毛利 − 推广花费</div>
        </div>
        <div class="story-card">
          <div class="label">净投产 ROI</div>
          <div class="value" :class="Number(ad.summary?.roi||0) >= 2 ? 'text-success' : 'text-warning'">{{ Number(ad.summary?.roi || 0).toFixed(2) }}</div>
          <div class="hint"><span class="delta" :class="deltaClass(ad.compare?.roi?.delta)">{{ deltaText(ad.compare?.roi?.delta) }}</span> 较上期</div>
        </div>
        <div class="story-card">
          <div class="label">推广花费</div>
          <div class="value">{{ money(ad.summary?.cost, true) }}</div>
          <div class="hint"><span class="delta" :class="deltaClass(ad.compare?.ad_cost?.delta)">{{ deltaText(ad.compare?.ad_cost?.delta) }}</span> 较上期</div>
        </div>
        <div class="story-card">
          <div class="label">净成交额</div>
          <div class="value">{{ money(ad.summary?.gmv, true) }}</div>
          <div class="hint">{{ ad.gmv_basis_label || '已扣退款' }}</div>
        </div>
      </div>
    </div>

    <div class="grid hub fade-enter">
      <div class="card">
        <div class="card-head">
          <h3>盈亏分桶 · 先看亏钱</h3>
          <div class="jelly-radio" role="tablist" aria-label="盈亏分桶">
            <button type="button" class="jelly-chip" :class="{ on: tab==='loss' }" @click="tab='loss'">亏钱 {{ ad.pnl?.loss_count || 0 }}</button>
            <button type="button" class="jelly-chip" :class="{ on: tab==='thin' }" @click="tab='thin'">贴保本 {{ ad.pnl?.thin_count || 0 }}</button>
            <button type="button" class="jelly-chip" :class="{ on: tab==='profit' }" @click="tab='profit'">赚钱 {{ ad.pnl?.profit_count || 0 }}</button>
            <button type="button" class="jelly-chip" :class="{ on: tab==='no_cost' }" @click="tab='no_cost'">缺成本 {{ ad.pnl?.no_cost_count || 0 }}</button>
            <button type="button" class="jelly-chip" :class="{ on: tab==='all' }" @click="tab='all'">全部</button>
          </div>
        </div>
        <div class="alert alert-info" style="margin-bottom:10px">按本地保本 ROI 分桶。推广后贡献 = 货本毛利 − 花费；负数就是真亏。</div>
        <div class="table-wrap"><table>
          <thead><tr>
            <th>状态</th><th>商品 / 计划</th>
            <th class="num">花费</th><th class="num">净成交</th><th class="num">净ROI</th>
            <th class="num">保本</th><th class="num">推广后贡献</th>
          </tr></thead>
          <tbody>
            <tr v-if="!rowsForTab().length"><td colspan="7" class="empty">这一档没有数据</td></tr>
            <tr v-for="p in rowsForTab()" :key="(p.plan_id||'') + (p.plan_name||'')"
                :class="p.status === 'loss' ? 'pnl-row-loss' : (p.status === 'profit' ? 'pnl-row-profit' : '')">
              <td><span class="badge" :class="statusClass(p.status)==='danger'?'badge-error':statusClass(p.status)==='ok'?'badge-success':statusClass(p.status)==='warn'?'badge-warning':'badge-ghost'">{{ p.status_label }}</span></td>
              <td>
                {{ p.plan_name || '未命名' }}
                <div class="muted small">ID {{ p.goods_id || '—' }}<span v-if="p.cost_sku || p.code_name || p.goods_sn"> · {{ p.cost_sku || p.code_name || p.goods_sn }}</span><span v-if="p.cost_source==='order_mix'" class="tag ok" style="margin-left:6px">订单规格</span></div>
              </td>
              <td class="num">{{ money(p.cost) }}</td>
              <td class="num">{{ money(p.gmv) }}</td>
              <td class="num"><b>{{ Number(p.roi||0).toFixed(2) }}</b></td>
              <td class="num">{{ p.breakeven_roi == null ? '—' : p.breakeven_roi }}</td>
              <td class="num" :style="{color: (p.est_profit||0) >= 0 ? 'var(--ok)' : 'var(--danger)', fontWeight: 700}">
                {{ p.est_profit == null ? '—' : money(p.est_profit) }}
              </td>
            </tr>
          </tbody>
        </table></div>
      </div>

      <div class="card">
        <div class="card-head">
          <h3>决策待办</h3>
          <div class="filters">
            <span class="muted small">{{ decision.summary.used_today }}/{{ decision.summary.daily_limit }} 今日已执行</span>
            <button type="button" class="btn sm" @click="generate">生成建议</button>
          </div>
        </div>
        <div class="jelly-radio" style="margin-bottom:14px" role="tablist" aria-label="决策状态">
          <button type="button" class="jelly-chip" :class="{ on: state.decStatus === 'pending' }" @click="setStatus('pending')">待确认 {{ decision.summary.pending }}</button>
          <button type="button" class="jelly-chip" :class="{ on: state.decStatus === 'executed' }" @click="setStatus('executed')">已执行</button>
          <button type="button" class="jelly-chip" :class="{ on: state.decStatus === 'rejected' }" @click="setStatus('rejected')">已驳回</button>
          <button type="button" class="jelly-chip" :class="{ on: state.decStatus === 'all' }" @click="setStatus('all')">全部</button>
        </div>

        <div v-if="!cards.length" class="empty">没有待处理建议</div>
        <div v-else class="vb-carousel">
          <div class="vb-frame" ref="frameEl" @pointerdown="onCarouselDown">
            <div class="vb-viewport" :style="viewportStyle">
              <div
                v-for="(p, i) in cards"
                :key="p.id"
                class="vb-slide"
                :class="{ on: i === carouselIndex }"
                :style="slideStyle(i)"
              >
                <div class="vb-tile decision-card">
                  <div class="top">
                    <div>
                      <span class="tag" :class="RISK_TAG[p.risk]" style="margin-right:6px">{{ RISK_LABEL[p.risk] }}</span>
                      <span class="tag muted">{{ KIND_LABEL[p.kind] || p.kind }}</span>
                      <div class="title" style="margin-top:8px">{{ p.target_name }}</div>
                      <div class="meta">{{ p.shop_name || '' }} · <span class="tag" :class="STATUS_TAG[p.status] || 'muted'">{{ STATUS_LABEL[p.status] || p.status }}</span></div>
                    </div>
                  </div>
                  <div class="delta-line">{{ yuan(p.current_value) }} → <b>{{ yuan(p.suggested_value) }}</b></div>
                  <div class="reason">{{ p.reason }}</div>
                  <div class="actions">
                    <button type="button" class="btn sm ghost" @click.stop="openProposal(p.id)">详情</button>
                    <button v-if="p.status === 'pending'" type="button" class="btn sm ghost danger" @click.stop="reject(p.id)">驳回</button>
                    <button v-if="['pending','approved'].includes(p.status)" type="button" class="btn sm primary" @click.stop="openProposal(p.id)">确认</button>
                  </div>
                </div>
              </div>
            </div>
            <div class="vb-foot">
              <button type="button" class="dc-ctrl" :disabled="carouselIndex <= 0" @click.stop="goCarousel(-1)">‹</button>
              <div class="vb-dots">
                <button v-for="(c, i) in cards.slice(0, 12)" :key="c.id" type="button" class="vb-dot"
                  :class="{ on: i === carouselIndex }" @click.stop="setCarousel(i)"></button>
                <span v-if="cards.length > 12" class="muted small">+{{ cards.length - 12 }}</span>
              </div>
              <button type="button" class="dc-ctrl" :disabled="carouselIndex >= cards.length - 1" @click.stop="goCarousel(1)">›</button>
            </div>
          </div>
          <p class="muted small dc-hint">左右拖拽切换 · 共 {{ cards.length }} 条</p>
        </div>
      </div>
    </div>

    <div class="grid two fade-enter">
      <div class="card">
        <div class="card-head"><h3>净 ROI 与花费趋势</h3></div>
        <div v-html="trendHtml"></div>
      </div>
      <div class="card">
        <div class="card-head"><h3>动作提示</h3></div>
        <div v-if="!(ad.suggestions||[]).length" class="empty">按保本线看，暂无紧急动作</div>
        <div v-else class="alert-list">
          <div v-for="x in ad.suggestions" :key="x.plan + x.text" class="alert-item" :class="x.type === 'good' ? 'info' : x.type">
            <span class="dot"></span>
            <div><div class="alert-title">{{ x.plan }}</div><div class="alert-detail">{{ x.text }}</div></div>
          </div>
        </div>
      </div>
    </div>

    <div class="card fade-enter">
      <div class="card-head"><h3>最近执行</h3><span class="muted small">改前值已留档，可回滚</span></div>
      <div class="table-wrap"><table>
        <thead><tr><th>时间</th><th>对象</th><th class="num">改前 → 改后</th><th>模式</th><th>结果</th><th></th></tr></thead>
        <tbody>
          <tr v-if="!execs.length"><td colspan="6" class="empty">还没有执行记录</td></tr>
          <tr v-for="e in execs" :key="e.id">
            <td class="muted">{{ (e.created_at || '').replace('T', ' ') }}</td>
            <td>{{ e.target_name || e.action }}</td>
            <td class="num">{{ yuan(e.before_value) }} → {{ yuan(e.after_value) }}</td>
            <td><span class="tag" :class="e.dry_run ? 'muted' : 'brand'">{{ e.dry_run ? '模拟' : '真实' }}</span></td>
            <td><span class="tag" :class="e.status === 'success' ? 'ok' : 'danger'">{{ e.status === 'success' ? '成功' : '失败' }}</span></td>
            <td style="text-align:right">
              <span v-if="e.rolled_back_at" class="tag muted">已回滚</span>
              <button v-else-if="!String(e.action).endsWith('_rollback')" type="button" class="btn sm ghost" @click="rollback(e.id)">回滚</button>
            </td>
          </tr>
        </tbody>
      </table></div>
    </div>
  </template>`,
};
