import { useEffect, useState } from 'react';
import { api, fmtTime, LAYERS, type RoundMetrics, type VisibilityPlatform } from '../api';
import type { Focus, PageKey } from '../App';
import { Detail } from './Answers';
import RoundCompare from '../components/RoundCompare';
import { Drawer, Meter, Seg, errText } from '../components/ui';
import { Trend } from './dashboardCharts';
import { colorOf, last, moved, type Series } from './dashboardData';

type Metric = 'mention' | 'first' | 'recommend';
const METRIC: Record<Metric, [string, string]> = {
  mention: ['提到率', '问 100 次，有多少次提到我们'],
  first: ['首位率', '问 100 次，有多少次第一个就说到我们'],
  recommend: ['推荐率', '问 100 次，有多少次推荐了我们，当备选也算'],
};
const CHANGE = { 1: ['变高了', 'badge-green'], 0: ['没测出变化', 'badge-gray'], [-1]: ['变低了', 'badge-red'] } as const;

function Evidence({ platform, round, metric, common, rounds, close }: {
  platform: string; round: number; metric: Metric; common: boolean; rounds: number[]; close: () => void;
}) {
  const [data, setData] = useState<Awaited<ReturnType<typeof api.visibilitySamples>>>();
  const [id, setId] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => {
    api.visibilitySamples(platform, round, metric, common, rounds).then(setData).catch(e => setErr(errText(e)));
  }, [platform, round, metric, common]);
  if (id) return <Detail id={id} onClose={() => setId('')} />;
  return <Drawer title={`第 ${round} 轮 · ${METRIC[metric][0]}`} onClose={close}>
    {!data ? err || '正在读取…' : <><p>命中 {data.k} 条，有效回答 {data.n} 条</p>
      {data.items.map(item => <p key={item.id}><button className="btn" onClick={() => setId(item.id)}>
        {item.hit ? '命中' : '未命中'} · {item.question} · 第 {item.repeat} 次{item.collected_at && ` · ${fmtTime(item.collected_at)}`}
      </button></p>)}</>}
  </Drawer>;
}

/** 共同题默认按每个平台的全部轮次算；也可以挑一个平台，只比其中几轮。 */
function RoundPicker({ platforms, only, onChange }: { platforms: VisibilityPlatform[]; only: { platform: string; rounds: number[] }; onChange: (o: { platform: string; rounds: number[] }) => void }) {
  const can = platforms.filter((p) => p.rounds.length > 2), p = can.find((x) => x.platform === only.platform);
  if (!can.length) return null;
  const flip = (n: number) => onChange({ ...only, rounds: only.rounds.includes(n) ? only.rounds.filter((x) => x !== n) : [...only.rounds, n].sort((a, b) => a - b) });
  return <><select aria-label="只比哪个平台" value={only.platform} onChange={(e) => onChange({ platform: e.target.value, rounds: [] })}>
    <option value="">全部轮次一起比</option>{can.map((x) => <option key={x.platform} value={x.platform}>只挑 {x.label} 的几轮</option>)}</select>
    {p?.rounds.map((r) => <label key={r.collect_round}><input type="checkbox" checked={only.rounds.includes(r.collect_round)} onChange={() => flip(r.collect_round)} /> 第 {r.collect_round} 轮</label>)}</>;
}

