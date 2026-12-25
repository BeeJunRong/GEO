import { useEffect, useRef, type RefObject } from 'react';
import type { Show } from '../three/stage';
import type { SwarmSet } from '../three/swarm';

/**
 * 宣传页上的 3D。three.js 单独打包，快滚到时才下载；浏览器画不了就什么都不放，页面照样完整。
 * 都是装饰，读屏软件跳过。
 */
type Kit = typeof import('../three/stage');
type Make = Parameters<Kit['stage']>[1];

function useScene(canvas: RefObject<HTMLCanvasElement>, load: () => Promise<Make>, onReady: (ok: boolean) => void, moving = false) {
  useEffect(() => {
    let stop = () => {}, gone = false;
    const near = new IntersectionObserver(([e]) => {
      if (!e.isIntersecting) return;
      near.disconnect();
      Promise.all([import('../three/stage'), load()]).then(([{ stage, isStill }, make]) => {
        if (gone || !canvas.current || (moving && isStill())) return;
        stop = stage(canvas.current, make, () => onReady(false));
        onReady(true);
      }).catch(() => onReady(false));
    }, { rootMargin: '600px' });
    near.observe(canvas.current!);
    return () => { gone = true; near.disconnect(); stop(); };
  }, []);
}

/** 玻璃眼睛飘过一片品牌，看到哪里哪里亮。finale：页面结尾，全部亮起来。 */
export function Sea({ onReady, finale = false }: { onReady: (ok: boolean) => void; finale?: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null), tag = useRef<HTMLSpanElement>(null);
  useScene(canvas, () => import('../three/sea').then(({ sea }) => (r) => sea(r, tag.current, finale)), onReady);
  return <div className="lp-sea" aria-hidden="true"><canvas ref={canvas}/><span ref={tag} className="lp-tag"><i/>你的品牌</span></div>;
}

/** 一群小球，shape 变了就拼成另一个样子。设了「减少动态效果」的不用它，留着原来的图。 */
export function Swarm({ set, shape, onReady }: { set: SwarmSet; shape: number; onReady: (ok: boolean) => void }) {
  const canvas = useRef<HTMLCanvasElement>(null), show = useRef<(Show & { shape(i: number): void }) | null>(null), want = useRef(shape);
  want.current = shape;
  useScene(canvas, () => import('../three/swarm').then(({ swarm }) => (r) => { show.current = swarm(r, set); show.current.shape(want.current); return show.current; }), onReady, true);
  useEffect(() => show.current?.shape(shape), [shape]);
  return <canvas ref={canvas} aria-hidden="true"/>;
}
