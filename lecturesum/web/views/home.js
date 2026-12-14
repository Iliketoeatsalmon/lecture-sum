import { api, upload } from '../api.js';
import { askUseLocal } from '../local-sheet.js';
import { icons, typeInfo } from '../icons.js';
import { esc, toast, navigate } from '../app.js';
import { mountRecordCard } from '../rec-ui.js';

const MONTHS = ['ม.ค.', 'ก.พ.', 'มี.ค.', 'เม.ย.', 'พ.ค.', 'มิ.ย.', 'ก.ค.', 'ส.ค.', 'ก.ย.', 'ต.ค.', 'พ.ย.', 'ธ.ค.'];
const STEP = { queued: 'รอคิว', transcribing: 'กำลังถอดเสียง', summarizing: 'กำลังสรุป' };

export function fmtDuration(s) {
  if (!s || s < 1) return '';
  const m = Math.round(s / 60);
  if (m < 1) return `${Math.round(s)} วินาที`;
  if (m < 60) return `${m} นาที`;
  return `${Math.floor(m / 60)} ชม.${m % 60 ? ` ${m % 60} นาที` : ''}`;
}
export function fmtDate(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return '';
  const now = new Date();
  const hm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  if (d.toDateString() === now.toDateString()) return `วันนี้ ${hm}`;
  return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

async function retry(id) {
  try { await api.post(`/api/jobs/${encodeURIComponent(id)}/retry`); toast('ส่งเข้าคิวใหม่แล้ว', 'good'); window.LS.refresh(); }
  catch (e) { toast(e.detail, 'err'); }
}

async function resume(id) {
  try { await api.post(`/api/jobs/${encodeURIComponent(id)}/resume`); toast('ส่งเข้าคิวประมวลผลแล้ว', 'good'); window.LS.refresh(); }
  catch (e) { toast(e.detail, 'err'); }
}

function pill(job) {
  const pct = Math.round((job.progress || 0) * 100);
  if (job.status === 'error') return ['p-err', '✕ สรุปไม่สำเร็จ · ลองใหม่', () => retry(job.id)];
  if (job.status === 'interrupted') return ['p-warn', 'อัดค้าง · ประมวลผลส่วนที่อัดได้', () => resume(job.id)];
  if (job.status === 'recording') return ['p-err', '● กำลังอัด'];
  if (job.status === 'queued') return ['p-idle', 'รอคิว'];
  if (job.status === 'transcribing') return ['p-run', `<span class="spin"></span>ถอดเสียง ${pct}%`];
  if (job.status === 'summarizing') return ['p-run', '<span class="spin"></span>กำลังสรุป…'];
  if (job.audio_reachable === false) return ['p-warn', '💾 SSD ไม่ได้เสียบ'];
  return ['p-ok', '✓ เสร็จ'];
}

// Reusable row (also used by the history view). Returns an element.
export function jobRow(job) {
  const t = typeInfo[job.type] || typeInfo.lecture;
  const [cls, html, onClick] = pill(job);
  const row = document.createElement('div');
  row.className = 'row';
  const meta = [fmtDate(job.created_at), fmtDuration(job.duration), job.course].filter(Boolean).join(' · ');
  row.innerHTML = `<div class="ic" style="background:${t.color}">${t.emoji}</div>
    <div class="tx"><div class="t">${esc(job.title)}</div><div class="m">${esc(meta)}</div></div>
    <span class="pill ${cls}">${html.startsWith('<') ? html : esc(html)}</span>`;
  row.onclick = () => navigate(`#/job/${encodeURIComponent(job.id)}`);
  if (onClick) row.querySelector('.pill').onclick = (e) => { e.stopPropagation(); onClick(); };
  return row;
}

// preset = {course_id, course_name}: course locked (changeable via link), sent as course_id.
export function openSheet(file, state, preset = null) {
  let pre = preset ? { ...preset } : null;
  const courses = (state.courses || []).map((c) => c.name);
  const names = [...new Set([...courses, ...(state.suggest || [])])];
  const base = file.name.replace(/\.[^.]+$/, '');
  const sc = document.createElement('div');
  sc.className = 'scrim';
  sc.innerHTML = `<form class="sheet">
    <h3>นำเข้าไฟล์เสียง</h3>
    <label>ประเภท<select name="type"><option value="lecture">เลคเชอร์</option><option value="meeting">ประชุม</option><option value="memo">Voice memo</option></select></label>
    <div id="cslot"></div>
    <label>ชื่อ<input name="title" required></label>
    <label>ภาษา<select name="lang"><option value="auto">ตรวจเอง</option><option value="en">English</option><option value="th">ไทย</option></select></label>
    <div class="prog" hidden><i style="width:0"></i></div>
    <div class="err" hidden></div>
    <div class="acts"><button type="button" class="btn" data-x>ยกเลิก</button><button class="btn cta">นำเข้า</button></div></form>`;
  document.body.appendChild(sc);
  const f = sc.querySelector('form');
  const cslot = sc.querySelector('#cslot');
  const paintCourse = () => {
    cslot.innerHTML = pre ? `<div class="lockc">วิชา: <b>${esc(pre.course_name)}</b> <button type="button" class="lk">เปลี่ยนวิชา</button></div>`
      : `<label>วิชา<input name="course" list="ls-courses" autocomplete="off"><datalist id="ls-courses">${names.map((n) => `<option value="${esc(n)}">`).join('')}</datalist></label>`;
    const lk = cslot.querySelector('.lk');
    if (lk) lk.onclick = () => { pre = null; paintCourse(); };
  };
  paintCourse();
  f.title.value = base;
  f.lang.value = (state.settings && state.settings.default_lang) || 'auto';
  let up = null;
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  const close = () => { if (up) up.abort(); document.removeEventListener('keydown', onKey); sc.remove(); };
  document.addEventListener('keydown', onKey);
  sc.onclick = (e) => { if (e.target === sc) close(); };
  sc.querySelector('[data-x]').onclick = close;
  const err = sc.querySelector('.err'), prog = sc.querySelector('.prog');
  f.onsubmit = async (ev) => {
    ev.preventDefault();
    const fd = new FormData();
    fd.append('file', file);
    fd.append('type', f.type.value);
    fd.append('title', f.title.value.trim() || base);
    if (pre) fd.append('course_id', pre.course_id);
    else if (f.course && f.course.value.trim()) fd.append('course', f.course.value.trim());
    fd.append('lang', f.lang.value);
    err.hidden = true; prog.hidden = false;
    f.querySelector('.cta').disabled = true;
    try {
      const send = async () => {
        up = upload('/api/jobs', fd, (p) => { prog.firstChild.style.width = `${Math.round(p * 100)}%`; });
        await up; up = null;
      };
      try { await send(); }
      catch (e) {
        up = null;
        if (e.status === 409 && e.storage && await askUseLocal(e.storage)) { fd.set('use_local', '1'); await send(); }
        else throw e;
      }
      close(); toast('นำเข้าแล้ว กำลังเข้าคิว', 'good'); window.LS.refresh();
    } catch (e) {
      up = null;
      if (e.aborted) return;
      prog.hidden = true; f.querySelector('.cta').disabled = false;
      err.hidden = false;
      err.textContent = e.status === 409 ? e.detail : e.status === 422 ? 'อ่านไฟล์เสียงไม่ได้' : (e.detail || 'นำเข้าไม่สำเร็จ');
    }
  };
}

function heroCards(state) {
  const wrap = document.createElement('div');
  wrap.className = 'hero';
  wrap.innerHTML = `
    <div class="card"><div class="drop" id="drop">
      <div class="ic">${icons.upload}</div><b>ลากไฟล์เสียงมาวาง</b>.m4a · .mp3 · .wav · .aac · .webm
      <button class="btn" id="pick" style="margin-top:4px">เลือกไฟล์…</button>
      <input type="file" id="file" accept="audio/*,.m4a,.mp3,.wav,.aac,.webm" hidden></div></div>
    <div class="card recc" id="recslot"></div>
    <div class="card" id="active"></div>`;
  const drop = wrap.querySelector('#drop'), input = wrap.querySelector('#file');
  const take = (f) => { if (f) openSheet(f, state); };
  wrap.querySelector('#pick').onclick = () => input.click();
  input.onchange = () => { take(input.files[0]); input.value = ''; };
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove('over'); take(e.dataTransfer.files[0]); };
  return wrap;
}

