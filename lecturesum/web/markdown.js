// Markdown -> sanitized DOM, with H:MM:SS timestamps turned into seek buttons.
const BAD = 'script,style,iframe,object,embed,link,meta,base,form';
const TS_RE = /\[?(\d{1,2}):(\d{2}):(\d{2})\]?/g;
const SKIP = new Set(['CODE', 'PRE', 'BUTTON', 'A']);

function sanitize(root) {
  root.querySelectorAll(BAD).forEach((n) => n.remove());
  root.querySelectorAll('*').forEach((n) => {
    for (const a of [...n.attributes]) {
      const name = a.name.toLowerCase();
      if (name === 'style') { n.removeAttribute(a.name); continue; }
      if (name.startsWith('on')) { n.removeAttribute(a.name); continue; }
      if (name === 'href' || name === 'src' || name === 'xlink:href' || name === 'action' || name === 'formaction') {
        const v = a.value.replace(/[\u0000- ]/g, '').toLowerCase();
        if (v.startsWith('javascript:') || v.startsWith('data:') || v.startsWith('vbscript:')) n.removeAttribute(a.name);
      }
    }
    if (n.tagName === 'IMG') {
      const v = (n.getAttribute('src') || '').trim().toLowerCase();
      if (/^[a-z][a-z0-9+.-]*:/.test(v) ? !v.startsWith('https:') : v.startsWith('//')) n.removeAttribute('src');
    }
    if (n.tagName === 'DETAILS' || n.tagName === 'SUMMARY') {
      for (const a of [...n.attributes]) if (a.name.toLowerCase() !== 'open') n.removeAttribute(a.name);
    }
    if (n.tagName === 'A') { n.setAttribute('rel', 'noopener noreferrer'); n.setAttribute('target', '_blank'); }
  });
}

export const fmtTime = (s) => {
  s = Math.max(0, Math.floor(s || 0));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
  return `${h}:${String(m).padStart(2, '0')}:${String(x).padStart(2, '0')}`;
};

function linkTimestamps(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(n) {
      for (let p = n.parentNode; p && p !== root; p = p.parentNode) if (SKIP.has(p.nodeName)) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const n of nodes) {
    const text = n.nodeValue;
    TS_RE.lastIndex = 0;
    if (!TS_RE.test(text)) continue;
    TS_RE.lastIndex = 0;
    const frag = document.createDocumentFragment();
    let last = 0, m;
    while ((m = TS_RE.exec(text))) {
      if (m.index > last) frag.appendChild(document.createTextNode(text.slice(last, m.index)));
      const secs = (+m[1]) * 3600 + (+m[2]) * 60 + (+m[3]);
      const b = document.createElement('button');
      b.className = 'ts';
      b.dataset.t = String(secs);
      b.textContent = '▶ ' + fmtTime(secs);
      frag.appendChild(b);
      last = m.index + m[0].length;
    }
    if (last < text.length) frag.appendChild(document.createTextNode(text.slice(last)));
    n.parentNode.replaceChild(frag, n);
  }
}

// Raw HTML in the markdown source is shown as text, never parsed (in addition to sanitize()).
// allowDetails: bare <details>/<summary> tags (no attributes except `open`) pass through.
function escapingRenderer(allowDetails = false) {
  const r = new window.marked.Renderer();
  const escHtml = (t) => String(t).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const OK = /<(\/?)(details|summary)(\s+open)?\s*>/gi;
  r.html = (arg) => {
    const t = typeof arg === 'string' ? arg : (arg && (arg.text || arg.raw)) || '';
    if (!allowDetails) return escHtml(t);
    let out = '', last = 0, m;
    OK.lastIndex = 0;
    while ((m = OK.exec(t))) {
      out += escHtml(t.slice(last, m.index)) + `<${m[1]}${m[2].toLowerCase()}${m[3] ? ' open' : ''}>`;
      last = m.index + m[0].length;
    }
    return out + escHtml(t.slice(last));
  };
  return r;
}

export function renderSummary(md, onSeek) {
  const box = document.createElement('div');
  box.className = 'md';
  if (!window.marked) { box.style.whiteSpace = 'pre-wrap'; box.textContent = md || ''; return box; }
  const html = window.marked.parse(md || '', { mangle: false, headerIds: false, renderer: escapingRenderer() });
  const tpl = document.createElement('template');
  tpl.innerHTML = html;
  sanitize(tpl.content);
  linkTimestamps(tpl.content);
  box.appendChild(tpl.content);
  box.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('button.ts');
    if (b) onSeek(Number(b.dataset.t));
  });
  return box;
}

// Study pack: like renderSummary, but [p.N] / [p.N–M] become page-jump buttons.
const PG_RE = /\[p\.\s*(\d{1,4})(?:\s*[–-]\s*(\d{1,4}))?\s*\]/gi;

function linkPages(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(n) {
      for (let p = n.parentNode; p && p !== root; p = p.parentNode) if (SKIP.has(p.nodeName)) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    },
  });
  const nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const n of nodes) {
    const text = n.nodeValue;
    PG_RE.lastIndex = 0;
    if (!PG_RE.test(text)) continue;
    PG_RE.lastIndex = 0;
    const frag = document.createDocumentFragment();
    let last = 0, m;
    while ((m = PG_RE.exec(text))) {
      if (m.index > last) frag.appendChild(document.createTextNode(text.slice(last, m.index)));
      const b = document.createElement('button');
      b.className = 'pg';
      b.dataset.p = String(+m[1]);
      b.textContent = m[2] ? `p.${+m[1]}–${+m[2]}` : `p.${+m[1]}`;
      frag.appendChild(b);
      last = m.index + m[0].length;
    }
    if (last < text.length) frag.appendChild(document.createTextNode(text.slice(last)));
    n.parentNode.replaceChild(frag, n);
  }
}

export function renderPack(md, onPage) {
  const box = document.createElement('div');
  box.className = 'md pack';
  if (!window.marked) { box.style.whiteSpace = 'pre-wrap'; box.textContent = md || ''; return box; }
  const html = window.marked.parse(md || '', { mangle: false, headerIds: false, renderer: escapingRenderer(true) });
  const tpl = document.createElement('template');
  tpl.innerHTML = html;
  sanitize(tpl.content);
  linkPages(tpl.content);
  box.appendChild(tpl.content);
  box.addEventListener('click', (e) => {
    const b = e.target.closest && e.target.closest('button.pg');
    if (b) onPage(Number(b.dataset.p));
  });
  return box;
}
