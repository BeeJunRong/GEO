import { useEffect, useState, type CSSProperties } from 'react';
import { api, getProduct, type RunCurrent } from '../api';

// 评测运行 = 全流程唯一入口：采集 → 打分 → 诊断 → 报表（固定 DAG，非 Agent）。
// 后端异步执行，前端每 2s 轮询 /runs/current 实时反映阶段与进度。
const STAGES = [
  { key: 'collect', label: '采集' },
  { key: 'score', label: '打分' },
  { key: 'diagnose', label: '诊断' },
  { key: 'report', label: '报表' },
];

export default function Runs() {
  const [cur, setCur] = useState<RunCurrent | null>(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [version, setVersion] = useState('formal');
  const [platform, setPlatform] = useState('doubao');
  const [scope, setScope] = useState('standard');
  const [prodName, setProdName] = useState('');
  useEffect(() => {
    api.products().then((ps) => {
      const c = ps.find((p: any) => p.product_id === getProduct());
      setProdName(c ? c.name : getProduct());
    }).catch(() => setProdName(getProduct()));
  }, []);

  useEffect(() => {
    let stop = false;
    const tick = () => { if (!stop) api.runCurrent().then(setCur).catch(() => {}); };
    tick();
    const t = setInterval(tick, 2000);
    return () => { stop = true; clearInterval(t); };
  }, []);

  const runInfo = cur?.current ?? null;
  const running = runInfo?.status === 'running';

  const run = async () => {
    setBusy(true); setErr('');
    try {
      await api.triggerRun(version, platform, scope);
      setTimeout(() => api.runCurrent().then(setCur).catch(() => {}), 800);
    } catch (e) { setErr(String(e)); }
    finally { setBusy(false); }
  };

  const stageIdx = runInfo ? STAGES.findIndex((s) => s.key === (runInfo.stage || 'collect')) : -1;
  const stageState = (i: number): 'done' | 'active' | 'failed' | 'pending' => {
    if (!runInfo) return 'pending';
    if (runInfo.status === 'finished') return 'done';
    if (runInfo.status === 'failed') return i < stageIdx ? 'done' : i === stageIdx ? 'failed' : 'pending';
    return i < stageIdx ? 'done' : i === stageIdx ? 'active' : 'pending';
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

  const pct = (d?: number, t?: number) => (t ? Math.min(100, Math.round(((d || 0) / t) * 100)) : 0);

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
        <button className="btn btn-primary" disabled={busy || running} onClick={run}>
          {running ? '运行中…' : '运行（采集→打分→诊断→报表）'}
        </button>
      </div>

      {runInfo && (
        <div className="card" style={{ maxWidth: 860, marginBottom: 12 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span className="k">第 {runInfo.eval_number ?? '-'} 次运行</span>
            <span className="muted">{runInfo.eval_run_id} · {runInfo.version === 'formal' ? '标准库' : '备选库'} · {runInfo.scope === 'quick' ? '快速' : '标准'}</span>
            <span className="muted" style={{ marginLeft: 'auto' }}>
              {runInfo.status === 'running' ? '运行中' : runInfo.status === 'finished' ? '已完成' : '失败'}
              {runInfo.started_at && ` · 开始 ${runInfo.started_at.replace('T', ' ').slice(0, 19)}`}
            </span>
          </div>
          <div style={{ display: 'flex', gap: 0, margin: '14px 0 6px', alignItems: 'center', flexWrap: 'wrap' }}>
            {STAGES.map((s, i) => {
              const st = stageState(i);
              const dot: CSSProperties = {
                width: 26, height: 26, borderRadius: '50%', display: 'inline-flex',
                alignItems: 'center', justifyContent: 'center', fontSize: 13,
                background: st === 'done' ? 'rgba(34,197,94,.15)' : st === 'active' ? 'rgba(59,130,246,.15)' : st === 'failed' ? 'rgba(239,68,68,.15)' : 'rgba(128,128,128,.1)',
                color: st === 'done' ? '#16a34a' : st === 'active' ? '#2563eb' : st === 'failed' ? '#dc2626' : 'inherit',
                border: st === 'active' ? '1px solid rgba(59,130,246,.45)' : '1px solid transparent',
              };
              return (
                <span key={s.key} style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                  {i > 0 && <span style={{ width: 34, height: 1, background: stageState(i - 1) === 'done' || st !== 'pending' ? 'rgba(59,130,246,.35)' : 'rgba(128,128,128,.25)' }} />}
                  <span style={{ display: 'inline-flex', flexDirection: 'column', alignItems: 'center', gap: 2 }}>
                    <span style={dot}>{st === 'done' ? '✓' : st === 'failed' ? '✕' : i + 1}</span>
                    <span style={{ fontSize: 12, color: st === 'pending' ? 'inherit' : undefined, opacity: st === 'pending' ? 0.55 : 1 }}>
                      {s.label}{st === 'active' ? '…' : ''}
                    </span>
                  </span>
                </span>
              );
            })}
          </div>
          {runInfo.error && (
            <details className="error" style={{ margin: '8px 0 0' }}>
              <summary>运行失败详情（点击展开）</summary>
              <pre style={{ fontSize: 11, overflow: 'auto', whiteSpace: 'pre-wrap' }}>{runInfo.error}</pre>
            </details>
          )}
          {runInfo.collect_failures > 0 && (
            <div className="muted" style={{ marginTop: 6 }}>本轮采集失败 {runInfo.collect_failures} 题（详情见 eval_runs 记录）</div>
          )}
        </div>
      )}

      <div className="grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12, maxWidth: 860 }}>
        <div className="card">
          <div className="k">采集进度</div>
          <div className="v">{cur?.collect?.done ?? 0}<span className="muted" style={{ fontSize: 13 }}> / {cur?.collect?.total ?? 0}</span></div>
          <div className="muted">{pct(cur?.collect?.done, cur?.collect?.total)}%{running && runInfo?.stage === 'collect' ? ' · 若弹登录：noVNC 鼠标点登录，验证码走下方远程输入' : ''}</div>
        </div>
        <div className="card">
          <div className="k">打分进度（r4）</div>
          <div className="v">{cur?.score?.done ?? 0}<span className="muted" style={{ fontSize: 13 }}> / {cur?.score?.total ?? 0}</span></div>
          <div className="muted">{pct(cur?.score?.done, cur?.score?.total)}%</div>
        </div>
        <div className="card">
          <div className="k">缺口诊断</div>
          {cur?.diagnose ? (
            <>
              <div className="v">{cur.diagnose.gaps ?? 0}<span className="muted" style={{ fontSize: 13 }}> 个缺口</span></div>
              <div className="muted">{cur.diagnose.status === 'running' ? '诊断中…' : `事实点 ${cur.diagnose.facts ?? 0} · 已完成`}</div>
            </>
          ) : <div className="muted">本轮尚未开始</div>}
        </div>
        <div className="card">
          <div className="k">报表</div>
          {cur?.report && cur.report.new_count > 0 ? (
            <>
              <div className="v">{cur.report.new_count}<span className="muted" style={{ fontSize: 13 }}> 份新报表</span></div>
              <div className="muted">最近生成 {cur.report.last_created_at ? cur.report.last_created_at.replace('T', ' ').slice(0, 19) : '-'}</div>
            </>
          ) : <div className="muted">{running ? '等待生成' : '本轮无新报表'}</div>}
        </div>
      </div>

      <div className="card" style={{ maxWidth: 860, marginTop: 12 }}>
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
    </div>
  );
}