function paintActive(act, state, docs = []) {
  const busy = state.jobs.filter((j) => STEP[j.status]);
  act.innerHTML = '<h3>⚙️ กำลังทำ</h3>';
  if (!busy.length && !docs.length) act.insertAdjacentHTML('beforeend', '<div class="empty">ไม่มีงานค้าง ✨</div>');
  for (const j of busy) {
    const pct = Math.round((j.progress || 0) * 100);
    const d = document.createElement('div');
    d.className = 'act';
    d.innerHTML = `<div class="t">${esc(j.title)}</div><div class="m">${STEP[j.status]}${j.status === 'transcribing' ? ` ${pct}%` : ''}</div><div class="prog"><i style="width:${j.status === 'queued' ? 0 : pct}%"></i></div>`;
    act.appendChild(d);
  }
  for (const x of docs) {
    const d = document.createElement('a');
    d.className = 'act';
    d.href = `#/doc/${encodeURIComponent(x.id)}`;
    d.style.cssText = 'display:block;text-decoration:none;color:inherit';
    d.innerHTML = `<div class="t">${esc(x.title)}</div><div class="m"><span class="spin"></span> กำลังสรุปสไลด์</div>`;
    act.appendChild(d);
  }
}

function paintRecent(card, state) {
  card.innerHTML = '<h3>🕒 ล่าสุด<a class="more" href="#/history">ดูทั้งหมด →</a></h3>';
  if (!state.jobs.length) card.insertAdjacentHTML('beforeend', '<div class="empty">ยังไม่มีงาน — ลากไฟล์เสียงมาวางหรือกดอัดเสียงเพื่อเริ่ม</div>');
  for (const j of state.jobs.slice(0, 8)) card.appendChild(jobRow(j));
}

