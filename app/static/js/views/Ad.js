import { ref, onMounted, inject } from '../vue-api.js';
import { api } from '../api.js';
import { queryString } from '../store.js';
import { money, num, deltaClass, deltaText } from '../format.js';
import { lineChart, hBars, chartColors } from '../charts.js';

function statusClass(s) {
  if (s === 'loss') return 'danger';
  if (s === 'thin' || s === 'edge') return 'warn';
  if (s === 'profit') return 'ok';
  return 'muted';
}

export default {
  name: 'AdView',
  setup() {
    const toast = inject('toast');
    const loading = ref(true);
    const data = ref(null);
    const trendHtml = ref('');
    const sceneHtml = ref('');
    const tab = ref('loss');

    async function load() {
      loading.value = true;
      try {
        const d = await api('/api/ad?' + queryString());
        data.value = d;
        if (d.buckets?.loss?.length) tab.value = 'loss';
        else if (d.buckets?.thin?.length) tab.value = 'thin';
        else if (d.buckets?.profit?.length) tab.value = 'profit';
        else tab.value = 'all';
        const trend = d.trend || [];
        trendHtml.value = lineChart(
          [
            { name: '净ROI', color: chartColors.brand, values: trend.map((x) => x.roi) },
            { name: '花费(元)', color: chartColors.blue, values: trend.map((x) => x.ad_cost / 100), axis: 'right', bar: true },
          ],
          trend.map((x) => x.date),
          { fmtAxis: (v) => v.toFixed(1), fmtAxisRight: (v) => (v >= 10000 ? (v / 10000).toFixed(0) + '万' : Math.round(v)), fmtTip: (v) => +v.toFixed(2) },
        );
        sceneHtml.value = hBars((d.scenes || []).map((x) => ({
          name: x.scene === 'search' ? '多多搜索' : x.scene === 'scene' ? '多多场景' : x.scene,
          value: x.cost,
          label: `${money(x.cost, true)} 元 · 净ROI ${x.roi}`,
          color: x.roi < 2 ? chartColors.brand : chartColors.green,
        })));
      } catch (e) {
        data.value = null;
        toast(e.message || String(e), 'error');
      } finally {
        loading.value = false;
      }
    }

    function rowsForTab() {
      if (!data.value) return [];
      if (tab.value === 'all') return data.value.plans || [];
      return (data.value.buckets && data.value.buckets[tab.value]) || [];
    }

    onMounted(load);
    return {
      loading, data, trendHtml, sceneHtml, tab, rowsForTab,
      money, num, deltaClass, deltaText, statusClass,
    };
  },
  template: `
  <div v-if="loading" class="card"><div class="empty">加载中…</div></div>
  <template v-else-if="data">
    <p class="note" style="margin-bottom:12px">
      成交口径：{{ data.gmv_basis_label || '净交易额（已扣退）' }}。
      公式：货本毛利 ≈ 净成交×毛利率；推广后贡献 = 货本毛利 − 推广花费（不是「只亏推广费」）。
      按本地保本 ROI 分桶，不是平台 ROAS≈2。
    </p>

    <div class="grid kpi">
      <div class="kpi-card"><div class="kpi-label">推广花费</div><div class="kpi-value">{{ money(data.summary?.cost, true) }}</div>
        <div class="kpi-sub"><span class="delta" :class="deltaClass(data.compare?.ad_cost?.delta)">{{ deltaText(data.compare?.ad_cost?.delta) }}</span></div></div>
      <div class="kpi-card"><div class="kpi-label">净成交额</div><div class="kpi-value">{{ money(data.summary?.gmv, true) }}</div></div>
      <div class="kpi-card"><div class="kpi-label">净投产 ROI</div><div class="kpi-value">{{ Number(data.summary?.roi || 0).toFixed(2) }}</div>
        <div class="kpi-sub"><span class="delta" :class="deltaClass(data.compare?.roi?.delta)">{{ deltaText(data.compare?.roi?.delta) }}</span></div></div>
      <div class="kpi-card"><div class="kpi-label">推广后净贡献</div>
        <div class="kpi-value" :style="{color: (data.pnl?.est_profit_total||0) >= 0 ? 'var(--ok, #1a7f37)' : 'var(--danger, #c43b28)'}">
          {{ money(data.pnl?.est_profit_total || 0, true) }}
        </div>
        <div class="kpi-sub"><span>货本毛利−花费 · {{ data.pnl?.est_profit_known || 0 }} 条</span></div></div>
      <div class="kpi-card"><div class="kpi-label">亏钱条数</div><div class="kpi-value">{{ num(data.pnl?.loss_count) }}</div>
        <div class="kpi-sub"><span>花费 {{ money(data.pnl?.loss_cost || 0, true) }} 元</span></div></div>
      <div class="kpi-card"><div class="kpi-label">赚钱 / 贴保本 / 缺成本</div>
        <div class="kpi-value" style="font-size:1.1rem">{{ num(data.pnl?.profit_count) }} / {{ num(data.pnl?.thin_count) }} / {{ num(data.pnl?.no_cost_count) }}</div></div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><h3>推广盈亏看板</h3>
        <div class="filters">
          <button class="btn sm" :class="tab==='loss'?'primary':''" @click="tab='loss'">亏钱 {{ data.pnl?.loss_count || 0 }}</button>
          <button class="btn sm" :class="tab==='thin'?'primary':''" @click="tab='thin'">贴保本 {{ data.pnl?.thin_count || 0 }}</button>
          <button class="btn sm" :class="tab==='profit'?'primary':''" @click="tab='profit'">赚钱 {{ data.pnl?.profit_count || 0 }}</button>
          <button class="btn sm" :class="tab==='no_cost'?'primary':''" @click="tab='no_cost'">缺成本 {{ data.pnl?.no_cost_count || 0 }}</button>
          <button class="btn sm" :class="tab==='all'?'primary':''" @click="tab='all'">全部</button>
        </div>
      </div>
      <div class="table-wrap"><table>
        <thead><tr>
          <th>状态</th><th>商品 / 计划</th><th>场景</th>
          <th class="num">花费</th><th class="num">净成交</th><th class="num">净ROI</th>
          <th class="num">保本</th><th class="num">货本毛利</th><th class="num">推广后贡献</th>
        </tr></thead>
        <tbody>
          <tr v-if="!rowsForTab().length"><td colspan="9" class="empty">这一档没有数据</td></tr>
          <tr v-for="p in rowsForTab()" :key="(p.plan_id||'') + (p.plan_name||'')">
            <td><span class="tag" :class="statusClass(p.status)">{{ p.status_label }}</span></td>
            <td>
              {{ p.plan_name || '未命名' }}
              <div class="muted small"><b>商品ID</b> {{ p.goods_id || '—' }}</div>
              <div class="muted small" v-if="p.cost_sku || p.code_name || p.goods_sn">
                核算规格 {{ p.cost_sku || p.code_name || p.goods_sn }}
                <span v-if="p.cost_source==='order_mix'"> · 按订单</span>
                <span v-if="p.unit_cost != null"> · {{ money(p.unit_cost) }}/件</span>
              </div>
            </td>
            <td>{{ p.scene || '—' }}</td>
            <td class="num">{{ money(p.cost) }}</td>
            <td class="num">{{ money(p.gmv) }}</td>
            <td class="num"><b>{{ p.roi.toFixed(2) }}</b></td>
            <td class="num">{{ p.breakeven_roi == null ? '—' : p.breakeven_roi }}</td>
            <td class="num" :style="{color: (p.est_gross||0) >= 0 ? 'inherit' : 'var(--danger, #c43b28)'}">
              {{ p.est_gross == null ? '—' : money(p.est_gross) }}
            </td>
            <td class="num" :style="{color: (p.est_profit||0) >= 0 ? 'inherit' : 'var(--danger, #c43b28)'}">
              {{ p.est_profit == null ? '—' : money(p.est_profit) }}
            </td>
          </tr>
        </tbody>
      </table></div>
    </div>

    <div class="grid two" style="margin-top:14px">
      <div class="card"><div class="card-head"><h3>净ROI 与花费趋势</h3></div><div v-html="trendHtml"></div></div>
      <div class="card">
        <div class="card-head"><h3>动作建议</h3></div>
        <div v-if="!data.suggestions.length" class="empty">按保本线看，暂无紧急动作</div>
        <div v-else class="alert-list">
          <div v-for="x in data.suggestions" :key="x.plan + x.text" class="alert-item" :class="x.type === 'good' ? 'info' : x.type">
            <span class="dot"></span>
            <div><div class="alert-title">{{ x.plan }}</div><div class="alert-detail">{{ x.text }}</div></div>
          </div>
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:14px" v-if="data.scenes?.length">
      <div class="card-head"><h3>场景花费</h3></div>
      <div v-html="sceneHtml"></div>
    </div>
  </template>`,
};
