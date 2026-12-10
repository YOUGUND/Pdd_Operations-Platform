import { computed, ref, provide, onMounted, onUnmounted, watch } from './vue-api.js';
import { api, setAuthHandlers } from './api.js';
import { state, toast as pushToast, parseRoute, rangeLabel, VIEWS } from './store.js';
import Login from './views/Login.js';
import Overview from './views/Overview.js';
import Roi from './views/Roi.js';
import Hub from './views/Hub.js';
import Report from './views/Report.js';
import Goods from './views/Goods.js';
import Costs from './views/Costs.js';
import Competitors from './views/Competitors.js';
import Settings from './views/Settings.js';

const VIEW_MAP = {
  overview: Overview,
  roi: Roi,
  hub: Hub,
  report: Report,
  goods: Goods,
  costs: Costs,
  competitors: Competitors,
  settings: Settings,
};

export default {
  name: 'App',
  components: { Login },
  setup() {
    const booting = ref(true);
    const syncing = ref(false);
    const modal = ref({ show: false, title: '', content: null });
    const menuOpen = ref(false);
    const menuClosing = ref(false);
    const navItems = VIEWS;
    const toggleLines = ['菜单', '关闭', '菜单', '关闭', '菜单', '关闭'];
    let menuTimer = null;

    function toast(msg, type = '') {
      pushToast(msg, type);
    }

    function openModal({ title, content }) {
      modal.value = { show: true, title, content };
    }
    function closeModal() {
      modal.value = { show: false, title: '', content: null };
    }

    async function loadStores() {
      try {
        const s = await api('/api/settings');
        state.stores = s.shops || [];
        state.demo = !!s.demo;
      } catch (_) { /* ignore */ }
    }

    async function forcePasswordChange() {
      toast('请先修改初始密码', 'error');
      const old = prompt('当前密码（初始密码）：');
      if (old === null) return;
      const n1 = prompt('新密码：');
      if (!n1) return;
      const n2 = prompt('再输入一次：');
      if (n1 !== n2) return toast('两次不一致', 'error');
      try {
        await api('/api/auth/password', { method: 'POST', body: JSON.stringify({ old, new: n1 }) });
        toast('密码已修改', 'ok');
        if (state.user) state.user.must_change = false;
      } catch (e) {
        toast(e.message, 'error');
      }
    }

    async function boot(user) {
      if (user) state.user = user;
      try {
        if (state.user?.role === 'admin') {
          await api('/api/files/refresh', { method: 'POST', body: '{}' });
        }
      } catch (_) { /* 文件夹不存在时忽略 */ }
      await loadStores();
      if (state.user?.must_change) await forcePasswordChange();
      parseRoute();
      if (!location.hash) location.hash = '#/overview';
    }

    setAuthHandlers({
      unauthorized: () => { state.user = null; },
      mustChange: () => forcePasswordChange(),
    });

    provide('toast', toast);
    provide('boot', boot);
    provide('openModal', openModal);
    provide('closeModal', closeModal);
    provide('reloadStores', loadStores);

    const currentView = computed(() => VIEW_MAP[state.view] || Overview);
    const label = computed(() => rangeLabel());
    const viewLabel = computed(() => VIEWS.find((v) => v.id === state.view)?.label || '');

    function closeMenu() {
      if (!menuOpen.value) return;
      menuOpen.value = false;
      menuClosing.value = true;
      clearTimeout(menuTimer);
      menuTimer = setTimeout(() => { menuClosing.value = false; }, 360);
    }

    function toggleMenu() {
      if (menuOpen.value) {
        closeMenu();
        return;
      }
      clearTimeout(menuTimer);
      menuClosing.value = false;
      menuOpen.value = true;
    }

    function onMenuPointer(e) {
      if (!menuOpen.value) return;
      const t = e.target;
      if (t?.closest?.('.sm-panel') || t?.closest?.('.sm-toggle')) return;
      closeMenu();
    }

    function onMenuKey(e) {
      if (e.key === 'Escape') closeMenu();
    }

    function go(id) {
      location.hash = '#/' + id;
      closeMenu();
    }

    async function logout() {
      await api('/api/auth/logout', { method: 'POST' }).catch(() => {});
      state.user = null;
    }

    async function runSync() {
      syncing.value = true;
      try {
        const r = await api('/api/sync/run', { method: 'POST', body: JSON.stringify({ days: 3 }) });
        if (r.shops === 0) toast('还没有授权真实店铺，当前是演示数据', 'error');
        else if (r.errors?.length) toast('部分失败：' + r.errors[0], 'error');
        else toast(`同步完成，共 ${r.shops} 家店铺`, 'ok');
        window.dispatchEvent(new CustomEvent('ec-refresh'));
        parseRoute();
      } catch (e) {
        toast(e.message, 'error');
      } finally {
        syncing.value = false;
      }
    }

    function setDays(d) {
      state.custom = false;
      state.days = d;
      window.dispatchEvent(new CustomEvent('ec-refresh'));
    }

    onMounted(async () => {
      try {
        const me = await fetch('/api/auth/me', { credentials: 'same-origin' })
          .then((r) => (r.ok ? r.json() : null))
          .catch(() => null);
        if (me?.user) {
          state.user = me.user;
          await boot(me.user);
        }
      } finally {
        booting.value = false;
      }
      window.addEventListener('hashchange', () => parseRoute());
      document.addEventListener('mousedown', onMenuPointer);
      window.addEventListener('keydown', onMenuKey);
    });

    onUnmounted(() => {
      clearTimeout(menuTimer);
      document.removeEventListener('mousedown', onMenuPointer);
      window.removeEventListener('keydown', onMenuKey);
    });

    // 店铺/日期变更只异步刷数据，不再销毁重建整页组件
    watch(() => [state.shop, state.days, state.custom, state.start, state.end], () => {
      window.dispatchEvent(new CustomEvent('ec-refresh'));
    });

    function softRefresh() {
      window.dispatchEvent(new CustomEvent('ec-refresh'));
    }

    return {
      state, navItems, booting, syncing, modal, currentView, label, viewLabel,
      menuOpen, menuClosing, toggleLines,
      go, logout, runSync, setDays, closeModal, toast, toggleMenu, softRefresh,
    };
  },
  template: `
  <Login v-if="!state.user && !booting" />
  <div v-else-if="booting" class="login-wrap"><div class="empty">启动中…</div></div>
  <div v-else class="app">
    <main class="main">
      <header class="topbar">
        <div class="top-brand">
          <img class="logo-mark" src="/img/logo-sm.png?v=20261210k" alt="中极圆" width="36" height="36">
          <div class="name">
            <strong>中极圆</strong>
            <span>{{ viewLabel }}</span>
          </div>
        </div>
        <div class="filters">
          <div class="jelly-radio" v-show="state.view !== 'roi'" role="group" aria-label="时间范围">
            <button type="button" class="jelly-chip" :class="{ on: !state.custom && state.days === 1 }" @click="setDays(1)">今日</button>
            <button type="button" class="jelly-chip" :class="{ on: !state.custom && state.days === 7 }" @click="setDays(7)">近 7 天</button>
            <button type="button" class="jelly-chip" :class="{ on: !state.custom && state.days === 30 }" @click="setDays(30)">近 30 天</button>
          </div>
          <select v-model="state.shop">
            <option value="">全部店铺</option>
            <option v-for="s in state.stores" :key="s.id" :value="String(s.id)">{{ s.mall_name }}</option>
          </select>
          <span class="muted small">{{ label }}</span>
        </div>
        <div class="top-actions">
          <button class="btn ghost sm" @click="softRefresh">刷新</button>
          <button class="btn primary sm" :disabled="syncing" @click="runSync">{{ syncing ? '同步中…' : '同步数据' }}</button>
        </div>
      </header>
      <section class="view">
        <component :is="currentView" :key="state.view" />
      </section>
    </main>

    <div class="sm-scope" :class="{ 'is-open': menuOpen, 'is-closing': menuClosing }">
      <div class="sm-prelayers" aria-hidden="true">
        <div class="sm-prelayer" style="background:#839992"></div>
        <div class="sm-prelayer" style="background:#173130"></div>
      </div>
      <aside class="sm-panel" :aria-hidden="menuOpen ? 'false' : 'true'">
        <div class="sm-panel-inner">
          <ul class="sm-panel-list" data-numbering>
            <li v-for="(v, i) in navItems" :key="v.id" class="sm-panel-itemWrap">
              <a href="javascript:;" class="sm-panel-item" :class="{ active: state.view === v.id }" :style="{ '--i': i }" @click="go(v.id)">
                <span class="sm-panel-itemLabel">{{ v.label }}</span>
              </a>
            </li>
          </ul>
          <div class="sm-socials">
            <p class="sm-socials-title">账户</p>
            <div class="sm-socials-list">
              <span class="sm-socials-link is-static">{{ state.user && state.user.username }}</span>
              <button type="button" class="sm-socials-link" @click="logout">退出登录</button>
              <span v-if="state.demo" class="sm-socials-link is-static">演示数据</span>
            </div>
          </div>
        </div>
      </aside>
      <div class="sm-header">
        <button type="button" class="sm-toggle" :aria-expanded="menuOpen ? 'true' : 'false'" aria-label="菜单" @click.stop="toggleMenu">
          <span class="sm-toggle-textWrap" aria-hidden="true">
            <span class="sm-toggle-textInner">
              <span v-for="(line, i) in toggleLines" :key="i" class="sm-toggle-line">{{ line }}</span>
            </span>
          </span>
          <span class="sm-icon" aria-hidden="true">
            <span class="sm-icon-line h"></span>
            <span class="sm-icon-line v"></span>
          </span>
        </button>
      </div>
    </div>
  </div>

  <div v-if="state.toast.show" class="toast" :class="state.toast.type">{{ state.toast.msg }}</div>

  <div v-if="modal.show" class="modal" @click.self="closeModal">
    <div class="modal-card" v-if="modal.content?.type === 'proposal'">
      <h3>{{ modal.title }}</h3>
      <div class="kv" style="margin-bottom:12px">
        <dt>当前值</dt><dd>{{ (modal.content.p.current_value/100).toFixed(2) }} 元</dd>
        <dt>建议值</dt><dd><b>{{ (modal.content.p.suggested_value/100).toFixed(2) }} 元</b>（{{ modal.content.d.delta_pct > 0 ? '+' : '' }}{{ modal.content.d.delta_pct }}%）</dd>
        <dt>店铺</dt><dd>{{ modal.content.d.shop }}</dd>
        <dt>执行接口</dt><dd class="code">{{ modal.content.d.api }}</dd>
        <dt>风险</dt><dd>{{ modal.content.p.reason }}</dd>
      </div>
      <div class="section-title">数据依据</div>
      <div class="ev-grid">
        <div class="ev" v-for="e in modal.content.evid" :key="e.k">
          <span class="muted">{{ e.k }}</span><b>{{ e.text }}</b>
        </div>
      </div>
      <p v-if="modal.content.p.narrative" class="note" style="margin-top:12px">{{ modal.content.p.narrative }}</p>
      <div class="form-actions">
        <button class="btn" @click="closeModal">取消</button>
        <button class="btn sm" @click="modal.content.onAi">AI 解读</button>
        <button class="btn" @click="modal.content.onDry">模拟执行</button>
        <button class="btn primary" :disabled="!modal.content.canLive" @click="modal.content.onLive">真实执行</button>
      </div>
    </div>
    <div class="modal-card" v-else-if="modal.content?.type === 'competitor'">
      <h3>{{ modal.title }}</h3>
      <div class="form-row"><label>竞品标题</label><input v-model="modal.content.draft.title"></div>
      <div class="split">
        <div class="form-row"><label>竞品店铺</label><input v-model="modal.content.draft.shop_name"></div>
        <div class="form-row"><label>竞品价格（元）</label><input type="number" step="0.01" v-model="modal.content.draft.price"></div>
      </div>
      <div class="split">
        <div class="form-row"><label>优惠信息</label><input v-model="modal.content.draft.coupon"></div>
        <div class="form-row"><label>备注</label><input v-model="modal.content.draft.note"></div>
      </div>
      <div class="form-actions">
        <button class="btn" @click="closeModal">取消</button>
        <button class="btn primary" @click="modal.content.onSave">保存</button>
      </div>
    </div>
    <div class="modal-card" v-else>
      <h3>{{ modal.title }}</h3>
      <div class="form-actions"><button class="btn" @click="closeModal">关闭</button></div>
    </div>
  </div>`,
};
