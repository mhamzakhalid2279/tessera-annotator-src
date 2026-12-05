/* Auto-annotation.

   Type a word, pick how much of the project to cover, and a detector writes
   the annotations. A second pass tightens what it produced.

   The whole module is built around one idea: the work happens on the server
   and takes minutes, so the dialog is a view onto a job rather than a thing
   that owns it. Close it and the run carries on; the pill in the status bar
   keeps counting, and reopening shows the same job still going. */

const AutoLabel = (() => {
  const S = State.S;
  const { el, icon, button, $ } = UI;

  let poller = null;
  let watched = [];              // job ids we are following
  let lastSummary = null;

  const caps = () => S.boot.autolabel || { ready: false, vocabulary: 'none', detectors: [] };

  /* ── job polling ───────────────────────────────────────────────────────
     One timer for every job, started when a run begins and stopped when
     nothing is left running, so an idle app makes no requests. */

  function watch(jobId) {
    if (!watched.includes(jobId)) watched.push(jobId);
    if (!poller) poller = setInterval(tick, (caps().settings || {}).poll_ms || 700);
  }

  async function tick() {
    if (!watched.length) { stopPolling(); return; }
    const alive = [];
    for (const id of watched) {
      let job;
      try {
        job = (await API.get(`/api/jobs/${id}`)).job;
      } catch {
        continue;                                  // server forgot it; drop quietly
      }
      renderProgress(job);
      if (job.state === 'running') {
        alive.push(id);
        // if the run has just written to the image on screen, show it
        if (S.item && !S.dirty && job.touched.includes(S.item.id) &&
            !seen.has(S.item.id + ':' + job.id)) {
          seen.add(S.item.id + ':' + job.id);
          State.loadItem(S.index);
        }
      } else finished(job);
    }
    watched = alive;
    if (!watched.length) stopPolling();
    renderPill();
  }

  function stopPolling() {
    clearInterval(poller);
    poller = null;
    renderPill();
  }

  let running = {};
  const seen = new Set();     // item/job pairs already refreshed mid-run

  function renderProgress(job) {
    running[job.id] = job;
    const host = $('auto-progress');
    if (!host || host.dataset.job !== job.id) { renderPill(); return; }

    const pct = job.total ? Math.round((job.done / job.total) * 100) : 0;
    $('auto-bar').style.width = pct + '%';
    $('auto-count').textContent = `${job.done} / ${job.total}`;
    $('auto-message').textContent = job.message || '';
    const eta = $('auto-eta');
    eta.textContent = job.state === 'running' && job.eta > 1
      ? `about ${formatTime(job.eta)} left` : '';
    renderPill();
  }

  function formatTime(seconds) {
    if (seconds < 60) return `${Math.round(seconds)}s`;
    const m = Math.floor(seconds / 60);
    return `${m}m ${Math.round(seconds - m * 60)}s`;
  }

  /* A run creates classes on the server. Without pulling them back the browser
     keeps rendering the new shapes as unlabelled grey, which looks like the run
     failed even though it worked. */
  async function syncProject() {
    if (!S.project) return;
    try {
      const res = await API.get(`/api/projects/${S.project.id}`);
      S.project = res.project;
      S.items = res.items;
      S.progress = res.progress;
      State.emit('classes');
      State.emit('progress');
    } catch { /* project closed while the job ran */ }
  }

  async function finished(job) {
    delete running[job.id];
    lastSummary = job;

    await syncProject();
    // pull in anything the job wrote to the item on screen
    if (job.touched && S.item && job.touched.includes(S.item.id) && !S.dirty) {
      await State.loadItem(S.index);
    }

    if (job.state === 'failed') {
      UI.toast(`${job.title} failed: ${job.error}`, 'bad');
    } else if (job.state === 'cancelled') {
      UI.toast(`Stopped after ${job.done} of ${job.total} images.`);
    } else {
      UI.toast(summaryLine(job), 'good');
    }
    const host = $('auto-progress');
    if (host && host.dataset.job === job.id) showResult(job);
  }

  function summaryLine(job) {
    const r = job.result || {};
    if (job.kind === 'label') {
      const th = Object.entries(r.thresholds || {})
        .map(([w, t]) => `${w} ≥ ${t.toFixed(2)}`).join(', ');
      return `Auto-annotation done — ${r.shapes || 0} shapes across ` +
             `${(r.images || 0) - (r.empty || 0)} of ${r.images || 0} images` +
             (th ? ` (thresholds from your examples: ${th}).` : '.');
    }
    if (job.kind === 'models') return 'Models installed.';
    return `Refinement done — ${r.tightened || 0} shapes tightened across ` +
           `${r.images || 0} images` + (r.kept ? `, ${r.kept} left alone.` : '.');
  }

  /* ── the status pill ─────────────────────────────────────────────────── */

  function renderPill() {
    const pill = $('job-pill');
    if (!pill) return;
    const jobs = Object.values(running).filter(j => j.state === 'running');
    if (!jobs.length) {
      pill.hidden = true;
      return;
    }
    const job = jobs[0];
    const pct = job.total ? Math.round((job.done / job.total) * 100) : 0;
    pill.hidden = false;
    pill.style.setProperty('--pct', pct + '%');
    $('job-pill-text').textContent =
      `${job.kind === 'label' ? 'Annotating' : 'Refining'} ${job.done}/${job.total}` +
      (jobs.length > 1 ? ` (+${jobs.length - 1})` : '');
    pill.onclick = () => open(job.kind === 'label' ? 'label' : 'refine', job.id);
  }

  /* ── the dialog ──────────────────────────────────────────────────────── */

  function open(tab, followJob) {
    if (!S.project) { Screens.projects(); return; }
    const { modal, body } = Screens.shell({
      title: 'Auto-annotate',
      subtitle: 'Name what you are looking for and let a detector find it, ' +
                'then tighten the result. Everything it writes stays editable.',
      width: 'wide',
    });

    const tabs = el('div', 'tabs');
    [['label', 'Find objects'], ['refine', 'Tighten annotations']].forEach(([key, text]) => {
      const t = el('button', 'tab' + (key === tab ? ' is-on' : ''), text);
      t.onclick = () => { Screens.close(); open(key); };
      tabs.appendChild(t);
    });
    modal.insertBefore(tabs, body);

    if (!caps().ready) {
      body.appendChild(Screens.note(
        'No detection model is installed yet, so there is nothing to ' +
        'auto-annotate with. Models are downloaded once, from their publishers, ' +
        'and then everything runs offline on this computer.', 'warn'));
      modal.appendChild(Screens.foot(el('span', 'grow'),
        button('Close', 'btn btn-quiet', Screens.close),
        button('Get models', 'btn btn-solid', () => { Screens.close(); Screens.models(); })));
      Screens.open(modal);
      return;
    }

    (tab === 'refine' ? refineTab : labelTab)(body, modal, followJob);
    Screens.open(modal);
  }

  /* Shared scope picker: which images a run covers. */
  function scopeControls(host, state) {
    const total = S.items.filter(i => i.kind === 'image').length;
    const rangeRow = el('div', 'set-row');

    const choice = Screens.picker([
      ['current', 'Just the image I am on'],
      ['all', `Every image (${total})`],
      ['range', 'A numbered range'],
      ['unlabelled', 'Only images with nothing on them yet'],
    ], state.mode, v => {
      state.mode = v;
      rangeRow.hidden = v !== 'range';
      preview();
    });
    host.appendChild(Screens.row('Which images', '', choice));

    const from = el('input'); from.type = 'text'; from.value = '1';
    const to = el('input'); to.type = 'text'; to.value = String(total);
    const pair = el('div'); pair.style.cssText = 'display:flex;gap:8px;align-items:center';
    pair.appendChild(from);
    pair.appendChild(el('span', '', 'to'));
    pair.appendChild(to);
    from.onchange = to.onchange = () => {
      state.from = parseInt(from.value, 10) || 1;
      state.to = parseInt(to.value, 10) || total;
      preview();
    };
    rangeRow.appendChild((() => { const l = el('div', 'set-label');
      l.appendChild(el('b', '', 'Range')); 
      l.appendChild(el('span', '', `Image numbers, 1 to ${total}`)); return l; })());
    const holder = el('div', 'set-control'); holder.appendChild(pair);
    rangeRow.appendChild(holder);
    rangeRow.hidden = state.mode !== 'range';
    host.appendChild(rangeRow);

    const line = el('p', 'empty');
    line.style.marginTop = '4px';
    host.appendChild(line);

    async function preview() {
      const scope = buildScope(state);
      try {
        const res = await API.post(
          `/api/projects/${S.project.id}/autolabel/preview`,
          { scope, words: state.words || [] });
        state.count = res.images;
        if (state.onExamples) state.onExamples(res.examples || {});
        let text = `${res.images} image${res.images === 1 ? '' : 's'} in scope.`;
        if (res.unsupported && res.unsupported.length) {
          text += `  This install can only detect the 80 COCO classes, and ` +
                  `${res.unsupported.join(', ')} ${res.unsupported.length === 1 ? 'is' : 'are'} ` +
                  `not among them — install a YOLO-World checkpoint for open vocabulary.`;
        }
        line.textContent = text;
      } catch (err) { line.textContent = err.message; }
    }
    preview();
    return preview;
  }

  function buildScope(state) {
    if (state.mode === 'current') return { mode: 'current', item: S.item && S.item.id };
    if (state.mode === 'range') return { mode: 'range', from: state.from, to: state.to };
    return { mode: state.mode };
  }

  /* ── tab 1: find objects ─────────────────────────────────────────────── */

  function labelTab(body, modal, followJob) {
    const eng = caps().engines || { fast: true, accurate: false };
    const defaults = caps().defaults || { fast: 0.25, accurate: 0.15 };
    const state = { mode: 'all', from: 1, to: S.items.length, words: [],
                    output: (caps().settings || {}).default_mode || 'bbox',
                    engine: 'auto', replace: true, examples: true, autoT: true, small: false };
    const engineKind = () => state.engine === 'fast' ? 'fast'
      : (state.engine === 'auto' ? (eng.accurate ? 'accurate' : 'fast') : 'accurate');
    state.confidence = defaults[engineKind()];

    const wordsField = el('label', 'field');
    wordsField.appendChild(el('span', '', 'What should it look for?'));
    const words = el('input');
    words.type = 'text';
    words.placeholder = 'car        or        car, truck, person';
    words.autocomplete = 'off';
    wordsField.appendChild(words);
    body.appendChild(wordsField);

    const vocabNote = el('p', 'empty');
    vocabNote.style.margin = '-4px 0 16px';
    vocabNote.textContent = caps().vocabulary === 'open'
      ? 'Open vocabulary — any word works, not just a fixed class list.'
      : 'This install recognises the 80 COCO classes. Install a YOLO-World ' +
        'checkpoint for arbitrary words.';
    body.appendChild(vocabNote);

    let refreshPreview = () => {};
    words.oninput = () => {
      state.words = words.value.split(',').map(w => w.trim()).filter(Boolean);
      refreshPreview();
    };

    const g = el('div', 'group');
    body.appendChild(g);

    const shapeChoice = el('div', 'chip-grid');
    [['bbox', 'Boxes', 'i-box', 'Fast. What a detector gives directly.'],
     ['polygon', 'Polygons', 'i-polygon', 'Slower. Each box is traced onto the object.']]
      .forEach(([key, label, glyph, hint]) => {
        const chip = el('button', 'chip-toggle' + (state.output === key ? ' is-on' : ''));
        chip.appendChild(icon(glyph));
        chip.appendChild(el('span', '', label));
        chip.dataset.tip = hint;
        chip.onclick = () => {
          state.output = key;
          Array.from(shapeChoice.children).forEach(c =>
            c.classList.toggle('is-on', c === chip));
        };
        shapeChoice.appendChild(chip);
      });
    g.appendChild(Screens.row('Write them as',
      caps().outlines === 'sam' ? 'Polygons are traced with SAM 2' : '', shapeChoice));
    g.querySelector('.set-control').classList.add('auto');

    /* Engine. Fast reads ~1 image a second and is strong on everyday photos;
       Accurate is several times slower and far stronger on unusual objects,
       aerial views and anything you show it by example. */
    const engines = [['auto', 'Auto'], ['fast', 'Fast']];
    if (eng.accurate) engines.push(['accurate', 'Accurate']);
    if (eng.accurate && eng.fast) engines.push(['both', 'Both']);
    let confRow;
    const engineHint = {
      auto: eng.accurate ? 'Uses the accurate engine' : 'Uses the fast engine',
      fast: `YOLO-World${eng.world_model ? ' (' + eng.world_model.replace(/\.pt$/, '') + ')' : ''}` +
            ' — about a second per image',
      accurate: 'OWLv2 — slower, much better on unusual objects and aerial views',
      both: 'Runs both and keeps what they agree on — slowest, most thorough',
    };
    const engineLine = el('span', '', engineHint.auto);
    const enginePick = Screens.picker(engines, state.engine, v => {
      state.engine = v;
      engineLine.textContent = engineHint[v];
      state.confidence = defaults[engineKind()];
      const fresh = confSlider();
      confRow.querySelector('.set-control').replaceChildren(fresh);
    });
    const engineRow = Screens.row('Engine', '', enginePick);
    engineRow.querySelector('.set-label span') ?
      engineRow.querySelector('.set-label span').replaceWith(engineLine) :
      engineRow.querySelector('.set-label').appendChild(engineLine);
    g.appendChild(engineRow);
    if (!eng.accurate) {
      const get = button('Get the accurate engine', 'btn btn-quiet sm',
        () => { Screens.close(); Screens.models(); });
      const line = el('div', 'set-row');
      line.appendChild(el('div', 'set-label'));
      const hold = el('div', 'set-control'); hold.appendChild(get);
      line.appendChild(hold);
      g.appendChild(line);
    }

    /* Learning from boxes you drew. The preview call reports how many exist. */
    const exLine = el('span', '', 'Draw a box or two by hand first, then run.');
    const exRow = Screens.row('Learn from my boxes', '',
      Screens.toggle(state.examples, v => { state.examples = v; }));
    exRow.querySelector('.set-label span') ?
      exRow.querySelector('.set-label span').replaceWith(exLine) :
      exRow.querySelector('.set-label').appendChild(exLine);
    g.appendChild(exRow);

    /* Small objects: read the image as 768 px tiles. Drone imagery: mAP .33 -> .42,
       about 3x slower; it hurts large objects, so it is opt-in. */
    g.appendChild(Screens.row('Small objects',
      'Look closer, tile by tile. About 3× slower — for drone or crowded shots.',
      Screens.toggle(state.small, v => { state.small = v; })));
    state.onExamples = (counts) => {
      const parts = Object.entries(counts).map(([w, n]) => `${n} “${w}”`);
      exLine.textContent = parts.length
        ? `Uses your ${parts.join(', ')} box${parts.length === 1 && Object.values(counts)[0] === 1 ? '' : 'es'} ` +
          'to choose the threshold for each class' +
          (engineKind() === 'fast' ? '.' : ', and as examples to find more like them.')
        : 'No hand-drawn boxes of these classes yet. Draw one or two, and it ' +
          'will find more like them and set the threshold for you.';
    };

    const confSlider = () => Screens.slider(state.confidence, 0.02, 0.9, 0.01,
      v => { state.confidence = v; }, v => v.toFixed(2));
    confRow = Screens.row('Confidence',
      'Lower finds more, and more mistakes. Classes with your own examples ' +
      'get their threshold from them instead.', confSlider());
    g.appendChild(confRow);
    g.appendChild(Screens.row('Replace earlier auto annotations',
      'Anything you drew by hand is always kept',
      Screens.toggle(state.replace, v => { state.replace = v; })));

    refreshPreview = scopeControls(g, state);

    const progress = progressPanel();
    body.appendChild(progress);

    const start = button('Start', 'btn btn-solid', async () => {
      state.words = words.value.split(',').map(w => w.trim()).filter(Boolean);
      if (!state.words.length) { UI.toast('Type at least one class name.', 'bad'); return; }
      start.disabled = true;
      try {
        const kind = engineKind();
        const detect = { engine: state.engine, small_objects: !!state.small };
        detect[kind === 'fast' ? 'confidence' : 'owl_confidence'] = state.confidence;
        const res = await API.post(`/api/projects/${S.project.id}/autolabel`, {
          words: state.words, scope: buildScope(state), mode: state.output,
          replace: state.replace, detect,
          use_examples: state.examples, auto_threshold: state.autoT,
        });
        if (!res.ok) throw new Error(res.error);
        beginTracking(res.job, progress, start);
      } catch (err) {
        start.disabled = false;
        UI.toast(err.message, 'bad');
      }
    });

    modal.appendChild(Screens.foot(
      button('Clear auto annotations', 'btn btn-danger', async () => {
        if (!confirm('Remove every machine-made shape in this scope?\n\n' +
                     'Anything you drew by hand is kept.')) return;
        const res = await API.post(`/api/projects/${S.project.id}/autolabel/clear`,
                                   { scope: buildScope(state) });
        S.progress = res.progress;
        State.emit('progress');
        await State.loadItem(S.index);
        UI.toast(`Removed ${res.removed} shapes from ${res.images} images.`, 'good');
      }),
      el('span', 'grow'),
      button('Close', 'btn btn-quiet', Screens.close), start));

    if (followJob) attachTo(followJob, progress, start);
  }

  /* ── tab 2: tighten ──────────────────────────────────────────────────── */

  function refineTab(body, modal, followJob) {
    const state = { mode: 'all', from: 1, to: S.items.length,
                    onlyAuto: true, keepBoxes: true, minIou: 0.35 };

    body.appendChild(Screens.note(
      'This runs in the background. Close the dialog and carry on labelling — ' +
      'the status bar keeps the count and you will be told when it finishes.',
      '', 'i-refresh'));

    const g = el('div', 'group');
    g.style.marginTop = '18px';
    body.appendChild(g);

    g.appendChild(Screens.row('Only machine-made shapes',
      'Off also tightens shapes you drew yourself',
      Screens.toggle(state.onlyAuto, v => { state.onlyAuto = v; })));
    g.appendChild(Screens.row('Keep boxes as boxes',
      'Off converts each box into a polygon traced onto the object, which is ' +
      'tighter than any box can be',
      Screens.toggle(state.keepBoxes, v => { state.keepBoxes = v; })));
    g.appendChild(Screens.row('Accept a change when it still overlaps this much',
      'A result that agrees less than this has found a different object, so ' +
      'the original is kept instead',
      Screens.slider(state.minIou, 0.1, 0.9, 0.05,
        v => { state.minIou = v; }, v => v.toFixed(2))));

    scopeControls(g, state);

    body.appendChild(Screens.note(
      'Tightening helps most when boxes are loose. Measured against ground ' +
      'truth: a box 10% too large gained about +0.12 IoU, one 45% too large ' +
      '+0.29, while an already-perfect box lost about 0.17. Polygons improved ' +
      'in every case tested.', ''));

    const progress = progressPanel();
    body.appendChild(progress);

    const start = button('Start refining', 'btn btn-solid', async () => {
      start.disabled = true;
      try {
        const res = await API.post(`/api/projects/${S.project.id}/autorefine`, {
          scope: buildScope(state), only_auto: state.onlyAuto,
          keep_boxes: state.keepBoxes, min_iou: state.minIou,
        });
        if (!res.ok) throw new Error(res.error);
        beginTracking(res.job, progress, start);
      } catch (err) {
        start.disabled = false;
        UI.toast(err.message, 'bad');
      }
    });

    modal.appendChild(Screens.foot(el('span', 'grow'),
      button('Close', 'btn btn-quiet', Screens.close), start));

    if (followJob) attachTo(followJob, progress, start);
  }

  /* ── progress panel, shared by both tabs ─────────────────────────────── */

  function progressPanel() {
    const wrap = el('div', 'job-panel');
    wrap.id = 'auto-progress';
    wrap.hidden = true;
    const head = el('div', 'job-head');
    head.appendChild(el('span', 'mono', '')).id = 'auto-count';
    const eta = el('span', 'job-eta'); eta.id = 'auto-eta';
    head.appendChild(eta);
    wrap.appendChild(head);
    const track = el('div', 'job-track');
    const bar = el('i'); bar.id = 'auto-bar';
    track.appendChild(bar);
    wrap.appendChild(track);
    const msg = el('p', 'job-message'); msg.id = 'auto-message';
    wrap.appendChild(msg);
    const acts = el('div', 'job-acts'); acts.id = 'auto-acts';
    wrap.appendChild(acts);
    return wrap;
  }

  function beginTracking(job, panel, startButton) {
    panel.hidden = false;
    panel.dataset.job = job.id;
    startButton.disabled = true;
    startButton.textContent = 'Running…';
    $('auto-acts').textContent = '';
    $('auto-acts').appendChild(button('Stop', 'btn btn-danger sm', async () => {
      await API.post(`/api/jobs/${job.id}/cancel`, {});
    }));
    $('auto-acts').appendChild(el('span', 'job-hint',
      'You can close this window — the run carries on.'));
    renderProgress(job);
    watch(job.id);
    syncProject();          // classes exist from the moment the run starts
  }

  async function attachTo(jobId, panel, startButton) {
    try {
      const job = (await API.get(`/api/jobs/${jobId}`)).job;
      if (job.state === 'running') beginTracking(job, panel, startButton);
      else { panel.hidden = false; panel.dataset.job = job.id; showResult(job); }
    } catch { /* gone */ }
  }

  function showResult(job) {
    const panel = $('auto-progress');
    if (!panel) return;
    panel.hidden = false;
    $('auto-bar').style.width = '100%';
    $('auto-bar').className = job.state === 'done' ? 'is-done'
                            : job.state === 'failed' ? 'is-bad' : '';
    $('auto-count').textContent = `${job.done} / ${job.total}`;
    $('auto-eta').textContent = formatTime(job.elapsed);
    $('auto-message').textContent = job.state === 'failed'
      ? job.error : summaryLine(job);

    const acts = $('auto-acts');
    acts.textContent = '';
    const restart = Array.from(document.querySelectorAll('.modal-foot .btn-solid'))[0];
    if (restart) { restart.disabled = false; restart.textContent =
      job.kind === 'label' ? 'Start' : 'Start refining'; }

    if (job.kind === 'label' && job.state === 'done' && (job.result || {}).shapes) {
      acts.appendChild(button('Tighten these now', 'btn btn-solid sm', () => {
        Screens.close();
        open('refine');
      }));
    }
    acts.appendChild(button('Review the first result', 'btn sm', async () => {
      const first = (job.touched || [])[0];
      const at = S.items.findIndex(i => i.id === first);
      if (at >= 0) { Screens.close(); await State.loadItem(at); }
    }));
  }

  /* Pick up runs that were already going when the page loaded. */
  async function resume() {
    try {
      const res = await API.get(`/api/jobs?project=${encodeURIComponent(S.project.id)}`);
      res.jobs.filter(j => j.state === 'running').forEach(j => {
        running[j.id] = j;
        watch(j.id);
      });
      renderPill();
    } catch { /* nothing running */ }
  }

  return { open, resume, renderPill };
})();
