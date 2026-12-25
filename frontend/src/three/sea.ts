import {
  BoxGeometry, BufferAttribute, BufferGeometry, CanvasTexture, Color, ConeGeometry, DirectionalLight, DoubleSide, Fog, Frustum, Group, InstancedBufferAttribute, InstancedMesh, Matrix4, Mesh, MeshPhysicalMaterial,
  MeshStandardMaterial, PerspectiveCamera, Plane, Raycaster, Scene, ShaderMaterial, SphereGeometry, SRGBColorSpace, TorusGeometry, UniformsLib, UniformsUtils, Vector2, Vector3, type WebGLRenderer,
} from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { mergeVertices } from 'three/addons/utils/BufferGeometryUtils.js';
import { isStill, skyLight, type Show } from './stage';

const COLS = 76, ROWS = 35, GAP = 1.2, BACK = -34;
const REACH = 3.4;           // 眼睛一次看多大一圈
const HORIZON = '#d3e6ff';

/** 方块，去掉永远看不见的底面和背面。 */
function block(round: boolean): BufferGeometry {
  const full = round ? new RoundedBoxGeometry(1, 1, 1, 1, .1) : new BoxGeometry().toNonIndexed(), side = full.attributes.position.count / 6 * 3, made = new BufferGeometry(); // 六个面依次是右左上下前后
  for (const name of ['position', 'normal']) {
    const all = full.attributes[name].array;
    made.setAttribute(name, new BufferAttribute(Float32Array.from([0, 1, 2, 4].flatMap((f) => [...all.slice(f * side, (f + 1) * side)])), 3));
  }
  full.dispose();
  return mergeVertices(made);
}

/**
 * 首屏：一片方块是网上的品牌，玻璃眼睛是 AI。它看到哪里，哪里就亮起来、长高；看过的过几秒才暗下去。
 * finale 是页面结尾的那一幕：眼睛停在中间，那条线（Backdrop.tsx）连到它时，从它脚下一圈圈全亮起来，不再暗。
 */
