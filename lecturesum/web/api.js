// Thin fetch wrapper. Errors throw {status, detail}.
function detailText(d, fb) {
  if (typeof d === 'string' && d) return d;
  if (Array.isArray(d)) return d.map((x) => (x && x.msg) || (typeof x === 'string' ? x : JSON.stringify(x))).join('; ');
  if (d && typeof d === 'object') return d.msg || d.message || JSON.stringify(d);
  return fb;
}
async function req(method, path, body) {
  const opt = { method, headers: {} };
  if (body instanceof FormData) opt.body = body;
  else if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
  let res;
  try { res = await fetch(path, opt); }
  catch (e) { throw { status: 0, detail: 'เชื่อมต่อเซิร์ฟเวอร์ไม่ได้' }; }
  if (path.startsWith('/api/courses/suggest') && window.LS) window.LS.state.vaultPending = res.headers.get('X-Vault-Pending') === '1';
  let data = null;
  try { data = await res.json(); } catch (e) { /* empty body */ }
  if (!res.ok) throw { status: res.status, detail: detailText(data && data.detail, res.statusText), storage: data && data.storage };
  return data;
}

export const api = {
  get: (p) => req('GET', p),
  post: (p, b) => req('POST', p, b),
  put: (p, b) => req('PUT', p, b),
  patch: (p, b) => req('PATCH', p, b),
  del: (p) => req('DELETE', p),
  // SSE with reconnect backoff; onChange(payload) on every message.
  events(onChange) {
    let delay = 500, es = null, closed = false;
    const open = () => {
      if (closed) return;
      es = new EventSource('/api/events');
      es.onopen = () => { delay = 500; onChange({}); };
      es.onmessage = (m) => { delay = 500; try { onChange(JSON.parse(m.data)); } catch (e) { onChange({}); } };
      es.onerror = () => { es.close(); setTimeout(open, delay); delay = Math.min(delay * 2, 10000); };
    };
    open();
    return () => { closed = true; if (es) es.close(); };
  },
};

// Upload with progress (fetch has no upload progress). Resolves job, rejects {status, detail}.
// The returned promise has .abort(); an aborted upload rejects with {aborted:true}.
export function upload(path, form, onProgress) {
  const x = new XMLHttpRequest();
  const p = new Promise((resolve, reject) => {
    x.open('POST', path);
    x.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    x.onerror = () => reject({ status: 0, detail: 'เชื่อมต่อเซิร์ฟเวอร์ไม่ได้' });
    x.onabort = () => reject({ status: 0, detail: 'ยกเลิกแล้ว', aborted: true });
    x.ontimeout = () => reject({ status: 0, detail: 'หมดเวลาเชื่อมต่อ' });
    x.onload = () => {
      let d = null; try { d = JSON.parse(x.responseText); } catch (e) { /* ignore */ }
      if (x.status >= 200 && x.status < 300) resolve(d);
      else reject({ status: x.status, detail: detailText(d && d.detail, 'ผิดพลาด'), storage: d && d.storage });
    };
    x.send(form);
  });
  p.abort = () => x.abort();
  return p;
}

// Raw chunk POST for the recorder. Never throws: {status, data} (status 0 = network error).
export async function postRaw(path, blob) {
  const ac = new AbortController();
  const to = setTimeout(() => ac.abort(), 30000);
  try {
    const res = await fetch(path, { method: 'POST', body: blob, signal: ac.signal, headers: { 'Content-Type': 'application/octet-stream' } });
    let data = null;
    try { data = await res.json(); } catch (e) { /* ignore */ }
    return { status: res.status, data };
  } catch (e) { return { status: 0, data: null }; } // network error or 30 s timeout: caller retries
  finally { clearTimeout(to); }
}
