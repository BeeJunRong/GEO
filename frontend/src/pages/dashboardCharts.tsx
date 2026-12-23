// 仪表盘用的几张图，都是 SVG，不引图表库。
import { useState } from 'react';
import { first, last, range, whole, type Series } from './dashboardData';

export function Ring({ value, label, light }: { value: number; label: string; light?: boolean }) {
  const r = 68, c = 2 * Math.PI * r;
  return (
    <svg className="ring" viewBox="0 0 168 168" role="img" aria-label={label}>
      <circle cx="84" cy="84" r={r} fill="none" stroke={light ? 'rgba(255,255,255,.2)' : 'var(--soft)'} strokeWidth="18" />
      <circle cx="84" cy="84" r={r} fill="none" stroke={light ? '#fff' : 'var(--accent)'} strokeWidth="18" strokeLinecap="round"
              strokeDasharray={`${(c * value) / 100} ${c}`} transform="rotate(-90 84 84)" />
      <text x="84" y="101" textAnchor="middle" className="ring-num" fill={light ? '#fff' : 'var(--text)'}>{value}</text>
    </svg>
  );
}

const points = (list: [number, number][]) => list.map((p) => p.join(',')).join(' ');

/** 立体柱：柱高就是该平台最近一轮的提到率。 */
export function Bars3D({ series }: { series: Series[] }) {
  const gap = Math.min(136, 420 / Math.max(series.length, 1));
  const w = Math.min(78, gap * 0.58), d = w * 0.44, dy = w * 0.24, base = 372;
  const start = 320 - (gap * (series.length - 1)) / 2 - (w + d) / 2;
  // 上边只留到最高那根柱子的标签，免得矮柱时空出一大块
  const crown = base - Math.max(6, ...series.map((s) => whole(last(s)) * 3.4)) - dy - 66;
  return (
    <svg className="bars3d" viewBox={`0 ${crown} 640 ${440 - crown}`} role="img"
         aria-label={series.map((s) => `${s.label} ${whole(last(s))}%`).join('，')}>
      <ellipse cx="320" cy="376" rx="312" ry="62" fill="none" stroke="var(--accent)" strokeOpacity=".3" strokeDasharray="3 9" strokeWidth="2" />
      <ellipse cx="320" cy="384" rx="272" ry="50" fill="var(--plate-side)" />
      <ellipse cx="320" cy="370" rx="272" ry="50" fill="var(--plate)" />
      {series.map((s, i) => {
        const x = start + gap * i, h = Math.max(6, whole(last(s)) * 3.4), t = base - h, cx = x + w / 2 + d / 2;
        const shade = (mix: number, other: string) => `color-mix(in oklab, ${s.color} ${mix}%, ${other})`;
        return (
          <g key={s.platform}>
            <ellipse cx={cx} cy={base + 4} rx={w * 0.86} ry="14" fill={s.color} opacity=".22" />
            <polygon points={points([[x, t], [x + w, t], [x + w, base], [x, base]])} fill={s.color} />
            <polygon points={points([[x + w, t], [x + w + d, t - dy], [x + w + d, base - dy], [x + w, base]])} fill={shade(68, '#000')} />
            <polygon points={points([[x, t], [x + d, t - dy], [x + w + d, t - dy], [x + w, t]])} fill={shade(45, '#fff')} />
            <path d={`M${x + 7} ${t + 8}V${base - 8}`} stroke="#fff" strokeOpacity=".4" strokeWidth="5" strokeLinecap="round" />
            <rect x={cx - 42} y={t - dy - 52} width="84" height="36" rx="18" fill="var(--surface)" />
            <text x={cx} y={t - dy - 27} textAnchor="middle" className="bar-num">{whole(last(s))}%</text>
            <text x={cx} y={base + 38} textAnchor="middle" className="bar-name">{s.label.replace(/（.*）/, '')}</text>
          </g>
        );
      })}
    </svg>
  );
}

