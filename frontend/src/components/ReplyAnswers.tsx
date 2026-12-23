import { useEffect, useState } from 'react';
import { api, fmtTime, getUser, type AnswerText, type ReplyAnswer, type ReviewKind } from '../api';

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const KIND: Record<ReviewKind, { label: string; roles: string[]; who: string }> = {
  editor: { label: '内容审核', roles: ['admin', 'editor'], who: '编辑' }, fact: { label: '事实审核', roles: ['admin', 'fact_reviewer'], who: '审核员' },
};
const day = (add: number) => new Date(Date.now() + (add * 24 + 8) * 3600_000).toISOString().slice(0, 10);  // 北京时间的日期

function EditModal({ a, types, onClose, onDone }: { a: ReplyAnswer | null; types: { key: string; label: string }[]; onClose: () => void; onDone: () => void }) {
  const [v, setV] = useState<AnswerText>(a ? { type: a.type, question: a.question, about: a.about, text: a.text, used_fact_ids: a.used_fact_ids, valid_from: a.valid_from, valid_to: a.valid_to }
    : { type: '', question: '', about: '', text: '', used_fact_ids: [], valid_from: day(0), valid_to: day(90) });
  const [facts, setFacts] = useState<{ fact_id: string; fact: string }[]>([]);
  const [find, setFind] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => { api.facts().then(setFacts).catch((e) => setErr(errText(e))); }, []);
  const set = (b: Partial<AnswerText>) => setV({ ...v, ...b });
  const picked = v.used_fact_ids;
  const shown = facts.filter((f) => picked.includes(f.fact_id) || (find.trim() && f.fact.toLowerCase().includes(find.trim().toLowerCase()))).slice(0, 30);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault(); setErr('');
    try { await (a ? api.editAnswer(a.answer_id, { ...v, rev: a.rev }) : api.addAnswer(v)); onDone(); } catch (x) { setErr(errText(x)); }
  };
  return (
    <div className="modal-mask" onClick={onClose}>
      <form className="modal modal-wide fact-edit" style={{ maxHeight: '88vh', overflow: 'auto' }} onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <div className="modal-head">{a ? '改标准答案' : '写标准答案'}</div>
        {err && <div className="error">{err}</div>}
        <label>哪一类问题<select required value={v.type} onChange={(e) => set({ type: e.target.value })}>
          <option value="">选一类</option>{types.map((t) => <option key={t.key} value={t.key}>{t.label}</option>)}</select></label>
        <label>回答什么问题<input required maxLength={200} placeholder="例如：容量多大" value={v.question} onChange={(e) => set({ question: e.target.value })} /></label>
        <label>哪个产品（所有产品都一样就空着）<input maxLength={100} value={v.about} onChange={(e) => set({ about: e.target.value })} /></label>
        <label>答案，会原样发出去，最多 200 字<textarea required rows={3} maxLength={200} value={v.text} onChange={(e) => set({ text: e.target.value })} /></label>
        <label>引用的事实，至少一条<input placeholder="输入几个字找事实" value={find} onChange={(e) => setFind(e.target.value)} /></label>
        {shown.map((f) => <label key={f.fact_id} className="gold-choice">
          <input type="checkbox" checked={picked.includes(f.fact_id)} onChange={(e) => set({ used_fact_ids: e.target.checked ? [...picked, f.fact_id] : picked.filter((x) => x !== f.fact_id) })} />{f.fact}</label>)}
        <label>哪天生效<input required type="date" value={v.valid_from} onChange={(e) => set({ valid_from: e.target.value })} /></label>
        <label>哪天到期<input required type="date" value={v.valid_to} onChange={(e) => set({ valid_to: e.target.value })} /></label>
        <div className="muted">不能有联系方式、站外链接、别的品牌、功效的话。保存后两项审核都要做。</div>
        <div className="row-acts"><button className="btn btn-primary">保存</button><button type="button" className="btn" onClick={onClose}>取消</button></div>
      </form>
    </div>
  );
}

