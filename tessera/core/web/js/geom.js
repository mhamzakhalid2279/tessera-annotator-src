/* Geometry shared by the canvas, the tools and the property panel.
   All coordinates here are image-space pixels. Screen conversion lives in
   canvas.js and nowhere else. */
const Geom = (() => {

  const clamp = (v, lo, hi) => v < lo ? lo : (v > hi ? hi : v);
  const dist  = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);

  function bounds(shape) {
    const pts = outline(shape);
    if (!pts.length) return null;
    let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
    for (const [x, y] of pts) {
      if (x < x1) x1 = x; if (y < y1) y1 = y;
      if (x > x2) x2 = x; if (y > y2) y2 = y;
    }
    return { x1, y1, x2, y2, w: x2 - x1, h: y2 - y1 };
  }

  /* The drawable outline of any shape, sampled where it is curved. */
  function outline(shape, steps = 48) {
    const p = shape.points || [], pr = shape.props || {};
    switch (shape.type) {
      case 'bbox': {
        if (p.length < 2) return [];
        const [x1, y1] = p[0], [x2, y2] = p[1];
        return [[x1, y1], [x2, y1], [x2, y2], [x1, y2]];
      }
      case 'circle': {
        if (!p.length) return [];
        const [cx, cy] = p[0], r = pr.r || 0, out = [];
        for (let i = 0; i < steps; i++) {
          const t = (i / steps) * Math.PI * 2;
          out.push([cx + r * Math.cos(t), cy + r * Math.sin(t)]);
        }
        return out;
      }
      case 'ellipse': {
        if (!p.length) return [];
        const [cx, cy] = p[0], rx = pr.rx || 0, ry = pr.ry || 0;
        const rot = (pr.rot || 0) * Math.PI / 180, cs = Math.cos(rot), sn = Math.sin(rot), out = [];
        for (let i = 0; i < steps; i++) {
          const t = (i / steps) * Math.PI * 2;
          const dx = rx * Math.cos(t), dy = ry * Math.sin(t);
          out.push([cx + dx * cs - dy * sn, cy + dx * sn + dy * cs]);
        }
        return out;
      }
      default: return p;
    }
  }

  const isClosed = (t) => t === 'bbox' || t === 'rbox' || t === 'polygon' ||
                          t === 'circle' || t === 'ellipse';

  /* Inner rings. A stroke drawn around a hollow centre keeps the hollow. */
  const holes = (shape) => {
    const list = (shape.props && shape.props.holes) || [];
    return list.filter(ring => ring && ring.length >= 3);
  };

  /* Every ring of a shape, outer first. */
  const rings = (shape) => [outline(shape)].concat(holes(shape));

  function ringArea(pts) {
    if (pts.length < 3) return 0;
    let sum = 0;
    for (let i = 0; i < pts.length; i++) {
      const [x1, y1] = pts[i], [x2, y2] = pts[(i + 1) % pts.length];
      sum += x1 * y2 - x2 * y1;
    }
    return Math.abs(sum) / 2;
  }

  function area(shape) {
    let total = ringArea(outline(shape));
    for (const ring of holes(shape)) total -= ringArea(ring);
    return Math.max(0, total);
  }

  function pointInPoly(pt, poly) {
    let inside = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const [xi, yi] = poly[i], [xj, yj] = poly[j];
      if ((yi > pt[1]) !== (yj > pt[1]) &&
          pt[0] < ((xj - xi) * (pt[1] - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  }

  function distToSegment(p, a, b) {
    const dx = b[0] - a[0], dy = b[1] - a[1];
    const len2 = dx * dx + dy * dy;
    if (!len2) return dist(p, a);
    let t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / len2;
    t = clamp(t, 0, 1);
    return Math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy));
  }

  function distToOutline(p, shape) {
    const pts = outline(shape);
    if (pts.length === 1) return dist(p, pts[0]);
    let best = Infinity;
    const n = pts.length, last = isClosed(shape.type) ? n : n - 1;
    for (let i = 0; i < last; i++) {
      best = Math.min(best, distToSegment(p, pts[i], pts[(i + 1) % n]));
    }
    return best;
  }

  /* Hit test: inside a filled shape, or within `tol` of its outline. */
  function hit(p, shape, tol) {
    if (shape.type === 'point') return dist(p, shape.points[0]) <= tol + 5;
    if (isClosed(shape.type) && pointInPoly(p, outline(shape))) {
      // a click through the hollow centre should fall through to whatever is
      // behind, not select the ring
      for (const ring of holes(shape)) {
        if (pointInPoly(p, ring)) return distToOutline(p, shape) <= tol ||
                                        ringNear(p, ring, tol);
      }
      return true;
    }
    return distToOutline(p, shape) <= tol;
  }

  function ringNear(p, ring, tol) {
    for (let i = 0; i < ring.length; i++) {
      if (distToSegment(p, ring[i], ring[(i + 1) % ring.length]) <= tol) return true;
    }
    return false;
  }

  /* Which handle, if any, is under the cursor. Returns an index into
     handles(shape) or -1. */
  function handleAt(p, shape, tol) {
    const hs = handles(shape);
    for (let i = 0; i < hs.length; i++) if (dist(p, hs[i].at) <= tol) return i;
    return -1;
  }

  /* Draggable control points. `role` tells the tool what dragging means. */
  function handles(shape) {
    const p = shape.points || [], pr = shape.props || {};
    if (shape.type === 'bbox' && p.length >= 2) {
      const [x1, y1] = p[0], [x2, y2] = p[1];
      const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
      return [
        { at: [x1, y1], role: 'corner', i: 0 }, { at: [mx, y1], role: 'edge-n' },
        { at: [x2, y1], role: 'corner', i: 1 }, { at: [x2, my], role: 'edge-e' },
        { at: [x2, y2], role: 'corner', i: 2 }, { at: [mx, y2], role: 'edge-s' },
        { at: [x1, y2], role: 'corner', i: 3 }, { at: [x1, my], role: 'edge-w' },
      ];
    }
    if (shape.type === 'circle' && p.length) {
      const [cx, cy] = p[0], r = pr.r || 0;
      return [{ at: [cx, cy], role: 'center' }, { at: [cx + r, cy], role: 'radius' }];
    }
    if (shape.type === 'ellipse' && p.length) {
      const [cx, cy] = p[0], rx = pr.rx || 0, ry = pr.ry || 0;
      const rot = (pr.rot || 0) * Math.PI / 180, cs = Math.cos(rot), sn = Math.sin(rot);
      const at = (dx, dy) => [cx + dx * cs - dy * sn, cy + dx * sn + dy * cs];
      return [{ at: [cx, cy], role: 'center' }, { at: at(rx, 0), role: 'rx' },
              { at: at(0, ry), role: 'ry' }, { at: at(0, -ry - 22), role: 'rotate' }];
    }
    if (shape.type === 'rbox' && p.length === 4) {
      const cx = (p[0][0] + p[2][0]) / 2, cy = (p[0][1] + p[2][1]) / 2;
      const mx = (p[0][0] + p[1][0]) / 2, my = (p[0][1] + p[1][1]) / 2;
      const dx = mx - cx, dy = my - cy, len = Math.hypot(dx, dy) || 1;
      return p.map((at, i) => ({ at, role: 'vertex', i }))
        .concat([{ at: [mx + dx / len * 22, my + dy / len * 22], role: 'rotate' }]);
    }
    return p.map((at, i) => ({ at, role: 'vertex', i }));
  }

  /* Insert a vertex on the nearest edge — used by the edit tool. */
  function insertVertex(shape, p) {
    const pts = shape.points;
    if (!pts || pts.length < 2) return -1;
    let best = Infinity, at = -1;
    const closed = isClosed(shape.type);
    const last = closed ? pts.length : pts.length - 1;
    for (let i = 0; i < last; i++) {
      const d = distToSegment(p, pts[i], pts[(i + 1) % pts.length]);
      if (d < best) { best = d; at = i + 1; }
    }
    if (at < 0) return -1;
    pts.splice(at, 0, [p[0], p[1]]);
    return at;
  }

  /* Douglas–Peucker. Keeps traced brush outlines to a workable vertex count. */
  function simplify(pts, eps) {
    if (pts.length < 3) return pts;
    const keep = new Array(pts.length).fill(false);
    keep[0] = keep[pts.length - 1] = true;
    const stack = [[0, pts.length - 1]];
    while (stack.length) {
      const [s, e] = stack.pop();
      let maxD = 0, idx = -1;
      for (let i = s + 1; i < e; i++) {
        const d = distToSegment(pts[i], pts[s], pts[e]);
        if (d > maxD) { maxD = d; idx = i; }
      }
      if (maxD > eps && idx > 0) { keep[idx] = true; stack.push([s, idx], [idx, e]); }
    }
    return pts.filter((_, i) => keep[i]);
  }

  /* Moore-neighbour contour trace over a boolean mask. Turns a brush stroke
     into a polygon so it exports exactly like a hand-drawn one. */
  function traceMask(mask, w, h) {
    let start = -1;
    for (let i = 0; i < mask.length; i++) if (mask[i]) { start = i; break; }
    if (start < 0) return [];
    const sx = start % w, sy = (start / w) | 0;
    const dirs = [[1,0],[1,1],[0,1],[-1,1],[-1,0],[-1,-1],[0,-1],[1,-1]];
    const on = (x, y) => x >= 0 && y >= 0 && x < w && y < h && mask[y * w + x];
    const out = [[sx, sy]];
    let cx = sx, cy = sy, dir = 6, guard = w * h * 4;
    while (guard-- > 0) {
      let moved = false;
      for (let k = 0; k < 8; k++) {
        const d = (dir + 6 + k) % 8, [dx, dy] = dirs[d];
        if (on(cx + dx, cy + dy)) {
          cx += dx; cy += dy; dir = d; out.push([cx, cy]); moved = true; break;
        }
      }
      if (!moved) break;
      if (cx === sx && cy === sy && out.length > 2) break;
    }
    return out;
  }

  return { clamp, dist, bounds, outline, holes, rings, isClosed, area,
           ringArea, pointInPoly,
           distToSegment, distToOutline, hit, handles, handleAt,
           insertVertex, simplify, traceMask };
})();