export function Spark({ values, color }: { values: number[]; color: string }) {
  if (values.length < 2) return null;
  const lo = Math.min(...values), hi = Math.max(...values);
  const p = values.map((v, i) => `${3 + (i * 94) / (values.length - 1)} ${30 - ((v - lo) / (hi - lo || 1)) * 24}`);
  return (
    <svg className="spark" viewBox="0 0 100 34" preserveAspectRatio="none" aria-hidden="true">
      <path d={`M${p.join('L')}L97 34L3 34Z`} fill={color} opacity=".12" />
      <path d={`M${p.join('L')}`} fill="none" stroke={color} strokeWidth="2" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

/** 各轮走势。浅色带是第一条线（主平台）的可能范围。 */
export function Trend({ series }: { series: Series[] }) {
  const rounds = [...new Set(series.flatMap((s) => s.points.map((p) => p.round)))].sort((a, b) => a - b);
  const [hover, setHover] = useState<number | null>(null);
  const W = 640, H = 300, L = 52, R = 40, T = 16, B = 34;
  const top = Math.min(100, Math.ceil(Math.max(20, ...series.flatMap((s) => s.points.map((p) => range(p)[1]))) / 20) * 20);
  const x = (round: number) => rounds.length < 2 ? (L + W - R) / 2 : L + ((W - L - R) * rounds.indexOf(round)) / (rounds.length - 1);
  const y = (v: number) => T + (H - T - B) * (1 - v / top);
  const lead = series[0];
  return (
    <div className="trend">
      <svg viewBox={`0 0 ${W} ${H}`} role="img"
           aria-label={series.map((s) => `${s.label} 从 ${whole(first(s))}% 到 ${whole(last(s))}%`).join('，')}
           onPointerMove={(e) => {
             const box = e.currentTarget.getBoundingClientRect(), at = ((e.clientX - box.left) / box.width) * W;
             setHover(rounds.reduce((best, r) => (Math.abs(x(r) - at) < Math.abs(x(best) - at) ? r : best), rounds[0]));
           }}
           onPointerLeave={() => setHover(null)}>
        {Array.from({ length: top / 20 + 1 }, (_, i) => i * 20).map((v) => (
          <g key={v}>
            <path d={`M${L} ${y(v)}H${W - R}`} stroke="var(--hairline)" />
            <text x={L - 8} y={y(v) + 4} textAnchor="end">{v}%</text>
          </g>
        ))}
        {rounds.map((r) => <text key={r} x={x(r)} y={H - 8} textAnchor="middle">第 {r} 轮</text>)}
        {lead && lead.points.length > 1 && (
          <path fill={lead.color} opacity=".12" d={`M${lead.points.map((p) => `${x(p.round)} ${y(range(p)[1])}`).join('L')}L${
            [...lead.points].reverse().map((p) => `${x(p.round)} ${y(range(p)[0])}`).join('L')}Z`} />
        )}
        {hover != null && <path d={`M${x(hover)} ${T}V${H - B}`} stroke="var(--muted)" strokeDasharray="3 4" />}
        {series.map((s, i) => (
          <g key={s.platform}>
            <path d={`M${s.points.map((p) => `${x(p.round)} ${y((p.k / p.n) * 100)}`).join('L')}`} fill="none" stroke={s.color}
                  strokeWidth={i ? 2 : 3.5} strokeLinecap="round" strokeLinejoin="round" />
            {s.points.map((p) => <circle key={p.round} cx={x(p.round)} cy={y((p.k / p.n) * 100)} r={i ? 4 : 5.5}
                                         fill={s.color} stroke="var(--surface)" strokeWidth="2" />)}
          </g>
        ))}
      </svg>
      <div className="trend-note">
        {series.map((s) => {
          const p = hover == null ? last(s) : s.points.find((q) => q.round === hover);
          return (
            <span key={s.platform}>
              <i style={{ background: s.color }} />{s.label}　{p ? <><b>{whole(p)}%</b>　{p.k}/{p.n}</> : '这一轮没有'}
            </span>
          );
        })}
      </div>
    </div>
  );
}

export interface Axis { name: string; value: number }
export function Radar({ axes }: { axes: Axis[] }) {
  const cx = 220, cy = 182, r = 122;
  const top = Math.min(100, Math.max(20, Math.ceil(Math.max(...axes.map((a) => a.value)) / 20) * 20));
  const at = (i: number, v: number): [number, number] => {
    const a = -Math.PI / 2 + (i * 2 * Math.PI) / axes.length;
    return [cx + (Math.cos(a) * r * v) / top, cy + (Math.sin(a) * r * v) / top];
  };
  return (
    <svg className="radar" viewBox="-6 -4 452 380" role="img" aria-label={axes.map((a) => `${a.name} ${a.value}%`).join('，')}>
      {[1, 2 / 3, 1 / 3].map((f, k) => (
        <polygon key={f} points={points(axes.map((_, i) => at(i, top * f)))} fill={k % 2 ? 'var(--surface)' : 'var(--soft)'} stroke="var(--hairline)" />
      ))}
      {axes.map((a, i) => <path key={a.name} d={`M${cx} ${cy}L${at(i, top).join(' ')}`} stroke="var(--hairline)" />)}
      <polygon points={points(axes.map((a, i) => at(i, a.value)))} fill="var(--accent)" fillOpacity=".3" stroke="var(--accent)" strokeWidth="2.5" strokeLinejoin="round" />
      {axes.map((a, i) => {
        const [x, y] = at(i, a.value), [lx, ly] = at(i, top * 1.26);
        const anchor = Math.abs(lx - cx) < 5 ? 'middle' : lx > cx ? 'start' : 'end';
        return (
          <g key={a.name}>
            <circle cx={x} cy={y} r="4.5" fill="var(--surface)" stroke="var(--accent)" strokeWidth="2.5" />
            <text x={lx} y={ly} textAnchor={anchor}>{a.name}<tspan x={lx} dy="1.25em" fontWeight="700">{a.value}%</tspan></text>
          </g>
        );
      })}
    </svg>
  );
}
