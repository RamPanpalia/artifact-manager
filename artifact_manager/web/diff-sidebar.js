// Resizing and hiding the diff page's file tree.
// Independent of diff rerenders: neither one rebuilds the file cards.
(() => {
  const aside = document.getElementById('file-sidebar');
  const layout = aside.parentElement;
  const divider = document.getElementById('tree-resize');
  const toggle = document.getElementById('tree-toggle');
  const compact = matchMedia('(max-width:720px)');
  const MIN_WIDTH = 180;
  const INITIAL_WIDTH = 280;
  const KEY_STEP = 16;

  function read(key) {
    try { return localStorage.getItem('diff.tree.' + key); } catch { return null; }
  }
  function save(key, value) {
    try { localStorage.setItem('diff.tree.' + key, value); } catch {}
  }
  // Open or closed is remembered separately for narrow and wide windows.
  function layoutMode() {
    return compact.matches ? 'compact' : 'desktop';
  }

  let preferred = Number(read('width')) || INITIAL_WIDTH;
  let width;
  let dragging = null;

  function resize() {
    const max = Math.max(MIN_WIDTH, Math.min(600, layout.clientWidth - 380));
    width = Math.round(Math.max(MIN_WIDTH, Math.min(max, preferred)));
    layout.style.setProperty('--tree-width', width + 'px');
    divider.setAttribute('aria-valuemin', MIN_WIDTH);
    divider.setAttribute('aria-valuemax', max);
    divider.setAttribute('aria-valuenow', width);
    divider.setAttribute('aria-valuetext', width + ' pixels');
  }

  function setPreferredWidth(value) {
    preferred = value;
    resize();
    save('width', width);
  }

  function setTreeOpen(open) {
    aside.hidden = !open;
    layout.classList.toggle('tree-closed', !open);
    toggle.setAttribute('aria-expanded', String(open));
    toggle.title = open ? 'Hide file tree' : 'Show file tree';
    toggle.setAttribute('aria-label', toggle.title);
  }

  function restore() {
    const state = read(layoutMode());
    if (state === null) setTreeOpen(!compact.matches);
    else setTreeOpen(state === 'open');
    resize();
  }

  function widthForKey(key) {
    switch (key) {
      case 'ArrowLeft': return width - KEY_STEP;
      case 'ArrowRight': return width + KEY_STEP;
      case 'Home': return MIN_WIDTH;
      case 'End': return Number(divider.getAttribute('aria-valuemax'));
      default: return null;
    }
  }

  toggle.addEventListener('click', () => {
    setTreeOpen(aside.hidden);
    save(layoutMode(), aside.hidden ? 'closed' : 'open');
  });

  divider.addEventListener('pointerdown', e => {
    if (e.button !== 0) return;
    e.preventDefault();
    dragging = {id: e.pointerId, x: e.clientX, width};
    divider.focus({preventScroll: true});
    divider.setPointerCapture(e.pointerId);
    document.body.classList.add('resizing');
  });
  divider.addEventListener('pointermove', e => {
    if (dragging?.id !== e.pointerId) return;
    preferred = dragging.width + e.clientX - dragging.x;
    resize();
  });
  divider.addEventListener('lostpointercapture', () => {
    if (!dragging) return;
    dragging = null;
    preferred = width;
    save('width', width);
    document.body.classList.remove('resizing');
  });
  divider.addEventListener('keydown', e => {
    const next = widthForKey(e.key);
    if (next === null) return;
    e.preventDefault();
    setPreferredWidth(next);
  });
  divider.addEventListener('dblclick', () => setPreferredWidth(INITIAL_WIDTH));

  compact.addEventListener('change', restore);
  window.addEventListener('resize', resize);
  restore();
})();
