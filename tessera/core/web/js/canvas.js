/* The canvas.

   One viewport transform (scale + translate) converts image pixels to screen
   pixels. Everything else — tools, hit tests, the property panel — works in
   image pixels only, so an annotation is never off by a zoom factor.

   Redraws are coalesced into one animation frame, which keeps a 40-megapixel
   image with a thousand polygons responsive while dragging. */

const Canvas = (() => {
  const S = State.S;
  let cv, ctx, mini, mctx, dpr = 1;
  const view = { scale: 1, tx: 0, ty: 0 };
  let dirty = true, cursor = null, overlay = null;

  function init() {
    cv = document.getElementById('canvas');
    ctx = cv.getContext('2d', { alpha: false });
    mini = document.getElementById('minimap-canvas');
    mctx = mini.getContext('2d');
    let firstFit = true;
    new ResizeObserver(() => {
      const before = size();
      resize();
      const after = size();
      // keep the image centred as panels open and close, rather than letting
      // it drift off under whatever just appeared
      if (!firstFit && before.w && after.w) {
        view.tx += (after.w - before.w) / 2;
        view.ty += (after.h - before.h) / 2;
        clampView();
      }
      firstFit = false;
    }).observe(cv.parentElement);
    resize();
    requestAnimationFrame(loop);
  }

  function resize() {
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    const rect = cv.parentElement.getBoundingClientRect();
    cv.width = Math.max(1, Math.round(rect.width * dpr));
    cv.height = Math.max(1, Math.round(rect.height * dpr));
    cv.style.width = rect.width + 'px';
    cv.style.height = rect.height + 'px';
    invalidate();
  }

  const invalidate = () => { dirty = true; };
  const size = () => ({ w: cv.width / dpr, h: cv.height / dpr });

  /* ── transforms ──────────────────────────────────────────────────────── */

  const toScreen = (x, y) => [x * view.scale + view.tx, y * view.scale + view.ty];
  const toImage  = (x, y) => [(x - view.tx) / view.scale, (y - view.ty) / view.scale];

  function eventPoint(ev) {
    const rect = cv.getBoundingClientRect();
    return toImage(ev.clientX - rect.left, ev.clientY - rect.top);
  }

  function fit(padding = 34) {
    const { w, h } = size();
    const iw = S.imageW || 1, ih = S.imageH || 1;
    view.scale = Math.min((w - padding * 2) / iw, (h - padding * 2) / ih);
    if (!isFinite(view.scale) || view.scale <= 0) view.scale = 1;
    view.tx = (w - iw * view.scale) / 2;
    view.ty = (h - ih * view.scale) / 2;
    invalidate(); State.emit('view');
  }

  function zoomAt(factor, sx, sy) {
    const before = toImage(sx, sy);
    view.scale = Geom.clamp(view.scale * factor, 0.02, 64);
    const after = toImage(sx, sy);
    view.tx += (after[0] - before[0]) * view.scale;
    view.ty += (after[1] - before[1]) * view.scale;
    clampView();
    invalidate(); State.emit('view');
  }

  function zoomBy(factor) {
    const { w, h } = size();
    zoomAt(factor, w / 2, h / 2);
  }

  /* Jump to an exact scale, keeping the centre of the viewport put. */
  function zoomTo(scale) {
    const { w, h } = size();
    zoomAt(scale / view.scale, w / 2, h / 2);
  }

  function pan(dx, dy) {
    view.tx += dx; view.ty += dy;
    clampView(); invalidate(); State.emit('view');
  }

  /* Keep at least a corner of the image on screen so it can't be lost. */
  function clampView() {
    const { w, h } = size();
    const iw = S.imageW * view.scale, ih = S.imageH * view.scale;
    if (!iw || !ih) return;
    const margin = Math.min(140, iw * 0.6, ih * 0.6);
    view.tx = Geom.clamp(view.tx, -iw + margin, w - margin);
    view.ty = Geom.clamp(view.ty, -ih + margin, h - margin);
  }

  const setCursor = (p) => { cursor = p; invalidate(); };
  const setOverlay = (fn) => { overlay = fn; invalidate(); };

  /* ── render loop ─────────────────────────────────────────────────────── */

  function loop() {
    if (dirty) { dirty = false; draw(); }
    requestAnimationFrame(loop);
  }

  function draw() {
    const { w, h } = size();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = css('--void');
    ctx.fillRect(0, 0, w, h);
    if (!S.image && !S.imageW) return;

    ctx.imageSmoothingEnabled = view.scale < 3;
    if (S.image) {
      ctx.save();
      ctx.translate(view.tx, view.ty);
      ctx.scale(view.scale, view.scale);
      ctx.drawImage(S.image, 0, 0);
      ctx.restore();
    }

    drawFrame();
    if (S.settings.grid && S.settings.grid !== 'none') drawGrid();
    if (!S.hidden) {
      const sel = new Set(S.selection);
      for (const shape of S.record.shapes) if (!sel.has(shape.id)) drawShape(shape, false);
      for (const shape of S.record.shapes) if (sel.has(shape.id)) drawShape(shape, true);
      if (S.settings.show_labels) drawLabels();
    }
    if (overlay) { ctx.save(); overlay(ctx, { toScreen, view }); ctx.restore(); }
    if (S.settings.show_crosshair && cursor) drawCrosshair();
    if (S.settings.show_minimap) drawMinimap();
  }

  const cssCache = {};
  function css(name) {
    if (!cssCache[name]) {
      cssCache[name] = getComputedStyle(document.documentElement)
        .getPropertyValue(name).trim() || '#000';
    }
    return cssCache[name];
  }

  function drawFrame() {
    const [x, y] = toScreen(0, 0);
    ctx.strokeStyle = 'rgba(140,152,175,.3)';
    ctx.lineWidth = 1;
    ctx.strokeRect(x - .5, y - .5, S.imageW * view.scale + 1, S.imageH * view.scale + 1);
  }

  function drawGrid() {
    const step = S.settings.grid === 'thirds' ? 3 : 10;
    ctx.save();
    ctx.strokeStyle = 'rgba(220,227,237,.12)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let i = 1; i < step; i++) {
      const [x] = toScreen(S.imageW * i / step, 0);
      const [, y] = toScreen(0, S.imageH * i / step);
      const [x0, y0] = toScreen(0, 0);
      const [x1, y1] = toScreen(S.imageW, S.imageH);
      ctx.moveTo(x, y0); ctx.lineTo(x, y1);
      ctx.moveTo(x0, y); ctx.lineTo(x1, y);
    }
    ctx.stroke();
    ctx.restore();
  }

  function pathFor(shape) {
    const pts = Geom.outline(shape, view.scale > 1 ? 64 : 32);
    if (!pts.length) return null;
    const path = new Path2D();
    addRing(path, pts, Geom.isClosed(shape.type));
    // holes become extra subpaths and are cut out by the even-odd fill rule
    for (const ring of Geom.holes(shape)) addRing(path, ring, true);
    return path;
  }

  function addRing(path, pts, close) {
    const [sx, sy] = toScreen(pts[0][0], pts[0][1]);
    path.moveTo(sx, sy);
    for (let i = 1; i < pts.length; i++) {
      const [x, y] = toScreen(pts[i][0], pts[i][1]);
      path.lineTo(x, y);
    }
    if (close) path.closePath();
  }

  function drawShape(shape, isSelected) {
    const color = State.colorFor(shape.label);
    const lw = (S.settings.stroke_width || 2) * (isSelected ? 1.6 : 1);

    if (shape.type === 'point') {
      const [sx, sy] = toScreen(shape.points[0][0], shape.points[0][1]);
      ctx.beginPath(); ctx.arc(sx, sy, isSelected ? 7 : 5, 0, Math.PI * 2);
      ctx.fillStyle = color; ctx.fill();
      ctx.lineWidth = 2; ctx.strokeStyle = 'rgba(11,13,17,.85)'; ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(sx - 11, sy); ctx.lineTo(sx - 4, sy);
      ctx.moveTo(sx + 4, sy); ctx.lineTo(sx + 11, sy);
      ctx.moveTo(sx, sy - 11); ctx.lineTo(sx, sy - 4);
      ctx.moveTo(sx, sy + 4); ctx.lineTo(sx, sy + 11);
      ctx.strokeStyle = color; ctx.lineWidth = 1.2; ctx.stroke();
      if (isSelected) drawHandles(shape);
      return;
    }

    const path = pathFor(shape);
    if (!path) return;

    if (Geom.isClosed(shape.type)) {
      ctx.fillStyle = hexA(color, (S.settings.fill_opacity ?? 0.18) * (isSelected ? 1.7 : 1));
      ctx.fill(path, 'evenodd');
    }
    ctx.lineJoin = 'round'; ctx.lineCap = 'round';
    ctx.strokeStyle = 'rgba(8,10,14,.6)';
    ctx.lineWidth = lw + 2;
    ctx.stroke(path);
    ctx.strokeStyle = color;
    ctx.lineWidth = lw;
    if (!shape.label) ctx.setLineDash([6, 4]);
    ctx.stroke(path);
    ctx.setLineDash([]);

    if (isSelected) drawHandles(shape);
    else if (S.settings.show_vertices && view.scale > 0.5 &&
             (shape.type === 'polygon' || shape.type === 'polyline')) {
      ctx.fillStyle = color;
      for (const [x, y] of shape.points) {
        const [sx, sy] = toScreen(x, y);
        ctx.fillRect(sx - 1.5, sy - 1.5, 3, 3);
      }
    }
  }

  function drawHandles(shape) {
    const hs = Geom.handles(shape);
    for (const handle of hs) {
      const [sx, sy] = toScreen(handle.at[0], handle.at[1]);
      const r = handle.role === 'rotate' ? 5 : 4.5;
      ctx.beginPath();
      if (handle.role === 'rotate') ctx.arc(sx, sy, r, 0, Math.PI * 2);
      else ctx.rect(sx - r, sy - r, r * 2, r * 2);
      ctx.fillStyle = handle.role === 'rotate' ? css('--live') : '#FFFFFF';
      ctx.fill();
      ctx.lineWidth = 1.4; ctx.strokeStyle = '#0B0D11'; ctx.stroke();
    }
  }

  /* Labels.

     A label is tried in four positions and scored: hard-rejected if it would
     land on a label already placed, softly penalised if it would cover another
     shape. The lowest score wins. Placing every label above its shape looks
     tidy on a sparse image and unreadable on a crowded one. */
  function drawLabels() {
    const fontSize = S.settings.label_font_px || 12;
    ctx.font = `500 ${fontSize}px ${getComputedStyle(document.body).fontFamily}`;
    ctx.textBaseline = 'middle';
    const { w, h } = size();

    // screen-space boxes of every shape, so a label can avoid covering one
    const shapeBoxes = [];
    for (const shape of S.record.shapes) {
      const b = Geom.bounds(shape);
      if (!b) { shapeBoxes.push(null); continue; }
      const [x1, y1] = toScreen(b.x1, b.y1);
      const [x2, y2] = toScreen(b.x2, b.y2);
      shapeBoxes.push({ x: x1, y: y1, w: x2 - x1, h: y2 - y1 });
    }

    const overlap = (a, b) => {
      if (!a || !b) return 0;
      const ox = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
      const oy = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
      return ox > 0 && oy > 0 ? ox * oy : 0;
    };

    const placed = [];
    S.record.shapes.forEach((shape, index) => {
      const sb = shapeBoxes[index];
      if (!sb) return;
      const text = shape.label || 'unlabelled';
      const boxW = ctx.measureText(text).width + 12;
      const boxH = fontSize + 7;

      const candidates = [
        { x: sb.x,                 y: sb.y - boxH - 3 },   // above, left aligned
        { x: sb.x + 2,             y: sb.y + 2 },          // inside, top left
        { x: sb.x,                 y: sb.y + sb.h + 3 },   // below
        { x: sb.x + sb.w - boxW,   y: sb.y - boxH - 3 },   // above, right aligned
      ];

      let best = null;
      for (const c of candidates) {
        const rect = { x: Geom.clamp(c.x, 2, w - boxW - 2),
                       y: c.y, w: boxW, h: boxH };
        if (rect.y < 2 || rect.y + boxH > h - 2) continue;
        if (placed.some(pr => overlap(rect, pr) > 0)) continue;
        let cost = 0;
        shapeBoxes.forEach((other, j) => { if (j !== index) cost += overlap(rect, other); });
        if (!best || cost < best.cost) best = { rect, cost };
        if (cost === 0) break;
      }
      if (!best) return;

      const { rect } = best;
      placed.push(rect);
      const color = State.colorFor(shape.label);
      ctx.fillStyle = 'rgba(10,12,16,.88)';
      roundRect(rect.x, rect.y, boxW, boxH, 3);
      ctx.fill();
      ctx.fillStyle = color;
      ctx.fillRect(rect.x, rect.y, 2.5, boxH);
      ctx.fillStyle = shape.label ? '#E2E8F1' : css('--warn');
      ctx.fillText(text, rect.x + 8, rect.y + boxH / 2 + .5);
    });
  }

  function roundRect(x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function drawCrosshair() {
    const { w, h } = size();
    const [sx, sy] = toScreen(cursor[0], cursor[1]);
    ctx.save();
    ctx.strokeStyle = 'rgba(220,227,237,.22)';
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 5]);
    ctx.beginPath();
    ctx.moveTo(sx + .5, 0); ctx.lineTo(sx + .5, h);
    ctx.moveTo(0, sy + .5); ctx.lineTo(w, sy + .5);
    ctx.stroke();
    ctx.restore();
  }

  function drawMinimap() {
    const host = document.getElementById('minimap');
    if (!S.imageW || !S.image) { host.hidden = true; return; }
    const { w, h } = size();
    const visible = (S.imageW * view.scale > w * 1.05) || (S.imageH * view.scale > h * 1.05);
    host.hidden = !visible;
    if (!visible) return;

    const mw = 156, mh = Math.max(40, Math.round(mw * S.imageH / S.imageW));
    if (mini.width !== mw * dpr) { mini.width = mw * dpr; mini.height = mh * dpr; }
    mini.style.height = mh + 'px';
    mctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    mctx.clearRect(0, 0, mw, mh);
    mctx.drawImage(S.image, 0, 0, mw, mh);

    const k = mw / S.imageW;
    const [ix, iy] = toImage(0, 0);
    const [jx, jy] = toImage(w, h);
    mctx.strokeStyle = css('--signal-hi');
    mctx.lineWidth = 1.5;
    mctx.strokeRect(ix * k, iy * k, (jx - ix) * k, (jy - iy) * k);
  }

  function hexA(hex, alpha) {
    const m = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(hex || '');
    if (!m) return `rgba(140,152,175,${alpha})`;
    return `rgba(${parseInt(m[1],16)},${parseInt(m[2],16)},${parseInt(m[3],16)},${alpha})`;
  }

  return { init, invalidate, resize, fit, zoomAt, zoomBy, zoomTo, pan, view, size,
           toScreen, toImage, eventPoint, setCursor, setOverlay, hexA,
           element: () => cv };
})();
