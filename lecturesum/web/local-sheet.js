// "Storage not ready — use the local disk this time?" sheet. Resolves true if the user accepts.
import { esc } from './app.js';

export function askUseLocal(storage) {
  return new Promise((resolve) => {
    const sc = document.createElement('div');
    sc.className = 'scrim';
    const vol = (storage && storage.volume_name) || 'ที่เก็บเสียง';
    sc.innerHTML = `<div class="sheet"><h3>ที่เก็บเสียงไม่พร้อม (${esc(vol)})</h3>
      <div style="font-size:13px;color:var(--ink2)">ใช้ดิสก์ในเครื่องครั้งนี้?</div>
      <div class="acts"><button class="btn" data-x>ยกเลิก</button><button class="btn cta" data-ok>ใช้ดิสก์ในเครื่องครั้งนี้</button></div></div>`;
    document.body.appendChild(sc);
    const done = (v) => { sc.remove(); resolve(v); };
    sc.querySelector('[data-x]').onclick = () => done(false);
    sc.querySelector('[data-ok]').onclick = () => done(true);
    sc.onclick = (e) => { if (e.target === sc) done(false); };
  });
}
