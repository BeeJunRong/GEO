import { useEffect, useState } from 'react';
import { api, fmtTime, getUser, type SpecialCase, type WorkKind } from '../api';
import type { Focus, PageKey } from '../App';
import { Detail } from '../pages/Answers';
import SourceMoves from './SourceMoves';
import { Drawer, errText } from './ui';

const BADGE: Record<SpecialCase['status'], string> = { pending: 'badge-amber', running: 'badge-blue', done: 'badge-green', rejected: 'badge-gray', failed: 'badge-red' };

function Case({ c, onClose, onChanged, onNavigate }: { c: SpecialCase; onClose: () => void; onChanged: (c: SpecialCase) => void; onNavigate: (p: PageKey, f?: Focus) => void }) {
  const role = getUser()?.role ?? '';
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [answer, setAnswer] = useState('');
  const run = async (fn: () => Promise<void>) => { setErr(''); setMsg(''); setBusy(true); try { await fn(); } catch (e) { setErr(errText(e)); } setBusy(false); };
  const decide = (ok: boolean) => run(async () => onChanged(await api.decideSpecial(c.special_id, ok, note)));
  const make = (q: SpecialCase['questions'][number], kind: WorkKind) => run(async () => {
    const t = await api.addTask({ title: `${kind === 'write' ? '写稿' : '补资料'}：${q.text}`.slice(0, 200), kind, question_id: q.question_id, special_id: c.special_id });
    setMsg(t.reused ? '这个问题已经有没做完的任务，没有重复建，依据记在那一条上' : '任务建好了');
  });
  if (answer) return <Detail id={answer} onClose={() => setAnswer('')} />;
  return <Drawer title={`${c.platform_label} · 第 ${c.base_round} 轮到第 ${c.cur_round} 轮`} onClose={onClose}>
    {err && <div className="error">{err}</div>}{msg && <div className="ok">{msg} <button className="btn" onClick={() => onNavigate('tasks')}>去看任务</button></div>}
    <p><span className={`badge ${BADGE[c.status]}`}>{c.status_label}</span> 不算对照题，提到率从 {c.base.k}/{c.base.n} 降到 {c.cur.k}/{c.cur.n}；对照题从 {c.control.base.k}/{c.control.base.n} 到 {c.control.cur.k}/{c.control.cur.n}，没有跟着降。共同题 {c.common_questions} 道。</p>
    {c.review && <p className="muted">{c.review.by}，{fmtTime(c.review.at)}，{c.review.ok ? '同意查' : '不查'}{c.review.note && `：${c.review.note}`}</p>}
    {(c.status === 'pending' || c.status === 'failed' || c.stuck) && (role === 'admin' ? <div className="note-box">
      <b>{c.stuck ? '上次查到一半断了，要不要重新查？' : '要不要查？'}</b><div className="muted">确认后用这两轮已有的回答查一次，不会再提问，也不花钱。之后要复测，到「监测 › 采集」看预估，另算次数和费用。</div>
      <div className="toolbar"><input aria-label="说明" placeholder="说明，不查时必填" maxLength={500} style={{ flex: 1, minWidth: 160 }} value={note} onChange={(e) => setNote(e.target.value)} />
        <button className="btn btn-primary" disabled={busy} onClick={() => decide(true)}>{busy ? '正在查…' : '确认，开始查'}</button>
        <button className="btn" disabled={busy || c.stuck || !note.trim()} onClick={() => decide(false)}>不查</button></div>
    </div> : <p className="muted">等管理员确认，确认前不会去查。</p>)}
    {c.result?.text && <><h3>查出来的</h3><div className="note-box">{c.result.text}</div></>}
    {c.result?.error && <div className="error">没有查成（{c.result.error}），可以再确认一次。</div>}
    <h3>哪些题少提到了</h3>
    <div className="table-scroll"><table><thead><tr><th>问题</th><th>第 {c.base_round} 轮</th><th>第 {c.cur_round} 轮</th><th /></tr></thead><tbody>
      {c.questions.map((q) => <tr key={q.question_id}><td>{q.text}{c.result?.gaps?.filter((g) => g.question_id === q.question_id).map((g) => <div key={g.report_id} className="muted">{g.evidence}</div>)}</td>
        <td><button className="btn" onClick={() => setAnswer(q.base_ids[0])}>{q.base[0]}/{q.base[1]}</button></td><td><button className="btn" onClick={() => setAnswer(q.cur_ids[0])}>{q.cur[0]}/{q.cur[1]}</button></td>
        <td>{c.status === 'done' && ['admin', 'operator', 'editor'].includes(role) && <div className="row-acts">
          <button className="btn" disabled={busy} onClick={() => make(q, 'fact')}>建补资料任务</button><button className="btn" disabled={busy} onClick={() => make(q, 'write')}>建写稿任务</button></div>}</td></tr>)}
    </tbody></table></div>
    {c.result?.sources && <><h3>来源的变化</h3><SourceMoves s={c.result.sources} rounds={[c.base_round, c.cur_round]} /></>}
  </Drawer>;
}

/** 提到率真的变低了的几次：等负责人确认，确认后才查。没有就不显示。 */
export default function Specials({ onNavigate }: { onNavigate: (page: PageKey, focus?: Focus) => void }) {
  const [list, setList] = useState<SpecialCase[]>([]);
  const [open, setOpen] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => { api.specials().then(setList).catch((e) => setErr(errText(e))); }, []);
  const now = list.find((c) => c.special_id === open);
  if (err) return <div className="error">{err}</div>;
  if (!list.length) return null;
  return <section className="dash-card">
    <header><div><h2>提到率变低，要不要查</h2><p className="muted">同样的题比上一轮低，而且对照题没有跟着降</p></div></header>
    <div className="table-scroll"><table><thead><tr><th>什么时候</th><th>哪家 AI</th><th>轮次</th><th>提到率</th><th>到哪一步</th><th /></tr></thead><tbody>
      {list.map((c) => <tr key={c.special_id}><td>{fmtTime(c.created_at)}</td><td>{c.platform_label}</td><td>第 {c.base_round} 轮到第 {c.cur_round} 轮</td>
        <td>{c.base.k}/{c.base.n} 到 {c.cur.k}/{c.cur.n}</td><td><span className={`badge ${BADGE[c.status]}`}>{c.status_label}</span></td>
        <td><button className="btn" onClick={() => setOpen(c.special_id)}>查看</button></td></tr>)}
    </tbody></table></div>
    {now && <Case c={now} onNavigate={onNavigate} onClose={() => setOpen('')} onChanged={(n) => setList((l) => l.map((x) => (x.special_id === n.special_id ? n : x)))} />}
  </section>;
}
