/** Vue 3 API 转发：依赖 index.html 先加载的全局 Vue（含编译器）。 */
const V = window.Vue;
if (!V) {
  throw new Error('Vue 未加载：请检查 index.html 中的 vendor/CDN 脚本');
}

export const {
  createApp,
  ref,
  reactive,
  computed,
  watch,
  onMounted,
  onUnmounted,
  provide,
  inject,
  nextTick,
  h,
  toRef,
  toRefs,
} = V;
