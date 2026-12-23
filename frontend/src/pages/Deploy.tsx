import { useEffect, useState } from 'react';
import { api, type Draft } from '../api';

const errText = (e: unknown) => (e instanceof Error ? e.message : String(e));

export default function Deploy() {
  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [draftId, setDraftId] = useState('');
  const [msg, setMsg] = useState('');
  const [err, setErr] = useState('');
  useEffect(() => { api.drafts().then(setDrafts).catch((e) => setErr(errText(e))); }, []);
  const ready = drafts.filter((d) => d.publishable);

  const run = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setMsg('');
    try { const r = await api.deploy(draftId); setMsg(`${r.reused ? '这一版以前登记过，没有再记' : '已留下部署记录'}：${r.channel}，${r.published_url}`); }
    catch (x) { setErr(errText(x)); }
  };

  return (
    <div>
      <h1 className="page-title">官网部署</h1>
      <div className="page-sub">只能部署内容和事实两项都审核通过的内容。现在只留记录，还不会真的发到官网</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="card">{msg}</div>}
      <form className="toolbar" onSubmit={run}>
        <select aria-label="内容" required style={{ maxWidth: 320 }} value={draftId} onChange={(e) => setDraftId(e.target.value)}>
          <option value="">{ready.length ? '选择内容' : '还没有审核通过的内容'}</option>
          {ready.map((d) => <option key={d.draft_id} value={d.draft_id}>{d.title}</option>)}
        </select>
        <button className="btn btn-primary">部署</button>
      </form>
      <p className="muted">拿到官网后台的发布权限后，再接上真实发布。</p>
    </div>
  );
}
