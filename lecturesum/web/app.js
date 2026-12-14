import { api } from './api.js';
import { icons } from './icons.js';
import { renderHome } from './views/home.js';
import { renderJob } from './views/job.js';
import { renderRecord } from './views/record.js';
import { renderSettings } from './views/settings.js';
import { renderWelcome } from './views/welcome.js';
import { renderHistory } from './views/history.js';
import { renderCourse } from './views/course.js';
import { renderDoc } from './views/doc.js';
import { newCourseSheet } from './courses.js';
import { toggleRecording, pinNow, isRecording, formOpen, mountRecPill } from './rec-ui.js';

export const state = { status: null, settings: null, jobs: [], suggest: [], courses: [] };
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const $ = (id) => document.getElementById(id);

export function toast(msg, kind = '') {
  const t = document.createElement('div');
  t.className = 'toast ' + kind;
  t.textContent = msg;
  $('toasts').appendChild(t);
  setTimeout(() => t.remove(), 4000);
}

export function fmtBytes(n) {
  if (n == null) return '–';
  const g = n / 1e9;
  return g >= 100 ? `${Math.round(g)} GB` : g >= 1 ? `${g.toFixed(1)} GB` : `${Math.round(n / 1e6)} MB`;
}

// ---- router
function parseHash() {
  const h = location.hash.replace(/^#/, '') || '/';
  const [path, q = ''] = h.split('?');
  return { parts: path.split('/').filter(Boolean), query: new URLSearchParams(q) };
}
const soon = (title) => (el) => { el.innerHTML = `<div class="soon"><b>${esc(title)}</b><br>เร็วๆ นี้</div>`; };
export const views = {
  job: renderJob, record: renderRecord, settings: renderSettings, welcome: renderWelcome, history: renderHistory, course: renderCourse,
  doc: renderDoc,
};
export const safeColor = (c, fb = '#8b5cf6') => (/^#[0-9a-f]{3,8}$/i.test(c || '') ? c : fb);
export function navigate(h) { location.hash = h; }

// A view may return { update(state), destroy() }. update() is called on SSE
// instead of re-rendering; destroy() on any re-render or route change.
let current = null;
let openRecHook = null;
export const courseRec = () => (openRecHook ? openRecHook() !== false : false);
export const safeDecode = (s) => { try { return decodeURIComponent(s || ''); } catch (e) { return s || ''; } };
export const RENAME_NOTE = 'เปลี่ยนชื่อแล้ว — โฟลเดอร์ใน Obsidian ไม่ถูกย้าย (โน้ตใหม่จะไปที่โฟลเดอร์ที่ชื่อตรงกับชื่อใหม่)';
function route() {
  const r = parseHash();
  const name = r.parts[0] || 'home';
  state.route = { name, query: r.query, arg: r.parts[1] };
  renderSide();
  renderMain();
}

function renderMain() {
  const m = $('main');
  const st = state.status;
  if (current && current.destroy) { try { current.destroy(); } catch (e) { /* ignore */ } }
  current = null;
  m.innerHTML = '';
  if (st && st.claude && st.claude.ok === false) {
    const b = document.createElement('div');
    b.className = 'banner';
    b.innerHTML = '<span>ยังเชื่อม Claude ไม่ได้ — ติดตั้ง Claude Code แล้วล็อกอิน (<code>claude</code>) จากนั้นกด ตรวจอีกครั้ง</span><button class="btn">ตรวจอีกครั้ง</button>';
    b.querySelector('button').onclick = async () => {
      try { await api.post('/api/claude/check'); } catch (e) { toast(e.detail, 'err'); }
      await refreshStatus(); renderMain();
    };
    m.appendChild(b);
  }
  const v = document.createElement('div');
  v.style.cssText = 'display:flex;flex-direction:column;gap:16px;flex:1;min-height:0';
  m.appendChild(v);
  const name = state.route.name;
  const fn = name === 'home' ? renderHome : (views[name] || soon('ไม่พบหน้านี้'));
  const inst = fn(v, state);
  openRecHook = inst && inst.openRec ? inst.openRec : null;
  current = inst && typeof inst === 'object' && typeof inst.then !== 'function' ? inst : null;
}

// ---- theme
const mq = window.matchMedia('(prefers-color-scheme: dark)');
export function applyTheme() {
  document.documentElement.dataset.theme = (state.settings && state.settings.theme) || 'auto';
}
function effectiveDark() {
  const t = (state.settings && state.settings.theme) || 'auto';
  return t === 'dark' || (t === 'auto' && mq.matches);
}
mq.addEventListener('change', () => renderSide());

// ---- sidebar
const NAV = [
  ['home', '#/', icons.home, 'หน้าแรก'],
  ['history', '#/history', icons.history, 'ประวัติทั้งหมด'],
];
function renderSide() {
  const side = $('side');
  const cur = state.route ? state.route.name : 'home';
  const courses = state.courses || [];
  const activeCourse = cur === 'course' ? state.route.arg : null;
  const s = state.status && state.status.storage;
  let h = `<div class="logo"><div class="mk">${icons.logo}</div><b>Lecture Sum</b></div>`;
  for (const [k, href, ic, label] of NAV) h += `<a class="nv ${cur === k ? 'on' : ''}" href="${href}">${ic}${label}</a>`;
  h += `<div class="nv dis">${icons.calendar}กำหนดส่ง<span class="n">เร็วๆ นี้</span></div>`;
  h += `<div class="nv dis">${icons.cards}ทวนสอบ (Flashcard)<span class="n">เร็วๆ นี้</span></div>`;
  h += '<div class="grp">วิชา</div>';
  for (const c of courses) {
    const cnt = [c.lecture_count ? c.lecture_count : '', c.document_count ? `📄${c.document_count}` : ''].filter(Boolean).join(' · ');
    h += `<a class="nv ${activeCourse === c.id ? 'on' : ''}" href="#/course/${encodeURIComponent(c.id)}"><span class="cd" style="background:${safeColor(c.color)}"></span><span class="cn">${esc(c.name)}</span>${cnt ? `<span class="n">${esc(cnt)}</span>` : ''}</a>`;
  }
  h += '<button class="nv addc" id="addc">＋ วิชาใหม่</button>';
  h += '<div class="sp"></div>';
  if (s) {
    const total = (s.used_bytes || 0) + (s.free_bytes || 0);
    const pct = total ? Math.min(100, ((s.used_bytes || 0) / total) * 100) : 0;
    h += `<div class="disk"><div class="r"><span class="ok ${s.available ? '' : 'off'}"></span>${esc(s.volume_name || 'ที่เก็บเสียง')}${s.available ? '' : (s.pending ? ' · รออนุญาต' : ' · ไม่ได้เสียบ')}</div>
      <div class="bar"><i style="width:${pct}%"></i></div>
      <small>${s.pending ? 'รออนุญาตให้ Lecture Sum เข้าถึงโฟลเดอร์ (ดูหน้าต่างของ macOS)' : `เสียงทั้งหมด ${fmtBytes(s.used_bytes)} · ว่าง ${fmtBytes(s.free_bytes)}`}</small></div>`;
  }
  h += `<a class="nv" style="margin-top:6px" href="#/settings">${icons.settings}ตั้งค่า</a>`;
  const dark = effectiveDark();
  h += `<div class="tg"><div class="sw"><button data-t="light" class="${dark ? '' : 'on'}">☀︎</button><button data-t="dark" class="${dark ? 'on' : ''}">☾</button></div></div>`;
  side.innerHTML = h;
  const ac = side.querySelector('#addc');
  if (ac) ac.onclick = () => newCourseSheet();
  side.querySelectorAll('.sw button').forEach((b) => { b.onclick = () => setTheme(b.dataset.t); });
}

export async function setTheme(t) {
  if (!state.settings) return;
  state.settings.theme = t;
  applyTheme(); renderSide();
  try { await api.put('/api/settings', { theme: t }); } catch (e) { toast(e.detail, 'err'); }
}

// ---- data
export async function refreshStatus() {
  try { state.status = await api.get('/api/status'); } catch (e) { /* keep old */ }
}
export async function refreshAll() {
  const [st, se, jobs, crs] = await Promise.allSettled([
    api.get('/api/status'), api.get('/api/settings'), api.get('/api/jobs?limit=50'), api.get('/api/courses')]);
  if (crs.status === 'fulfilled') state.courses = crs.value;
  if (st.status === 'fulfilled') state.status = st.value;
  if (se.status === 'fulfilled') state.settings = se.value;
  if (jobs.status === 'fulfilled') state.jobs = jobs.value;
  applyTheme();
}
let deb = null;
function onChange() {
  clearTimeout(deb);
  deb = setTimeout(async () => {
    await refreshAll();
    renderSide();
    // don't wipe the page while the user is typing in a sheet
    if (current && current.update) current.update(state);
    else if (!document.querySelector('.scrim')) renderMain();
  }, 200);
}

window.LS = { toast, navigate, refresh: onChange, state, applyTheme, renderSide };

// A file dropped outside the drop zone must not navigate the window away.
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => e.preventDefault());

// Global shortcuts: ⌘R start/stop, ⌘B pin (ignored while typing).
window.addEventListener('keydown', (e) => {
  if (!(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey) return;
  const el = document.activeElement;
  const k = e.key.toLowerCase();
  // ⌘R from inside the record form submits it; elsewhere typing fields are left alone.
  if (k === 'r' && el && el.closest && el.closest('.rform')) { e.preventDefault(); toggleRecording(); return; }
  if (el && (/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable)) return;
  // In a normal browser tab keep reload unless a recording/form is active.
  if (k === 'r' && (window.pywebview || isRecording() || formOpen())) { e.preventDefault(); toggleRecording(); }
  else if (k === 'b' && isRecording()) { e.preventDefault(); pinNow(); }
});

async function boot() {
  window.addEventListener('hashchange', route);
  route();
  api.events(onChange);
  await refreshAll();
  renderSide();
  const ob = state.settings ? state.settings.onboarded : state.status && state.status.settings_onboarded;
  if ((state.settings || state.status) && !ob && !location.hash.startsWith('#/welcome')) { location.hash = '#/welcome'; return; }
  if (current && current.update) current.update(state); else renderMain();
}
mountRecPill($('recpill'));
boot();
