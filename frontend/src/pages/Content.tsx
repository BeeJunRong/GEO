import { useEffect, useState } from 'react';
import { api } from '../api';

interface Gap { report_id: string; gap_type: string }
interface Draft { draft_id: string; status: string; attempt: number; title?: string }
interface Pending { pending_id: string; missing_desc: string; status: string }

export default function Content() {
  const [gaps, setGaps] = useState<Gap[]>([]);
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [pending, setPending] = useState<Pending[]>([]);
  const [err, setErr] = useState('');

  const load = () => {
    api.gaps().then(setGaps).catch((e) => setErr(String(e)));
    api.drafts().then(setDrafts).catch(() => {});
    api.pending().then(setPending).catch(() => {});
  };
  useEffect(load, []);

  const gen = async (gapId: string) => {
    setErr('');
    try { await api.genContent(gapId); load(); } catch (e) { setErr(String(e)); }
  };
  const delDraft = async (id: string) => { setErr(''); try { await api.delDraft(id); load(); } catch (e) { setErr(String(e)); } };
  const delPending = async (id: string) => { setErr(''); try { await api.delPending(id); load(); } catch (e) { setErr(String(e)); } };

  return (
    <div>
      <h1 className="page-title">内容生成</h1>
      <div className="page-sub">缺事实不生成 · LLM 单次 · 事实校验 · 待补事实队列</div>
      {err && <div className="error">{err}</div>}
      <h2 style={{ fontSize: 15 }}>缺口 → 生成</h2>
      {gaps.slice(0, 20).map((g) => (
        <div key={g.report_id} className="card" style={{ marginBottom: 8, display: 'flex', gap: 10, alignItems: 'center' }}>
          <code>{g.report_id}</code><span>{g.gap_type}</span>
          <button className="btn" onClick={() => gen(g.report_id)}>生成</button>
        </div>
      ))}
      <h2 style={{ fontSize: 15 }}>草稿（drafts）</h2>
      {drafts.length === 0 ? <div className="empty">暂无草稿</div> : (
        <table><thead><tr><th>draft_id</th><th>状态</th><th>attempt</th><th>标题</th><th>操作</th></tr></thead>
          <tbody>{drafts.map((d) => (
            <tr key={d.draft_id}><td><code>{d.draft_id}</code></td>
              <td>{d.status === 'approved' ? <span className="badge badge-blue">approved</span> : <span className="badge badge-gray">{d.status}</span>}</td>
              <td>{d.attempt}</td><td>{d.title}</td>
              <td><button className="btn" onClick={() => delDraft(d.draft_id)}>删除</button></td></tr>))}
          </tbody></table>
      )}
      <h2 style={{ fontSize: 15 }}>待补事实队列</h2>
      {pending.length === 0 ? <div className="empty">无待补</div> : (
        <table><thead><tr><th>pending_id</th><th>缺失描述</th><th>状态</th><th>操作</th></tr></thead>
          <tbody>{pending.map((p) => (
            <tr key={p.pending_id}><td><code>{p.pending_id}</code></td><td className="muted">{p.missing_desc}</td><td>{p.status}</td>
              <td><button className="btn" onClick={() => delPending(p.pending_id)}>删除</button></td></tr>))}
          </tbody></table>
      )}
    </div>
  );
}