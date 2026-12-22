import { useEffect, useState } from 'react';
import { api, type ReportRun } from '../api';

export default function Reports() {
  const [list, setList] = useState<ReportRun[]>([]);
  const [err, setErr] = useState('');
  const [busy, setBusy] = useState(false);
  const [lang, setLang] = useState('zh');
  const [version, setVersion] = useState('formal');

  const load = () => {
    api.reports().then(setList).catch((e) => setErr(String(e)));
  };
  useEffect(load, []);

  const gen = async () => {
    setBusy(true);
    setErr('');
    try {
      await api.makeReport(version, 'doubao', lang);
      load();
    } catch (e) {
      setErr(String(e));
    } finally {
      setBusy(false);
    }
  };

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
      <div className="page-sub">HTML 报表列表 · 可下载 · PDF 待 playwright 就绪</div>
      {err && <div className="error">{err}</div>}
      <div className="toolbar">
        <select value={version} onChange={(e) => setVersion(e.target.value)}>
          <option value="formal">formal 正式题</option>
          <option value="candidate">candidate 候选题</option>
        </select>
        <select value={lang} onChange={(e) => setLang(e.target.value)}>
          <option value="zh">中文</option>
          <option value="en">English</option>
        </select>
        <button className="btn btn-primary" disabled={busy} onClick={gen}>
          {busy ? '生成中…' : '生成报表'}
        </button>
      </div>
      {list.length === 0 ? (
        <div className="empty">暂无报表，点击「生成报表」</div>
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
                <td className="muted">{r.created_at}</td>
                <td>
                  <button className="btn" onClick={() => download(r.run_id)}>下载 HTML</button>{' '}
                  <button className="btn" onClick={() => del(r.run_id)}>删除</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}