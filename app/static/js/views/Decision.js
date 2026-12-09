import { ref, onMounted, inject } from '../vue-api.js';
import { api } from '../api.js';
import { state } from '../store.js';
import { yuan, num } from '../format.js';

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

export default {
  name: 'DecisionView',
  setup() {
    const toast = inject('toast');
    const openModal = inject('openModal');
    const closeModal = inject('closeModal');
    const loading = ref(true);
    const data = ref(null);
    const execs = ref([]);

    async function load() {
      loading.value = true;
      try {
        data.value = await api('/api/decision?status=' + state.decStatus);
        execs.value = (await api('/api/executions?limit=40')).rows || [];
      } catch (e) {
        toast(e.message, 'error');
      } finally {
        loading.value = false;
      }
    }

    async function generate() {
      try {
        const r = await api('/api/decision/generate', { method: 'POST', body: JSON.stringify({ days: 7 }) });
        toast(`新增 ${r.created} 条、更新 ${r.updated} 条建议`, 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    function setStatus(s) {
      state.decStatus = s;
      load();
    }

    async function reject(id) {
      const reason = prompt('驳回原因（可留空）：');
      if (reason === null) return;
      try {
        await api('/api/decision/reject', { method: 'POST', body: JSON.stringify({ id, note: reason }) });
        toast('已驳回', 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    async function rollback(id) {
      if (!confirm('回滚会把价格/出价改回执行前的值，确定？')) return;
      try {
        const r = await api('/api/decision/rollback', { method: 'POST', body: JSON.stringify({ execution_id: id }) });
        toast(r.message, 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    async function doExecute(id, mode) {
      try {
        const r = await api('/api/decision/execute', { method: 'POST', body: JSON.stringify({ id, mode }) });
        closeModal();
        toast(r.message, 'ok');
        await load();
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

    onMounted(load);
    return {
      loading, data, execs, state, KIND_LABEL, STATUS_LABEL, STATUS_TAG, RISK_LABEL, RISK_TAG,
      yuan, num, generate, setStatus, reject, rollback, openProposal, load,
    };
  },
  template: `
  <div v-if="loading" class="card"><div class="empty">加载中…</div></div>
  <template v-else-if="data">
    <div class="card">
      <div class="card-head">
        <h3>决策中心</h3>
        <div class="filters">
          <span class="tag" :class="data.summary.mode === 'live' ? 'danger' : 'ok'">
            {{ data.summary.mode === 'live' ? '真实执行模式' : '模拟模式（不改线上）' }}
          </span>
          <button class="btn sm" @click="generate">重新生成建议</button>
        </div>
      </div>
      <div class="grid kpi" style="margin-bottom:14px">
        <div class="kpi-card"><div class="kpi-label">待确认</div><div class="kpi-value">{{ num(data.summary.pending) }}<span class="unit">条</span></div></div>
        <div class="kpi-card"><div class="kpi-label">今日已执行</div><div class="kpi-value">{{ data.summary.used_today }}/{{ data.summary.daily_limit }}</div></div>
        <div class="kpi-card"><div class="kpi-label">已执行合计</div><div class="kpi-value">{{ num(data.summary.executed) }}</div></div>
        <div class="kpi-card"><div class="kpi-label">目标毛利率</div><div class="kpi-value">{{ (data.params.target_margin * 100).toFixed(0) }}<span class="unit">%</span></div></div>
      </div>
      <div class="seg" style="margin-bottom:12px">
        <button :class="{ on: state.decStatus === 'pending' }" @click="setStatus('pending')">待确认 {{ data.summary.pending }}</button>
        <button :class="{ on: state.decStatus === 'executed' }" @click="setStatus('executed')">已执行 {{ data.summary.executed }}</button>
        <button :class="{ on: state.decStatus === 'rejected' }" @click="setStatus('rejected')">已驳回 {{ data.summary.rejected }}</button>
        <button :class="{ on: state.decStatus === 'all' }" @click="setStatus('all')">全部</button>
      </div>
      <p class="note" style="margin-bottom:12px">每条建议都要你点确认才会动。模拟模式只记录；真实模式仍二次确认并可回滚。</p>
      <div class="table-wrap"><table>
        <thead><tr><th>风险</th><th>类型</th><th>对象</th><th class="num">当前 → 建议</th><th>依据</th><th>状态</th><th></th></tr></thead>
        <tbody>
          <tr v-if="!data.rows.length"><td colspan="7" class="empty">没有待处理的建议</td></tr>
          <tr v-for="p in data.rows" :key="p.id">
            <td><span class="tag" :class="RISK_TAG[p.risk]">{{ RISK_LABEL[p.risk] }}</span></td>
            <td>{{ KIND_LABEL[p.kind] || p.kind }}</td>
            <td style="max-width:240px">
              <div style="overflow:hidden;text-overflow:ellipsis">{{ p.target_name }}</div>
              <div class="muted small">{{ p.shop_name || '' }}</div>
            </td>
            <td class="num">{{ yuan(p.current_value) }} → <b>{{ yuan(p.suggested_value) }}</b></td>
            <td style="max-width:360px;white-space:normal" class="small">{{ p.reason }}</td>
            <td><span class="tag" :class="STATUS_TAG[p.status] || 'muted'">{{ STATUS_LABEL[p.status] || p.status }}</span></td>
            <td style="text-align:right;white-space:nowrap">
              <button class="btn sm ghost" @click="openProposal(p.id)">详情</button>
              <button v-if="p.status === 'pending'" class="btn sm ghost danger" @click="reject(p.id)">驳回</button>
              <button v-if="['pending','approved'].includes(p.status)" class="btn sm primary" @click="openProposal(p.id)">确认执行</button>
            </td>
          </tr>
        </tbody>
      </table></div>
    </div>

    <div class="card">
      <div class="card-head"><h3>执行记录</h3><span class="muted small">每条都记录了改前值，可回滚</span></div>
      <div class="table-wrap"><table>
        <thead><tr><th>时间</th><th>对象</th><th>动作</th><th class="num">改前 → 改后</th><th>模式</th><th>结果</th><th>操作人</th><th></th></tr></thead>
        <tbody>
          <tr v-if="!execs.length"><td colspan="8" class="empty">还没有执行记录</td></tr>
          <tr v-for="e in execs" :key="e.id">
            <td class="muted">{{ (e.created_at || '').replace('T', ' ') }}</td>
            <td>{{ e.target_name || e.action }}</td>
            <td class="small">{{ e.action }}</td>
            <td class="num">{{ yuan(e.before_value) }} → {{ yuan(e.after_value) }}</td>
            <td><span class="tag" :class="e.dry_run ? 'muted' : 'brand'">{{ e.dry_run ? '模拟' : '真实' }}</span></td>
            <td><span class="tag" :class="e.status === 'success' ? 'ok' : 'danger'">{{ e.status === 'success' ? '成功' : '失败' }}</span></td>
            <td class="muted">{{ e.operator || '' }}</td>
            <td style="text-align:right">
              <span v-if="e.rolled_back_at" class="tag muted">已回滚</span>
              <button v-else-if="!String(e.action).endsWith('_rollback')" class="btn sm ghost" @click="rollback(e.id)">回滚</button>
            </td>
          </tr>
        </tbody>
      </table></div>
    </div>
  </template>`,
};
