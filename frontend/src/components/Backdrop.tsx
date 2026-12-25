import { useEffect, type RefObject } from 'react';

/**
 * 宣传页的底：几团淡淡的光，滚到哪一段就慢慢换成那一段的颜色；一条线从看板往下长，串起每一段，最后连到结尾的眼睛。
 * 都是装饰。设了「减少动态效果」的，光不飘、线不画（motion.css）。
 */
type RGB = [number, number, number];
const WHITE: RGB = [255, 255, 255];
/** 每种光：底色，和三团光（左上、右中、下面）的颜色。 */
const LIGHTS = {
  blue: [[247, 250, 255], [185, 217, 255], [203, 234, 255], [219, 222, 255]],
  cyan: [[244, 252, 255], [194, 239, 252], [193, 221, 255], [214, 247, 241]],
  violet: [[249, 248, 255], [221, 213, 255], [200, 223, 255], [243, 221, 252]],
  mint: [[245, 253, 251], [201, 245, 233], [197, 230, 255], [223, 248, 224]],
  none: [WHITE, WHITE, WHITE, WHITE],
} satisfies Record<string, RGB[]>;
type Light = keyof typeof LIGHTS;

// 每一段用什么光。数字是这一段里的位置，0 是顶、1 是底；流程那段一步一个颜色
const MOOD: [string, number, Light][] = [
  ['#sample', .9, 'none'], ['#product', .6, 'blue'], ['#more', .5, 'violet'], ['#team', .5, 'blue'],
  ['#workflow', .22, 'blue'], ['#workflow', .4, 'cyan'], ['#workflow', .59, 'violet'], ['#workflow', .78, 'mint'],
  ['#media', .5, 'none'], ['#plan', .5, 'violet'], ['#faq', .5, 'none'], ['.lp-ending', .4, 'blue'],
];

/** 光画在一张很小的画布上再放大铺满。直接用整屏的 CSS 渐变叠着动，核显上滚动只剩五帧。 */
const W = 160, H = 100;
export function Lights() {
  return <canvas className="lp-air" width={W} height={H} aria-hidden="true"/>;
}
function glow(ink: CanvasRenderingContext2D, [base, ...spots]: number[][], t: number) {
  ink.fillStyle = `rgb(${base.join(' ')})`; ink.fillRect(0, 0, W, H);
  spots.forEach((color, i) => {
    const x = [.14, .88, .5][i] * W + Math.sin(t * .23 + i * 2.1) * 15, y = [.26, .6, 1][i] * H + Math.cos(t * .19 + i * 1.7) * 12, r = [74, 80, 62][i], c = color.join(' ');
    const g = ink.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, `rgb(${c})`); g.addColorStop(.5, `rgb(${c} / .45)`); g.addColorStop(1, `rgb(${c} / 0)`);
    ink.fillStyle = g; ink.fillRect(0, 0, W, H);
  });
}

/** 线画在两处：整页底下一份，结尾的 3D 画面上面再接一份，两份是同一条。 */
export function Thread({ id }: { id: string }) {
  return <svg className="lp-thread" aria-hidden="true">
    <defs><linearGradient id={id} gradientUnits="userSpaceOnUse" x1="0" x2="0" y1="0" y2="2400" spreadMethod="reflect">
      <stop stopColor="#0a6cff"/><stop offset=".5" stopColor="#2fc6ff"/><stop offset="1" stopColor="#7a63ff"/></linearGradient></defs>
    <g><path stroke={`url(#${id})`} strokeWidth="9" opacity=".14"/><path stroke={`url(#${id})`} strokeWidth="2.5"/>
      <circle r="13" fill="#2f9bff" opacity=".2"/><circle r="5" fill="#fff" stroke="#0a6cff" strokeWidth="2.5"/></g>
  </svg>;
}

type Spot = [x: number, y: number];
/** 线怎么走：沿两边的空白往下，在段与段的空隙里换边。 */
function route(root: HTMLElement): string {
  const base = root.getBoundingClientRect(), w = base.width;
  const box = (s: string) => { const r = root.querySelector(s)!.getBoundingClientRect(); return { top: r.top - base.top, bottom: r.bottom - base.top, h: r.height }; };
  const panel = box('#sample'), product = box('#product'), feature = box('.lp-display'), more = box('#more'), team = box('#team'), flow = box('#workflow');
  const media = box('#media'), plan = box('#plan'), faq = box('#faq'), end = box('.lp-ending');
  const side = (w - Math.min(1120, w * .92)) / 4, L = Math.max(5, side), R = w - L;
  const turns: [Spot, Spot][] = [ // 每次换边：从哪里离开，到哪里落下
    [[w / 2, panel.bottom + 4], [R, product.top - 6]],
    [[R, feature.bottom + 16], [L, more.top - 8]],
    [[L, team.top + 60], [R, team.bottom - 60]], // 从深蓝那块底下穿过去
    [[R, flow.bottom - 10], [L, media.top - 8]],
    [[L, media.bottom + 14], [R, plan.top - 8]],
    [[R, plan.bottom + 10], [L, faq.top - 8]],
  ];
  let d = `M${turns[0][0]}`;
  for (const [[x1, y1], [x2, y2]] of turns) {
    const mid = (y1 + y2) / 2, bow = Math.sign(x2 - x1) * Math.min(80, Math.abs(x2 - x1) / 4);
    d += ` L${x1},${y1} C${x1},${mid} ${x1 + bow * .3},${mid} ${x1 + bow},${mid} L${x2 - bow},${mid} C${x2 - bow * .3},${mid} ${x2},${mid} ${x2},${y2}`;
  }
  // 眼睛在画面里的位置，见 sea.ts 的 finale。没有 3D 画面就停在按钮旁边，不压标题
  const drawn = root.querySelector('.lp-ending.on'), row = root.querySelector<HTMLElement>('.lp-ending .lp-actions')!, button = row.querySelector('a')!.getBoundingClientRect();
  const eye = drawn ? end.top + end.h * .47 : end.top + row.offsetTop + row.offsetHeight / 2, stopAt = drawn ? w / 2 - end.h * .105 : button.left - base.left - 16;
  return d + ` L${L},${eye - 130} C${L},${eye - 20} ${L + (stopAt - L) * .3},${eye} ${stopAt},${eye}`;
}

