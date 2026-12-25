import { useEffect, useState, type CSSProperties } from 'react';
import { api, getProduct, PLATFORMS as ALL, type AutoPlatform, type RunCurrent, type RunEstimate, type RunJob } from '../api';
import { Drawer } from '../components/ui';
import { Detail } from './Answers';
import ManualImport from '../components/ManualImport';
import Plans from '../components/Plans';
import { JOB_STATUS, ScoreCard } from '../components/ScoreJob';
import { usePlatform } from '../usePlatform';

// 评测运行 = 全流程唯一入口：先看预估 → 确认 → 采集 → 打分 → 诊断 → 报表（固定 DAG，非 Agent）。
// 提问由单独的采集程序执行；进度经 SSE（/runs/stream）仅变化时推送。
const STAGES = [
  { key: 'collect', label: '采集' },
  { key: 'score', label: '打分' },
  { key: 'diagnose', label: '诊断' },
  { key: 'report', label: '报表' },
];
const VERSIONS: Record<string, string> = { formal: '标准库', candidate: '备选库' };  // 只采标准库；备选库只在以前的记录里有
const SCOPES: Record<string, string> = { priority: '重点题（固定和对照）', standard: '标准（全部问题）', no_brand: '不含品牌名的问题', quick: '快速（每类随机抽 2 题）' };
const STRATEGY: Record<string, string> = { natural: '自然原题', scenario: '消费者场景', structured: '结构化提问' };
const TASK: Record<string, string> = { pending: '还没问', running: '正在问', done: '采到了', failed: '没采到', cancelled: '取消了' };
const RUN_STATUS: Record<string, string> = { running: '进行中', finished: '已完成', cancelled: '已取消' };

const time = (s?: string | null) => (s ? new Date(`${s.replace(' ', 'T').slice(0, 19)}Z`).toLocaleString('zh-CN', { hour12: false }) : '-');
const money = (v: number | null) => (v == null ? '未知' : `${+v.toFixed(4)} 元`);
function duration(s: number) {
  if (s < 60) return `${Math.round(s)} 秒`;
  const m = Math.round(s / 60);
  return m < 60 ? `${m} 分钟` : `${Math.floor(m / 60)} 小时 ${m % 60} 分钟`;
}
const pct = (d?: number, t?: number) => (t ? Math.min(100, Math.round(((d || 0) / t) * 100)) : 0);

function Estimate({ est, busy, onStart, onClose }: { est: RunEstimate; busy: boolean; onStart: () => void; onClose: () => void }) {
  const [costOk, setCostOk] = useState(false);
  const blocked = est.problems.length > 0;
  const items = [
    ['要问多少次', `${est.total} 次`, `${est.questions} 个问题，每个问 ${est.repeats} 次`],
    ['大约要多久', duration(est.duration_s), est.duration_basis === 'measured' ? '按最近的实际速度算' : '还没有实测过，只是粗算'],
    ['大约花多少钱', money(est.cost), est.cost == null ? '还没有填价格，或者没有实测用量' : '按填写的价格估算，以账单为准'],
    ['还能问多少次', `今天 ${est.remaining.day} 次`, `本月 ${est.remaining.month} 次，所有品牌合计`],
  ];
  return (
    <div className="card run-estimate">
      <div className="k">开始前请核对 · {est.platform_label} · {VERSIONS[est.version]} · {SCOPES[est.scope]}</div>
      <div className="run-facts">
        {items.map(([k, v, hint]) => (
          <div key={k}><div className="muted">{k}</div><b>{v}</b><div className="muted">{hint}</div></div>
        ))}
      </div>
      {est.problems.map((p) => <div className="error" key={p}>{p}</div>)}
      {est.notes.map((n) => <div className="muted" key={n}>· {n}</div>)}
      {!blocked && est.cost == null && (
        <label className="run-check">
          <input type="checkbox" checked={costOk} onChange={(e) => setCostOk(e.target.checked)} /> 费用未知，我知道，仍然要采集
        </label>
      )}
      <div className="toolbar run-actions">
        <button className="btn btn-primary" disabled={busy || blocked || (est.cost == null && !costOk)} onClick={onStart}>确认，开始采集</button>
        <button className="btn" onClick={onClose}>不采了</button>
      </div>
    </div>
  );
}

