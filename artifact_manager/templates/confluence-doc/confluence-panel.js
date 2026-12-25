// Confluence-only enhancements: emoji reactions on comments and replies.
// Keep the shared original viewer untouched.
(() => {
  const panel = document.querySelector('#c-panel');
  if (!panel) return;
  const list = panel.querySelector('#c-list');
  const doc = document.body.dataset.doc;
  const choices = ['👍','❤️','🎉','👀'];
  let threads = [];
  let reactions = {};
  // Bumped by every save and read, so a read that started earlier can't overwrite newer counts.
  let seq = 0;
  // Reactions being saved, as comment id + emoji.
  const busy = new Set();

  // The choices show only on the message under the pointer, or reached with the keyboard; reactions
  // already given always show. Hidden ones keep their place, so nothing moves when they appear.
  const style = document.createElement('style');
  style.textContent = `@media (hover: hover) {
    .reaction-bar button:not(.given) { opacity: 0; transition: opacity .1s; }
    :is(.c-card, .c-reply):hover:not(:has(.c-reply:hover)) > .c-actions .reaction-bar button,
    .c-actions:has(:focus-visible) .reaction-bar button { opacity: 1; }
  }`;
  document.head.append(style);

  function author() {
    const name = (localStorage.getItem('cf-author') || '').trim();
    return name || 'You';
  }

  function showSaveError(bar) {
    panel.querySelector('.reaction-error')?.remove();
    const message = document.createElement('span');
    message.className = 'reaction-error';
    message.setAttribute('role', 'alert');
    message.textContent = 'Could not save reaction.';
    bar.after(message);
  }

  async function react(button, bar, id, emoji) {
    const key = id + emoji;
    if (busy.has(key)) return;
    busy.add(key);
    button.disabled = true;
    ++seq;
    try {
      const r = await fetch('/api/reactions', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({doc, id, emoji, author: author()}),
      });
      if (!r.ok) throw Error();
      reactions = await r.json();
    } catch {
      showSaveError(bar);
    } finally {
      busy.delete(key);
      paint();
      if (!busy.size) refresh();
    }
  }

  function createReactionBar(actions, id) {
    const bar = document.createElement('span');
    bar.className = 'reaction-bar';
    bar.setAttribute('role', 'group');
    bar.setAttribute('aria-label', 'Reactions');
    actions.append(bar);
    for (const emoji of choices) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'btn btn-link';
      button.setAttribute('aria-label', 'React ' + emoji);
      button.onclick = e => {
        e.stopPropagation();
        react(button, bar, id, emoji);
      };
      bar.append(button);
    }
    return bar;
  }

  // Adds the reaction bar to a comment or reply, once, and shows its current counts.
  function controls(node, id) {
    const actions = node.querySelector(':scope > .c-actions');
    if (!actions) return;
    const bar = actions.querySelector('.reaction-bar') || createReactionBar(actions, id);
    choices.forEach((emoji, i) => {
      const names = reactions[id]?.[emoji] || [];
      const button = bar.children[i];
      button.textContent = emoji + (names.length ? ' ' + names.length : '');
      button.classList.toggle('given', names.length > 0);
      button.title = names.length ? names.join(', ') : 'React ' + emoji;
      button.disabled = busy.has(id + emoji);
      button.setAttribute('aria-pressed', String(names.includes(author())));
    });
  }

  // Reply ids in the order the original renders them: depth first, including flattened deep replies.
  function replyOrder(thread) {
    const children = new Map();
    for (const reply of thread.replies) {
      const parent = reply.parent_id || '';
      if (!children.has(parent)) children.set(parent, []);
      children.get(parent).push(reply);
    }
    const ordered = [];
    function visit(parent) {
      for (const reply of children.get(parent) || []) {
        ordered.push(reply.id);
        visit(reply.id);
      }
    }
    visit('');
    return ordered;
  }

  function paint() {
    for (const card of list.querySelectorAll('.c-card')) {
      const thread = threads.find(t => t.id === card.dataset.cid);
      if (!thread) continue;
      controls(card, thread.id);
      const replyIds = replyOrder(thread);
      card.querySelectorAll('.c-reply').forEach((node, i) => controls(node, replyIds[i]));
    }
  }

  async function refresh() {
    if (busy.size || !threads.length || document.hidden) return;
    const current = ++seq;
    try {
      const r = await fetch('/api/reactions?doc=' + encodeURIComponent(doc), {cache: 'no-store'});
      if (!r.ok) return;
      const data = await r.json();
      if (seq === current) {
        reactions = data;
        paint();
      }
    } catch {
      // Keep the last known counts during a failed read.
    }
  }

  document.addEventListener('cf-comments', e => {
    threads = e.detail;
    paint();
    refresh();
  });
  new MutationObserver(paint).observe(list, {childList: true});
  setInterval(refresh, 5000);
})();
