// 几个页面共用的小零件：右侧抽屉、比例条、筛选按钮。
import { useEffect, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { percent } from '../api';

export const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** 点开看详情：从右边滑出来，不离开当前页。按 Esc 或点外面关掉。挂在页面最外层，放在卡片里也不会被裁掉。 */
export function Drawer({ title, onClose, children }: { title: ReactNode; onClose: () => void; children: ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return createPortal(
    <div className="drawer-mask" onClick={onClose}>
      <aside className="drawer" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
        <header><h2>{title}</h2><button className="btn" onClick={onClose} autoFocus>关闭</button></header>
        {children}
      </aside>
    </div>, document.body);
}

export interface Count { k: number; n: number; ci?: [number, number] | null }

/** 一条比例：长条是实际比例，浅色一段是 95% 的可能范围。没有数据时写「没有数据」，不画成 0。 */
export function Meter({ rate, color = 'var(--accent)', onClick }: { rate: Count; color?: string; onClick?: () => void }) {
  if (!rate.n) return <span className="muted">没有数据</span>;
  const { ci } = rate;
  const body = <>
    <i className="meter-bar">
      {ci && <u style={{ left: `${ci[0] * 100}%`, width: `${(ci[1] - ci[0]) * 100}%`, background: color }} />}
      <b style={{ width: `${(rate.k / rate.n) * 100}%`, background: color }} />
    </i>
    <span><strong>{percent(rate)}</strong> <small className="muted">{rate.k}/{rate.n}</small></span>
  </>;
  const title = ci ? `可能范围 ${Math.round(ci[0] * 100)}%–${Math.round(ci[1] * 100)}%` : undefined;
  return onClick ? <button className="meter" title={title} onClick={onClick}>{body}</button> : <span className="meter" title={title}>{body}</span>;
}

export function Seg<T extends string>({ value, options, onChange, label }: {
  value: T; options: [T, ReactNode][]; onChange: (v: T) => void; label: string;
}) {
  return (
    <div className="seg" role="group" aria-label={label}>
      {options.map(([k, text]) => <button key={k} aria-pressed={k === value} onClick={() => onChange(k)}>{text}</button>)}
    </div>
  );
}
