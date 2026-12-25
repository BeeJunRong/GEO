import { useEffect, useRef, useState } from 'react';
import record from '../assets/art/article.webp';
import verify from '../assets/art/page-verify.webp';
import facts from '../assets/art/page-facts.webp';
import retest from '../assets/art/page-retest.webp';
import { Swarm } from '../components/Scene3D';

const steps = [
  [record, '记录回答', '每次独立提问，保留平台、时间、回答和引用。'],
  [verify, '核对依据', '查看推荐了哪些公司，回到原文确认服务区域和案例。'],
  [facts, '补充资料', '如果缺少同安案例，先核实施工内容，再完善案例页。'],
  [retest, '同题复测', '沿用相同问法和采集渠道，查看品牌提及与引用的变化。'],
];

/**
 * 使用流程。画面停住，往下滚一段换一步，小球跟着变形。
 * 停住靠 CSS（motion.css）；设了「减少动态效果」或屏幕太矮的，是普通的四张卡片。
 */
export default function FlowStory() {
  const box = useRef<HTMLElement>(null), [step, setStep] = useState(0), [on, setOn] = useState(false);
  const way = () => box.current!.offsetHeight - innerHeight; // 停住的时候总共能滚多远
  useEffect(() => {
    const look = () => {
      const p = Math.max(0, Math.min(1, -box.current!.getBoundingClientRect().top / Math.max(1, way())));
      box.current!.style.setProperty('--p', p.toFixed(4));
      setStep(Math.min(3, Math.floor(p * 4)));
    };
    look();
    addEventListener('scroll', look, { passive: true }); addEventListener('resize', look);
    return () => { removeEventListener('scroll', look); removeEventListener('resize', look); };
  }, []);
  const go = (i: number) => {
    if (way() > innerHeight) scrollTo({ top: scrollY + box.current!.getBoundingClientRect().top + way() * (i + .5) / 4, behavior: 'smooth' });
  };
  return <section className="lp-flow lp-wrap" id="workflow" ref={box}><div className="lp-flow-pane">
    <div className="lp-flow-head"><small>使用流程</small><h2>从一个客户问题开始</h2><p>以「厦门同安新房整装可以找哪家公司？」为例</p></div>
    <ol>{steps.map(([, title, text], i) => <li key={title} data-now={i === step || undefined} onClick={() => go(i)}>
      <small>0{i + 1}</small><h3>{title}</h3><div><p>{text}</p></div></li>)}</ol>
    <div className={`lp-flow-art${on ? ' on' : ''}`} aria-hidden="true"><img loading="lazy" src={steps[step][0]} alt=""/><Swarm set="steps" shape={step} onReady={setOn}/></div>
  </div></section>;
}
