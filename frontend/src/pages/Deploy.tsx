import { useState } from 'react';
import { api } from '../api';

export default function Deploy() {
  const [draftId, setDraftId] = useState('');
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');

  const run = async () => {
    setErr(''); setMsg('');
    try { const r = await api.deploy(draftId); setMsg(`部署记录 record_id=${r.record_id} channel=${r.channel} url=${r.published_url}`); }
    catch (e) { setErr(String(e)); }
  };

  return (
    <div>
      <h1 className="page-title">官网部署</h1>
      <div className="page-sub">只能部署内容和事实两项都审核通过的草稿。现在只留记录，还不会真的发到官网</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="card">{msg}</div>}
      <div className="toolbar">
        <input placeholder="草稿编号" style={{ minWidth: 240 }} value={draftId} onChange={(e) => setDraftId(e.target.value)} />
        <button className="btn btn-primary" onClick={run}>部署</button>
      </div>
      <p className="muted">拿到官网后台的发布权限后，再接上真实发布。</p>
    </div>
  );
}