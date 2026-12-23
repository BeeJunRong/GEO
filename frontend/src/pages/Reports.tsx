import { useEffect, useRef, useState } from 'react';
import { api, type ReportRun } from '../api';

function fmtPct(value: number | null | undefined): string {
  return value == null ? '无数据' : `${(value * 100).toFixed(1)}%`;
}

function fmtRate(rate: any): string {
  if (!rate || rate.n === 0 || rate.rate == null) return '无数据';
  const ci = rate.ci ? ` [${(rate.ci[0] * 100).toFixed(1)}%–${(rate.ci[1] * 100).toFixed(1)}%]` : '';
  return `${rate.k}/${rate.n} = ${(rate.rate * 100).toFixed(1)}%${ci}`;
}

function SummaryCard({ title, group }: { title: string; group: any }) {
  return (
    <div className="card" style={{ minWidth: 280 }}>
      <div className="k">{title}</div>
      <div className="muted">问句 {group.questions} · 有效回答 {group.answers}</div>
      <div>提及（回答）：{fmtRate(group.mention)}</div>
      <div>提及（问句）：{fmtRate(group.mention_by_question)}</div>
      <div className="muted">平均稳定性 {fmtPct(group.stability)} · 诊断指数 {group.diagnostic_index ?? '无数据'}</div>
    </div>
  );
}

