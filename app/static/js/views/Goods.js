import { ref, onMounted, inject } from '../vue-api.js';
import { api } from '../api.js';
import { state, queryString } from '../store.js';
import { money, num } from '../format.js';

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
    return { loading, data, kw, money, num, load };
  },
  template: `
  <div class="card">
    <div class="card-head">
      <h3>商品列表</h3>
      <div class="filters">
        <input type="text" v-model="kw" placeholder="搜索商品名称" @keydown.enter="load">
        <button class="btn sm" @click="load">搜索</button>
        <span class="muted small" v-if="data">共 {{ data.total }} 个</span>
      </div>
    </div>
    <div v-if="loading" class="empty">加载中…</div>
    <div v-else class="table-wrap"><table>
      <thead><tr><th>商品</th><th>店铺</th><th class="num">售价</th><th class="num">到手价</th><th class="num">库存</th><th class="num">30天销量</th><th class="num">日均</th><th class="num">可售天数</th><th>状态</th></tr></thead>
      <tbody>
        <tr v-if="!data?.rows?.length"><td colspan="9" class="empty">没有商品数据</td></tr>
        <tr v-for="g in data.rows" :key="g.goods_id">
          <td style="max-width:320px" :title="g.goods_name"><div style="overflow:hidden;text-overflow:ellipsis">{{ g.goods_name }}</div></td>
          <td class="muted">{{ g.shop_name }}</td>
          <td class="num">{{ money(g.price) }}</td>
          <td class="num">{{ money(g.group_price) }}</td>
          <td class="num">{{ num(g.stock) }}</td>
          <td class="num">{{ num(g.qty30) }}</td>
          <td class="num">{{ g.daily_sales }}</td>
          <td class="num">{{ g.sell_days == null ? '—' : g.sell_days }}</td>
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
