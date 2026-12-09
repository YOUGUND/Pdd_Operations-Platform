/** fetch 封装：同原 app.js 的 api() */

let onUnauthorized = null;
let onMustChange = null;

export function setAuthHandlers({ unauthorized, mustChange } = {}) {
  onUnauthorized = unauthorized || null;
  onMustChange = mustChange || null;
}

export async function api(path, opts = {}) {
  const res = await fetch(path, {
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
    ...opts,
  });
  if (res.status === 401) {
    if (onUnauthorized) onUnauthorized();
    throw new Error('登录已过期');
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (data.code === 'must_change_password' && onMustChange) onMustChange();
    throw new Error(data.error || `请求失败（${res.status}）`);
  }
  return data;
}

export async function readCsvText(file) {
  const buf = await file.arrayBuffer();
  let text = new TextDecoder('utf-8').decode(buf);
  if (text.includes('\uFFFD')) {
    try {
      text = new TextDecoder('gbk').decode(buf);
    } catch (_) { /* keep utf-8 */ }
  }
  return text.replace(/^\uFEFF/, '');
}
