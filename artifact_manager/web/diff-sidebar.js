// Independent of diff rerenders: resizing and hiding the tree never rebuild file cards.
(() => {
  const aside = document.getElementById('file-sidebar');
  const layout = aside.parentElement, divider = document.getElementById('tree-resize');
  const toggle = document.getElementById('tree-toggle');
  const compact = matchMedia('(max-width:720px)');
  const read = k => { try { return localStorage.getItem('diff.tree.'+k); } catch { return null; } };
  const save = (k,v) => { try { localStorage.setItem('diff.tree.'+k,v); } catch {} };
  const min = 180, initial = 280;
  let preferred = Number(read('width')) || initial, width, dragging = null;
  function resize() {
    const max = Math.max(min, Math.min(600, layout.clientWidth - 380));
    width = Math.round(Math.max(min,Math.min(max,preferred)));
    layout.style.setProperty('--tree-width',width+'px');
    divider.setAttribute('aria-valuemin',min); divider.setAttribute('aria-valuemax',max);
    divider.setAttribute('aria-valuenow',width); divider.setAttribute('aria-valuetext',width+' pixels');
  }
  function visibility(open) {
    aside.hidden = !open; layout.classList.toggle('tree-closed',!open);
    toggle.setAttribute('aria-expanded',String(open)); toggle.title = open?'Hide file tree':'Show file tree';
    toggle.setAttribute('aria-label',toggle.title);
  }
  function restore() { const state = read(compact.matches?'compact':'desktop'); visibility(state===null ? !compact.matches : state==='open'); resize(); }
  toggle.addEventListener('click',()=>{visibility(aside.hidden); save(compact.matches?'compact':'desktop',aside.hidden?'closed':'open');});
  divider.addEventListener('pointerdown',e=>{
    if(e.button!==0)return;
    e.preventDefault(); dragging={id:e.pointerId,x:e.clientX,width};
    divider.focus({preventScroll:true}); divider.setPointerCapture(e.pointerId); document.body.classList.add('resizing');
  });
  divider.addEventListener('pointermove',e=>{if(dragging?.id===e.pointerId){preferred=dragging.width+e.clientX-dragging.x;resize();}});
  divider.addEventListener('lostpointercapture',()=>{if(dragging){dragging=null;preferred=width;save('width',width);document.body.classList.remove('resizing');}});
  divider.addEventListener('keydown',e=>{
    const values={ArrowLeft:width-16,ArrowRight:width+16,Home:min,End:Number(divider.getAttribute('aria-valuemax'))};
    if(!(e.key in values))return; e.preventDefault(); preferred=values[e.key]; resize(); save('width',width);
  });
  divider.addEventListener('dblclick',()=>{preferred=initial;resize();save('width',width);});
  compact.addEventListener('change',restore); window.addEventListener('resize',resize); restore();
})();
