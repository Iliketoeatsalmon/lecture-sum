// Recording controller (singleton, survives navigation) + record card UI.
import { createRecorder } from './recorder.js';
import { createNativeRecorder } from './native-recorder.js';
import { api } from './api.js';
import { esc, toast } from './app.js';
import { typeInfo } from './icons.js';
import { askUseLocal } from './local-sheet.js';
import { courseRec } from './app.js';

const NBARS = 22;
const R = { phase: 'idle', time: 0, hist: Array(NBARS).fill(0), backlog: 0, warn: false, retrying: false, error: null };
const subs = new Set();
const tell = (kind) => subs.forEach((f) => f(kind));
let formEl = null; // currently mounted form, so toggle() can use its values

const handlers = {
  onLevel: (v) => { R.hist.push(v); R.hist.shift(); tell('tick'); },
  onTime: (t) => { R.time = t; tell('tick'); },
  onState: (st, info) => {
    R.backlog = info.backlog || 0; R.warn = !!info.warn; R.retrying = !!info.retrying;
    if (st === 'starting') { R.hint = true; tell('phase'); return; }
    if (st === 'recording' && recorder === nativeRec) R.error = info.error || null;
    if (st === 'recording') R.phase = 'recording';
    else if (st === 'stopping') R.phase = 'stopping';
    else if (st === 'error') { R.phase = 'recording'; R.error = info.error; }
    else if (st === 'ended') {
      R.phase = 'idle'; R.error = null; R.hint = false; R.time = 0; R.hist.fill(0);
      if (info.error) toast(info.error, 'err');
      if (info.diskFull) toast('ดิสก์เต็ม — เก็บส่วนที่อัดได้แล้ว', 'err');
      if (info.job && info.job.discarded) toast('ไม่มีเสียงที่อัดได้ — ไม่ได้สร้างงาน');
      else if (info.job) toast('เพิ่มเข้าคิวแล้ว', 'good');
      window.LS.refresh();
    }
    tell('phase');
  },
};
const browserRec = createRecorder(handlers);
const nativeRec = createNativeRecorder(handlers);
let nativeAvail = false;
api.get('/api/status').then((s) => {
  nativeAvail = !!s.native_available;
  if (useNative()) { recorder = nativeRec; nativeRec.attach(); } // re-join a recording already running on the server
}).catch(() => {});
const useNative = () => !!window.pywebview || nativeAvail;
let recorder = browserRec; // the one used by the current/next recording

export const isRecording = () => R.phase === 'recording' || R.phase === 'stopping';
export const pinNow = async () => {
  if (R.phase !== 'recording') return;
  const ok = await recorder.pin();
  toast(ok ? `📌 ปักหมุด ${fmtClock(R.time)}` : 'ปักหมุดไม่สำเร็จ', ok ? 'good' : 'err');
};
let pendingOpen = false;
export const formOpen = () => !!formEl;
// ⌘R: never starts directly. Recording -> stop; form open -> submit; idle -> open the form.
export function toggleRecording() {
  if (R.phase === 'recording') { recorder.stop(); return; }
  if (R.phase !== 'idle') return;
  if (formEl) { formEl.requestSubmit(); return; }
  if (courseRec()) return; // course page: open its locked record form
  pendingOpen = true;
  const name = window.LS.state.route && window.LS.state.route.name;
  if (name === 'home' || name === 'record') tell('open'); else window.LS.navigate('#/');
}

// Global recording indicator (fixed pill, visible on every route).
export function mountRecPill(el) {
  const paint = (kind) => {
    const on = R.phase === 'recording' || (R.phase === 'stopping' && !R.starting);
    el.hidden = !on;
    el.title = R.error || '';
    if (!on) { el.innerHTML = ''; return; }
    if (kind === 'tick' && el.firstChild) { el.querySelector('.t').textContent = fmtClock(R.time); return; }
    el.innerHTML = `<span class="dot"></span><span class="t">${fmtClock(R.time)}</span>`
      + (R.phase === 'recording' ? '<button data-a="pin" aria-label="ปักหมุด">📌</button><button data-a="stop">⏹ หยุด</button>' : '<span>กำลังบันทึก…</span>');
  };
  el.onclick = (e) => {
    const a = e.target.closest('button');
    if (!a) { window.LS.navigate('#/'); return; }
    if (a.dataset.a === 'pin') pinNow(); else recorder.stop();
  };
  subs.add(paint); paint('phase');
}

