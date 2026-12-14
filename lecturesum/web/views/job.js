import { api } from '../api.js';
import { typeInfo } from '../icons.js';
import { esc, toast, navigate } from '../app.js';
import { fmtDuration, fmtDate } from './home.js';
import { renderSummary, fmtTime } from '../markdown.js';
import { createPlayer } from '../player.js';

const BUSY = ['queued', 'transcribing', 'summarizing', 'recording'];
const NOAUDIO = '💾 ไฟล์เสียงไม่ได้อยู่ในเครื่องตอนนี้ (SSD ไม่ได้เสียบ?) — อ่านสรุปและ transcript ได้ตามปกติ';

function confirmDialog({ title, body, okText, checkbox }) {
  return new Promise((resolve) => {
    const sc = document.createElement('div');
    sc.className = 'scrim';
    sc.innerHTML = `<div class="sheet"><h3>${esc(title)}</h3><div style="font-size:13px;color:var(--ink2)">${esc(body)}</div>
      ${checkbox ? `<label class="chk"><input type="checkbox" id="cb"> ${esc(checkbox)}</label>` : ''}
      <div class="acts"><button class="btn" data-a="no">ยกเลิก</button><button class="btn cta" data-a="ok">${esc(okText)}</button></div></div>`;
    const done = (v) => { sc.remove(); document.removeEventListener('keydown', esc_); resolve(v); };
    const esc_ = (e) => { if (e.key === 'Escape') done(null); };
    document.addEventListener('keydown', esc_);
    sc.addEventListener('click', (e) => {
      const a = e.target.closest && e.target.closest('[data-a]');
      if (a) done(a.dataset.a === 'ok' ? { checked: !!(sc.querySelector('#cb') || {}).checked } : null);
      else if (e.target === sc) done(null);
    });
    sc.dataset.jobDlg = '1';
    document.body.appendChild(sc);
  });
}

