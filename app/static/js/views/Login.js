import { ref, inject } from '../vue-api.js';
import { api } from '../api.js';
import { state } from '../store.js';

export default {
  name: 'LoginView',
  setup() {
    const username = ref('admin');
    const password = ref('');
    const hint = ref('首次使用请查看 data/初始密码.txt');
    const hintErr = ref(false);
    const loading = ref(false);
    const boot = inject('boot');

    async function submit() {
      hintErr.value = false;
      hint.value = '登录中…';
      loading.value = true;
      try {
        const res = await api('/api/auth/login', {
          method: 'POST',
          body: JSON.stringify({ username: username.value, password: password.value }),
        });
        state.user = res.user;
        hint.value = '首次使用请查看 data/初始密码.txt';
        await boot(res.user);
      } catch (e) {
        hintErr.value = true;
        hint.value = e.message;
      } finally {
        loading.value = false;
      }
    }

    return { username, password, hint, hintErr, loading, submit };
  },
  template: `
  <div class="login-wrap">
    <div class="login-stage">
      <div class="login-hero">
        <div class="eyebrow">Zhongjiyuan Ops</div>
        <h1>中极圆<br>多店运营中台</h1>
        <p class="lead">确定性核算管住不亏钱，一日编排排出先做什么，人工确认后再改线上。拼多多多店 · 本机部署。</p>
      </div>
      <form class="login-card" @submit.prevent="submit" autocomplete="off">
        <div class="brand-row">
          <span class="brand-mark">圆</span>
          <div>
            <strong style="font-size:15px">进入作战台</strong>
            <div class="muted small">日报 / 投产 / 决策 / 交付</div>
          </div>
        </div>
        <label>用户名
          <input v-model="username" required autocomplete="username" placeholder="admin">
        </label>
        <label>密码
          <input v-model="password" type="password" required autocomplete="current-password" placeholder="请输入密码">
        </label>
        <button class="btn primary block" type="submit" :disabled="loading">{{ loading ? '登录中…' : '登 录' }}</button>
        <p class="hint" :class="{ error: hintErr }">{{ hint }}</p>
      </form>
    </div>
  </div>`,
};
