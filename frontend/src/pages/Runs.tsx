import { useEffect, useState } from 'react';
import { api, getProduct, type RunSummary } from '../api';

// 评测运行 = 全流程唯一入口：采集 → 打分 → 诊断 → 报表（固定 DAG，非 Agent）。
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

  const run = async () => {
    setBusy(true); setErr('');
    try { setSummary(await api.triggerRun(version, platform, scope)); }
    catch (e) { setErr(String(e)); }
    finally { setBusy(false); }
  };

  const [ri, setRi] = useState('');
  const [riMsg, setRiMsg] = useState('');
  const sendRi = async (keys: string[] = []) => {
    const text = keys.length ? '' : ri;
    if (!text && !keys.length) return;
    try {
      const r = await api.assistSend(text, keys);
      setRiMsg(`已送入 ${r.queued} 项（到 noVNC 窗口查看效果）`);
      if (!keys.length) setRi('');
    } catch (e) { setRiMsg(String(e)); }
  };

  return (
    <div>
      <h1 className="page-title">评测运行</h1>
      <div className="page-sub">全流程：采集（豆包窗口，noVNC 可视）→ 打分 → 诊断 → 报表；当前产品：<span className="badge badge-blue">{prodName}</span>（数据按产品隔离）</div>
      {err && <div className="error">{err}</div>}
      <div className="toolbar">
        <select value={version} onChange={(e) => setVersion(e.target.value)}>
          <option value="formal">标准库</option>
          <option value="candidate">备选库</option>
        </select>
        <select value={platform} onChange={(e) => setPlatform(e.target.value)}><option value="doubao">豆包</option></select>
        <select value={scope} onChange={(e) => setScope(e.target.value)}>
          <option value="standard">标准（全量）</option>
          <option value="quick">快速（子集）</option>
        </select>
        <button className="btn btn-primary" disabled={busy} onClick={run}>
          {busy ? '运行中…' : '运行（采集→打分→诊断→报表）'}
        </button>
      </div>
      {status && (
        <div className="card" style={{ maxWidth: 480, marginBottom: 12 }}>
          <div className="k">采集进度</div>
          <div className="v">{status.done} / {status.total}</div>
          <div className="muted">{Math.round(status.progress * 100)}%（采集异步，弹窗口登录后自动续采）</div>
        </div>
      )}
      <div className="card" style={{ maxWidth: 480, marginBottom: 12 }}>
        <div className="k">远程输入（登录/验证码时用）</div>
        <div className="muted" style={{ margin: '4px 0 8px' }}>noVNC 里先用鼠标点中目标输入框（鼠标可用、键盘不可用），再在这里输入文字发送。</div>
        <div style={{ display: 'flex', gap: 8 }}>
          <input value={ri} style={{ flex: 1 }} placeholder="要输入的文本（手机号/验证码…）"
            onChange={(e) => setRi(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') sendRi(); }} />
          <button className="btn" onClick={() => sendRi()}>发送文本</button>
          <button className="btn" onClick={() => sendRi(['Enter'])}>回车</button>
          <button className="btn" onClick={() => sendRi(['Backspace'])}>退格</button>
        </div>
        {riMsg && <div className="muted" style={{ marginTop: 6 }}>{riMsg}</div>}
      </div>
      {summary && (
        <div className="card" style={{ maxWidth: 720 }}>
          <div className="k">运行结果</div>
          <pre style={{ fontSize: 12, overflow: 'auto' }}>{JSON.stringify(summary, null, 2)}</pre>
        </div>
      )}
    </div>
  );
}
