/* Bootstrap. Load config from the server, wire the modules together, then
   either reopen the last project or show the project picker. */

(async function main() {
  const S = State.S;

  try {
    S.boot = await API.get('/api/bootstrap');
  } catch (err) {
    document.body.innerHTML =
      `<div style="padding:40px;font-family:system-ui;color:#DCE3ED">
         <h2>Caliper could not start</h2>
         <p style="color:#9AA5B7">${err.message}</p>
         <p style="color:#9AA5B7">If the page has been open a while, the server has
         probably restarted. Reload to get a fresh session.</p>
       </div>`;
    return;
  }

  S.settings = S.boot.settings;
  S.tool = S.settings.default_tool || 'bbox';
  document.documentElement.dataset.theme = S.settings.theme || 'graphite';
  document.title = S.boot.app.name;

  Canvas.init();
  TextMode.init();
  Tools.bind();
  Tools.use(S.tool);
  UI.bind();
  Assistant.init();

  if (!S.boot.llm.enabled) document.getElementById('btn-assistant').hidden = true;

  document.getElementById('app').classList.remove('is-loading');
  document.getElementById('app').classList.add('is-ready');

  UI.renderToolrail();
  UI.renderHeader();

  const last = S.boot.projects[0];
  if (last && !last.missing_source) {
    try {
      await State.openProject(last.id);
    } catch (err) {
      Screens.projects();
    }
  } else {
    Screens.projects();
  }

  // a run started before a reload is still going on the server
  if (S.project) AutoLabel.resume();
  State.on('project', () => AutoLabel.resume());

  window.addEventListener('beforeunload', (ev) => {
    if (S.dirty) {
      State.save();
      ev.preventDefault();
      ev.returnValue = '';
    }
  });

  window.addEventListener('blur', () => { if (S.dirty) State.save(); });
})();
