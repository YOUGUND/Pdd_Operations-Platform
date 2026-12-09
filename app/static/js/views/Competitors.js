import { ref, reactive, onMounted, inject } from '../vue-api.js';
import { api } from '../api.js';
import { money } from '../format.js';

export default {
  name: 'CompetitorsView',
  setup() {
    const toast = inject('toast');
    const openModal = inject('openModal');
    const closeModal = inject('closeModal');
    const loading = ref(true);
    const rows = ref([]);

    async function load() {
      loading.value = true;
      try {
        rows.value = (await api('/api/competitors')).rows || [];
      } catch (e) {
        toast(e.message, 'error');
      } finally {
        loading.value = false;
      }
    }

    function edit(row) {
      const isNew = !row;
      const draft = reactive({
        title: row?.title || '',
        shop_name: row?.shop_name || '',
        price: ((row?.price || 0) / 100).toFixed(2),
        coupon: row?.coupon || '',
        note: row?.note || '',
      });
      openModal({
        title: isNew ? '添加竞品' : '编辑竞品',
        content: {
          type: 'competitor',
          draft,
          onSave: async () => {
            const payload = {
              title: draft.title.trim(),
              shop_name: draft.shop_name.trim(),
              price: Number(draft.price || 0),
              coupon: draft.coupon.trim(),
              note: draft.note.trim(),
            };
            if (!payload.title) return toast('请填写竞品标题', 'error');
            try {
              await api('/api/competitors' + (isNew ? '' : '/' + row.id), {
                method: isNew ? 'POST' : 'PUT',
                body: JSON.stringify(payload),
              });
              closeModal();
              toast('已保存', 'ok');
              await load();
            } catch (e) { toast(e.message, 'error'); }
          },
        },
      });
    }

    async function remove(id) {
      if (!confirm('删除这条竞品？')) return;
      try {
        await api('/api/competitors/' + id, { method: 'DELETE' });
        toast('已删除', 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    onMounted(load);
    return { loading, rows, money, edit, remove };
  },
  template: `
  <div class="card">
    <div class="card-head">
      <h3>竞品价格监控</h3>
      <button class="btn primary sm" @click="edit(null)">＋ 添加竞品</button>
    </div>
    <p class="note" style="margin-bottom:12px">拼多多官方接口不返回竞品数据，这里以人工登记为主。</p>
    <div v-if="loading" class="empty">加载中…</div>
    <div v-else class="table-wrap"><table>
      <thead><tr><th>竞品</th><th>竞品店铺</th><th class="num">竞品价</th><th class="num">我方到手价</th><th class="num">差价</th><th>优惠</th><th>备注</th><th></th></tr></thead>
      <tbody>
        <tr v-if="!rows.length"><td colspan="8" class="empty">还没有登记竞品</td></tr>
        <tr v-for="c in rows" :key="c.id">
          <td style="max-width:260px">{{ c.title }}</td>
          <td class="muted">{{ c.shop_name || '—' }}</td>
          <td class="num">{{ money(c.price) }}</td>
          <td class="num">{{ c.my_price ? money(c.my_price) : '—' }}</td>
          <td class="num">
            <span v-if="c.diff == null">—</span>
            <span v-else class="tag" :class="c.diff < 0 ? 'danger' : 'ok'">{{ c.diff > 0 ? '+' : '' }}{{ money(c.diff) }}</span>
          </td>
          <td>{{ c.coupon || '—' }}</td>
          <td class="muted" style="max-width:200px;white-space:normal">{{ c.note || '' }}</td>
          <td style="text-align:right">
            <button class="btn sm ghost" @click="edit(c)">编辑</button>
            <button class="btn sm ghost danger" @click="remove(c.id)">删除</button>
          </td>
        </tr>
      </tbody>
    </table></div>
  </div>`,
};