/** 分析 › 可见度：提到率、首位率、推荐率，和 AI 说我们时的口气。 */
export default function Visibility({ onNavigate }: { onNavigate: (page: PageKey, focus?: Focus) => void }) {
  const [platforms, setPlatforms] = useState<VisibilityPlatform[] | null>(null);
  const [metric, setMetric] = useState<Metric>('mention');
  const [evidence, setEvidence] = useState<{platform: string; round: number} | null>(null);
  const [scope, setScope] = useState('');
  const [err, setErr] = useState('');
  const [only, setOnly] = useState<{ platform: string; rounds: number[] }>({ platform: '', rounds: [] });  // 只比某个平台选中的几轮
  const [every, setEvery] = useState<VisibilityPlatform[]>([]);  // 全部轮次，给挑轮次和两轮对比用
  const common = scope === 'common';
  useEffect(() => {
    let live = true;
    setPlatforms(null); setErr('');
    api.visibility(common, only.platform, only.rounds).then(d => { if (live) { setPlatforms(d.platforms); if (!common) setEvery(d.platforms); } }).catch(e => { if (live) setErr(errText(e)); });
    return () => { live = false; };
  }, [common, only]);
  const names: Record<string, string> = { priority: '重点题', standard: '全量', quick: '快速', no_brand: '无品牌词', manual: '人工', unknown: '未标记范围' };
  const scopes = [...new Set((platforms ?? []).flatMap(p => p.rounds.map(r => r.scope)))];
  const selected = scope || (scopes.includes('priority') ? 'priority' : scopes[0]);

  const head = <>
    <h1 className="page-title">AI 有没有想到我们？</h1>
    <div className="page-sub">主指标只算不含品牌名的自然原题。每家 AI 看自己的走势，不同 AI 的数不要比高低。</div>
    <div className="toolbar"><span className="muted">对比范围</span><select aria-label="对比范围" value={selected || ''} onChange={e => { setScope(e.target.value); setOnly({ platform: '', rounds: [] }); }}>
      {scopes.map(k => <option key={k} value={k}>{names[k] || k}</option>)}
      <option value="common">每个平台各轮的共同自然题</option>
    </select>{common && <RoundPicker platforms={every} only={only} onChange={setOnly} />}</div>
    {err && <div className="error">{err}</div>}
  </>;
  if (!platforms) return <div>{head}{!err && <div className="empty">正在读取…</div>}</div>;
  const visible = platforms.filter(p => !common || !only.platform || p.platform === only.platform).map(p => ({...p, rounds: p.rounds.filter(r => common || r.scope === selected)}));
  const grouped = visible.flatMap(p => p.rounds.slice(-1).map(r => <tr key={p.platform}>
    <td>{p.label} · 第 {r.collect_round} 轮</td>
    <td>{r.completion ? `${r.completion.answers}/${r.completion.planned}` : '未知'}{!!r.completion?.failed && <div className="late">{r.completion.failed} 条没采到</div>}</td>
    {['natural', 'scenario', 'structured'].map(k => {
      const rate = r.by_strategy[k];
      return <td key={k}>{rate.n ? `${(100 * rate.k / rate.n).toFixed(1)}%（${rate.k}/${rate.n}）` : '无数据'}</td>;
    })}
  </tr>));
  const table = !common && grouped.length > 0 && <section className="dash-card"><h2>最近一轮的提及率</h2><div className="table-scroll"><table><thead><tr><th>渠道</th><th>采到/计划</th><th>自然原题</th><th>消费者场景</th><th>结构化</th></tr></thead><tbody>{grouped}</tbody></table></div></section>;
  const have = visible.filter((p) => p.rounds.some((r) => r.mention.n));
  if (!have.length) return <div>{head}{table}<div className="empty">当前范围没有可比较的自然原题。</div></div>;
  const changed = have.filter((p) => new Set(p.rounds.map((r) => r.repeats).filter(Boolean)).size > 1);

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
      {evidence && <Evidence {...evidence} metric={metric} common={common} rounds={only.platform === evidence.platform ? only.rounds : []} close={() => setEvidence(null)} />}
      {table}
      {changed.length > 0 && <div className="warn">{changed.map((p) => p.label).join('、')}各轮每题问的次数不一样（{changed[0].rounds.map((r) => `第 ${r.collect_round} 轮 ${r.repeats ?? '?'} 次`).join('，')}），次数少的那轮可能范围更宽，不要直接比高低。</div>}
      <div className="vis-pick"><Seg label="看哪个数" value={metric} onChange={setMetric} options={(Object.keys(METRIC) as Metric[]).map((k) => [k, METRIC[k][0]])} /><span className="muted">{METRIC[metric][1]}</span></div>
      <div className="vis-two">
        <section className="dash-card"><header><h2>各轮走势</h2></header>
          {series.length ? <Trend series={series} /> : <div className="muted">这一项还没有测到。</div>}</section>
        <section className="dash-card"><header><div><h2>最近一轮</h2><p className="muted">浅色一段是可能范围</p></div></header>
          <ul className="vis-now">{have.map((p) => {
            const r = latest(p), s = series.find((x) => x.platform === p.platform);
            const [text, badge] = CHANGE[s && last(s).round === r.collect_round ? moved({ ...s, points: s.points.slice(-2) }) : 0];
            return <li key={p.platform}><span>{p.label}<small className="muted">第 {r.collect_round} 轮{r.manual && '，人工录入'}{common && p.common_questions != null && `，共同题 ${p.common_questions} 道`}</small>
              {r.few && <small className="late">回答不到 10 条，只能参考</small>}
              <button className="btn" onClick={() => setEvidence({platform: p.platform, round: r.collect_round})}>查看 {r[metric].k}/{r[metric].n} 条依据</button></span>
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
      {!common && <RoundCompare platforms={every} />}
      {layers.length > 0 && <section className="dash-card">
        <header><div><h2>哪类问题想不到我们</h2><p className="muted">最近一轮的提到率</p></div></header>
        <div className="table-scroll"><table><thead><tr><th>问题类型</th>{have.map((p) => <th key={p.platform}>{p.label}</th>)}</tr></thead>
          <tbody>{layers.map((l) => <tr key={l}><td>{LAYERS[l]}</td>{have.map((p) => <td key={p.platform}><Meter rate={latest(p).layers[l] ?? { k: 0, n: 0 }} color={colorOf(p.platform)} /></td>)}</tr>)}</tbody></table></div>
      </section>}
    </div>
  );
}
