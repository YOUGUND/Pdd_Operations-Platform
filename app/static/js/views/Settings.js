import { ref, onMounted, inject } from '../vue-api.js';
import { api } from '../api.js';
import { state } from '../store.js';
import { num } from '../format.js';

export default {
  name: 'SettingsView',
  setup() {
    const toast = inject('toast');
    const loading = ref(true);
    const data = ref(null);
    const form = ref({});
    const syncDays = ref('3');
    const ragQuery = ref('搜索 先收 加投');
    const ragHits = ref([]);
    const ragUrl = ref('');
    const ragBusy = ref(false);
    const filesBusy = ref(false);

    async function load() {
      loading.value = true;
      try {
        data.value = await api('/api/settings');
        state.demo = !!data.value.demo;
        state.stores = data.value.shops || [];
        const g = data.value.guard || {};
        const j = data.value.jst || {};
        const l = data.value.llm || {};
        const a = data.value.app || {};
        form.value = {
          cid: '',
          secret: '',
          redirect: a.redirect_uri || '',
          fee: (g.platform_fee_rate * 100).toFixed(2),
          target: (g.target_margin * 100).toFixed(0),
          min: (g.min_margin * 100).toFixed(0),
          limit: g.daily_exec_limit,
          pdelta: (g.max_price_delta * 100).toFixed(1),
          bdelta: (g.max_bid_delta * 100).toFixed(0),
          mode: g.exec_mode || 'dry_run',
          jpid: j.partnerid || '',
          jpkey: '',
          jtoken: '',
          jbase: j.base || '',
          lenabled: l.enabled ? '1' : '0',
          lbase: l.base_url || '',
          lmodel: l.model || '',
          lkey: '',
        };
      } catch (e) {
        toast(e.message, 'error');
      } finally {
        loading.value = false;
      }
    }

    async function saveApp() {
      try {
        const payload = { redirect_uri: form.value.redirect };
        if (form.value.cid) payload.client_id = form.value.cid;
        if (form.value.secret) payload.client_secret = form.value.secret;
        await api('/api/settings/app', { method: 'POST', body: JSON.stringify(payload) });
        toast('已保存', 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    async function selftest() {
      try {
        const r = await api('/api/sync/selftest');
        toast(r.message || (r.ok ? '连通正常' : '失败'), r.ok ? 'ok' : 'error');
      } catch (e) { toast(e.message, 'error'); }
    }

    async function authUrl() {
      try {
        const r = await api('/api/settings/auth-url');
        if (r.url) location.href = r.url;
        else toast('未返回授权地址', 'error');
      } catch (e) { toast(e.message, 'error'); }
    }

    async function runSync() {
      try {
        const r = await api('/api/sync/run', { method: 'POST', body: JSON.stringify({ days: Number(syncDays.value) }) });
        if (r.shops === 0) toast('还没有授权真实店铺', 'error');
        else if (r.errors?.length) toast('部分失败：' + r.errors[0], 'error');
        else toast(`同步完成，共 ${r.shops} 家店铺`, 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    async function saveGuard() {
      try {
        await api('/api/params', {
          method: 'POST',
          body: JSON.stringify({
            platform_fee_rate: Number(form.value.fee) / 100,
            target_margin: Number(form.value.target) / 100,
            min_margin: Number(form.value.min) / 100,
            daily_exec_limit: Number(form.value.limit),
            max_price_delta: Number(form.value.pdelta) / 100,
            max_bid_delta: Number(form.value.bdelta) / 100,
            exec_mode: form.value.mode,
          }),
        });
        toast('护栏已保存', 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    async function saveJst() {
      try {
        const payload = {
          jst_partnerid: form.value.jpid,
          jst_base: form.value.jbase,
        };
        if (form.value.jpkey) payload.jst_partnerkey = form.value.jpkey;
        if (form.value.jtoken) payload.jst_token = form.value.jtoken;
        await api('/api/params', { method: 'POST', body: JSON.stringify(payload) });
        toast('聚水潭配置已保存', 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    async function saveLlm() {
      try {
        const payload = {
          llm_enabled: form.value.lenabled === '1',
          llm_base_url: form.value.lbase,
          llm_model: form.value.lmodel,
        };
        if (form.value.lkey) payload.llm_api_key = form.value.lkey;
        await api('/api/params', { method: 'POST', body: JSON.stringify(payload) });
        toast('模型配置已保存', 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    async function testLlm() {
      try {
        const r = await api('/api/llm/test');
        toast(r.message || '测试完成', r.ok ? 'ok' : 'error');
      } catch (e) { toast(e.message, 'error'); }
    }

    async function changePass() {
      const old = prompt('当前密码：');
      if (old === null) return;
      const n1 = prompt('新密码：');
      if (!n1) return;
      const n2 = prompt('再输入一次新密码：');
      if (n1 !== n2) return toast('两次密码不一致', 'error');
      try {
        const r = await api('/api/auth/password', { method: 'POST', body: JSON.stringify({ old, new: n1 }) });
        toast(r.message || '已修改', 'ok');
      } catch (e) { toast(e.message, 'error'); }
    }

    async function seedDemo() {
      try {
        await api('/api/settings/demo', { method: 'POST' });
        toast('演示数据已重建', 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    async function clearDemo() {
      if (!confirm('清空演示数据？')) return;
      try {
        await api('/api/settings/clear-demo', { method: 'POST' });
        toast('已清空', 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
    }

    async function reindexRag() {
      ragBusy.value = true;
      try {
        const r = await api('/api/rag/reindex', { method: 'POST', body: JSON.stringify({ force: true }) });
        toast(`知识库已重建：${r.stats?.docs || 0} 篇 / ${r.stats?.chunks || 0} 块`, 'ok');
        await load();
      } catch (e) { toast(e.message, 'error'); }
      finally { ragBusy.value = false; }
    }

    async function searchRag() {
      ragBusy.value = true;
      try {
        const q = encodeURIComponent(ragQuery.value || '');
        const r = await api(`/api/rag/search?q=${q}&top=5`);
        ragHits.value = r.hits || [];
        toast(ragHits.value.length ? `命中 ${ragHits.value.length} 段` : '无命中', ragHits.value.length ? 'ok' : 'error');
      } catch (e) { toast(e.message, 'error'); }
      finally { ragBusy.value = false; }
    }

    async function ingestRagUrl() {
      if (!ragUrl.value.trim()) return toast('先填网页链接', 'error');
      ragBusy.value = true;
      try {
        const r = await api('/api/rag/ingest-url', {
          method: 'POST',
          body: JSON.stringify({ url: ragUrl.value.trim(), save: true }),
        });
        if (!r.ok) toast(r.error || '入库失败', 'error');
        else {
          toast(`已入库：${r.title || r.source}（${r.chunks || 0} 块）`, 'ok');
          ragUrl.value = '';
          await load();
        }
      } catch (e) { toast(e.message, 'error'); }
      finally { ragBusy.value = false; }
    }

    async function refreshFiles() {
      filesBusy.value = true;
      try {
        const r = await api('/api/files/refresh', { method: 'POST', body: '{}' });
        const n = (r.shops || []).length;
        toast(r.ok ? `已从文件夹刷新 ${n} 家店` : (r.errors?.[0] || '刷新失败'), r.ok ? 'ok' : 'error');
        await load();
      } catch (e) { toast(e.message, 'error'); }
      finally { filesBusy.value = false; }
    }

    onMounted(load);
    return {
      loading, data, form, syncDays, state, num,
      ragQuery, ragHits, ragUrl, ragBusy, filesBusy,
      saveApp, selftest, authUrl, runSync, saveGuard, saveJst, saveLlm, testLlm,
      changePass, seedDemo, clearDemo, reindexRag, searchRag, ingestRagUrl, refreshFiles,
    };
  },
  template: `
  <div v-if="loading" class="card"><div class="empty">加载中…</div></div>
  <template v-else-if="data">
    <div class="grid half">
      <div class="card">
        <div class="card-head"><h3>拼多多应用凭证</h3>
          <span class="tag" :class="data.app.configured ? 'ok' : 'muted'">{{ data.app.configured ? '已配置' : '未配置' }}</span></div>
        <div class="form-row"><label>client_id</label><input v-model="form.cid" :placeholder="data.app.client_id || 'App Key'"></div>
        <div class="form-row"><label>client_secret（留空不改）</label><input v-model="form.secret" type="password" placeholder="••••••••"></div>
        <div class="form-row"><label>授权回调地址</label><input v-model="form.redirect"></div>
        <div class="form-actions" style="justify-content:flex-start">
          <button class="btn primary sm" @click="saveApp">保存配置</button>
          <button class="btn sm" @click="selftest">连通性自检</button>
        </div>
      </div>
      <div class="card">
        <div class="card-head"><h3>店铺授权</h3>
          <button class="btn primary sm" @click="authUrl">＋ 授权新店铺</button></div>
        <div class="table-wrap"><table>
          <thead><tr><th>店铺</th><th>类型</th><th class="num">Token 剩余</th><th>状态</th></tr></thead>
          <tbody>
            <tr v-if="!data.shops.length"><td colspan="4" class="empty">还没有店铺</td></tr>
            <tr v-for="s in data.shops" :key="s.id">
              <td>{{ s.mall_name }}</td>
              <td><span class="tag" :class="s.is_demo ? 'muted' : 'brand'">{{ s.is_demo ? '演示' : '真实' }}</span></td>
              <td class="num">{{ s.token_valid_days > 0 ? s.token_valid_days + ' 天' : '—' }}</td>
              <td><span class="tag" :class="s.status === 'authorized' ? 'ok' : 'warn'">{{ s.status === 'authorized' ? '已授权' : s.status }}</span></td>
            </tr>
          </tbody>
        </table></div>
      </div>
    </div>

    <div class="grid half">
      <div class="card">
        <div class="card-head"><h3>数据同步</h3></div>
        <div class="filters" style="margin-bottom:12px">
          <label class="muted small">同步最近</label>
          <select v-model="syncDays">
            <option value="1">1 天</option><option value="3">3 天</option>
            <option value="7">7 天</option><option value="30">30 天</option>
          </select>
          <button class="btn primary sm" @click="runSync">立即同步</button>
        </div>
        <div class="table-wrap" style="max-height:260px"><table>
          <thead><tr><th>类型</th><th>状态</th><th class="num">行数</th><th>完成时间</th></tr></thead>
          <tbody>
            <tr v-if="!data.logs.length"><td colspan="4" class="empty">暂无记录</td></tr>
            <tr v-for="l in data.logs" :key="l.id || (l.started_at+l.kind)">
              <td>{{ ({ orders:'订单', goods:'商品', ads:'推广', ad_targets:'单元', ops_daily:'日闭环' })[l.kind] || l.kind }}</td>
              <td><span class="tag" :class="l.status === 'success' ? 'ok' : l.status === 'error' ? 'danger' : 'muted'">{{ l.status }}</span></td>
              <td class="num">{{ num(l.rows) }}</td>
              <td class="muted">{{ (l.finished_at || '').replace('T', ' ') || '—' }}</td>
            </tr>
          </tbody>
        </table></div>
      </div>
      <div class="card">
        <div class="card-head"><h3>账号与数据</h3></div>
        <div class="kv">
          <dt>当前账号</dt><dd>{{ state.user?.username }}（{{ state.user?.role === 'admin' ? '管理员' : '查看者' }}）</dd>
          <dt>数据模式</dt><dd>
            <span class="tag" :class="data.demo ? 'brand' : 'ok'">{{ data.demo ? '演示数据' : '真实数据' }}</span>
          </dd>
        </div>
        <div class="filters" style="margin-top:14px">
          <button class="btn sm" @click="changePass">修改密码</button>
          <button class="btn sm" @click="seedDemo">重建演示数据</button>
          <button class="btn sm danger" @click="clearDemo">清空演示数据</button>
        </div>
        <p class="note" style="margin-top:12px">计划任务：python tools/ops_daily.py --sync</p>
      </div>
    </div>

    <div class="grid half">
      <div class="card">
        <div class="card-head"><h3>经营护栏</h3>
          <span class="tag" :class="form.mode === 'live' ? 'danger' : 'ok'">{{ form.mode === 'live' ? '真实执行模式' : '模拟模式' }}</span></div>
        <div class="split">
          <div class="form-row"><label>平台费率 %</label><input type="number" step="0.01" v-model="form.fee"></div>
          <div class="form-row"><label>目标毛利率 %</label><input type="number" v-model="form.target"></div>
        </div>
        <div class="split">
          <div class="form-row"><label>最低毛利率 %</label><input type="number" v-model="form.min"></div>
          <div class="form-row"><label>每日执行上限</label><input type="number" v-model="form.limit"></div>
        </div>
        <div class="split">
          <div class="form-row"><label>单次调价上限 %</label><input type="number" step="0.1" v-model="form.pdelta"></div>
          <div class="form-row"><label>单次出价上限 %</label><input type="number" v-model="form.bdelta"></div>
        </div>
        <div class="form-row"><label>执行模式</label>
          <select v-model="form.mode">
            <option value="dry_run">模拟（只记录不改线上）</option>
            <option value="live">真实执行</option>
          </select>
        </div>
        <button class="btn primary sm" @click="saveGuard">保存护栏</button>
      </div>
      <div class="card">
        <div class="card-head"><h3>数据源与模型</h3></div>
        <div class="section-title">聚水潭</div>
        <div class="split">
          <div class="form-row"><label>partnerid</label><input v-model="form.jpid"></div>
          <div class="form-row"><label>partnerkey</label><input type="password" v-model="form.jpkey" :placeholder="data.jst.configured ? '已配置，留空不改' : ''"></div>
        </div>
        <div class="split">
          <div class="form-row"><label>token</label><input type="password" v-model="form.jtoken"></div>
          <div class="form-row"><label>接口地址</label><input v-model="form.jbase"></div>
        </div>
        <button class="btn sm" @click="saveJst">保存聚水潭配置</button>
        <div class="setting-block">
          <div class="section-title">大模型（可选）</div>
          <div class="form-row"><label>启用</label>
            <select v-model="form.lenabled"><option value="0">关闭</option><option value="1">开启</option></select>
          </div>
          <div class="split">
            <div class="form-row"><label>接口地址</label><input v-model="form.lbase"></div>
            <div class="form-row"><label>模型</label><input v-model="form.lmodel"></div>
          </div>
          <div class="form-row"><label>API Key</label><input type="password" v-model="form.lkey" :placeholder="data.llm.has_key ? '已配置，留空不改' : 'sk-...'"></div>
          <div class="filters">
            <button class="btn sm" @click="saveLlm">保存</button>
            <button class="btn sm" @click="testLlm">测试模型</button>
          </div>
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <div class="card-head"><h3>账号文件夹数据</h3>
        <button class="btn primary sm" :disabled="filesBusy" @click="refreshFiles">从文件夹刷新</button></div>
      <p class="note">目录：{{ data.files?.root || 'accounts/' }}。例：盛食达/店铺售卖价格.xlsx + 订单/ + 推广/；公用成本 _shared/成本.xlsx。商品ID对齐销量推广；商品编码按 *N / A+B 展开成本。登录自动刷新。</p>
      <div class="kv" style="margin-top:8px">
        <dt>公用成本</dt><dd>{{ data.files?.shared_costs ? '已找到' : '未放 costs.csv' }}</dd>
        <dt>上次刷新</dt><dd>{{ (data.files?.last_refresh || '—').replace('T', ' ') }}</dd>
      </div>
      <div class="table-wrap" style="max-height:260px;margin-top:10px">
        <table>
          <thead><tr><th>账号</th><th>店铺</th><th>售价</th><th class="num">订单文件</th><th class="num">推广文件</th></tr></thead>
          <tbody>
            <tr v-if="!(data.files?.accounts || []).length"><td colspan="5" class="empty">还没有账号文件夹，见 accounts/README.md</td></tr>
            <template v-for="acc in (data.files?.accounts || [])" :key="acc.name">
              <tr v-for="s in acc.shops" :key="acc.name + '/' + s.name">
                <td>{{ acc.name }}</td>
                <td>{{ s.name }}</td>
                <td><span class="tag" :class="s.prices ? 'ok' : 'muted'">{{ s.prices ? '有' : '无' }}</span></td>
                <td class="num">{{ s.orders }}</td>
                <td class="num">{{ s.ads }}</td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <div class="card-head"><h3>方法知识库（RAG）</h3>
        <span class="tag brand">{{ data.rag?.docs || 0 }} 篇 / {{ data.rag?.chunks || 0 }} 块</span></div>
      <p class="note">材料目录：knowledge/。Agent 建议时会按今日分档检索投放方法。可放本地文档，或粘贴公开网页链接入库（请自行确认版权）。</p>
      <div class="filters" style="margin:12px 0">
        <button class="btn primary sm" :disabled="ragBusy" @click="reindexRag">重建知识库</button>
        <input v-model="ragQuery" placeholder="检索词，如：搜索 先收" style="min-width:220px">
        <button class="btn sm" :disabled="ragBusy" @click="searchRag">试检索</button>
      </div>
      <div class="split">
        <div class="form-row" style="flex:1"><label>网页入库</label>
          <input v-model="ragUrl" placeholder="https://..."></div>
        <div class="form-actions" style="align-items:flex-end">
          <button class="btn sm" :disabled="ragBusy" @click="ingestRagUrl">抓取入库</button>
        </div>
      </div>
      <div class="table-wrap" style="max-height:280px;margin-top:8px" v-if="ragHits.length">
        <table>
          <thead><tr><th>文档</th><th>段落</th><th class="num">分</th></tr></thead>
          <tbody>
            <tr v-for="h in ragHits" :key="h.id">
              <td>{{ h.title }}<div class="muted small">{{ h.source }}</div></td>
              <td>{{ (h.heading || '') + ' — ' + (h.body || '').slice(0, 120) }}…</td>
              <td class="num">{{ h.score }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </template>`,
};
