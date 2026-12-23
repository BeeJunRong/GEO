import { useEffect, useState } from 'react';
import { api, fmtTime, percent, PLATFORMS, type PublishedChange, type PublishedCited, type PublishedData, type PublishedItem, type Question, type Rate } from '../api';

const rate = (r: Rate | null) => (r?.n ? `${percent(r)}（${r.k}/${r.n}）` : '没有数据');

/** 一轮里有没有引用这篇。没有来源信息的不能说成没有引用，搜到的不能说成引用。 */
function citedText(c: PublishedCited): string {
  const left = c.asked - c.known;
  const tail = c.known && left ? `。另有 ${left} 条没有来源信息，没算进去` : '';
  if (c.state === 'unknown') return `看不出来：${c.asked} 条回答都没有来源信息`;
  if (c.state === 'cited') return `被引用了：${c.known} 条回答里有 ${c.hits} 条${tail}`;
  if (c.state === 'searched') return `搜到了：${c.known} 条回答里有 ${c.hits} 条。只知道搜到，不知道有没有引用${tail}`;
  return `${c.state === 'not_cited' ? '没有被引用' : '没有搜到'}：${c.known} 条回答里都没有${tail}`;
}

function Cited({ c }: { c: PublishedCited }) {
  return (
    <li>
      {c.label} 第 {c.round} 轮{c.manual && '（人工录入）'}：{citedText(c)}
      {c.questions.map((q) => <div className="muted" key={q.question_id}>「{q.text}」{q.asked} 条里有 {q.hits} 条</div>)}
    </li>
  );
}

function Change({ c }: { c: PublishedChange }) {
  return (
    <li>
      {c.label}：<strong>{c.conclusion.text}</strong>
      {c.base && c.cur && <div className="muted">对应的问题，第 {c.base.round} 轮 {rate(c.base)} → 第 {c.cur.round} 轮 {rate(c.cur)}
        {c.control ? `；对照题 ${rate(c.control.base)} → ${rate(c.control.cur)}` : ''}</div>}
      {c.source_note && <div className="muted">{c.source_note}</div>}
    </li>
  );
}

function Item({ item, questions, busy, onSave }:
  { item: PublishedItem; questions: Question[]; busy: boolean; onSave: (ids: string[]) => void }) {
  const [ids, setIds] = useState(item.question_ids);
  useEffect(() => setIds(item.question_ids), [item.question_ids.join()]);
  const text = (id: string) => questions.find((q) => q.question_id === id)?.text ?? '（问题已删除）';
  const chosen = questions.filter((q) => ids.includes(q.question_id)).length;  // 已删除的保存时会去掉，不算
  // 每个平台先看最近一轮，以前的收起来
  const latest = PLATFORMS.flatMap(([p]) => item.cited.find((c) => c.platform === p) ?? []);
  const older = item.cited.filter((c) => !latest.includes(c));
  return (
    <div className="card" style={{ marginBottom: 12 }}>
      <div className="run-job-head">
        <b>{item.title || '（没有标题）'}</b>
        <span className="muted">{item.channel || item.site} · {fmtTime(item.published_at)}{item.owner && ` · ${item.owner}`}</span>
        <span className="run-job-btns"><a className="btn" href={item.url} target="_blank" rel="noopener noreferrer">打开原文</a></span>
      </div>
      <div className="muted" style={{ overflowWrap: 'anywhere' }}>{item.url}</div>
      <p>有没有被引用（只算发布以后问的）</p>
      {latest.length ? <ul>{latest.map((c) => <Cited key={c.platform} c={c} />)}</ul> : <div className="muted">发布以后还没有采完新的回答</div>}
      {older.length > 0 && <details><summary>以前的轮次</summary><ul>{older.map((c) => <Cited key={`${c.platform}${c.round}`} c={c} />)}</ul></details>}
      <p>对应的问题：{item.question_ids.length ? item.question_ids.map((id) => `「${text(id)}」`).join('') : '还没有选'}</p>
      {item.change.length > 0 && <ul>{item.change.map((c) => <Change key={c.platform} c={c} />)}</ul>}
      <details>
        <summary style={{ cursor: 'pointer' }}>改对应的问题</summary>
        <div style={{ maxHeight: 240, overflow: 'auto' }}>
          {questions.map((q) => (
            <label key={q.question_id} style={{ display: 'block', padding: '5px 0', cursor: 'pointer' }}>
              <input type="checkbox" checked={ids.includes(q.question_id)}
                     onChange={() => setIds(ids.includes(q.question_id) ? ids.filter((x) => x !== q.question_id) : [...ids, q.question_id])} /> {q.text}
              {q.contains_brand_word && <span className="muted">（含品牌名，比提到率时不算）</span>}
              {q.is_control && <span className="muted">（现在是对照题，选了就不能再当对照）</span>}
            </label>
          ))}
        </div>
        <button className="btn btn-primary" disabled={busy} onClick={() => onSave(ids)}>保存（已选 {chosen} 个）</button>
      </details>
    </div>
  );
}

/** 发完盯结果：发出去的每一篇有没有被引用，对应的问题提到率怎么变。只给内部看。 */
export default function Published() {
  const [data, setData] = useState<PublishedData | null>(null);
  const [questions, setQuestions] = useState<Question[]>([]);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const load = () => api.published().then(setData);
  useEffect(() => {
    load().catch((e) => setErr(String(e)));
    api.questions().then(setQuestions).catch((e) => setErr(String(e)));
  }, []);
  const save = async (item: PublishedItem, ids: string[]) => {
    setErr(''); setBusy(true);
    try { await api.setPublishedQuestions(item.record_id, ids); await load(); } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };
  return (
    <>
      <h2>发出去的内容</h2>
      {err && <div className="error">{err}</div>}
      {data && !data.records.length && <div className="empty">还没有登记过发出去的内容。发布以后填上网址，这里会自动查有没有被引用</div>}
      {data && data.records.length > 0 && (
        <>
          <div className="card" style={{ marginBottom: 12 }}>
            <div className="k">补过内容的问题合在一起看，和对照题比（每组至少 {data.min_answers} 条回答才下结论）</div>
            {data.overall.length ? <ul>{data.overall.map((c) => <Change key={c.platform} c={c} />)}</ul> : <div className="muted">还没有采完的回答</div>}
            {data.spent_controls.length > 0 && <div className="warn">这些对照题已经发过内容，不能再当对照，请换掉：{data.spent_controls.map((q) => `「${q.text}」`).join('')}</div>}
            <div className="muted">「有变化」只说明测出了差别，不能证明是内容带来的</div>
          </div>
          {data.records.map((r) => <Item key={r.record_id} item={r} questions={questions} busy={busy} onSave={(ids) => save(r, ids)} />)}
        </>
      )}
    </>
  );
}
