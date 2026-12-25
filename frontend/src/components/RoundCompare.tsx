import { useEffect, useState } from 'react';
import { api, type RoundPair, type VisibilityPlatform } from '../api';
import SourceMoves from './SourceMoves';
import { Meter, errText } from './ui';

/** 同一平台的两轮放在一起看：只比两轮都问过、问法没改过的题。 */
export default function RoundCompare({ platforms }: { platforms: VisibilityPlatform[] }) {
  const can = platforms.map((p) => ({ ...p, rounds: p.rounds.filter((r) => r.answers) })).filter((p) => p.rounds.length > 1);
  const [pick, setPick] = useState({ platform: can[0]?.platform ?? '', base: 0, cur: 0 });
  const [d, setD] = useState<RoundPair | null>(null);
  const [err, setErr] = useState('');
  const p = can.find((x) => x.platform === pick.platform) ?? can[0];
  const nos = p?.rounds.map((r) => r.collect_round) ?? [];
  const base = nos.includes(pick.base) ? pick.base : nos[nos.length - 2], cur = nos.includes(pick.cur) ? pick.cur : nos[nos.length - 1];
  useEffect(() => {
    if (!p) return;
    let live = true;
    setD(null); setErr('');
    api.roundPair(p.platform, base, cur).then((x) => { if (live) setD(x); }).catch((e) => { if (live) setErr(errText(e)); });
    return () => { live = false; };
  }, [p?.platform, base, cur]);
  if (!p) return null;
  const choose = (label: string, value: number, set: (n: number) => void) => <select aria-label={label} value={value} onChange={(e) => set(+e.target.value)}>
    {nos.map((n) => <option key={n} value={n}>第 {n} 轮</option>)}</select>;
  return <section className="dash-card">
    <header><div><h2>两轮对比</h2><p className="muted">只比两轮都问过、问法没改过的题</p></div>
      <div className="toolbar" style={{ margin: 0 }}>
        <select aria-label="哪家 AI" value={p.platform} onChange={(e) => setPick({ platform: e.target.value, base: 0, cur: 0 })}>{can.map((x) => <option key={x.platform} value={x.platform}>{x.label}</option>)}</select>
        {choose('前一轮', base, (n) => setPick({ platform: p.platform, base: n, cur }))}<span className="muted">和</span>{choose('后一轮', cur, (n) => setPick({ platform: p.platform, base, cur: n }))}
      </div></header>
    {err && <div className="error">{err}</div>}
    {!d ? !err && <div className="muted">正在读取…</div> : <>
      <p><b>{d.conclusion.text}</b></p>
      <p className="muted">共同题 {d.common_questions} 道{d.rewritten > 0 && `，另有 ${d.rewritten} 道改过问法，没有算`}。{d.source_note}</p>
      <div className="table-scroll"><table><thead><tr><th>提到率</th><th>第 {d.base_round} 轮</th><th>第 {d.cur_round} 轮</th></tr></thead><tbody>
        <tr><td>要看的题（不算对照题）</td><td><Meter rate={d.base} /></td><td><Meter rate={d.cur} /></td></tr>
        <tr><td>对照题{d.control && `（${d.control.questions} 道）`}</td>{d.control ? <><td><Meter rate={d.control.base} /></td><td><Meter rate={d.control.cur} /></td></> : <td colSpan={2} className="muted">没有对照题</td>}</tr>
      </tbody></table></div>
      <h3>来源的变化</h3>
      <SourceMoves key={`${d.platform}${d.base_round}-${d.cur_round}`} s={d.sources} rounds={[d.base_round, d.cur_round]} />
    </>}
  </section>;
}
