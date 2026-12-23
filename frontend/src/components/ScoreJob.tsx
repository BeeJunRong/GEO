import { useEffect, useState } from 'react';
import { api, fmtTime, type RunCurrent, type RunJob } from '../api';

export const JOB_STATUS: Record<string, { text: string; badge: string }> = {
  queued: { text: '排队中', badge: 'badge-gray' },
  running: { text: '进行中', badge: 'badge-blue' },
  paused: { text: '已暂停', badge: 'badge-purple' },
  done: { text: '已完成', badge: 'badge-green' },
  failed: { text: '失败', badge: 'badge-gray' },
  cancelled: { text: '已取消', badge: 'badge-gray' },
};
const KIND = { rescore: '重新打分并出报表', retest: '复测对比' };
const isOpen = (j: RunJob) => j.status === 'queued' || j.status === 'running';

function progress(j: RunJob): string {
  if (j.status === 'queued') return '前面的任务做完就开始';
  if (j.score_total == null) return j.status === 'running' ? '正在准备' : '还没有开始打分';
  if (j.status === 'running' && j.score_done === j.score_total) return `打分做完了，正在${j.kind === 'retest' ? '对比' : '出报表'}`;
  return j.score_total ? `已打分 ${j.score_done} / ${j.score_total} 条` : '没有要补打的回答';
}

/** 只打分、不提问的任务：重新打分、复测对比。 */
export function ScoreCard({ job, busy, onCancel }: { job: RunJob; busy: boolean; onCancel: () => void }) {
  const st = JOB_STATUS[job.status];
  const cancel = () => {
    if (window.confirm(`取消这次${KIND[job.kind!]}？正在打的那一条打完就停，已经打好的分会留着。`)) onCancel();
  };
  return (
    <div className="card run-job">
      <div className="run-job-head">
        <b>{job.platform_label} · {KIND[job.kind!]}</b><span className={`badge ${st.badge}`}>{st.text}</span>
        <span className="muted">第 {job.collect_round} 轮 · {fmtTime(job.confirmed_at ?? '')}{job.confirmed_by ? ` · ${job.confirmed_by}` : ''}</span>
        {isOpen(job) && <span className="run-job-btns"><button className="btn" disabled={busy} onClick={cancel}>取消</button></span>}
      </div>
      <div>{progress(job)}</div>
      {job.error && <div className="error run-note">{job.error}</div>}
    </div>
  );
}

/** 报表页、复测页用：这个平台上正在做的打分任务，没有就显示最近一次。clicked 变了马上查一次。 */
export default function ScoreJob({ kind, platform, clicked, onChange }:
  { kind: 'rescore' | 'retest'; platform: string; clicked: number; onChange: () => void }) {
  const [cur, setCur] = useState<RunCurrent | null>(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const load = () => api.runCurrent().then(setCur).catch(() => {});
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, [clicked]);

  const mine = (cur?.jobs ?? []).filter((j) => j.kind && j.platform === platform);
  const job = mine.find(isOpen) ?? mine.find((j) => j.kind === kind);
  useEffect(() => { if (job) onChange(); }, [job?.job_id, job?.status]);
  if (!job) return null;

  const cancel = async () => {
    setErr(''); setBusy(true);
    try { await api.runJobAction(job.job_id, 'cancel'); await load(); } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };
  return (
    <>
      {err && <div className="error">{err}</div>}
      {isOpen(job) && !cur!.worker_alive && <div className="error">采集程序没有在运行，任务会一直排队。请联系管理员启动采集程序。</div>}
      <ScoreCard job={job} busy={busy} onCancel={cancel} />
    </>
  );
}
