import { useEffect, type RefObject } from 'react';

const RISE = '.lp-product-title>*, .lp-preview:not(#sample), .lp-more>:not(div), .lp-more article, .lp-team .lp-wrap>*, .lp-channels>*, .lp-planner>*, .lp-faq>h2, .lp-faq details, .lp-ending>:is(h2,.lp-actions)';

/** 宣传页的两样小动作：滚到时依次浮现；卡片（.lp-card）跟着鼠标微微倾斜、边缘发光。设了「减少动态效果」的都不做。 */
export function usePolish(root: RefObject<HTMLElement>) {
  useEffect(() => {
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const el = root.current!;

    // 状态记在 data-rise 上，不碰 className：那是 React 管的
    const seen = new IntersectionObserver((entries) => {
      entries.filter((e) => e.isIntersecting).forEach((e, i) => {
        const it = e.target as HTMLElement;
        seen.unobserve(it);
        it.style.setProperty('--wait', `${Math.min(i, 8) * 70}ms`);
        it.dataset.rise = 'in';
        setTimeout(() => { delete it.dataset.rise; }, 1500); // 浮现完就还原，不影响卡片自己的动作
      });
    }, { rootMargin: '0px 0px -7%' });
    el.querySelectorAll<HTMLElement>(RISE).forEach((it) => { it.dataset.rise = 'wait'; seen.observe(it); });

    let card: HTMLElement | null = null;
    const flat = () => { card?.style.removeProperty('--rx'); card?.style.removeProperty('--ry'); card = null; };
    const move = (e: PointerEvent) => {
      const now = e.pointerType === 'mouse' ? (e.target as Element).closest<HTMLElement>('.lp-card') : null;
      if (now !== card) flat();
      if (!now) return;
      card = now;
      const r = now.getBoundingClientRect(), x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
      const set = (k: string, v: string) => now.style.setProperty(k, v);
      set('--mx', `${x * 100}%`); set('--my', `${y * 100}%`);
      set('--ry', `${(x - .5) * 7}deg`); set('--rx', `${(.5 - y) * 7}deg`);
    };
    el.addEventListener('pointermove', move, { passive: true }); el.addEventListener('pointerleave', flat);
    return () => {
      seen.disconnect(); flat();
      el.removeEventListener('pointermove', move); el.removeEventListener('pointerleave', flat);
      el.querySelectorAll<HTMLElement>('[data-rise]').forEach((it) => { delete it.dataset.rise; });
    };
  }, []);
}
