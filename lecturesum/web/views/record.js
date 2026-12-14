import { mountRecordCard } from '../rec-ui.js';

// Focused recording page (#/record) — works in a normal browser tab.
export function renderRecord(el) {
  el.innerHTML = '<div class="recpage"><h2>อัดเสียง</h2><div id="rc"></div><p class="hint">อัดต่อได้แม้เปลี่ยนไปหน้าอื่นในแท็บนี้ — ปิดแท็บระหว่างอัดจะมีคำเตือน</p></div>';
  const m = mountRecordCard(el.querySelector('#rc'), { focused: true });
  return { update() {}, destroy() { m.destroy(); } };
}
