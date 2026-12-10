import { ref, inject } from '../vue-api.js';
import { api } from '../api.js';
import { queryString } from '../store.js';
import { money, num, deltaClass, deltaText } from '../format.js';
import { lineChart, hBars } from '../charts.js';
import { useDataLoad } from '../refresh.js';

export default {
  name: 'OverviewView',
  setup() {
    const loading = ref(true);
    const err = ref('');
    const data = ref(null);
    const chartHtml = ref('');
    const topHtml = ref('');
    const toast = inject('toast');

    async function load({ soft = false } = {}) {
      if (!soft || !data.value) loading.value = true;
      err.value = '';
      try {
        const d = await api('/api/overview?' + queryString());
        data.value = d;
        const labels = d.series.map((x) => x.date);
        chartHtml.value = lineChart(
          [
            { name: '成交金额', color: '#c43b28', values: d.series.map((x) => x.gmv / 100) },
            { name: '推广花费', color: '#3d6fd8', values: d.series.map((x) => x.ad_cost / 100), fill: false },
          ],
          labels,
          {
            fmtAxis: (v) => (v >= 10000 ? (v / 10000).toFixed(0) + '万' : Math.round(v)),
            fmtTip: (v) => v.toFixed(0) + ' 元',
          },
        );
        topHtml.value = d.top_goods.length
          ? hBars(d.top_goods.map((g) => ({ name: g.goods_name, value: g.gmv, label: money(g.gmv, true) + ' 元' })))
          : '';
      } catch (e) {
        err.value = e.message;
        toast(e.message, 'error');
      } finally {
        loading.value = false;
      }
    }

    useDataLoad(load);
    return { loading, err, data, chartHtml, topHtml, money, num, deltaClass, deltaText, load };
  },
  template: `
  <div v-if="loading && !data" class="card"><div class="empty">加载中…</div></div>
  <div v-else-if="err" class="card"><div class="empty">加载失败：{{ err }}</div></div>
  <template v-else-if="data">
    <div class="grid kpi fade-enter">
      <div class="kpi-card">
        <div class="kpi-label">成交金额</div>
        <div class="kpi-value">{{ money(data.metrics.gmv, true) }}<span class="unit">元</span></div>
        <div class="kpi-sub">
          <span class="delta" :class="deltaClass(data.compare.gmv.delta)">{{ deltaText(data.compare.gmv.delta) }}</span>
          <span>环比 {{ money(data.compare.gmv.prev, true) }} 元</span>
        </div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">订单数</div>
        <div class="kpi-value">{{ num(data.metrics.orders) }}<span class="unit">单</span></div>
        <div class="kpi-sub">
          <span class="delta" :class="deltaClass(data.compare.orders.delta)">{{ deltaText(data.compare.orders.delta) }}</span>
          <span>环比 {{ num(data.compare.orders.prev) }} 单</span>
        </div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">客单价</div>
        <div class="kpi-value">{{ money(data.metrics.aov) }}<span class="unit">元</span></div>
        <div class="kpi-sub">
          <span class="delta" :class="deltaClass(data.compare.aov.delta)">{{ deltaText(data.compare.aov.delta) }}</span>
          <span>环比 {{ money(data.compare.aov.prev) }} 元</span>
        </div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">推广花费</div>
        <div class="kpi-value">{{ money(data.ad.cost, true) }}<span class="unit">元</span></div>
        <div class="kpi-sub">
          <span class="delta" :class="deltaClass(data.compare.ad_cost.delta)">{{ deltaText(data.compare.ad_cost.delta) }}</span>
          <span>点击 {{ num(data.ad.click) }} 次</span>
        </div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">推广 ROI</div>
        <div class="kpi-value">{{ data.ad.roi.toFixed(2) }}</div>
        <div class="kpi-sub">
          <span class="delta" :class="deltaClass(data.compare.roi.delta)">{{ deltaText(data.compare.roi.delta) }}</span>
          <span>推广成交 {{ money(data.ad.gmv, true) }}</span>
        </div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">退款率</div>
        <div class="kpi-value">{{ data.metrics.refund_rate.toFixed(2) }}<span class="unit">%</span></div>
        <div class="kpi-sub"><span>退款 {{ money(data.metrics.refunds, true) }}</span></div>
      </div>
    </div>

    <div class="grid two">
      <div class="card">
        <div class="card-head">
          <h3>成交与推广趋势</h3>
          <span class="muted small">{{ data.range[0] }} 至 {{ data.range[1] }}</span>
        </div>
        <div v-html="chartHtml"></div>
      </div>
      <div class="card">
        <div class="card-head"><h3>需要关注</h3><span class="tag brand">{{ data.alerts.length }} 条</span></div>
        <div v-if="!data.alerts.length" class="empty">暂无异常</div>
        <div v-else class="alert-list">
          <div v-for="a in data.alerts" :key="a.title" class="alert-item" :class="a.level">
            <span class="dot"></span>
            <div>
              <div class="alert-title">{{ a.title }}</div>
              <div class="alert-detail">{{ a.detail }}</div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="grid two">
      <div class="card">
        <div class="card-head"><h3>各店铺表现</h3></div>
        <div class="table-wrap"><table>
          <thead><tr><th>店铺</th><th class="num">成交金额</th><th class="num">订单</th><th class="num">客单价</th><th class="num">退款率</th></tr></thead>
          <tbody>
            <tr v-if="!data.by_store.length"><td colspan="5" class="empty">暂无数据</td></tr>
            <tr v-for="s in data.by_store" :key="s.shop_name">
              <td>{{ s.shop_name }}</td>
              <td class="num">{{ money(s.gmv) }}</td>
              <td class="num">{{ num(s.orders) }}</td>
              <td class="num">{{ money(s.aov) }}</td>
              <td class="num">{{ s.gmv ? ((s.refunds / s.gmv) * 100).toFixed(2) + '%' : '—' }}</td>
            </tr>
          </tbody>
        </table></div>
      </div>
      <div class="card">
        <div class="card-head"><h3>热销商品 Top</h3></div>
        <div v-if="topHtml" v-html="topHtml"></div>
        <div v-else class="empty">暂无数据</div>
      </div>
    </div>

    <div class="card">
      <div class="card-head"><h3>最近同步记录</h3></div>
      <div class="table-wrap"><table>
        <thead><tr><th>类型</th><th>状态</th><th class="num">行数</th><th>时间</th><th>说明</th></tr></thead>
        <tbody>
          <tr v-if="!data.sync.length"><td colspan="5" class="empty">还没有同步过</td></tr>
          <tr v-for="s in data.sync" :key="s.started_at + s.kind">
            <td>{{ ({ orders: '订单', goods: '商品', ads: '推广', ad_targets: '推广单元', ops_daily: '日闭环' })[s.kind] || s.kind }}</td>
            <td><span class="tag" :class="s.status === 'success' ? 'ok' : s.status === 'error' ? 'danger' : 'muted'">{{ s.status }}</span></td>
            <td class="num">{{ num(s.rows) }}</td>
            <td>{{ (s.finished_at || s.started_at || '').replace('T', ' ') }}</td>
            <td class="muted">{{ s.message || '' }}</td>
          </tr>
        </tbody>
      </table></div>
    </div>
  </template>`,
};
