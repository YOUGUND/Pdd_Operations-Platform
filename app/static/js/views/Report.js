import { ref, inject } from '../vue-api.js';
import { api } from '../api.js';
import { state, queryString } from '../store.js';
import { money, num, deltaClass, deltaText } from '../format.js';
import { lineChart, hBars } from '../charts.js';
import { useDataLoad } from '../refresh.js';

export default {
  name: 'ReportView',
  setup() {
    const toast = inject('toast');
    const loading = ref(true);
    const data = ref(null);
    const chartHtml = ref('');
    const weekHtml = ref('');
    const start = ref('');
    const end = ref('');

    async function load({ soft = false } = {}) {
      if (!soft || !data.value) loading.value = true;
      try {
        const d = await api('/api/report?' + queryString());
        data.value = d;
        start.value = d.range[0];
        end.value = d.range[1];
        chartHtml.value = lineChart(
          [
            { name: '成交金额', color: '#c43b28', values: d.series.map((x) => x.gmv / 100) },
            { name: '推广花费', color: '#3d6fd8', values: d.series.map((x) => x.ad_cost / 100), fill: false },
          ],
          d.series.map((x) => x.date),
          { fmtAxis: (v) => (v >= 10000 ? (v / 10000).toFixed(0) + '万' : Math.round(v)) },
        );
        weekHtml.value = hBars(d.weekly.map((w) => ({ name: w.label, value: w.gmv, label: money(w.gmv, true) + ' 元' })));
      } catch (e) {
        toast(e.message, 'error');
      } finally {
        loading.value = false;
      }
    }

    function apply() {
      if (!start.value || !end.value) return toast('请选择日期', 'error');
      if (start.value > end.value) return toast('开始日期不能晚于结束日期', 'error');
      state.custom = true;
      state.start = start.value;
      state.end = end.value;
      load({ soft: true });
    }

    useDataLoad(load);
    return { loading, data, chartHtml, weekHtml, start, end, money, num, deltaClass, deltaText, apply, queryString };
  },
  template: `
  <div v-if="loading && !data" class="card"><div class="empty">加载中…</div></div>
  <template v-else-if="data">
    <div class="card">
      <div class="card-head">
        <h3>统计区间</h3>
        <div class="filters">
          <input type="date" v-model="start">
          <span class="muted">至</span>
          <input type="date" v-model="end">
          <button class="btn sm" @click="apply">查询</button>
          <a class="btn sm" :href="'/api/export/daily.csv?' + queryString()">导出 CSV</a>
        </div>
      </div>
      <div class="grid kpi">
        <div class="kpi-card"><div class="kpi-label">区间成交</div><div class="kpi-value">{{ money(data.summary.gmv, true) }}<span class="unit">元</span></div>
          <div class="kpi-sub"><span class="delta" :class="deltaClass(data.compare.gmv.delta)">{{ deltaText(data.compare.gmv.delta) }}</span></div></div>
        <div class="kpi-card"><div class="kpi-label">订单数</div><div class="kpi-value">{{ num(data.summary.orders) }}</div></div>
        <div class="kpi-card"><div class="kpi-label">客单价</div><div class="kpi-value">{{ money(data.summary.aov) }}</div></div>
        <div class="kpi-card"><div class="kpi-label">退款金额</div><div class="kpi-value">{{ money(data.summary.refunds, true) }}</div>
          <div class="kpi-sub"><span>退款率 {{ data.summary.refund_rate }}%</span></div></div>
        <div class="kpi-card"><div class="kpi-label">推广花费</div><div class="kpi-value">{{ money(data.ad.cost, true) }}</div></div>
        <div class="kpi-card"><div class="kpi-label">推广 ROI</div><div class="kpi-value">{{ data.ad.roi.toFixed(2) }}</div></div>
      </div>
    </div>
    <div class="card">
      <div class="card-head"><h3>每日明细</h3><span class="muted small">{{ data.days }} 天</span></div>
      <div class="table-wrap" style="max-height:420px"><table>
        <thead><tr><th>日期</th><th class="num">成交</th><th class="num">订单</th><th class="num">客单价</th><th class="num">退款</th><th class="num">退款率</th><th class="num">推广花费</th><th class="num">ROI</th></tr></thead>
        <tbody>
          <tr v-for="r in data.series.slice().reverse()" :key="r.date">
            <td>{{ r.date }}</td>
            <td class="num">{{ money(r.gmv) }}</td>
            <td class="num">{{ num(r.orders) }}</td>
            <td class="num">{{ money(r.aov) }}</td>
            <td class="num">{{ money(r.refunds) }}</td>
            <td class="num">{{ r.refund_rate.toFixed(2) }}%</td>
            <td class="num">{{ money(r.ad_cost) }}</td>
            <td class="num">{{ r.roi ? r.roi.toFixed(2) : '—' }}</td>
          </tr>
        </tbody>
      </table></div>
    </div>
    <div class="grid two">
      <div class="card"><div class="card-head"><h3>趋势</h3></div><div v-html="chartHtml"></div></div>
      <div class="card"><div class="card-head"><h3>近 8 周成交</h3></div><div v-html="weekHtml"></div></div>
    </div>
  </template>`,
};
