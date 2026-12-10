import { ref, onMounted, onUnmounted, inject } from '../vue-api.js';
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

    const phrases = ['亏不亏。', '该不该投。', '哪条在亏。', '先做什么。'];
    const phraseIndex = ref(0);
    let spinTimer = null;
    onMounted(() => {
      spinTimer = setInterval(() => {
        phraseIndex.value = (phraseIndex.value + 1) % phrases.length;
      }, 2200);
    });
    onUnmounted(() => clearInterval(spinTimer));
    return { username, password, hint, hintErr, loading, submit, phrases, phraseIndex };
  },
  template: `
  <div class="login-wrap">
    <div class="aurora" aria-hidden="true"></div>
    <div class="login-stage">
      <div class="login-hero">
        <img class="hero-logo" src="/img/logo.png?v=20261210k" alt="中极圆" width="88" height="88">
        <div class="eyebrow">Plasma · Quiet Finance</div>
        <h1 class="split-text" :aria-label="'先看清' + phrases[phraseIndex]">
          <span class="split-line">先看清</span>
          <span class="split-line">
            <span class="rotator">
              <span class="rot-word" :key="phraseIndex">
                <span class="rot-ch" v-for="(ch, i) in phrases[phraseIndex]" :key="phraseIndex + '-' + i"
                  :style="{ animationDelay: (i * 28) + 'ms' }">{{ ch }}</span>
              </span>
            </span>
          </span>
        </h1>
        <p class="lead">中极圆多店作战台。保本投产、规格拼单价、推广后贡献，确认后才改线上。</p>
        <div class="hero-tags">
          <span class="badge badge-secondary">决策 × 盈亏</span>
          <span class="badge badge-ghost">规格拼单价</span>
          <span class="badge badge-ghost">可回滚</span>
        </div>
      </div>
      <form class="login-card" @submit.prevent="submit" autocomplete="off">
        <div class="brand-row">
          <img class="logo-mark" src="/img/logo-sm.png?v=20261210k" alt="" width="44" height="44">
          <div>
            <strong style="font-size:15px;font-family:var(--font-display)">进入作战台</strong>
            <div class="muted small">作战 · 决策盈亏 · 商品核算</div>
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
