import { useEffect, useState } from 'react';
import { api, fmtTime, type GoldRun } from '../api';

const SET: Record<string, string> = { practice: '练习份', sealed: '封存份', hard: '难题' };
const POINTS: [string, string][] = [
  ['mention', '提及'], ['recommend', '推荐'], ['rank', '位次'], ['fact_extract', '事实抽取'], ['fact_verdict', '事实判定'],
];
const pct = (v: number) => `${(v * 100).toFixed(1)}%`;

function Score({ p }: { p?: GoldRun['points'][string] }) {
  if (p?.not_measured) return <span className="muted">没有测到</span>;
  if (p?.value == null) return <span className="muted">没有数据</span>;
  const diff = p.change == null ? null : p.change * 100;
  return (
    <>
      <div><b>{pct(p.value)}</b>{p.n != null && <span className="muted">（{p.k}/{p.n}）</span>}</div>
      <div className="muted">{p.ci ? `区间 ${pct(p.ci[0])}–${pct(p.ci[1])}` : '算不出区间'}</div>
      {diff !== null && (
        <div className={Math.abs(diff) < 0.05 ? 'muted' : diff > 0 ? 'gold-up' : 'gold-down'}>
          {Math.abs(diff) < 0.05 ? '和上次一样' : `比上次${diff > 0 ? '高' : '低'} ${Math.abs(diff).toFixed(1)} 点`}
        </div>
      )}
      {!!p.unavailable && <div className="gold-down">{p.unavailable} 题没测到</div>}
    </>
  );
}

/** 答案是谁标的。没核对过的 AI 标注，分数只能叫「和 AI 标注的一致率」。 */
function Source({ s }: { s: GoldRun['label_source'] }) {
  if (!s || !(s.ai || s.human)) return <span className="muted">没有记录</span>;
  if (!s.ai) return <span className="badge badge-green">人工标注</span>;
  return (
    <>
      <span className="badge badge-amber">{s.human ? `AI 标注 ${s.ai} 题，人工 ${s.human} 题` : 'AI 标注'}</span>
      <div className="muted">{s.human ? '其中 AI 标的部分' : '分数'}只是和 AI 标注的一致率</div>
    </>
  );
}

export default function GoldRuns() {
  const [rows, setRows] = useState<GoldRun[] | null>(null);
  const [set, setSet] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => { api.goldRuns().then(setRows).catch((e) => setErr(e.message)); }, []);
  const shown = (rows || []).filter((r) => !set || r.set === set);

  return (
    <div>
      <h1 className="page-title">考试成绩</h1>
      <div className="page-sub">系统每次在评测集上考的分数。“比上次”只和同一份题的上一次比</div>
      {err && <div className="error">{err}</div>}
      <div className="toolbar">
        {[['', '全部'], ...Object.entries(SET)].map(([k, label]) => (
          <button key={k} className={set === k ? 'btn btn-primary' : 'btn'} onClick={() => setSet(k)}>{label}</button>
        ))}
        <span className="muted">练习份用来找毛病；封存份上线前才考，只看总分；难题是用虚构品牌编的</span>
      </div>
      {rows && (shown.length === 0 ? <div className="empty">没有数据。考过一次之后，成绩会出现在这里。</div> : (
        <div className="gold-scroll">
          <table>
            <thead><tr><th>时间和版本</th><th>哪份题</th><th>答案是谁标的</th>{POINTS.map(([k, label]) => <th key={k}>{label}</th>)}</tr></thead>
            <tbody>{shown.map((r) => (
              <tr key={r.run_id}>
                <td>{r.at ? fmtTime(r.at) : '时间没有记录'}
                  <div className="muted">模型：{r.llm === 'off' ? '没用' : r.model || '没有记录'}</div>
                  <div className="muted">规则 {r.rule_version || '—'} · 代码 {(r.code_version || '—').slice(0, 7)}</div>
                  {!!r.fact_versions?.length && <div className="muted">事实库 {r.fact_versions.join('、')}</div>}
                </td>
                <td>{SET[r.set || ''] || r.set || '没有记录'}
                  {r.n_items != null && <div className="muted">{r.n_items} 题{r.n_groups != null && `，${r.n_groups} 个问题`}</div>}
                  {r.paper_changed && <div className="muted">题目或答案换过，不和上次比</div>}
                  {r.gate && r.set !== 'practice' && (
                    <div><span className={r.gate.ok ? 'badge badge-green' : 'badge badge-red'} title={r.gate.reasons.join('\n')}>
                      {r.gate.ok ? (r.gate.overridden ? '写了理由后放行' : '可以上线') : '不许上线'}</span></div>
                  )}
                </td>
                <td><Source s={r.label_source} /></td>
                {POINTS.map(([k]) => <td key={k}><Score p={r.points?.[k]} /></td>)}
              </tr>
            ))}</tbody>
          </table>
        </div>
      ))}
    </div>
  );
}
