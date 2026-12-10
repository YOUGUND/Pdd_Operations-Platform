import { onMounted, onUnmounted } from './vue-api.js';

/** 挂载时拉数，并响应 ec-refresh 做软刷新（不卸载整页）。 */
export function useDataLoad(load) {
  const onRefresh = () => load({ soft: true });
  onMounted(() => {
    load();
    window.addEventListener('ec-refresh', onRefresh);
  });
  onUnmounted(() => window.removeEventListener('ec-refresh', onRefresh));
}
