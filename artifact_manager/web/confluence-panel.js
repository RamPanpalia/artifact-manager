// Confluence-only enhancements. Keep the shared original viewer untouched.
(() => {
  const panel = document.querySelector('#c-panel');
  if (!panel) return;
  const list = panel.querySelector('#c-list');
  const doc = document.body.dataset.doc;
  function followEditor(event) {
    const area = event.target;
    if (!area.matches('textarea')) return;
    // Wait until the original auto-grow handler has measured the new height.
    requestAnimationFrame(() => {
      if (document.activeElement !== area) return;
      const rect = area.getBoundingClientRect();
      const top = panel.querySelector('.c-head').getBoundingClientRect().bottom;
      const bottom = area.closest('.c-compose') ? panel.getBoundingClientRect().bottom : panel.querySelector('.c-compose').getBoundingClientRect().top;
      if (rect.bottom > bottom) panel.scrollTop += rect.bottom - bottom + 4;
      else if (rect.top < top) panel.scrollTop -= top - rect.top + 4;
      if (area.selectionStart === area.value.length) area.scrollTop = area.scrollHeight;
    });
  }
  panel.addEventListener('focusin', followEditor);
  panel.addEventListener('input', followEditor);

  const choices = ['👍','❤️','🎉','👀'];
  const author = () => (localStorage.getItem('cf-author') || 'You').trim() || 'You';
  let threads = [], reactions = {}, seq = 0;
  const busy = new Set();
  function controls(node, id) {
    const actions = node.querySelector(':scope > .c-actions');
    if (!actions) return;
    let bar = actions.querySelector('.reaction-bar');
    if (!bar) {
      bar = document.createElement('span');
      bar.className = 'reaction-bar';
      bar.setAttribute('role','group'); bar.setAttribute('aria-label','Reactions');
      actions.append(bar);
      choices.forEach(emoji => {
        const button = document.createElement('button');
        button.type = 'button'; button.className = 'btn btn-link';
        button.setAttribute('aria-label','React ' + emoji);
        button.onclick = async e => {
          e.stopPropagation();
          if (busy.has(id + emoji)) return;
          busy.add(id + emoji); button.disabled = true; ++seq;
          try {
            const r = await fetch('/api/reactions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({doc,id,emoji,author:author()})});
            if (!r.ok) throw Error();
            reactions = await r.json();
          } catch { panel.querySelector('.reaction-error')?.remove(); const msg=document.createElement('span'); msg.className='reaction-error'; msg.setAttribute('role','alert'); msg.textContent='Could not save reaction.'; bar.after(msg); }
          finally { busy.delete(id + emoji); paint(); if (!busy.size) refresh(); }
        };
        bar.append(button);
      });
    }
    choices.forEach((emoji,i) => {
      const names = reactions[id]?.[emoji] || [], button = bar.children[i];
      button.textContent = emoji + (names.length ? ' ' + names.length : '');
      button.title = names.length ? names.join(', ') : 'React ' + emoji;
      button.disabled = busy.has(id + emoji);
      button.setAttribute('aria-pressed', String(names.includes(author())));
    });
  }
  function paint() {
    for (const card of list.querySelectorAll('.c-card')) {
      const thread = threads.find(t => t.id === card.dataset.cid);
      if (!thread) continue;
      controls(card, thread.id);
      // The original renders replies in depth-first order, including flattened deep replies.
      const children = new Map(), ordered = [];
      for (const r of thread.replies) { const k=r.parent_id || ''; if (!children.has(k)) children.set(k,[]); children.get(k).push(r); }
      function visit(k) { for (const r of children.get(k) || []) { ordered.push(r.id); visit(r.id); } }
      visit('');
      card.querySelectorAll('.c-reply').forEach((node,i) => controls(node, ordered[i]));
    }
  }
  async function refresh() {
    if (busy.size || !threads.length || document.hidden) return;
    const current = ++seq;
    try { const r = await fetch('/api/reactions?doc=' + encodeURIComponent(doc),{cache:'no-store'}); if (!r.ok) return;
      const data = await r.json(); if (seq === current) { reactions = data; paint(); }
    } catch { /* Keep the last known counts during a failed read. */ }
  }
  document.addEventListener('cf-comments', e => { threads = e.detail; paint(); refresh(); });
  new MutationObserver(paint).observe(list,{childList:true});
  setInterval(refresh,5000);
})();
