import { Color, DirectionalLight, Euler, Group, IcosahedronGeometry, InstancedMesh, Matrix4, Mesh, MeshStandardMaterial, PerspectiveCamera, Scene, Vector3, type WebGLRenderer } from 'three';
import { skyLight, type Show } from './stage';

type Dot = [x: number, y: number, z: number, color: string, size?: number];
const N = 2600;
const DEEP = '#0b45e6', BLUE = '#1f7bff', SKY = '#7cc8ff', ICE = '#dff1ff', VIOLET = '#6d63ff', MINT = '#27cfc0';

/** 固定的随机数：每次打开拼出来的都一样。 */
function dice(seed: number) {
  return () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; };
}
const between = (a: number, b: number, k: number) => a + (b - a) * k;
const GOLD = Math.PI * (3 - Math.sqrt(5));

// 均匀铺开的几种面。随机撒会一簇一簇的，看不清形状
const ball = (n: number, [cx, cy, cz]: readonly (number | string)[], R: number, color: string, size?: number): Dot[] => Array.from({ length: n }, (_, i) => {
  const y = 1 - 2 * (i + .5) / n, q = Math.sqrt(1 - y * y);
  return [+cx + Math.cos(i * GOLD) * q * R, +cy + y * R, +cz + Math.sin(i * GOLD) * q * R, color, size];
});
const disc = (n: number, y: number, R: number, color: string): Dot[] => Array.from({ length: n }, (_, i) => {
  const q = Math.sqrt((i + .5) / n) * R;
  return [Math.cos(i * GOLD) * q, y, Math.sin(i * GOLD) * q, color];
});
/** 0 到 1 的方格里均匀的第 i 个点。 */
const spread = (i: number): [number, number] => [(i * .7548776662) % 1, (i * .5698402910) % 1];

/** 一个对话气泡，中间三个点。 */
function bubble(): Dot[] {
  const dots = [-.85, 0, .85].flatMap((x) => ball(110, [x, .34, .5], .25, '#ffffff'));
  const inBody = (x: number, y: number) => Math.hypot(Math.max(Math.abs(x) - 1.35, 0), Math.max(Math.abs(y - .34) - .65, 0));
  for (let i = 0; dots.length < N; i++) {
    const [u, v] = spread(i), x = between(-2, 2, u), y = between(-1.75, 1.64, v), edge = inBody(x, y);
    const tail = y <= -.9 && x > -1.2 && x < -.35 + (y + .9) * .8;
    if (edge > .65 && !tail) continue;
    const z = edge > .56 && !tail ? between(-.42, .42, (i * .618034) % 1) : i % 6 ? .42 : -.42;
    dots.push([x, y, z, y > .85 ? '#3c93ff' : y > .3 ? BLUE : y > -.4 ? '#165ff5' : DEEP]);
  }
  return dots;
}

const HUBS: [number, number, number, number, string][] = [[0, 0, 0, .74, DEEP], [-1.75, .85, .3, .38, BLUE], [1.65, 1.05, -.3, .44, VIOLET], [1.85, -.75, .4, .36, SKY],
  [-1.45, -1.05, -.2, .42, MINT], [.15, 1.65, .3, .3, SKY], [.35, -1.6, .2, .33, BLUE]];
/** 引用：中间是回答，四周是来源，线连着。 */
function web(): Dot[] {
  const area = HUBS.reduce((s, h) => s + h[3] ** 2, 0), dots = HUBS.slice(1).flatMap(([x, y, z]) => Array.from({ length: 70 }, (_, i): Dot => {
    const k = i / 69;
    return [x * k, y * k, z * k, k > .5 ? SKY : BLUE, .62];
  }));
  const left = N - dots.length;
  for (const h of HUBS.slice(1)) dots.push(...ball(Math.floor(left * h[3] ** 2 / area), h, h[3], h[4]));
  return [...dots, ...ball(N - dots.length, HUBS[0], HUBS[0][3], DEEP)];
}

