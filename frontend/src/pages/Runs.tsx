import { useEffect, useState, type CSSProperties } from 'react';
import { api, type RunCurrent } from '../api';

// 评测运行 = 全流程唯一入口：采集 → 打分 → 诊断 → 报表（固定 DAG，非 Agent）。
// 后端异步执行；进度经 SSE（/runs/stream）仅变化时推送，前端只更新进度区域。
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
  const [repeats, setRepeats] = useState(5);

  useEffect(() => {
    let cancelled = false;
    const refresh = () => {
      api.runCurrent().then((data) => { if (!cancelled) setCur(data); }).catch(() => {});
    };
    refresh();
    const timer = window.setInterval(refresh, 3000);
    const es = new EventSource(api.runStreamUrl());
    es.onmessage = (e) => {
      if (cancelled) return;
      try { setCur(JSON.parse(e.data)); } catch { /* 忽略心跳/坏帧 */ }
    };
    // SSE 断开后仍保留轮询，避免进度长期停留。
    es.onerror = () => { /* polling continues */ };
    return () => { cancelled = true; window.clearInterval(timer); es.close(); };
  }, []);

  const runInfo = cur?.current ?? null;
  const running = runInfo?.status === 'running';

  const run = async () => {
    setBusy(true); setErr('');
    try { await api.triggerRun(version, platform, scope, repeats); }
    catch (e) { setErr(String(e)); }
    finally { setBusy(false); }
  };

  const stageIdx = runInfo ? STAGES.findIndex((s) => s.key === (runInfo.stage || 'collect')) : -1;
  const stageState = (i: number): 'done' | 'active' | 'failed' | 'pending' => {
    if (!runInfo) return 'pending';
    if (runInfo.status === 'finished') return 'done';
    if (runInfo.status === 'failed' || runInfo.status === 'partial_failed') return i < stageIdx ? 'done' : i === stageIdx ? 'failed' : 'pending';
    return i < stageIdx ? 'done' : i === stageIdx ? 'active' : 'pending';
  };

  const pct = (d?: number, t?: number) => (t ? Math.min(100, Math.round(((d || 0) / t) * 100)) : 0);

  return (
    <div>
      <h1 className="page-title">评测运行</h1>
      {err && <div className="error">{err}</div>}
      <div className="toolbar">
        <select value={version} onChange={(e) => setVersion(e.target.value)}>
          <option value="formal">标准库</option>
        </select>
        <select value={platform} onChange={(e) => setPlatform(e.target.value)}><option value="doubao">豆包</option></select>
        <select value={scope} onChange={(e) => setScope(e.target.value)}>
          <option value="standard">标准（全量）</option>
          <option value="quick">快速（子集）</option>
        </select>
        <select value={repeats} onChange={(e) => setRepeats(Number(e.target.value))} title="同一问句重复提问，用来看结果是否稳定；次数越多，采集时间越长">
          <option value={5}>每题问 5 次</option>
          <option value={3}>每题问 3 次</option>
          <option value={1}>每题问 1 次</option>
        </select>
        <button className="btn btn-primary" disabled={busy || running} onClick={run}>
          {running ? '运行中…' : '运行（采集→打分→诊断→报表）'}
        </button>
      </div>

      {runInfo && (
        <div className="card" style={{ maxWidth: 860, marginBottom: 12 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span className="k">第 {runInfo.eval_number ?? '-'} 次运行</span>
            <span className="muted">{runInfo.eval_run_id} · {runInfo.version === 'formal' ? '标准库' : '备选库'} · {runInfo.scope === 'quick' ? '快速' : '标准'} · 采集第 {runInfo.collect_round} 轮 · 每题 {runInfo.repeats ?? 1} 次</span>
            <span className="muted" style={{ marginLeft: 'auto' }}>
              {runInfo.status === 'running' ? '运行中' : runInfo.status === 'finished' ? '已完成' : runInfo.status === 'partial_failed' ? '部分失败' : '失败'}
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
            <div className="muted" style={{ marginTop: 6 }}>本轮采集失败 {runInfo.collect_failures} 次（详情见 eval_runs 记录）</div>
          )}
          {(runInfo.score_invalid ?? 0) > 0 && (
            <div className="error" style={{ marginTop: 6 }}>
              本轮有 {runInfo.score_invalid} 条快照未能打分，运行状态为部分失败；请检查追溯字段后重跑。
            </div>
          )}
        </div>
      )}

      <div className="grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12, maxWidth: 860 }}>
        <div className="card">
          <div className="k">采集进度</div>
          <div className="v">{cur?.collect?.done ?? 0}<span className="muted" style={{ fontSize: 13 }}> / {cur?.collect?.total ?? 0}</span></div>
          <div className="muted">{pct(cur?.collect?.done, cur?.collect?.total)}%{running && runInfo?.stage === 'collect' ? ' · 若弹登录：在 noVNC 窗口点登录并输入手机号/验证码' : ''}</div>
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
          ) : <div className="muted">{running ? '等待上游' : '尚未运行'}</div>}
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
    </div>
  );
}
