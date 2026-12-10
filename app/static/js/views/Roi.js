import { ref, computed, inject } from '../vue-api.js';
import { api } from '../api.js';
import { state } from '../store.js';
import { money, num, deltaClass, deltaText } from '../format.js';
import { useDataLoad } from '../refresh.js';

const BUCKETS = [
  { id: 'tighten', title: '先收', tone: 'danger', short: '提高投产或停投', hint: '毛利不够。提高目标投产比，或直接停投。' },
  { id: 'scale', title: '加大投产', tone: 'ok', short: '调低投产换量', hint: '爆款，毛利和库存都够。把目标投产比调低来换量。' },
  { id: 'hold', title: '爆款先守', tone: 'warn', short: '先别加投', hint: '是爆款，但先补货或先守利润，先别加投。' },
  { id: 'drop', title: '真掉量', tone: 'danger', short: '先查原因', hint: '比前一天少，近 7 天也在掉。先查原因。' },
  { id: 'watch', title: '先观察', tone: 'warn', short: '投产先别动', hint: '只比前一天少，近 7 天还正常。投产先别动。' },
];

function sparkline(trend) {
  if (!trend || !trend.length) return '<div class="muted small">暂无推广趋势</div>';
  const W = 168; const H = 64; const pad = 4;
  const series = [
    { key: 'click', color: '#3d6fd8' },
    { key: 'gmv', color: '#c48a1a' },
    { key: 'roi', color: '#c43b28' },
    { key: 'cost', color: '#7c5cbf' },
  ];
  let paths = '';
  series.forEach((s) => {
    const vals = trend.map((x) => Number(x[s.key]) || 0);
    const max = Math.max(...vals, 1e-9);
    const pts = vals.map((v, i) => {
      const x = pad + (i / Math.max(vals.length - 1, 1)) * (W - pad * 2);
      const y = H - pad - (v / max) * (H - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
    paths += `<polyline points="${pts}" fill="none" stroke="${s.color}" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" opacity=".9"/>`;
  });
  return `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${paths}</svg>`;
}

export default {
  name: 'RoiView',
  setup() {
    const toast = inject('toast');
    const loading = ref(true);
    const err = ref('');
    const board = ref(null);
    const today = ref(null);
    const advice = ref(null);
    const workflowNote = ref('');
    const busyAdvise = ref(false);
    const busyFlow = ref(false);
    const busyDaily = ref(false);

    const shopQ = () => {
      const q = new URLSearchParams();
      if (state.shop) q.set('shop', state.shop);
      return q;
    };

    async function load({ soft = false } = {}) {
      if (!soft || !board.value) loading.value = true;
      err.value = '';
      try {
        const q = shopQ();
        const [d, t] = await Promise.all([
          api('/api/roi-board?' + q.toString()),
          api('/api/ops/today?' + q.toString()),
        ]);
        board.value = d;
        today.value = t;
      } catch (e) {
        err.value = e.message;
        toast(e.message, 'error');
      } finally {
        loading.value = false;
      }
    }

    const bucketRows = computed(() => {
      const rows = board.value?.rows || [];
      return BUCKETS.map((b) => ({ ...b, rows: rows.filter((r) => r.bucket === b.id) }));
    });

    const statusLine = computed(() => {
      const d = board.value;
      if (!d) return '';
      const c = d.counts || {};
      return `昨日成交 ${money(d.totals.net, true)} 元 / ${num(d.totals.qty)} 件 · 先收 ${c.tighten || 0} · 可加投 ${c.scale || 0} · 掉量 ${c.drop || 0}`;
    });

    function jump(id) {
      document.getElementById('bucket-' + id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    async function runAdvise() {
      busyAdvise.value = true;
      try {
        const body = {};
        if (state.shop) body.shop = state.shop;
        advice.value = await api('/api/roi-board/advise', { method: 'POST', body: JSON.stringify(body) });
        const src = advice.value.source || '';
        toast(src.startsWith('agent') ? 'Agent 建议已生成' : '已生成规则建议', 'ok');
      } catch (e) {
        toast(e.message, 'error');
      } finally {
        busyAdvise.value = false;
      }
    }

    async function runWorkflow() {
      busyFlow.value = true;
      workflowNote.value = '导出中…';
      try {
        const body = { with_agent: true, save: true };
        if (state.shop) body.shop = state.shop;
        const r = await api('/api/workflow/run', { method: 'POST', body: JSON.stringify(body) });
        workflowNote.value = `交付已落盘：${(r.paths || {}).latest_md || (r.paths || {}).md || '—'}`;
        if (r.pack) {
          advice.value = {
            source: r.advice_source,
            summary: r.pack.client_summary,
            week_focus: r.pack.week_focus,
            search_vs_scene: r.pack.search_vs_scene,
            priority: r.pack.priority,
            watchouts: r.pack.watchouts,
          };
        }
        toast('交付件已导出', 'ok');
      } catch (e) {
        workflowNote.value = e.message;
        toast(e.message, 'error');
      } finally {
        busyFlow.value = false;
      }
    }

    async function runDaily() {
      busyDaily.value = true;
      workflowNote.value = '核算 → 规则 → Agent → 交付…';
      try {
        const body = { with_agent: true, rules: true, save: true, sync: false };
        if (state.shop) body.shop = state.shop;
        const r = await api('/api/ops/daily', { method: 'POST', body: JSON.stringify(body) });
        const steps = (r.steps || []).map((s) => s.id).join(' · ');
        workflowNote.value = `步骤 ${steps} · ${(r.paths || {}).latest_md || '—'}`;
        if (r.pack) {
          advice.value = {
            source: r.advice_source,
            summary: r.pack.client_summary,
            week_focus: r.pack.week_focus,
            search_vs_scene: r.pack.search_vs_scene,
            priority: r.pack.priority,
            watchouts: r.pack.watchouts,
          };
        }
        toast('日闭环完成', 'ok');
        await load();
      } catch (e) {
        workflowNote.value = e.message;
        toast(e.message, 'error');
      } finally {
        busyDaily.value = false;
      }
    }

    useDataLoad(load);
    return {
      loading, err, board, today, advice, workflowNote, BUCKETS, bucketRows, statusLine,
      busyAdvise, busyFlow, busyDaily,
      money, num, deltaClass, deltaText, sparkline, jump,
      runAdvise, runWorkflow, runDaily, load,
    };
  },
  template: `
  <div v-if="loading && !board" class="card"><div class="empty">加载中…</div></div>
  <div v-else-if="err" class="card"><div class="empty">加载失败：{{ err }}</div></div>
  <template v-else-if="board">
    <div v-if="!board.synced" class="alert-item danger">
      <span class="dot"></span>
      <div>
        <div class="alert-title">{{ board.as_of }} 的订单可能还没同步</div>
        <div class="alert-detail">昨日 {{ num(board.health.as_of_orders) }} 单，前 7 天日均 {{ board.health.avg_orders }} 单。先点右上角「同步数据」。</div>
      </div>
    </div>

    <section class="war-hero">
      <div class="brand-line">中极圆 · 今日作战</div>
      <p class="status-line">{{ statusLine }} · 对比 {{ board.prev_day }}</p>
      <div class="cta-row">
        <button class="btn primary" :disabled="busyDaily" @click="runDaily">{{ busyDaily ? '闭环运行中…' : '跑完整日闭环' }}</button>
        <button class="btn" :disabled="busyAdvise" @click="runAdvise">{{ busyAdvise ? 'Agent 思考中…' : '生成 Agent 建议' }}</button>
        <button class="btn" :disabled="busyFlow" @click="runWorkflow">{{ busyFlow ? '导出中…' : '顾问交付导出' }}</button>
        <span class="muted small">数字以规则为准；改投产去推广后台</span>
      </div>
      <p v-if="workflowNote" class="note" style="margin-top:14px">{{ workflowNote }}</p>
    </section>

    <div class="card" v-if="advice">
      <div class="card-head">
        <h3>运营 Agent 建议</h3>
        <span class="tag" :class="(advice.source || '').startsWith('agent') ? 'ok' : 'muted'">{{ (advice.source || '').startsWith('agent') ? (advice.source === 'agent+rag' ? 'Agent+RAG' : 'Agent') : (advice.source === 'rules_fallback' ? '规则回退' : '规则建议') }}</span>
      </div>
      <div class="kpi-sub" style="margin-bottom:8px"><span>{{ advice.summary }}</span></div>
      <div class="roi-metrics">
        <span>本周 <b>{{ advice.week_focus || '—' }}</b></span>
        <span>搜索/场景 <b>{{ advice.search_vs_scene || '—' }}</b></span>
      </div>
      <p v-if="advice.rag?.titles?.length" class="note" style="margin-top:8px">方法库引用：{{ advice.rag.titles.join('；') }}</p>
      <ul v-if="advice.watchouts?.length" class="small" style="margin:8px 0 0;padding-left:18px;color:var(--warn)">
        <li v-for="w in advice.watchouts" :key="w">{{ w }}</li>
      </ul>
      <div class="roi-list" style="margin-top:12px" v-if="advice.priority?.length">
        <div class="roi-row" v-for="p in advice.priority" :key="p.rank + (p.goods||'')">
          <div class="roi-top">
            <div>
              <div class="roi-name">{{ p.rank }}. {{ p.goods }}</div>
              <div class="muted small">{{ p.shop }} · {{ p.bucket }}</div>
            </div>
            <b>{{ p.action }}{{ p.target_roi != null ? ' · ' + Number(p.target_roi).toFixed(2) : '' }}</b>
          </div>
          <div class="roi-advice"><div>{{ p.why }}</div><div class="path">{{ p.path }}</div></div>
        </div>
      </div>
      <div v-else class="empty">今天没有优先动作</div>
    </div>

    <div class="card" v-if="today">
      <div class="card-head">
        <h3>今日动作（统一清单）</h3>
        <span class="muted small">共 {{ today.counts.total }} · 可 API 执行 {{ today.counts.executable }} · 投产 {{ today.counts.roi }}</span>
      </div>
      <div v-for="b in today.blockers" :key="b.code" class="alert-item" :class="b.level === 'high' ? 'danger' : 'warn'" style="margin-bottom:8px">
        <span class="dot"></span>
        <div><div class="alert-title">{{ b.code }}</div><div class="alert-detail">{{ b.message }}</div></div>
      </div>
      <div class="roi-list">
        <div class="roi-row" v-for="a in today.actions.slice(0,12)" :key="a.id">
          <div class="roi-top">
            <div>
              <div class="roi-name">{{ a.goods || a.kind }}</div>
              <div class="muted small">{{ a.shop }} · {{ a.source }} · {{ a.kind }}
                <span class="tag" :class="a.api_ready ? 'ok' : 'muted'">{{ a.api_ready ? '可执行' : '需后台' }}</span>
              </div>
            </div>
            <b>{{ a.suggested != null ? a.suggested : (a.bucket || '') }}</b>
          </div>
          <div class="roi-advice">
            <div>{{ a.summary }}</div>
            <div class="path" v-if="a.proposal_id"><a href="#/hub">去决策与盈亏 #{{ a.proposal_id }}</a></div>
            <div class="path" v-else-if="a.path">{{ a.path }}</div>
          </div>
        </div>
        <div v-if="!today.actions.length" class="empty">今天没有动作</div>
      </div>
    </div>

    <div class="grid kpi">
      <div v-for="b in BUCKETS" :key="b.id" class="kpi-card jump" :class="'tone-' + b.tone" @click="jump(b.id)">
        <div class="kpi-label">{{ b.title }}</div>
        <div class="kpi-value">{{ num((board.counts || {})[b.id] || 0) }}<span class="unit">个</span></div>
        <div class="kpi-sub"><span>{{ b.short }}</span></div>
      </div>
    </div>

    <div class="card">
      <div class="card-head">
        <h3>各店投放明细</h3>
        <span class="muted small">昨日对前一天 · 近 30 天趋势</span>
      </div>
      <div v-if="!(board.store_panels && board.store_panels.length)" class="empty">还没有店铺明细</div>
      <div v-else class="store-matrix">
        <table class="matrix">
          <thead><tr>
            <th class="col">店铺信息</th><th class="col">近30天趋势</th><th class="col">店铺 ROI</th>
            <th class="col">广告消耗 & 成交</th><th class="col">投放分析</th><th class="col">流量转化</th>
          </tr></thead>
          <tbody>
            <tr v-for="p in board.store_panels" :key="p.shop">
              <td class="col">
                <div class="shop-title">{{ p.shop }}</div>
                <div class="sub">成交 {{ money(p.net, true) }} 元
                  <span class="delta" :class="deltaClass(p.net_delta)">{{ deltaText(p.net_delta) }}</span>
                </div>
                <div class="chip-row">
                  <span v-if="p.info?.plans" class="chip">计划 {{ p.info.plans }}</span>
                  <span v-if="p.info?.loss_plans" class="chip danger">亏损计划 {{ p.info.loss_plans }}</span>
                  <span v-if="p.info?.tighten" class="chip danger">先收 {{ p.info.tighten }}</span>
                  <span v-if="p.info?.scale" class="chip ok">可加投 {{ p.info.scale }}</span>
                </div>
              </td>
              <td class="col" v-html="sparkline(p.trend)"></td>
              <td class="col">
                <div class="metric"><div class="label">全店 ROI</div>
                  <div class="value">{{ p.roi?.value == null ? '—' : Number(p.roi.value).toFixed(2) }}
                    <span class="delta" :class="deltaClass(p.roi?.delta)">{{ deltaText(p.roi?.delta) }}</span></div>
                  <div class="sub">保本 {{ p.roi?.breakeven == null ? '—' : Number(p.roi.breakeven).toFixed(2) }}</div>
                </div>
              </td>
              <td class="col">
                <div class="metric"><div class="label">广告消耗</div>
                  <div class="value">¥{{ money(p.spend?.cost) }}
                    <span class="delta" :class="deltaClass(p.spend?.cost_delta, true)">{{ deltaText(p.spend?.cost_delta) }}</span></div></div>
                <div class="metric"><div class="label">广告成交</div>
                  <div class="value sm">¥{{ money(p.spend?.gmv) }}</div></div>
              </td>
              <td class="col">
                <div class="metric"><div class="label">有消耗计划</div><div class="value sm">{{ num(p.delivery?.plans) }}</div></div>
                <div class="metric"><div class="label">亏损计划</div><div class="value sm">{{ num(p.delivery?.loss_plans) }}</div></div>
              </td>
              <td class="col">
                <div class="metric"><div class="label">展示</div><div class="value sm">{{ num(p.traffic?.impression) }}</div></div>
                <div class="metric"><div class="label">点击 / CTR</div>
                  <div class="value sm">{{ num(p.traffic?.click) }} · {{ p.traffic?.ctr == null ? '—' : p.traffic.ctr.toFixed(2) + '%' }}</div></div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <template v-if="board.synced">
      <div v-for="b in bucketRows" :key="b.id" class="card bucket" :class="'tone-' + b.tone" :id="'bucket-' + b.id">
        <div class="card-head">
          <h3>{{ b.title }}</h3>
          <span class="tag" :class="b.tone === 'ok' ? 'ok' : b.tone">{{ b.rows.length }} 个</span>
        </div>
        <p class="note" style="margin-bottom:12px">{{ b.hint }}</p>
        <div v-if="!b.rows.length" class="empty">这一档没有商品</div>
        <div v-else class="roi-list">
          <div class="roi-row" v-for="r in b.rows" :key="r.goods_id + r.shop_id">
            <div class="roi-top">
              <div>
                <div class="roi-name">{{ r.goods }}</div>
                <div class="muted small">{{ r.shop }}
                  <span v-for="t in (r.tags||[])" :key="t" class="tag muted" style="margin-left:4px">{{ t }}</span>
                </div>
              </div>
              <b>{{ r.action_label }}{{ r.suggested_roi != null ? ' · ' + Number(r.suggested_roi).toFixed(2) : '' }}</b>
            </div>
            <div class="roi-metrics">
              <span>昨日 <b>{{ num(r.qty_y) }}</b> 件</span>
              <span>7日均 <b>{{ Number(r.avg7).toFixed(1) }}</b></span>
              <span>毛利率 <b>{{ r.margin_rate == null ? '—' : r.margin_rate.toFixed(1) + '%' }}</b></span>
              <span>BE0 <b>{{ r.breakeven_roi == null ? '—' : Number(r.breakeven_roi).toFixed(2) }}</b></span>
              <span>BE* <b>{{ r.true_breakeven_roi == null ? '—' : Number(r.true_breakeven_roi).toFixed(2) }}</b></span>
            </div>
            <div class="roi-advice">
              <div>{{ r.advice }}</div>
              <div class="path" v-if="r.console_url"><a :href="r.console_url" target="_blank" rel="noopener">{{ r.path || '打开推广后台' }}</a></div>
              <div class="path" v-else-if="r.path">{{ r.path }}</div>
            </div>
          </div>
        </div>
      </div>
    </template>
    <p class="muted small">另有 {{ num(board.steady) }} 个有销量的商品不用动<span v-if="board.missing_cost">，其中 {{ num(board.missing_cost) }} 个缺成本</span>。</p>
  </template>`,
};
