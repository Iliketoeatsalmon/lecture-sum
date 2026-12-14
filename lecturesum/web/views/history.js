import { api } from '../api.js';
import { typeInfo } from '../icons.js';
import { esc } from '../app.js';
import { jobRow } from './home.js';

export function renderHistory(el, state) {
  let jobs = state.jobs, ftype = 'all', fcourse = state.route.query.get('course') || 'all';
  el.innerHTML = '<div class="topbar"><h2>ประวัติทั้งหมด</h2></div><div class="chips" id="fc"></div><div class="card" id="list"></div>';
  const fc = el.querySelector('#fc'), list = el.querySelector('#list');

  function paint() {
    const courses = [...new Set([...jobs.map((j) => j.course).filter(Boolean), ...(fcourse !== 'all' ? [fcourse] : [])])].sort();
    const chip = (k, v, label, on) => `<button class="chip ${on ? 'on' : ''}" data-k="${k}" data-v="${esc(v)}">${label}</button>`;
    fc.innerHTML = chip('t', 'all', 'ทุกประเภท', ftype === 'all')
      + Object.entries(typeInfo).map(([k, v]) => chip('t', k, `${v.emoji} ${esc(v.label)}`, ftype === k)).join('')
      + (courses.length ? '<span class="vr"></span>' + chip('c', 'all', 'ทุกวิชา', fcourse === 'all') + courses.map((c) => chip('c', c, esc(c), fcourse === c)).join('') : '');
    fc.querySelectorAll('.chip').forEach((b) => { b.onclick = () => { if (b.dataset.k === 't') ftype = b.dataset.v; else fcourse = b.dataset.v; paint(); }; });
    const rows = jobs.filter((j) => (ftype === 'all' || j.type === ftype) && (fcourse === 'all' || j.course === fcourse));
    list.innerHTML = '';
    if (!rows.length) list.innerHTML = '<div class="empty">ไม่มีรายการ</div>';
    for (const j of rows) list.appendChild(jobRow(j));
  }
  const load = () => api.get('/api/jobs?limit=500').then((j) => { jobs = j; paint(); }).catch(() => {});
  paint(); load();
  return { update: load, destroy() {} };
}