const warnText = () => R.error || `อัปโหลดค้าง ${R.backlog} ส่วน — เน็ต/เซิร์ฟเวอร์ช้า กำลังลองใหม่`;
const pad = (n) => String(n).padStart(2, '0');
export function fmtClock(s) {
  s = Math.floor(s);
  return `${pad(Math.floor(s / 3600))}:${pad(Math.floor(s / 60) % 60)}:${pad(s % 60)}`;
}
const defTitle = () => { const d = new Date(); return `บันทึก ${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`; };
const lsGet = (k, fb) => { try { return localStorage.getItem(k) || fb; } catch (e) { return fb; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } };
function defaults() {
  return { type: lsGet('ls.rectype', 'lecture'), title: defTitle(), course: lsGet('ls.reccourse', ''), lang: (window.LS.state.settings || {}).default_lang || 'auto' };
}
function readForm(f, pre) {
  const m = { type: f.type.value, title: f.title.value.trim() || defTitle(), lang: f.lang.value };
  if (pre) m.course_id = pre.course_id;
  else if (f.course.value.trim()) m.course = f.course.value.trim();
  return m;
}

function permissionSheet(msg) {
  const sc = document.createElement('div');
  sc.className = 'scrim';
  sc.innerHTML = `<div class="sheet"><h3>ไม่ได้รับสิทธิ์ไมโครโฟน</h3>
    <div style="font-size:13px;color:var(--ink2)">${esc(msg)}</div>
    <div class="acts"><button class="btn" data-x>ปิด</button><button class="btn cta" data-o>เปิด System Settings</button></div></div>`;
  document.body.appendChild(sc);
  const close = () => sc.remove();
  sc.querySelector('[data-x]').onclick = close;
  sc.onclick = (e) => { if (e.target === sc) close(); };
  sc.querySelector('[data-o]').onclick = async () => {
    try { await window.pywebview.api.open_mic_settings(); } catch (e) { toast('เปิด System Settings ไม่สำเร็จ', 'err'); }
    close();
  };
}

async function start(meta) {
  if (R.phase !== 'idle') return;
  recorder = useNative() ? nativeRec : browserRec;
  R.phase = 'stopping'; R.starting = true; R.hint = false; tell('phase');
  try {
    lsSet('ls.rectype', meta.type);
    if (!meta.course_id) lsSet('ls.reccourse', meta.course || '');
    try { await recorder.start(meta); }
    catch (e) {
      if (e && e.status === 409 && e.storage && await askUseLocal(e.storage)) await recorder.start({ ...meta, use_local: 1 });
      else throw e;
    }
    R.starting = false;
  } catch (e) {
    R.phase = 'idle'; R.starting = false; tell('phase');
    const micFail = e && (['NotAllowedError', 'NotSupportedError', 'TypeError', 'NotFoundError'].includes(e.name) || e.code === 'nomr' || e.code === 'mictimeout');
    if (e && e.cancelled) toast('ยกเลิกการอัดแล้ว');
    else if (e && e.permission) permissionSheet(e.detail);
    else if (micFail && window.pywebview) toast('เริ่มอัดไม่สำเร็จ', 'err');
    else if (e && e.name === 'NotAllowedError') toast('ไม่ได้รับอนุญาตใช้ไมค์ — เปิดสิทธิ์ไมค์ในเบราว์เซอร์/ระบบ', 'err');
    else if (e && e.code === 'nomr') toast('เบราว์เซอร์นี้อัดเสียงไม่ได้', 'err');
    else if (e && e.name === 'NotFoundError') toast('ไม่พบไมโครโฟน', 'err');
    else toast((e && e.detail) || 'เริ่มอัดไม่สำเร็จ', 'err');
  }
}

