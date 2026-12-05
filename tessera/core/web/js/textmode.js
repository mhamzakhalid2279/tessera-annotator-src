/* Text mode.

   Spans are stored as character offsets into the raw document, not as DOM
   ranges, so a re-render or a font change can never move a label. The page is
   rebuilt from (text + spans) every time, which keeps overlapping and nested
   spans honest instead of trying to patch the DOM in place. */

const TextMode = (() => {
  const S = State.S;
  let page, view;

  function init() {
    view = document.getElementById('text-view');
    page = document.getElementById('text-page');

    page.addEventListener('mouseup', onSelect);
    page.addEventListener('click', onClick);
  }

  const active = () => S.item && S.item.kind === 'text';

  function show(on) {
    view.hidden = !on;
    document.getElementById('canvas').style.visibility = on ? 'hidden' : '';
    if (on) render();
  }

  function spans() {
    return S.record.shapes
      .filter(s => s.type === 'span')
      .sort((a, b) => (a.props.start - b.props.start) || (b.props.end - a.props.end));
  }

  function render() {
    if (!active()) return;
    const text = S.text || '';
    const list = spans();
    const frag = document.createDocumentFragment();
    let cursor = 0;

    for (const span of list) {
      const start = Math.max(cursor, span.props.start | 0);
      const end = Math.min(text.length, span.props.end | 0);
      if (end <= start) continue;
      if (start > cursor) frag.appendChild(document.createTextNode(text.slice(cursor, start)));
      const mark = document.createElement('mark');
      mark.textContent = text.slice(start, end);
      mark.dataset.id = span.id;
      mark.style.setProperty('--hl', State.colorFor(span.label));
      mark.title = span.label || 'unlabelled';
      if (S.selection.includes(span.id)) mark.classList.add('is-sel');
      frag.appendChild(mark);
      cursor = end;
    }
    if (cursor < text.length) frag.appendChild(document.createTextNode(text.slice(cursor)));

    page.textContent = '';
    page.appendChild(frag);
  }

  /* Character offset of a DOM position inside the page. */
  function offsetOf(node, offset) {
    const walker = document.createTreeWalker(page, NodeFilter.SHOW_TEXT);
    let total = 0, current;
    while ((current = walker.nextNode())) {
      if (current === node) return total + offset;
      total += current.nodeValue.length;
    }
    return total;
  }

  function onSelect() {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !page.contains(sel.anchorNode)) return;
    const range = sel.getRangeAt(0);
    let start = offsetOf(range.startContainer, range.startOffset);
    let end = offsetOf(range.endContainer, range.endOffset);
    if (end < start) [start, end] = [end, start];
    if (end - start < 1) return;

    const label = State.classes().length
      ? State.classes()[Geom.clamp(S.activeClass, 0, State.classes().length - 1)].name : '';
    const text = (S.text || '').slice(start, end);
    State.addShape({ type: 'span', label, points: [],
                     props: { start, end, text: text.slice(0, 400) } });
    sel.removeAllRanges();
    render();
    if (!label) UI.toast('Add a class first, then click the highlight to label it.', 'bad');
  }

  function onClick(ev) {
    const mark = ev.target.closest('mark');
    if (!mark) { State.select([]); render(); return; }
    if (Tools.activeTool() === 'erase') {
      State.removeShapes([mark.dataset.id]);
      render();
      return;
    }
    State.select([mark.dataset.id], ev.shiftKey);
    render();
  }

  State.on('shapes', () => { if (active()) render(); });
  State.on('selection', () => { if (active()) render(); });
  State.on('classes', () => { if (active()) render(); });

  return { init, show, render, active };
})();
