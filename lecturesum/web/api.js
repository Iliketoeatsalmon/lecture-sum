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
  let data = null;
  try { data = await res.json(); } catch (e) { /* empty body */ }
  if (!res.ok) throw { status: res.status, detail: detailText(data && data.detail, res.statusText) };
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
export function upload(path, form, onProgress) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open('POST', path);
    x.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    x.onerror = () => reject({ status: 0, detail: 'เชื่อมต่อเซิร์ฟเวอร์ไม่ได้' });
    x.onload = () => {
      let d = null; try { d = JSON.parse(x.responseText); } catch (e) { /* ignore */ }
      if (x.status >= 200 && x.status < 300) resolve(d);
      else reject({ status: x.status, detail: detailText(d && d.detail, 'ผิดพลาด') });
    };
    x.send(form);
  });
}
