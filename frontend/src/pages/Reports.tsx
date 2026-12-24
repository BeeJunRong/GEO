import { useEffect, useRef, useState } from 'react';
import { api, getUser, fmtTime, percent, PLATFORMS, type ReportRun } from '../api';
import ReportView from '../components/ReportView';
import ScoreJob from '../components/ScoreJob';
import Share from '../components/Share';
import { usePlatform } from '../usePlatform';

export const STATUS = {
  draft: ['badge-purple', '待审核'], approved: ['badge-green', '已通过，客户可见'], withdrawn: ['badge-gray', '已撤回'],
} as const;

// 内部版由评测运行自动产出；客户版从内部版生成，管理员审核通过后客户才看得到。
export default function Reports({ role: roleProp }: { role?: string } = {}) {
  const role = roleProp ?? getUser()?.role ?? '';
  const isClient = role === 'client';
  const canMake = role === 'admin' || role === 'operator';
  const [list, setList] = useState<ReportRun[] | null>(null);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const [warn, setWarn] = useState('');
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState<ReportRun | null>(null);
  const [share, setShare] = useState<ReportRun | null>(null);
  const [platform, setPlatform] = usePlatform();
  const [clicked, setClicked] = useState(0);

  const last = useRef('');
  const load = () => {
    api.reports().then((d) => {
      const s = JSON.stringify(d);
      if (s !== last.current) { last.current = s; setList(d); }
    }).catch((e) => setErr(String(e)));
  };
  // 评测运行异步产出报表：每 5s 自动刷新，新报表实时出现
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, []);

  const act = async (fn: () => Promise<unknown>, done = '') => {
    setErr(''); setMsg(''); setWarn(''); setBusy(true);
    try { await fn(); setMsg(done); load(); } catch (e) { setErr(String(e)); } finally { setBusy(false); }
  };
  const makeClient = (r: ReportRun) => act(async () => {
    const { unreviewed } = await api.makeClientReport(version(r), r.platform, r.collect_round);
    if (unreviewed) setWarn(`这一轮还有 ${unreviewed} 条系统觉得说错了的话没有写进这份客户版：还没有人复核，或者对应的事实改过、在等重新打分。请事实审核员或管理员到「分析 › 说错的」处理完，再重新生成一份。客户看不到这个提醒。`);
  }, '客户版已生成，等管理员审核');
  const approve = (r: ReportRun) => {
    if (window.confirm('通过后，客户马上就能看到这份报表。数字、日期和说明都核对过了吗？'))
      act(() => api.reviewReport(r.run_id, 'approved'), '已通过，客户现在能看到这份报表');
  };
  const withdraw = (r: ReportRun) => {
    const note = window.prompt('撤回后客户马上看不到，分享出去的链接也打不开。撤回原因（可不填）：');
    if (note !== null) act(() => api.reviewReport(r.run_id, 'withdrawn', note), '已撤回，客户看不到了');
  };
  const version = (r: ReportRun) => r.question_set_version || 'formal';

  const open = (r: ReportRun) => <button className="btn" onClick={() => setView(r)}>查看</button>;
  const save = (r: ReportRun) => <button className="btn" onClick={() => act(() => api.downloadReport(r.run_id))}>下载</button>;

  return (
    <div>
      <h1 className="page-title">这一轮结果怎么样？</h1>
      <div className="page-sub">
        {isClient ? '每个 AI 平台单独一份，数字不能相加'
          : '内部版由评测运行自动产出，只有内部能看 · 客户版要管理员审核通过，客户才看得到'}
      </div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      {warn && <div className="warn">{warn}</div>}
      {canMake && (
        <div className="toolbar">
          <select aria-label="AI 平台" value={platform} onChange={(e) => setPlatform(e.target.value)}>
            {PLATFORMS.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select>
          <button className="btn" disabled={busy} onClick={() => act(async () => { await api.makeReport(platform); setClicked((n) => n + 1); }, '已经排队，做完后新报表会出现在下面列表里')}>重新打分并出报表</button>
          <span className="muted">上次打分、出报表失败，或者有没测到的，用它重做最近采完的一轮，不用重新提问。在后台做，可以离开这个页面。</span>
        </div>
      )}
      {canMake && <ScoreJob kind="rescore" platform={platform} clicked={clicked} onChange={load} />}
      {list === null ? null : list.length === 0 ? (
        <div className="empty">{isClient ? '还没有可以查看的报告' : '还没有报表，请到「监测 › 采集」跑一次'}</div>
      ) : isClient ? (
        <div className="table-scroll"><table>
          <thead><tr><th>AI 平台</th><th>提及率</th><th>出具时间</th><th>操作</th></tr></thead>
          <tbody>
            {list.map((r) => (
              <tr key={r.run_id}>
                <td>{r.platform_label}</td>
                <td>{rateText(r)}</td>
                <td className="muted">{fmtTime(r.created_at)}</td>
                <td>{open(r)} {save(r)}</td>
              </tr>
            ))}
          </tbody>
        </table></div>
      ) : (
        <div className="table-scroll"><table>
          <thead><tr><th>类型</th><th>AI 平台</th><th>轮次</th><th>时间</th><th>状态</th><th>操作</th></tr></thead>
          <tbody>
            {list.map((r) => {
              const status = r.review?.status ?? 'draft';
              const forClient = r.audience === 'client';
              return (
                <tr key={r.run_id} title={r.run_id}>
                  <td>{forClient ? '客户版' : '内部版'}</td>
                  <td>{r.platform_label}{version(r) !== 'formal' && <span className="muted">（{version(r) === 'candidate' ? '备选库' : version(r)}）</span>}</td>
                  <td>{r.collect_round ? `第 ${r.collect_round} 轮` : '—'}{r.manual && <span className="muted">（人工录入）</span>}</td>
                  <td className="muted">{fmtTime(r.created_at)}</td>
                  <td>{forClient
                    ? <span className={`badge ${STATUS[status][0]}`} title={r.review?.note}>{STATUS[status][1]}</span>
                    : <span className="muted">仅内部</span>}</td>
                  <td>
                    <div className="row-acts">
                      {open(r)}{save(r)}
                      {!forClient && canMake && <button className="btn" disabled={busy}
                        onClick={() => makeClient(r)}>生成客户版</button>}
                      {!forClient && canMake && <button className="btn" title="这一轮的全部原始回答，可以用来独立复算"
                        onClick={() => act(() => api.exportRaw(version(r), r.platform, r.collect_round))}>导出原始回答</button>}
                      {forClient && canMake && status === 'approved' && <button className="btn" onClick={() => setShare(r)}>分享</button>}
                      {forClient && role === 'admin' && (status === 'approved'
                        ? <button className="btn" disabled={busy} onClick={() => withdraw(r)}>撤回</button>
                        : <button className="btn btn-primary" disabled={busy} onClick={() => approve(r)}>审核通过</button>)}
                      {role === 'admin' && <button className="btn" onClick={() => act(() => api.delReport(r.run_id))}>删除</button>}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table></div>
      )}
      {view && <ReportView runId={view.run_id} title={nameOf(view)} onClose={() => setView(null)} />}
      {share && <Share runId={share.run_id} title={nameOf(share)} onClose={() => setShare(null)} />}
    </div>
  );
}

const nameOf = (r: ReportRun) => `${r.platform_label}${r.collect_round ? ` · 第 ${r.collect_round} 轮` : ''}`;

function rateText(r: ReportRun): string {
  if (!r.summary?.n) return '没有数据';
  return `${percent(r.summary)}（${r.summary.n} 个回答里 ${r.summary.k} 个提到）`;
}
