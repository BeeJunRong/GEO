import { useEffect, useState } from 'react';
import { api, ERROR_TYPE, fmtTime, type ReviewItem, type ReviewResult, type ReviewStatusKey } from '../api';

const TABS: [ReviewStatusKey, string, string][] = [
  ['pending', '待复核', '没有要复核的。新的回答打完分后，系统觉得说错了的会出现在这里。'],
  ['done', '已复核', '还没有复核过的。'],
  ['waiting', '等重新打分', '没有在等重新打分的。'],
  ['closed', '不用复核了', '没有自动关掉的。'],
];
const RESULT: Record<ReviewResult, string> = { said_wrong: '确实说错了', not_wrong: '没说错', fact_wrong: '是事实库该改' };
const AROUND = 120;  // 那句话前后各显示多少字

/** 矛盾复核：系统判为说错的话，人看过才算数。 */
export default function Verify({ onNavigate }: { onNavigate: (page: 'facts') => void }) {
  const [tab, setTab] = useState<ReviewStatusKey>('pending');
  const [data, setData] = useState<{ counts: Record<ReviewStatusKey, number>; items: ReviewItem[] } | null>(null);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');

  const load = (status = tab) => { api.reviewQueue(status).then(setData).catch((e) => setErr((e as Error).message)); };
  useEffect(() => { setData(null); load(tab); }, [tab]);

  const decide = async (item: ReviewItem, result: ReviewResult, error_type: string, note: string) => {
    setErr(''); setMsg('');
    try {
      await api.decideReview(item.review_id, { result, error_type, note });
      setMsg(result === 'said_wrong' ? '已记下。以后生成的客户版报表会写上这一条。'
        : result === 'not_wrong' ? '已记下，不算说错。' : '已记下。请到「品牌资料 › 知识库」把这条事实改对，改完后下次打分会重新核对。');
    } catch (e) { setErr((e as Error).message); }
    load();
  };

  const total = data?.counts[tab] ?? 0;
  return (
    <div>
      <h1 className="page-title">AI 说错了我们什么？</h1>
      <div className="page-sub">系统觉得 AI 说错了的话，请逐条看一遍。确认说错了的，才会写进客户版报表。</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      <div className="toolbar gold-tabs">
        {TABS.map(([key, label]) => (
          <button key={key} className={`btn${tab === key ? ' btn-primary' : ''}`} onClick={() => { setMsg(''); setTab(key); }}>
            {label}{data ? ` ${data.counts[key]}` : ''}</button>
        ))}
      </div>
      {tab === 'waiting' && <div className="muted verify-tip">对应的事实改过，或者回答重新采集过。下次评测、或在「报告 › 优化效果」里做一次对比时，会重新打分，再决定要不要复核。</div>}
      {tab === 'closed' && <div className="muted verify-tip">重新打分后，系统不再认为这些话说错了，没有人复核过，也不会写进报表。</div>}
      {data && !data.items.length && <div className="empty">{TABS.find(([key]) => key === tab)![2]}</div>}
      {data?.items.map((item) => <Item key={item.review_id} item={item} onDecide={decide} onFacts={() => onNavigate('facts')} />)}
      {data && total > data.items.length && <div className="muted">共 {total} 条，先列 {data.items.length} 条。{tab === 'pending' && '看完这些会接着出现后面的。'}</div>}
    </div>
  );
}

function Item({ item, onDecide, onFacts }: {
  item: ReviewItem; onDecide: (item: ReviewItem, result: ReviewResult, error_type: string, note: string) => void; onFacts: () => void;
}) {
  const [error, setError] = useState(item.decision?.error_type || item.error_type);
  const [note, setNote] = useState(item.decision?.note || '');
  const [redo, setRedo] = useState(false);
  const d = item.decision;
  const asking = item.status === 'pending' || redo;
  const say = (result: ReviewResult) => { setRedo(false); onDecide(item, result, error, note); };
  return (
    <div className="card verify-item">
      <div className="gold-claim-head"><b>{item.question || '（问题已找不到）'}</b>
        <span className="muted">{item.platform_label} · 第 {item.collect_round} 轮 · {item.category}</span></div>
      <div className="verify-pair">
        <div><div className="muted">AI 的回答</div><Answer answer={item.answer} span={item.span} start={item.start} /></div>
        <div><div className="muted">品牌资料里写的</div>
          <div className="verify-fact">{item.fact}</div>
          <div className="muted">来源：{/^https?:/.test(item.source_url || '')
            ? <a href={item.source_url!} target="_blank" rel="noreferrer">{item.source_url}</a> : item.source_url || '没有写'}</div>
        </div>
      </div>
      {d && !redo && (
        <div className="verify-acts">
          <span className={`badge ${d.result === 'said_wrong' ? 'badge-red' : 'badge-gray'}`}>{RESULT[d.result]}</span>
          {d.error_type && <span>{ERROR_TYPE[d.error_type]}</span>}
          <span className="muted">{fmtTime(d.at)} 由 {d.by} 判{d.note && `；${d.note}`}</span>
          {item.current && d.result === 'fact_wrong' && <button className="btn btn-primary" onClick={onFacts}>去改事实</button>}
          {item.current ? <button className="btn" onClick={() => setRedo(true)}>改结论</button>
            : <span className="muted">对应的事实改过，或者重新打分后没有了，不再写进新的报表</span>}
        </div>
      )}
      {asking && (
        <div className="verify-acts">
          <label>错在哪里 <select value={error} onChange={(e) => setError(e.target.value)}>
            {Object.entries(ERROR_TYPE).map(([k, label]) => <option key={k} value={k}>{label}</option>)}</select></label>
          <input placeholder="备注（可不填）" value={note} onChange={(e) => setNote(e.target.value)} />
          <span className="row-acts">
            <button className="btn btn-primary" onClick={() => say('said_wrong')}>{RESULT.said_wrong}</button>
            <button className="btn" onClick={() => say('not_wrong')}>{RESULT.not_wrong}</button>
            <button className="btn" onClick={() => say('fact_wrong')}>{RESULT.fact_wrong}</button>
          </span>
        </div>
      )}
      {asking && item.method === 'llm' && <div className="muted">这一条是模型对照资料判的，不是按规则算的，请多看一眼。</div>}
    </div>
  );
}

function Answer({ answer, span, start }: { answer: string; span: string; start: number }) {
  const [all, setAll] = useState(false);
  const at = start < 0 ? -1 : Array.from(answer).slice(0, start).join('').length;  // 后端按字数，表情符号在这里算两个
  if (at < 0) return <div className="gold-answer">{span}<div className="muted">（现在的回答里已经没有这句话）</div></div>;
  const from = all ? 0 : Math.max(0, at - AROUND);
  const to = all ? answer.length : Math.min(answer.length, at + span.length + AROUND);
  return (
    <div className="gold-answer">
      <span translate="no">{from > 0 && '…'}{answer.slice(from, at)}<mark translate="no">{span}</mark>{answer.slice(at + span.length, to)}{to < answer.length && '…'}</span>
      {(from > 0 || to < answer.length || all) && <div><button className="src-toggle" onClick={() => setAll(!all)}>{all ? '收起' : '看完整回答'}</button></div>}
    </div>
  );
}
