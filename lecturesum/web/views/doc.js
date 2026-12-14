// Document page: PDF viewer (iframe) + AI study pack panel.
import { api } from '../api.js';
import { esc, toast, navigate, safeDecode } from '../app.js';
import { renderPack } from '../markdown.js';
import { fmtDate } from './home.js';
import { ask } from './settings.js';

const BUSY = ['queued', 'working'];

export function renderDoc(el, state) {
  const id = safeDecode(state.route.arg);
  const base = `/api/documents/${encodeURIComponent(id)}`;
  let doc = null, dead = false, sig = '', timer = null, page = 1, startedAt = 0;
  el.classList.add('docpage');
  el.innerHTML = '<div class="loading">กำลังโหลด…</div>';
  const $ = (s) => el.querySelector(s);

  const clamp = (n) => Math.max(1, Math.min(doc.pages || 1, Math.round(Number(n)) || 1));
  function goto(n) {
    const prev = page;
    page = clamp(n);
    const f = $('#dv'), inp = $('#pgno');
    // query ด้วย เพื่อให้ WebKit นับเป็น navigation จริง (มันอาจไม่สนใจการเปลี่ยนแค่ fragment ของ PDF)
    if (f && page !== prev) f.src = `${base}/file?p=${page}#page=${page}`;
    if (inp) inp.value = page;
  }

  function build() {
    const cname = doc.course_name || 'วิชา';
    el.innerHTML = `<div class="dhead">
        <a class="crumb" href="#/course/${encodeURIComponent(doc.course_id)}">‹ ${esc(cname)}</a>
        <input id="dtitle" class="dtitle" maxlength="200" aria-label="ชื่อเอกสาร">
        <span class="m">${doc.pages || 0} หน้า</span><div class="sp"></div>
        <button class="btn" id="ddel">🗑 ลบ</button></div>
      <div class="dsplit">
        <div class="card dview"><div class="dnav"><button class="btn sm" id="pprev" aria-label="หน้าก่อนหน้า">‹</button>
          <input id="pgno" type="number" min="1" max="${doc.pages || 1}" value="${page}" aria-label="หน้า"><span class="m">/ ${doc.pages || 1}</span>
          <button class="btn sm" id="pnext" aria-label="หน้าถัดไป">›</button></div>
          <iframe id="dv" title="PDF" src="${base}/file#page=${page}"></iframe></div>
        <div class="card dpack" id="dpack"></div></div>`;
    const t = $('#dtitle');
    t.value = doc.title;
    t.onblur = rename;
    t.onkeydown = (e) => { if (e.key === 'Enter') t.blur(); else if (e.key === 'Escape') { t.value = doc.title; t.blur(); } };
    $('#pprev').onclick = () => goto(page - 1);
    $('#pnext').onclick = () => goto(page + 1);
    $('#pgno').onchange = (e) => goto(e.target.value);
    $('#ddel').onclick = del;
    sig = '';
    paintPack();
  }

  async function rename() {
    const v = $('#dtitle').value.trim();
    if (!v || v === doc.title) { $('#dtitle').value = doc.title; return; }
    try { doc = { ...doc, ...(await api.patch(base, { title: v })) }; toast('เปลี่ยนชื่อแล้ว', 'good'); window.LS.refresh(); }
    catch (e) { toast(e.detail, 'err'); $('#dtitle').value = doc.title; }
  }

  async function del() {
    const ok = await ask(`ลบ "${doc.title}"?`, 'ไฟล์ PDF และชุดทบทวนจะถูกลบ (โน้ตใน Obsidian ไม่ถูกลบ)', [{ label: 'ยกเลิก', value: false }, { label: 'ลบ', value: true, cta: true }]);
    if (!ok) return;
    try { await api.del(base); toast('ลบแล้ว', 'good'); window.LS.refresh(); navigate(`#/course/${encodeURIComponent(doc.course_id)}`); }
    catch (e) { toast(e.status === 409 ? 'กำลังสรุปอยู่ ลบไม่ได้ตอนนี้' : e.detail, 'err'); }
  }

  async function startPack() {
    try { doc = { ...doc, ...(await api.post(`${base}/pack`)) }; startedAt = Date.now(); paintPack(true); window.LS.refresh(); }
    catch (e) { toast(e.status === 409 ? 'กำลังสรุปอยู่' : e.detail, 'err'); }
  }

  function elapsed() {
    const s = Math.floor((Date.now() - startedAt) / 1000);
    return `ผ่านไป ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  }

  function paintPack(force) {
    const box = $('#dpack');
    if (!box) return;
    const s = `${doc.pack_status}|${doc.pack_updated_at}|${doc.pack_error}|${doc.note_path}`;
    if (!force && s === sig) return;
    sig = s;
    clearInterval(timer); timer = null;
    const st = doc.pack_status;
    if (BUSY.includes(st)) {
      if (!startedAt) startedAt = Date.now();
      box.innerHTML = `<div class="pstate"><span class="spin big"></span><b>กำลังอ่านสไลด์ ${doc.pages || 0} หน้า…</b>
        <div class="m" id="pel">${elapsed()}</div><div class="m">${st === 'queued' ? 'รอคิว' : 'Claude กำลังสรุป'} — ปิดหน้านี้ไปทำอย่างอื่นได้</div></div>`;
      timer = setInterval(() => { const e = $('#pel'); if (e) e.textContent = elapsed(); }, 1000);
    } else if (st === 'done' && doc.pack_md) {
      startedAt = 0;
      const obs = doc.note_path ? `<a class="btn" href="obsidian://open?path=${encodeURIComponent(doc.note_path)}">เปิดใน Obsidian</a>` : '';
      const warn = doc.pack_error ? `<div class="pstate"><div class="m perr">บันทึกลง Obsidian ไม่สำเร็จ: ${esc(doc.pack_error)}</div><button class="btn" id="pretry">ลองอีกครั้ง</button></div>` : '';
      box.innerHTML = `<div class="pbar"><b>📖 ชุดทบทวน</b><div class="sp"></div>${obs}<button class="btn" id="predo">สรุปใหม่</button></div>
        ${warn}<div class="pbody" id="pbody"></div>
        <div class="m pfoot">${esc([doc.pack_model, doc.pack_updated_at ? fmtDate(doc.pack_updated_at) : ''].filter(Boolean).join(' · '))}</div>`;
      $('#pbody').appendChild(renderPack(doc.pack_md, (n) => goto(n)));
      if ($('#pretry')) $('#pretry').onclick = startPack;
      $('#predo').onclick = async () => {
        if (await ask('สรุปสไลด์ใหม่?', 'ชุดทบทวนเดิมจะถูกแทนที่ด้วยผลสรุปใหม่', [{ label: 'ยกเลิก', value: false }, { label: 'สรุปใหม่', value: true, cta: true }])) startPack();
      };
    } else if (st === 'error') {
      startedAt = 0;
      box.innerHTML = `<div class="pstate"><b>✕ สรุปไม่สำเร็จ</b><div class="m perr">${esc(doc.pack_error || 'ไม่ทราบสาเหตุ')}</div><button class="btn cta" id="pgo">ลองใหม่</button></div>`;
      $('#pgo').onclick = startPack;
    } else {
      startedAt = 0;
      box.innerHTML = `<div class="pstate"><div class="pico">✨</div><button class="btn cta big" id="pgo">✨ สรุปสไลด์</button>
        <div class="m">ประมาณ ${(doc.pages || 0) * 3} วินาที</div><div class="m">สร้างสรุป แบบฝึกหัด และเฉลยจากสไลด์</div></div>`;
      $('#pgo').onclick = startPack;
    }
  }

  async function load(first) {
    try {
      const d = await api.get(base);
      if (dead) return;
      doc = d;
      if (first) build(); else { const t = $('#dtitle'); if (t && document.activeElement !== t) t.value = doc.title; paintPack(); }
    } catch (e) {
      if (dead) return;
      if (first) el.innerHTML = `<div class="soon"><b>${esc(e.status === 404 ? 'ไม่พบเอกสาร' : e.detail)}</b></div>`;
    }
  }
  load(true);
  return { update: () => load(false), destroy: () => { dead = true; clearInterval(timer); } };
}