/** 资料库：三层圆盘，每层前面一道亮线。 */
function store(): Dot[] {
  const dots: Dot[] = [], R = 1.5, side = 640;
  [DEEP, BLUE, SKY].forEach((color, layer) => {
    const y = (layer - 1) * 1.08;
    dots.push(...disc(layer === 2 ? 360 : 120, y + .36, R, layer === 2 ? ICE : color));
    for (let i = 0; i < side; i++) {
      const [u, v] = spread(i), a = u * Math.PI * 2;
      dots.push([Math.cos(a) * R, y - .36 + v * .72, Math.sin(a) * R, color]);
    }
    for (let i = 0; i < 24; i++) { const a = 1.25 + i * .036; dots.push([Math.cos(a) * (R + .05), y, Math.sin(a) * (R + .05), '#ffffff', 1.15]); }
  });
  return [...dots, ...ball(Math.max(0, N - dots.length), [0, 0, 0], .3, DEEP)];
}

/** 变好：四根一根比一根高的柱子，一支往上的箭头。 */
function climb(): Dot[] {
  const dots: Dot[] = [], line = (n: number, at: (k: number) => [number, number]) => {
    for (let i = 0; i < n; i++) { const [x, y] = at(i / (n - 1)); for (const d of [-.05, 0, .05]) dots.push([x - d, y + d - .3, .8, MINT, .95]); }
  };
  line(90, (k) => [between(-1.95, 1.5, k), between(-.35, 1.75, k ** 1.5)]);
  line(20, (k) => [1.55 - k * .66, 1.82 - k * .1]); line(20, (k) => [1.55 - k * .08, 1.82 - k * .7]);
  const tall = [.7, 1.2, 1.75, 2.35], faces = tall.map((h) => .62 * .62 + 4 * .62 * h), all = faces.reduce((a, b) => a + b, 0), left = N - dots.length;
  tall.forEach((h, i) => {
    const n = i === 3 ? N - dots.length : Math.floor(left * faces[i] / all), top = Math.round(n * .62 * .62 / faces[i]), x0 = -1.5 + i;
    for (let k = 0; k < n; k++) {
      const [u, v] = spread(k);
      if (k < top) { dots.push([x0 + (u - .5) * .62, h - 1.65, (v - .5) * .62, ICE]); continue; }
      const side = Math.floor(u * 4), w = (u * 4 % 1 - .5) * .62, y = v * h - 1.65, color = [SKY, '#4ea6ff', BLUE, DEEP][i];
      dots.push(side === 0 ? [x0 + w, y, .31, color] : side === 1 ? [x0 + w, y, -.31, color] : [x0 + (side === 2 ? .31 : -.31), y, w, color]);
    }
  });
  return dots;
}

// ---- 四步流程用的 ----
/** 一根圆棍，躺在画面里。 */
const rod = (n: number, [ax, ay]: number[], [bx, by]: number[], R: number, color: string, z = 0): Dot[] => {
  const len = Math.hypot(bx - ax, by - ay), dx = (bx - ax) / len, dy = (by - ay) / len;
  return Array.from({ length: n }, (_, i) => {
    const [u, v] = spread(i), a = v * Math.PI * 2, out = Math.cos(a) * R;
    return [ax + dx * len * u - dy * out, ay + dy * len * u + dx * out, z + Math.sin(a) * R, color];
  });
};
/** 一段圆环，从角 from 到角 to。 */
const bend = (n: number, [cx, cy]: number[], big: number, R: number, from: number, to: number, color: string): Dot[] => Array.from({ length: n }, (_, i) => {
  const [u, v] = spread(i), a = between(from, to, u), b = v * Math.PI * 2, far = big + Math.cos(b) * R;
  return [cx + Math.cos(a) * far, cy + Math.sin(a) * far, Math.sin(b) * R, color];
});
const tick = (n: number, [x, y]: number[], s: number, z: number, color: string) =>
  [...rod(Math.round(n * .36), [x - .55 * s, y], [x - .14 * s, y - .42 * s], .1 * s, color, z), ...rod(Math.round(n * .64), [x - .14 * s, y - .42 * s], [x + .62 * s, y + .5 * s], .1 * s, color, z)];
/** 一块有厚度的板。cut 说这一点是什么颜色，没有就是空的。 */
function slab(n: number, [w, h]: number[], thick: number, cut: (x: number, y: number) => string | null): Dot[] {
  const dots: Dot[] = [];
  for (let i = 0; dots.length < n && i < n * 20; i++) {
    const [u, v] = spread(i), x = (u - .5) * w, y = (v - .5) * h, color = cut(x, y);
    if (!color) continue;
    const rim = [[.09, 0], [-.09, 0], [0, .09], [0, -.09]].some(([a, b]) => !cut(x + a, y + b));
    dots.push([x, y, rim ? between(-thick, thick, (i * .618034) % 1) : i % 6 ? thick : -thick, color]);
  }
  return dots;
}

