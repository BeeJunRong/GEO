import { useEffect, useState } from 'react';
import { api, LAYERS, type RoundMetrics, type VisibilityPlatform } from '../api';
import type { Focus, PageKey } from '../App';
import { Meter, Seg, errText } from '../components/ui';
import { Trend } from './dashboardCharts';
import { colorOf, last, moved, type Series } from './dashboardData';

type Metric = 'mention' | 'first' | 'recommend';
const METRIC: Record<Metric, [string, string]> = {
  mention: ['提到率', '问 100 次，有多少次提到我们'],
  first: ['首位率', '问 100 次，有多少次第一个就说到我们'],
  recommend: ['推荐率', '问 100 次，有多少次推荐了我们，当备选也算'],
};
const CHANGE = { 1: ['变高了', 'badge-green'], 0: ['没测出变化', 'badge-gray'], [-1]: ['变低了', 'badge-red'] } as const;

/** 分析 › 可见度：提到率、首位率、推荐率，和 AI 说我们时的口气。 */
export default function Visibility({ onNavigate }: { onNavigate: (page: PageKey, focus?: Focus) => void }) {
  const [platforms, setPlatforms] = useState<VisibilityPlatform[] | null>(null);
  const [metric, setMetric] = useState<Metric>('mention');
  const [err, setErr] = useState('');
  useEffect(() => { api.visibility().then((d) => setPlatforms(d.platforms)).catch((e) => setErr(errText(e))); }, []);

  const head = <>
    <h1 className="page-title">AI 有没有想到我们？</h1>
    <div className="page-sub">只算题目里没写品牌名的问题。每家 AI 看自己的走势，不同 AI 的数不要比高低。</div>
    {err && <div className="error">{err}</div>}
  </>;
  if (!platforms) return <div>{head}{!err && <div className="empty">正在读取…</div>}</div>;
  const have = platforms.filter((p) => p.rounds.some((r) => r.mention.n));
  if (!have.length) return <div>{head}<div className="empty">还没有打完分的回答，先到「监测 › 采集」问一轮。</div></div>;

  const series: Series[] = have.map((p) => ({
    platform: p.platform, label: p.label, color: colorOf(p.platform),
    points: p.rounds.filter((r) => r[metric].n).map((r) => ({ round: r.collect_round, k: r[metric].k, n: r[metric].n })),
  })).filter((s) => s.points.length);
  const latest = (p: VisibilityPlatform) => p.rounds.filter((r) => r.mention.n).pop() as RoundMetrics;
  const layers = Object.keys(LAYERS).filter((l) => l !== 'G' && have.some((p) => latest(p).layers[l]));
  const bad = have.reduce((n, p) => n + latest(p).tone.bad, 0);
  return (
    <div>
      {head}
      <div className="vis-pick"><Seg label="看哪个数" value={metric} onChange={setMetric} options={(Object.keys(METRIC) as Metric[]).map((k) => [k, METRIC[k][0]])} /><span className="muted">{METRIC[metric][1]}</span></div>
      <div className="vis-two">
        <section className="dash-card"><header><h2>各轮走势</h2></header>
          {series.length ? <Trend series={series} /> : <div className="muted">这一项还没有测到。</div>}</section>
        <section className="dash-card"><header><div><h2>最近一轮</h2><p className="muted">浅色一段是可能范围</p></div></header>
          <ul className="vis-now">{have.map((p) => {
            const r = latest(p), s = series.find((x) => x.platform === p.platform);
            const [text, badge] = CHANGE[s && last(s).round === r.collect_round ? moved({ ...s, points: s.points.slice(-2) }) : 0];
            return <li key={p.platform}><span>{p.label}<small className="muted">第 {r.collect_round} 轮{r.manual && '，人工录入'}</small></span>
              <Meter rate={r[metric]} color={colorOf(p.platform)} />
              {s && s.points.length > 1 ? <span className={`badge ${badge}`}>比上一轮{text}</span> : <small className="muted">只有一轮</small>}</li>;
          })}</ul></section>
      </div>
      <section className="dash-card">
        <header><div><h2>提到我们时，怎么说的</h2><p className="muted">最近一轮，从「AI 推荐不推荐」判断出来的</p></div>
          {bad > 0 && <button className="btn" onClick={() => onNavigate('answers', { show: 'bad', platform: have.find((p) => latest(p).tone.bad)!.platform })}>看说我们不好的 {bad} 条</button>}</header>
        <ul className="vis-tone">{have.map((p) => {
          const { good, neutral, bad: no } = latest(p).tone, all = good + neutral + no;
          return <li key={p.platform}><span>{p.label}</span>
            {all ? <><i>{([[good, 'good'], [neutral, 'neutral'], [no, 'bad']] as const).map(([n, k]) => n > 0 && <b key={k} className={k} style={{ flex: n }}>{n}</b>)}</i></> : <span className="muted">没有提到我们，或者没测到</span>}</li>;
        })}</ul>
        <div className="vis-key muted"><b className="good" />推荐<b className="neutral" />只是提到<b className="bad" />说我们不好</div>
      </section>
      {layers.length > 0 && <section className="dash-card">
        <header><div><h2>哪类问题想不到我们</h2><p className="muted">最近一轮的提到率</p></div></header>
        <div className="table-scroll"><table><thead><tr><th>问题类型</th>{have.map((p) => <th key={p.platform}>{p.label}</th>)}</tr></thead>
          <tbody>{layers.map((l) => <tr key={l}><td>{LAYERS[l]}</td>{have.map((p) => <td key={p.platform}><Meter rate={latest(p).layers[l] ?? { k: 0, n: 0 }} color={colorOf(p.platform)} /></td>)}</tr>)}</tbody></table></div>
      </section>}
    </div>
  );
}
