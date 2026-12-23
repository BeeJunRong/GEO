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
    try { const r = await api.deploy(draftId); setMsg(`第 ${r.rev} 版的审核检查通过了。还没有接官网，什么都没发出去，也没有登记。`); }
    catch (x) { setErr(errText(x)); }
  };

  return (
    <div>
      <h1 className="page-title">哪些内容能放到官网？</h1>
      <div className="page-sub">只能部署内容和事实两项都审核通过的内容。现在只检查审核，还不会真的发到官网</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="card">{msg}</div>}
      <form className="toolbar" onSubmit={run}>
        <select aria-label="内容" required style={{ maxWidth: 320 }} value={draftId} onChange={(e) => setDraftId(e.target.value)}>
          <option value="">{ready.length ? '选择内容' : '还没有审核通过的内容'}</option>
          {ready.map((d) => <option key={d.draft_id} value={d.draft_id}>{d.title}</option>)}
        </select>
        <button className="btn btn-primary">部署</button>
      </form>
      <p className="muted">拿到官网后台的发布权限后，再接上真实发布。自己发到官网的，到「优化 › 发布」底部登记网址。</p>
    </div>
  );
}
