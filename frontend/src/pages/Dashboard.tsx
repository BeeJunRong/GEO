import { useEffect, useState } from 'react';
import { api, getUser, localTime, percent, type ReportRun } from '../api';
import type { PageKey } from '../App';

export default function Dashboard({ onNavigate }: { onNavigate: (p: PageKey) => void }) {
  return getUser()?.role === 'client' ? <ClientHome onNavigate={onNavigate} /> : <StaffHome onNavigate={onNavigate} />;
}

// 客户首页：每个 AI 平台最近一份审核通过的报告
function ClientHome({ onNavigate }: { onNavigate: (p: PageKey) => void }) {
  const [list, setList] = useState<ReportRun[] | null>(null);
  const [err, setErr] = useState('');
  useEffect(() => { api.reports().then(setList).catch((e) => setErr(String(e))); }, []);
  const latest = (list ?? []).filter((r, i, all) => all.findIndex((x) => x.platform === r.platform) === i);

  return (
    <div>
      <h1 className="page-title">最新报告</h1>
      <div className="page-sub">AI 回答里提到品牌的比例。每个平台单独统计，不能相加</div>
      {err && <div className="error">加载失败：{err}</div>}
      {list && !latest.length && <div className="empty">还没有可以查看的报告，出具后会显示在这里</div>}
      <div className="cards">
        {latest.map((r) => (
          <div className="card" key={r.run_id}>
            <div className="k">{r.platform_label}</div>
            <div className="v">{r.summary?.n ? percent(r.summary) : '没有数据'}</div>
            <div className="muted">{r.summary?.n ? `${r.summary.n} 个回答里 ${r.summary.k} 个提到` : ''}</div>
            <div className="muted">{localTime(r.created_at)}</div>
          </div>
        ))}
      </div>
      {latest.length > 0 && <button className="btn btn-primary" onClick={() => onNavigate('reports')}>查看完整报告</button>}
    </div>
  );
}

function StaffHome({ onNavigate }: { onNavigate: (p: PageKey) => void }) {
  const [mongo, setMongo] = useState<boolean | null>(null);
  const [qCount, setQCount] = useState<number | null>(null);
  const [reports, setReports] = useState<ReportRun[] | null>(null);
  const [err, setErr] = useState('');

  useEffect(() => {
    (async () => {
      try {
        setMongo((await api.health()).mongo);
        setQCount((await api.questions()).length);
        setReports(await api.reports());
      } catch (e) {
        setErr(String(e));
      }
    })();
  }, []);
  const waiting = reports?.filter((r) => r.audience === 'client' && r.review?.status === 'draft').length;

  return (
    <div>
      <h1 className="page-title">仪表盘</h1>
      <div className="page-sub">当前产品的概况，产品在顶部切换</div>
      {err && <div className="error">加载失败：{err}（请确认后端已启动）</div>}
      <div className="cards">
        <div className="card">
          <div className="k">数据库</div>
          <div className={`v ${mongo === null ? '' : mongo ? 'v-ok' : 'v-bad'}`}>
            {mongo === null ? '…' : mongo ? '正常' : '断开'}
          </div>
        </div>
        <div className="card">
          <div className="k">标准库问句</div>
          <div className="v">{qCount ?? '…'}</div>
        </div>
        <div className="card">
          <div className="k">报表数</div>
          <div className="v">{reports?.length ?? '…'}</div>
        </div>
        <div className="card">
          <div className="k">等待审核的客户版</div>
          <div className="v">{waiting ?? '…'}</div>
        </div>
      </div>
      <div className="toolbar">
        <button className="btn btn-primary" onClick={() => onNavigate('runs')}>去评测运行</button>
        <button className="btn" onClick={() => onNavigate('reports')}>查看报表</button>
      </div>
      <p className="muted">
        全流程（采集→打分→诊断→报表）在「评测运行」一键触发；这里只显示已入库的数据。
      </p>
    </div>
  );
}
