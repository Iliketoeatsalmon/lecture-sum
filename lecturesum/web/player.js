import { fmtTime } from './markdown.js';

const SPEEDS = [1, 1.25, 1.5, 2];
const PLAY = '<svg viewBox="0 0 24 24"><path d="M7 4v16l13-8z"/></svg>';
const PAUSE = '<svg viewBox="0 0 24 24"><path d="M6 4h4v16H6zM14 4h4v16h-4z"/></svg>';
const typing = () => {
  const a = document.activeElement;
  return a && (/^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) || a.isContentEditable);
};
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();

export function createPlayer(el, { src, peaks = [], duration = 0, pins = [], onTime = () => {} }) {
  el.classList.add('player');
  el.innerHTML = `<button class="play" aria-label="เล่น/หยุด">${PLAY}</button>
    <div class="pw"><canvas></canvas><div class="pins"></div></div>
    <span class="ptime">0:00:00 / ${fmtTime(duration)}</span><button class="speed" title="ความเร็ว">1×</button>`;
  const audio = new Audio();
  audio.preload = 'metadata';
  audio.src = src;
  const btn = el.querySelector('.play'), pw = el.querySelector('.pw'), cv = el.querySelector('canvas');
  const time = el.querySelector('.ptime'), spd = el.querySelector('.speed'), pinBox = el.querySelector('.pins');
  const ctx = cv.getContext('2d');
  const dur = () => (isFinite(audio.duration) && audio.duration > 0 ? audio.duration : duration) || 1;
  let w = 0, h = 0, raf = 0, dragging = false;

  let rate = 1;
  try { rate = parseFloat(localStorage.getItem('ls-speed')) || 1; } catch (e) { /* ignore */ }
  if (!SPEEDS.includes(rate)) rate = 1;
  const setRate = (r) => { rate = r; audio.playbackRate = r; spd.textContent = r + '×'; };
  setRate(rate);

  function draw() {
    raf = 0;
    if (!w) return;
    const dpr = window.devicePixelRatio || 1;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.globalAlpha = 0.25; ctx.fillStyle = css('--ink2') || '#888'; ctx.fillRect(0, h / 2 - 0.5, w, 1);
    const n = peaks.length || 1, bw = 3, gap = 2, bars = Math.max(1, Math.floor(w / (bw + gap)));
    const frac = Math.min(1, audio.currentTime / dur());
    const g = ctx.createLinearGradient(0, 0, w, 0);
    g.addColorStop(0, css('--acc1') || '#8b5cf6'); g.addColorStop(1, css('--acc2') || '#3b82f6');
    const muted = css('--ink2') || '#888';
    for (let i = 0; i < bars; i++) {
      const a = Math.floor((i / bars) * n), b = Math.max(a + 1, Math.floor(((i + 1) / bars) * n));
      let p = 0;
      for (let k = a; k < b && k < n; k++) p = Math.max(p, peaks[k] || 0);
      const bh = Math.max(2, p * (h - 4));
      const x = i * (bw + gap);
      const played = (x + bw / 2) / w <= frac;
      ctx.globalAlpha = played ? 1 : 0.65;
      ctx.fillStyle = played ? g : muted;
      ctx.beginPath();
      ctx.roundRect ? ctx.roundRect(x, (h - bh) / 2, bw, bh, 1.5) : ctx.rect(x, (h - bh) / 2, bw, bh);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }
  const redraw = () => { if (!raf) raf = requestAnimationFrame(draw); };
  function resize() {
    const r = pw.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
    w = Math.floor(r.width); h = Math.floor(r.height);
    cv.width = w * dpr; cv.height = h * dpr;
    cv.style.width = w + 'px'; cv.style.height = h + 'px';
    redraw();
  }
  const ro = new ResizeObserver(resize);
  ro.observe(pw);

  pinBox.innerHTML = '';
  for (const p of pins) {
    const m = document.createElement('i');
    m.className = 'mk';
    m.style.left = Math.min(100, (p.t / (duration || dur())) * 100) + '%';
    m.title = `${fmtTime(p.t)}${p.label ? ' · ' + p.label : ''}`;
    m.addEventListener('click', (e) => { e.stopPropagation(); seek(p.t); });
    pinBox.appendChild(m);
  }

  function seek(t) {
    audio.currentTime = Math.max(0, Math.min(dur(), t));
    onTime(audio.currentTime); updateTime(); redraw();
  }
  const play = () => audio.play().catch(() => {});
  const pause = () => audio.pause();
  const toggle = () => (audio.paused ? play() : pause());
  function updateTime() { time.textContent = `${fmtTime(audio.currentTime)} / ${fmtTime(dur())}`; }
  const fromEvent = (e) => { const r = pw.getBoundingClientRect(); return ((e.clientX - r.left) / r.width) * dur(); };

  const onDown = (e) => { dragging = true; pw.setPointerCapture && pw.setPointerCapture(e.pointerId); seek(fromEvent(e)); };
  const onMove = (e) => { if (dragging) seek(fromEvent(e)); };
  const onUp = () => { dragging = false; };
  pw.addEventListener('pointerdown', onDown);
  pw.addEventListener('pointermove', onMove);
  pw.addEventListener('pointerup', onUp);
  pw.addEventListener('pointercancel', onUp);
  btn.addEventListener('click', toggle);
  spd.addEventListener('click', () => {
    const r = SPEEDS[(SPEEDS.indexOf(rate) + 1) % SPEEDS.length];
    setRate(r);
    try { localStorage.setItem('ls-speed', String(r)); } catch (e) { /* ignore */ }
  });
  const onTU = () => { onTime(audio.currentTime); updateTime(); redraw(); };
  const onState = () => { btn.innerHTML = audio.paused ? PLAY : PAUSE; };
  audio.addEventListener('timeupdate', onTU);
  audio.addEventListener('play', onState);
  audio.addEventListener('pause', onState);
  audio.addEventListener('loadedmetadata', onTU);
  audio.addEventListener('error', () => { time.textContent = 'เล่นไฟล์เสียงไม่ได้'; });
  const onKey = (e) => {
    const t = e.target;
    if (typing() || document.querySelector('.scrim') || (t && (/^(BUTTON|INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable)) || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.code === 'Space') { e.preventDefault(); toggle(); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); seek(audio.currentTime - 5); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); seek(audio.currentTime + 5); }
  };
  document.addEventListener('keydown', onKey);

  return {
    seek, play, pause,
    destroy() {
      document.removeEventListener('keydown', onKey);
      ro.disconnect();
      if (raf) cancelAnimationFrame(raf);
      audio.pause(); audio.removeAttribute('src'); audio.load();
    },
  };
}
