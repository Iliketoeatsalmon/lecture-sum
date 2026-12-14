import { api } from '../api.js';
import { icons } from '../icons.js';
import { esc, toast, navigate, fmtBytes } from '../app.js';
import { pickInto } from './settings.js';

const PRESETS = {
  std: { lecture: 'Lectures', meeting: 'Meetings', memo: 'Voice Memos' },
  para: { lecture: '04 - Resources', meeting: '01 - Projects/Meetings', memo: '02 - Ideas' },
};

export function renderWelcome(el) {
  let step = 1, cfg = null, st = null, timer = null, dead = false, folders = { ...PRESETS.std }, preset = 'std', changed = false;
  const same = (a, b) => a.lecture === b.lecture && a.meeting === b.meeting && a.memo === b.memo;
  const $ = (s) => el.querySelector(s);

  const dots = () => `<div class="dots">${[1, 2, 3].map((n) => `<i class="${n === step ? 'on' : n < step ? 'done' : ''}"></i>`).join('')}</div>`;
  const frame = (title, sub, body, acts) => {
    el.innerHTML = `<div class="welcome"><div class="card wcard"><div class="mk">${icons.logo}</div>${dots()}
      <h2>${title}</h2><p class="sub">${sub}</p>${body}<div class="acts">${acts}</div></div></div>`;
  };

  function s1() {
    frame('ตั้งค่า Obsidian vault', 'สรุปที่ได้จะถูกเขียนเป็นโน้ตใน vault ของคุณ (ข้ามได้ ตั้งทีหลังในหน้าตั้งค่า)',
      `<div class="frow"><input id="vault" placeholder="เลือกโฟลเดอร์ vault" value="${esc(cfg.vault_path || '')}"><button class="btn" id="pick">เลือก…</button></div>
       <div class="lbl">รูปแบบโฟลเดอร์ปลายทาง</div>
       <div class="sw" id="pre"><button data-p="std" class="${preset === 'std' ? 'on' : ''}">มาตรฐาน</button><button data-p="para" class="${preset === 'para' ? 'on' : ''}">PARA</button><button data-p="custom" class="${preset === 'custom' ? 'on' : ''}">กำหนดเอง</button></div>
       <div class="fl" id="fl"></div>`,
      '<button class="btn" id="skip">ข้าม</button><button class="btn cta" id="next">ถัดไป</button>');
    const showF = () => { $('#fl').innerHTML = `เลคเชอร์ → <b>${esc(folders.lecture)}</b><br>ประชุม → <b>${esc(folders.meeting)}</b><br>Voice memo → <b>${esc(folders.memo)}</b>`; };
    showF();
    $('#pick').onclick = () => pickInto($('#vault'));
    $('#pre').querySelectorAll('button').forEach((b) => {
      b.onclick = () => {
        preset = b.dataset.p; changed = true;
        if (preset !== 'custom') folders = { ...PRESETS[preset] };
        $('#pre').querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === b)); showF();
      };
    });
    const go = async (skip) => {
      const v = skip ? '' : $('#vault').value.trim();
      const patch = {};
      if (v && v !== cfg.vault_path) patch.vault_path = v;
      if (v && changed) patch.folders = folders; // only when the user picked a preset
      try { if (Object.keys(patch).length) cfg = await api.put('/api/settings', patch); step = 2; s2(); }
      catch (e) { toast(e.detail, 'err'); }
    };
    $('#skip').onclick = () => go(true);
    $('#next').onclick = () => go(false);
  }

  function s2() {
    frame('ที่เก็บไฟล์เสียง', 'ไฟล์เสียงต้นฉบับจะเก็บที่นี่ (เสียงยาวๆ กินที่ — เลือกเป็น SSD ภายนอกได้)',
      `<div class="frow"><input id="audio" value="${esc(cfg.audio_dir)}"><button class="btn" id="pick">เลือก…</button></div>
       <div class="stat" id="stg">${st && st.storage ? `ว่าง ${fmtBytes(st.storage.free_bytes)}` : ''}</div>`,
      '<button class="btn" id="back">ย้อนกลับ</button><button class="btn cta" id="next">ถัดไป</button>');
    $('#pick').onclick = () => pickInto($('#audio'));
    $('#back').onclick = () => { step = 1; s1(); };
    $('#next').onclick = async () => {
      const dir = $('#audio').value.trim();
      try { if (dir && dir !== cfg.audio_dir) cfg = await api.put('/api/settings', { audio_dir: dir }); step = 3; s3(); }
      catch (e) { toast(e.detail, 'err'); }
    };
  }

  const row = (ok, busy, label, detail) => `<div class="chk"><span class="${busy ? 'spin' : ok ? 'ok' : 'ok off'}"></span><div><b>${label}</b><div class="d">${detail}</div></div></div>`;
  function paint3() {
    if (!st || !$('#chk')) return;
    const c = st.claude || {}, m = st.model || {};
    const cb = c.ok === null || c.state === 'checking';
    $('#chk').innerHTML = row(c.ok, cb, 'Claude Code', cb ? 'กำลังตรวจ…' : c.ok ? 'พร้อมใช้งาน' : esc(c.installed ? 'ล็อกอินไม่สำเร็จ — รัน claude ใน Terminal แล้วล็อกอิน' : 'ยังไม่ได้ติดตั้ง — ติดตั้ง Claude Code แล้วกด ตรวจอีกครั้ง'))
      + row(m.ready, m.downloading, 'โมเดลถอดเสียง', m.downloading ? 'กำลังดาวน์โหลด (ไฟล์ใหญ่ รอสักครู่)…' : m.ready ? 'พร้อมใช้งาน' : esc(m.error || 'ยังไม่ได้ดาวน์โหลด'));
    $('#dl').hidden = !!(m.ready || m.downloading);
    $('#recheck').hidden = !!c.ok;
    $('#warn').hidden = !!c.ok || cb;
  }
  async function poll() {
    try { st = await api.get('/api/status'); } catch (e) { /* retry */ }
    if (dead) return;
    paint3();
    timer = setTimeout(poll, 2000);
  }
  function s3() {
    frame('ตรวจความพร้อม', 'ถอดเสียงทำงานในเครื่อง ส่วนการสรุปใช้ Claude Code ของคุณ',
      `<div id="chk"><div class="chk"><span class="spin"></span> กำลังตรวจ…</div></div>
       <div class="warn" id="warn" hidden>ยังเชื่อม Claude ไม่ได้ — ถอดเสียงยังใช้ได้ แต่จะยังไม่มีสรุปจนกว่าจะเชื่อมสำเร็จ</div>
       <div class="acts" style="justify-content:flex-start"><button class="btn" id="recheck">ตรวจ Claude อีกครั้ง</button><button class="btn cta" id="dl" hidden>ดาวน์โหลดโมเดล</button></div>`,
      '<button class="btn" id="back">ย้อนกลับ</button><button class="btn cta" id="fin">เริ่มใช้งาน</button>');
    $('#back').onclick = () => { clearTimeout(timer); step = 2; s2(); };
    $('#recheck').onclick = async () => { try { st = { ...st, claude: await api.post('/api/claude/check') }; paint3(); } catch (e) { toast(e.detail, 'err'); } };
    $('#dl').onclick = async () => { try { await api.post('/api/model/download'); clearTimeout(timer); poll(); } catch (e) { toast(e.detail, 'err'); } };
    $('#fin').onclick = async () => {
      try { await api.put('/api/settings', { onboarded: true }); window.LS.refresh(); navigate('#/'); }
      catch (e) { toast(e.detail, 'err'); }
    };
    clearTimeout(timer); poll();
  }

  el.innerHTML = '<div class="loading">กำลังโหลด…</div>';
  Promise.all([api.get('/api/settings'), api.get('/api/status').catch(() => null)]).then(([c, s]) => {
    if (dead) return;
    cfg = c; st = s;
    const fl = c.folders || {};
    folders = { lecture: fl.lecture || folders.lecture, meeting: fl.meeting || folders.meeting, memo: fl.memo || folders.memo };
    preset = same(folders, PRESETS.std) ? 'std' : same(folders, PRESETS.para) ? 'para' : 'custom';
    s1();
  }).catch((e) => { el.innerHTML = `<div class="soon">${esc(e.detail)}</div>`; });
  return { update() {}, destroy() { dead = true; clearTimeout(timer); } };
}