/** 记录回答：写满字的一页纸，一支笔。 */
function page(): Dot[] {
  const pen = [...rod(250, [.62, -1.12], [1.72, .5], .17, MINT, .5), ...rod(40, [.47, -1.34], [.62, -1.12], .08, '#ffffff', .5)];
  const sheet = slab(N - pen.length, [2.7, 3.6], .16, (x, y) => {
    if (x - 1.35 + y - 1.8 > -.75 || Math.hypot(Math.max(Math.abs(x) - 1.13, 0), Math.max(Math.abs(y) - 1.58, 0)) > .22) return null;
    const line = [1.1, .55, 0, -.55, -1.1].findIndex((at) => Math.abs(y - at) < .1);
    return line >= 0 && x > -.95 && x < [.1, .9, .7, .9, .2][line] ? '#ffffff' : y > .7 ? '#3c93ff' : y > -.6 ? BLUE : DEEP;
  });
  return [...sheet.map(([x, y, z, c]): Dot => [x - .3, y, z, c]), ...pen];
}

/** 核对依据：放大镜里一个勾。 */
function lens(): Dot[] {
  const at = [-.4, .45], mark = tick(330, at, 1.1, .16, MINT), grip = rod(620, [.62, -.57], [1.6, -1.55], .24, DEEP), neck = rod(90, [.42, -.37], [.62, -.57], .13, SKY);
  const pane = disc(420, 0, 1.08, ICE).map(([x, , z]): Dot => [at[0] + x, at[1] + z, 0, ICE, .8]);
  return [...mark, ...grip, ...neck, ...pane, ...bend(N - mark.length - grip.length - neck.length - pane.length, at, 1.28, .2, 0, Math.PI * 2, BLUE)];
}

/** 补充资料：四块拼图，最后一块正要放进去。 */
function puzzle(): Dot[] {
  const S = 1.42, knobs: [number, number, number][] = [[.17, .71, 0], [-.17, -.71, 3], [-.71, .17, 2], [.71, -.17, 1]]; // 凸出来的地方，各归哪一块
  const colors = [BLUE, MINT, SKY, DEEP];
  const owner = (x: number, y: number) => {
    if (Math.abs(x) > S || Math.abs(y) > S) return -1;
    const k = knobs.find(([a, b]) => Math.hypot(x - a, y - b) < .27);
    return k ? k[2] : (x > 0 ? 1 : 0) + (y > 0 ? 0 : 2);
  };
  return slab(N, [S * 2, S * 2], .2, (x, y) => {
    const o = owner(x, y);
    return o < 0 || [[.045, 0], [-.045, 0], [0, .045], [0, -.045]].some(([a, b]) => { const p = owner(x + a, y + b); return p >= 0 && p !== o; }) ? null : colors[o];
  }).map(([x, y, z, c]): Dot => c === MINT ? [x + .36, y + .34, z + .35, c] : [x - .16, y - .16, z, c]);
}

/** 同题复测：两个箭头转一圈，中间一个勾。 */
function again(): Dot[] {
  const mark = tick(420, [0, 0], 1.25, 0, MINT), R = 1.5;
  const half = (turn: number, color: string, n: number): Dot[] => {
    const end = turn + 2.35, head = Math.round(n * .3), tip = [Math.cos(end) * R, Math.sin(end) * R], go = [-Math.sin(end), Math.cos(end)];
    const cone = Array.from({ length: head }, (_, i): Dot => {
      const [u, v] = spread(i), k = 1 - Math.sqrt(1 - u), a = v * Math.PI * 2, r = .46 * (1 - k), out = Math.cos(a) * r;
      return [tip[0] + go[0] * k * .8 - go[1] * out, tip[1] + go[1] * k * .8 + go[0] * out, Math.sin(a) * r, color];
    });
    return [...cone, ...bend(n - head, [0, 0], R, .19, turn, end, color)];
  };
  const left = N - mark.length;
  return [...mark, ...half(.35, BLUE, left >> 1), ...half(.35 + Math.PI, DEEP, left - (left >> 1))];
}