function ViewModal({ a, canWrite, onEdit, onClose, onChanged }: { a: ReplyAnswer; canWrite: boolean; onEdit: () => void; onClose: () => void; onChanged: () => Promise<void> }) {
  const me = getUser();
  const [notes, setNotes] = useState({ editor: '', fact: '' });
  const [reason, setReason] = useState('');
  const [err, setErr] = useState('');
  const act = async (fn: () => Promise<unknown>) => { setErr(''); try { await fn(); } catch (e) { setErr(errText(e)); } finally { await onChanged(); } };
  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal modal-wide" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">{a.question}</div>
        {err && <div className="error">{err}</div>}
        <div className="muted">{a.type_label}，{a.about || '所有产品都一样'}，第 {a.rev} 版，{a.valid_from} 到 {a.valid_to}</div>
        <div className="note-box">{a.text}</div>
        <h3>引用的事实</h3>
        {a.facts.map((f) => <div key={f.fact_id} className="note-box">{f.fact}</div>)}
        <h3>两人审核</h3>
        <div className="review-pair">{(Object.keys(KIND) as ReviewKind[]).map((k) => {
          const r = a.reviews[k];
          const other = a.reviews[k === 'editor' ? 'fact' : 'editor'];
          const review = (ok: boolean) => act(() => api.reviewAnswer(a.answer_id, { kind: k, ok, rev: a.rev, note: notes[k] }));
          return <div key={k} className="note-box">
            <b>{KIND[k].label}</b>　<span className={`badge ${!r ? 'badge-gray' : r.ok ? 'badge-green' : 'badge-red'}`}>{!r ? '没审' : r.ok ? '通过' : '不通过'}</span>
            {r && <div>{r.by}，{fmtTime(r.at)}{r.note && `：${r.note}`}</div>}
            {!KIND[k].roles.includes(me?.role || '') ? <div className="muted">由{KIND[k].who}审核</div>
              : other?.by === me?.username ? <div className="muted">另一项是你审的，这项要换一位同事</div>
                : <div className="toolbar">
                  <input aria-label={`${KIND[k].label}意见`} placeholder="意见（选填）" style={{ flex: 1, minWidth: 120 }} value={notes[k]} onChange={(e) => setNotes({ ...notes, [k]: e.target.value })} />
                  <button className="btn btn-primary" onClick={() => review(true)}>通过</button><button className="btn" onClick={() => review(false)}>不通过</button>
                </div>}
          </div>;
        })}</div>
        <div className={a.block ? 'muted' : 'ok'} style={{ marginTop: 12 }}>{a.block ? `现在不能用：${a.block}` : '两项审核都通过了，可以用。'}</div>
        {a.stopped && <div className="muted">{fmtTime(a.stopped.at)} 由 {a.stopped.by} 停用：{a.stopped.reason}</div>}
        <form className="toolbar" style={{ marginTop: 12 }} onSubmit={(e) => { e.preventDefault(); act(() => api.stopAnswer(a.answer_id, reason)).then(() => setReason('')); }}>
          {canWrite && <button type="button" className="btn" onClick={onEdit}>修改</button>}
          <input required aria-label="停用原因" placeholder="停用要写原因" style={{ flex: 1, minWidth: 160 }} value={reason} onChange={(e) => setReason(e.target.value)} />
          <button className="btn">停用</button>
          <button type="button" className="btn" onClick={onClose}>关闭</button>
        </form>
      </div>
    </div>
  );
}

/** 标准答案：写、两人审核、停用。 */
export default function ReplyAnswers() {
  const canWrite = ['admin', 'editor'].includes(getUser()?.role || '');
  const [data, setData] = useState<{ answers: ReplyAnswer[]; types: { key: string; label: string }[] } | null>(null);
  const [open, setOpen] = useState('');
  const [editing, setEditing] = useState<string | null>(null);  // 空串是新写一条
  const [err, setErr] = useState('');
  const load = async () => { try { setData(await api.replyAnswers()); setErr(''); } catch (e) { setErr(errText(e)); } };
  useEffect(() => { load(); }, []);
  const a = data?.answers.find((x) => x.answer_id === open);
  return <>
    <h2>标准答案</h2>
    <p className="muted">评论问到了就原样用。要两个人审核，改了要重审；引用的事实变了或者到期了，会自动停用。</p>
    {err && <div className="error">{err}</div>}
    {canWrite && <div className="toolbar"><button className="btn" onClick={() => setEditing('')}>写一条</button></div>}
    {data && (data.answers.length === 0 ? <div className="empty">还没有标准答案</div> : (
      <div className="table-scroll"><table><thead><tr><th>问题</th><th>答案</th><th>现在</th><th /></tr></thead>
        <tbody>{data.answers.map((x) => (
          <tr key={x.answer_id}>
            <td>{x.question}<div className="muted">{x.type_label}，{x.about || '所有产品都一样'}</div></td><td style={{ overflowWrap: 'anywhere' }}>{x.text}</td>
            <td><span className={`badge ${x.block ? 'badge-amber' : 'badge-green'}`}>{x.block ? '不能用' : '可以用'}</span><div className="muted">{x.block || `到 ${x.valid_to}`}</div></td>
            <td><button className="btn" onClick={() => setOpen(x.answer_id)}>查看和审核</button></td>
          </tr>))}</tbody></table></div>))}
    {a && editing === null && <ViewModal a={a} canWrite={canWrite} onEdit={() => setEditing(a.answer_id)} onClose={() => setOpen('')} onChanged={load} />}
    {editing !== null && data && <EditModal a={data.answers.find((x) => x.answer_id === editing) || null} types={data.types} onClose={() => setEditing(null)} onDone={() => { setEditing(null); load(); }} />}
  </>;
}
