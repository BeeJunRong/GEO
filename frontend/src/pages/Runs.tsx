import { useEffect, useState } from 'react';
import { api, getProduct, type RunSummary } from '../api';

// 评测运行 = 采集（触发豆包采集）+ 运行（打分+报表），同一组件（采集是评测管线第一步）。
export default function Runs() {
  const [summary, setSummary] = useState<RunSummary | null>(null);
  const [status, setStatus] = useState<{ total: number; done: number; progress: number } | null>(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState('formal');
  const [platform, setPlatform] = useState('doubao');
  const [scope, setScope] = useState('standard');
  const [prodName, setProdName] = useState('');
  useEffect(() => {
    api.products().then((ps) => {
      const cur = ps.find((p: any) => p.product_id === getProduct());
      setProdName(cur ? cur.name : getProduct());
    }).catch(() => setProdName(getProduct()));
  }, []);

  const refreshStatus = () => { api.collectStatus(version, 1).then(setStatus).catch(() => {}); };
  useEffect(() => { refreshStatus(); const t = setInterval(refreshStatus, 4000); return () => clearInterval(t); }, [version]);

  const collect = async () => {
    setErr('');
    try { await api.collectStart(version, 1, scope); } catch (e) { setErr(String(e)); }
  };
  const run = async () => {
    setBusy(true); setErr('');
    try { setSummary(await api.triggerRun(version, platform)); }
    catch (e) { setErr(String(e)); }
    finally { setBusy(false); }
  };

  return (
    <div>
      <h1 className="page-title">评测运行</h1>
      <div className="page-sub">采集（弹豆包窗口+登录）→ 打分 → 报表；当前产品：<span className="badge badge-blue">{prodName}</span>（数据按产品隔离）</div>
      {err && <div className="error">{err}</div>}
      <div className="toolbar">
        <select value={version} onChange={(e) => setVersion(e.target.value)}><option value="v1">v1</option></select>
        <select value={platform} onChange={(e) => setPlatform(e.target.value)}><option value="doubao">豆包</option></select>
        <select value={scope} onChange={(e) => setScope(e.target.value)}>
          <option value="standard">标准（全量）</option>
          <option value="quick">快速（子集）</option>
        </select>
        <button className="btn" onClick={collect}>触发采集</button>
        <button className="btn btn-primary" disabled={busy} onClick={run}>{busy ? '运行中…' : '运行（打分+报表）'}</button>
      </div>
      {status && (
        <div className="card" style={{ maxWidth: 480, marginBottom: 12 }}>
          <div className="k">采集进度</div>
          <div className="v">{status.done} / {status.total}</div>
          <div className="muted">{Math.round(status.progress * 100)}%（采集异步，弹窗口登录后自动续采）</div>
        </div>
      )}
      {summary && (
        <div className="card" style={{ maxWidth: 720 }}>
          <div className="k">运行结果</div>
          <pre style={{ fontSize: 12, overflow: 'auto' }}>{JSON.stringify(summary, null, 2)}</pre>
        </div>
      )}
    </div>
  );
}