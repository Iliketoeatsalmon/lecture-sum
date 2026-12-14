import { api } from '../api.js';
import { esc, toast } from '../app.js';

const rel = (iso) => {
  const t = Date.parse(iso);
  if (!t) return '–';
  const s = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (s < 60) return 'เมื่อสักครู่';
  if (s < 3600) return `${Math.floor(s / 60)} นาทีที่แล้ว`;
  if (s < 86400) return `${Math.floor(s / 3600)} ชั่วโมงที่แล้ว`;
  return `${Math.floor(s / 86400)} วันที่แล้ว`;
};
const mmss = (sec) => `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`;

// Settings card "อุปกรณ์ (iPad)". Returns { destroy }.
export function mountDevices(card) {
  let dead = false, timer = null, tick = null, expires = 0, status = null;
  const $ = (s) => card.querySelector(s);
  card.innerHTML = `<h3>📱 อุปกรณ์ (iPad)</h3>
    <label class="toggle"><input type="checkbox" id="sy-on"> เปิดให้ iPad เชื่อมต่อ</label>
    <div class="stat" id="sy-st"></div>
    <div class="hint">ครั้งแรก macOS อาจถามให้อนุญาตการเชื่อมต่อเข้ามา — กด Allow</div>
    <div class="acts"><button class="btn cta" id="sy-pair" hidden>จับคู่ iPad ใหม่</button></div>
    <div id="sy-qr" hidden><div class="qr" id="sy-svg"></div><div class="qrcode mono" id="sy-code"></div>
      <div class="hint">หมดอายุใน <b id="sy-left"></b> <button class="btn sm" id="sy-new">สร้างใหม่</button></div></div>
    <div id="sy-dev"></div>`;

  function paintStatus() {
    const s = status;
    $('#sy-on').checked = !!s.enabled;
    $('#sy-pair').hidden = !s.running;
    const lines = [];
    if (s.running) {
      lines.push(`<span class="ok"></span> กำลังรอที่พอร์ต ${esc(s.port)}`);
      const by = (k) => s.hosts.filter((h) => h.kind === k).map((h) => esc(h.host)).join(', ');
      if (by('lan')) lines.push(`LAN: ${by('lan')}`);
      const ts = [by('tailscale-dns'), by('tailscale-ip')].filter(Boolean).join(', ');
      if (ts) lines.push(`Tailscale: ${ts}`);
      if (s.fp) lines.push(`รหัสเครื่อง: <span class="mono">${esc(s.fp.slice(0, 8))}</span>`);
    } else {
      lines.push('<span class="ok off"></span> ปิดอยู่');
    }
    if (s.error) lines.push(`<div class="bad">${esc(s.error)}</div>`);
    $('#sy-st').innerHTML = lines.map((l) => (l.startsWith('<div') ? l : `<div>${l}</div>`)).join('');
    if (!s.running) $('#sy-qr').hidden = true;
  }
  async function loadStatus() {
    try { status = await api.get('/api/sync/status'); } catch (e) { return; }
    if (!dead) paintStatus();
  }
  async function loadDevices() {
    let list = [];
    try { list = await api.get('/api/sync/devices'); } catch (e) { return; }
    if (dead) return;
    const box = $('#sy-dev');
    box.innerHTML = list.length
      ? list.map((d) => `<div class="crs"><span class="nm">${esc(d.name)}</span><small>ใช้ล่าสุด ${esc(rel(d.last_seen))}</small><button class="btn sm" data-id="${esc(d.id)}">เพิกถอน</button></div>`).join('')
      : '<div class="hint">ยังไม่มี iPad ที่จับคู่</div>';
    box.querySelectorAll('button[data-id]').forEach((b) => {
      b.onclick = async () => {
        if (!window.confirm('เพิกถอนอุปกรณ์นี้? iPad เครื่องนี้จะเชื่อมต่อไม่ได้อีกจนกว่าจะจับคู่ใหม่')) return;
        try { await api.del(`/api/sync/devices/${encodeURIComponent(b.dataset.id)}`); toast('เพิกถอนแล้ว', 'good'); loadDevices(); }
        catch (e) { toast(e.detail, 'err'); }
      };
    });
  }
  function cycle() {
    if (dead) return;
    loadStatus(); loadDevices();
    timer = setTimeout(cycle, 5000);
  }
  function countdown() {
    const left = Math.max(0, Math.round(expires - Date.now() / 1000));
    $('#sy-left').textContent = left ? mmss(left) : 'หมดอายุแล้ว';
    if (!left) clearInterval(tick);
  }
  async function pair() {
    let r;
    try { r = await api.post('/api/sync/pair-code'); } catch (e) { toast(e.detail, 'err'); return; }
    if (dead) return;
    // Only ever insert the SVG our own API returned; parse it, never innerHTML it.
    if (typeof r.qr_svg !== 'string' || !r.qr_svg.startsWith('<svg')) { toast('สร้าง QR ไม่สำเร็จ', 'err'); return; }
    const doc = new DOMParser().parseFromString(r.qr_svg, 'image/svg+xml');
    const svg = doc.documentElement;
    if (!svg || svg.nodeName !== 'svg') { toast('สร้าง QR ไม่สำเร็จ', 'err'); return; }
    svg.querySelectorAll('script,foreignObject').forEach((n) => n.remove());
    $('#sy-svg').replaceChildren(document.importNode(svg, true));
    $('#sy-code').textContent = r.code;
    $('#sy-qr').hidden = false;
    expires = r.expires_at;
    clearInterval(tick); countdown(); tick = setInterval(countdown, 1000);
  }

  $('#sy-on').onchange = async (e) => {
    try { status = await api.put('/api/sync/enabled', { enabled: e.target.checked }); paintStatus(); }
    catch (er) { toast(er.detail, 'err'); loadStatus(); }
  };
  $('#sy-pair').onclick = pair;
  $('#sy-new').onclick = pair;
  cycle();
  return { destroy() { dead = true; clearTimeout(timer); clearInterval(tick); } };
}
