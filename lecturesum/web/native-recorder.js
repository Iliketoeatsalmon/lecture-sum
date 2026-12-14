// Native recorder: the server records with ffmpeg; this just drives it over HTTP and polls status.
import { api } from './api.js';

const POLL_MS = 250, HINT_MS = 2000, GIVE_UP_MS = 60000;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Same interface as createRecorder() in recorder.js, plus attach() to re-join a recording in progress.
export function createNativeRecorder({ onLevel = () => {}, onTime = () => {}, onState = () => {} } = {}) {
  let st = 'idle', timer = null, warning = null, cancelled = false;

  const emit = (extra = {}) => onState(st, extra);
  const halt = () => { clearInterval(timer); timer = null; };
  // Never throws: null on a transient failure (caller just retries).
  const status = async () => { try { return await api.get('/api/native/status'); } catch (e) { return null; } };

  function watch() {
    halt();
    timer = setInterval(async () => {
      const s = await status();
      if (!s || st !== 'recording') return;
      onTime(s.elapsed); onLevel(s.level);
      if ((s.warning || null) !== warning) { warning = s.warning || null; emit({ warn: !!warning, error: warning }); }
      if (s.state === 'error' || s.state === 'idle') {
        halt(); st = 'ended';
        emit({ error: s.error || 'การอัดหยุดกะทันหัน', job: null });
      }
    }, POLL_MS);
  }

  // Wait for the first audio. Throws {detail, permission} / {cancelled} / timeout error.
  async function waitFirst() {
    const t0 = performance.now();
    let hinted = false;
    for (;;) {
      await sleep(POLL_MS);
      if (cancelled) throw { status: 0, detail: 'ยกเลิกแล้ว', cancelled: true };
      const s = await status();
      const waited = performance.now() - t0;
      if (s) {
        if (s.state === 'recording') return;
        if (s.state === 'error' || s.state === 'idle') throw { status: 0, detail: s.error || 'เริ่มอัดไม่สำเร็จ', permission: !!s.permission };
      }
      if (!hinted && waited > HINT_MS) { hinted = true; onState('starting', { hint: true }); }
      if (waited > GIVE_UP_MS) {
        try { await api.post('/api/native/stop'); } catch (e) { /* server decides */ }
        throw { status: 0, detail: 'ไมค์ไม่ตอบสนอง — ตรวจสิทธิ์ไมโครโฟนใน System Settings แล้วลองใหม่' };
      }
    }
  }

  async function start(meta = {}) {
    if (st !== 'idle' && st !== 'ended' && st !== 'error') throw new Error('busy');
    cancelled = false; warning = null;
    st = 'starting';
    let job;
    try { job = await api.post('/api/native/start', meta); } catch (e) { st = 'idle'; throw e; }
    if (cancelled) { // cancel pressed while /start was in flight: stop the server too
      st = 'idle';
      try { await api.post('/api/native/stop'); } catch (e) { /* ignore */ }
      throw { status: 0, detail: 'ยกเลิกแล้ว', cancelled: true };
    }
    try { await waitFirst(); } catch (e) { st = 'idle'; throw e; }
    st = 'recording';
    emit({ job });
    watch();
    return job;
  }

  // Page (re)load: if the server is already recording, show it instead of idle.
  async function attach() {
    if (st !== 'idle' && st !== 'ended') return false;
    const s = await status();
    if (!s || (s.state !== 'recording' && s.state !== 'starting')) return false;
    cancelled = false; warning = null; st = 'starting';
    try { if (s.state === 'starting') await waitFirst(); } catch (e) { st = 'idle'; return false; }
    st = 'recording';
    emit({ job: null });
    watch();
    return true;
  }

  async function stop() {
    if (st === 'starting') { cancelled = true; try { await api.post('/api/native/stop'); } catch (e) { /* ignore */ } return null; }
    if (st !== 'recording') return null;
    halt(); st = 'stopping'; emit();
    let result = null, error = null;
    try { result = await api.post('/api/native/stop'); } catch (e) { error = e.detail; }
    st = 'ended';
    const fin = { job: result, error };
    emit(fin);
    return fin;
  }

  async function pin(label) {
    if (st !== 'recording') return false;
    try { await api.post('/api/native/pin', { label: label || '' }); return true; } catch (e) { return false; }
  }

  return { start, stop, pin, attach, get active() { return st === 'recording'; } };
}
