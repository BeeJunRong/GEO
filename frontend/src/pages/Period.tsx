import { useEffect, useState } from 'react';
import { api, fmtTime, type PeriodKind, type PeriodReport, type PeriodStart } from '../api';
import Plans from '../components/Plans';
import ReportView from '../components/ReportView';
import Share from '../components/Share';
import { errText, Seg } from '../components/ui';
import { STATUS } from './Reports';
import { today } from './Tasks';

const KINDS: [PeriodKind, string][] = [['day', '日报'], ['week', '周报'], ['month', '月报']];

/** 选哪一期，写几句话，出草稿。数字由系统从数据里算。 */
function Make({ onClose, onMade }: { onClose: () => void; onMade: () => void }) {
  const [f, setF] = useState({ kind: 'week' as PeriodKind, day: today(), note: '', plan: '' });
  const [start, setStart] = useState<PeriodStart | null>(null);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    setStart(null);
    if (f.day) api.periodStart(f.kind, f.day).then((s) => { if (live) { setStart(s); setF((old) => ({ ...old, plan: s.plan })); } }).catch((e) => { if (live) setErr(errText(e)); });
    return () => { live = false; };
  }, [f.kind, f.day]);
  const go = async (e: React.FormEvent) => {
    e.preventDefault(); setErr(''); setBusy(true);
    try { await api.makePeriod(f); onMade(); } catch (x) { setErr(errText(x)); setBusy(false); }
  };
  return (
    <div className="modal-mask"><div className="modal"><form className="form-col" onSubmit={go}>
      <div className="modal-head" style={{ margin: 0 }}>出一份报告</div>
      {err && <div className="error">{err}</div>}
      <div className="toolbar" style={{ margin: 0 }}>
        <Seg label="哪一种" value={f.kind} options={KINDS} onChange={(kind) => setF({ ...f, kind })} />
        <input type="date" aria-label="这一期里的任意一天" required max={today()} value={f.day} style={{ width: 170 }} onChange={(e) => setF({ ...f, day: e.target.value })} />
      </div>
      <div className="note-box">{start ? <><b>{start.days}</b><br />{start.headline}{!start.platforms && ' 想让报告里有新的数字，先到「监测 › 采集」问一轮。'}</> : '正在算…'}</div>
      <label>想对客户说的话（可不填）<textarea rows={3} maxLength={1000} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} /></label>
      <label>接下来做什么（先用排好的任务填上了，请改成客户看得懂的话）<textarea rows={4} maxLength={1000} value={f.plan} onChange={(e) => setF({ ...f, plan: e.target.value })} /></label>
      <div className="toolbar" style={{ margin: 0, justifyContent: 'flex-end' }}>
        <button type="button" className="btn" disabled={busy} onClick={onClose}>取消</button>
        <button className="btn btn-primary" disabled={busy || !start}>出草稿</button>
      </div>
    </form></div></div>
  );
}

/** 报告 › 日周月报：这段时间做了什么，AI 那边变了没有。 */
export default function Period({ role }: { role: string }) {
  const isClient = role === 'client', isAdmin = role === 'admin';
  const canMake = isAdmin || role === 'operator';
  const [list, setList] = useState<PeriodReport[] | null>(null);
  const [kind, setKind] = useState<'all' | PeriodKind>('all');
  const [making, setMaking] = useState(false);
  const [view, setView] = useState<PeriodReport | null>(null);
  const [share, setShare] = useState<PeriodReport | null>(null);
  const [err, setErr] = useState('');
  const [msg, setMsg] = useState('');
  const load = () => { api.periods().then(setList).catch((e) => setErr(errText(e))); };
  useEffect(load, []);
  const act = async (fn: () => Promise<unknown>, done = '') => {
    setErr(''); setMsg('');
    try { await fn(); setMsg(done); load(); } catch (e) { setErr(errText(e)); }
  };
  const approve = (r: PeriodReport) => {
    if (window.confirm('通过后，客户马上就能看到。数字、日期和写的话都核对过了吗？')) act(() => api.reviewReport(r.run_id, 'approved'), '已通过，客户现在能看到');
  };
  const withdraw = (r: PeriodReport) => {
    const note = window.prompt('撤回后客户马上看不到，分享出去的链接也打不开。撤回原因（可不填）：');
    if (note !== null) act(() => api.reviewReport(r.run_id, 'withdrawn', note), '已撤回，客户看不到了');
  };
  const shown = (list ?? []).filter((r) => kind === 'all' || r.kind === kind);
  return (
    <div>
      <h1 className="page-title">这段时间做了什么，有没有变化？</h1>
      <div className="page-sub">{isClient ? '每一期一份，点开看' : '数字由系统从数据里算，话由人写。管理员审核通过，客户才看得到。'}</div>
      {err && <div className="error">{err}</div>}
      {msg && <div className="ok">{msg}</div>}
      <div className="toolbar">
        <Seg label="看哪一种" value={kind} onChange={setKind} options={[['all', '全部'], ...KINDS]} />
        {canMake && <button className="btn btn-primary" style={{ marginLeft: 'auto' }} onClick={() => setMaking(true)}>出一份报告</button>}
      </div>
      {list && !shown.length && <div className="empty">{isClient ? '还没有可以看的报告' : '还没有。点「出一份报告」，选日报、周报或月报。'}</div>}
      <ul className="work report-list">{shown.map((r) => {
        const status = r.review?.status ?? 'approved';
        return (
          <li key={r.run_id} className="card">
            <span className="badge badge-blue">{r.title}</span>
            <strong>{r.days}<small className="muted">{r.headline}</small></strong>
            {!isClient && <span className={`badge ${STATUS[status][0]}`} title={r.review?.note}>{STATUS[status][1]}</span>}
            <small className="muted">{fmtTime(r.created_at)}{r.created_by && ` · ${r.created_by}`}</small>
            <div className="row-acts">
              <button className="btn" onClick={() => setView(r)}>查看</button>
              <button className="btn" onClick={() => act(() => api.downloadReport(r.run_id))}>下载</button>
              {canMake && status === 'approved' && <button className="btn" onClick={() => setShare(r)}>分享</button>}
              {isAdmin && (status === 'approved' ? <button className="btn" onClick={() => withdraw(r)}>撤回</button>
                : <button className="btn btn-primary" onClick={() => approve(r)}>审核通过</button>)}
              {isAdmin && <button className="btn" onClick={() => act(() => api.delReport(r.run_id), '删掉了，可以在「设置 › 回收站」找回')}>删除</button>}
            </div>
          </li>);
      })}</ul>
      {canMake && <Plans kind="report" />}
      {making && <Make onClose={() => setMaking(false)} onMade={() => { setMaking(false); setMsg('草稿出好了，先打开看一遍，再由管理员审核'); load(); }} />}
      {view && <ReportView runId={view.run_id} title={`${view.title} · ${view.days}`} onClose={() => setView(null)} />}
      {share && <Share runId={share.run_id} title={`${share.title} · ${share.days}`} onClose={() => setShare(null)} />}
    </div>
  );
}
