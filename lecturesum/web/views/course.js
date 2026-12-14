// Course page: header, record/import/slides actions, drop zone, tabs (classes / slides).
import { api, upload } from '../api.js';
import { askUseLocal } from '../local-sheet.js';
import { esc, toast, navigate, safeColor, safeDecode, RENAME_NOTE } from '../app.js';
import { mountRecordCard } from '../rec-ui.js';
import { swatchesHtml, bindSwatches } from '../courses.js';
import { jobRow, openSheet, fmtDate } from './home.js';
import { ask } from './settings.js';

const AUDIO = /\.(m4a|mp3|wav|aac|webm|ogg|flac|mp4|caf)$/i;
const isPdf = (f) => f.type === 'application/pdf' || /\.pdf$/i.test(f.name);
const isAudio = (f) => (f.type || '').startsWith('audio/') || AUDIO.test(f.name);
const lsGet = (k) => { try { return localStorage.getItem(k); } catch (e) { return null; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } };

const PACK = {
  none: ['p-idle', 'ยังไม่สรุป'], queued: ['p-run', '<span class="spin"></span>กำลังสรุป…'], working: ['p-run', '<span class="spin"></span>กำลังสรุป…'],
  done: ['p-ok', '✓ มีชุดทบทวน'], error: ['p-err', '✕ ลองใหม่'],
};

// POST a form with progress; on a 409 storage error offer the local disk and retry once.
async function send(path, fd, onProg) {
  try { return await upload(path, fd, onProg); }
  catch (e) {
    if (e.status === 409 && e.storage && await askUseLocal(e.storage)) { fd.set('use_local', '1'); return upload(path, fd, onProg); }
    throw e;
  }
}

function docCard(d, reload) {
  const st = PACK[d.pack_status] ? d.pack_status : 'none';
  const [cls, label] = PACK[st];
  const el = document.createElement('div');
  el.className = 'dcard';
  const act = { none: '<button class="btn" data-pack>✨ สรุปสไลด์</button>',
    queued: '<button class="btn" disabled><span class="spin"></span>กำลังสรุป…</button>',
    working: '<button class="btn" disabled><span class="spin"></span>กำลังสรุป…</button>',
    done: '<button class="btn cta" data-open>📖 เปิดชุดทบทวน</button><button class="btn sm" data-redo>สรุปใหม่</button>',
    error: '<button class="btn" data-pack>ลองใหม่</button>' }[st];
  el.innerHTML = `<div class="dic">📄</div><div class="tx"><div class="t">${esc(d.title)}</div>
    <div class="m">${esc([`${d.pages || 0} หน้า`, fmtDate(d.created_at)].filter(Boolean).join(' · '))}</div></div>
    <span class="pill ${cls}">${label}</span>${act}`;
  if (st === 'error' && d.pack_error) el.querySelector('.pill').title = d.pack_error;
  const go = () => navigate(`#/doc/${encodeURIComponent(d.id)}`);
  el.onclick = go;
  const pack = async (btn) => {
    btn.disabled = true;
    try { await api.post(`/api/documents/${encodeURIComponent(d.id)}/pack`); toast('ส่งเข้าคิวสรุปแล้ว', 'good'); reload(); window.LS.refresh(); }
    catch (er) { toast(er.detail, 'err'); btn.disabled = false; }
  };
  const q = (sel, fn) => { const b = el.querySelector(sel); if (b) b.onclick = (e) => { e.stopPropagation(); fn(b); }; };
  q('[data-pack]', pack);
  q('[data-open]', go);
  q('[data-redo]', async (b) => {
    if (await ask('สรุปสไลด์ใหม่?', 'ชุดทบทวนเดิมจะถูกแทนที่ด้วยผลสรุปใหม่', [{ label: 'ยกเลิก', value: false }, { label: 'สรุปใหม่', value: true, cta: true }])) pack(b);
  });
  return el;
}