export function renderJob(el, state) {
  const id = state.route.arg;
  const base = `/api/jobs/${encodeURIComponent(id)}`;
  let job = null, player = null, tab = 'summary', segs = [], rows = [], curIdx = -1;
  let lastScroll = 0, programmatic = 0, alive = true, tcol = null, backBtn = null;
  let playerKey = '';
  let root = null;

  const seekTo = (t) => {
    if (player) { player.seek(t); player.play(); }
    else toast('ไม่มีไฟล์เสียงให้เล่นตอนนี้');
  };

  let jsig = '';
  async function load() {
    try {
      let j;
      if (!job) j = await api.get(base);
      else {
        j = await api.get(`${base}?include_segments=0`);
        if (j.segment_count !== (job.segments || []).length || j.status !== job.status && j.segment_count) j = await api.get(base);
        else j.segments = job.segments;
      }
      if (!alive) return;
      const first = !job;
      job = j;
      const sig = [j.status, j.progress, (j.summary_md || '').length, j.title, j.audio_reachable, (j.pins || []).length,
        j.segment_count, j.error, j.note_path, j.duration].join('|');
      if (!first && sig === jsig) return;
      jsig = sig;
      if (!root) build(); else refresh();
    } catch (e) {
      if (!alive) return;
      if (!job) el.innerHTML = `<div class="soon"><b>${esc(e.status === 404 ? 'ไม่พบงานนี้' : e.detail)}</b></div>`;
    }
  }

  // ---- skeleton (built once) ----
  function build() {
    el.innerHTML = '';
    root = document.createElement('div');
    root.className = 'job';
    root.innerHTML = `<div class="dhead"><div class="hl"><div class="crumb"></div><h2 title="คลิกเพื่อแก้ชื่อ"></h2><div class="chips"></div></div><div class="hacts"></div></div>
      <div class="tabs"></div><div class="dbody"><div class="col lcol"></div><div class="col tcol"></div></div><div class="pbar"></div>`;
    el.appendChild(root);
    root.querySelector('h2').onclick = editTitle;
    root.querySelector('.tabs').onclick = (e) => {
      const b = e.target.closest('button[data-tab]');
      if (b && !b.disabled) { tab = b.dataset.tab; renderTabs(); renderBody(); }
    };
    refresh();
  }

  function refresh() {
    renderHead(); renderTabs(); renderBody(); renderPlayer();
  }

  function renderHead() {
    const t = typeInfo[job.type] || typeInfo.lecture;
    const crumb = job.type === 'lecture' ? `${esc(job.course || 'ไม่ระบุวิชา')} › Lectures` : esc(t.label);
    root.querySelector('.crumb').innerHTML = `<a href="#/" style="color:inherit">หน้าแรก</a> › ${crumb}`;
    const h2 = root.querySelector('h2');
    if (!h2.querySelector('input')) h2.textContent = job.title;
    const chips = [fmtDate(job.created_at), fmtDuration(job.duration), job.language && job.language !== 'auto' ? job.language.toUpperCase() : '', (job.pins || []).length ? `📍 ${job.pins.length} pin` : '']
      .filter(Boolean).map((c) => `<span class="chip">${esc(c)}</span>`).join('');
    root.querySelector('.chips').innerHTML = chips;
    const acts = root.querySelector('.hacts');
    const busy = BUSY.includes(job.status);
    acts.innerHTML = `${job.note_path ? '<a class="btn" id="obs">↗ เปิดใน Obsidian</a>' : ''}
      <button class="btn" id="re" ${busy ? 'disabled' : ''}>⟳ สรุปใหม่</button><button class="btn" id="del" ${busy ? 'disabled' : ''}>🗑 ลบ</button>`;
    const o = acts.querySelector('#obs');
    if (o) o.href = 'obsidian://open?path=' + encodeURIComponent(job.note_path);
    acts.querySelector('#re').onclick = onRetry;
    acts.querySelector('#del').onclick = onDelete;
  }

  function editTitle() {
    const h2 = root.querySelector('h2');
    if (h2.querySelector('input')) return;
    const inp = document.createElement('input');
    inp.className = 'ti'; inp.value = job.title;
    h2.textContent = ''; h2.appendChild(inp); inp.focus(); inp.select();
    let finished = false;
    const finish = async (save) => {
      if (finished) return; finished = true;
      const v = inp.value.trim();
      h2.textContent = job.title;
      if (save && v && v !== job.title) {
        try { job = await api.patch(base, { title: v }).then((r) => ({ ...job, ...r })); h2.textContent = job.title; window.LS.refresh(); }
        catch (e) { toast(e.detail, 'err'); }
      }
    };
    inp.onkeydown = (e) => { if (e.key === 'Enter') finish(true); else if (e.key === 'Escape') finish(false); };
    inp.onblur = () => finish(true);
  }

  async function onRetry() {
    const r = await confirmDialog({ title: 'สรุปใหม่?', body: 'ระบบจะสรุปบันทึกนี้อีกครั้ง (ถอดเสียงใหม่ถ้ายังไม่มี transcript)', okText: 'สรุปใหม่' });
    if (!r) return;
    try { await api.post(`${base}/retry`); toast('ส่งเข้าคิวใหม่แล้ว', 'good'); load(); window.LS.refresh(); }
    catch (e) { toast(e.detail, 'err'); }
  }
  async function onDelete() {
    const r = await confirmDialog({ title: 'ลบบันทึกนี้?', body: `"${job.title}" จะถูกลบถาวร`, okText: 'ลบ', checkbox: 'ลบไฟล์เสียงด้วย' });
    if (!r) return;
    try { await api.del(`${base}?delete_audio=${r.checked ? 1 : 0}`); toast('ลบแล้ว', 'good'); navigate('#/'); window.LS.refresh(); }
    catch (e) { toast(e.detail, 'err'); }
  }

  function renderTabs() {
    const n = (job.segments || []).length;
    root.querySelector('.tabs').innerHTML = `<button data-tab="summary" class="${tab === 'summary' ? 'on' : ''}">📝 สรุป</button>
      <button disabled>💬 ถาม AI <span class="n">เร็วๆ นี้</span></button><button disabled>🃏 Flashcard <span class="n">เร็วๆ นี้</span></button>
      <button data-tab="transcript" class="${tab === 'transcript' ? 'on' : ''}">📄 Transcript${n ? ` <span class="n">${n}</span>` : ''}</button>`;
  }

  // ---- body ----
  function summaryNode() {
    const box = document.createElement('div');
    if (job.status === 'recording') {
      box.innerHTML = '<div class="state"><b>กำลังอัด</b><div>กำลังอัดเสียงอยู่ — หยุดเพื่อประมวลผล</div><button class="btn cta" id="sp">⏹ หยุดและประมวลผล</button></div>';
      box.querySelector('#sp').onclick = async () => {
        try { await api.post(`/api/recordings/${encodeURIComponent(job.id)}/stop`); toast('ส่งเข้าคิวประมวลผลแล้ว', 'good'); load(); window.LS.refresh(); } catch (e) { toast(e.detail, 'err'); }
      };
    } else if (BUSY.includes(job.status)) {
      const pct = Math.round((job.progress || 0) * 100);
      const idx = job.status === 'summarizing' ? 1 : 0;
      const names = ['ถอดเสียง', 'สรุป', 'บันทึก'];
      box.innerHTML = `<div class="steps">${names.map((s, i) => `<span class="s ${i < idx ? 'done' : i === idx && job.status !== 'queued' ? 'on' : ''}">${i < idx ? '✓' : i + 1}. ${s}</span>`).join('<span class="ar">→</span>')}</div>
        <div class="state"><div>${job.status === 'queued' ? 'รอคิว…' : job.status === 'transcribing' ? `กำลังถอดเสียง ${pct}%` : 'กำลังสรุป…'}</div>
        <div class="prog"><i style="width:${job.status === 'queued' ? 0 : pct}%"></i></div></div>`;
    } else if (job.status === 'error') {
      box.innerHTML = `<div class="state err"><b>✕ สรุปไม่สำเร็จ</b><div>${esc(job.error || 'ไม่ทราบสาเหตุ')}</div><button class="btn cta" id="rt">ลองใหม่</button></div>`;
      box.querySelector('#rt').onclick = async () => {
        try { await api.post(`${base}/retry`); load(); window.LS.refresh(); } catch (e) { toast(e.detail, 'err'); }
      };
    } else if (job.status === 'interrupted') {
      box.innerHTML = '<div class="state"><b>อัดค้าง</b><div>การอัดเสียงถูกขัดจังหวะ — ประมวลผลส่วนที่อัดได้เลย</div><button class="btn cta" id="rs">ประมวลผลส่วนที่อัดได้</button></div>';
      box.querySelector('#rs').onclick = async () => {
        try { await api.post(`${base}/resume`); toast('ส่งเข้าคิวประมวลผลแล้ว', 'good'); load(); window.LS.refresh(); } catch (e) { toast(e.detail, 'err'); }
      };
    } else if (job.summary_md) {
      box.appendChild(renderSummary(job.summary_md, onSeekClick));
    } else {
      box.innerHTML = '<div class="state">ยังไม่มีสรุป</div>';
    }
    return box;
  }
  const onSeekClick = (t) => seekTo(t);

  function transcriptNode() {
    const wrap = document.createElement('div');
    segs = job.segments || [];
    rows = [];
    curIdx = -1;
    if (!segs.length) { wrap.innerHTML = '<div class="empty" style="color:var(--ink3);font-size:13px">ยังไม่มี transcript</div>'; return wrap; }
    const frag = document.createDocumentFragment();
    segs.forEach((s, i) => {
      const r = document.createElement('div');
      r.className = 'tr'; r.dataset.i = i;
      r.innerHTML = `<code>${fmtTime(s.start)}</code><span></span>`;
      r.lastChild.textContent = s.text;
      frag.appendChild(r); rows.push(r);
    });
    wrap.appendChild(frag);
    wrap.onclick = (e) => { const r = e.target.closest('.tr'); if (r) seekTo(segs[+r.dataset.i].start); };
    return wrap;
  }

  let lsig = '', nseg = -1;
  function renderBody() {
    const body = root.querySelector('.dbody');
    const left = body.querySelector('.lcol');
    tcol = body.querySelector('.tcol');
    body.classList.toggle('one', tab === 'transcript');
    left.hidden = tab === 'transcript';
    const sig = `${job.status}|${job.progress}|${(job.summary_md || '').length}|${job.error || ''}`;
    if (sig !== lsig) { lsig = sig; left.innerHTML = ''; left.appendChild(summaryNode()); }
    const n = (job.segments || []).length;
    if (n !== nseg) {
      nseg = n;
      const top = tcol.scrollTop;
      tcol.innerHTML = '<h3>Transcript</h3>';
      tcol.appendChild(transcriptNode());
      backBtn = document.createElement('button');
      backBtn.className = 'back'; backBtn.textContent = '↧ กลับไปตำแหน่งที่เล่น';
      backBtn.onclick = () => { lastScroll = 0; backBtn.classList.remove('show'); scrollNow(true); };
      tcol.appendChild(backBtn);
      tcol.scrollTop = top;
      if (!tcol._wired) {
        tcol._wired = true;
        const mark = () => { if (programmatic > 0) return; lastScroll = Date.now(); if (curIdx >= 0 && backBtn) backBtn.classList.add('show'); };
        tcol.addEventListener('wheel', mark, { passive: true });
        tcol.addEventListener('touchmove', mark, { passive: true });
        tcol.addEventListener('keydown', mark);
      }
    }
    if (curIdx >= 0 && rows[curIdx]) rows[curIdx].classList.add('now');
  }

  // ---- sync ----
  function findIdx(t) {
    let lo = 0, hi = segs.length - 1, ans = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (segs[mid].start <= t) { ans = mid; lo = mid + 1; } else hi = mid - 1;
    }
    return ans;
  }
  function scrollNow(force) {
    const r = rows[curIdx];
    if (!r || !r.isConnected) return;
    if (!force && Date.now() - lastScroll < 4000) return;
    programmatic++;
    r.scrollIntoView({ block: 'center', behavior: 'smooth' });
    setTimeout(() => { programmatic--; }, 700);
    if (backBtn) backBtn.classList.remove('show');
  }
  function onTime(t) {
    if (!segs.length) return;
    const i = findIdx(t);
    if (i === curIdx) return;
    if (rows[curIdx]) rows[curIdx].classList.remove('now');
    curIdx = i;
    if (i < 0 || !rows[i]) return;
    rows[i].classList.add('now');
    if (Date.now() - lastScroll < 4000) { if (backBtn) backBtn.classList.add('show'); } else scrollNow(false);
  }

  // ---- player ----
  async function renderPlayer() {
    const bar = root.querySelector('.pbar');
    // only rebuild when reachability or playability changes (not on every status tick)
    const playable = !(BUSY.includes(job.status) && !(job.segments || []).length);
    const key = `${job.audio_reachable}|${playable}`;
    if (key === playerKey) return;
    playerKey = key;
    if (player) { player.destroy(); player = null; }
    bar.innerHTML = '';
    if (job.audio_reachable === false) {
      bar.innerHTML = `<div class="player off">${NOAUDIO}</div>`;
      return;
    }
    if (!playable) return; // nothing to play yet
    let peaks = [], duration = job.duration || 0;
    try { const p = await api.get(`${base}/peaks`); peaks = p.peaks || []; duration = p.duration || duration; }
    catch (e) { if (e.status === 404) { bar.innerHTML = `<div class="player off">${NOAUDIO}</div>`; return; } }
    if (!alive || key !== playerKey) return;
    const host = document.createElement('div');
    bar.appendChild(host);
    player = createPlayer(host, { src: `${base}/audio`, peaks, duration, pins: job.pins || [], onTime });
  }

  load();
  return {
    update() { if (root) load(); },
    destroy() { alive = false; document.querySelectorAll('[data-job-dlg]').forEach((n) => n.remove()); if (player) player.destroy(); player = null; },
  };
}
