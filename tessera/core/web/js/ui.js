/* UI wiring.

   Two rules learned the hard way:

   1. The tool rail is built once per item kind and only has classes toggled
      afterwards. Rebuilding it under the cursor was what left orphaned
      tooltips stuck to the screen.
   2. There is exactly one tooltip element in the document, reused. It cannot
      leak, because there is nothing to leak.

   Panels are re-rendered from state rather than patched. A labelling session
   produces thousands of small mutations, and a reconciliation bug there shows
   up as a shape that exists in the file but not on screen. */

const UI = (() => {
  const S = State.S;
  const $ = (id) => document.getElementById(id);

  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };
  const icon = (name, cls) => {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', cls || 'ic');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#' + name);
    svg.appendChild(use);
    return svg;
  };
  const button = (text, cls, onClick) => {
    const b = el('button', cls, text);
    b.onclick = onClick;
    return b;
  };

  /* ── tooltip: one node, delegated, impossible to orphan ──────────────── */

  let tipTimer = null;

  function hideTip() {
    clearTimeout(tipTimer);
    $('tip').hidden = true;
  }

  function bindTips() {
    const tip = $('tip');
    document.addEventListener('pointerover', (ev) => {
      const host = ev.target.closest('[data-tip]');
      if (!host) { hideTip(); return; }
      clearTimeout(tipTimer);
      tipTimer = setTimeout(() => {
        tip.textContent = host.dataset.tip;
        if (host.dataset.key) {
          const k = el('span', 'k', host.dataset.key);
          tip.appendChild(k);
        }
        tip.hidden = false;
        const r = host.getBoundingClientRect();
        const t = tip.getBoundingClientRect();
        const side = host.closest('.toolrail') ? 'right' : 'below';
        let x = side === 'right' ? r.right + 9 : r.left + r.width / 2 - t.width / 2;
        let y = side === 'right' ? r.top + r.height / 2 - t.height / 2 : r.bottom + 8;
        x = Geom.clamp(x, 8, window.innerWidth - t.width - 8);
        y = Geom.clamp(y, 8, window.innerHeight - t.height - 8);
        tip.style.left = x + 'px';
        tip.style.top = y + 'px';
      }, 380);
    });
    ['pointerdown', 'wheel', 'keydown', 'blur'].forEach(evt =>
      window.addEventListener(evt, hideTip, { passive: true }));
    document.addEventListener('scroll', hideTip, true);
  }

  /* Titles are turned into data-tip so the styled tooltip replaces the OS one. */
  function upgradeTitles(root) {
    (root || document).querySelectorAll('[title]').forEach(node => {
      const raw = node.getAttribute('title');
      if (!raw) return;
      node.dataset.tip = raw;
      node.removeAttribute('title');
    });
  }

  /* ── toasts ──────────────────────────────────────────────────────────── */

  /* A blocking-looking indicator for work that happens on the server.
     Refinement takes half a second; silence for half a second reads as broken. */
  function busy(message) {
    const node = $('toast');
    if (message === false) { node.hidden = true; return; }
    clearTimeout(toastTimer);
    node.className = 'toast is-busy';
    node.textContent = '';
    const dots = el('span', 'typing');
    dots.appendChild(el('i')); dots.appendChild(el('i')); dots.appendChild(el('i'));
    node.appendChild(dots);
    node.appendChild(el('span', '', message));
    node.hidden = false;
  }

  let toastTimer;
  function toast(message, kind, isHtml) {
    const node = $('toast');
    node.className = 'toast' + (kind ? ` is-${kind}` : '');
    node.textContent = '';
    if (isHtml) node.innerHTML = message; else node.textContent = message;
    node.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { node.hidden = true; }, kind === 'bad' ? 7000 : 4000);
  }

  /* ── tool rail ───────────────────────────────────────────────────────── */

  let railKind = null;

  function toolsForKind(kind) {
    const enabled = S.settings.enabled_tools || [];
    if (kind === 'text') return ['select', 'span', 'erase'];
    return enabled;
  }

  function renderToolrail(force) {
    const kind = S.item ? S.item.kind : 'image';
    if (!force && kind === railKind) { syncTool(); return; }
    railKind = kind;

    const rail = $('toolrail');
    rail.textContent = '';
    const list = toolsForKind(kind);

    list.forEach((name) => {
      if (name === 'erase' && rail.children.length) rail.appendChild(el('div', 'tool-gap'));
      const meta = Tools.meta(name);
      const btn = el('button', 'tool');
      btn.dataset.tool = name;
      btn.dataset.tip = meta.name;
      btn.dataset.key = meta.key;
      btn.appendChild(icon(meta.icon));
      btn.appendChild(el('span', 'key', meta.key));
      btn.onclick = () => pickTool(name);
      rail.appendChild(btn);
    });
    syncTool();
  }

  function syncTool() {
    if (hintShown !== S.tool) hintShown = '';
    document.querySelectorAll('.tool').forEach(btn =>
      btn.classList.toggle('is-on', btn.dataset.tool === S.tool));
    $('stage').dataset.tool = S.tool;
    $('status-tool').textContent = Tools.meta(S.tool).name;
    showHint();
  }

  function pickTool(name) {
    S.tool = name;
    Tools.use(name === 'span' ? 'select' : name);
    syncTool();
    hideTip();
  }

  /* The hint explains the tool you just picked, then gets out of the way.
     Leaving it up permanently covers the bottom of every image. */
  let hintTimer = null;
  let hintShown = '';

  function showHint() {
    const node = $('stage-hint');
    const meta = Tools.meta(S.tool);
    clearTimeout(hintTimer);
    if (!meta.hint || !S.item || hintShown === S.tool) {
      if (hintShown !== S.tool) node.hidden = true;
      return;
    }
    hintShown = S.tool;
    node.innerHTML = meta.hint;
    node.hidden = false;
    hintTimer = setTimeout(() => { node.hidden = true; }, 6500);
  }

  /* ── classes ─────────────────────────────────────────────────────────── */

  function renderClasses() {
    const host = $('class-list');
    host.textContent = '';
    const list = State.classes();
    const counts = {};
    S.record.shapes.forEach(s => { counts[s.label] = (counts[s.label] || 0) + 1; });

    if (!list.length) {
      host.appendChild(el('p', 'empty',
        'No classes yet. Add one and everything you draw is labelled with it.'));
      return;
    }

    list.forEach((cls, i) => {
      const row = el('div', 'class-row' + (i === S.activeClass ? ' is-on' : ''));

      const swatch = el('span', 'swatch');
      swatch.style.background = cls.color;
      swatch.dataset.tip = 'Change colour';
      swatch.onclick = (ev) => { ev.stopPropagation(); cycleColor(i); };
      row.appendChild(swatch);

      row.appendChild(el('span', 'class-name', cls.name));
      if (counts[cls.name]) row.appendChild(el('span', 'class-count', counts[cls.name]));
      if (i < 9) row.appendChild(el('span', 'class-key', String(i + 1)));

      const kill = el('button', 'icon-btn sm');
      kill.appendChild(icon('i-trash'));
      kill.dataset.tip = `Remove ${cls.name}`;
      kill.onclick = async (ev) => {
        ev.stopPropagation();
        const used = S.progress.per_class[cls.name] || 0;
        if (used && !confirm(
          `"${cls.name}" is on ${used} shape${used === 1 ? '' : 's'} across this project. ` +
          `Removing the class leaves those shapes unlabelled. Remove it?`)) return;
        await State.removeClass(cls.name);
        S.activeClass = Math.max(0, Math.min(S.activeClass, State.classes().length - 1));
        hideTip();
      };
      row.appendChild(kill);

      row.onclick = () => {
        S.activeClass = i;
        if (S.selection.length) State.relabel(S.selection, cls.name);
        renderClasses();
      };
      host.appendChild(row);
    });
  }

  async function cycleColor(index) {
    const list = JSON.parse(JSON.stringify(State.classes()));
    const palette = S.boot.palette;
    const at = palette.indexOf(list[index].color);
    list[index].color = palette[(at + 1 + palette.length) % palette.length];
    await State.saveClasses(list);
    Canvas.invalidate();
  }

  function openClassInput() {
    $('class-add').hidden = false;
    $('class-input').focus();
  }

  /* ── shapes + properties ─────────────────────────────────────────────── */

  const SHAPE_ICON = {
    bbox: 'i-box', rbox: 'i-rbox', polygon: 'i-polygon', polyline: 'i-polyline',
    circle: 'i-circle', ellipse: 'i-ellipse', point: 'i-point', span: 'i-span',
  };

  function renderShapes() {
    const host = $('shape-list');
    host.textContent = '';
    $('shape-count').textContent = S.record.shapes.length;

    if (!S.record.shapes.length) {
      host.appendChild(el('p', 'empty', 'Nothing drawn on this item yet.'));
      return;
    }
    S.record.shapes.forEach((shape, i) => {
      const row = el('div', 'shape-row' + (S.selection.includes(shape.id) ? ' is-on' : ''));
      const glyph = icon(SHAPE_ICON[shape.type] || 'i-polygon');
      glyph.style.color = State.colorFor(shape.label);
      row.appendChild(glyph);
      row.appendChild(el('span', 'label' + (shape.label ? '' : ' no-label'),
                         shape.label || 'unlabelled'));
      // machine-made shapes are marked so you can tell at a glance what to check
      if ((shape.meta || {}).auto) {
        const badge = el('span', 'auto-badge', 'auto');
        badge.dataset.tip = (shape.meta.refined
          ? `Found automatically, then tightened with ${shape.meta.refined}`
          : `Found automatically by ${shape.meta.source || 'a detector'}`) +
          (shape.meta.score ? ` · ${Math.round(shape.meta.score * 100)}% confident` : '');
        row.appendChild(badge);
      }
      row.appendChild(el('span', 'class-key', String(i + 1)));
      row.onclick = (ev) => {
        State.select([shape.id], ev.shiftKey);
        if (S.item.kind === 'image') frameShape(shape);
      };
      host.appendChild(row);
    });
  }

  function frameShape(shape) {
    const box = Geom.bounds(shape);
    if (!box) return;
    const { w, h } = Canvas.size();
    Canvas.view.tx = w / 2 - ((box.x1 + box.x2) / 2) * Canvas.view.scale;
    Canvas.view.ty = h / 2 - ((box.y1 + box.y2) / 2) * Canvas.view.scale;
    Canvas.invalidate();
  }

  function renderProps() {
    const host = $('props-body');
    host.textContent = '';
    const sel = State.selected();

    if (!sel.length) {
      host.appendChild(el('p', 'empty',
        'Select a shape to see its numbers and set attributes.'));
      return;
    }
    if (sel.length > 1) {
      host.appendChild(el('p', 'empty', `${sel.length} shapes selected.`));
      const acts = el('div', 'props-actions');
      acts.appendChild(button('Delete all', 'btn btn-danger sm',
        () => State.removeShapes(sel.map(s => s.id))));
      host.appendChild(acts);
      return;
    }

    const shape = sel[0];
    const dl = el('dl', 'props-grid');
    const add = (k, v) => { dl.appendChild(el('dt', '', k)); dl.appendChild(el('dd', '', v)); };
    add('Type', shape.type);
    if ((shape.meta || {}).auto) add('Origin', shape.meta.source || 'auto');
    if ((shape.meta || {}).score) add('Confidence', shape.meta.score);
    if (shape.type === 'span') {
      add('Range', `${shape.props.start}–${shape.props.end}`);
      add('Length', shape.props.end - shape.props.start);
    } else {
      const box = Geom.bounds(shape);
      if (box) {
        add('x, y', `${Math.round(box.x1)}, ${Math.round(box.y1)}`);
        add('w × h', `${Math.round(box.w)} × ${Math.round(box.h)}`);
        if (Geom.isClosed(shape.type)) add('Area', Math.round(Geom.area(shape)).toLocaleString());
        if (shape.points.length > 2) add('Points', shape.points.length);
        const rings = Geom.holes(shape);
        if (rings.length) add('Holes', rings.length);
        if (shape.meta && shape.meta.refined) add('Snapped', shape.meta.refined);
      }
    }
    host.appendChild(dl);

    const labelField = el('label', 'field');
    labelField.appendChild(el('span', '', 'Class'));
    const select = el('select');
    select.appendChild(new Option('— unlabelled —', ''));
    State.classes().forEach(c => select.appendChild(new Option(c.name, c.name)));
    select.value = shape.label || '';
    select.onchange = () => {
      State.relabel([shape.id], select.value);
      if (TextMode.active()) TextMode.render();
      Canvas.invalidate();
    };
    labelField.appendChild(select);
    host.appendChild(labelField);

    const attrField = el('label', 'field');
    attrField.appendChild(el('span', '', 'Attributes — one per line, key = value'));
    const area = el('textarea');
    area.rows = 3;
    area.value = Object.entries(shape.attrs || {}).map(([k, v]) => `${k} = ${v}`).join('\n');
    area.placeholder = 'occluded = true\nconfidence = 0.9';
    area.onchange = () => {
      const attrs = {};
      area.value.split('\n').forEach(line => {
        const at = line.indexOf('=');
        if (at > 0) attrs[line.slice(0, at).trim()] = line.slice(at + 1).trim();
      });
      shape.attrs = attrs;
      State.commit('attributes');
    };
    attrField.appendChild(area);
    host.appendChild(attrField);

    const acts = el('div', 'props-actions');
    if (S.item.kind === 'image' && Geom.isClosed(shape.type) &&
        (S.boot.refine || {}).available && S.boot.refine.available.length) {
      const snap = button('Snap to edges', 'btn sm', async () => {
        snap.disabled = true;
        await Tools.snapToEdges(shape);
        snap.disabled = false;
      });
      snap.dataset.tip = 'Pull this outline onto the object underneath it';
      snap.dataset.key = 'G';
      acts.appendChild(snap);
    }
    acts.appendChild(button('Duplicate', 'btn sm', () => State.duplicate()));
    acts.appendChild(button('Delete', 'btn btn-danger sm', () => State.removeShapes([shape.id])));
    host.appendChild(acts);
  }

  /* ── filmstrip ───────────────────────────────────────────────────────── */

  let stripBuilt = false;

  function renderStrip(rebuild) {
    const host = $('strip-scroll');
    if (rebuild || !stripBuilt) {
      host.textContent = '';
      S.items.forEach((item, i) => {
        const frame = el('button', 'frame');
        frame.dataset.tip = item.rel;
        if (item.kind === 'image') {
          const img = el('img');
          img.loading = 'lazy';
          img.alt = '';
          img.src = API.thumbURL(S.project.id, item.id);
          frame.appendChild(img);
        } else {
          const glyph = el('div', 'glyph');
          glyph.appendChild(icon('i-text'));
          frame.appendChild(glyph);
        }
        frame.appendChild(el('span', 'fname', item.name));
        frame.onclick = () => State.loadItem(i);
        host.appendChild(frame);
      });
      stripBuilt = true;
    }
    const done = new Set(S.progress.labeled_ids || []);
    Array.from(host.children).forEach((frame, i) => {
      frame.classList.toggle('is-on', i === S.index);
      const dot = frame.querySelector('.dot');
      const labelled = i === S.index ? S.record.shapes.length > 0 : done.has(S.items[i].id);
      if (labelled && !dot) frame.appendChild(el('span', 'dot'));
      if (!labelled && dot) dot.remove();
    });
    const active = host.children[S.index];
    if (active) active.scrollIntoView({ block: 'nearest', inline: 'center' });
  }

  /* ── header + status ─────────────────────────────────────────────────── */

  function renderHeader() {
    const open = !!S.project;
    ['topbar-project', 'topbar-nav', 'topbar-actions', 'toolrail', 'filmstrip']
      .forEach(id => { $(id).hidden = !open; });
    $('inspector').hidden = !open || inspectorHidden;
    $('stage-empty').hidden = open;
    if (!open) return;
    $('project-name').textContent = S.project.name;
    $('item-total').textContent = `/ ${S.items.length}`;
    $('item-index').value = S.index + 1;
    renderProgress();
  }

  function renderProgress() {
    const { total = 0, labeled = 0 } = S.progress;
    $('progress-text').textContent = `${labeled} / ${total}`;
    $('progress-fill').style.width = total ? `${(labeled / total) * 100}%` : '0';
  }

  function renderStatus() {
    if (!S.item) return;
    $('status-file').textContent = S.item.rel;
    $('status-size').textContent = S.item.kind === 'image'
      ? (S.imageW ? `${S.imageW} × ${S.imageH}` : 'loading…')
      : `${(S.text || '').length.toLocaleString()} chars`;
    $('zoom-text').textContent = Math.round(Canvas.view.scale * 100) + '%';
  }

  function renderDirty() {
    const node = $('status-saved');
    if (S.saving) { node.textContent = 'Saving…'; node.className = 'status-cell'; }
    else if (S.dirty) { node.textContent = 'Unsaved'; node.className = 'status-cell is-dirty'; }
    else { node.textContent = 'Saved'; node.className = 'status-cell is-saved'; }
  }

  /* ── panel toggles ───────────────────────────────────────────────────── */

  let inspectorHidden = false;

  function toggleInspector(force) {
    inspectorHidden = force === undefined ? !inspectorHidden : !force;
    $('inspector').hidden = inspectorHidden || !S.project;
    $('btn-inspector').classList.toggle('is-on', inspectorHidden);
    $('btn-inspector').dataset.tip = inspectorHidden ? 'Show the side panel' : 'Hide the side panel';
    Canvas.resize();
  }

  function syncVisibility() {
    const btn = $('btn-visibility');
    btn.classList.toggle('is-on', S.hidden);
    btn.querySelector('use').setAttribute('href', S.hidden ? '#i-eyeoff' : '#i-eye');
    btn.dataset.tip = S.hidden ? 'Show annotations' : 'Hide annotations';
  }

  /* ── keyboard ────────────────────────────────────────────────────────── */

  const TOOL_KEYS = { v: 'select', b: 'bbox', r: 'rbox', p: 'polygon', l: 'polyline',
                      c: 'circle', e: 'ellipse', k: 'point', d: 'brush', x: 'erase' };

  function bindKeys() {
    window.addEventListener('keydown', (ev) => {
      if (Tools.isTyping(ev)) {
        if (ev.key === 'Escape') ev.target.blur();
        return;
      }
      if (!$('modal-host').hidden && ev.key !== 'Escape') return;

      const meta = ev.ctrlKey || ev.metaKey;
      if (meta) {
        const k = ev.key.toLowerCase();
        if (k === 'z') { ev.preventDefault(); (ev.shiftKey ? State.redo : State.undo)(); Canvas.invalidate(); }
        else if (k === 's') { ev.preventDefault(); State.save(); toast('Saved.', 'good'); }
        else if (k === 'd') { ev.preventDefault(); State.duplicate(); }
        else if (k === 'a') { ev.preventDefault(); State.select(S.record.shapes.map(s => s.id)); }
        return;
      }

      Tools.key(ev);
      const key = ev.key.toLowerCase();

      if (TOOL_KEYS[key] && !ev.repeat) {
        const name = (S.item && S.item.kind === 'text' && key === 'b') ? 'span' : TOOL_KEYS[key];
        if (toolsForKind(S.item ? S.item.kind : 'image').includes(name)) pickTool(name);
        return;
      }
      if (key >= '1' && key <= '9') {
        const i = parseInt(key, 10) - 1;
        if (i < State.classes().length) {
          S.activeClass = i;
          if (S.selection.length) State.relabel(S.selection, State.classes()[i].name);
          renderClasses();
        }
        return;
      }

      switch (ev.key) {
        case 'a': case 'ArrowLeft':  State.step(-1); break;
        case 's': case 'ArrowRight': State.step(1); break;
        case 'f': Canvas.fit(); break;
        case '+': case '=': Canvas.zoomBy(1.25); break;
        case '-': case '_': Canvas.zoomBy(0.8); break;
        case '0': Canvas.zoomTo(1); break;
        case 'h': S.hidden = !S.hidden; Canvas.invalidate(); syncVisibility(); break;
        case 'i': toggleInspector(); break;
        case 'Delete': case 'Backspace':
          if (S.selection.length) { ev.preventDefault(); State.removeShapes(S.selection); }
          break;
        case 'Escape': Tools.cancel(); State.select([]); break;
        case 'Tab': {
          ev.preventDefault();
          const list = S.record.shapes;
          if (!list.length) break;
          const at = list.findIndex(s => s.id === S.selection[0]);
          State.select([list[(at + 1) % list.length].id]);
          break;
        }
        case 'g': {
          const one = State.selected();
          if (one.length === 1) Tools.snapToEdges(one[0]);
          else if (one.length) toast('Select a single shape to snap it.');
          break;
        }
        case '[': setBrush(-4); break;
        case ']': setBrush(4); break;
        case 'w': AutoLabel.open('label'); break;
        case '?': Screens.shortcuts(); break;
      }
    });
  }

  function setBrush(delta) {
    S.settings.brush_size = Geom.clamp((S.settings.brush_size || 24) + delta, 2, 300);
    State.updateSettings({ brush_size: S.settings.brush_size });
    toast(`Brush ${S.settings.brush_size} px`);
    Canvas.invalidate();
  }

  /* ── controls ────────────────────────────────────────────────────────── */

  function bindControls() {
    $('btn-prev').onclick = () => State.step(-1);
    $('btn-next').onclick = () => State.step(1);
    $('btn-undo').onclick = () => { State.undo(); Canvas.invalidate(); };
    $('btn-redo').onclick = () => { State.redo(); Canvas.invalidate(); };
    $('btn-zoomin').onclick = () => Canvas.zoomBy(1.25);
    $('btn-zoomout').onclick = () => Canvas.zoomBy(0.8);
    $('btn-fit').onclick = () => Canvas.fit();
    $('btn-visibility').onclick = () => { S.hidden = !S.hidden; Canvas.invalidate(); syncVisibility(); };
    $('btn-inspector').onclick = () => toggleInspector();
    $('btn-home').onclick = () => Screens.projects();
    $('btn-switch-project').onclick = () => Screens.projects();
    $('btn-open-first').onclick = () => Screens.projects();
    $('btn-settings').onclick = () => Screens.settings();
    $('btn-shortcuts').onclick = () => Screens.shortcuts();
    $('btn-export').onclick = () => Screens.exporter();
    $('btn-import').onclick = () => Screens.importer();
    $('btn-assistant').onclick = () => Assistant.toggle();
    $('btn-autolabel').onclick = () => AutoLabel.open('label');

    $('btn-rescan').onclick = async () => {
      const res = await API.post(`/api/projects/${S.project.id}/rescan`);
      S.items = res.items;
      renderStrip(true); renderHeader();
      toast(`${res.count} items in the folder.`, 'good');
    };
    $('btn-filter').onclick = () => {
      S.filterUnlabeled = !S.filterUnlabeled;
      $('btn-filter').classList.toggle('is-on', S.filterUnlabeled);
      toast(S.filterUnlabeled ? 'Skipping items that already have shapes.'
                              : 'Stepping through every item.');
    };
    $('item-index').addEventListener('change', (ev) => {
      const n = parseInt(ev.target.value, 10);
      if (!isNaN(n)) State.loadItem(n - 1); else ev.target.value = S.index + 1;
      ev.target.blur();
    });

    $('btn-add-class').onclick = () => {
      const box = $('class-add');
      box.hidden = !box.hidden;
      if (!box.hidden) $('class-input').focus();
    };
    const commitClass = async () => {
      const input = $('class-input');
      const name = input.value.trim();
      if (!name) return;
      await State.addClass(name);
      input.value = '';
      S.activeClass = State.classes().length - 1;
      renderClasses();
      input.focus();
    };
    $('class-confirm').onclick = commitClass;
    $('class-input').addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') { ev.preventDefault(); commitClass(); }
      if (ev.key === 'Escape') { $('class-add').hidden = true; Canvas.element().focus(); }
    });

    $('item-tags').addEventListener('change', (ev) => {
      S.record.tags = ev.target.value.split(',').map(t => t.trim()).filter(Boolean);
      State.markDirty();
    });
    $('item-notes').addEventListener('change', (ev) => {
      S.record.notes = ev.target.value;
      State.markDirty();
    });
  }

  /* ── subscriptions ───────────────────────────────────────────────────── */

  function bind() {
    upgradeTitles();
    bindTips();
    bindControls();
    bindKeys();

    State.on('project', () => { stripBuilt = false; renderHeader(); renderClasses(); });
    State.on('classes', () => { renderClasses(); renderProps(); Canvas.invalidate(); });
    State.on('item', () => {
      renderHeader(); renderStrip(); renderShapes(); renderProps(); renderStatus();
      renderToolrail();
      $('item-tags').value = (S.record.tags || []).join(', ');
      $('item-notes').value = S.record.notes || '';
      const isText = S.item.kind === 'text';
      TextMode.show(isText);
      if (isText && !['select', 'span', 'erase'].includes(S.tool)) pickTool('span');
      if (!isText && S.tool === 'span') pickTool(S.settings.default_tool || 'bbox');
      $('minimap').hidden = isText;
    });
    State.on('media', () => {
      if (S.item.kind === 'image') Canvas.fit();
      renderStatus(); Canvas.invalidate();
      if (TextMode.active()) TextMode.render();
    });
    State.on('shapes', () => { renderShapes(); renderClasses(); renderProps(); Canvas.invalidate(); });
    State.on('selection', () => { renderShapes(); renderProps(); Canvas.invalidate(); });
    State.on('progress', () => { renderProgress(); renderStrip(); });
    State.on('dirty', renderDirty);
    State.on('view', renderStatus);
    State.on('settings', () => { renderToolrail(true); Canvas.invalidate(); });
    State.on('tool', syncTool);
    State.on('error', (message) => toast(message, 'bad'));
    State.on('cursor', (p) => {
      $('status-cursor').textContent = p && S.imageW
        ? `${Math.round(p[0])}, ${Math.round(p[1])}` : '';
    });
  }

  return { bind, toast, busy, hideTip, upgradeTitles, renderToolrail, renderClasses,
           renderShapes, renderProps, renderHeader, renderStrip, renderStatus,
           openClassInput, pickTool, toggleInspector, el, icon, button, $ };
})();
