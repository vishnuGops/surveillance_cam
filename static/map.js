// The survey map behind the page: contour lines traced from a noise field over a dashed grid.
// Ported from vishnugops.com (src/components/ds/contour.ts and Terrain.tsx). There it drifts;
// here it is one still drawing, so the cameras are the only thing moving and it costs nothing
// while video plays. Drawn in the text colour, so it follows the theme. Decorative.
(() => {
  const SCALE = 1 / 250;
  const STEP = 0.072;
  const LEVELS = 22;
  const DRIFT = { x: 90, y: 40 };
  const SUMMIT = 0.62;
  const SUMMIT_REACH = 4;
  function permutation(seed = 1234567) {
    const p = Array.from({ length: 256 }, (_, i) => i);
    let s = seed % 2147483647 || 1;
    for (let i = 255; i > 0; i--) {
      s = s * 16807 % 2147483647;
      const j = s % (i + 1);
      [p[i], p[j]] = [p[j], p[i]];
    }
    const out = new Uint8Array(512);
    for (let i = 0; i < 512; i++) out[i] = p[i & 255];
    return out;
  }
  const fade = (t) => t * t * t * (t * (t * 6 - 15) + 10);
  const lerp = (a, b, t) => a + t * (b - a);
  const grad = (h, x, y, z) => {
    h &= 15;
    const u = h < 8 ? x : y;
    const v = h < 4 ? y : h === 12 || h === 14 ? x : z;
    return (h & 1 ? -u : u) + (h & 2 ? -v : v);
  };
  function noise(P, x, y, z) {
    const fx = Math.floor(x), fy = Math.floor(y), fz = Math.floor(z);
    const X = fx & 255, Y = fy & 255, Z = fz & 255;
    x -= fx;
    y -= fy;
    z -= fz;
    const u = fade(x), v = fade(y), w = fade(z);
    const A = P[X] + Y, AA = P[A] + Z, AB = P[A + 1] + Z, B = P[X + 1] + Y, BA = P[B] + Z, BB = P[B + 1] + Z;
    return lerp(
      lerp(lerp(grad(P[AA], x, y, z), grad(P[BA], x - 1, y, z), u), lerp(grad(P[AB], x, y - 1, z), grad(P[BB], x - 1, y - 1, z), u), v),
      lerp(lerp(grad(P[AA + 1], x, y, z - 1), grad(P[BA + 1], x - 1, y, z - 1), u), lerp(grad(P[AB + 1], x, y - 1, z - 1), grad(P[BB + 1], x - 1, y - 1, z - 1), u), v),
      w
    );
  }
  const TABLE = permutation();
  function height(px, py, t) {
    const x = px * SCALE, y = py * SCALE;
    return noise(TABLE, x, y, t) + 0.48 * noise(TABLE, x * 2.03 + 11.3, y * 2.03 + 4.1, t * 1.25 + 3.7) + 0.2 * noise(TABLE, x * 4.1 + 7.7, y * 4.1 + 19.2, t * 1.6 + 9.1);
  }
  function sample(w, h, t, seed, cell, scroll) {
    const nx = Math.ceil(w / cell) + 2, ny = Math.ceil(h / cell) + 2;
    const ox = seed * 537 + t * DRIFT.x, oy = seed * 311 + t * DRIFT.y + scroll;
    const F = new Float32Array(nx * ny);
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) F[j * nx + i] = height(i * cell + ox, j * cell + oy, t);
    return { F, nx, ny, cell };
  }
  const H = (nx, i, j) => 2 * (j * nx + i);
  const V = (nx, i, j) => 2 * (j * nx + i) + 1;
  function cellPieces({ F, nx }, i, j, lv, out) {
    const a = F[j * nx + i], b = F[j * nx + i + 1], c = F[(j + 1) * nx + i + 1], d = F[(j + 1) * nx + i];
    const k = (a > lv ? 8 : 0) | (b > lv ? 4 : 0) | (c > lv ? 2 : 0) | (d > lv ? 1 : 0);
    if (k === 0 || k === 15) return;
    const T = H(nx, i, j), R = V(nx, i + 1, j), Bo = H(nx, i, j + 1), L = V(nx, i, j);
    switch (k) {
      case 1:
      case 14:
        out.push(L, Bo);
        break;
      case 2:
      case 13:
        out.push(Bo, R);
        break;
      case 3:
      case 12:
        out.push(L, R);
        break;
      case 4:
      case 11:
        out.push(T, R);
        break;
      case 6:
      case 9:
        out.push(T, Bo);
        break;
      case 7:
      case 8:
        out.push(L, T);
        break;
      case 5:
        if ((a + b + c + d) / 4 > lv) out.push(L, T, Bo, R);
        else out.push(T, R, L, Bo);
        break;
      case 10:
        if ((a + b + c + d) / 4 > lv) out.push(T, R, L, Bo);
        else out.push(L, T, Bo, R);
        break;
    }
  }
  function stitch(pieces, { first, second }) {
    const n = pieces.length / 2;
    for (let s = 0; s < n; s++) {
      for (let end = 0; end < 2; end++) {
        const e = pieces[2 * s + end];
        if (first[e] < 0) first[e] = s;
        else second[e] = s;
      }
    }
    const used = new Uint8Array(n);
    const walk = (from) => {
      const out = [];
      let cur = from;
      for (; ; ) {
        const a = first[cur], b = second[cur];
        const s = a >= 0 && !used[a] ? a : b >= 0 && !used[b] ? b : -1;
        if (s < 0) return out;
        used[s] = 1;
        cur = pieces[2 * s] === cur ? pieces[2 * s + 1] : pieces[2 * s];
        out.push(cur);
      }
    };
    const lines = [];
    for (let s = 0; s < n; s++) {
      if (used[s]) continue;
      used[s] = 1;
      const e1 = pieces[2 * s], e2 = pieces[2 * s + 1];
      const fwd = walk(e2);
      const back = walk(e1);
      lines.push(back.reverse().concat([e1, e2], fwd));
    }
    for (const e of pieces) first[e] = second[e] = -1;
    return lines;
  }
  function edgePoint({ F, nx, cell }, e, lv) {
    const horizontal = !(e & 1), q = e >> 1, i = q % nx, j = q / nx | 0;
    const f0 = F[j * nx + i], f1 = horizontal ? F[j * nx + i + 1] : F[(j + 1) * nx + i];
    const t = (lv - f0) / (f1 - f0);
    return horizontal ? [(i + t) * cell, j * cell] : [i * cell, (j + t) * cell];
  }
  const kindOf = (k) => {
    const m = (k % 5 + 5) % 5;
    return m === 0 ? "index" : m === 3 ? "dash" : "line";
  };
  function contourMap(w, h, t, seed, cell, scroll) {
    const field = sample(w, h, t, seed, cell, scroll);
    const { F, nx, ny } = field;
    const buckets = Array.from({ length: 2 * LEVELS + 1 }, () => []);
    for (let j = 0; j < ny - 1; j++) {
      for (let i = 0; i < nx - 1; i++) {
        const a = F[j * nx + i], b = F[j * nx + i + 1], c = F[(j + 1) * nx + i + 1], d = F[(j + 1) * nx + i];
        const lo = Math.max(-LEVELS, Math.floor(Math.min(a, b, c, d) / STEP));
        const hi = Math.min(LEVELS, Math.ceil(Math.max(a, b, c, d) / STEP));
        for (let k = lo; k <= hi; k++) buckets[k + LEVELS].push(j * nx + i);
      }
    }
    const edges = 2 * nx * ny;
    const scratch = { first: new Int32Array(edges).fill(-1), second: new Int32Array(edges).fill(-1) };
    const levels = [];
    for (let k = -LEVELS; k <= LEVELS; k++) {
      const cells = buckets[k + LEVELS];
      if (!cells.length) continue;
      const lv = k * STEP;
      const pieces = [];
      for (const c of cells) cellPieces(field, c % nx, c / nx | 0, lv, pieces);
      const lines = [];
      for (const ids of stitch(pieces, scratch)) {
        if (ids.length <= 3) continue;
        const pts = new Array(ids.length * 2);
        ids.forEach((e, n) => {
          const [x, y] = edgePoint(field, e, lv);
          pts[2 * n] = x;
          pts[2 * n + 1] = y;
        });
        lines.push(pts);
      }
      if (lines.length) levels.push({ kind: kindOf(k), lines });
    }
    return { levels, summits: summits(field) };
  }
  function summits({ F, nx, ny, cell }) {
    const out = [];
    const r = SUMMIT_REACH;
    for (let j = r; j < ny - r; j += 2) {
      for (let i = r; i < nx - r; i += 2) {
        const v = F[j * nx + i];
        if (v < SUMMIT) continue;
        let top = true;
        for (let dj = -r; dj <= r && top; dj++)
          for (let di = -r; di <= r; di++)
            if ((di || dj) && F[(j + dj) * nx + i + di] > v) {
              top = false;
              break;
            }
        if (top) out.push([i * cell, j * cell]);
      }
    }
    return out;
  }
  function smooth(pts, move, curve, to) {
    const n = pts.length / 2;
    move(pts[0], pts[1]);
    for (let i = 1; i < n - 1; i++)
      curve(pts[2 * i], pts[2 * i + 1], (pts[2 * i] + pts[2 * i + 2]) / 2, (pts[2 * i + 1] + pts[2 * i + 3]) / 2);
    to(pts[2 * n - 2], pts[2 * n - 1]);
  }

  // ---------------- PAINT ----------------
  const SEED = 3;
  const GRID = 168; // px between the grid lines
  const ALPHA = { line: 0.1, index: 0.18, dash: 0.12, grid: 0.08, mark: 0.18 };
  const canvas = document.querySelector(".map canvas");
  const ctx = canvas.getContext("2d");
  let drawnW = 0;
  let drawnH = 0;

  function stroke(alpha, width, dash, path) {
    ctx.globalAlpha = alpha;
    ctx.lineWidth = width;
    ctx.setLineDash(dash);
    ctx.beginPath();
    path();
    ctx.stroke();
  }

  function cross(x, y, r) {
    ctx.moveTo(x - r, y);
    ctx.lineTo(x + r, y);
    ctx.moveTo(x, y - r);
    ctx.lineTo(x, y + r);
  }

  function draw(w, h) {
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    drawnW = w;
    drawnH = h;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    canvas.style.width = `${w}px`;
    canvas.style.height = `${h}px`;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.lineJoin = ctx.lineCap = "round";
    ctx.strokeStyle = getComputedStyle(canvas).color;

    const cell = Math.max(5, Math.ceil(Math.sqrt((w * h) / 60000)));
    const map = contourMap(w, h, 0, SEED, cell, 0);
    map.levels.forEach((level) => {
      stroke(ALPHA[level.kind], level.kind === "index" ? 1.7 : 1, level.kind === "dash" ? [5, 5] : [], () => {
        level.lines.forEach((line) =>
          smooth(
            line,
            (x, y) => ctx.moveTo(x, y),
            (cx, cy, x, y) => ctx.quadraticCurveTo(cx, cy, x, y),
            (x, y) => ctx.lineTo(x, y)
          )
        );
      });
    });
    stroke(ALPHA.mark, 1.3, [], () => map.summits.forEach(([x, y]) => cross(x, y, 5)));

    const gx = (SEED * 61) % GRID;
    const gy = (SEED * 97) % GRID;
    stroke(ALPHA.grid, 1, [7, 7], () => {
      for (let x = gx; x < w; x += GRID) {
        ctx.moveTo(x, 0);
        ctx.lineTo(x, h);
      }
      for (let y = gy; y < h; y += GRID) {
        ctx.moveTo(0, y);
        ctx.lineTo(w, y);
      }
    });
    stroke(ALPHA.mark, 1, [], () => {
      for (let x = gx; x < w; x += GRID) for (let y = gy; y < h; y += GRID) cross(x, y, 4.5);
    });
  }

  // A phone browser hiding its address bar only changes the height a little: the spare
  // 160px covers that without a redraw.
  function fit() {
    const w = window.innerWidth;
    const h = window.innerHeight;
    if (w !== drawnW || h > drawnH) draw(w, h + 160);
  }

  let timer = 0;
  window.addEventListener("resize", () => {
    window.clearTimeout(timer);
    timer = window.setTimeout(fit, 120);
  });
  const redraw = () => draw(drawnW, drawnH);
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", redraw);
  new MutationObserver(redraw).observe(document.documentElement, { attributeFilter: ["data-theme"] });
  fit();
})();
