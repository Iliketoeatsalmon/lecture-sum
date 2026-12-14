// Shared course helpers: preset colors, color swatches, "new course" sheet.
import { api } from './api.js';
import { toast, navigate } from './app.js';

export const COLORS = ['#8b5cf6', '#3b82f6', '#06b6d4', '#10b981', '#f59e0b', '#ef4444', '#ec4899', '#64748b'];
export const HEX = /^#[0-9a-f]{6}$/i;

export const swatchesHtml = (cur) => COLORS.map((c) => `<button type="button" class="sw1 ${c === cur ? 'on' : ''}" data-c="${c}" style="background:${c}" aria-label="${c}"></button>`).join('');

// Wire swatch clicks inside `root`; onPick(color) is called, caller repaints.
export function bindSwatches(root, onPick) {
  root.querySelectorAll('.sw1').forEach((b) => { b.onclick = () => onPick(b.dataset.c); });
}

// Small sheet: name + color -> POST /api/courses -> navigate to the new course.
export function newCourseSheet() {
  let color = COLORS[0];
  const sc = document.createElement('div');
  sc.className = 'scrim';
  sc.innerHTML = `<form class="sheet"><h3>วิชาใหม่</h3>
    <label>ชื่อวิชา<input name="name" required maxlength="80" autocomplete="off"></label>
    <div class="swatches" id="nc-sw"></div>
    <div class="err" hidden></div>
    <div class="acts"><button type="button" class="btn" data-x>ยกเลิก</button><button class="btn cta">สร้าง</button></div></form>`;
  document.body.appendChild(sc);
  const f = sc.querySelector('form'), sw = sc.querySelector('#nc-sw'), err = sc.querySelector('.err');
  const paint = () => { sw.innerHTML = swatchesHtml(color); bindSwatches(sw, (c) => { color = c; paint(); }); };
  paint();
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  const close = () => { document.removeEventListener('keydown', onKey); sc.remove(); };
  document.addEventListener('keydown', onKey);
  sc.onclick = (e) => { if (e.target === sc) close(); };
  sc.querySelector('[data-x]').onclick = close;
  f.name.focus();
  f.onsubmit = async (e) => {
    e.preventDefault();
    const name = f.name.value.trim();
    if (!name) return;
    f.querySelector('.cta').disabled = true;
    try {
      const c = await api.post('/api/courses', { name, color });
      close(); toast('สร้างวิชาแล้ว', 'good');
      window.LS.refresh();
      navigate(`#/course/${encodeURIComponent(c.id)}`);
    } catch (er) {
      f.querySelector('.cta').disabled = false;
      err.hidden = false; err.textContent = er.detail || 'สร้างวิชาไม่สำเร็จ';
    }
  };
}
