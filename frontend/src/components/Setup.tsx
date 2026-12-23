import { useEffect, useState } from 'react';
import { api, type SetupStep } from '../api';
import { PAGE_ROLES, type PageKey } from '../App';

/** 新品牌从零开始要做的几步。都做完就不再出现。 */
export default function Setup({ role, onNavigate }: { role: string; onNavigate: (p: PageKey) => void }) {
  const [steps, setSteps] = useState<SetupStep[]>([]);
  useEffect(() => { api.setup().then((r) => setSteps(r.steps)).catch(() => {}); }, []);
  const next = steps.find((s) => !s.done);
  if (!next) return null;
  return (
    <section className="dash-card">
      <header><div><h2>还差几步就能跑起来</h2><p className="muted">做完 {steps.filter((s) => s.done).length} 步，共 {steps.length} 步</p></div></header>
      <ol className="setup">{steps.filter((s) => !s.done).map((s) => (
        <li key={s.key} className={s === next ? 'next' : ''}>
          <i aria-hidden="true">{steps.indexOf(s) + 1}</i><div><strong>{s.title}</strong><small className="muted">{s.note}</small></div>
          {PAGE_ROLES[s.page as PageKey]?.includes(role) && <button className={s === next ? 'btn btn-primary' : 'btn'} onClick={() => onNavigate(s.page as PageKey)}>去做</button>}
        </li>))}</ol>
    </section>
  );
}
