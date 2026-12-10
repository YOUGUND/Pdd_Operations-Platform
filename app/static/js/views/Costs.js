import { ref, inject } from '../vue-api.js';
import { api, readCsvText } from '../api.js';
import { state, queryString } from '../store.js';
import { money, num, monthDefault } from '../format.js';
import { useDataLoad } from '../refresh.js';

export default {
  name: 'CostsView',
  setup() {
    const toast = inject('toast');
    const loading = ref(true);
    const data = ref(null);
    const overhead = ref({ rows: [] });
    const kw = ref(state.costKw || '');
    const fileInput = ref(null);
    const form = ref({
      shop_id: '',
      month: monthDefault(),
      rent: '', labor: '', warehouse: '', other: '', min_qty: '', note: '',
    });

    async function load({ soft = false } = {}) {
      if (!soft || !data.value) loading.value = true;
      try {
        state.costKw = kw.value.trim();
        const q = queryString() + (kw.value.trim() ? '&q=' + encodeURIComponent(kw.value.trim()) : '');
        data.value = await api('/api/costs?' + q);
        const ohQ = new URLSearchParams();
        if (state.shop) ohQ.set('shop', state.shop);
        overhead.value = await api('/api/overhead?' + ohQ.toString()).catch(() => ({ rows: [] }));
        if (!form.value.shop_id && state.stores.length) form.value.shop_id = String(state.stores[0].id);
      } catch (e) {
        toast(e.message, 'error');
      } finally {
        loading.value = false;
      }
    }

    async function importCsv(e) {
      const file = e.target.files?.[0];
      if (!file) return;
      try {
        const text = await readCsvText(file);
        const r = await api('/api/costs/import', {
          method: 'POST',
          body: JSON.stringify({ csv: text, shop_id: state.shop || null }),
        });
        toast(`导入 ${r.rows} 条成本，自动关联 ${r.linked} 个商品`, 'ok');
        await load();
      } catch (err) {
        toast(err.message, 'error');
      }
      e.target.value = '';
    }

    async function jstSync() {
      try {
        const r = await api('/api/costs/jst-sync', { method: 'POST', body: JSON.stringify({}) });
        toast(r.message || '同步完成', r.ok ? 'ok' : 'error');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    async function saveOh() {
      const shop_id = Number(form.value.shop_id);
      if (!shop_id) return toast('请选择店铺', 'error');
      try {
        await api('/api/overhead', {
          method: 'POST',
          body: JSON.stringify({
            shop_id,
            month: form.value.month,
            rent: form.value.rent || 0,
            labor: form.value.labor || 0,
            warehouse: form.value.warehouse || 0,
            other: form.value.other || 0,
            min_qty: form.value.min_qty || 0,
            note: form.value.note || '',
          }),
        });
        toast('固定开销已保存', 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    async function delOh(id) {
      if (!confirm('删除这条固定开销？')) return;
      try {
        await api('/api/overhead/' + id, { method: 'DELETE' });
        toast('已删除', 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    useDataLoad(load);
    return {
      loading, data, overhead, kw, form, fileInput, state, money, num,
      load, importCsv, jstSync, saveOh, delOh,
    };
  },
  template: `
  <div v-if="loading && !data" class="card"><div class="empty">加载中…</div></div>
  <template v-else-if="data">
    <div class="card">
      <div class="card-head">
        <h3>成本与单位经济</h3>
        <div class="filters">
          <input type="text" v-model="kw" placeholder="搜索 SKU / 商品" @keydown.enter="load">
          <button class="btn sm" @click="load">搜索</button>
          <a class="btn sm" href="/api/costs/template.csv">下载模板</a>
          <button class="btn sm" @click="fileInput?.click()">导入成本 CSV</button>
          <button v-if="data.jst_configured" class="btn sm" @click="jstSync">从聚水潭同步</button>
          <input ref="fileInput" type="file" accept=".csv,.txt" class="hidden" @change="importCsv">
        </div>
      </div>
      <div class="grid kpi" style="margin-bottom:14px">
        <div class="kpi-card"><div class="kpi-label">已录成本 SKU</div><div class="kpi-value">{{ num(data.total) }}</div>
          <div class="kpi-sub"><span>未关联 {{ data.unlinked }} 个</span></div></div>
        <div class="kpi-card"><div class="kpi-label">目标毛利率</div><div class="kpi-value">{{ (data.params.target_margin * 100).toFixed(0) }}<span class="unit">%</span></div></div>
        <div class="kpi-card"><div class="kpi-label">最低毛利率</div><div class="kpi-value">{{ (data.params.min_margin * 100).toFixed(0) }}<span class="unit">%</span></div></div>
        <div class="kpi-card"><div class="kpi-label">平台费率</div><div class="kpi-value">{{ (data.params.fee_rate * 100).toFixed(2) }}<span class="unit">%</span></div></div>
      </div>
      <p class="note" style="margin-bottom:12px">到手价按规格拼单价；保本 ROI = 到手价 ÷ 单件毛利。CSV 只需「商家编码 + 成本价」。</p>
      <div class="table-wrap"><table>
        <thead><tr><th>SKU</th><th>商品</th><th class="num">成本</th><th class="num">到手价</th><th class="num">毛利</th><th class="num">毛利率</th><th class="num">保本 ROI</th><th class="num">目标价</th><th class="num">保底价</th><th>关联</th></tr></thead>
        <tbody>
          <tr v-if="!data.rows.length"><td colspan="10" class="empty">还没有成本数据</td></tr>
          <tr v-for="r in data.rows" :key="r.id || (r.sku_code + ':' + (r.goods_id||''))">
            <td class="code">{{ r.sku_code }}
              <div class="muted small" v-if="r.sku_name && r.sku_name !== r.sku_code">{{ r.sku_name }}</div>
            </td>
            <td style="max-width:240px">
              <div style="overflow:hidden;text-overflow:ellipsis">{{ r.goods_name || r.sku_name }}</div>
              <div class="muted small">{{ r.shop_name || '未关联店铺' }}<span v-if="r.goods_id"> · {{ r.goods_id }}</span></div>
            </td>
            <td class="num">{{ money(r.cost_price) }}<div class="muted small">+{{ money(r.pack_cost) }} +{{ money(r.ship_cost) }}</div></td>
            <td class="num">{{ r.price ? money(r.price) : '—' }}</td>
            <td class="num">{{ r.price ? money(r.margin) : '—' }}</td>
            <td class="num"><span v-if="r.price" class="tag" :class="r.margin_rate >= 30 ? 'ok' : r.margin_rate >= 15 ? 'warn' : 'danger'">{{ r.margin_rate }}%</span><span v-else>—</span></td>
            <td class="num">{{ r.breakeven_roi == null ? '—' : r.breakeven_roi }}</td>
            <td class="num">{{ r.target_price ? money(r.target_price) : '—' }}</td>
            <td class="num">{{ r.floor_price ? money(r.floor_price) : '—' }}</td>
            <td><span class="tag" :class="r.has_goods ? 'ok' : 'warn'">{{ r.has_goods ? '已关联' : '待关联' }}</span></td>
          </tr>
        </tbody>
      </table></div>
    </div>

    <div class="card">
      <div class="card-head">
        <h3>店铺固定开销 · 真保本 BE*</h3>
        <span class="muted small">M* = M − F/Q，BE* = P / M*</span>
      </div>
      <div class="filters" style="flex-wrap:wrap;gap:8px;margin-bottom:12px">
        <select v-model="form.shop_id">
          <option v-for="s in state.stores" :key="s.id" :value="s.id">{{ s.mall_name }}</option>
        </select>
        <input type="month" v-model="form.month" style="width:140px">
        <input type="number" v-model="form.rent" min="0" step="0.01" placeholder="房租(元)" style="width:100px">
        <input type="number" v-model="form.labor" min="0" step="0.01" placeholder="人工(元)" style="width:100px">
        <input type="number" v-model="form.warehouse" min="0" step="0.01" placeholder="仓配(元)" style="width:100px">
        <input type="number" v-model="form.other" min="0" step="0.01" placeholder="其他(元)" style="width:100px">
        <input type="number" v-model="form.min_qty" min="0" placeholder="保底件数" style="width:100px">
        <input type="text" v-model="form.note" placeholder="备注" style="width:140px">
        <button class="btn primary sm" @click="saveOh">保存本月开销</button>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>店铺</th><th>月份</th><th class="num">房租</th><th class="num">人工</th><th class="num">仓配</th><th class="num">其他</th><th class="num">合计</th><th class="num">保底件</th><th>备注</th><th></th></tr></thead>
        <tbody>
          <tr v-if="!overhead.rows?.length"><td colspan="10" class="empty">尚未登记固定开销</td></tr>
          <tr v-for="r in overhead.rows" :key="r.id">
            <td>{{ r.shop || r.shop_id }}</td>
            <td>{{ r.month }}</td>
            <td class="num">{{ money(r.rent) }}</td>
            <td class="num">{{ money(r.labor) }}</td>
            <td class="num">{{ money(r.warehouse) }}</td>
            <td class="num">{{ money(r.other) }}</td>
            <td class="num"><b>{{ money(r.total) }}</b></td>
            <td class="num">{{ num(r.min_qty) }}</td>
            <td>{{ r.note || '' }}</td>
            <td><button class="btn sm danger" @click="delOh(r.id)">删除</button></td>
          </tr>
        </tbody>
      </table></div>
    </div>
  </template>`,
};