// Returns {update, destroy}: SSE only repaints the job cards, never the record card or sheets.
export function renderHome(el, state) {
  const vault = state.settings && state.settings.vault_path;
  const bar = document.createElement('div');
  bar.className = 'topbar';
  bar.innerHTML = `<div class="search">${icons.search}ค้นหาทุกคลาส — เร็วๆ นี้<kbd>⌘K</kbd></div><div class="sp"></div>
    <button class="btn" id="obs">${icons.book}${vault ? 'Obsidian ✓' : 'ตั้งค่า Obsidian'}</button>`;
  bar.querySelector('#obs').onclick = () => navigate('#/settings');
  el.appendChild(bar);
  const hero = heroCards(state);
  el.appendChild(hero);
  const card = document.createElement('div');
  card.className = 'card';
  el.appendChild(card);
  const rc = mountRecordCard(hero.querySelector('#recslot'));
  const act = hero.querySelector('#active');
  let docs = [], dead = false;
  const paint = (s) => { paintActive(act, s, docs); paintRecent(card, s); };
  const loadDocs = (s) => api.get('/api/documents?pack_status=queued,working').then((d) => { if (!dead) { docs = d; paintActive(act, s, docs); } }).catch(() => {});
  paint(state); loadDocs(state);
  if (!state.suggest.length) api.get('/api/courses/suggest').then((s) => { state.suggest = s; }).catch(() => {});
  return { update: (s) => { paint(s); loadDocs(s); }, destroy: () => { dead = true; rc.destroy(); } };
}
