/* Modal screens.

   One host element, one open modal at a time. Each screen builds its own DOM
   and returns; nothing here holds state between openings, so a screen can
   never show a stale copy of settings or a project list. */

const Screens = (() => {
  const S = State.S;
  const { el, icon, button, $ } = UI;

  let onClose = null;

  function open(node, closable = true) {
    const host = $('modal-host');
    host.textContent = '';
    host.appendChild(node);
    UI.upgradeTitles(host);
    host.hidden = false;
    $('scrim').hidden = false;
    $('scrim').onclick = closable ? close : null;
    document.addEventListener('keydown', escClose);
  }

  function escClose(ev) {
    if (ev.key === 'Escape' && !$('modal-host').hidden) { ev.stopPropagation(); close(); }
  }

  function close() {
    UI.hideTip();
    $('modal-host').hidden = true;
    $('modal-host').textContent = '';
    $('scrim').hidden = true;
    document.removeEventListener('keydown', escClose);
    if (onClose) { const fn = onClose; onClose = null; fn(); }
  }

  function shell({ title, subtitle, width, body, footer }) {
    const modal = el('div', 'modal' + (width ? ' ' + width : ''));
    const head = el('div', 'modal-head');
    const titles = el('div');
    titles.style.flex = '1';
    titles.appendChild(el('h2', '', title));
    if (subtitle) titles.appendChild(el('p', '', subtitle));
    head.appendChild(titles);
    const x = el('button', 'icon-btn');
    x.appendChild(icon('i-close'));
    x.onclick = close;
    head.appendChild(x);
    modal.appendChild(head);

    const bodyNode = el('div', 'modal-body');
    if (body) bodyNode.appendChild(body);
    modal.appendChild(bodyNode);
    if (footer) modal.appendChild(footer);
    return { modal, body: bodyNode };
  }

  function foot(...nodes) {
    const f = el('div', 'modal-foot');
    nodes.forEach(n => f.appendChild(n));
    return f;
  }

  function note(text, kind, iconName) {
    const n = el('div', 'note' + (kind ? ' ' + kind : ''));
    n.appendChild(icon(iconName || 'i-warn'));
    const p = el('div');
    p.innerHTML = text;
    n.appendChild(p);
    return n;
  }

  function row(labelText, hintText, control) {
    const r = el('div', 'set-row');
    const label = el('div', 'set-label');
    label.appendChild(el('b', '', labelText));
    if (hintText) label.appendChild(el('span', '', hintText));
    r.appendChild(label);
    const holder = el('div', 'set-control');
    holder.appendChild(control);
    r.appendChild(holder);
    return r;
  }

  function toggle(checked, onChange) {
    const wrap = el('label', 'switch');
    const input = el('input');
    input.type = 'checkbox';
    input.checked = !!checked;
    input.onchange = () => onChange(input.checked);
    wrap.appendChild(input);
    wrap.appendChild(el('span', 'track'));
    wrap.appendChild(el('span', 'knob'));
    const holder = el('div');
    holder.style.display = 'flex';
    holder.style.justifyContent = 'flex-end';
    holder.appendChild(wrap);
    return holder;
  }

  function slider(value, min, max, step, onChange, format) {
    const wrap = el('div', 'slider');
    const input = el('input');
    input.type = 'range';
    input.min = min; input.max = max; input.step = step; input.value = value;
    const out = el('output', '', format ? format(value) : value);
    input.oninput = () => { out.textContent = format ? format(+input.value) : input.value; };
    input.onchange = () => onChange(+input.value);
    wrap.appendChild(input);
    wrap.appendChild(out);
    return wrap;
  }

  function picker(options, value, onChange) {
    const sel = el('select');
    options.forEach(([v, label]) => sel.appendChild(new Option(label, v)));
    sel.value = value;
    sel.onchange = () => onChange(sel.value);
    return sel;
  }

  /* ══ projects ═══════════════════════════════════════════════════════ */

  async function projects() {
    const { modal, body } = shell({
      title: 'Projects',
      subtitle: 'A project is a folder of images or text files plus the labels you put on them.',
      width: 'wide',
    });

    const grid = el('div', 'project-grid');
    body.appendChild(grid);
    body.appendChild(el('div')).style.height = '4px';

    const newBtn = button('New project', 'btn btn-solid', () => newProject());
    modal.appendChild(foot(el('span', 'grow'), newBtn));
    open(modal, !!S.project);

    const res = await API.get('/api/projects');
    grid.textContent = '';
    if (!res.projects.length) {
      grid.appendChild(note(
        'Nothing here yet. Create a project and point it at a folder of images ' +
        'or text files — Tessera reads them where they are and never moves or ' +
        'edits your originals.', '', 'i-folder'));
      newProject();
      return;
    }

    res.projects.forEach(p => {
      const card = el('button', 'project-card');
      card.appendChild(el('h3', '', p.name));
      card.appendChild(el('div', 'src', p.source));
      const bar = el('div', 'bar');
      const fill = el('i');
      fill.style.width = p.count ? `${(p.labeled / p.count) * 100}%` : '0';
      bar.appendChild(fill);
      card.appendChild(bar);
      const stats = el('div', 'stats');
      stats.appendChild(el('span', '', `${p.labeled} / ${p.count} labelled`));
      stats.appendChild(el('span', '', p.kinds.join(' + ')));
      card.appendChild(stats);
      if (p.missing_source) {
        card.appendChild(note('Source folder is missing. Reconnect the drive, ' +
          'or delete this project — your labels are safe either way.', 'warn'));
      }
      card.onclick = async () => {
        close();
        await State.openProject(p.id);
      };

      const kill = el('button', 'icon-btn sm kill');
      kill.appendChild(icon('i-trash'));
      kill.title = 'Delete this project';
      kill.onclick = async (ev) => {
        ev.stopPropagation();
        if (!confirm(`Delete "${p.name}"?\n\nThis removes Tessera's labels for it. ` +
                     `Your image files are not touched.`)) return;
        await API.del(`/api/projects/${p.id}`);
        projects();
      };
      card.appendChild(kill);
      grid.appendChild(card);
    });
  }

  /* ══ new project + folder picker ════════════════════════════════════ */

  async function newProject() {
    let chosen = S.boot.home;
    const { modal, body } = shell({
      title: 'New project',
      subtitle: 'Point Tessera at the folder your files are in. It reads them ' +
                'where they sit and never moves or edits the originals.',
    });

    const nameField = el('label', 'field');
    nameField.appendChild(el('span', '', 'Project name'));
    const nameInput = el('input');
    nameInput.type = 'text';
    nameInput.placeholder = 'Rice grain batch 12';
    nameField.appendChild(nameInput);
    body.appendChild(nameField);

    const pick = el('div', 'picker');

    /* The path bar is an input, not a label. Half the time you already know
       where the data is — typing D:\datasets\rice beats twelve clicks. */
    const pathBar = el('div', 'picker-path');
    pathBar.appendChild(icon('i-folder'));
    const pathInput = el('input');
    pathInput.type = 'text';
    pathInput.spellcheck = false;
    pathInput.setAttribute('aria-label', 'Folder path');
    pathInput.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter') { ev.preventDefault(); go(pathInput.value.trim()); }
    });
    pathInput.addEventListener('blur', () => { pathInput.value = chosen; });
    pathBar.appendChild(pathInput);
    /* In the desktop app the OS folder dialog is one click away. In a browser
       there is no such bridge, and the typeable bar above does the job. */
    const native = button('Browse…', 'btn btn-quiet', async () => {
      try {
        const picked = await window.pywebview.api.pick_folder(chosen);
        if (picked) go(picked);
      } catch (err) { /* dialog cancelled */ }
    });
    native.hidden = !(window.pywebview && window.pywebview.api);
    window.addEventListener('pywebviewready', () => { native.hidden = false; });
    pathBar.appendChild(native);
    pick.appendChild(pathBar);

    const quick = el('div', 'picker-quick');
    pick.appendChild(quick);

    const list = el('div', 'picker-list');
    pick.appendChild(list);
    body.appendChild(pick);

    const count = el('p', 'empty');
    count.style.marginTop = '10px';
    body.appendChild(count);

    const problem = el('div');
    body.appendChild(problem);

    const create = button('Create project', 'btn btn-solid', async () => {
      create.disabled = true;
      create.textContent = 'Reading folder…';
      problem.textContent = '';
      try {
        const res = await API.post('/api/projects', {
          name: nameInput.value.trim() || chosen.split(/[/\\]/).filter(Boolean).pop(),
          source: chosen,
        });
        close();
        await State.openProject(res.project.id);
        UI.toast(`${res.project.count} items ready.`, 'good');
      } catch (err) {
        problem.textContent = '';
        problem.appendChild(note(err.message, 'warn'));
        create.disabled = false;
        create.textContent = 'Create project';
      }
    });
    modal.appendChild(foot(button('Back', 'btn btn-quiet', projects),
                           el('span', 'grow'), create));
    open(modal);

    async function go(path) {
      let res;
      try {
        res = await API.post('/api/browse', { path });
      } catch (err) {
        problem.textContent = '';
        problem.appendChild(note(err.message, 'warn'));
        return;
      }
      problem.textContent = '';
      chosen = res.path;
      pathInput.value = res.path;

      const folders = res.entries.filter(e => e.dir);
      count.textContent = res.media_here
        ? `${res.media_here} image or text file${res.media_here === 1 ? '' : 's'} directly here. ` +
          'Subfolders are included too.'
        : 'Nothing directly in this folder. Open a subfolder, or create anyway if ' +
          'your files sit deeper.';
      if (!nameInput.value) {
        nameInput.placeholder = res.path.split(/[/\\]/).filter(Boolean).pop() || 'Project';
      }

      quick.textContent = '';
      const jumps = [['Home', S.boot.home]].concat(
        (res.drives || []).filter(d => d !== S.boot.home).map(d => [d, d]));
      jumps.forEach(([label, target]) => {
        const b = el('button', 'quick-jump', label);
        b.onclick = () => go(target);
        quick.appendChild(b);
      });

      list.textContent = '';
      const up = el('button', 'picker-row');
      up.appendChild(icon('i-left'));
      up.appendChild(el('span', '', 'Up one level'));
      up.onclick = () => go(res.parent);
      list.appendChild(up);

      if (!folders.length) {
        const none = el('p', 'empty');
        none.style.padding = '14px 10px';
        none.textContent = res.media_here
          ? 'No subfolders — this is the one you want.'
          : 'No subfolders here. Go up a level, or paste a path into the bar above.';
        list.appendChild(none);
      }
      folders.forEach(entry => {
        const r = el('button', 'picker-row');
        r.appendChild(icon('i-folder'));
        r.appendChild(el('span', '', entry.name));
        r.onclick = () => go(entry.path);
        list.appendChild(r);
      });
    }

    go(S.boot.home);
  }

  /* ══ settings ═══════════════════════════════════════════════════════ */

  function settings(tab = 'drawing') {
    const { modal, body } = shell({
      title: 'Settings',
      subtitle: 'Applies to every project. Changes take effect immediately.',
      width: 'wide',
    });

    const tabs = el('div', 'tabs');
    const names = [['drawing', 'Drawing'], ['display', 'Display'],
                   ['workflow', 'Workflow'], ['export', 'Export'], ['models', 'Models'],
                   ['assistant', 'Assistant'], ['security', 'Security']];
    const panel = el('div');
    names.forEach(([key, label]) => {
      const t = el('button', 'tab' + (key === tab ? ' is-on' : ''), label);
      t.onclick = () => { close(); key === 'models' ? models() : settings(key); };
      tabs.appendChild(t);
    });
    modal.insertBefore(tabs, body);
    body.appendChild(panel);

    const set = (patch) => State.updateSettings(patch);
    const group = (title, description) => {
      const g = el('div', 'group');
      g.appendChild(el('h3', '', title));
      if (description) g.appendChild(el('p', '', description));
      panel.appendChild(g);
      return g;
    };

    if (tab === 'drawing') {
      const g = group('Shapes', 'Which tools appear in the left rail, and how they behave.');
      const grid = el('div', 'chip-grid');
      Object.keys(Tools.TOOL_META).filter(k => k !== 'span').forEach(name => {
        const meta = Tools.meta(name);
        const on = (S.settings.enabled_tools || []).includes(name);
        const chip = el('button', 'chip-toggle' + (on ? ' is-on' : ''));
        chip.appendChild(icon(meta.icon));
        chip.appendChild(el('span', '', meta.name));
        chip.appendChild(icon('i-check', 'ic tick'));
        chip.onclick = () => {
          const list = new Set(S.settings.enabled_tools || []);
          const nowOn = !chip.classList.contains('is-on');
          if (nowOn) list.add(name); else list.delete(name);
          if (!list.size) { UI.toast('Keep at least one tool enabled.', 'bad'); return; }
          chip.classList.toggle('is-on', nowOn);
          set({ enabled_tools: Object.keys(Tools.TOOL_META).filter(k => list.has(k)) });
          UI.renderToolrail(true);
        };
        grid.appendChild(chip);
      });
      g.appendChild(grid);

      const b = group('Behaviour');
      b.appendChild(row('Brush size', 'Also [ and ] while drawing',
        slider(S.settings.brush_size, 2, 200, 1, v => set({ brush_size: v }), v => v + 'px')));
      b.appendChild(row('Brush smoothing', 'Higher removes more points from a traced outline',
        slider(S.settings.brush_simplify, 0.4, 6, 0.2, v => set({ brush_simplify: v }))));
      b.appendChild(row('Snap shapes inside the image', 'Stops shapes running off the edge',
        toggle(S.settings.constrain_to_image, v => set({ constrain_to_image: v }))));
      b.appendChild(row('Ignore tiny drags', 'Discards accidental click-drags',
        slider(S.settings.min_shape_px, 0, 30, 1, v => set({ min_shape_px: v }), v => v + 'px')));
      b.appendChild(row('Polygon close distance', 'How near the first point closes the shape',
        slider(S.settings.polygon_close_radius, 4, 30, 1,
               v => set({ polygon_close_radius: v }), v => v + 'px')));

      const refine = S.boot.refine || { available: [] };
      const r = group('Edge snapping',
        'A brush stroke says roughly where the object is. Snapping decides ' +
        'exactly where its edge falls, using the pixels underneath.');

      if (!refine.available.length) {
        r.appendChild(note(
          'No snapping backend is installed, so strokes are used exactly as ' +
          'painted. Turn it on with:<br><code>pip install numpy opencv-python-headless</code>',
          'warn'));
      } else {
        r.appendChild(row('Snap every brush stroke',
          'Hold Shift as you release to keep one stroke exactly as painted',
          toggle(S.settings.refine_brush, v => set({ refine_brush: v }))));

        const labels = { sam: 'SAM model (best, needs a download)',
                         grabcut: 'GrabCut (very good, needs OpenCV)',
                         colorband: 'Colour band (fast, no dependencies)' };
        r.appendChild(row('Method', `Installed: ${refine.available.join(', ')}`,
          picker([['auto', `Best available (${refine.default})`]]
                   .concat(refine.available.map(k => [k, labels[k] || k])),
                 S.settings.refine_backend || 'auto',
                 v => set({ refine_backend: v }))));

        r.appendChild(row('Search distance',
          'How far from your stroke the real edge might be. Too small and an ' +
          'overshoot cannot be pulled back; too large and it may grab a neighbour.',
          slider(S.settings.refine_band, 4, 48, 1,
                 v => set({ refine_band: v }), v => v + 'px')));

        const det = refine.detect || { available: [] };
        r.appendChild(row('Find the object first',
          det.available.length
            ? 'Runs a detector to get a tight box, then snaps the edge inside it. ' +
              'This is what stops a shadow being annexed to the object.'
            : 'No detector installed, so snapping works from colour alone.',
          toggle(S.settings.refine_detector && det.available.length,
                 v => set({ refine_detector: v }))));

        if (det.available.length) {
          r.appendChild(row('Detector', `Installed: ${det.available.join(', ')}`,
            picker([['auto', 'Best available']]
                     .concat(det.available.map(k => [k, k])),
                   S.settings.detect_backend || 'auto',
                   v => set({ detect_backend: v }))));
          r.appendChild(row('Detector confidence',
            'Lower finds more objects and more false ones',
            slider(S.settings.detect_confidence, 0.05, 0.9, 0.05,
                   v => set({ detect_confidence: v }), v => v.toFixed(2))));

          const classInput = el('input');
          classInput.type = 'text';
          classInput.value = S.settings.detect_classes || '';
          classInput.placeholder = 'car, truck, person — blank accepts any';
          classInput.onchange = () => set({ detect_classes: classInput.value });
          r.appendChild(row('Only accept these classes',
            'Useful when the thing you label sits next to something the detector prefers',
            classInput));
        } else {
          r.appendChild(note(
            'A detector gives the biggest single improvement on objects that sit ' +
            'on their own shadow — measured 0.75 to 0.98 IoU on exactly that case. ' +
            'Enable it with <code>pip install ultralytics</code>, or drop a YOLO ' +
            'ONNX file into <code>models/</code>.'));
        }

        if (!refine.sam_model) {
          r.appendChild(note(
            'For the strongest results, drop a SAM-family ONNX pair into ' +
            '<code>models/</code> (for example <code>mobile_sam_encoder.onnx</code> and ' +
            '<code>mobile_sam_decoder.onnx</code>) and install <code>onnxruntime</code>. ' +
            'Tessera picks it up on the next start.'));
        }
      }
    }

    if (tab === 'display') {
      const g = group('Canvas');
      g.appendChild(row('Theme', '', picker(
        [['graphite', 'Graphite'], ['slate', 'Slate'], ['contrast', 'High contrast']],
        S.settings.theme, v => {
          document.documentElement.dataset.theme = v;
          set({ theme: v });
        })));
      g.appendChild(row('Fill opacity', 'How solid a closed shape looks',
        slider(S.settings.fill_opacity, 0, 0.8, 0.02,
               v => { set({ fill_opacity: v }); Canvas.invalidate(); },
               v => Math.round(v * 100) + '%')));
      g.appendChild(row('Outline thickness', '',
        slider(S.settings.stroke_width, 1, 6, 0.5,
               v => { set({ stroke_width: v }); Canvas.invalidate(); }, v => v + 'px')));
      g.appendChild(row('Class labels on shapes', '',
        toggle(S.settings.show_labels, v => { set({ show_labels: v }); Canvas.invalidate(); })));
      g.appendChild(row('Label size', '',
        slider(S.settings.label_font_px, 9, 22, 1,
               v => { set({ label_font_px: v }); Canvas.invalidate(); }, v => v + 'px')));
      g.appendChild(row('Vertex dots on polygons', '',
        toggle(S.settings.show_vertices, v => { set({ show_vertices: v }); Canvas.invalidate(); })));
      g.appendChild(row('Crosshair', 'Helps line shapes up with an edge',
        toggle(S.settings.show_crosshair, v => { set({ show_crosshair: v }); Canvas.invalidate(); })));
      g.appendChild(row('Minimap when zoomed in', '',
        toggle(S.settings.show_minimap, v => { set({ show_minimap: v }); Canvas.invalidate(); })));
      g.appendChild(row('Guides', '', picker(
        [['none', 'None'], ['thirds', 'Rule of thirds'], ['fine', 'Ten by ten']],
        S.settings.grid, v => { set({ grid: v }); Canvas.invalidate(); })));
    }

    if (tab === 'workflow') {
      const g = group('While you work');
      g.appendChild(row('Save automatically', 'Off means Ctrl+S saves',
        toggle(S.settings.autosave, v => set({ autosave: v }))));
      g.appendChild(row('Save delay', 'How long after your last change',
        slider(S.settings.autosave_debounce_ms, 200, 4000, 100,
               v => set({ autosave_debounce_ms: v }), v => (v / 1000).toFixed(1) + 's')));
      g.appendChild(row('Carry shapes to the next item',
        'Useful for a fixed camera rig where objects barely move',
        toggle(S.settings.copy_forward, v => set({ copy_forward: v }))));
      g.appendChild(row('Warn on unlabelled shapes', '',
        toggle(S.settings.require_label, v => set({ require_label: v }))));
      g.appendChild(row('Undo steps kept', '',
        slider(S.settings.undo_depth, 20, 500, 10, v => set({ undo_depth: v }))));
    }

    if (tab === 'export') {
      const g = group('Defaults', 'What the Export dialog starts on.');
      g.appendChild(row('Format', '', picker(
        Object.entries(S.boot.formats).map(([k, v]) => [k, v.label]),
        S.settings.default_export, v => set({ default_export: v }))));
      g.appendChild(row('Include items with no shapes',
        'YOLO training usually wants these as empty label files',
        toggle(S.settings.export_include_unlabeled,
               v => set({ export_include_unlabeled: v }))));
      g.appendChild(row('Decimal places in YOLO files', '',
        slider(S.settings.yolo_precision, 2, 10, 1, v => set({ yolo_precision: v }))));
      panel.appendChild(note(
        'Exports are written to <code>' + 'data/exports' + '</code> inside the ' +
        'Tessera folder and offered as a download. Folder formats are zipped.',
        '', 'i-export'));
    }

    if (tab === 'assistant') assistantSettings(panel, group);
    if (tab === 'security') securitySettings(panel, group);

    modal.appendChild(foot(el('span', 'grow'), button('Done', 'btn btn-solid', close)));
    open(modal);
  }

  function assistantSettings(panel, group) {
    const llm = S.boot.llm;
    const current = S.settings.llm || {};

    const g = group('Model provider',
      'The assistant runs on a model of your choice. Your key is stored ' +
      'encrypted on this machine and is only ever sent to the provider you pick.');

    const providerRow = row('Provider', '', picker(
      Object.entries(llm.providers).map(([k, v]) => [k, v.label]),
      current.provider, async (v) => {
        await State.updateSettings({ llm: { provider: v, model: '' } });
        close(); settings('assistant');
      }));
    g.appendChild(providerRow);

    const spec = llm.providers[current.provider] || { models: [] };
    g.appendChild(row('Model', '', picker(
      spec.models.map(m => [m, m]),
      current.model || spec.models[0],
      v => State.updateSettings({ llm: { model: v } }))));

    if (spec.needs_key !== false) {
      const status = llm.keys[current.provider] || {};
      const keyWrap = el('div');
      keyWrap.style.display = 'flex';
      keyWrap.style.gap = '6px';
      const input = el('input');
      input.type = 'password';
      input.placeholder = status.set ? `Saved · ${status.hint}` : 'Paste your API key';
      input.autocomplete = 'off';
      keyWrap.appendChild(input);
      const save = button('Save', 'btn sm', async () => {
        await API.post('/api/llm/key', { provider: current.provider, key: input.value });
        S.boot.llm.keys = (await API.get('/api/llm/status')).keys;
        input.value = '';
        UI.toast('Key saved and encrypted on this machine.', 'good');
        close(); settings('assistant');
      });
      keyWrap.appendChild(save);
      const r = row('API key', status.set
        ? `Stored ${status.encrypted ? 'encrypted' : ''} · ${status.source}`
        : 'Nothing saved yet', keyWrap);
      r.querySelector('.set-control').style.width = '260px';
      panel.appendChild(r);

      if (status.set) {
        const clear = button('Remove saved key', 'btn btn-danger sm', async () => {
          await API.post('/api/llm/key', { provider: current.provider, key: '' });
          S.boot.llm.keys = (await API.get('/api/llm/status')).keys;
          close(); settings('assistant');
        });
        panel.appendChild(row('Stored key', '', clear));
      }
    } else {
      panel.appendChild(note(
        'Ollama runs on your own machine, so no key is needed. Start it with ' +
        '<code>ollama serve</code> and pull a model first.', '', 'i-lock'));
    }

    const test = button('Test connection', 'btn sm', async () => {
      test.textContent = 'Testing…'; test.disabled = true;
      const res = await API.post('/api/llm/test', {});
      test.disabled = false; test.textContent = 'Test connection';
      UI.toast(res.ok ? 'Connected.' : res.error, res.ok ? 'good' : 'bad');
    });
    panel.appendChild(row('Connection', 'Sends one tiny message', test));

    const v = group('Variants',
      'Changes the assistant writes live in their own folder. The default ' +
      'annotator underneath is never edited.');
    renderVariants(v);
  }

  function renderVariants(host) {
    const list = S.boot.llm.variants || [];
    const active = S.settings.active_variant || '';

    if (!list.length) {
      host.appendChild(el('p', 'empty',
        'No variants yet. Open the assistant, switch to Build, and describe what you want changed.'));
      return;
    }

    list.forEach(v => {
      const wrap = el('div', 'set-row');
      const label = el('div', 'set-label');
      label.appendChild(el('b', '', v.name + (v.id === active ? '  ·  active' : '')));
      label.appendChild(el('span', '',
        `${v.file_count} file${v.file_count === 1 ? '' : 's'} · ` +
        `${(v.revisions || []).length} change${(v.revisions || []).length === 1 ? '' : 's'}`));
      wrap.appendChild(label);

      const acts = el('div');
      acts.style.display = 'flex';
      acts.style.gap = '6px';

      acts.appendChild(button(v.id === active ? 'Turn off' : 'Turn on', 'btn sm', async () => {
        await API.post('/api/llm/activate', { variant: v.id === active ? '' : v.id });
        location.reload();
      }));

      acts.appendChild(button('Make permanent', 'btn sm', async () => {
        if (!confirm(
          `Copy "${v.name}" into the default annotator?\n\n` +
          `A full backup is taken first and can be restored from Settings → Security. ` +
          `Everyone who opens Tessera on this machine gets these changes.`)) return;
        const res = await API.post(`/api/llm/variants/${v.id}/promote`, {});
        if (!res.ok) { UI.toast(res.error, 'bad'); return; }
        UI.toast(res.requires_restart
          ? 'Promoted. Restart Tessera for the backend changes to load.'
          : 'Promoted into the default annotator.', 'good');
      }));

      acts.appendChild(button('Undo last', 'btn btn-quiet sm', async () => {
        const res = await API.post(`/api/llm/variants/${v.id}/undo`, {});
        UI.toast(res.ok ? `Rolled back: ${res.undone}` : res.error, res.ok ? 'good' : 'bad');
        if (res.ok) location.reload();
      }));

      const kill = el('button', 'icon-btn sm');
      kill.appendChild(icon('i-trash'));
      kill.onclick = async () => {
        if (!confirm(`Delete the variant "${v.name}" and everything in it?`)) return;
        await API.del(`/api/llm/variants/${v.id}`);
        location.reload();
      };
      acts.appendChild(kill);

      wrap.appendChild(acts);
      host.appendChild(wrap);
    });
  }

  function securitySettings(panel, group) {
    const policy = S.boot.llm.policy;
    const llm = S.settings.llm || {};

    const g = group('What the assistant can reach',
      'These limits live in config.py and are enforced on the server. Nothing ' +
      'you or the model types in the chat can widen them.');

    const patterns = (title, list, tone) => {
      const wrap = el('div', 'pattern-row');
      wrap.appendChild(el('b', '', title));
      const chips = el('div', 'pattern-list');
      list.forEach(p => chips.appendChild(el('code', tone, p)));
      wrap.appendChild(chips);
      return wrap;
    };
    g.appendChild(patterns('Files it may read', policy.read_allow, 'allow'));
    g.appendChild(patterns('Files it can never read', policy.read_deny, 'deny'));
    g.appendChild(patterns('The only place it may write', [policy.write_root], 'allow'));
    g.appendChild(row('Files currently visible to it', '',
      el('span', 'mono', String(policy.readable_files))));

    const inspect = button('Read the same files it can', 'btn sm', sourceViewer);
    g.appendChild(row('Verify for yourself',
      'Opens exactly the file list the assistant is given', inspect));

    const d = group('What leaves this machine',
      'Only your chat messages and the source files listed above are sent, and ' +
      'only to the provider you chose.');
    d.appendChild(row('Include your annotations in prompts',
      'Off by default. Turning this on sends label data to the provider.',
      toggle(llm.share_annotation_data,
             v => State.updateSettings({ llm: { share_annotation_data: v } }))));
    d.appendChild(row('Include absolute file paths',
      'Off by default. Paths often contain your name.',
      toggle(llm.share_file_paths,
             v => State.updateSettings({ llm: { share_file_paths: v } }))));
    panel.appendChild(note(
      'API keys, your images, your text documents, your annotation files and ' +
      'the contents of <code>data/</code> are never sent, whatever these ' +
      'switches say — they are on the deny list, which wins over everything else.',
      'good', 'i-lock'));

    const b = group('Backups',
      'Taken automatically whenever a variant is made permanent.');
    const backups = S.boot.llm.backups || [];
    if (!backups.length) b.appendChild(el('p', 'empty', 'No backups yet.'));
    backups.forEach(entry => {
      b.appendChild(row(entry.name || entry.variant,
        `${entry.at} · ${entry.files.length} file${entry.files.length === 1 ? '' : 's'}`,
        button('Restore', 'btn sm', async () => {
          if (!confirm('Put the default annotator back to this snapshot?')) return;
          const res = await API.post(`/api/llm/backups/${entry.id}/restore`, {});
          UI.toast(res.ok ? 'Restored. Reload the page.' : res.error, res.ok ? 'good' : 'bad');
        })));
    });
  }

  async function sourceViewer(path) {
    const { modal, body } = shell({
      title: 'Source the assistant can read',
      subtitle: 'This is the exact allow list, resolved on the server.',
      width: 'wide',
    });
    const res = await API.get('/api/llm/source');
    const wrap = el('div');
    wrap.style.cssText = 'display:grid;grid-template-columns:230px 1fr;gap:12px;height:56vh';
    const list = el('div', 'picker-list');
    const viewer = el('pre', 'diff');
    viewer.textContent = 'Pick a file.';
    res.files.forEach(f => {
      const r = el('button', 'picker-row');
      r.appendChild(icon('i-code'));
      r.appendChild(el('span', '', f));
      r.onclick = async () => {
        const one = await API.get('/api/llm/source?path=' + encodeURIComponent(f));
        viewer.textContent = one.content;
      };
      list.appendChild(r);
    });
    wrap.appendChild(list);
    wrap.appendChild(viewer);
    body.appendChild(wrap);
    modal.appendChild(foot(el('span', 'grow'),
      button('Back to settings', 'btn', () => { close(); settings('security'); })));
    open(modal);
  }

  /* ══ export ═════════════════════════════════════════════════════════ */

  function exporter() {
    const kinds = new Set(S.project.kinds);
    let chosen = S.settings.default_export;
    const usable = Object.entries(S.boot.formats)
      .filter(([, v]) => v.kinds.some(k => kinds.has(k)));
    if (!usable.find(([k]) => k === chosen)) chosen = usable[0][0];

    const { modal, body } = shell({
      title: 'Export annotations',
      subtitle: `${S.progress.shapes} shapes across ${S.progress.labeled} items.`,
    });

    const grid = el('div', 'fmt-list');
    const paint = () => Array.from(grid.children).forEach(node =>
      node.classList.toggle('is-on', node.dataset.fmt === chosen));
    usable.forEach(([key, spec]) => {
      const b = el('button', 'fmt');
      b.dataset.fmt = key;
      const text = el('div');
      text.appendChild(el('b', '', spec.label.replace(/\s*\(\.[a-z]+\)$/, '')));
      text.appendChild(el('span', '', spec.ext === 'dir' ? 'folder → zip' : spec.ext));
      b.appendChild(text);
      b.onclick = () => { chosen = key; paint(); };
      grid.appendChild(b);
    });
    body.appendChild(grid);
    paint();

    const opts = el('div', 'group');
    opts.style.marginTop = '18px';
    let scope = 'all';
    opts.appendChild(row('What to include', '', picker(
      [['all', 'Every item'], ['labeled', 'Only items with shapes'],
       ['current', 'Just this item']], scope, v => { scope = v; })));
    let includeEmpty = S.settings.export_include_unlabeled;
    opts.appendChild(row('Write empty files for unlabelled items',
      'YOLO training normally wants these',
      toggle(includeEmpty, v => { includeEmpty = v; })));
    body.appendChild(opts);

    const result = el('div');
    body.appendChild(result);

    const go = button('Export', 'btn btn-solid', async () => {
      go.disabled = true; go.textContent = 'Working…';
      try {
        const res = await API.post(`/api/projects/${S.project.id}/export`, {
          format: chosen, scope, item: S.item && S.item.id, include_unlabeled: includeEmpty,
        });
        result.textContent = '';
        const stats = Object.entries(res.stats).map(([k, v]) => `${v} ${k}`).join(', ');
        const done = note(
          `<b>${res.file}</b><br>${stats} · ${(res.size / 1024).toFixed(0)} KB`,
          'good', 'i-check');
        result.appendChild(done);
        const dl = el('a', 'btn btn-solid');
        dl.href = API.downloadURL(res.path);
        dl.download = res.file;
        dl.textContent = 'Download';
        dl.style.marginTop = '10px';
        result.appendChild(dl);
        const reveal = button('Open the exports folder', 'btn btn-quiet',
          () => API.get('/api/reveal'));
        reveal.style.marginLeft = '6px';
        result.appendChild(reveal);
      } catch (err) {
        result.textContent = '';
        result.appendChild(note(err.message, 'warn'));
      }
      go.disabled = false; go.textContent = 'Export';
    });

    modal.appendChild(foot(button('Cancel', 'btn btn-quiet', close), el('span', 'grow'), go));
    open(modal);
  }

  /* ══ import ═════════════════════════════════════════════════════════ */

  function importer() {
    let fmt = 'yolo';
    let path = S.project.source;
    const { modal, body } = shell({
      title: 'Import annotations',
      subtitle: 'Matches label files to your items by filename, ignoring folder layout.',
    });

    const grid = el('div', 'fmt-list');
    const options = [['yolo', 'YOLO', 'folder of .txt'], ['coco', 'COCO', 'one .json'],
                     ['voc', 'Pascal VOC', 'folder of .xml'],
                     ['tessera', 'Tessera native', 'one .json']];
    const paint = () => Array.from(grid.children).forEach(n =>
      n.classList.toggle('is-on', n.dataset.fmt === fmt));
    options.forEach(([key, label, hint]) => {
      const b = el('button', 'fmt');
      b.dataset.fmt = key;
      const t = el('div');
      t.appendChild(el('b', '', label));
      t.appendChild(el('span', '', hint));
      b.appendChild(t);
      b.onclick = () => { fmt = key; paint(); };
      grid.appendChild(b);
    });
    body.appendChild(grid);
    paint();

    const pathField = el('label', 'field');
    pathField.style.marginTop = '16px';
    pathField.appendChild(el('span', '', 'Folder or file to read'));
    const pathInput = el('input');
    pathInput.type = 'text';
    pathInput.value = path;
    pathField.appendChild(pathInput);
    body.appendChild(pathField);

    let replace = true;
    body.appendChild(row('Replace existing shapes',
      'Off adds the imported shapes alongside what is already there',
      toggle(replace, v => { replace = v; })));

    body.appendChild(note(
      'YOLO files hold fractions of the image size, so Tessera needs each ' +
      "image's dimensions. Anything it has not opened yet is skipped and " +
      'listed for you.', '', 'i-warn'));

    const result = el('div');
    body.appendChild(result);

    const go = button('Import', 'btn btn-solid', async () => {
      go.disabled = true; go.textContent = 'Reading…';
      try {
        const res = await API.post(`/api/projects/${S.project.id}/import`, {
          format: fmt, path: pathInput.value.trim(), replace,
        });
        S.project = res.project;
        result.textContent = '';
        result.appendChild(note(
          `Matched ${res.files} files and added ${res.shapes} shapes.` +
          (res.skipped_count ? `<br>Skipped ${res.skipped_count}: ` +
            res.skipped.slice(0, 6).join(', ') : ''),
          res.files ? 'good' : 'warn', res.files ? 'i-check' : 'i-warn'));
        State.emit('classes');
        State.loadItem(S.index);
      } catch (err) {
        result.textContent = '';
        result.appendChild(note(err.message, 'warn'));
      }
      go.disabled = false; go.textContent = 'Import';
    });

    modal.appendChild(foot(button('Cancel', 'btn btn-quiet', close), el('span', 'grow'), go));
    open(modal);
  }

  /* ══ shortcuts ══════════════════════════════════════════════════════ */

  function shortcuts() {
    const { modal, body } = shell({
      title: 'Keyboard',
      subtitle: 'Labelling gets fast once your left hand stays on the keys.',
    });
    const keys = el('div', 'keys');
    Object.entries(S.boot.shortcuts).forEach(([key, label]) => {
      const r = el('div', 'key-row');
      r.appendChild(el('kbd', '', key));
      r.appendChild(el('span', '', label));
      keys.appendChild(r);
    });
    body.appendChild(keys);
    body.appendChild(note(
      'Hold <b>Space</b> or the middle mouse button to pan. Scroll to zoom ' +
      'where the pointer is. <b>Shift</b> while drawing a box makes it square.',
      '', 'i-keyboard'));
    modal.appendChild(foot(el('span', 'grow'), button('Close', 'btn btn-solid', close)));
    open(modal);
  }

  /* ══ models ═════════════════════════════════════════════════════════ */

  async function models() {
    const { modal, body } = shell({
      title: 'Models',
      subtitle: 'Detection and outlining models run on this computer. Each is ' +
                'downloaded once, from its publisher, only when you ask.',
      width: 'wide',
    });
    const list = el('div', 'group');
    body.appendChild(list);
    const status = el('p', 'empty');
    status.style.marginTop = '10px';
    body.appendChild(status);
    let poll = null;

    const mb = (n) => n >= 1 << 30 ? (n / (1 << 30)).toFixed(1) + ' GB'
                                   : Math.max(1, Math.round(n / (1 << 20))) + ' MB';

    async function render() {
      let res;
      try { res = await API.get('/api/models'); } catch (err) {
        status.textContent = err.message; return;
      }
      list.textContent = '';
      res.models.forEach(m => {
        const control = m.installed
          ? el('span', 'tag good', 'Installed')
          : button(`Download · ${mb(m.bytes)}`, 'btn btn-quiet sm', () => fetchModels([m.id]));
        list.appendChild(row(m.name + (m.recommended ? '' : ' (optional)'), m.role, control));
      });
      const missing = res.models.filter(m => m.recommended && !m.installed);
      status.textContent = `Stored in ${res.folder}. ` + (missing.length
        ? `${missing.length} recommended model${missing.length === 1 ? ' is' : 's are'} not installed yet.`
        : 'Everything recommended is installed.');
      getAll.hidden = !missing.length;
      getAll.onclick = () => fetchModels(missing.map(m => m.id));
      S.boot.autolabel = { ...(S.boot.autolabel || {}), ...res.autolabel };
    }

    async function fetchModels(ids) {
      try {
        const res = await API.post('/api/models/fetch', { models: ids });
        follow(res.job.id);
      } catch (err) { UI.toast(err.message, 'bad'); }
    }

    function follow(id) {
      clearInterval(poll);
      getAll.disabled = true;
      poll = setInterval(async () => {
        let job;
        try { job = (await API.get(`/api/jobs/${id}`)).job; } catch { clearInterval(poll); return; }
        status.textContent = job.message;
        if (job.state !== 'running') {
          clearInterval(poll);
          getAll.disabled = false;
          if (job.state === 'failed') UI.toast('Download failed: ' + job.error, 'bad');
          else if (job.state === 'done') UI.toast('Models installed.', 'good');
          render();
        }
      }, 800);
    }

    const getAll = button('Download recommended', 'btn btn-solid', () => {});
    getAll.hidden = true;
    modal.appendChild(foot(el('span', 'grow'), button('Close', 'btn btn-quiet', close), getAll));
    onClose = () => clearInterval(poll);
    open(modal);
    render();
    try {
      const running = (await API.get('/api/jobs')).jobs.find(j => j.kind === 'models' && j.state === 'running');
      if (running) follow(running.id);
    } catch { /* none */ }
  }

  return { projects, newProject, settings, exporter, importer, shortcuts,
           sourceViewer, close, open, shell, foot, note, row, toggle, picker,
           slider, button, models };
})();
