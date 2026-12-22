import { useEffect, useRef, useState } from 'react';
import { api, type ReportRun } from '../api';

// 报表页只展示评测运行产出的报表；生成走「评测运行」全流程按钮。
export default function Reports() {
  const [list, setList] = useState<ReportRun[]>([]);
  const [err, setErr] = useState('');
  const [view, setView] = useState<{ runId: string; ver: string; url: string } | null>(null);

  const last = useRef('');
  const load = () => {
    api.reports().then((d) => {
      const s = JSON.stringify(d);
      if (s !== last.current) { last.current = s; setList(d); }
    }).catch((e) => setErr(String(e)));
  };
  // 评测运行异步产出报表：每 5s 自动刷新，新报表实时出现
  useEffect(() => { load(); const t = setInterval(load, 5000); return () => clearInterval(t); }, []);

  const del = async (runId: string) => {
    setErr('');
    try { await api.delReport(runId); load(); } catch (e) { setErr(String(e)); }
  };

  const download = async (runId: string) => {
    setErr('');
    try { await api.downloadReport(runId); } catch (e) { setErr(String(e)); }
  };

  return (
    <div>
      <h1 className="page-title">报表</h1>
      <div className="page-sub">评测运行全流程自动产出 · 可查看 / 下载 / 删除</div>
      {err && <div className="error">{err}</div>}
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
                  <button className="btn" onClick={() => setView({
                    runId: r.run_id, ver: `${r.question_set_version} · ${r.platform} · ${r.language}`,
                    url: api.reportViewUrl(r.run_id) })}>查看</button>{' '}
                  <button className="btn" onClick={() => download(r.run_id)}>下载 HTML</button>{' '}
                  <button className="btn" onClick={() => del(r.run_id)}>删除</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {view && (
        <div className="modal-mask" onClick={() => setView(null)}>
          <div className="modal" style={{ width: '92vw', maxWidth: 1200, height: '88vh', display: 'flex', flexDirection: 'column' }}
               onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              报表查看 · <code>{view.runId}</code>（{view.ver}）
              <button className="btn" style={{ float: 'right' }} onClick={() => setView(null)}>关闭</button>
            </div>
            <iframe title="报表" src={view.url}
                    style={{ flex: 1, width: '100%', border: '1px solid #ddd', borderRadius: 8, background: '#fff' }} />
          </div>
        </div>
      )}
    </div>
  );
}
