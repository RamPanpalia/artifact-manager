// Keep the focused comment editor visible after the original viewer grows it.
(() => {
  const panel = document.querySelector('#c-panel');
  const header = panel?.querySelector('.c-head');
  const composer = panel?.querySelector('.c-compose');
  if (!header || !composer) return;

  function followEditor(event) {
    const area = event.target;
    if (!area.matches('textarea')) return;
    requestAnimationFrame(() => {
      if (document.activeElement !== area) return;
      const rect = area.getBoundingClientRect();
      // The header sticks to the panel's top and the composer to its bottom: other editors must stay between them.
      const visibleTop = header.getBoundingClientRect().bottom;
      const visibleBottom = composer.contains(area)
        ? panel.getBoundingClientRect().bottom
        : composer.getBoundingClientRect().top;
      if (rect.bottom > visibleBottom) panel.scrollTop += rect.bottom - visibleBottom + 4;
      else if (rect.top < visibleTop) panel.scrollTop -= visibleTop - rect.top + 4;
      if (area.selectionStart === area.value.length) area.scrollTop = area.scrollHeight;
    });
  }

  panel.addEventListener('focusin', followEditor);
  panel.addEventListener('input', followEditor);
})();
