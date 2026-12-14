// Native recorder: the server records with ffmpeg; this just drives it over HTTP and polls status.
import { api } from './api.js';

const POLL_MS = 250, HINT_MS = 2000;

// Same interface as createRecorder() in recorder.js.
export function createNativeRecorder({ onLevel = () => {}, onTime = () => {}, onState = () => {} } = {}) {
  let st = 'idle', timer = null, hinted = false, warning = null;

  const emit = (extra = {}) => onState(st, extra);
  const status = () => api.get('/api/native/status');
  const halt = () => { clearInterval(timer); timer = null; };

  function watch() {
    halt();
    timer = setInterval(async () => {
      let s;
      try { s = await status(); } catch (e) { return; }
      if (st !== 'recording') return;
      onTime(s.elapsed); onLevel(s.level);
      if ((s.warning || null) !== warning) { warning = s.warning || null; emit({ warn: !!warning, error: warning }); }
      if (s.state === 'error' || s.state === 'idle') {
        halt(); st = 'ended';
        emit({ error: s.error || 'การอัดหยุดกะทันหัน', job: null });
      }
    }, POLL_MS);
  }

  // Resolves once the first audio arrives (state "recording"); rejects {detail, permission} on failure.
  async function start(meta = {}) {
    if (st !== 'idle' && st !== 'ended' && st !== 'error') throw new Error('busy');
    const job = await api.post('/api/native/start', meta);
    hinted = false; warning = null;
    const t0 = performance.now();
    for (;;) {
      await new Promise((r) => setTimeout(r, POLL_MS));
      const s = await status();
      if (s.state === 'recording') break;
      if (s.state === 'error' || s.state === 'idle') throw { status: 0, detail: s.error || 'เริ่มอัดไม่สำเร็จ', permission: !!s.permission };
      if (!hinted && performance.now() - t0 > HINT_MS) { hinted = true; onState('starting', { hint: true }); }
    }
    st = 'recording';
    emit({ job });
    watch();
    return job;
  }

  async function stop() {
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

  return { start, stop, pin, get active() { return st === 'recording'; } };
}
