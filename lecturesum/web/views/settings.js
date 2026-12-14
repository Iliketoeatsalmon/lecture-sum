import { api } from '../api.js';
import { esc, toast, fmtBytes, setTheme, safeColor } from '../app.js';

export const COLORS = ['#8b5cf6', '#3b82f6', '#06b6d4', '#10b981', '#f59e0b', '#ef4444', '#ec4899', '#64748b'];
const HEX = /^#[0-9a-f]{6}$/i;

// Folder picker: native dialog inside the app window, else the text field is used as-is.
export async function pickInto(input) {
  const api_ = window.pywebview && window.pywebview.api;
  if (!api_ || !api_.pick_folder) { input.focus(); toast('พิมพ์พาธของโฟลเดอร์ในช่องได้เลย'); return; }
  try { const p = await api_.pick_folder(); if (p) input.value = p; } catch (e) { toast('เลือกโฟลเดอร์ไม่สำเร็จ', 'err'); }
}

export function ask(title, text, buttons) {
  return new Promise((resolve) => {
    const sc = document.createElement('div');
    sc.className = 'scrim';
    sc.innerHTML = `<div class="sheet"><h3>${esc(title)}</h3><div style="font-size:13px;color:var(--ink2)">${esc(text)}</div>
      <div class="acts">${buttons.map((b, i) => `<button class="btn ${b.cta ? 'cta' : ''}" data-i="${i}">${esc(b.label)}</button>`).join('')}</div></div>`;
    document.body.appendChild(sc);
    const done = (v) => { sc.remove(); resolve(v); };
    sc.onclick = (e) => { if (e.target === sc) done(null); };
    sc.querySelectorAll('[data-i]').forEach((b) => { b.onclick = () => done(buttons[b.dataset.i].value); });
  });
}

const claudeLine = (c) => {
  if (!c || c.state === 'checking' || c.ok === null) return '<span class="spin"></span> กำลังตรวจ…';
  if (c.ok) return `<span class="ok"></span> พร้อมใช้งาน${c.detail ? ` · ${esc(c.detail)}` : ''}`;
  return `<span class="ok off"></span> ${c.installed ? 'ล็อกอินไม่สำเร็จ' : 'ยังไม่ได้ติดตั้ง Claude Code'}${c.detail ? ` · ${esc(c.detail)}` : ''}`;
};
const modelLine = (m) => {
  if (!m) return '…';
  if (m.downloading) return '<span class="spin"></span> กำลังดาวน์โหลดโมเดล…';
  if (m.ready) return '<span class="ok"></span> พร้อมใช้งาน';
  return `<span class="ok off"></span> ยังไม่ได้ดาวน์โหลด${m.error ? ` · ${esc(m.error)}` : ''}`;
};