export function sea(renderer: WebGLRenderer, tag: HTMLElement | null, finale = false): Show {
  const scene = new Scene(), camera = new PerspectiveCamera(34, 1, .1, 120);
  scene.environment = skyLight(renderer);
  scene.fog = new Fog(HORIZON, 27, 47);

  const paint = document.createElement('canvas');
  paint.width = 128; paint.height = 1024;
  const ink = paint.getContext('2d')!, sky = ink.createLinearGradient(0, 0, 0, 1024);
  sky.addColorStop(0, '#f6faff'); sky.addColorStop(.3, '#e9f3ff'); sky.addColorStop(.5, HORIZON); sky.addColorStop(1, HORIZON);
  ink.fillStyle = sky; ink.fillRect(0, 0, 128, 1024);
  const px = ink.getImageData(0, 0, 128, 1024); // 撒一点点噪点，大片渐变才不会出现一道一道的色带
  for (let i = 0; i < px.data.length; i += 4) { const d = Math.random() * 3 - 1.5; for (let k = 0; k < 3; k++) px.data[i + k] += d; }
  ink.putImageData(px, 0, 0);
  const back = new CanvasTexture(paint);
  back.colorSpace = SRGBColorSpace;
  scene.background = back;

  const sun = new DirectionalLight('#ffffff', 1.05);
  sun.position.set(-8, 14, 6);
  scene.add(sun);

  // ---- 方块 ----
  const n = COLS * ROWS, xs = new Float32Array(n), zs = new Float32Array(n), luck = new Float32Array(n), heat = new Float32Array(n), tall = new Float32Array(n);
  const slotTall = new Float32Array(n), slotHeat = new Float32Array(n), shown = new Int32Array(n); // 只把看得见的几排交给显卡：第几个画的是哪一块
  const box = block(true), plain = block(false);
  const aTall = new InstancedBufferAttribute(slotTall, 1).setUsage(35048), aHeat = new InstancedBufferAttribute(slotHeat, 1).setUsage(35048);
  for (const g of [box, plain]) { g.setAttribute('aTall', aTall); g.setAttribute('aHeat', aHeat); }
  // 方块占了大半个画面，用不起逐点算光的材质。每个面有多亮（LIGHT）、反多少光（SHINE）是从 MeshStandardMaterial 加 skyLight 量出来的，看着一样，快好几倍
  const skin = new ShaderMaterial({
    fog: true, uniforms: UniformsUtils.clone(UniformsLib.fog),
    vertexShader: `#include <common>
      #include <fog_pars_vertex>
      attribute float aTall; attribute float aHeat;
      varying float vHeat; varying float vUp; varying vec3 vLight; varying vec3 vShine;
      void main() {
        vec3 p = position; p.y += .5; vUp = p.y; vHeat = aHeat; p.y += step(.5, vUp) * aTall;
        vec3 w = normal * normal; float left = step(normal.x, 0.);
        vLight = w.y * vec3(1.364,1.387,1.415) + w.z * vec3(.828,.977,1.223) + w.x * mix(vec3(.677,.819,1.052), vec3(.831,.976,1.214), left);
        vShine = w.y * vec3(.129,.147,.168) + w.z * vec3(.015,.024,.039) + w.x * vec3(.03,.047,.077);
        vec4 mvPosition = modelViewMatrix * instanceMatrix * vec4(p, 1.);
        gl_Position = projectionMatrix * mvPosition;
        #include <fog_vertex>
      }`,
    fragmentShader: `#include <common>
      #include <fog_pars_fragment>
      varying float vHeat; varying float vUp; varying vec3 vLight; varying vec3 vShine;
      void main() {
        vec3 pale = mix(vec3(.2,.42,.86), vec3(.74,.86,1.), smoothstep(.0,1.02,vUp));
        vec3 lit = mix(vec3(.0,.1,.62), mix(vec3(.0,.24,1.), ${finale ? 'vec3(.02,.4,1.)' : 'vec3(.08,.62,1.)'}, smoothstep(.75,1.,vUp)), smoothstep(-.1,.9,vUp));
        gl_FragColor = vec4(mix(pale, lit, smoothstep(.04,.6,vHeat)) * vLight + vShine + vec3(.0,.13,.5) * vHeat * vUp, 1.);
        #include <colorspace_fragment>
        #include <fog_fragment>
      }`,
  });
  const blocks = new InstancedMesh(box, skin, n), rough = new InstancedMesh(plain, skin, n), at = new Matrix4();
  rough.instanceMatrix = blocks.instanceMatrix;
  // 有玻璃时 three 会先把后面的东西画一遍留着折射。那一遍是糊的，用没有圆角的盒子就行
  let many = 0;
  blocks.onBeforeRender = (r) => { blocks.count = r.getRenderTarget() ? 0 : many; };
  rough.onBeforeRender = (r) => { rough.count = r.getRenderTarget() ? many : 0; };
  blocks.frustumCulled = rough.frustumCulled = false;
  let brand = 0;
  for (let r = 0; r < ROWS; r++) for (let c = 0; c < COLS; c++) {
    const i = r * COLS + c;
    xs[i] = (c - (COLS - 1) / 2) * GAP; zs[i] = BACK + r * GAP;
    luck[i] = Math.abs(Math.sin(c * 127.1 + r * 311.7) * 43758.5453) % 1;
  }
  scene.add(blocks, rough);

  // ---- 眼睛 ----
  const eye = new Group(), inner = new Group();
  const glass = new MeshPhysicalMaterial({
    color: '#ffffff', roughness: .03, transmission: 1, thickness: 2.4, ior: 1.32, attenuationColor: new Color('#9cc9ff'), attenuationDistance: 7,
    iridescence: .85, iridescenceIOR: 1.35, iridescenceThicknessMaximum: 420, clearcoat: 1, clearcoatRoughness: .02, envMapIntensity: 1.25, fog: false,
  });
  eye.add(new Mesh(new SphereGeometry(1.6, 64, 40), glass), inner);
  const core = new Mesh(new SphereGeometry(.66, 40, 24), new MeshPhysicalMaterial({ color: '#0052ff', roughness: .16, clearcoat: 1, emissive: '#0038d8', emissiveIntensity: .75, fog: false }));
  const pupil = new Mesh(new SphereGeometry(.25, 24, 16), new MeshStandardMaterial({ color: '#dffaff', emissive: '#8ff0ff', emissiveIntensity: 1, fog: false }));
  pupil.position.z = .53;
  // 外面绕着转的两道细圈，像在扫描
  const wire = new MeshStandardMaterial({ color: '#2f86ff', emissive: '#1a66ff', emissiveIntensity: .5, roughness: .25, fog: false });
  const rings = [2.05, 2.4].map((r) => new Mesh(new TorusGeometry(r, .022, 10, 140), wire));
  inner.add(core, pupil);
  eye.add(...rings);
  scene.add(eye);

  // 目光：从眼睛落到地上的一束淡蓝
  const beam = new Mesh(new ConeGeometry(REACH * .82, 1, 48, 1, true), new ShaderMaterial({
    transparent: true, depthWrite: false, side: DoubleSide,
    vertexShader: 'varying float up; void main(){ up = uv.y; gl_Position = projectionMatrix * modelViewMatrix * vec4(position,1.); }',
    fragmentShader: 'varying float up; void main(){ gl_FragColor = vec4(.13,.5,1., .2 * smoothstep(0.,.9,up)); }',
  }));
  scene.add(beam);

  // ---- 动起来 ----
  const pos = new Vector3(-7, 4.4, -12), goal = new Vector3(), aim = new Vector3(), ground = new Plane(new Vector3(0, 1, 0), -1), ray = new Raycaster(), hit = new Vector3();
  const mouse = new Vector2(), ripples: { x: number; z: number; t: number }[] = [];
  if (finale) pos.set(0, 4, -11.5);
  let time = 0, lastMove = -99, wide = 9, w = 1, h = 1, sway = 0, lastBeat = 0, lit = finale && isStill() ? 99 : 0;
  const near = -9.5, far = -14.5;

  /** 挑出镜头里的方块。由近到远排：近的先画，后面被挡住的就不用算了。 */
  const pick = () => {
    const view = new Frustum().setFromProjectionMatrix(at.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse)), mid = new Vector3();
    let m = 0;
    for (let i = n; i--;) {
      mid.set(xs[i], 1, zs[i]);
      if (view.planes.some((p) => p.distanceToPoint(mid) < -3.2)) continue; // 留点余量：镜头会左右晃，方块会长高
      shown[m] = i; blocks.setMatrixAt(m++, at.makeTranslation(xs[i], 0, zs[i]));
    }
    many = m; blocks.instanceMatrix.needsUpdate = true;
  };
  const place = () => {
    for (let k = 0; k < many; k++) { slotTall[k] = tall[shown[k]]; slotHeat[k] = heat[shown[k]]; }
    aTall.needsUpdate = aHeat.needsUpdate = true;
    eye.position.copy(pos);
    const drop = pos.y - .8;
    beam.scale.y = drop; beam.position.set(pos.x, pos.y - drop / 2 - .5, pos.z);
  };
  const label = () => {
    if (!tag) return;
    hit.set(xs[brand], tall[brand] + 1.5, zs[brand]).project(camera);
    tag.style.transform = `translate(${((hit.x + 1) / 2 * w).toFixed(1)}px, ${((1 - hit.y) / 2 * h).toFixed(1)}px) translate(-50%, -100%)`;
    tag.classList.toggle('seen', heat[brand] > .3);
  };

  return {
    scene, camera,
    step(t, dt) {
      time = t;
      if (finale) {
        const on = isStill() || renderer.domElement.closest<HTMLElement>('.lp-ending')?.dataset.reached !== undefined;
        lit = on ? lit + dt * 15 : 0;
      }
      const led = !finale && t - lastMove < 3;
      if (led) goal.set(hit.copy(aim).x, 0, aim.z);
      else if (finale) goal.set(mouse.x * .3, 0, -11.5);
      else goal.set(Math.sin(t * .42) * wide, 0, (near + far) / 2 + Math.sin(t * .67 + 1) * (near - far) / 2.4);
      const k = 1 - Math.exp(-dt * (led ? 3.2 : 1.6));
      pos.x += (goal.x - pos.x) * k; pos.z += (goal.z - pos.z) * k;
      pos.y = 3.9 + Math.sin(t * 1.3) * .2;

      for (let i = ripples.length; i--;) if (t - ripples[i].t > 3.2) ripples.splice(i, 1);
      for (let k = 0; k < many; k++) {
        const i = shown[k], x = xs[i], z = zs[i], d = Math.hypot(x - pos.x, z - pos.z);
        const want = Math.max(d < REACH ? 1 - (d / REACH) ** 2 : 0, d < lit ? (i === brand ? 1 : .56) : 0);
        heat[i] = want > heat[i] ? heat[i] + (want - heat[i]) * Math.min(1, dt * 7) : heat[i] * Math.exp(-dt / (i === brand ? 5 : 1.5));
        let up = .28 + .3 * Math.sin(x * .34 + t * .7) * Math.cos(z * .3 - t * .5) + luck[i] * .34;
        if (lit && Math.abs(d - lit) < 3) up += Math.cos((d - lit) * .52) * 1.3; // 亮起来的那一圈是一道浪
        for (const r of ripples) {
          const age = t - r.t, off = Math.hypot(x - r.x, z - r.z) - age * 9;
          if (Math.abs(off) < 2.6) up += Math.cos(off * .6) * 1.1 * Math.exp(-age * 1.1);
        }
        tall[i] = Math.max(0, up) + heat[i] * (.35 + luck[i] * (finale ? 1 : 1.7) + (i === brand ? 1.1 : 0));
      }

      // 眼珠转向它要去的地方，也转向镜头，看得见瞳孔
      sway += ((led || finale ? mouse.x : Math.sin(t * .42 + .5)) - sway) * Math.min(1, dt * 4);
      eye.position.copy(pos); eye.updateMatrixWorld();
      inner.lookAt(camera.position); inner.rotateY(sway * .42); inner.rotateX(.16 + Math.sin(t * .67) * .12);
      rings[0].rotation.set(1.32 + Math.sin(t * .5) * .12, Math.sin(t * .6) * .3, 0); rings[1].rotation.set(1.42 + Math.cos(t * .37) * .12, -.25 + Math.cos(t * .5) * .3, 0);
      camera.position.x += (mouse.x * .9 - camera.position.x) * Math.min(1, dt * 2);
      camera.lookAt(camera.position.x * .3, 2.9, -14);
      if (t - lastBeat > 9) { lastBeat = t; ripples.push({ x: pos.x, z: pos.z, t }); }
      place(); camera.updateMatrixWorld(); label();
    },
    resize(width, height) {
      w = width; h = height;
      camera.aspect = w / h;
      const slim = Math.min(1, w / h / 1.35); // 手机上站远一点
      camera.fov = slim < .8 ? 44 : 34;
      camera.position.set(camera.position.x, 8.6, 14);
      camera.lookAt(0, 2.9, -14); camera.updateProjectionMatrix(); camera.updateMatrixWorld();
      wide = Math.min(12, Math.tan(camera.fov * Math.PI / 360) * 28 * camera.aspect * .72);
      // 「你的品牌」放在右边看得见、又不挡字的地方
      const bx = wide * (finale ? .42 : .72), bz = finale ? (wide < 6 ? -6.5 : -9.5) : -13;
      brand = 0;
      for (let i = 1; i < n; i++) if (Math.hypot(xs[i] - bx, zs[i] - bz) < Math.hypot(xs[brand] - bx, zs[brand] - bz)) brand = i;
      pick(); place(); label();
    },
    point(x, y, inside, pressed) {
      if (!inside) return;
      mouse.set(x, y); ray.setFromCamera(mouse, camera);
      if (!ray.ray.intersectPlane(ground, aim)) aim.set(x * 14, 0, far);
      if (pressed) ripples.push({ x: aim.x, z: Math.max(BACK, aim.z), t: time });
      aim.x = Math.max(-wide * 1.25, Math.min(wide * 1.25, aim.x)); aim.z = Math.max(far, Math.min(near, aim.z));
      lastMove = time;
    },
    dispose() {
      scene.traverse((o) => { if (o instanceof Mesh) { o.geometry.dispose(); o.material.dispose(); } });
      blocks.dispose(); rough.dispose(); back.dispose(); scene.environment?.dispose();
    },
  };
}
