import { api, postRaw } from './api.js';

const MIMES = ['audio/mp4', 'audio/webm;codecs=opus', 'audio/webm'];
const SLICE_MS = 10000, MAX_QUEUE = 30, WARN_BACKLOG = 3, DRAIN_MS = 20000;

const MIC_TIMEOUT_MS = 15000;
// Inside pywebview getUserMedia can hang forever (permission delegate); abort and stop any late stream.
function getMic() {
  const p = navigator.mediaDevices.getUserMedia({ audio: true });
  if (!window.pywebview) return p;
  return new Promise((resolve, reject) => {
    let late = false;
    const to = setTimeout(() => { late = true; const e = new Error('mic timeout'); e.code = 'mictimeout'; reject(e); }, MIC_TIMEOUT_MS);
    p.then((s) => { clearTimeout(to); if (late) s.getTracks().forEach((t) => t.stop()); else resolve(s); },
      (e) => { clearTimeout(to); if (!late) reject(e); });
  });
}

export function pickMime() {
  if (typeof MediaRecorder === 'undefined') return null;
  return MIMES.find((m) => MediaRecorder.isTypeSupported(m)) || '';
}

// createRecorder({onLevel(0..1), onTime(sec), onState(state, info)}) -> {start, stop, pin, active}
// states: idle | recording | stopping | ended | error ; info = {backlog, warn, error, job}
export function createRecorder({ onLevel = () => {}, onTime = () => {}, onState = () => {} } = {}) {
  let st = 'idle', job = null, mr = null, stream = null, actx = null, wake = null;
  let seq = 0, queue = [], pumping = false, fatal = null, diskFull = false;
  let t0 = 0, tick = null, lvl = null, finished = null;

  const emit = (extra = {}) => onState(st, { backlog: queue.length, warn: queue.length > WARN_BACKLOG, ...extra });
  const elapsed = () => (performance.now() - t0) / 1000;
  const guard = (e) => { if (st === 'recording' || st === 'stopping' || st === 'error') { e.preventDefault(); e.returnValue = ''; } };
  const onVis = () => { if (document.visibilityState === 'visible' && st === 'recording') lockScreen(); };

  async function lockScreen() {
    try { if (navigator.wakeLock) wake = await navigator.wakeLock.request('screen'); } catch (e) { /* best effort */ }
  }
  function cleanup() {
    clearInterval(tick); clearInterval(lvl);
    if (stream) stream.getTracks().forEach((t) => t.stop());
    if (actx) { try { actx.close(); } catch (e) { /* ignore */ } }
    if (wake) { try { wake.release(); } catch (e) { /* ignore */ } }
    stream = actx = wake = null;
    document.removeEventListener('visibilitychange', onVis);
  }
  const unguard = () => window.removeEventListener('beforeunload', guard);
  function meter() {
    try {
      actx = new (window.AudioContext || window.webkitAudioContext)();
      const an = actx.createAnalyser();
      an.fftSize = 256;
      actx.createMediaStreamSource(stream).connect(an);
      const buf = new Uint8Array(an.fftSize);
      lvl = setInterval(() => {
        an.getByteTimeDomainData(buf);
        let sum = 0;
        for (const v of buf) { const d = (v - 128) / 128; sum += d * d; }
        onLevel(Math.min(1, Math.sqrt(sum / buf.length) * 3));
      }, 80);
    } catch (e) { /* meter is optional */ }
  }

  // Ordered upload loop with exponential backoff; resolves when queue is empty or fatal.
  async function pump() {
    if (pumping) return;
    pumping = true;
    let delay = 1000;
    while (queue.length && !fatal) {
      const c = queue[0];
      const r = await postRaw(`/api/recordings/${encodeURIComponent(job.id)}/chunk?seq=${c.seq}`, c.blob);
      if (r.status >= 200 && r.status < 300) { queue.shift(); delay = 1000; emit(); continue; }
      if (r.status === 409) {
        const exp = r.data && r.data.expected;
        if (typeof exp === 'number' && queue.some((q) => q.seq === exp)) {
          queue = queue.filter((q) => q.seq >= exp); emit(); continue; // resend from expected
        }
        fail((r.data && r.data.detail) || 'ลำดับเสียงไม่ตรงกับเซิร์ฟเวอร์ — ต้องเริ่มอัดใหม่');
      } else if (r.status === 507) { diskFull = true; fail('ดิสก์เต็ม — เก็บส่วนที่อัดได้แล้ว'); }
      else if (r.status === 0 || r.status >= 500) {
        emit({ retrying: true });
        await new Promise((res) => setTimeout(res, delay));
        delay = Math.min(delay * 2, 15000);
      } else fail((r.data && r.data.detail) || `อัปโหลดไม่สำเร็จ (${r.status})`);
    }
    pumping = false;
  }

  function fail(msg) {
    if (fatal) return;
    fatal = msg;
    if (mr && mr.state !== 'inactive') { try { mr.stop(); } catch (e) { /* ignore */ } }
    cleanup();
    if (st !== 'stopping') {
      st = 'error'; emit({ error: msg });
      if (!diskFull) window.LS.toast(msg + ' — ส่วนที่ส่งไปแล้วถูกเก็บไว้ กด หยุด แล้วใช้ "ประมวลผลส่วนที่อัดได้"', 'err');
    }
  }

  function push(blob) {
    if (!blob || !blob.size || fatal) return;
    queue.push({ seq: seq++, blob });
    if (queue.length > MAX_QUEUE) { fail('อัปโหลดไม่ทัน — หยุดอัดเพื่อไม่ให้หน่วยความจำเต็ม'); return; }
    emit(); pump();
  }

  async function start(meta = {}) {
    if (st !== 'idle' && st !== 'ended' && st !== 'error') throw new Error('busy');
    const mime = pickMime();
    if (mime === null) { const e = new Error('MediaRecorder unavailable'); e.code = 'nomr'; throw e; }
    stream = await getMic(); // throws NotAllowed etc.; in pywebview a hung prompt times out (code 'mictimeout')
    try {
      job = await api.post('/api/recordings', { ...meta, mime: mime || 'audio/mp4' });
    } catch (e) { cleanup(); unguard(); throw e; }
    seq = 0; queue = []; fatal = null; diskFull = false; finished = null;
    try {
      mr = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      mr.ondataavailable = (e) => push(e.data);
      mr.onerror = () => fail('ไมค์ขัดข้อง — หยุดอัด');
      t0 = performance.now();
      mr.start(SLICE_MS);
    } catch (e) {
      cleanup(); mr = null;
      try { await api.post(`/api/recordings/${encodeURIComponent(job.id)}/stop`); } catch (e2) { /* server discards empty */ }
      throw e;
    }
    st = 'recording';
    tick = setInterval(() => onTime(elapsed()), 250);
    meter(); lockScreen();
    window.addEventListener('beforeunload', guard);
    document.addEventListener('visibilitychange', onVis);
    emit({ job });
    return job;
  }

  async function stop() {
    if (st !== 'recording' && st !== 'error') return finished;
    const wasError = st === 'error';
    st = 'stopping'; emit();
    if (mr && mr.state !== 'inactive') {
      await new Promise((res) => { mr.onstop = res; try { mr.stop(); } catch (e) { res(); } });
    }
    cleanup();
    const t = performance.now();
    while ((queue.length || pumping) && !fatal && performance.now() - t < DRAIN_MS) {
      pump(); await new Promise((r) => setTimeout(r, 200));
    }
    let result = null, error = fatal;
    if (!diskFull) {
      try { result = await api.post(`/api/recordings/${encodeURIComponent(job.id)}/stop`); }
      catch (e) { if (!wasError || e.status !== 409) error = error || e.detail; }
    }
    if (queue.length && !error) error = 'ส่งเสียงบางส่วนไม่ทัน — เก็บเท่าที่ส่งได้แล้ว';
    unguard();
    st = 'ended';
    finished = { job: result, error, diskFull };
    emit(finished);
    return finished;
  }

  async function pin(label) {
    if (st !== 'recording') return false;
    try { await api.post(`/api/recordings/${encodeURIComponent(job.id)}/pin`, { t: elapsed(), label: label || '' }); return true; }
    catch (e) { return false; }
  }

  return { start, stop, pin, get active() { return st === 'recording'; } };
}
