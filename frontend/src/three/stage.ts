import { BackSide, Color, Mesh, MeshBasicMaterial, PMREMGenerator, Scene, ShaderMaterial, SphereGeometry, BoxGeometry, WebGLRenderer, type Camera, type Texture } from 'three';

/** 一个 3D 画面。stage 管画布大小、什么时候画、什么时候停；画面只管里面的东西。 */
export interface Show {
  scene: Scene;
  camera: Camera;
  step(t: number, dt: number): void;
  resize(w: number, h: number): void;
  point(x: number, y: number, inside: boolean, pressed: boolean): void;
  dispose(): void;
}

export const isStill = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

/** 反光用的环境：上白下蓝，几块柔光板。玻璃和高光好不好看全靠它。 */
export function skyLight(renderer: WebGLRenderer): Texture {
  const room = new Scene();
  room.add(new Mesh(new SphereGeometry(20, 32, 16), new ShaderMaterial({
    side: BackSide,
    vertexShader: 'varying float y; void main(){ y = normalize(position).y; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.); }',
    fragmentShader: 'varying float y; void main(){ gl_FragColor = vec4(mix(vec3(.16,.42,.95), mix(vec3(.62,.8,1.), vec3(1.), smoothstep(.0,.7,y)), smoothstep(-.6,.1,y)), 1.); }',
  })));
  const panel = (x: number, y: number, z: number, w: number, h: number, power: number) => {
    const m = new Mesh(new BoxGeometry(w, h, .1), new MeshBasicMaterial({ color: new Color(power, power, power) }));
    m.position.set(x, y, z); m.lookAt(0, 0, 0); room.add(m);
  };
  panel(-9, 9, 7, 7, 3, 9); panel(10, 6, 4, 2, 8, 7); panel(0, 13, -6, 12, 2, 6);
  const pmrem = new PMREMGenerator(renderer);
  const made = pmrem.fromScene(room, .03).texture;
  pmrem.dispose();
  room.traverse((o) => { if (o instanceof Mesh) { o.geometry.dispose(); o.material.dispose(); } });
  return made;
}

/** 在画布上放一个画面，返回收场的函数。看不见的时候不画；机器跟不上就降清晰度。画不了会抛错。 */
export function stage(canvas: HTMLCanvasElement, make: (r: WebGLRenderer) => Show, onLost: () => void): () => void {
  const renderer = new WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'high-performance' });
  renderer.transmissionResolutionScale = .4;
  const show = make(renderer), still = isStill();
  let ratio = Math.min(devicePixelRatio, 1.75), visible = false, frame = 0, last = 0, t = 0, slow = 0, drawn = 0;

  const draw = () => renderer.render(show.scene, show.camera);
  const loop = (now: number) => {
    frame = requestAnimationFrame(loop);
    if (now - last < 12) return; // 高刷新率屏幕上也只画六七十帧，够顺了，省电
    const gap = last ? now - last : 16;
    last = now; t += Math.min(gap, 50) / 1000;
    show.step(t, Math.min(gap, 50) / 1000);
    draw();
    // 每 45 帧看一次快慢
    slow += gap;
    if (++drawn % 45 === 0) {
      if (slow / 45 > 26 && ratio > .8) { ratio = Math.max(.8, ratio * .8); renderer.setPixelRatio(ratio); }
      slow = 0;
    }
  };
  const settle = () => { // 该动的动，不该动的只留一张
    cancelAnimationFrame(frame); frame = 0; last = 0;
    if (visible && !document.hidden && !still) frame = requestAnimationFrame(loop);
  };
  const size = new ResizeObserver(() => {
    const { clientWidth: w, clientHeight: h } = canvas;
    if (!w || !h) return;
    renderer.setPixelRatio(ratio); renderer.setSize(w, h, false);
    show.resize(w, h);
    if (still && !t) for (let i = 0; i < 240; i++) show.step(t += 1 / 30, 1 / 30); // 静态的那一张，也要是眼睛看过一圈的样子
    draw();
  });
  const seen = new IntersectionObserver(([e]) => { visible = e.isIntersecting; settle(); });
  const move = (e: PointerEvent) => {
    const r = canvas.getBoundingClientRect(), x = (e.clientX - r.left) / r.width * 2 - 1, y = 1 - (e.clientY - r.top) / r.height * 2;
    show.point(x, y, Math.abs(x) <= 1 && Math.abs(y) <= 1, e.type === 'pointerdown');
  };
  const lost = (e: Event) => { e.preventDefault(); stop(); onLost(); };
  const stop = () => {
    cancelAnimationFrame(frame); size.disconnect(); seen.disconnect();
    document.removeEventListener('visibilitychange', settle);
    removeEventListener('pointermove', move); removeEventListener('pointerdown', move);
    canvas.removeEventListener('webglcontextlost', lost);
    show.dispose(); renderer.dispose();
  };
  size.observe(canvas); seen.observe(canvas);
  document.addEventListener('visibilitychange', settle);
  addEventListener('pointermove', move, { passive: true }); addEventListener('pointerdown', move, { passive: true });
  canvas.addEventListener('webglcontextlost', lost);
  return stop;
}
