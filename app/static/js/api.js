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
  const data = await res.json().catch(() => ({}));
  if (res.status === 401) {
    // 登录接口的 401 是账号或密码不对，不能一律写成「登录已过期」
    if (data.code === 'bad_credentials') {
      throw new Error(data.error || '用户名或密码不正确');
    }
    if (onUnauthorized) onUnauthorized();
    throw new Error(data.error || '登录已过期');
  }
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