const SETS = { features: [bubble, web, store, climb], steps: [page, lens, puzzle, again] };
export type SwarmSet = keyof typeof SETS;

/** 一群小球，换到下一个时飞散，再拼成另一个样子。 */
export function swarm(renderer: WebGLRenderer, set: SwarmSet): Show & { shape(i: number): void } {
  const scene = new Scene(), camera = new PerspectiveCamera(30, 1, .1, 40), all = new Group();
  scene.environment = skyLight(renderer);
  const sun = new DirectionalLight('#ffffff', 1.6);
  sun.position.set(-3, 6, 5);
  scene.add(sun, all);
  camera.position.set(0, .5, 9.6); camera.lookAt(0, 0, 0);

  const balls = new InstancedMesh(new IcosahedronGeometry(.058, 1), new MeshStandardMaterial({ roughness: .28, envMapIntensity: .55 }), N);
  balls.frustumCulled = false;
  all.add(balls);
  const plans = SETS[set].map((make, k) => {
    const r = dice(97 + k), at = new Float32Array(N * 3), tint = new Float32Array(N * 3), size = new Float32Array(N), c = new Color();
    // 从左到右排好再配对：变形时大家各走各的近路，不会乱成一团
    const dots = make().slice(0, N).sort((a, b) => a[0] - b[0]);
    dots.forEach(([x, y, z, color, s], i) => { at.set([x, y, z], i * 3); c.set(color).toArray(tint, i * 3); size[i] = (s ?? 1) * between(.92, 1.1, r()); });
    return { at, tint, size };
  });

  const now = plans[0].at.slice(), start = plans[0].at.slice(), tint = plans[0].tint.slice(), tint0 = plans[0].tint.slice(), size = plans[0].size.slice(), size0 = size.slice();
  const r = dice(5), wait = Float32Array.from({ length: N }, () => r()), away = Float32Array.from({ length: N * 3 }, () => r() * 2 - 1);
  const m = new Matrix4(), c = new Color(), tilt = new Euler(), mouse = new Vector3();
  let to = 0, k = 1, time = 0, spin = 0;

  const put = () => {
    for (let i = 0; i < N; i++) {
      const s = size[i], j = i * 3, breath = Math.sin(time * 1.6 + wait[i] * 40) * .012;
      m.makeScale(s, s, s).setPosition(now[j] + breath, now[j + 1] + breath, now[j + 2]);
      balls.setMatrixAt(i, m);
      balls.setColorAt(i, c.setRGB(tint[j], tint[j + 1], tint[j + 2]));
    }
    balls.instanceMatrix.needsUpdate = true;
    balls.instanceColor!.needsUpdate = true;
  };
  const morph = () => {
    const plan = plans[to];
    for (let i = 0; i < N; i++) {
      const p = Math.max(0, Math.min(1, k * 1.45 - wait[i] * .45)), e = p * p * (3 - 2 * p), burst = Math.sin(p * Math.PI) * 1.15;
      for (let a = 0; a < 3; a++) {
        const j = i * 3 + a;
        now[j] = between(start[j], plan.at[j], e) + away[j] * burst;
        tint[j] = between(tint0[j], plan.tint[j], e);
      }
      size[i] = between(size0[i], plan.size[i], e);
    }
  };
  put();

  return {
    scene, camera,
    shape(i) {
      if (i === to) return;
      start.set(now); tint0.set(tint); size0.set(size);
      to = i; k = 0;
    },
    step(t, dt) {
      time = t;
      if (k < 1) { k = Math.min(1, k + dt / 1.5); morph(); }
      spin += (Math.sin(t * .5) * .42 + mouse.x * .5 - spin) * Math.min(1, dt * 3);
      tilt.set(.3 - mouse.y * .22, spin, 0);
      all.rotation.copy(tilt); all.position.y = Math.sin(t * .9) * .07;
      put();
    },
    resize(w, h) {
      camera.aspect = w / h;
      camera.position.z = Math.max(9.6, 9 / camera.aspect);
      camera.updateProjectionMatrix();
    },
    point(x, y) { mouse.set(Math.max(-1.6, Math.min(1.6, x)), Math.max(-1.6, Math.min(1.6, y)), 0); },
    dispose() {
      scene.traverse((o) => { if (o instanceof Mesh) { o.geometry.dispose(); o.material.dispose(); } });
      balls.dispose(); scene.environment?.dispose();
    },
  };
}