export function renderCourse(el, state) {
  const cid = safeDecode(state.route.arg);
  let dead = false, course = null, tab = lsGet(`ls.coursetab.${cid}`) === 'docs' ? 'docs' : 'jobs', rc = null;
  el.classList.add('coursepage');
  el.innerHTML = '<div class="loading">กำลังโหลด…</div>';

  function build() {
    el.innerHTML = `<div class="chead"><div class="cdot-wrap"><button class="cdot" id="cdot" aria-label="เปลี่ยนสี"></button></div>
        <div class="ctitle"><input id="cname" maxlength="80" aria-label="ชื่อวิชา"><div class="m" id="ccount"></div></div>
        <button class="btn" id="cmenu" aria-label="เมนูวิชา">⋯</button></div>
      <div class="swpop" id="swpop" hidden></div>
      <div class="cacts"><button class="btn cta" id="arec">⏺ อัดในวิชานี้</button><button class="btn" id="aimp">⬆︎ นำเข้าเสียง</button><button class="btn" id="apdf">📄 เพิ่มสไลด์ PDF</button>
        <input type="file" id="fa" accept="audio/*,.m4a,.mp3,.wav,.aac,.webm" hidden><input type="file" id="fp" accept=".pdf,application/pdf" multiple hidden></div>
      <div class="card" id="recslot" hidden></div><div class="upst" id="upst" hidden></div>
      <div class="tabs"><button data-t="jobs">คลาส</button><button data-t="docs">สไลด์</button></div>
      <div class="card" id="cbody"></div><div class="dropv" id="dropv" hidden>วางไฟล์เสียงหรือ PDF ที่นี่</div>`;
    const $ = (s) => el.querySelector(s);
    $('#cname').value = course.name;
    $('#cname').onblur = rename;
    $('#cname').onkeydown = (e) => { if (e.key === 'Enter') e.target.blur(); else if (e.key === 'Escape') { e.target.value = course.name; e.target.blur(); } };
    $('#cdot').onclick = () => { const p = $('#swpop'); p.hidden = !p.hidden; if (!p.hidden) paintSw(); };
    $('#cmenu').onclick = removeCourse;
    $('#arec').onclick = openRec;
    $('#aimp').onclick = () => $('#fa').click();
    $('#fa').onchange = (e) => { const f = e.target.files[0]; e.target.value = ''; if (f) openSheet(f, state, { course_id: course.id, course_name: course.name }); };
    $('#apdf').onclick = () => $('#fp').click();
    $('#fp').onchange = (e) => { const fs = [...e.target.files]; e.target.value = ''; handleFiles(fs); };
    el.querySelectorAll('.tabs button').forEach((b) => { b.onclick = () => { tab = b.dataset.t; lsSet(`ls.coursetab.${cid}`, tab); paintLists(); }; });
    paintHead(); paintLists();
  }

  const $$ = (s) => el.querySelector(s);
  function openRec() {
    const slot = $$('#recslot');
    if (!slot || !course) return false;
    if (rc) rc.destroy();
    slot.hidden = false; slot.innerHTML = '';
    rc = mountRecordCard(slot, { preset: { course_id: course.id, course_name: course.name }, openForm: true });
  }
  function paintHead() {
    if (!$$('#cdot')) return;
    $$('#cdot').style.background = safeColor(course.color);
    const inp = $$('#cname');
    if (document.activeElement !== inp) inp.value = course.name;
    $$('#ccount').textContent = `${course.lectures.length} คลาส · ${course.documents.length} สไลด์`;
  }
  function paintSw() {
    const p = $$('#swpop');
    p.innerHTML = `<div class="swatches">${swatchesHtml(course.color)}</div>`;
    bindSwatches(p, async (c) => { p.hidden = true; await patch({ color: c }); });
  }
  function paintLists() {
    if (!$$('#cbody')) return;
    el.querySelectorAll('.tabs button').forEach((b) => b.classList.toggle('on', b.dataset.t === tab));
    const body = $$('#cbody');
    body.innerHTML = '';
    if (tab === 'jobs') {
      if (!course.lectures.length) body.innerHTML = '<div class="empty">ยังไม่มีคลาสในวิชานี้ — กด ⏺ อัดในวิชานี้ หรือลากไฟล์เสียงมาวางได้เลย</div>';
      for (const j of course.lectures) body.appendChild(jobRow(j));
    } else {
      if (!course.documents.length) body.innerHTML = '<div class="empty">ยังไม่มีสไลด์ — กด 📄 เพิ่มสไลด์ PDF หรือลากไฟล์ PDF มาวาง</div>';
      for (const d of course.documents) body.appendChild(docCard(d, load));
    }
    paintHead();
  }

  async function load() {
    try { course = await api.get(`/api/courses/${encodeURIComponent(cid)}`); }
    catch (e) {
      if (dead) return;
      if (e.status === 404) { el.innerHTML = '<div class="soon"><b>ไม่พบวิชานี้</b></div>'; return; }
      if (!course) {
        el.innerHTML = `<div class="soon"><b>โหลดไม่สำเร็จ</b><br>${esc(e.detail || '')}<br><button class="btn" id="retry">ลองอีกครั้ง</button></div>`;
        el.querySelector('#retry').onclick = () => { el.innerHTML = '<div class="loading">กำลังโหลด…</div>'; load(); };
      }
      return;
    }
    if (dead) return;
    if ($$('#cbody')) { paintHead(); paintLists(); } else build();
  }
  async function patch(body) {
    try { await api.patch(`/api/courses/${encodeURIComponent(cid)}`, body); await load(); window.LS.refresh(); return true; }
    catch (e) { toast(e.detail, 'err'); return false; }
  }
  async function rename() {
    const v = $$('#cname').value.trim();
    if (!v || v === course.name) { $$('#cname').value = course.name; return; }
    if (await patch({ name: v })) toast(RENAME_NOTE, 'good'); else $$('#cname').value = course.name;
  }
  async function removeCourse() {
    const go = await ask(`ลบวิชา "${course.name}"?`, 'ลบได้เฉพาะวิชาที่ยังว่าง ถ้ามีคลาสหรือสไลด์ จะเสนอให้เก็บเข้าคลังแทน', [
      { label: 'ยกเลิก', value: false }, { label: 'ลบวิชา', value: true, cta: true }]);
    if (!go) return;
    try { await api.del(`/api/courses/${encodeURIComponent(cid)}`); toast('ลบวิชาแล้ว', 'good'); window.LS.refresh(); navigate('#/'); }
    catch (e) {
      if (e.status !== 409) { toast(e.detail, 'err'); return; }
      const ar = await ask('วิชานี้ยังมีคลาสหรือสไลด์', 'เก็บเข้าคลังแทนไหม? ข้อมูลทั้งหมดยังอยู่ แค่ซ่อนจากรายการ', [
        { label: 'ยกเลิก', value: false }, { label: 'เก็บเข้าคลัง', value: true, cta: true }]);
      if (!ar) return;
      try { await api.del(`/api/courses/${encodeURIComponent(cid)}?archive=1`); toast('เก็บเข้าคลังแล้ว', 'good'); window.LS.refresh(); navigate('#/'); }
      catch (e2) { toast(e2.detail, 'err'); }
    }
  }

  // ---- uploads: files go one after another with a shared progress bar
  async function handleFiles(files) {
    const pdfs = files.filter(isPdf), audios = files.filter((f) => !isPdf(f) && isAudio(f));
    const other = files.length - pdfs.length - audios.length;
    if (other) toast(`ข้าม ${other} ไฟล์ — รองรับเฉพาะไฟล์เสียงและ PDF`, 'err');
    const jobs = [...audios.map((f) => ['/api/jobs', f]), ...pdfs.map((f) => [`/api/courses/${encodeURIComponent(cid)}/documents`, f])];
    const st = $$('#upst');
    let n = 0;
    for (const [path, f] of jobs) {
      n += 1;
      st.hidden = false;
      const paint = (p) => { st.innerHTML = `<div class="m">กำลังอัปโหลด ${esc(f.name)} (${n}/${jobs.length})</div><div class="prog"><i style="width:${Math.round(p * 100)}%"></i></div>`; };
      paint(0);
      const fd = new FormData();
      fd.append('file', f);
      if (path === '/api/jobs') {
        fd.append('type', 'lecture'); fd.append('course_id', cid);
        fd.append('title', f.name.replace(/\.[^.]+$/, '')); fd.append('lang', (state.settings && state.settings.default_lang) || 'auto');
      }
      try {
        const r = await send(path, fd, paint);
        if (r && r.duplicate) toast('มีสไลด์นี้แล้ว');
        else toast(path === '/api/jobs' ? 'นำเข้าแล้ว กำลังเข้าคิว' : 'เพิ่มสไลด์แล้ว', 'good');
      } catch (e) {
        if (!e.aborted) toast(`${f.name}: ${e.status === 413 ? 'ไฟล์ใหญ่เกินไป' : e.status === 422 ? 'อ่านไฟล์ไม่ได้' : (e.detail || 'อัปโหลดไม่สำเร็จ')}`, 'err');
      }
      if (dead) return;
    }
    st.hidden = true; st.innerHTML = '';
    if (pdfs.length && !audios.length) { tab = 'docs'; lsSet(`ls.coursetab.${cid}`, tab); }
    await load(); window.LS.refresh();
  }

  // page-wide drag & drop
  let depth = 0;
  const hasFiles = (e) => e.dataTransfer && [...(e.dataTransfer.types || [])].includes('Files');
  const showDrop = (on) => { const d = $$('#dropv'); if (d) d.hidden = !on; };
  el.addEventListener('dragenter', (e) => { if (hasFiles(e)) { depth += 1; showDrop(true); } });
  el.addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
  el.addEventListener('dragleave', (e) => { if (hasFiles(e)) { depth = Math.max(0, depth - 1); if (!depth) showDrop(false); } });
  el.addEventListener('drop', (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault(); depth = 0; showDrop(false);
    if (course) handleFiles([...e.dataTransfer.files]);
  });

  load();
  // SSE: refresh the lists only; header input, record form and sheets are left alone.
  return { update() { load(); }, openRec, destroy() { dead = true; if (rc) rc.destroy(); } };
}
