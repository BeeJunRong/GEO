import { useEffect, useState } from 'react';
import { api, fmtTime, getUser, type GoldRun } from '../api';

const SET: Record<string, string> = { practice: '练习份', sealed: '封存份', hard: '难题' };
const POINTS: [string, string][] = [
  ['mention', '提及'], ['recommend', '推荐'], ['rank', '位次'], ['fact_extract', '事实抽取'], ['fact_verdict', '事实判定'],
];
const MODE: Record<string, string> = { single: '一次抽取', steps: '分三步抽取', vote: '分三步、多次投票' };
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
      {p.contradicted && (
        <div className="muted">{p.contradicted.n ? `判为矛盾的确实矛盾 ${p.contradicted.k}/${p.contradicted.n}` : '没有判为矛盾的'}</div>
      )}
    </>
  );
}

/** 答案是谁标的、标得有多一致。没核对过的 AI 标注，分数只能叫「和 AI 标注的一致率」。 */
function Source({ s }: { s: GoldRun['label_source'] }) {
  if (!(s.ai || s.human)) return <span className="muted">没有记录</span>;
  const who = [s.people && `${s.people} 个人`, s.models && `${s.models} 个模型`].filter(Boolean).join('、');
  return (
    <>
      {s.ai ? <span className="badge badge-amber">{s.human ? `AI 标注 ${s.ai} 题，人工 ${s.human} 题` : 'AI 标注'}</span>
        : <span className="badge badge-green">人工标注</span>}
      {who && <div className="muted">由 {who}标</div>}
      {!!s.half && <div className="muted">AI 标的题里，有 {s.half} 题的提及、推荐、位次是人标的</div>}
      {!!s.ai && <div className="muted">{s.human ? '其中 AI 标的部分' : '分数'}只是和 AI 标注的一致率</div>}
      {getUser()?.role === 'admin' && <Agree s={s} />}
    </>
  );
}

/** 只有管理员能看到。 */
function Agree({ s }: { s: GoldRun['label_source'] }) {
  if (!s.agreement) return <div className="muted">没有记录一致率</div>;
  const lines = ([['human', '人工', s.people], ['ai', 'AI ', s.models]] as const).flatMap(([type, name, used]) => {
    const rows = s.agreement!.filter((r) => r.type === type);
    if (used && !rows.length) return [`${name}标注还没有做过一致性检查`];
    return rows.map((r) => {
      const between = type === 'ai' ? '两个模型之间' : '两个人之间';
      const point = POINTS.find(([k]) => k === r.lowest.point)?.[1];
      return `${r.kind === 'repeat' ? '同一个人前后两次' : between}：最低的是${point}，${pct(r.lowest.rate)} 一致（${r.lowest.agree}/${r.lowest.n}）`;
    });
  });
  return <>{lines.map((x, i) => <div key={i} className="muted">{x}</div>)}</>;
}

export default function GoldRuns() {
  const [rows, setRows] = useState<GoldRun[] | null>(null);
  const [set, setSet] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => { api.goldRuns().then(setRows).catch((e) => setErr(e.message)); }, []);
  const shown = (rows || []).filter((r) => !set || r.set === set);

  return (
    <div>
      <h1 className="page-title">系统考了多少分？</h1>
      <div className="page-sub">系统每次在评测集上考的分数。“比上次”只和条件相同的上一次比：同一份题，用没用模型、抽取说法的方式、文字类说法有没有交给模型（GEO_CLAIM_LLM）都一样</div>
      {err && <div className="error">{err}</div>}
      <div className="toolbar">
        {[['', '全部'], ...Object.entries(SET)].map(([k, label]) => (
          <button key={k} className={set === k ? 'btn btn-primary' : 'btn'} onClick={() => setSet(k)}>{label}</button>
        ))}
        <span className="muted">练习份用来找毛病；封存份上线前才考，只看总分；难题是用虚构品牌编的。真实回答里矛盾很少，矛盾判得准不准主要看难题</span>
      </div>
      {rows && (shown.length === 0 ? <div className="empty">没有数据。考过一次之后，成绩会出现在这里。</div> : (
        <div className="gold-scroll">
          <table>
            <thead><tr><th>时间和版本</th><th>哪份题</th><th>答案是谁标的</th>{POINTS.map(([k, label]) => <th key={k}>{label}</th>)}</tr></thead>
            <tbody>{shown.map((r) => (
              <tr key={r.run_id}>
                <td>{r.at ? fmtTime(r.at) : '时间没有记录'}
                  <div className="muted">模型：{r.llm === 'off' ? '没用' : r.model || '没有记录'}</div>
                  {r.llm !== 'off' && <div className="muted">抽取说法：{MODE[r.claim_mode || ''] || '没有记录'}</div>}
                  {r.claim_llm === 'off' && <div className="muted">文字类说法没有交给模型对照</div>}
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
