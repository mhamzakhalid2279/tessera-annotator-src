/* The assistant panel.

   Two modes. Ask answers questions about using the tool. Build reads the app's
   own source and proposes a change, which arrives here as a card with a diff
   per file. Nothing is written until you press Apply, and what gets written
   goes into a variant folder — the default annotator is never edited from here.

   The panel never sends your images, annotations or paths. That is enforced on
   the server, not by this file; this file just tells you so. */

const Assistant = (() => {
  const S = State.S;
  const { el, icon, button, $ } = UI;

  let mode = 'guide';
  let history = [];
  let busy = false;
  let variantId = null;

  function init() {
    $('assistant-close').onclick = () => toggle(false);
    $('assistant-send').onclick = send;
    $('assistant-policy').onclick = () => Screens.sourceViewer();

    document.querySelectorAll('.seg').forEach(btn => {
      btn.onclick = () => setMode(btn.dataset.mode);
    });

    const input = $('assistant-input');
    input.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); send(); }
    });
    input.addEventListener('input', () => {
      input.style.height = 'auto';
      input.style.height = Math.min(input.scrollHeight, 150) + 'px';
    });

    setMode('guide');
    greet();
  }

  function setMode(next) {
    mode = next;
    document.querySelectorAll('.seg').forEach(b =>
      b.classList.toggle('is-on', b.dataset.mode === next));
    $('assistant-input').placeholder = next === 'build'
      ? 'Describe the change — "make the label text bigger", "add a confidence slider"…'
      : 'Ask how to do something…';
    $('assistant-guard-text').textContent = next === 'build'
      ? 'It reads this app\'s own source to write the change. It cannot read your images, annotations, keys or file paths.'
      : 'The assistant cannot see your images, annotations or file paths.';
    updateFoot();
  }

  function updateFoot() {
    const llm = S.settings.llm || {};
    const spec = (S.boot.llm.providers || {})[llm.provider] || {};
    const key = (S.boot.llm.keys || {})[llm.provider] || {};
    const active = S.settings.active_variant;
    const badge = $('variant-badge');
    if (active) {
      const v = (S.boot.llm.variants || []).find(x => x.id === active);
      badge.hidden = false;
      badge.textContent = v ? v.name : active;
    } else badge.hidden = true;

    if (spec.needs_key && !key.set) {
      $('assistant-foot').innerHTML =
        `No API key for ${spec.label || llm.provider}. <b>Settings → Assistant</b> to add one.`;
    } else {
      $('assistant-foot').textContent =
        `${spec.label || llm.provider} · ${llm.model || (spec.models || [])[0] || ''}`;
    }
  }

  function toggle(force) {
    const panel = $('assistant');
    const show = force === undefined ? panel.hidden : force;
    panel.hidden = !show;
    $('btn-assistant').classList.toggle('is-on', show);
    Canvas.resize();                       // the stage just changed width
    if (show) { updateFoot(); $('assistant-input').focus(); }
  }

  /* ── log rendering ───────────────────────────────────────────────────── */

  function line(who, cls) {
    const msg = el('div', 'msg ' + (cls || ''));
    msg.appendChild(el('div', 'msg-who', who));
    const body = el('div', 'msg-body');
    msg.appendChild(body);
    $('assistant-log').appendChild(msg);
    $('assistant-log').scrollTop = 1e9;
    return { msg, body };
  }

  function greet() {
    const { body } = line('Assistant');
    body.textContent =
      'Ask me how to do something in Tessera — which shape type fits your task, ' +
      'how to set up classes, which export your training script expects.\n\n' +
      'Switch to Build and I will change the app itself: the layout, the colours, ' +
      'the tools, the export formats. Every change is staged in a variant you ' +
      'review and can undo.';
  }

  /* Light markdown: fenced code, inline code, bold. Nothing is injected as
     raw HTML — every fragment is built as a text node. */
  function renderText(host, text) {
    host.textContent = '';
    const parts = text.split(/```/);
    parts.forEach((part, i) => {
      if (i % 2) {
        const pre = el('pre');
        pre.textContent = part.replace(/^\w+\n/, '');
        host.appendChild(pre);
      } else {
        part.split(/(`[^`]+`|\*\*[^*]+\*\*)/).forEach(chunk => {
          if (/^`.+`$/.test(chunk)) host.appendChild(el('code', '', chunk.slice(1, -1)));
          else if (/^\*\*.+\*\*$/.test(chunk)) {
            host.appendChild(el('b', '', chunk.slice(2, -2)));
          } else host.appendChild(document.createTextNode(chunk));
        });
      }
    });
  }

  /* ── send ────────────────────────────────────────────────────────────── */

  async function send() {
    const input = $('assistant-input');
    const text = input.value.trim();
    if (!text || busy) return;
    input.value = ''; input.style.height = 'auto';

    line('You', 'user').body.textContent = text;
    history.push({ role: 'user', content: text });

    busy = true;
    $('assistant-send').disabled = true;
    const pending = line('Assistant');
    pending.body.innerHTML = '<span class="typing"><i></i><i></i><i></i></span>';

    try {
      const res = await API.post('/api/llm/chat', {
        mode, history: history.slice(0, -1), message: text, variant: variantId,
      });
      if (!res.ok) throw new Error(res.error);
      renderText(pending.body, res.reply);
      history.push({ role: 'assistant', content: res.reply });

      if (res.read && res.read.length) {
        const read = el('div', 'change-file');
        read.appendChild(el('span', 'stat', 'read ' + res.read.join(', ')));
        pending.msg.appendChild(read);
      }
      if (res.change) renderChange(pending.msg, res.change);
    } catch (err) {
      pending.msg.classList.add('error');
      pending.body.textContent = err.message;
    } finally {
      busy = false;
      $('assistant-send').disabled = false;
      $('assistant-log').scrollTop = 1e9;
    }
  }

  /* ── change card ─────────────────────────────────────────────────────── */

  function renderChange(host, change) {
    const card = el('div', 'change-card');
    const head = el('div', 'change-head');
    head.appendChild(el('b', '', change.summary));
    if (change.notes) head.appendChild(el('span', '', change.notes));
    card.appendChild(head);

    const files = el('div', 'change-files');
    change.files.forEach(file => {
      const row = el('div', 'change-file');
      row.appendChild(icon(file.action === 'delete' ? 'i-trash' : 'i-code'));
      row.appendChild(el('span', '', file.path));
      const adds = (file.diff.match(/^\+/gm) || []).length;
      const dels = (file.diff.match(/^-/gm) || []).length;
      row.appendChild(el('span', 'stat',
        file.new_file ? 'new file' : `+${Math.max(0, adds - 1)} −${Math.max(0, dels - 1)}`));
      if (file.diff) {
        row.appendChild(button('Diff', 'btn btn-quiet sm', () => showDiff(file)));
      }
      files.appendChild(row);
      if (file.problem) card.appendChild(el('div', 'change-problem', file.problem));
    });
    card.appendChild(files);

    if (change.touches_python) {
      const warn = el('div', 'change-problem');
      warn.style.color = 'var(--warn)';
      warn.textContent =
        'This touches backend code. It is staged now and loads after you restart Tessera, ' +
        'so a broken edit cannot take over the session you are working in.';
      card.appendChild(warn);
    }

    const acts = el('div', 'change-acts');
    if (change.ok) {
      const apply = button('Apply', 'btn btn-solid sm', async () => {
        apply.disabled = true; apply.textContent = 'Applying…';
        try {
          if (!variantId) {
            const made = await API.post('/api/llm/variants', {
              name: change.summary.slice(0, 40) || 'My changes',
            });
            variantId = made.variant.id;
          }
          const res = await API.post(`/api/llm/variants/${variantId}/apply`, {
            change: change.raw, activate: true,
          });
          if (!res.ok) throw new Error((res.problems || []).join(' '));
          acts.textContent = '';
          acts.appendChild(el('span', 'stat',
            `Applied to variant · revision ${res.revision}`));
          acts.appendChild(button('Undo', 'btn btn-quiet sm', async () => {
            await API.post(`/api/llm/variants/${variantId}/undo`, {});
            location.reload();
          }));
          if (res.requires_restart) {
            UI.toast('Staged. Restart Tessera to load the backend change.', 'good');
          } else {
            acts.appendChild(button('Reload to see it', 'btn btn-solid sm',
              () => location.reload()));
          }
        } catch (err) {
          apply.disabled = false; apply.textContent = 'Apply';
          UI.toast(err.message, 'bad');
        }
      });
      acts.appendChild(apply);
    } else {
      acts.appendChild(el('span', 'stat', 'Blocked: ' + change.problems.join(' ')));
    }
    acts.appendChild(button('Discard', 'btn btn-quiet sm', () => card.remove()));
    card.appendChild(acts);
    host.appendChild(card);
  }

  function showDiff(file) {
    const { modal, body } = Screens.shell({
      title: file.path,
      subtitle: 'Left is the default annotator, right is what the assistant proposes.',
      width: 'wide',
    });
    const pre = el('pre', 'diff');
    file.diff.split('\n').forEach(l => {
      const span = el('span', l.startsWith('+') ? 'add' : l.startsWith('-') ? 'del'
                     : l.startsWith('@@') ? 'hunk' : '');
      span.textContent = l + '\n';
      pre.appendChild(span);
    });
    body.appendChild(pre);
    modal.appendChild(Screens.foot(el('span', 'grow'),
      button('Close', 'btn btn-solid', Screens.close)));
    Screens.open(modal);
  }

  State.on('settings', updateFoot);

  return { init, toggle, setMode };
})();
