import { useEffect, useState } from 'react';
import { api, getUser, fmtTime, percent, type ReportRun, type ReportSummary } from '../api';
import type { PageKey } from '../App';

type Summary = { k: number; n: number };

const rateText = (summary?: Summary) => summary?.n ? percent(summary) : '无数据';
const deltaText = (current?: Summary, previous?: Summary) => {
  if (!current?.n || !previous?.n) return '—';
  const delta = current.k / current.n - previous.k / previous.n;
  const arrow = delta > 0 ? '↑ +' : delta < 0 ? '↓ ' : '→ ';
  return `${arrow}${(Math.abs(delta) * 100).toFixed(1)}%`;
};

// 只比较同一平台、同题库的相邻报表，避免把不同口径的数据放在一起比。
function latestPair(reports: ReportRun[]): [ReportRun?, ReportRun?] {
  const current = reports[0];
  if (!current) return [];
  const version = current.question_set_version || 'formal';
  const audience = current.audience || 'internal';
  const previous = reports.find((r) => r.run_id !== current.run_id
    && r.platform === current.platform && (r.question_set_version || 'formal') === version
    && (r.audience || 'internal') === audience);
  return [current, previous];
}

const LAYER_LABEL: Record<string, string> = {
  A: '品类发现', B: '场景需求', C: '推荐排行', D: '对比',
  E: '口碑', F: '事实核验', G: '品牌守卫',
};

function LayerBreakdown({ summary }: { summary?: ReportSummary }) {
  const layers = summary?.layers;
  if (!layers) return null;
  const baseline = summary.common_sense_baseline;
  return (
    <details className="card" style={{ marginBottom: 18 }}>
      <summary>分层得分与覆盖情况</summary>
      {summary.composite != null && <div className="muted" style={{ margin: '8px 0' }}>
        品牌综合分：{summary.composite.toFixed(4)}
      </div>}
      <table>
        <thead><tr><th>意图层</th><th>层内分</th><th>有效回答 / 总回答</th><th>指标覆盖</th><th>状态</th></tr></thead>
        <tbody>{Object.entries(layers).map(([layer, item]) => (
          <tr key={layer}>
            <td>{layer} · {LAYER_LABEL[layer] || layer}</td>
            <td>{item.score == null ? '—' : item.score.toFixed(4)}</td>
            <td>{item.valid_n} / {item.n}</td>
            <td>{((item.coverage || 0) * 100).toFixed(0)}%</td>
            <td>{item.status === 'ok' ? '正常' : item.status === 'no_data' ? '无数据' : '覆盖不足'}</td>
          </tr>
        ))}</tbody>
      </table>
      {baseline && <div className="muted" style={{ marginTop: 8 }}>
        F 事实核验（常识基线，不进品牌综合分）：{baseline.score == null ? '无数据' : baseline.score.toFixed(4)}，{baseline.n} 条
      </div>}
      {(summary.composite_missing?.length || 0) > 0 && <div className="warn" style={{ marginTop: 8 }}>
        综合分覆盖不足：{summary.composite_missing?.join('、')}
      </div>}
    </details>
  );
}

export default function Dashboard({ onNavigate, role: roleProp }: {
  onNavigate: (p: PageKey) => void; role?: string;
}) {
  const role = roleProp ?? getUser()?.role;
  return role === 'client' ? <ClientHome onNavigate={onNavigate} /> : <StaffHome onNavigate={onNavigate} />;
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
            <div className="muted">{fmtTime(r.created_at)}</div>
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
        const [health, questions, reportList] = await Promise.all([api.health(), api.questions(), api.reports()]);
        setMongo(health.mongo); setQCount(questions.length); setReports(reportList);
      } catch (e) { setErr(String(e)); }
    })();
  }, []);

  const [current, previous] = latestPair(reports ?? []);
  const waiting = reports?.filter((r) => r.audience === 'client' && r.review?.status === 'draft').length;

  return (
    <div>
      <h1 className="page-title">仪表盘</h1>
      <div className="page-sub">当前产品的概况，产品在顶部切换</div>
      {err && <div className="error">加载失败：{err}（请确认后端已启动）</div>}
      <div className="dashboard-grid">
        <section className="dashboard-card hero">
          <div className="k">最新报告 · 提及率</div>
          <div className="v">{rateText(current?.summary)}</div>
          <div className="note">第 {current?.collect_round ?? '—'} 轮 · {current?.platform_label ?? '—'}</div>
        </section>
        <section className="dashboard-card primary">
          <div className="k">上一份同口径报表 · 提及率</div>
          <div className="v">{previous ? rateText(previous.summary) : '暂无上一轮'}</div>
          <div className="note">{previous ? `第 ${previous.collect_round ?? '—'} 轮` : '还只有一份同口径报表'}</div>
        </section>
        <section className="dashboard-card secondary">
          <div className="k">较上一份报表的数值变化</div>
          <div className="v delta-value">{deltaText(current?.summary, previous?.summary)}</div>
          <div className="note">仅展示数值差异，不代表效果提升</div>
        </section>
        <section className="dashboard-card secondary">
          <div className="k">最新报表 · 样本量</div>
          <div className="v sample-value">{current?.summary?.n ? `${current.summary.n} 条回答` : '—'}</div>
          <div className="note">{current?.summary?.n ? `${current.summary.k} 个回答提到品牌` : '暂无数据'}</div>
        </section>
        <section className="dashboard-card tertiary">
          <div className="k">标准库问句</div><div className="v">{qCount ?? '…'}</div>
        </section>
        <section className="dashboard-card tertiary">
          <div className="k">报表数</div><div className="v">{reports?.length ?? '…'}</div>
        </section>
        <section className="dashboard-card tertiary">
          <div className="k">等待审核的客户版</div><div className="v">{waiting ?? '…'}</div>
        </section>
        <section className="dashboard-card tertiary">
          <div className="k">数据库</div>
          <div className="v status-value">{mongo === null ? '…' : mongo ? '✓ 正常' : '! 断开'}</div>
        </section>
      </div>
      <LayerBreakdown summary={current?.summary} />
      <div className="toolbar">
        <button className="btn btn-primary" onClick={() => onNavigate('runs')}>去评测运行</button>
        <button className="btn" onClick={() => onNavigate('reports')}>查看报表</button>
      </div>
      <p className="muted">全流程（采集→打分→诊断→报表）在「评测运行」一键触发；这里只显示已入库的数据。</p>
    </div>
  );
}