// Mount the record card into `el`. Returns {destroy}.
// preset = {course_id, course_name}: the course is locked (with a "change" link) and sent as course_id.
export function mountRecordCard(el, { focused = false, preset = null, openForm = false } = {}) {
  let local = openForm ? 'form' : 'idle'; // idle | form (only while R.phase is idle)
  let pre = preset ? { ...preset } : null;
  let defTitleKeep = null;
  const st = window.LS.state;
  const wave = () => R.hist.map((v) => `<b style="height:${4 + Math.round(v * 24)}px"></b>`).join('');

  function paint() {
    formEl = null;
    el.className = 'card recc' + (focused ? ' focused' : '');
    if (R.phase === 'recording') {
      el.innerHTML = `<button class="rb on" id="stop" aria-label="หยุดอัด"><i></i></button>
        <div class="tm" id="tm">${fmtClock(R.time)}</div><div class="wave" id="wv">${wave()}</div>
        <div class="warn" id="wn" ${R.warn || R.error ? '' : 'hidden'}>${esc(warnText())}</div>
        <div class="racts"><button class="btn" id="pin">📌 ปักหมุด</button><button class="btn cta" id="stp">⏹ หยุด</button></div>
        <small>⌘R หยุด · ⌘B ปักหมุดช่วงสำคัญ</small>`;
      el.querySelector('#pin').onclick = pinNow;
      el.querySelector('#stp').onclick = el.querySelector('#stop').onclick = () => recorder.stop();
    } else if (R.phase === 'stopping') {
      el.innerHTML = `<div class="rb busy"><span class="spin big"></span></div><div class="tm">${R.starting ? (R.hint ? 'รอสิทธิ์ไมโครโฟน… (กดอนุญาตในหน้าต่างของ macOS)' : 'กำลังเริ่ม…') : 'กำลังบันทึก…'}</div>`
        + (R.starting && recorder === nativeRec ? '<div class="racts"><button class="btn" id="cancel">ยกเลิก</button></div>' : '');
      const cb = el.querySelector('#cancel');
      if (cb) cb.onclick = () => recorder.stop();;
    } else if (local === 'form') {
      const names = [...new Set([...(st.courses || []).map((c) => c.name), ...(st.suggest || [])])];
      const d = defaults();
      if (defTitleKeep) { d.title = defTitleKeep; defTitleKeep = null; }
      el.innerHTML = `<form class="rform"><h3>เริ่มอัดเสียง</h3>
        <label>ประเภท<select name="type">${Object.entries(typeInfo).map(([k, v]) => `<option value="${k}">${v.emoji} ${esc(v.label)}</option>`).join('')}</select></label>
        ${pre ? `<div class="lockc">วิชา: <b>${esc(pre.course_name)}</b> <button type="button" class="lk" data-unlock>เปลี่ยนวิชา</button></div>`
    : `<label>วิชา<input name="course" list="rc-courses" autocomplete="off" value="${esc(d.course)}"><datalist id="rc-courses">${names.map((n) => `<option value="${esc(n)}">`).join('')}</datalist></label>`}
        <label>ชื่อ<input name="title" value="${esc(d.title)}"></label>
        <label>ภาษา<select name="lang"><option value="auto">ตรวจเอง</option><option value="en">English</option><option value="th">ไทย</option></select></label>
        <div class="acts"><button type="button" class="btn" data-x>ยกเลิก</button><button class="btn cta">● เริ่มอัด</button></div></form>`;
      const f = el.querySelector('form');
      f.type.value = d.type; f.lang.value = d.lang; formEl = f;
      f.onsubmit = (e) => { e.preventDefault(); start(readForm(f, pre)); };
      const ul = el.querySelector('[data-unlock]');
      if (ul) ul.onclick = () => { const t = f.title.value; pre = null; defTitleKeep = t; paint(); };
      el.querySelector('[data-x]').onclick = () => { local = 'idle'; paint(); };
      f.querySelector('.cta').focus();
    } else {
      el.innerHTML = `<button class="rb" id="rec" aria-label="เริ่มอัด"><i></i></button>
        <div class="tm">00:00:00</div><div class="wave">${wave()}</div>
        <small>⌘R เริ่มอัด · ⌘B ปักหมุดช่วงสำคัญ</small>`;
      el.querySelector('#rec').onclick = () => { local = 'form'; paint(); };
    }
  }
  const onSub = (kind) => {
    if (kind === 'open') { if (pendingOpen && R.phase === 'idle') { pendingOpen = false; local = 'form'; paint(); } return; }
    if (kind === 'phase') { if (R.phase !== 'idle') local = 'idle'; paint(); return; }
    const tm = el.querySelector('#tm'), wv = el.querySelector('#wv'), wn = el.querySelector('#wn');
    if (tm) tm.textContent = fmtClock(R.time);
    if (wv) wv.innerHTML = wave();
    if (wn) { wn.hidden = !(R.warn || R.error); wn.textContent = warnText(); }
  };
  subs.add(onSub);
  if (pendingOpen && R.phase === 'idle') { pendingOpen = false; local = 'form'; }
  paint();
  return { destroy() { subs.delete(onSub); if (formEl && el.contains(formEl)) formEl = null; } };
}