// 报表页只展示评测运行产出的报表；生成走「评测运行」全流程按钮。
export default function Reports({ role = 'client' }: { role?: string }) {
  const [list, setList] = useState<ReportRun[]>([]);
  const [err, setErr] = useState('');
  const [view, setView] = useState<{ runId: string; ver: string; url: string } | null>(null);
  const [exporting, setExporting] = useState(false);
  const [summary, setSummary] = useState<any>(null);

  const last = useRef('');
  const summaryFor = useRef('');
  const load = () => {
    api.reports().then((d) => {
      const s = JSON.stringify(d);
      if (s !== last.current) { last.current = s; setList(d); }
    }).catch((e) => setErr(String(e)));
  };
  // 评测运行异步产出报表：每 5s 自动刷新，新报表实时出现
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, []);

  const loadSummary = async (runId: string) => {
    summaryFor.current = runId;
    setSummary(null);
    try {
      const data = await api.reportSummary(runId);
      if (summaryFor.current === runId) setSummary(data);
    } catch (e) {
      if (summaryFor.current === runId) setErr(String(e));
    }
  };
  // 默认展示最新报表的结构化概要，不再只依赖iframe。
  useEffect(() => {
    const latest = list[0];
    if (!latest || summaryFor.current === latest.run_id) return;
    loadSummary(latest.run_id);
  }, [list]);

  const del = async (runId: string) => {
    setErr('');
    try { await api.delReport(runId); load(); } catch (e) { setErr(String(e)); }
  };
  const publish = async (runId: string, published: boolean) => {
    setErr('');
    try { await api.publishReport(runId, published); load(); } catch (e) { setErr(String(e)); }
  };

  const download = async (runId: string, format: 'html' | 'pdf' = 'html') => {
    setErr('');
    try { await api.downloadReport(runId, format); } catch (e) { setErr(String(e)); }
  };
  const closeView = () => {
    if (view?.url.startsWith('blob:')) URL.revokeObjectURL(view.url);
    setView(null);
  };
  const openView = async (r: ReportRun) => {
    closeView();
    setErr('');
    try {
      const url = await api.reportViewBlob(r.run_id);
      setView({ runId: r.run_id, ver: `${r.question_set_version} · ${r.platform} · ${r.language}`, url });
    } catch (e) { setErr(String(e)); }
  };
  const canExport = role === 'admin' || role === 'operator';
  const canPublish = canExport;
  const canDelete = role === 'admin';
  const exportData = async () => {
    setErr('');
    const latest = list[0];
    if (!latest) { setErr('暂无报表可导出'); return; }
    setExporting(true);
    try {
      await api.downloadExport(latest.question_set_version, latest.platform, latest.collect_round);
    } catch (e) { setErr(String(e)); }
    finally { setExporting(false); }
  };

  return (
    <div>
      <h1 className="page-title">报表</h1>
      {err && <div className="error">{err}</div>}
      {canExport && <div className="toolbar">
        <button className="btn" disabled={exporting || list.length === 0} onClick={exportData}>
          {exporting ? '导出中…' : '导出当前产品最新轮次 JSONL'}
        </button>
        <span className="muted">包含原始回答、追溯元数据和当前分数，仅管理员/运营可见</span>
      </div>}

      {summary && <div className="card" style={{ marginBottom: 12 }}>
        <div className="toolbar">
          <strong>报表概要 · <code>{summary.run_id}</code></strong>
          <span className="muted">{summary.platform} · {summary.collect_path} · 第 {summary.collect_round} 轮 · {summary.period}</span>
        </div>
        <div className="grid" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 12 }}>
          <SummaryCard title="不含品牌名（主指标）" group={summary.natural} />
          <SummaryCard title="含品牌名（仅参考）" group={summary.branded} />
        </div>
        <details style={{ marginTop: 10 }}>
          <summary>意图层分层明细</summary>
          <table>
            <thead><tr><th>意图层</th><th>分组</th><th>有效回答</th><th>提及（回答）</th><th>提及（问句）</th><th>稳定性</th></tr></thead>
            <tbody>{(summary.intent_layers || []).map((item: any, index: number) => (
              <tr key={`${item.layer}-${item.branded}-${index}`}>
                <td>{item.layer}</td><td>{item.branded ? '含品牌名' : '不含品牌名'}</td><td>{item.answers}</td>
                <td>{fmtRate(item.mention)}</td><td>{fmtRate(item.mention_by_question)}</td><td>{fmtPct(item.stability)}</td>
              </tr>
            ))}</tbody>
          </table>
        </details>
      </div>}

      {list.length === 0 ? (
        <div className="empty">暂无报表，请到「评测运行」点「运行（采集→打分→诊断→报表）」</div>
      ) : (
        <table>
          <thead>
            <tr><th>run_id</th><th>版本</th><th>平台</th><th>语言</th><th>行数</th><th>时间</th><th>操作</th></tr>
          </thead>
          <tbody>
            {list.map((r) => (
              <tr key={r.run_id}>
                <td><code>{r.run_id}</code></td>
                <td>{r.question_set_version}</td>
                <td>{r.platform}</td>
                <td>{r.language}</td>
                <td>{r.row_count}</td>
                <td className="muted">{(r.created_at || '').replace('T', ' ').slice(0, 16)}</td>
                <td>
                  <button className="btn" onClick={() => loadSummary(r.run_id)}>概要</button>{' '}
                  <button className="btn" onClick={() => openView(r)}>查看</button>{' '}
                  <button className="btn" onClick={() => download(r.run_id)}>下载 HTML</button>{' '}
                  {r.pdf_path && <button className="btn" onClick={() => download(r.run_id, 'pdf')}>下载 PDF</button>}{' '}
                  {canPublish && <button className="btn" onClick={() => publish(r.run_id, !r.published)}>
                    {r.published ? '取消客户可见' : '发布给客户'}</button>}{' '}
                  {canDelete && <button className="btn" onClick={() => del(r.run_id)}>删除</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {view && (
        <div className="modal-mask" onClick={closeView}>
          <div className="modal" style={{ width: '92vw', maxWidth: 1200, height: '88vh', display: 'flex', flexDirection: 'column' }}
               onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              报表查看 · <code>{view.runId}</code>（{view.ver}）
              <button className="btn" style={{ float: 'right' }} onClick={closeView}>关闭</button>
            </div>
            <iframe title="报表" src={view.url}
                    style={{ flex: 1, width: '100%', border: '1px solid #ddd', borderRadius: 8, background: '#fff' }} />
          </div>
        </div>
      )}
    </div>
  );
}
