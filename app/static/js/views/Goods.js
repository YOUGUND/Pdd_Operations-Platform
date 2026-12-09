import { ref, onMounted, inject } from '../vue-api.js?v=20261210d';
import { api } from '../api.js?v=20261210d';
import { state, queryString } from '../store.js?v=20261210d';
import { money, num } from '../format.js?v=20261210d';

function matchClass(s) {
  if (s === '编码对齐') return 'ok';
  if (s === '缺成本' || s === '缺编码') return 'danger';
  if (s === '成本已绑' || s === '有成本无编码') return 'warn';
  return 'muted';
}

export default {
  name: 'GoodsView',
  setup() {
    const toast = inject('toast');
    const loading = ref(true);
    const data = ref(null);
    const kw = ref(state.goodsKw || '');

    async function load() {
      loading.value = true;
      try {
        state.goodsKw = kw.value.trim();
        const q = queryString() + (kw.value.trim() ? '&q=' + encodeURIComponent(kw.value.trim()) : '');
        data.value = await api('/api/goods?' + q);
      } catch (e) {
        toast(e.message, 'error');
      } finally {
        loading.value = false;
      }
    }

    onMounted(load);
    return { loading, data, kw, money, num, load, matchClass };
  },
  template: `
  <div class="card">
    <div class="card-head">
      <h3>商品列表</h3>
      <div class="filters">
        <input type="text" v-model="kw" placeholder="搜编码 / 名称 / 商品ID" @keydown.enter="load">
        <button class="btn sm" @click="load">搜索</button>
        <span class="muted small" v-if="data">共 {{ data.total }} 个 · 名称与成本按商品编码核对</span>
      </div>
    </div>
    <div v-if="loading" class="empty">加载中…</div>
    <div v-else class="table-wrap"><table>
      <thead><tr>
        <th>商品编码</th><th>商品名称</th><th>核对</th><th>店铺</th>
        <th class="num">售价</th><th class="num">到手价</th><th class="num">成本</th>
        <th class="num">毛利</th><th class="num">保本</th>
        <th class="num">库存</th><th class="num">30天销量</th><th>状态</th>
      </tr></thead>
      <tbody>
        <tr v-if="!data?.rows?.length"><td colspan="12" class="empty">没有商品数据</td></tr>
        <tr v-for="g in data.rows" :key="g.goods_id">
          <td>
            <div>{{ g.goods_sn || '—' }}</div>
            <div class="muted small">ID {{ g.goods_id }}</div>
          </td>
          <td style="max-width:280px" :title="g.goods_name">
            <div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">{{ g.goods_name }}</div>
            <div class="muted small" v-if="g.cost_sku && g.cost_sku !== g.goods_sn">成本码 {{ g.cost_sku }}</div>
          </td>
          <td><span class="tag" :class="matchClass(g.match_status)">{{ g.match_status }}</span></td>
          <td class="muted">{{ g.shop_name }}</td>
          <td class="num">{{ money(g.price) }}</td>
          <td class="num">{{ money(g.group_price) }}</td>
          <td class="num">{{ g.unit_cost == null ? '—' : money(g.unit_cost) }}</td>
          <td class="num" :style="{color: (g.margin||0) >= 0 ? 'inherit' : 'var(--danger, #c43b28)'}">
            {{ g.margin == null ? '—' : money(g.margin) }}
            <div class="muted small" v-if="g.margin_rate != null">{{ g.margin_rate }}%</div>
          </td>
          <td class="num">{{ g.breakeven_roi == null ? '—' : g.breakeven_roi }}</td>
          <td class="num">{{ num(g.stock) }}</td>
          <td class="num">{{ num(g.qty30) }}</td>
          <td>
            <span v-if="g.risk === 'danger'" class="tag danger">紧急补货</span>
            <span v-else-if="g.risk === 'warn'" class="tag warn">注意库存</span>
            <span v-else class="tag ok">正常</span>
          </td>
        </tr>
      </tbody>
    </table></div>
  </div>`,
};