export function renderSettings(el) {
  el.innerHTML = '<div class="loading">กำลังโหลด…</div>';
  let timer = null, dead = false, cfg = null, st = null, courses = [], pickColor = COLORS[0];
  const $ = (s) => el.querySelector(s);

  async function save(patch, msg = 'บันทึกแล้ว') {
    try { cfg = await api.put('/api/settings', patch); Object.assign(window.LS.state.settings || {}, cfg); toast(msg, 'good'); window.LS.refresh(); return true; }
    catch (e) { toast(e.detail, 'err'); return false; }
  }

  function paintDynamic() {
    if (!st || dead) return;
    const s = st.storage || {};
    const mv = st.move || {};
    $('#st-audio').innerHTML = `${s.available ? '<span class="ok"></span>' : '<span class="ok off"></span>'} ${esc(s.volume_name || '')}${s.available ? ` · ว่าง ${fmtBytes(s.free_bytes)} · เสียงทั้งหมด ${fmtBytes(s.used_bytes)}` : (s.pending ? ' · รออนุญาตให้ Lecture Sum เข้าถึงโฟลเดอร์ (ดูหน้าต่างของ macOS)' : ' · ไม่ได้เสียบ/เข้าถึงไม่ได้')}`
      + (mv.running ? `<div class="prog"><i style="width:${mv.total ? Math.round((mv.done / mv.total) * 100) : 0}%"></i></div><small>กำลังย้ายไฟล์เสียง ${mv.done}/${mv.total}</small>` : '')
      + (mv.error ? `<div class="bad">ย้ายไม่สำเร็จ: ${esc(mv.error)}</div>` : '');
    $('#st-claude').innerHTML = claudeLine(st.claude);
    $('#st-model').innerHTML = modelLine(st.model);
    $('#dl').hidden = !st.model || st.model.ready || st.model.downloading;
    $('#st-ver').textContent = st.version || '–';
  }
  async function poll() {
    let r = null;
    try { r = await api.get('/api/status'); } catch (e) { /* retry below */ }
    if (dead) return;
    if (!r) { timer = setTimeout(poll, 6000); return; }
    st = r;
    paintDynamic();
    const busy = (st.claude && st.claude.state === 'checking') || (st.model && st.model.downloading) || (st.move && st.move.running);
    timer = setTimeout(poll, busy ? 1500 : 6000);
  }

  function paintCourses() {
    const sug = (window.LS.state.suggest || []).filter((n) => !courses.some((c) => c.name === n));
    $('#courses').innerHTML = courses.map((c, i) => `<div class="crs"><span class="cd" style="background:${safeColor(c.color)}"></span><span class="nm">${esc(c.name)}</span><button class="x" data-i="${i}" aria-label="ลบ">✕</button></div>`).join('') || '<div class="hint">ยังไม่มีวิชา</div>';
    $('#courses').querySelectorAll('.x').forEach((b) => { b.onclick = () => { courses.splice(+b.dataset.i, 1); paintCourses(); }; });
    $('#chips').innerHTML = sug.length ? 'แนะนำจาก vault: ' + sug.map((n) => `<button class="chip" data-n="${esc(n)}">+ ${esc(n)}</button>`).join('') : '';
    $('#chips').querySelectorAll('.chip').forEach((b) => { b.onclick = () => addCourse(b.dataset.n); });
    $('#swatches').innerHTML = COLORS.map((c) => `<button class="sw1 ${c === pickColor ? 'on' : ''}" data-c="${c}" style="background:${c}" aria-label="${c}"></button>`).join('');
    $('#swatches').querySelectorAll('.sw1').forEach((b) => { b.onclick = () => { pickColor = b.dataset.c; paintCourses(); }; });
  }
  function addCourse(name) {
    name = (name || '').trim();
    if (!name) return;
    if (courses.some((c) => c.name === name)) { toast('มีวิชานี้อยู่แล้ว'); return; }
    courses.push({ name, color: HEX.test(pickColor) ? pickColor : COLORS[0] });
    const i = $('#cname'); if (i) i.value = '';
    paintCourses();
  }

  async function loadMics() {
    let list = [];
    try { list = await api.get('/api/native/devices'); } catch (e) { return; }
    if (dead || !$('#mic')) return;
    const cur = cfg.input_device || 'default';
    const names = list.map((d) => (d.index === 'default' ? 'default' : d.name));
    if (!names.includes(cur)) list.push({ index: cur, name: cur });
    $('#mic').innerHTML = list.map((d) => { const v = d.index === 'default' ? 'default' : d.name; return `<option value="${esc(v)}">${esc(d.name)}</option>`; }).join('');
    $('#mic').value = cur;
    $('#mic-card').hidden = false;
    $('#mic').onchange = () => save({ input_device: $('#mic').value });
  }

  function build() {
    const f = cfg.folders || {};
    el.innerHTML = `<div class="topbar"><h2>ตั้งค่า</h2></div><div class="setgrid">
    <section class="card"><h3>📚 Obsidian vault</h3>
      <div class="frow"><input id="vault" placeholder="ยังไม่ได้ตั้ง (ข้ามได้)" value="${esc(cfg.vault_path || '')}"><button class="btn" data-pick="#vault">เลือก…</button></div>
      <div class="hint" id="vhint" ${window.LS.state.vaultPending ? '' : 'hidden'}>รออนุญาตให้ Lecture Sum เข้าถึงโฟลเดอร์ (ดูหน้าต่างของ macOS)</div>
      <div class="acts"><button class="btn cta" id="s-vault">บันทึก</button></div></section>
    <section class="card"><h3>🗂 โฟลเดอร์ปลายทางใน vault</h3>
      <label>เลคเชอร์<input id="f-lecture" value="${esc(f.lecture)}"></label>
      <label>ประชุม<input id="f-meeting" value="${esc(f.meeting)}"></label>
      <label>Voice memo<input id="f-memo" value="${esc(f.memo)}"></label>
      <div class="acts"><button class="btn cta" id="s-folders">บันทึก</button></div></section>
    <section class="card"><h3>💾 ที่เก็บเสียง</h3>
      <div class="frow"><input id="audio" value="${esc(cfg.audio_dir)}"><button class="btn" data-pick="#audio">เลือก…</button></div>
      <div class="stat" id="st-audio"></div>
      <div class="acts"><button class="btn cta" id="s-audio">บันทึก</button></div></section>
    <section class="card" id="mic-card" hidden><h3>🎤 ไมโครโฟน</h3>
      <select id="mic"><option value="default">ค่าเริ่มต้นของระบบ</option></select></section>
    <section class="card"><h3>🌐 ภาษาเริ่มต้น</h3>
      <select id="lang"><option value="auto">ตรวจเอง</option><option value="en">English</option><option value="th">ไทย</option></select></section>
    <section class="card"><h3>🎨 ธีม</h3><div class="sw" id="theme">
      ${[['auto', 'ตามเครื่อง'], ['light', 'สว่าง'], ['dark', 'มืด']].map(([k, l]) => `<button data-t="${k}" class="${(cfg.theme || 'auto') === k ? 'on' : ''}">${l}</button>`).join('')}</div></section>
    <section class="card wide"><h3>🎓 วิชา</h3><div id="courses"></div>
      <div class="frow"><input id="cname" placeholder="ชื่อวิชา"><button class="btn" id="cadd">เพิ่ม</button></div>
      <div class="swatches" id="swatches"></div><div class="chips" id="chips"></div>
      <div class="acts"><button class="btn cta" id="s-courses">บันทึกวิชา</button></div></section>
    <section class="card"><h3>🤖 Claude</h3><div class="stat" id="st-claude"></div>
      <div class="acts"><button class="btn" id="recheck">ตรวจอีกครั้ง</button></div></section>
    <section class="card"><h3>🎙 โมเดลถอดเสียง</h3><div class="stat" id="st-model"></div>
      <div class="acts"><button class="btn cta" id="dl" hidden>ดาวน์โหลด</button></div></section>
    <section class="card"><h3>ℹ️ เวอร์ชัน</h3><div class="stat" id="st-ver">–</div></section></div>`;
    $('#lang').value = cfg.default_lang || 'auto';
    courses = (cfg.courses || []).map((c) => ({ name: c.name, color: c.color }));
    el.querySelectorAll('[data-pick]').forEach((b) => { b.onclick = () => pickInto($(b.dataset.pick)); });
    $('#s-vault').onclick = () => save({ vault_path: $('#vault').value.trim() || null });
    $('#s-folders').onclick = () => {
      const g = (k) => $(`#f-${k}`).value.trim();
      if (!g('lecture') || !g('meeting') || !g('memo')) { toast('ชื่อโฟลเดอร์ต้องไม่ว่าง', 'err'); return; }
      save({ folders: { lecture: g('lecture'), meeting: g('meeting'), memo: g('memo') } });
    };
    $('#s-audio').onclick = async () => {
      const dir = $('#audio').value.trim();
      if (!dir) return;
      if (dir === cfg.audio_dir) { toast('ยังไม่ได้เปลี่ยนที่เก็บ'); return; }
      const mv = await ask('ย้ายไฟล์เสียงเดิมไปด้วยไหม?', 'ไฟล์เสียงที่อัด/นำเข้าไว้แล้วจะถูกย้ายไปที่เก็บใหม่ (ถ้าไม่ย้าย จะยังเปิดไฟล์เก่าจากที่เดิม)', [
        { label: 'ยกเลิก', value: null }, { label: 'ไม่ย้าย', value: false }, { label: 'ย้ายไปด้วย', value: true, cta: true }]);
      if (mv === null) return;
      if (await save(mv ? { audio_dir: dir, move_existing: true } : { audio_dir: dir })) { clearTimeout(timer); poll(); }
    };
    if (window.LS.state.status && window.LS.state.status.native_available) loadMics();
    $('#lang').onchange = () => save({ default_lang: $('#lang').value });
    $('#theme').querySelectorAll('button').forEach((b) => {
      b.onclick = async () => { await setTheme(b.dataset.t); cfg.theme = b.dataset.t; $('#theme').querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === b)); };
    });
    $('#cadd').onclick = () => addCourse($('#cname').value);
    $('#cname').onkeydown = (e) => { if (e.key === 'Enter') addCourse(e.target.value); };
    $('#s-courses').onclick = () => save({ courses: courses.filter((c) => c.name && HEX.test(c.color)) });
    $('#recheck').onclick = async () => {
      try { st = { ...st, claude: await api.post('/api/claude/check') }; paintDynamic(); clearTimeout(timer); poll(); } catch (e) { toast(e.detail, 'err'); }
    };
    $('#dl').onclick = async () => {
      try { await api.post('/api/model/download'); clearTimeout(timer); poll(); } catch (e) { toast(e.detail, 'err'); }
    };
    paintCourses();
    if (!(window.LS.state.suggest || []).length) {
      api.get('/api/courses/suggest').then((s) => { window.LS.state.suggest = s; if (!dead) { paintCourses(); $('#vhint').hidden = !window.LS.state.vaultPending; } }).catch(() => {});
    }
    poll();
  }

  api.get('/api/settings').then((c) => { if (!dead) { cfg = c; build(); } }).catch((e) => { el.innerHTML = `<div class="soon">${esc(e.detail)}</div>`; });
  // update() is a no-op on purpose: SSE must never wipe a half-edited form.
  return { update() {}, destroy() { dead = true; clearTimeout(timer); } };
}