function JobCard({ job, busy, act }: { job: RunJob; busy: boolean; act: (a: 'pause' | 'resume' | 'cancel') => void }) {
  const st = JOB_STATUS[job.status];
  const reporting = job.stage === 'report' && job.status === 'running';
  const waiting = job.status === 'running' && !job.stage && job.done + job.failed >= job.total;  // 同一平台有别的打分没做完
  const cancel = () => {
    if (window.confirm(job.manual ? '取消这次导入？填好的回答不会留在草稿里：用表格导的，要重新传一次文件；在页面上贴的，要一条条重新贴。' : `取消这次采集？已经采到的 ${job.done} 条回答会留着，剩下的不再问。`)) act('cancel');
  };
  const again = () => {
    if (!job.failed || window.confirm(`继续后，会把 ${job.failed} 条没采到的重新问一遍，次数和费用另外算。继续吗？`)) act('resume');
  };
  return (
    <div className="card run-job">
      <div className="run-job-head">
        <b>{job.platform_label}{job.manual && ' · 人工录入'}</b><span className={`badge ${st.badge}`}>{reporting ? '正在打分和出报表' : st.text}</span>
        <span className="muted">第 {job.collect_round} 轮 · {time(job.confirmed_at)}{job.confirmed_by ? ` · ${job.confirmed_by}` : ''}</span>
        <span className="run-job-btns">
          {(job.status === 'queued' || job.status === 'running') && !reporting && !waiting && !job.manual && <button className="btn" disabled={busy} onClick={() => act('pause')}>暂停</button>}
          {job.status === 'paused' && <button className="btn btn-primary" disabled={busy} onClick={again}>继续</button>}
          {['queued', 'running', 'paused'].includes(job.status) && !reporting && !waiting && <button className="btn" disabled={busy} onClick={cancel}>取消</button>}
        </span>
      </div>
      <div className="run-bar"><div style={{ width: `${pct(job.done, job.total)}%` }} /></div>
      <div>{job.manual ? '已导入' : '已采到'} {job.done} / {job.total} 条{job.failed > 0 && `，${job.failed} 条${job.manual ? '没有填' : '没采到'}`}
        {reporting && job.score_total != null && `，已打分 ${job.score_done} / ${job.score_total} 条`}</div>
      {reporting && <div className="muted">这一步不能取消。模型服务没有回应时会自己停下，回答和打好的分都留着。</div>}
      {waiting && <div className="muted">问完了，等这个平台正在做的打分结束，就给这一轮打分。现在不能取消。</div>}
      {job.status === 'paused' && <div className="error run-note">已暂停：{job.pause_reason}。处理好后点「继续」，没采到的会重新问。</div>}
      {job.error && <div className="error run-note">{job.error}</div>}
      {!job.manual && <div className="muted">
        实际提问 {job.asked} 次 · 失败 {job.failed_asks} 次 · 提问用时 {duration(job.elapsed_s)}
        {job.input_tokens + job.output_tokens > 0 && ` · 用量 ${(job.input_tokens + job.output_tokens).toLocaleString()} token，联网搜索 ${job.search_count} 次`}
        {job.platform === 'doubao' && job.captcha != null && ` · 等回答时弹出验证码 ${job.captcha} 次`}
        {' '}· 费用 {money(job.cost)}
      </div>}
    </div>
  );
}

function CollectionHistory() {
  const [page, setPage] = useState<Awaited<ReturnType<typeof api.collectionHistory>>>();
  const [info, setInfo] = useState<Awaited<ReturnType<typeof api.collectionDetail>>>();
  const [answer, setAnswer] = useState('');
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState('');
  const load = async (start: number) => {
    try { setPage(await api.collectionHistory(start)); setOffset(start); setError(''); }
    catch { setError('无法读取运行历史'); }
  };
  return <details className="fold" onToggle={e => { if (e.currentTarget.open) load(0); }}>
    <summary>采集运行历史</summary>
    {error && <p className="error">{error}</p>}
    {page && <><div className="table-scroll"><table><thead><tr><th>确认时间</th><th>渠道</th><th>轮次</th><th>进度</th><th>状态</th><th>依据</th></tr></thead><tbody>
      {page.jobs.map(j => <tr key={j.job_id}><td>{time(j.confirmed_at)}</td><td>{j.platform_label}</td><td>{j.collect_round}</td>
        <td>成功 {j.done}/{j.total} · 失败 {j.failed}</td><td>{JOB_STATUS[j.status]?.text ?? j.status}</td>
        <td><button className="btn" onClick={() => api.collectionDetail(j.job_id).then(setInfo).catch(() => setError('无法读取详情'))}>查看详情</button></td></tr>)}
    </tbody></table></div>
    {!page.jobs.length && <p>尚无已确认的采集任务</p>}
    <button className="btn" disabled={!offset} onClick={() => load(offset - 20)}>上一页</button>
    <button className="btn" disabled={!page.more} onClick={() => load(offset + 20)}>下一页</button></>}
    {answer ? <Detail id={answer} onClose={() => setAnswer('')} /> : info && <Drawer title={`${info.job.platform_label} · 第 ${info.job.collect_round} 轮`} onClose={() => setInfo(undefined)}>
      <p>确认人 {info.job.confirmed_by} · 发出 {info.job.asked} 次 · 费用 {money(info.job.cost)}</p>
      <div className="table-scroll"><table><thead><tr><th>问题</th><th>第几次</th><th>什么时候</th><th>结果</th><th>费用</th><th /></tr></thead><tbody>
        {info.tasks.map(t => <tr key={t.task_id}><td>{t.text}<div className="muted">{STRATEGY[t.strategy ?? 'natural']}</div></td><td>{t.repeat_idx}</td><td>{time(t.finished_at)}{t.elapsed_s != null && <div className="muted">用了 {duration(t.elapsed_s)}</div>}</td>
          <td>{TASK[t.status] ?? t.status}{t.reason && <div className="late">{t.reason}</div>}</td><td style={{ whiteSpace: 'nowrap' }}>{money(t.cost)}</td>
          <td>{t.snapshot_id && <button className="btn" onClick={() => setAnswer(t.snapshot_id!)}>原始回答</button>}</td></tr>)}</tbody></table></div>
    </Drawer>}
  </details>;
}

