import type { DraftDetail, DraftStep, DraftText, Outline, Checked, Picked } from '../api';

/** 正文的一段。Markdown 表格画成表格；脚本里的「画面」「文案」照原样分行。 */
export function Paragraph({ text }: { text: string }) {
  const lines = text.split('\n').filter((l) => l.trim());
  if (lines.length < 3 || !lines.every((l) => l.trim().startsWith('|'))) return <div translate="no" className="draft-text">{text}</div>;
  const rows = lines.map((l) => l.trim().replace(/^\||\|$/g, '').split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, '|')))
    .filter((r) => !r.every((c) => /^:?-+:?$/.test(c)));
  return (
    <div className="table-scroll"><table><thead><tr>{rows[0].map((c, i) => <th key={i} translate="no">{c}</th>)}</tr></thead>
      <tbody>{rows.slice(1).map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} translate="no">{c}</td>)}</tr>)}</tbody></table></div>
  );
}

function Step({ s, facts }: { s: DraftStep; facts: Map<string, string> }) {
  if (s.step === 'plan') {
    const o = s.out as Outline;
    return <>
      {o.reader && <div>提问的人：{o.reader}</div>}
      <div>直接回答：{o.answer || '现有资料答不了'}</div>
      {o.choose.length > 0 && <div>读者怎么选：{o.choose.join('；')}</div>}
      {o.points.map((p, i) => <div key={i}>第 {i + 1} 点：{p.say}
        <div className="muted">用到：{p.fact_ids.map((f) => facts.get(f) || '这条事实已经删掉了').join('；')}</div></div>)}
      {o.missing.length > 0 && <div>还缺：{o.missing.map((m) => (m.why ? `${m.need}（${m.why}）` : m.need)).join('；')}</div>}
    </>;
  }
  if (s.step === 'check') {
    const c = s.out as Checked;
    const all = [...c.rules, ...c.critic.map((p) => (p.quote ? `「${p.quote}」${p.why}` : p.why))];
    return <>{all.length ? all.map((t, i) => <div key={i}>{t}</div>) : <div className="ok">没有必须改的地方</div>}
      {c.advice.map((t, i) => <div key={`a${i}`} className="muted">建议：{t}</div>)}</>;
  }
  if (s.step === 'pictures') {
    const p = s.out as Picked;
    return <><div>看了图片库里 {p.looked} 张图的说明，{p.picked.length ? `挑了 ${p.picked.length} 张：` : '没有合适的'}</div>
      {p.picked.map((x) => <div key={x.picture_id}>第 {x.after} 段后面：{x.note}</div>)}</>;
  }
  const t = s.out as DraftText;
  return <><b translate="no">{t.title}</b><div className="muted" translate="no">{t.summary}</div>{t.body_paragraphs.map((p, i) => <Paragraph key={i} text={p} />)}</>;
}

const name = (s: DraftStep) => ({
  plan: '提纲', write: '第 1 版', revise: `第 ${s.round + 1} 版`, check: `第 ${s.round + 1} 版的检查和挑毛病`, pictures: '挑配图',
}[s.step]);

/** 写作过程：每一步的产物。 */
export default function DraftSteps({ d }: { d: DraftDetail }) {
  if (!d.steps?.length) return null;
  const facts = new Map(d.step_facts.map((f) => [f.fact_id, f.fact]));
  const m = d.material;
  return <>
    <h3>写作过程</h3>
    {m && <div className="muted" style={{ marginBottom: 8 }}>
      资料里有 {m.total} 条能用的事实，给了 {m.given} 条{m.conflicts > 0 && `，${m.conflicts} 条有冲突还没裁决，没有用`}
      {m.total - m.given - m.conflicts > 0 && `，还有 ${m.total - m.given - m.conflicts} 条太多了没有给`}。
      {(d.round || 0) > 0 ? `按意见改了 ${d.round} 轮。` : ''}</div>}
    {d.steps.map((s, i) => (
      <details key={i} className="note-box draft-step"><summary>{name(s)}</summary><Step s={s} facts={facts} /></details>))}
  </>;
}