export function useBackdrop(page: RefObject<HTMLElement>) {
  useEffect(() => {
    const root = page.current!, ink = root.querySelector<HTMLCanvasElement>('.lp-air')!.getContext('2d', { alpha: false });
    const threads = [...root.querySelectorAll<SVGSVGElement>('.lp-thread')], ending = root.querySelector<HTMLElement>('.lp-ending')!;
    const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
    const paths = threads.flatMap((s) => [...s.querySelectorAll('path')]), dots = threads.flatMap((s) => [...s.querySelectorAll('circle')]);
    let ys: number[] = [], long = 0, at = 0, frame = 0, drift = 0, count = 0, now: number[][] = LIGHTS.none;
    const STEP = 12;

    /** 屏幕中间落在哪两处之间，就按远近把两种光调在一起。 */
    const tint = () => {
      const spots = MOOD.map(([s, k, light]) => { const r = root.querySelector(s)!.getBoundingClientRect(); return { y: r.top + r.height * k - innerHeight / 2, light: LIGHTS[light] }; });
      const next = spots.findIndex((s) => s.y > 0), b = spots[next < 0 ? spots.length - 1 : next], a = next > 0 ? spots[next - 1] : b;
      const k = a === b ? 0 : -a.y / (b.y - a.y), e = k * k * (3 - 2 * k);
      now = a.light.map((c, i) => c.map((v, j) => Math.round(v + (b.light[i][j] - v) * e)));
      if (still && ink) glow(ink, now, 0);
    };
    const float = (ms: number) => { // 飘得很慢，三帧画一次就够
      drift = requestAnimationFrame(float);
      if (++count % 3 === 0) glow(ink!, now, ms / 1000);
    };

    /** 滚到这里，线该长到多长：线头总在屏幕中间偏下。到底了就全画完。 */
    const reach = () => {
      if (scrollY + innerHeight >= document.documentElement.scrollHeight - 3) return long;
      const y = innerHeight * .62 - root.getBoundingClientRect().top;
      let a = 0, b = ys.length - 1;
      while (a < b) { const m = (a + b + 1) >> 1; if (ys[m] <= y) a = m; else b = m - 1; }
      return a === ys.length - 1 ? long : y < ys[0] ? 0 : a * STEP;
    };
    const draw = () => {
      const p = paths[0].getPointAtLength(at);
      paths.forEach((l) => { l.style.strokeDashoffset = String(long - at); });
      dots.forEach((c) => { c.setAttribute('transform', `translate(${p.x} ${p.y}) scale(${innerWidth < 780 ? .6 : 1})`); c.style.opacity = at > 1 && at < long - 1 ? '' : '0'; });
      // 线到了，结尾那片方块才亮；往回滚远了再暗
      if (long - at < 30) ending.dataset.reached = ''; else if (long - at > 700) delete ending.dataset.reached;
    };
    const tick = () => {
      const to = reach(), gap = to - at;
      at = Math.abs(gap) < 1 ? to : at + gap * .13;
      draw();
      frame = at === to ? 0 : requestAnimationFrame(tick);
    };
    const scroll = () => { tint(); if (!still && !frame && long) frame = requestAnimationFrame(tick); };

    const lay = () => { // 页面高矮变了（展开问答、3D 准备好了），线重新排
      tint();
      if (still) return;
      const d = route(root), top = ending.offsetTop;
      threads.forEach((s, i) => { s.style.height = `${i ? ending.offsetHeight : top}px`; s.querySelector('g')!.setAttribute('transform', `translate(0 ${i ? -top : 0})`); });
      paths.forEach((l) => l.setAttribute('d', d));
      const share = long ? at / long : 0;
      long = paths[0].getTotalLength(); at = long * share;
      paths.forEach((l) => { l.style.strokeDasharray = `${long} ${long}`; });
      ys = Array.from({ length: Math.floor(long / STEP) + 1 }, (_, i) => paths[0].getPointAtLength(i * STEP).y);
      draw(); scroll();
    };
    const size = new ResizeObserver(lay);
    size.observe(root);
    if (!still && ink) drift = requestAnimationFrame(float);
    addEventListener('scroll', scroll, { passive: true });
    return () => { cancelAnimationFrame(frame); cancelAnimationFrame(drift); size.disconnect(); removeEventListener('scroll', scroll); };
  }, []);
}
