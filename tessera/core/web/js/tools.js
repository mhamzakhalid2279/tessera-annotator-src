/* Tools.

   Each tool is an object with optional down/move/up/key/cancel handlers. Only
   one is active at a time and `Tools.use(name)` swaps it, so behaviour never
   leaks between them. Pan and zoom are handled outside the tool layer because
   they must work while any tool is mid-gesture.

   Everything a tool receives is already in image pixels. */

const Tools = (() => {
  const S = State.S;
  let current = 'bbox', draft = null, gesture = null;
  let spaceDown = false, panFrom = null;

  const TOOL_META = {
    select:  { icon: 'i-select',  key: 'V', name: 'Select and edit',
               hint: 'Drag a shape to move it. Drag a white handle to resize. <b>Alt-click</b> an edge to add a point, <b>Alt-click</b> a point to remove it.' },
    bbox:    { icon: 'i-box',     key: 'B', name: 'Box',
               hint: 'Drag to draw a box. Hold <b>Shift</b> for a square.' },
    rbox:    { icon: 'i-rbox',    key: 'R', name: 'Rotated box',
               hint: 'Drag the long side, then drag out the width. Rotate later with the green handle.' },
    polygon: { icon: 'i-polygon', key: 'P', name: 'Polygon',
               hint: 'Click to place points. Click the first point or press <b>Enter</b> to close. <b>Backspace</b> removes the last point.' },
    polyline:{ icon: 'i-polyline',key: 'L', name: 'Polyline',
               hint: 'Click to place points. Press <b>Enter</b> to finish, <b>Esc</b> to cancel.' },
    circle:  { icon: 'i-circle',  key: 'C', name: 'Circle',
               hint: 'Drag out from the centre.' },
    ellipse: { icon: 'i-ellipse', key: 'E', name: 'Ellipse',
               hint: 'Drag a box; the ellipse fills it.' },
    point:   { icon: 'i-point',   key: 'K', name: 'Point',
               hint: 'Click to drop a keypoint.' },
    brush:   { icon: 'i-brush',   key: 'D', name: 'Brush',
               hint: 'Paint roughly over the object — the edge is snapped to it when you let go. <b>Alt-drag</b> rubs out, so paint a ring and rub the middle to keep it hollow. <b>[</b> <b>]</b> resize.' },
    erase:   { icon: 'i-erase',   key: 'X', name: 'Erase',
               hint: 'Click any shape to delete it. Drag across several to delete them all.' },
    span:    { icon: 'i-span',    key: 'B', name: 'Text span',
               hint: 'Select text to label it. Click a highlight to select it, then press Delete.' },
  };

  /* ── helpers ─────────────────────────────────────────────────────────── */

  const tol = () => 7 / Canvas.view.scale;
  const activeLabel = () => {
    const list = State.classes();
    return list.length ? list[Geom.clamp(S.activeClass, 0, list.length - 1)].name : '';
  };

  function snap(p) {
    if (!S.settings.constrain_to_image) return p;
    return [Geom.clamp(p[0], 0, S.imageW), Geom.clamp(p[1], 0, S.imageH)];
  }

  function tooSmall(a, b) {
    const min = (S.settings.min_shape_px || 4) / Canvas.view.scale;
    return Math.abs(a[0] - b[0]) < min && Math.abs(a[1] - b[1]) < min;
  }

  async function finish(shape) {
    draft = null;
    Canvas.setOverlay(null);

    // Drawing with no classes defined used to produce an unlabelled shape and
    // no explanation. Create one instead, and say so.
    if (!State.classes().length) {
      await State.addClass('object');
      S.activeClass = 0;
      UI.renderClasses();
      UI.toast('Added a class called "object" — rename it in the side panel.', 'good');
    }
    shape.label = activeLabel();
    State.addShape(shape);
    State.select([shape.id]);
  }

  /* A drag entirely outside the image collapses to nothing once clamped.
     Say why instead of silently discarding it. */
  function offImage(p) {
    return S.settings.constrain_to_image &&
           (p[0] < 0 || p[1] < 0 || p[0] > S.imageW || p[1] > S.imageH);
  }

  const hitTest = (p) => {
    const list = S.record.shapes;
    for (let i = list.length - 1; i >= 0; i--) if (Geom.hit(p, list[i], tol())) return list[i];
    return null;
  };

  /* ── select / edit ───────────────────────────────────────────────────── */

  const select = {
    down(p, ev) {
      const sel = State.selected();
      for (const shape of sel) {
        const hi = Geom.handleAt(p, shape, tol() * 1.5);
        if (hi >= 0) {
          if (ev.altKey && Geom.handles(shape)[hi].role === 'vertex' &&
              shape.points.length > (Geom.isClosed(shape.type) ? 3 : 2)) {
            shape.points.splice(Geom.handles(shape)[hi].i, 1);
            State.commit('remove point'); Canvas.invalidate();
            return;
          }
          gesture = { mode: 'handle', shape, index: hi, start: p,
                      before: JSON.parse(JSON.stringify(shape)) };
          return;
        }
      }
      const hitShape = hitTest(p);
      if (hitShape) {
        if (ev.altKey && hitShape.points.length >= 2 &&
            (hitShape.type === 'polygon' || hitShape.type === 'polyline' || hitShape.type === 'rbox')) {
          Geom.insertVertex(hitShape, p);
          State.commit('add point'); Canvas.invalidate();
          return;
        }
        if (!S.selection.includes(hitShape.id)) State.select([hitShape.id], ev.shiftKey);
        gesture = { mode: 'move', start: p,
                    before: JSON.parse(JSON.stringify(State.selected())) };
      } else {
        if (!ev.shiftKey) State.select([]);
        gesture = { mode: 'marquee', start: p, at: p };
        Canvas.setOverlay(marqueeOverlay);
      }
    },

    move(p) {
      if (!gesture) return;
      if (gesture.mode === 'move') {
        const dx = p[0] - gesture.start[0], dy = p[1] - gesture.start[1];
        State.selected().forEach((shape, i) => {
          const src = gesture.before[i];
          shape.points = src.points.map(([x, y]) => snap([x + dx, y + dy]));
        });
        Canvas.invalidate();
      } else if (gesture.mode === 'handle') {
        dragHandle(gesture.shape, gesture.index, p);
        Canvas.invalidate();
      } else if (gesture.mode === 'marquee') {
        gesture.at = p; Canvas.invalidate();
      }
    },

    up(p, ev) {
      if (!gesture) return;
      if (gesture.mode === 'marquee') {
        const [x1, y1] = gesture.start, [x2, y2] = gesture.at;
        const box = { x1: Math.min(x1, x2), y1: Math.min(y1, y2),
                      x2: Math.max(x1, x2), y2: Math.max(y1, y2) };
        if (Math.abs(x2 - x1) > 3 && Math.abs(y2 - y1) > 3) {
          const inside = S.record.shapes.filter(s => {
            const b = Geom.bounds(s);
            return b && b.x1 >= box.x1 && b.x2 <= box.x2 && b.y1 >= box.y1 && b.y2 <= box.y2;
          }).map(s => s.id);
          State.select(inside, ev.shiftKey);
        }
        Canvas.setOverlay(null);
      } else {
        State.commit(gesture.mode === 'move' ? 'move' : 'resize');
      }
      gesture = null;
    },
  };

  function marqueeOverlay(c) {
    if (!gesture || gesture.mode !== 'marquee') return;
    const [x1, y1] = Canvas.toScreen(gesture.start[0], gesture.start[1]);
    const [x2, y2] = Canvas.toScreen(gesture.at[0], gesture.at[1]);
    c.fillStyle = 'rgba(110,91,242,.14)';
    c.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue('--signal-hi');
    c.lineWidth = 1; c.setLineDash([4, 3]);
    c.fillRect(x1, y1, x2 - x1, y2 - y1);
    c.strokeRect(x1 + .5, y1 + .5, x2 - x1, y2 - y1);
  }

  function dragHandle(shape, index, p) {
    const handle = Geom.handles(shape)[index];
    if (!handle) return;
    p = snap(p);
    const pr = shape.props = shape.props || {};

    if (shape.type === 'bbox') {
      let [x1, y1] = shape.points[0], [x2, y2] = shape.points[1];
      switch (handle.role) {
        case 'corner':
          if (handle.i === 0) { x1 = p[0]; y1 = p[1]; }
          if (handle.i === 1) { x2 = p[0]; y1 = p[1]; }
          if (handle.i === 2) { x2 = p[0]; y2 = p[1]; }
          if (handle.i === 3) { x1 = p[0]; y2 = p[1]; }
          break;
        case 'edge-n': y1 = p[1]; break;
        case 'edge-s': y2 = p[1]; break;
        case 'edge-w': x1 = p[0]; break;
        case 'edge-e': x2 = p[0]; break;
      }
      shape.points = [[Math.min(x1, x2), Math.min(y1, y2)],
                      [Math.max(x1, x2), Math.max(y1, y2)]];
      return;
    }
    if (shape.type === 'circle') {
      if (handle.role === 'center') shape.points[0] = p;
      else pr.r = Math.max(1, Geom.dist(shape.points[0], p));
      return;
    }
    if (shape.type === 'ellipse') {
      const c = shape.points[0];
      if (handle.role === 'center') shape.points[0] = p;
      else if (handle.role === 'rotate')
        pr.rot = Math.atan2(p[1] - c[1], p[0] - c[0]) * 180 / Math.PI + 90;
      else {
        const rot = (pr.rot || 0) * Math.PI / 180;
        const dx = p[0] - c[0], dy = p[1] - c[1];
        const local = [dx * Math.cos(-rot) - dy * Math.sin(-rot),
                       dx * Math.sin(-rot) + dy * Math.cos(-rot)];
        if (handle.role === 'rx') pr.rx = Math.max(1, Math.abs(local[0]));
        else pr.ry = Math.max(1, Math.abs(local[1]));
      }
      return;
    }
    if (shape.type === 'rbox' && handle.role === 'rotate') {
      const pts = shape.points;
      const cx = (pts[0][0] + pts[2][0]) / 2, cy = (pts[0][1] + pts[2][1]) / 2;
      const now = Math.atan2(p[1] - cy, p[0] - cx);
      const mx = (pts[0][0] + pts[1][0]) / 2, my = (pts[0][1] + pts[1][1]) / 2;
      const was = Math.atan2(my - cy, mx - cx);
      const d = now - was, cs = Math.cos(d), sn = Math.sin(d);
      shape.points = pts.map(([x, y]) => {
        const dx = x - cx, dy = y - cy;
        return [cx + dx * cs - dy * sn, cy + dx * sn + dy * cs];
      });
      return;
    }
    if (handle.role === 'vertex') shape.points[handle.i] = p;
  }

  /* ── drag-to-draw tools ──────────────────────────────────────────────── */

  function dragTool(build, overlayDraw) {
    return {
      down(p) { draft = { from: snap(p), to: snap(p) }; Canvas.setOverlay(overlayDraw); },
      move(p, ev) {
        if (!draft) return;
        let q = snap(p);
        if (ev.shiftKey) {
          const dx = q[0] - draft.from[0], dy = q[1] - draft.from[1];
          const m = Math.max(Math.abs(dx), Math.abs(dy));
          q = [draft.from[0] + Math.sign(dx) * m, draft.from[1] + Math.sign(dy) * m];
        }
        draft.to = q; Canvas.invalidate();
      },
      up(p) {
        if (!draft) return;
        if (tooSmall(draft.from, draft.to)) {
          if (offImage(p)) UI.toast('Draw inside the image. Press F to fit it to the screen.');
          draft = null; Canvas.setOverlay(null); Canvas.invalidate();
          return;
        }
        finish(build(draft.from, draft.to));
      },
      cancel() { draft = null; Canvas.setOverlay(null); Canvas.invalidate(); },
    };
  }

  function ghost(c, drawPath) {
    const color = State.colorFor(activeLabel());
    c.setLineDash([5, 4]); c.lineWidth = 1.6; c.strokeStyle = color;
    c.fillStyle = Canvas.hexA(color, .12);
    drawPath(c);
  }

  const bbox = dragTool(
    (a, b) => ({ type: 'bbox', points: [[Math.min(a[0], b[0]), Math.min(a[1], b[1])],
                                        [Math.max(a[0], b[0]), Math.max(a[1], b[1])]], props: {} }),
    (c) => { if (!draft) return;
      const [x1, y1] = Canvas.toScreen(draft.from[0], draft.from[1]);
      const [x2, y2] = Canvas.toScreen(draft.to[0], draft.to[1]);
      ghost(c, () => { c.fillRect(x1, y1, x2 - x1, y2 - y1);
                       c.strokeRect(x1 + .5, y1 + .5, x2 - x1, y2 - y1); });
      const w = Math.round(Math.abs(draft.to[0] - draft.from[0]));
      const h = Math.round(Math.abs(draft.to[1] - draft.from[1]));
      c.setLineDash([]); c.font = '11px ui-monospace, monospace';
      c.fillStyle = '#DCE3ED';
      c.fillText(`${w} × ${h}`, Math.min(x1, x2) + 4, Math.max(y1, y2) + 14);
    });

  const circle = dragTool(
    (a, b) => ({ type: 'circle', points: [a], props: { r: Math.max(1, Geom.dist(a, b)) } }),
    (c) => { if (!draft) return;
      const [cx, cy] = Canvas.toScreen(draft.from[0], draft.from[1]);
      const r = Geom.dist(draft.from, draft.to) * Canvas.view.scale;
      ghost(c, () => { c.beginPath(); c.arc(cx, cy, r, 0, Math.PI * 2); c.fill(); c.stroke(); });
    });

  const ellipse = dragTool(
    (a, b) => ({ type: 'ellipse',
                 points: [[(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]],
                 props: { rx: Math.max(1, Math.abs(b[0] - a[0]) / 2),
                          ry: Math.max(1, Math.abs(b[1] - a[1]) / 2), rot: 0 } }),
    (c) => { if (!draft) return;
      const cx = (draft.from[0] + draft.to[0]) / 2, cy = (draft.from[1] + draft.to[1]) / 2;
      const [sx, sy] = Canvas.toScreen(cx, cy);
      const rx = Math.abs(draft.to[0] - draft.from[0]) / 2 * Canvas.view.scale;
      const ry = Math.abs(draft.to[1] - draft.from[1]) / 2 * Canvas.view.scale;
      ghost(c, () => { c.beginPath(); c.ellipse(sx, sy, rx, ry, 0, 0, Math.PI * 2);
                       c.fill(); c.stroke(); });
    });

  /* Rotated box: first drag sets the baseline, then the mouse sets thickness. */
  const rbox = {
    down(p) {
      if (draft && draft.stage === 'width') return;
      draft = { stage: 'base', from: snap(p), to: snap(p) };
      Canvas.setOverlay(rboxOverlay);
    },
    move(p) {
      if (!draft) return;
      if (draft.stage === 'base') draft.to = snap(p);
      else draft.width = Geom.distToSegment(p, draft.from, draft.to);
      Canvas.invalidate();
    },
    up(p) {
      if (!draft) return;
      if (draft.stage === 'base') {
        if (tooSmall(draft.from, draft.to)) { this.cancel(); return; }
        draft.stage = 'width'; draft.width = 1;
        return;
      }
      finish({ type: 'rbox', points: rboxCorners(), props: {} });
    },
    key(ev) {
      if (ev.key === 'Escape') this.cancel();
      else if (ev.key === 'Enter' && draft && draft.stage === 'width')
        finish({ type: 'rbox', points: rboxCorners(), props: {} });
    },
    cancel() { draft = null; Canvas.setOverlay(null); Canvas.invalidate(); },
  };

  function rboxCorners() {
    const [ax, ay] = draft.from, [bx, by] = draft.to;
    const dx = bx - ax, dy = by - ay, len = Math.hypot(dx, dy) || 1;
    const nx = -dy / len * (draft.width || 1), ny = dx / len * (draft.width || 1);
    return [[ax - nx, ay - ny], [bx - nx, by - ny], [bx + nx, by + ny], [ax + nx, ay + ny]];
  }

  function rboxOverlay(c) {
    if (!draft) return;
    const pts = draft.stage === 'base' ? [draft.from, draft.to] : rboxCorners();
    ghost(c, () => {
      c.beginPath();
      pts.forEach((pt, i) => {
        const [x, y] = Canvas.toScreen(pt[0], pt[1]);
        i ? c.lineTo(x, y) : c.moveTo(x, y);
      });
      if (draft.stage === 'width') { c.closePath(); c.fill(); }
      c.stroke();
    });
  }

  /* Click-to-place tools. */
  function chainTool(kind) {
    return {
      down(p, ev) {
        p = snap(p);
        if (!draft) { draft = { pts: [p], at: p }; Canvas.setOverlay(chainOverlay); return; }
        if (kind === 'polygon' && draft.pts.length >= 3) {
          const first = Canvas.toScreen(draft.pts[0][0], draft.pts[0][1]);
          const here = Canvas.toScreen(p[0], p[1]);
          if (Math.hypot(first[0] - here[0], first[1] - here[1]) <=
              (S.settings.polygon_close_radius || 10)) { this.commit(); return; }
        }
        draft.pts.push(p);
        Canvas.invalidate();
      },
      move(p) { if (draft) { draft.at = snap(p); Canvas.invalidate(); } },
      dblclick() { this.commit(); },
      key(ev) {
        if (!draft) return;
        if (ev.key === 'Enter') this.commit();
        else if (ev.key === 'Escape') this.cancel();
        else if (ev.key === 'Backspace') {
          draft.pts.pop();
          if (!draft.pts.length) this.cancel(); else Canvas.invalidate();
        }
      },
      commit() {
        if (!draft) return;
        const min = kind === 'polygon' ? 3 : 2;
        if (draft.pts.length < min) { this.cancel(); return; }
        finish({ type: kind, points: draft.pts, props: {} });
      },
      cancel() { draft = null; Canvas.setOverlay(null); Canvas.invalidate(); },
    };
  }

  function chainOverlay(c) {
    if (!draft || !draft.pts) return;
    const closed = current === 'polygon' && draft.pts.length >= 3;
    ghost(c, () => {
      c.beginPath();
      draft.pts.concat([draft.at]).forEach((pt, i) => {
        const [x, y] = Canvas.toScreen(pt[0], pt[1]);
        i ? c.lineTo(x, y) : c.moveTo(x, y);
      });
      if (closed) { c.closePath(); c.fill(); }
      c.stroke();
    });
    c.setLineDash([]);
    draft.pts.forEach((pt, i) => {
      const [x, y] = Canvas.toScreen(pt[0], pt[1]);
      c.beginPath(); c.arc(x, y, i === 0 ? 5 : 3.2, 0, Math.PI * 2);
      c.fillStyle = i === 0 ? '#FFFFFF' : State.colorFor(activeLabel());
      c.fill(); c.strokeStyle = '#0B0D11'; c.lineWidth = 1.2; c.stroke();
    });
  }

  const point = {
    down(p) { finish({ type: 'point', points: [snap(p)], props: {} }); },
  };

  /* ── brush ───────────────────────────────────────────────────────────── */

  const MASK_MAX = 2048;
  let maskCv = null, maskCtx = null, maskScale = 1, painting = false, erasing = false;
  let eraseCv = null, eraseCtx = null;   // what Alt-drag rubbed out, kept apart

  const brush = {
    down(p, ev) {
      const long = Math.max(S.imageW, S.imageH) || 1;
      maskScale = Math.min(1, MASK_MAX / long);
      const make = () => {
        const cv = document.createElement('canvas');
        cv.width = Math.max(1, Math.round(S.imageW * maskScale));
        cv.height = Math.max(1, Math.round(S.imageH * maskScale));
        return cv;
      };
      if (!maskCv) {
        maskCv = make();
        maskCtx = maskCv.getContext('2d', { willReadFrequently: true });
        eraseCv = make();
        eraseCtx = eraseCv.getContext('2d', { willReadFrequently: true });
      }
      // Alt rubs out. Erased pixels are recorded separately rather than just
      // removed, because they are the only way a hollow is ever created — an
      // unpainted gap you enclosed is treated as interior, not as a hole.
      erasing = ev.altKey;
      [maskCtx, eraseCtx].forEach(c => {
        c.lineCap = c.lineJoin = 'round';
        c.strokeStyle = c.fillStyle = '#fff';
        c.lineWidth = (S.settings.brush_size || 24) * maskScale;
      });
      maskCtx.globalCompositeOperation = erasing ? 'destination-out' : 'source-over';
      painting = true;
      draft = { last: p, erase: erasing };
      dot(p);
      Canvas.setOverlay(brushOverlay);
    },
    move(p) {
      if (!painting || !draft) { draft = { last: p }; Canvas.invalidate(); return; }
      const stroke = (c) => {
        c.beginPath();
        c.moveTo(draft.last[0] * maskScale, draft.last[1] * maskScale);
        c.lineTo(p[0] * maskScale, p[1] * maskScale);
        c.stroke();
      };
      stroke(maskCtx);
      if (erasing) stroke(eraseCtx);
      draft.last = p;
      Canvas.invalidate();
    },
    up(p, ev) {
      if (!painting) return;
      painting = false;
      draft = { last: p };
      // Alt-drag only ever edits the pending stroke, so keep the buffer alive
      // until a plain release commits it.
      if (erasing) { erasing = false; Canvas.invalidate(); return; }
      commitStroke(ev && (ev.shiftKey || ev.ctrlKey || ev.metaKey));
    },
    key(ev) {
      if (ev.key === 'Escape') this.cancel();
      else if (ev.key === 'Enter' && maskCv) commitStroke(false);
    },
    cancel() {
      painting = false; erasing = false; draft = null;
      maskCv = null; maskCtx = null; eraseCv = null; eraseCtx = null;
      Canvas.setOverlay(null); Canvas.invalidate();
    },
  };

  /* Turn the painted buffer into shapes. Refinement runs on the server, where
     the full-resolution pixels are; if it is off or unavailable we fall back to
     tracing the stroke exactly as painted. */
  async function commitStroke(skipRefine) {
    if (!maskCv) return;
    const buffer = maskCv, rubbed = eraseCv, scaleUsed = maskScale;
    maskCv = null; maskCtx = null; eraseCv = null; eraseCtx = null; draft = null;
    Canvas.setOverlay(null);

    const { mask, any } = readMask(buffer);
    if (!any) { Canvas.invalidate(); return; }
    const rubbedOut = rubbed ? readMask(rubbed) : { mask: null, any: false };

    const wantRefine = !skipRefine && S.settings.refine_brush &&
                       (S.boot.refine || {}).available &&
                       S.boot.refine.available.length && S.item.kind === 'image';

    if (wantRefine) {
      UI.busy('Snapping to the object…');
      try {
        const res = await API.post(
          `/api/projects/${S.project.id}/refine/${S.item.id}`, {
            runs: encodeRuns(mask), width: buffer.width, height: buffer.height,
            erase_runs: rubbedOut.any ? encodeRuns(rubbedOut.mask) : null,
            backend: S.settings.refine_backend || 'auto',
            band_px: Math.max(4, Math.round((S.settings.refine_band || 16) * scaleUsed)),
            use_detector: S.settings.refine_detector !== false,
            detect: detectOptions(),
          });
        UI.busy(false);
        if (res.ok && res.regions && res.regions.length) {
          addRegions(res.regions, 'brush+' + res.backend);
          reportRefine(res);
          return;
        }
        UI.toast(res.error || 'Nothing found to snap to — kept the stroke as drawn.');
      } catch (err) {
        UI.busy(false);
        UI.toast(`Could not refine: ${err.message}. Kept the stroke as drawn.`, 'bad');
      }
    }

    const local = traceAll(buffer, scaleUsed);
    if (!local.length) { Canvas.invalidate(); return; }
    addRegions(local.map(pts => ({ outer: pts, holes: [] })), 'brush');
    if (rubbedOut.any) {
      UI.toast('Rubbed-out areas need snapping to become holes. ' +
               'Turn on edge snapping in Settings → Drawing.');
    }
  }

  /* Detector preferences, as the server expects them. */
  function detectOptions() {
    const classes = (S.settings.detect_classes || '')
      .split(',').map(c => c.trim()).filter(Boolean);
    return {
      enabled: S.settings.refine_detector !== false,
      backend: S.settings.detect_backend || 'auto',
      confidence: S.settings.detect_confidence,
      classes,
    };
  }

  /* Say what happened, because a silent result leaves you guessing whether the
     detector helped or whether it was colour alone. */
  function reportRefine(res) {
    if (res.notes && res.notes.length) { UI.toast(res.notes[0]); return; }
    if (res.detected) {
      UI.toast(`Snapped inside a detected ${res.detected.label} ` +
               `(${Math.round(res.detected.score * 100)}%).`, 'good');
    }
  }

  function addRegions(regions, source) {
    let first = null;
    regions.forEach(region => {
      const shape = {
        id: State.newId(), type: 'polygon', label: activeLabel(), attrs: {},
        points: region.outer,
        props: region.holes && region.holes.length ? { holes: region.holes } : {},
        meta: { created: Date.now(), source },
      };
      S.record.shapes.push(shape);
      if (!first) first = shape.id;
    });
    State.select([first]);
    State.commit('brush');
    State.emit('shapes');
  }

  function readMask(buffer) {
    const ctx2 = buffer.getContext('2d', { willReadFrequently: true });
    const data = ctx2.getImageData(0, 0, buffer.width, buffer.height).data;
    const mask = new Uint8Array(buffer.width * buffer.height);
    let any = false;
    for (let i = 0, j = 3; i < mask.length; i++, j += 4) {
      if (data[j] > 90) { mask[i] = 1; any = true; }
    }
    return { mask, any };
  }

  /* Row-major run lengths, starting with a run of zeros. A typical stroke
     compresses to a few kilobytes, so this goes over the wire as plain JSON. */
  function encodeRuns(mask) {
    const runs = [];
    let value = 0, length = 0;
    for (let i = 0; i < mask.length; i++) {
      const v = mask[i] ? 1 : 0;
      if (v === value) length++;
      else { runs.push(length); value = v; length = 1; }
    }
    runs.push(length);
    return runs;
  }

  function dot(p) {
    if (!maskCtx) return;
    const r = (S.settings.brush_size || 24) * maskScale / 2;
    const stamp = (c) => {
      c.beginPath();
      c.arc(p[0] * maskScale, p[1] * maskScale, r, 0, Math.PI * 2);
      c.fill();
    };
    stamp(maskCtx);
    if (erasing) stamp(eraseCtx);
  }

  function traceAll(buffer, scaleUsed) {
    const w = buffer.width, h = buffer.height;
    const { mask } = readMask(buffer);
    const out = [];
    const visited = new Uint8Array(w * h);
    for (let i = 0; i < mask.length && out.length < 12; i++) {
      if (!mask[i] || visited[i]) continue;
      const region = floodFill(mask, visited, i, w, h);
      if (region.count < 24) continue;
      const contour = Geom.traceMask(region.mask, w, h);
      const eps = (S.settings.brush_simplify || 1.6) * scaleUsed;
      const simple = Geom.simplify(contour, Math.max(0.6, eps));
      if (simple.length >= 3) out.push(simple.map(([x, y]) => [x / scaleUsed, y / scaleUsed]));
    }
    return out;
  }

  function floodFill(mask, visited, start, w, h) {
    const region = new Uint8Array(w * h);
    const stack = [start];
    let count = 0;
    while (stack.length) {
      const i = stack.pop();
      if (visited[i] || !mask[i]) continue;
      visited[i] = 1; region[i] = 1; count++;
      const x = i % w, y = (i / w) | 0;
      if (x > 0) stack.push(i - 1);
      if (x < w - 1) stack.push(i + 1);
      if (y > 0) stack.push(i - w);
      if (y < h - 1) stack.push(i + w);
    }
    return { mask: region, count };
  }

  function brushOverlay(c) {
    if (maskCv) {
      c.save();
      c.globalAlpha = erasing ? .3 : .45;
      c.globalCompositeOperation = 'lighter';
      c.translate(Canvas.view.tx, Canvas.view.ty);
      c.scale(Canvas.view.scale / maskScale, Canvas.view.scale / maskScale);
      c.drawImage(maskCv, 0, 0);
      c.restore();
    }
    if (draft && draft.last) {
      const [x, y] = Canvas.toScreen(draft.last[0], draft.last[1]);
      c.beginPath();
      c.arc(x, y, (S.settings.brush_size || 24) * Canvas.view.scale / 2, 0, Math.PI * 2);
      c.strokeStyle = erasing ? 'rgba(242,96,89,.9)' : 'rgba(226,232,241,.75)';
      c.lineWidth = erasing ? 1.6 : 1;
      c.setLineDash([3, 3]); c.stroke(); c.setLineDash([]);
    }
  }

  /* ── erase ───────────────────────────────────────────────────────────── */

  const erase = {
    down(p) { gesture = { mode: 'erase', hit: [] }; this.move(p); },
    move(p) {
      if (!gesture || gesture.mode !== 'erase') return;
      const shape = hitTest(p);
      if (shape && !gesture.hit.includes(shape.id)) gesture.hit.push(shape.id);
      Canvas.invalidate();
    },
    up() {
      if (gesture && gesture.hit.length) State.removeShapes(gesture.hit);
      gesture = null;
    },
  };

  /* ── registry + dispatch ─────────────────────────────────────────────── */

  const REGISTRY = {
    select, bbox, rbox, circle, ellipse, point, brush, erase,
    polygon: chainTool('polygon'), polyline: chainTool('polyline'),
  };

  function use(name) {
    if (!REGISTRY[name] || name === current) return;
    const prev = REGISTRY[current];
    if (prev && prev.cancel) prev.cancel();
    current = name;
    draft = null; gesture = null;
    Canvas.setOverlay(null);
    State.emit('tool');
  }

  const meta = (name) => TOOL_META[name] || TOOL_META.select;
  const activeTool = () => current;

  /* ── event wiring ────────────────────────────────────────────────────── */

  function bind() {
    const cv = Canvas.element();

    cv.addEventListener('pointerdown', (ev) => {
      cv.focus();
      const p = Canvas.eventPoint(ev);
      if (ev.button === 1 || spaceDown || ev.button === 2) {
        panFrom = [ev.clientX, ev.clientY];
        document.getElementById('stage').classList.add('is-panning');
        cv.setPointerCapture(ev.pointerId);
        ev.preventDefault();
        return;
      }
      if (ev.button !== 0) return;
      cv.setPointerCapture(ev.pointerId);
      const tool = REGISTRY[current];
      if (tool && tool.down) tool.down(p, ev);
    });

    cv.addEventListener('pointermove', (ev) => {
      const p = Canvas.eventPoint(ev);
      Canvas.setCursor(p);
      State.emit('cursor', p);
      if (panFrom) {
        Canvas.pan(ev.clientX - panFrom[0], ev.clientY - panFrom[1]);
        panFrom = [ev.clientX, ev.clientY];
        return;
      }
      const tool = REGISTRY[current];
      if (tool && tool.move) tool.move(p, ev);
    });

    const release = (ev) => {
      if (panFrom) {
        panFrom = null;
        document.getElementById('stage').classList.remove('is-panning');
        return;
      }
      const tool = REGISTRY[current];
      if (tool && tool.up) tool.up(Canvas.eventPoint(ev), ev);
    };
    cv.addEventListener('pointerup', release);
    cv.addEventListener('pointercancel', release);
    cv.addEventListener('contextmenu', (ev) => ev.preventDefault());

    cv.addEventListener('dblclick', (ev) => {
      const tool = REGISTRY[current];
      if (tool && tool.dblclick) tool.dblclick(Canvas.eventPoint(ev), ev);
    });

    cv.addEventListener('wheel', (ev) => {
      ev.preventDefault();
      const rect = cv.getBoundingClientRect();
      if (ev.shiftKey) { Canvas.pan(-ev.deltaX - ev.deltaY, 0); return; }
      Canvas.zoomAt(Math.pow(0.9985, ev.deltaY), ev.clientX - rect.left, ev.clientY - rect.top);
    }, { passive: false });

    cv.addEventListener('pointerleave', () => { Canvas.setCursor(null); });

    window.addEventListener('keydown', (ev) => {
      if (ev.code === 'Space' && !isTyping(ev)) { spaceDown = true; }
    });
    window.addEventListener('keyup', (ev) => {
      if (ev.code === 'Space') spaceDown = false;
    });
  }

  const isTyping = (ev) => /^(INPUT|TEXTAREA|SELECT)$/.test((ev.target.tagName || ''));

  function key(ev) {
    const tool = REGISTRY[current];
    if (tool && tool.key) tool.key(ev);
  }

  function cancel() {
    const tool = REGISTRY[current];
    if (tool && tool.cancel) tool.cancel();
  }

  /* Refine a shape that already exists: rasterise it, send the same mask the
     brush would have sent, and swap the result back in. */
  async function snapToEdges(shape) {
    if (!shape || S.item.kind !== 'image') return false;
    if (!(S.boot.refine || {}).available || !S.boot.refine.available.length) {
      UI.toast('Refinement is unavailable. Install NumPy and OpenCV for it.', 'bad');
      return false;
    }
    const long = Math.max(S.imageW, S.imageH) || 1;
    const scaleUsed = Math.min(1, MASK_MAX / long);
    const buffer = document.createElement('canvas');
    buffer.width = Math.max(1, Math.round(S.imageW * scaleUsed));
    buffer.height = Math.max(1, Math.round(S.imageH * scaleUsed));
    const c = buffer.getContext('2d', { willReadFrequently: true });
    c.fillStyle = '#fff';
    c.beginPath();
    Geom.rings(shape).forEach((ring, i) => {
      ring.forEach(([x, y], j) => {
        const sx = x * scaleUsed, sy = y * scaleUsed;
        j ? c.lineTo(sx, sy) : c.moveTo(sx, sy);
      });
      c.closePath();
    });
    c.fill('evenodd');

    const { mask, any } = readMask(buffer);
    if (!any) return false;

    UI.busy('Snapping to the object…');
    try {
      const res = await API.post(
        `/api/projects/${S.project.id}/refine/${S.item.id}`, {
          runs: encodeRuns(mask), width: buffer.width, height: buffer.height,
          backend: S.settings.refine_backend || 'auto',
          band_px: Math.max(4, Math.round((S.settings.refine_band || 16) * scaleUsed)),
          use_detector: S.settings.refine_detector !== false,
          detect: detectOptions(),
        });
      UI.busy(false);
      if (!res.ok || !res.regions || !res.regions.length) {
        UI.toast(res.error || 'Could not find an edge to snap to.', 'bad');
        return false;
      }
      const best = res.regions[0];
      shape.points = best.outer;
      shape.props = Object.assign({}, shape.props, { holes: best.holes || [] });
      shape.type = 'polygon';
      shape.meta = Object.assign({}, shape.meta, { refined: res.backend });
      // extra regions become their own shapes rather than being thrown away
      res.regions.slice(1).forEach(region => {
        S.record.shapes.push({
          id: State.newId(), type: 'polygon', label: shape.label, attrs: {},
          points: region.outer,
          props: region.holes && region.holes.length ? { holes: region.holes } : {},
          meta: { created: Date.now(), source: 'refine:' + res.backend },
        });
      });
      State.commit('snap to edges');
      State.emit('shapes');
      UI.toast(res.detected
        ? `Snapped inside a detected ${res.detected.label} using ${res.backend}.`
        : `Snapped with ${res.backend}.`, 'good');
      return true;
    } catch (err) {
      UI.busy(false);
      UI.toast(`Could not refine: ${err.message}`, 'bad');
      return false;
    }
  }

  const inspect = () => ({ current, gesture: gesture && {...gesture}, draft, spaceDown, panFrom });

  return { bind, use, activeTool, meta, TOOL_META, key, cancel, isTyping, hitTest,
           inspect, snapToEdges };
})();
