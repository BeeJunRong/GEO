// 仪表盘用的几张图，都是 SVG，不引图表库。
import { useState } from 'react';
import plinth from '../assets/art/plinth.webp';
import { first, last, range, short, whole, type Series } from './dashboardData';

export function Ring({ value, label, light }: { value: number; label: string; light?: boolean }) {
  const r = 68, c = 2 * Math.PI * r;
  return (
    <svg className="ring" viewBox="0 0 168 168" role="img" aria-label={label}>
      <circle cx="84" cy="84" r={r} fill="none" stroke={light ? 'rgba(255,255,255,.2)' : 'var(--soft)'} strokeWidth="18" />
      <circle cx="84" cy="84" r={r} fill="none" stroke={light ? '#fff' : 'var(--accent)'} strokeWidth="18" strokeLinecap="round"
              strokeDasharray={`${(c * value) / 100} ${c}`} transform="rotate(-90 84 84)" />
      <text x="84" y="101" textAnchor="middle" className="ring-num" fill={light ? '#fff' : 'var(--text)'}>{value}%</text>
    </svg>
  );
}

const points = (list: [number, number][]) => list.map((p) => p.join(',')).join(' ');

/** 立体柱：柱高就是该平台最近一轮的提到率。周围的浮动小卡片只是装饰，只有“文章被引用”带真数字。 */
export function Bars3D({ series, cited }: { series: Series[]; cited: number }) {
  const many = series.length > 4;  // 平台多了：柱子占满整个台面，名字分两行，两边的装饰让开
  const gap = many ? 560 / series.length : Math.min(136, 420 / Math.max(series.length, 1));
  const w = Math.min(78, gap * 0.58), d = w * 0.44, dy = w * 0.24, base = 372, foot = 488, pill = Math.min(84, gap - 6);
  const start = 320 - (gap * (series.length - 1)) / 2 - (w + d) / 2;
  // 上边只留到最高那根柱子的标签，免得矮柱时空出一大块
  const crown = Math.min(40, base - Math.max(6, ...series.map((s) => whole(last(s)) * 3.4)) - dy - 66);
  return (
    <svg className={`bars3d${many ? ' many' : ''}`} viewBox={`0 ${crown} 640 ${534 - crown}`} role="img"
         aria-label={series.map((s) => `${s.label} ${whole(last(s))}%`).join('，')}>
      <defs>
        <radialGradient id="b3-ball" cx=".32" cy=".3" r=".75">
          <stop offset="0" stopColor="#eaf6ff" /><stop offset=".45" stopColor="#6fb4ff" /><stop offset="1" stopColor="#2445d6" />
        </radialGradient>
      </defs>
      <g className="b3-window" transform="translate(96 30) skewY(-7)">
        <rect x="0" y="40" width="470" height="240" rx="22" />
        <circle cx="24" cy="62" r="5" fill="#ff8a7a" /><circle cx="42" cy="62" r="5" fill="#ffc861" /><circle cx="60" cy="62" r="5" fill="#5fd39a" />
        {[120, 165, 210].map((y) => <path key={y} d={`M24 ${y}H446`} stroke="var(--accent)" strokeOpacity=".22" strokeDasharray="4 6" />)}
      </g>
      <image className="b3-plinth" href={plinth} x="0" y="299.7" width="640" height="180" />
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
            <rect x={cx - pill / 2} y={t - dy - 52} width={pill} height="36" rx="18" fill="var(--surface)" />
            <text x={cx} y={t - dy - 27} textAnchor="middle" className="bar-num">{whole(last(s))}%</text>
            <text x={cx} y={foot} textAnchor="middle" className="bar-name">
              {short(s.label).split(' ').map((part, j) => <tspan key={part} x={cx} dy={j ? '1.15em' : 0}>{part}</tspan>)}
            </text>
          </g>
        );
      })}
      {!many && <><g className="b3-float two" aria-hidden="true">
        <rect x="14" y="84" width="132" height="64" rx="16" className="b3-chip" />
        <path d="M30 103h16a5 5 0 0 1 5 5v9a5 5 0 0 1-5 5h-6l-6 5v-5h-4a5 5 0 0 1-5-5v-9a5 5 0 0 1 5-5Z" fill="#2f62f0" />
        <rect x="62" y="103" width="68" height="9" rx="4.5" fill="var(--accent)" opacity=".3" />
        <rect x="62" y="121" width="46" height="9" rx="4.5" fill="var(--accent)" opacity=".16" />
      </g>
      <g className="b3-float three" aria-hidden="true">
        <rect x="518" y="74" width="104" height="86" rx="18" className="b3-chip" />
        <path d="M538 138l19-22 15 11 28-33M564 93h17v17" fill="none" stroke="#2f62f0" strokeWidth="6" strokeLinecap="round" strokeLinejoin="round" />
      </g>
      {cited > 0 && (
        <g className="b3-float b3-cite">
          <rect x="8" y="290" width="122" height="62" rx="16" className="b3-chip" />
          <text x="24" y="315" className="b3-cite-name">文章被引用</text>
          <text x="24" y="340" className="b3-cite-num">{cited} 次</text>
        </g>
      )}</>}
      <circle className="b3-float" cx="604" cy="268" r="14" fill="url(#b3-ball)" />
      <circle className="b3-float two" cx="190" cy="66" r="10" fill="url(#b3-ball)" />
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
  const dashed = (i: number) => series.slice(0, i).some((s) => s.color === series[i].color);  // 同一家公司的网页和 API 颜色一样，后一条画成虚线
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
                  strokeWidth={i ? 2 : 3.5} strokeDasharray={dashed(i) ? '7 6' : undefined} strokeLinecap="round" strokeLinejoin="round" />
            {s.points.map((p) => <circle key={p.round} cx={x(p.round)} cy={y((p.k / p.n) * 100)} r={i ? 4 : 5.5}
                                         fill={s.color} stroke="var(--surface)" strokeWidth="2" />)}
          </g>
        ))}
      </svg>
      <div className="trend-note">
        {series.map((s, i) => {
          const p = hover == null ? last(s) : s.points.find((q) => q.round === hover);
          return (
            <span key={s.platform}>
              <i style={{ background: dashed(i) ? `repeating-linear-gradient(90deg, ${s.color} 0 4px, transparent 4px 7px)` : s.color }} />{s.label}　{p ? <><b>{whole(p)}%</b>　{p.k}/{p.n}</> : '这一轮没有'}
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
