import { useEffect, useState } from 'react';
import { api } from '../api';

interface Rec { record_id: string; draft_id: string; channel: string; published_url: string; owner: string }

export default function Publish() {
  const [form, setForm] = useState({ draft_id: '', channel: '', published_url: '', owner: '' });
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  const [list, setList] = useState<Rec[]>([]);

  const load = () => { api.publishList().then(setList).catch((e) => setErr(String(e))); };
  useEffect(load, []);

  const submit = async () => {
    setErr(''); setMsg('');
    try { const r = await api.publish(form); setMsg(`登记成功 record_id=${r.record_id}`); load(); }
    catch (e) { setErr(String(e)); }
  };
  const del = async (id: string) => { setErr(''); try { await api.delPublish(id); load(); } catch (e) { setErr(String(e)); } };

  return (
    <div>
      <h1 className="page-title">投放登记</h1>
      <div className="page-sub">只登记不自动发布；自动部署见「官网部署」</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="card">{msg}</div>}
      <div className="toolbar">
        <input placeholder="draft_id" value={form.draft_id} onChange={(e) => setForm({ ...form, draft_id: e.target.value })} />
        <input placeholder="渠道" value={form.channel} onChange={(e) => setForm({ ...form, channel: e.target.value })} />
        <input placeholder="发布URL" style={{ minWidth: 220 }} value={form.published_url} onChange={(e) => setForm({ ...form, published_url: e.target.value })} />
        <input placeholder="负责人" value={form.owner} onChange={(e) => setForm({ ...form, owner: e.target.value })} />
        <button className="btn btn-primary" onClick={submit}>登记</button>
      </div>
      <h2 style={{ fontSize: 15 }}>登记记录</h2>
      {list.length === 0 ? <div className="empty">暂无记录</div> : (
        <table><thead><tr><th>record_id</th><th>draft</th><th>渠道</th><th>URL</th><th>负责人</th><th>操作</th></tr></thead>
          <tbody>{list.map((r) => (
            <tr key={r.record_id}>
              <td><code>{r.record_id}</code></td><td>{r.draft_id}</td><td>{r.channel}</td>
              <td className="muted">{r.published_url}</td><td>{r.owner}</td>
              <td><button className="btn" onClick={() => del(r.record_id)}>删除</button></td>
            </tr>))}
          </tbody></table>
      )}
    </div>
  );
}