import { useEffect, useState } from 'react';
import { api, getUser, fmtTime, percent, PLATFORMS, type Comparison, type Question, type Rate } from '../api';
import Published from '../components/Published';
import ScoreJob from '../components/ScoreJob';
import { usePlatform } from '../usePlatform';

const STATUS = { draft: '待审核', approved: '已通过，客户可见', withdrawn: '已撤回' };

/** 两轮里有没测到的项的回答数。早期的对比没有存。 */
const missed = (c: Comparison) => (c.base?.unmeasured ?? 0) + (c.cur?.unmeasured ?? 0);

function RateCell({ r }: { r?: Rate }) {
  if (r?.k == null) return <>—</>;  // 早期的对比没有存次数
  if (!r.n) return <>没有数据</>;
  return (
    <>{percent(r)} <span className="muted">（{r.k}/{r.n}{r.ci ? `，100 次里大约 ${Math.round(r.ci[0] * 100)} 到 ${Math.round(r.ci[1] * 100)} 次` : ''}）</span></>
  );
}

export default function Retest({ role: roleProp }: { role?: string } = {}) {
  const role = roleProp ?? getUser()?.role ?? '';
  const isClient = role === 'client';
  const [comps, setComps] = useState<Comparison[]>([]);
  const [platform, setPlatform] = usePlatform();
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [clicked, setClicked] = useState(0);
  const [qs, setQs] = useState<Question[]>([]);
  const [picked, setPicked] = useState<Set<string>>(new Set());

  const load = () => { api.comparisons().then(setComps).catch((e) => setErr(String(e))); };
  const loadQs = () => api.questions().then((all) => {
    const free = all.filter((q) => !q.contains_brand_word && (q.strategy || 'natural') === 'natural');
    setQs(free);
    setPicked(new Set(free.filter((q) => q.is_control).map((q) => q.question_id)));
  }).catch((e) => setErr(String(e)));
  useEffect(() => { load(); if (!isClient) loadQs(); }, []);

  const act = async (fn: () => Promise<unknown>, done: string) => {
    setErr(''); setMsg(''); setBusy(true);
    try { await fn(); setMsg(done); load(); } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };
  const run = () => act(async () => { await api.retest('formal', platform); setClicked((n) => n + 1); },
    '已经排队，在后台做，可以离开这个页面。做完后结论在下面第一行');
  const toggle = (id: string) => {
    const next = new Set(picked);
    if (!next.delete(id)) next.add(id);
    setPicked(next);
  };
  const saved = qs.filter((q) => q.is_control).length;
  const approve = (c: Comparison) => {
    if (window.confirm('通过后，客户马上就能看到这条对比。结论和数字都核对过了吗？'))
      act(() => api.reviewComparison(c.comparison_id!, 'approved'), '已通过，客户现在能看到');
  };

  return (
    <div>
      <h1 className="page-title">做完以后，有没有变好？</h1>
      <div className="page-sub">
        用同一批问题隔一段时间再问一遍。两次的范围不重叠，而且对照题没有跟着变，才算「有变化」。
        只比两轮都问过的问题，对照题单独算，所以和报告里的数字会不同
      </div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      {!isClient && (
        <>
          <div className="toolbar">
            <select value={platform} onChange={(e) => setPlatform(e.target.value)}>
              {PLATFORMS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
            </select>
            <button className="btn btn-primary" disabled={busy} onClick={run}>{busy ? '处理中…' : '对比最近两轮'}</button>
          </div>
          {(role === 'admin' || role === 'operator') && <ScoreJob kind="retest" platform={platform} clicked={clicked} onChange={load} />}
          <details className="card" style={{ marginBottom: 18 }}>
            <summary style={{ cursor: 'pointer' }}>
              对照题：{saved ? `${saved} 个` : '还没有设，对比时不能下结论'}
            </summary>
            <p className="muted">
              挑几个没有做过任何优化的问题当对照。如果对照题也一起涨，说明是 AI 平台自己变了，不是我们做的内容起了作用。
              请在做优化之前选好，不要看到结果再改。
            </p>
            <div style={{ maxHeight: 280, overflow: 'auto' }}>
              {qs.map((q) => (
                <label key={q.question_id} style={{ display: 'block', padding: '5px 0', cursor: 'pointer' }}>
                  <input type="checkbox" checked={picked.has(q.question_id)} onChange={() => toggle(q.question_id)} /> {q.text}
                </label>
              ))}
              {!qs.length && <div className="muted">标准库里还没有不含品牌名的问题</div>}
            </div>
            <div style={{ marginTop: 12 }}>
              <button className="btn btn-primary" disabled={busy || !qs.length}
                      onClick={() => act(async () => { await api.setControls([...picked]); await loadQs(); }, '对照题已保存，下次对比生效')}>
                保存（已选 {picked.size} 个）
              </button>
            </div>
          </details>
        </>
      )}
      {comps.length === 0 ? <div className="empty">{isClient ? '还没有可以查看的对比' : '还没有对比'}</div> : (
        <div className="table-scroll"><table>
          <thead><tr>
            <th>AI 平台</th><th>轮次</th><th>上一次提及率</th><th>这一次提及率</th><th>结论</th>
            {!isClient && <><th>综合分变化（内部）</th><th>状态</th><th>操作</th></>}
          </tr></thead>
          <tbody>{comps.map((c, i) => (
            <tr key={c.comparison_id ?? i}>
              <td>{c.platform_label}<div className="muted">{fmtTime(c.created_at)}</div></td>
              <td style={{ whiteSpace: 'nowrap' }}>第 {c.base_round} → {c.cur_round} 轮
                {c.common_questions != null && <div className="muted">两轮都问过 {c.common_questions} 题</div>}</td>
              <td><RateCell r={c.base} /></td>
              <td><RateCell r={c.cur} /></td>
              <td>
                <strong>{c.conclusion?.text ?? '旧数据，没有结论'}</strong>
                {c.control && <div className="muted">对照题：{percent(c.control.base)} → {percent(c.control.cur)}（{c.control.cur.n} 个回答）</div>}
                {c.source_note && <div className="muted">{c.source_note}</div>}
              </td>
              {!isClient && (
                <>
                  <td>{c.delta_total != null ? (c.delta_total >= 0 ? '+' : '') + c.delta_total : c.total_reason ? '不能比' : missed(c) ? '没有测到' : '—'}
                    {c.total_reason && <div className="muted">{c.total_reason}</div>}
                    {missed(c) > 0 && <div className="muted">{missed(c)} 条回答有没测到的项，没有用来算</div>}</td>
                  <td>{c.review ? STATUS[c.review.status] : '仅内部'}</td>
                  <td><div className="row-acts">
                    {role === 'admin' && c.review && (c.review.status === 'approved'
                      ? <button className="btn" disabled={busy} onClick={() => act(() => api.reviewComparison(c.comparison_id!, 'withdrawn'), '已撤回，客户看不到了')}>撤回</button>
                      : <button className="btn btn-primary" disabled={busy} onClick={() => approve(c)}>审核通过</button>)}
                    {role === 'admin' && c.comparison_id && <button className="btn" onClick={() => act(() => api.delComparison(c.comparison_id!), '已删除')}>删除</button>}
                  </div></td>
                </>
              )}
            </tr>))}
          </tbody>
        </table></div>
      )}
      {(role === 'admin' || role === 'operator') && <Published />}
    </div>
  );
}