function MonthlyCap({ platform, changed }: { platform: string; changed: () => void }) {
  const [data, setData] = useState<Awaited<ReturnType<typeof api.monthlyCap>>>();
  const [note, setNote] = useState('');
  useEffect(() => { api.monthlyCap(platform).then(setData).catch(() => setNote('读取额度失败')); }, [platform]);
  return <details className="fold"><summary>当前品牌与渠道的月度额度</summary>
    {data && <form className="toolbar" onSubmit={async e => {
      e.preventDefault();
      const n = Number(new FormData(e.currentTarget).get('limit'));
      try { setData(await api.saveMonthlyCap(platform, n)); changed(); setNote('已保存'); }
      catch { setNote('保存失败，请检查额度'); }
    }}>
      <label>每月最多提问 <input name="limit" type="number" defaultValue={data.limit} min={0} max={data.global_limit} required /> 次</label>
      <span>当前可用 {data.remaining} 次，全部品牌合计上限 {data.global_limit} 次</span>
      <button className="btn">保存</button>
    </form>}{note}
  </details>;
}

export default function Runs({ admin }: { admin: boolean }) {
  const [cur, setCur] = useState<RunCurrent | null>(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [shared, setPlatform] = usePlatform();
  const [auto, setAuto] = useState<AutoPlatform[]>([]);
  useEffect(() => { api.autoPlatforms().then(setAuto).catch(() => {}); }, []);
  const ready = auto.filter((p) => !p.why);
  const platform = (ready.find((p) => p.id === shared) ?? ready[0] ?? auto.find((p) => p.id === shared))?.id ?? 'deepseek_api';
  const [scope, setScope] = useState('standard');
  const repeats = 3;
  const [est, setEst] = useState<RunEstimate | null>(null);
  const [prodName, setProdName] = useState('');
  useEffect(() => {
    api.products().then((ps) => {
      const c = ps.find((p: any) => p.product_id === getProduct());
      setProdName(c ? c.name : getProduct());
    }).catch(() => setProdName(getProduct()));
  }, []);

  useEffect(() => {
    api.runCurrent().then(setCur).catch(() => {});
    const es = new EventSource(api.runStreamUrl());
    es.onmessage = (e) => { try { setCur(JSON.parse(e.data)); } catch { /* 忽略心跳/坏帧 */ } };
    return () => es.close();
  }, []);

  const doing = async (fn: () => Promise<unknown>) => {
    setBusy(true); setErr('');
    try { await fn(); }
    catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  };
  const refresh = () => api.runCurrent().then(setCur);
  // 选项一改，之前的预估就不算数了，要重新看
  const pick = <T,>(set: (v: T) => void) => (v: T) => { set(v); setEst(null); };
  const look = () => doing(async () => setEst(await api.runEstimate('formal', platform, scope, repeats)));
  const start = () => doing(async () => { await api.runStart(est!.job_id); setEst(null); await refresh(); });

  const runInfo = cur?.current ?? null;
  const jobs = cur?.jobs ?? [];
  const job = jobs.find((j) => j.eval_run_id && j.eval_run_id === runInfo?.eval_run_id);
  const running = runInfo?.status === 'running';
  const runText = job?.status === 'paused' || job?.status === 'queued' ? JOB_STATUS[job.status].text : RUN_STATUS[runInfo?.status ?? ''] ?? '失败';
  const waiting = running && (job?.status === 'paused' || job?.status === 'queued');

  const stageIdx = runInfo ? STAGES.findIndex((s) => s.key === (runInfo.stage || 'collect')) : -1;
  const stageState = (i: number): 'done' | 'active' | 'failed' | 'pending' => {
    if (!runInfo) return 'pending';
    if (runInfo.status === 'finished') return 'done';
    if (runInfo.status === 'failed') return i < stageIdx ? 'done' : i === stageIdx ? 'failed' : 'pending';
    if (runInfo.status === 'cancelled') return 'pending';
    return i < stageIdx ? 'done' : i === stageIdx && !waiting ? 'active' : 'pending';
  };

  return (
    <div>
      <h1 className="page-title">问 AI 问到哪了？</h1>
      <div className="page-sub">先看预估，确认后开始：采集 → 打分 → 诊断 → 报表。当前品牌：<span className="badge badge-blue">{prodName}</span></div>
      {err && <div className="error">{err}</div>}
      {cur && !cur.worker_alive && <div className="error">采集程序没有在运行。现在确认的任务会先排队，请联系管理员启动采集程序。</div>}
      <div className="toolbar">
        <select value={platform} onChange={(e) => pick(setPlatform)(e.target.value)}>
          {[...ready, ...auto.filter((p) => p.why)].map((p) => <option key={p.id} value={p.id} disabled={!!p.why && ready.length > 0}>{p.label}{p.why && `，${p.why}`}</option>)}
        </select>
        <select value={scope} onChange={(e) => pick(setScope)(e.target.value)}>
          {Object.entries(SCOPES).map(([k, label]) => <option key={k} value={k}>{label}</option>)}
        </select>
        <span className="muted">每题问 3 次</span>
        <button className="btn btn-primary" disabled={busy} onClick={look}>看预估</button>
      </div>
      {admin && <MonthlyCap key={platform} platform={platform} changed={() => setEst(null)} />}
      <ManualImport onDone={refresh} />
      {est && <Estimate key={est.job_id} est={est} busy={busy} onStart={start} onClose={() => setEst(null)} />}

      {jobs.map((j) => {
        const act = (a: 'pause' | 'resume' | 'cancel') => doing(async () => { await api.runJobAction(j.job_id, a); await refresh(); });
        return j.kind ? <ScoreCard key={j.job_id} job={j} busy={busy} onCancel={() => act('cancel')} />
          : <JobCard key={j.job_id} job={j} busy={busy} act={act} />;
      })}
      {cur && jobs.length === 0 && !est && <div className="empty">还没有采集任务。选好平台和次数，点「看预估」。</div>}

      <CollectionHistory />
      <Plans kind="collect" platforms={ready} />

      {runInfo && (
        <>
          <h2>最近一次运行</h2>
          <div className="card" style={{ marginBottom: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span className="k">第 {runInfo.eval_number ?? '-'} 次运行</span>
              <span className="muted">{runInfo.eval_run_id} · {ALL.find(([k]) => k === runInfo.platform)?.[1] ?? runInfo.platform}{job?.manual && '（人工录入）'} · {VERSIONS[runInfo.version] ?? runInfo.version} · {SCOPES[runInfo.scope ?? 'standard']} · 采集第 {runInfo.collect_round} 轮 · 每题 {runInfo.repeats ?? 1} 次</span>
              <span className="muted" style={{ marginLeft: 'auto' }}>
                {runText}{runInfo.started_at && ` · 开始 ${time(runInfo.started_at)}`}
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
          </div>

          <div className="grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12 }}>
            <div className="card">
              <div className="k">采集进度</div>
              <div className="v">{cur?.collect?.done ?? 0}<span className="muted" style={{ fontSize: 13 }}> / {cur?.collect?.total ?? 0}</span></div>
              <div className="muted">{pct(cur?.collect?.done, cur?.collect?.total)}%{job?.status === 'running' && job.platform === 'doubao' && !job.stage && !job.manual ? ' · 如果要登录或者过验证码，请到采集机的窗口里操作' : ''}</div>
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
              ) : <div className="muted">{running ? '等前面的步骤' : '没有诊断'}</div>}
            </div>
            <div className="card">
              <div className="k">报表</div>
              {cur?.report && cur.report.new_count > 0 ? (
                <>
                  <div className="v">{cur.report.new_count}<span className="muted" style={{ fontSize: 13 }}> 份新报表</span></div>
                  <div className="muted">最近生成 {time(cur.report.last_created_at)}</div>
                </>
              ) : <div className="muted">{running ? '等待生成' : '本轮无新报表'}</div>}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
