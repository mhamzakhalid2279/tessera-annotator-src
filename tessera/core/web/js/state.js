/* Single source of truth.

   Everything the app knows lives on `S`. Mutations go through the helpers here
   so undo, autosave and the dirty indicator can never fall out of step with
   what is on screen. Views subscribe with State.on(event, fn). */

const State = (() => {

  const S = {
    boot: null,
    settings: {},
    project: null,
    items: [],
    index: 0,
    item: null,
    record: { shapes: [], tags: [], notes: '', status: 'todo' },
    text: '',                  // text-mode document body
    image: null,               // HTMLImageElement
    imageW: 0, imageH: 0,
    tool: 'bbox',
    activeClass: 0,
    selection: [],             // shape ids
    hidden: false,
    dirty: false,
    saving: false,
    filterUnlabeled: false,
    history: [], future: [],
    progress: { total: 0, labeled: 0, shapes: 0, per_class: {} },
  };

  const listeners = {};
  const on = (event, fn) => (listeners[event] = listeners[event] || []).push(fn);
  const emit = (event, payload) => (listeners[event] || []).forEach(fn => fn(payload));

  /* ── classes ─────────────────────────────────────────────────────────── */

  const classes = () => (S.project && S.project.classes) || [];
  const classByName = (name) => classes().find(c => c.name === name);
  const colorFor = (name) => {
    const c = classByName(name);
    if (c) return c.color;
    return '#8792A5';
  };

  async function addClass(name) {
    name = (name || '').trim();
    if (!name) return null;
    if (classByName(name)) return classByName(name);
    const palette = S.boot.palette;
    const list = classes().concat([{
      name, color: palette[classes().length % palette.length], group: 'object',
    }]);
    await saveClasses(list);
    return classByName(name);
  }

  async function saveClasses(list) {
    const res = await API.post(`/api/projects/${S.project.id}`, { classes: list });
    S.project = res.project;
    emit('classes');
    return res.project;
  }

  async function removeClass(name) {
    await saveClasses(classes().filter(c => c.name !== name));
  }

  /* ── history ─────────────────────────────────────────────────────────── */

  const snapshot = () => JSON.stringify(S.record.shapes);

  /* `baseline` is the document as it stood after the last commit. Callers
     mutate first and commit afterwards, so history has to be given the state
     from *before* the mutation — pushing the current state would make the
     first undo a no-op and every later one land a step behind. */
  let baseline = '[]';

  function resetHistory() {
    S.history.length = 0;
    S.future.length = 0;
    baseline = snapshot();
  }

  function commit(label) {
    S.history.push({ label, shapes: baseline });
    if (S.history.length > (S.settings.undo_depth || 200)) S.history.shift();
    baseline = snapshot();
    S.future.length = 0;
    markDirty();
  }

  function undo() {
    if (!S.history.length) return false;
    const entry = S.history.pop();
    S.future.push({ label: entry.label, shapes: baseline });
    S.record.shapes = JSON.parse(entry.shapes);
    baseline = entry.shapes;
    pruneSelection();
    markDirty();
    emit('shapes');
    return entry.label;
  }

  function redo() {
    if (!S.future.length) return false;
    const entry = S.future.pop();
    S.history.push({ label: entry.label, shapes: baseline });
    S.record.shapes = JSON.parse(entry.shapes);
    baseline = entry.shapes;
    pruneSelection();
    markDirty();
    emit('shapes');
    return entry.label;
  }

  /* ── shapes ──────────────────────────────────────────────────────────── */

  const newId = () => Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
  const shapes = () => S.record.shapes;
  const shapeById = (id) => S.record.shapes.find(s => s.id === id);
  const selected = () => S.selection.map(shapeById).filter(Boolean);

  function addShape(shape) {
    shape.id = shape.id || newId();
    shape.meta = shape.meta || { created: Date.now(), source: 'manual' };
    shape.attrs = shape.attrs || {};
    S.record.shapes.push(shape);
    commit('draw');
    emit('shapes');
    return shape;
  }

  function removeShapes(ids) {
    const set = new Set(ids);
    S.record.shapes = S.record.shapes.filter(s => !set.has(s.id));
    S.selection = S.selection.filter(id => !set.has(id));
    commit('delete');
    emit('shapes');
    emit('selection');
  }

  function select(ids, additive) {
    const next = additive ? Array.from(new Set(S.selection.concat(ids))) : ids.slice();
    S.selection = next;
    emit('selection');
  }

  function pruneSelection() {
    const live = new Set(S.record.shapes.map(s => s.id));
    S.selection = S.selection.filter(id => live.has(id));
    emit('selection');
  }

  function relabel(ids, name) {
    ids.map(shapeById).filter(Boolean).forEach(s => { s.label = name; });
    commit('relabel');
    emit('shapes');
  }

  function duplicate() {
    const copies = selected().map(s => {
      const clone = JSON.parse(JSON.stringify(s));
      clone.id = newId();
      clone.points = (clone.points || []).map(([x, y]) => [x + 12, y + 12]);
      return clone;
    });
    if (!copies.length) return;
    S.record.shapes.push(...copies);
    S.selection = copies.map(c => c.id);
    commit('duplicate');
    emit('shapes'); emit('selection');
  }

  /* ── saving ──────────────────────────────────────────────────────────── */

  let saveTimer = null;

  function markDirty() {
    S.dirty = true;
    emit('dirty');
    if (!S.settings.autosave) return;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, S.settings.autosave_debounce_ms || 700);
  }

  async function save() {
    if (!S.project || !S.item || S.saving) return;
    clearTimeout(saveTimer);
    S.saving = true; emit('dirty');
    try {
      const res = await API.post(
        `/api/projects/${S.project.id}/ann/${S.item.id}`, {
          shapes: S.record.shapes, tags: S.record.tags,
          notes: S.record.notes, status: S.record.shapes.length ? 'done' : 'todo',
        });
      S.record.status = res.record.status;
      S.progress = res.progress;
      S.dirty = false;
      emit('progress');
    } catch (err) {
      emit('error', `Could not save: ${err.message}`);
    } finally {
      S.saving = false; emit('dirty');
    }
  }

  /* ── project + item lifecycle ────────────────────────────────────────── */

  async function openProject(pid) {
    const res = await API.get(`/api/projects/${pid}`);
    S.project = res.project;
    S.items = res.items;
    S.progress = res.progress;
    S.index = Math.min(res.project.cursor || 0, Math.max(0, res.items.length - 1));
    emit('project');
    await loadItem(S.index);
  }

  async function loadItem(index) {
    if (!S.items.length) return;
    if (S.dirty) await save();
    S.index = Geom.clamp(index, 0, S.items.length - 1);
    const item = S.items[S.index];
    S.item = item;
    S.selection = [];
    S.image = null; S.text = '';
    S.imageW = item.w || 0; S.imageH = item.h || 0;

    const ann = await API.get(`/api/projects/${S.project.id}/ann/${item.id}`);
    S.record = ann.record;
    resetHistory();
    if (S.settings.copy_forward && !S.record.shapes.length && lastShapes.length) {
      S.record.shapes = JSON.parse(JSON.stringify(lastShapes));
      markDirty();
    }

    emit('item');
    emit('shapes');

    if (item.kind === 'image') {
      const img = new Image();
      img.decoding = 'async';
      img.onload = () => {
        S.image = img; S.imageW = img.naturalWidth; S.imageH = img.naturalHeight;
        item.w = S.imageW; item.h = S.imageH;
        emit('media');
      };
      img.onerror = () => emit('error', `Could not open ${item.name}.`);
      img.src = API.mediaURL(S.project.id, item.id);
    } else {
      try {
        const res = await API.get(`/api/projects/${S.project.id}/text/${item.id}`);
        S.text = res.text;
      } catch (err) { emit('error', err.message); }
      emit('media');
    }

    API.post(`/api/projects/${S.project.id}`, { cursor: S.index }).catch(() => {});
  }

  let lastShapes = [];
  on('item', () => { lastShapes = JSON.parse(JSON.stringify(S.record.shapes || [])); });

  function step(delta) {
    let next = S.index + delta;
    if (S.filterUnlabeled) {
      const done = new Set(S.progress.labeled_ids || []);
      while (next >= 0 && next < S.items.length && done.has(S.items[next].id)) next += delta;
    }
    if (next < 0 || next >= S.items.length) {
      emit('error', S.filterUnlabeled
        ? 'Nothing left unlabelled in that direction.'
        : (delta > 0 ? 'That was the last item.' : 'That was the first item.'));
      return;
    }
    loadItem(next);
  }

  async function updateSettings(patch) {
    const res = await API.post('/api/settings', patch);
    S.settings = res.settings;
    emit('settings');
    return res.settings;
  }

  return { S, on, emit, resetHistory, classes, classByName, colorFor, addClass, saveClasses,
           removeClass, commit, undo, redo, shapes, shapeById, selected,
           addShape, removeShapes, select, relabel, duplicate, markDirty, save,
           openProject, loadItem, step, updateSettings, newId };
})();
