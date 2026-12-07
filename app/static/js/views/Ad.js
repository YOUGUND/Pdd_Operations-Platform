import { ref, onMounted, inject } from '../vue-api.js';
import { api } from '../api.js';
import { queryString } from '../store.js';
import { money, num, deltaClass, deltaText } from '../format.js';
import { lineChart, hBars, chartColors } from '../charts.js';

export default {
  name: 'AdView',
  setup() {
    const toast = inject('toast');
    const loading = ref(true);
    const data = ref(null);
    const trendHtml = ref('');
    const sceneHtml = ref('');

    async function load() {
      loading.value = true;
      try {
        const d = await api('/api/ad?' + queryString());
        data.value = d;
        trendHtml.value = lineChart(
          [
            { name: 'ROI', color: chartColors.brand, values: d.trend.map((x) => x.roi) },
            { name: '花费(元)', color: chartColors.blue, values: d.trend.map((x) => x.ad_cost / 100), axis: 'right', bar: true },
          ],
          d.trend.map((x) => x.date),
          { fmtAxis: (v) => v.toFixed(1), fmtAxisRight: (v) => (v >= 10000 ? (v / 10000).toFixed(0) + '万' : Math.round(v)), fmtTip: (v) => +v.toFixed(2) },
        );
        sceneHtml.value = hBars(d.scenes.map((x) => ({
          name: x.scene === 'search' ? '多多搜索' : x.scene === 'scene' ? '多多场景' : x.scene,
          value: x.cost,
          label: `${money(x.cost, true)} 元 · ROI ${x.roi}`,
          color: x.roi < 2 ? chartColors.brand : chartColors.green,
        })));
      } catch (e) {
        toast(e.message, 'error');
      } finally {
        loading.value = false;
      }
    }

    onMounted(load);
    return { loading, data, trendHtml, sceneHtml, money, num, deltaClass, deltaText };
  },
  template: `
  <div v-if="loading" class="card"><div class="empty">加载中…</div></div>
  <template v-else-if="data">
    <div class="grid kpi">
      <div class="kpi-card"><div class="kpi-label">推广花费</div><div class="kpi-value">{{ money(data.summary.cost, true) }}</div>
        <div class="kpi-sub"><span class="delta" :class="deltaClass(data.compare.ad_cost.delta)">{{ deltaText(data.compare.ad_cost.delta) }}</span></div></div>
      <div class="kpi-card"><div class="kpi-label">推广成交</div><div class="kpi-value">{{ money(data.summary.gmv, true) }}</div></div>
      <div class="kpi-card"><div class="kpi-label">ROI</div><div class="kpi-value">{{ data.summary.roi.toFixed(2) }}</div>
        <div class="kpi-sub"><span class="delta" :class="deltaClass(data.compare.roi.delta)">{{ deltaText(data.compare.roi.delta) }}</span>
          <span>{{ data.summary.roi >= 3 ? '健康' : data.summary.roi >= 2 ? '正常' : '偏低' }}</span></div></div>
      <div class="kpi-card"><div class="kpi-label">点击率</div><div class="kpi-value">{{ data.summary.ctr.toFixed(2) }}<span class="unit">%</span></div></div>
      <div class="kpi-card"><div class="kpi-label">平均点击成本</div><div class="kpi-value">{{ data.summary.cpc.toFixed(2) }}</div></div>
      <div class="kpi-card"><div class="kpi-label">推广成交笔数</div><div class="kpi-value">{{ num(data.summary.order_num) }}</div></div>
    </div>
    <div class="grid two">
      <div class="card">
        <div class="card-head"><h3>计划表现</h3></div>
        <div class="table-wrap"><table>
          <thead><tr><th>计划</th><th>场景</th><th class="num">花费</th><th class="num">成交</th><th class="num">ROI</th><th class="num">点击率</th><th class="num">CPC</th><th class="num">CPA</th></tr></thead>
          <tbody>
            <tr v-if="!data.plans.length"><td colspan="8" class="empty">没有推广数据</td></tr>
            <tr v-for="p in data.plans" :key="p.plan_id + p.plan_name">
              <td>{{ p.plan_name || '未命名计划' }}</td>
              <td>{{ p.scene === 'search' ? '搜索' : p.scene === 'scene' ? '场景' : (p.scene || '—') }}</td>
              <td class="num">{{ money(p.cost) }}</td>
              <td class="num">{{ money(p.gmv) }}</td>
              <td class="num"><span class="tag" :class="p.roi >= 3 ? 'ok' : p.roi >= 2 ? 'warn' : 'danger'">{{ p.roi.toFixed(2) }}</span></td>
              <td class="num">{{ p.ctr }}%</td>
              <td class="num">{{ p.cpc }}</td>
              <td class="num">{{ p.cpa }}</td>
            </tr>
          </tbody>
        </table></div>
      </div>
      <div class="card"><div class="card-head"><h3>场景花费占比</h3></div>
        <div v-if="data.scenes.length" v-html="sceneHtml"></div><div v-else class="empty">暂无数据</div>
      </div>
    </div>
    <div class="grid two">
      <div class="card"><div class="card-head"><h3>ROI 与花费趋势</h3></div><div v-html="trendHtml"></div></div>
      <div class="card">
        <div class="card-head"><h3>优化建议</h3></div>
        <div v-if="!data.suggestions.length" class="empty">各项指标正常</div>
        <div v-else class="alert-list">
          <div v-for="x in data.suggestions" :key="x.plan + x.text" class="alert-item" :class="x.type === 'good' ? 'info' : x.type">
            <span class="dot"></span>
            <div><div class="alert-title">{{ x.plan }}</div><div class="alert-detail">{{ x.text }}</div></div>
          </div>
        </div>
      </div>
    </div>
  </template>`,
};
