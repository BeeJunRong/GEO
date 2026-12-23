import { useEffect, useState } from 'react';
import { api } from '../api';

interface Gap { report_id: string; gap_type: string }
interface Draft {
  draft_id: string; status: string; attempt: number; title?: string;
  reviews?: Record<string, { decision?: string }>;
}
interface Pending { pending_id: string; missing_desc: string; status: string }

export default function Content({ role = 'admin' }: { role?: string }) {
  const [gaps, setGaps] = useState<Gap[]>([]);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [pending, setPending] = useState<Pending[]>([]);
  const [err, setErr] = useState('');
  const [reviewing, setReviewing] = useState('');

  const canReadGaps = role === 'admin' || role === 'operator' || role === 'editor';
  const canReadDrafts = role === 'admin' || role === 'editor' || role === 'fact_reviewer';
  const canReadPending = role === 'admin' || role === 'operator' || role === 'fact_reviewer' || role === 'annotator';
  const load = () => {
    if (canReadGaps) {
      const { version, platform } = api.getRunContext();
      api.gaps(version, platform).then(setGaps).catch((e) => setErr(String(e)));
    }
    else setGaps([]);
    if (canReadDrafts) api.drafts().then(setDrafts).catch(() => {});
    else setDrafts([]);
    if (canReadPending) api.pending().then(setPending).catch(() => {});
    else setPending([]);
  };
  useEffect(load, []);

  const gen = async (gapId: string) => {
    setErr('');
    try { await api.genContent(gapId); load(); } catch (e) { setErr(String(e)); }
  };
  const review = async (id: string, reviewType: 'content' | 'fact', decision: 'approved' | 'rejected') => {
    setErr(''); setReviewing(`${id}:${reviewType}`);
    try { await api.reviewDraft(id, reviewType, decision); load(); }
    catch (e) { setErr(String(e)); }
    finally { setReviewing(''); }
  };
  const delDraft = async (id: string) => { setErr(''); try { await api.delDraft(id); load(); } catch (e) { setErr(String(e)); } };
  const delPending = async (id: string) => { setErr(''); try { await api.delPending(id); load(); } catch (e) { setErr(String(e)); } };
  const canContentReview = role === 'admin' || role === 'editor';
  const canFactReview = role === 'admin' || role === 'fact_reviewer';
  const canGenerate = role === 'admin' || role === 'editor';
  const canDeleteDraft = canGenerate;
  const canDeletePending = canReadPending;
  const needsReview = (draft: Draft, kind: 'content' | 'fact') =>
    draft.status === 'pending_review' ||
    (draft.status === 'approved' && draft.reviews?.[kind]?.decision !== 'approved');

  return (
    <div>
      <h1 className="page-title">内容生成</h1>
      {err && <div className="error">{err}</div>}
      <h2>缺口 → 生成</h2>
      {gaps.slice(0, 20).map((g) => (
        <div key={g.report_id} className="card" style={{ marginBottom: 8, display: 'flex', gap: 10, alignItems: 'center' }}>
          <code>{g.report_id}</code><span>{g.gap_type}</span>
          {canGenerate && <button className="btn" onClick={() => gen(g.report_id)}>生成</button>}
        </div>
      ))}
      <h2>草稿（drafts）</h2>
      {drafts.length === 0 ? <div className="empty">暂无草稿</div> : (
        <table><thead><tr><th>draft_id</th><th>状态</th><th>attempt</th><th>标题</th><th>审核 / 操作</th></tr></thead>
          <tbody>{drafts.map((d) => (
            <tr key={d.draft_id}><td><code>{d.draft_id}</code></td>
              <td>{d.status === 'approved' ? <span className="badge badge-blue">approved</span> : <span className="badge badge-gray">{d.status}</span>}</td>
              <td>{d.attempt}</td><td>{d.title}</td>
              <td>
                {needsReview(d, 'content') && canContentReview && <>
                  <button className="btn" disabled={reviewing !== ''} onClick={() => review(d.draft_id, 'content', 'approved')}>内容通过</button>{' '}
                  <button className="btn" disabled={reviewing !== ''} onClick={() => review(d.draft_id, 'content', 'rejected')}>内容驳回</button>{' '}
                </>}
                {needsReview(d, 'fact') && canFactReview && <>
                  <button className="btn" disabled={reviewing !== ''} onClick={() => review(d.draft_id, 'fact', 'approved')}>事实通过</button>{' '}
                  <button className="btn" disabled={reviewing !== ''} onClick={() => review(d.draft_id, 'fact', 'rejected')}>事实驳回</button>{' '}
                </>}
                {canDeleteDraft && <button className="btn" onClick={() => delDraft(d.draft_id)}>删除</button>}
              </td></tr>))}</tbody></table>
      )}
      <h2>待补事实队列</h2>
      {pending.length === 0 ? <div className="empty">无待补</div> : (
        <table><thead><tr><th>pending_id</th><th>缺失描述</th><th>状态</th><th>操作</th></tr></thead>
          <tbody>{pending.map((p) => (
            <tr key={p.pending_id}><td><code>{p.pending_id}</code></td><td className="muted">{p.missing_desc}</td><td>{p.status}</td>
              <td>{canDeletePending && <button className="btn" onClick={() => delPending(p.pending_id)}>删除</button>}</td></tr>))}</tbody></table>
      )}
    </div>
  );
}
