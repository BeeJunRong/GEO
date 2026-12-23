// 仪表盘和客户首页上的几个区块。数据都由页面传进来，这里不发请求。
import type { ReactNode } from 'react';
import { percent, type Comparison, type PublishedCited, type PublishedItem, type ReviewItem } from '../api';
import { short, whole, type Series } from './dashboardData';

// ---- 指标卡：图标是个立体小方块 ----
const TONES = {
  blue: ['#bcd6ff', '#3d7bff', '#2150d4', 'M10 36l5-5 5 4'],
  teal: ['#c4f2f4', '#26b5d6', '#137fa8', 'M33 37l4 3 8-12'],
  violet: ['#ddd6ff', '#7b69ee', '#4f3fc0', 'M10 27l12 6M10 34l8 4'],
  orange: ['#ffe0c9', '#ff8a4c', '#d95d1e', 'M38 27v9M38 42v.5'],
};

export function KpiCard({ tone, value, label, children }: {
  tone: keyof typeof TONES; value: ReactNode; label: string; children?: ReactNode;
}) {
  const [top, left, right, mark] = TONES[tone];
  return (
    <li>
      <div className="kpi-head">
        <svg viewBox="0 0 54 54" aria-hidden="true">
          <polygon points="27,3 50,15 27,27 4,15" fill={top} />
          <polygon points="4,15 27,27 27,52 4,40" fill={left} />
          <polygon points="50,15 27,27 27,52 50,40" fill={right} />
          <path d={mark} fill="none" stroke="#fff" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        <div><b>{value}</b><span>{label}</span></div>
      </div>
      <div className="kpi-foot">{children}</div>
    </li>
  );
}

// ---- 发出去的内容 ----
/** 每个平台只看最近一轮（接口按轮次从新到旧排）。 */
const latest = (record: PublishedItem) =>
  record.cited.filter((c, i) => record.cited.findIndex((x) => x.platform === c.platform) === i);

/** 最近一轮里引用了发出去内容的次数。只数“引用”，“搜到”和“看不出”不算。 */
export function citedNow(records: PublishedItem[]) {
  const by = new Map<string, number>();
  for (const c of records.flatMap(latest)) {
    if (c.state === 'cited' || c.state === 'not_cited') by.set(c.label, (by.get(c.label) ?? 0) + c.hits);
  }
  return { hits: [...by.values()].reduce((a, n) => a + n, 0), by: [...by].map(([label, hits]) => ({ label, hits })) };
}

const CITED_TEXT: Record<PublishedCited['state'], (c: PublishedCited) => string> = {
  cited: (c) => `${c.hits} 条回答引用`,
  not_cited: () => '还没引用',
  searched: (c) => `${c.hits} 条回答搜到过`,
  not_searched: () => '没搜到',
  unknown: () => '看不出',
};

export function Articles({ records, onOpen }: { records: PublishedItem[]; onOpen: () => void }) {
  const list = [...records].sort((a, b) => b.published_at.localeCompare(a.published_at));
  return (
    <section className="dash-card">
      <header>
        <div><h2>发出去的文章，有没有被引用</h2><p className="muted">每家只看最近一轮；“搜到”不等于引用</p></div>
        <button className="btn" onClick={onOpen}>看复测对比</button>
      </header>
      <ul className="dash-art">
        {list.slice(0, 6).map((r) => (
          <li key={r.record_id}>
            <div>
              <a href={r.url} target="_blank" rel="noreferrer">{r.title || r.url}</a>
              <small className="muted">{r.site || r.channel}，{r.published_at.slice(0, 10)} 发布</small>
            </div>
            <div className="dash-art-cited">
              {latest(r).map((c) => (
                <span key={c.platform} className={c.state === 'cited' ? 'on' : ''}>{short(c.label)} {CITED_TEXT[c.state](c)}</span>
              ))}
              {!r.cited.length && <span>发布后还没测过</span>}
            </div>
          </li>
        ))}
      </ul>
      {list.length > 6 && <p className="muted">只列最近 6 篇，一共 {list.length} 篇。</p>}
    </section>
  );
}

// ---- AI 说错了什么：只列人工确认过、现在仍然成立的 ----
export function Mistakes({ items, onOpen }: { items: ReviewItem[]; onOpen: () => void }) {
  const groups = new Map<string, { item: ReviewItem; by: Map<string, number> }>();
  for (const item of items) {
    if (item.decision?.result !== 'said_wrong' || !item.current) continue;
    const group = groups.get(item.fact_id) ?? { item, by: new Map<string, number>() };
    const name = short(item.platform_label);
    group.by.set(name, (group.by.get(name) ?? 0) + 1);
    groups.set(item.fact_id, group);
  }
  const total = (by: Map<string, number>) => [...by.values()].reduce((a, n) => a + n, 0);
  const list = [...groups.values()].sort((a, b) => total(b.by) - total(a.by));
  return (
    <section className="dash-card">
      <header>
        <div><h2>AI 说错了我们什么</h2><p className="muted">核对过资料、人工确认的才列出来</p></div>
        <button className="btn" onClick={onOpen}>去复核</button>
      </header>
      {!list.length && <div className="empty">还没有人工确认过的错误</div>}
      <ul className="dash-wrong">
        {list.slice(0, 4).map(({ item, by }) => (
          <li key={item.fact_id}>
            <small className="muted">{item.category}，{[...by].map(([name, n]) => `${name}说错 ${n} 次`).join('，')}</small>
            <del>{item.span}</del>
            <ins>{item.fact}</ins>
          </li>
        ))}
      </ul>
    </section>
  );
}

// ---- 各轮原始数字 ----
export function RawTable({ series }: { series: Series[] }) {
  const rounds = [...new Set(series.flatMap((s) => s.points.map((p) => p.round)))].sort((a, b) => a - b);
  return (
    <details className="dash-raw">
      <summary>看各轮的原始数字</summary>
      <div className="table-scroll">
        <table>
          <thead><tr><th>轮次</th>{series.map((s) => <th key={s.platform}>{short(s.label)}</th>)}</tr></thead>
          <tbody>
            {rounds.map((round) => (
              <tr key={round}>
                <td>第 {round} 轮</td>
                {series.map((s) => {
                  const p = s.points.find((q) => q.round === round);
                  return <td key={s.platform}>{p ? `${p.k}/${p.n}，${whole(p)}%` : '—'}</td>;
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

// ---- 客户首页：审核通过的复测结论 ----
export function Retests({ list, onOpen }: { list: Comparison[]; onOpen: () => void }) {
  // 接口按时间从新到旧，每个平台取第一条
  const newest = list.filter((c, i) => list.findIndex((x) => x.platform_label === c.platform_label) === i);
  if (!newest.length) return null;
  return (
    <section className="dash-card">
      <header>
        <div><h2>前后两轮比，有没有变化</h2><p className="muted">同样的问题前后各问一遍</p></div>
        <button className="btn" onClick={onOpen}>看复测对比</button>
      </header>
      <ul className="dash-retests">
        {newest.map((c) => (
          <li key={c.platform_label}>
            <strong>{short(c.platform_label)}</strong>
            <span className="num">{percent(c.base)} → {percent(c.cur)}</span>
            <span className="muted">第 {c.base_round} 轮到第 {c.cur_round} 轮。{c.conclusion?.text}{c.source_note ? ` ${c.source_note}` : ''}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
