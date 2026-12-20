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
      <div className="page-sub">部署 approved 草稿；当前为 DryRun 占位（真实目标待 M4-R1）</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="card">{msg}</div>}
      <div className="toolbar">
        <input placeholder="draft_id（approved）" style={{ minWidth: 240 }} value={draftId} onChange={(e) => setDraftId(e.target.value)} />
        <button className="btn btn-primary" onClick={run}>部署</button>
      </div>
      <p className="muted">真实官网 CMS/API/FTP 待提供凭据（M4-R1）后接入 SiteAdapter。</p>
    </div>
  );
}